"""Gravação por escritório.

Toda leitura e gravação exige o escritório e a pessoa responsável. Apurações
e acessos não admitem alteração nem exclusão pelo banco: refazer uma apuração
cria outra, e a anterior permanece.
"""
import json
import sqlite3
from datetime import datetime, timedelta, timezone

from werkzeug.security import check_password_hash, generate_password_hash

from .auditoria import auditar
from .cadastros import operacao as montar
from .importacao import chave
from .motor import apurar

PERFIS = ("operador", "leitura")
TENTATIVAS, JANELA = 5, timedelta(minutes=15)
_FALSA = generate_password_hash("senha inexistente")

ESQUEMA = """
CREATE TABLE IF NOT EXISTS escritorio (id INTEGER PRIMARY KEY, nome TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS usuario (
    id INTEGER PRIMARY KEY, escritorio_id INTEGER NOT NULL REFERENCES escritorio(id),
    email TEXT NOT NULL UNIQUE, senha TEXT NOT NULL, perfil TEXT NOT NULL, ativo INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS falha_entrada (email TEXT NOT NULL, em TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS apuracao (
    id INTEGER PRIMARY KEY, escritorio_id INTEGER NOT NULL REFERENCES escritorio(id),
    chave TEXT NOT NULL, mes TEXT NOT NULL, feita_em TEXT NOT NULL, feita_por TEXT NOT NULL,
    operacao TEXT NOT NULL, praticado TEXT NOT NULL, resultado TEXT NOT NULL, auditoria TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS apuracao_nota ON apuracao(escritorio_id, chave, id);
CREATE TABLE IF NOT EXISTS acesso (
    id INTEGER PRIMARY KEY, escritorio_id INTEGER NOT NULL REFERENCES escritorio(id),
    em TEXT NOT NULL, por TEXT NOT NULL, acao TEXT NOT NULL, apuracao_id INTEGER);
""" + "".join(
    f"CREATE TRIGGER IF NOT EXISTS {t}_{o} BEFORE {o} ON {t} BEGIN SELECT RAISE(ABORT, 'registro inalterável'); END;\n"
    for t in ("apuracao", "acesso") for o in ("UPDATE", "DELETE"))
COLUNAS = "id, feita_em, feita_por, operacao, praticado, resultado, auditoria, chave"
# Última apuração de cada nota do escritório.
ATUAIS = "SELECT MAX(id) FROM apuracao WHERE escritorio_id = ? GROUP BY chave"


class Banco:
    def __init__(self, caminho):
        self._c = sqlite3.connect(caminho)
        self._c.execute("PRAGMA foreign_keys = ON")
        self._c.executescript(ESQUEMA)

    def fechar(self):
        self._c.close()

    def criar_escritorio(self, nome):
        with self._c:
            return self._c.execute("INSERT INTO escritorio (nome) VALUES (?)", (nome,)).lastrowid

    def criar_usuario(self, escritorio_id, email, senha, perfil):
        if perfil not in PERFIS:
            raise ValueError("Perfil desconhecido.")
        if len(senha) < 12:
            raise ValueError("A senha deve ter ao menos 12 caracteres.")
        with self._c:
            return self._c.execute("INSERT INTO usuario (escritorio_id, email, senha, perfil) VALUES (?,?,?,?)",
                                   (escritorio_id, email.strip().lower(), generate_password_hash(senha), perfil)).lastrowid

    def entrar(self, email, senha):
        """Devolve o usuário ou None. Cinco falhas em 15 minutos suspendem a entrada."""
        email = email.strip().lower()[:200]
        desde = (datetime.now(timezone.utc) - JANELA).isoformat(timespec="seconds")
        with self._c:
            self._c.execute("DELETE FROM falha_entrada WHERE em < ?", (desde,))
            falhas = self._c.execute("SELECT COUNT(*) FROM falha_entrada WHERE email = ?", (email,)).fetchone()[0]
            linha = self._c.execute("SELECT id, senha FROM usuario WHERE email = ? AND ativo = 1", (email,)).fetchone()
            certa = check_password_hash(linha[1] if linha else _FALSA, senha)
            if falhas >= TENTATIVAS or not linha or not certa:
                self._c.execute("INSERT INTO falha_entrada VALUES (?, ?)", (email, _agora()))
                return None
            self._c.execute("DELETE FROM falha_entrada WHERE email = ?", (email,))
        usuario = self.usuario(linha[0])
        self.escritorio(usuario["escritorio_id"], email).registrar("entrar")
        return usuario

    def usuario(self, usuario_id):
        linha = self._c.execute(
            "SELECT u.id, u.escritorio_id, u.email, u.perfil, e.nome FROM usuario u JOIN escritorio e ON e.id = u.escritorio_id "
            "WHERE u.id = ? AND u.ativo = 1", (usuario_id,)).fetchone()
        return linha and dict(zip(("id", "escritorio_id", "email", "perfil", "escritorio"), linha))

    def escritorio(self, escritorio_id, pessoa):
        if not pessoa or not self._c.execute("SELECT 1 FROM escritorio WHERE id = ?", (escritorio_id,)).fetchone():
            raise PermissionError("Escritório ou responsável não identificado.")
        return Sessao(self._c, escritorio_id, pessoa)


class Sessao:
    def __init__(self, conexao, escritorio_id, pessoa):
        self._c, self._e, self._p = conexao, escritorio_id, pessoa

    def _acesso(self, acao, apuracao_id=None):
        self._c.execute("INSERT INTO acesso (escritorio_id, em, por, acao, apuracao_id) VALUES (?,?,?,?,?)",
                        (self._e, _agora(), self._p, acao, apuracao_id))

    def registrar(self, acao):
        with self._c:
            self._acesso(acao)

    def _gravar(self, dados, praticado, catalogo):
        op = montar(dados)
        resultado = apurar(op, catalogo, praticado)
        textos = (json.dumps(x, ensure_ascii=False, default=str)
                  for x in (dados, praticado, resultado.como_dict(), auditar(resultado, praticado)))
        numero = self._c.execute(
            "INSERT INTO apuracao (escritorio_id, chave, mes, feita_em, feita_por, operacao, praticado, resultado, auditoria) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (self._e, chave(dados), op.pagamento.data.isoformat()[:7], _agora(), self._p, *textos)).lastrowid
        return numero, resultado

    def apurar(self, dados, catalogo, praticado=None):
        with self._c:
            numero, resultado = self._gravar(dados, praticado or {}, catalogo)
            self._acesso("apurar", numero)
        return numero, resultado

    def importar(self, notas, catalogo):
        """Grava todas as notas ou nenhuma."""
        with self._c:
            numeros = [self._gravar(dados, praticado, catalogo)[0] for dados, praticado in notas]
            self._acesso(f"importar {len(numeros)} nota(s)")
        return numeros

    def refazer(self, mes, catalogo):
        """Nova apuração das notas do mês com as regras atuais do catálogo."""
        return self.importar([(n["operacao"], n["praticado"]) for n in self.notas(mes)], catalogo)

    def meses(self):
        return [m for (m,) in self._c.execute(
            f"SELECT DISTINCT mes FROM apuracao WHERE id IN ({ATUAIS}) ORDER BY mes DESC", (self._e,))]

    def notas(self, mes):
        return [_apuracao(l) for l in self._c.execute(
            f"SELECT {COLUNAS} FROM apuracao WHERE mes = ? AND id IN ({ATUAIS}) ORDER BY id", (mes, self._e))]

    def consultar(self, numero):
        linha = self._c.execute(f"SELECT {COLUNAS} FROM apuracao WHERE id = ? AND escritorio_id = ?",
                                (numero, self._e)).fetchone()
        with self._c:
            self._acesso("consultar" if linha else "consulta_negada", numero)
        if not linha:
            raise LookupError("Apuração não encontrada.")
        return _apuracao(linha)

    def historico(self, limite=200):
        return [_apuracao(l) for l in self._c.execute(
            f"SELECT {COLUNAS} FROM apuracao WHERE escritorio_id = ? ORDER BY id DESC LIMIT ?", (self._e, limite))]

    def acessos(self):
        return self._c.execute("SELECT em, por, acao, apuracao_id FROM acesso WHERE escritorio_id = ? ORDER BY id", (self._e,)).fetchall()


def _apuracao(l):
    return {"numero": l[0], "feita_em": l[1], "feita_por": l[2], "operacao": json.loads(l[3]), "praticado": json.loads(l[4]),
            "resultado": json.loads(l[5]), "auditoria": json.loads(l[6]), "chave": l[7]}


def _agora():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
