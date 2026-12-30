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
from .importacao import chave, chave_do_dia
from .motor import apurar_dia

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
    chave TEXT NOT NULL, dia TEXT NOT NULL, mes TEXT NOT NULL, feita_em TEXT NOT NULL, feita_por TEXT NOT NULL,
    operacao TEXT NOT NULL, praticado TEXT NOT NULL, resultado TEXT NOT NULL, auditoria TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS apuracao_nota ON apuracao(escritorio_id, chave, id);
CREATE INDEX IF NOT EXISTS apuracao_dia ON apuracao(escritorio_id, dia);
CREATE TABLE IF NOT EXISTS acesso (
    id INTEGER PRIMARY KEY, escritorio_id INTEGER NOT NULL REFERENCES escritorio(id),
    em TEXT NOT NULL, por TEXT NOT NULL, acao TEXT NOT NULL, apuracao_id INTEGER);
""" + "".join(
    f"CREATE TRIGGER IF NOT EXISTS {t}_{o} BEFORE {o} ON {t} BEGIN SELECT RAISE(ABORT, 'registro inalterável'); END;\n"
    for t in ("apuracao", "acesso") for o in ("UPDATE", "DELETE")) + "".join(
    # Impede que INSERT OR REPLACE regrave um registro sem acionar os bloqueios acima.
    f"CREATE TRIGGER IF NOT EXISTS {t}_REPLACE BEFORE INSERT ON {t} WHEN EXISTS (SELECT 1 FROM {t} WHERE id = NEW.id) "
    "BEGIN SELECT RAISE(ABORT, 'registro inalterável'); END;\n" for t in ("apuracao", "acesso"))
COLUNAS = "id, feita_em, feita_por, operacao, praticado, resultado, auditoria, chave"
# Última apuração de cada nota do escritório.
ATUAIS = "SELECT MAX(id) FROM apuracao WHERE escritorio_id = ? GROUP BY chave"
# Situação que a soma do dia pode mudar em nota já gravada.
SOMA = ("situacao", "valor", "motivos")


class Banco:
    def __init__(self, caminho):
        self._c = sqlite3.connect(caminho)
        self._c.execute("PRAGMA foreign_keys = ON")
        colunas = [c[1] for c in self._c.execute("PRAGMA table_info(apuracao)")]
        if colunas and "dia" not in colunas:
            raise RuntimeError("Banco criado por versão anterior do sistema: crie outro e importe as notas novamente.")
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
        """Devolve o usuário ou None. Cinco falhas em 15 minutos suspendem a entrada.

        Tentativa feita durante a suspensão não renova o prazo.
        """
        email = email.strip().lower()[:200]
        desde = (datetime.now(timezone.utc) - JANELA).isoformat(timespec="seconds")
        with self._c:
            self._c.execute("DELETE FROM falha_entrada WHERE em < ?", (desde,))
            falhas = self._c.execute("SELECT COUNT(*) FROM falha_entrada WHERE email = ?", (email,)).fetchone()[0]
            linha = self._c.execute("SELECT id, senha FROM usuario WHERE email = ? AND ativo = 1", (email,)).fetchone()
            certa = check_password_hash(linha[1] if linha else _FALSA, senha)
            if falhas >= TENTATIVAS or not linha or not certa:
                if falhas < TENTATIVAS:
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

    def _gravar(self, dados, praticado, op, resultado):
        textos = (json.dumps(x, ensure_ascii=False, default=str)
                  for x in (dados, praticado, resultado.como_dict(), auditar(resultado, praticado)))
        return self._c.execute(
            "INSERT INTO apuracao (escritorio_id, chave, dia, mes, feita_em, feita_por, operacao, praticado, resultado, auditoria) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)",
            (self._e, chave(dados), chave_do_dia(op), op.pagamento.data.isoformat()[:7], _agora(), self._p, *textos)).lastrowid

    def _lote(self, notas, catalogo):
        """Apura o lote com as notas já gravadas do mesmo dia, que são refeitas se a soma mudar a conclusão delas."""
        self.substituidas = []
        novas = {chave(dados): (dados, praticado) for dados, praticado in notas}
        dias = dict.fromkeys(chave_do_dia(montar(dados)) for dados, _ in notas)
        for c in novas:
            # Nota corrigida pode ter saído de outro dia, cuja soma também muda.
            antiga = self._c.execute("SELECT dia, operacao FROM apuracao WHERE escritorio_id = ? AND chave = ? ORDER BY id DESC LIMIT 1", (self._e, c)).fetchone()
            if antiga:
                dias.setdefault(antiga[0])
                antes, agora = montar(_atual(json.loads(antiga[1]))), montar(novas[c][0])
                if (antes.nota.emissao, antes.nota.valor_bruto) != (agora.nota.emissao, agora.nota.valor_bruto):
                    self.substituidas.append({"numero": agora.nota.numero, "prestador": agora.prestador.nome,
                                              "antes": (antes.nota.emissao, antes.nota.valor_bruto), "agora": (agora.nota.emissao, agora.nota.valor_bruto)})
        grupos = {d: [] for d in dias}
        for c, (dados, praticado) in novas.items():
            op = montar(dados)
            grupos[chave_do_dia(op)].append((c, dados, praticado, op, None))
        for d, grupo in grupos.items():
            gravadas = self._c.execute(
                f"SELECT {COLUNAS} FROM apuracao WHERE escritorio_id = ? AND dia = ? AND id = "
                "(SELECT MAX(a.id) FROM apuracao a WHERE a.escritorio_id = apuracao.escritorio_id AND a.chave = apuracao.chave) ORDER BY id", (self._e, d)).fetchall()
            for n in map(_apuracao, gravadas):
                if n["chave"] not in novas:
                    grupo.append((n["chave"], n["operacao"], n["praticado"], montar(n["operacao"]), n["resultado"]))
        numeros, refeitas = {}, 0
        for grupo in filter(None, grupos.values()):
            resultados = apurar_dia([(op, praticado) for _, _, praticado, op, _ in grupo], catalogo)
            for (c, dados, praticado, op, anterior), resultado in zip(grupo, resultados):
                if anterior and _soma(anterior, catalogo) == _soma(resultado.como_dict(), catalogo):
                    continue
                numero = self._gravar(dados, praticado, op, resultado)
                if anterior:
                    refeitas += 1
                else:
                    numeros[c] = (numero, resultado)
        return [numeros[c] for c in novas], refeitas

    def apurar(self, dados, catalogo, praticado=None):
        with self._c:
            ((numero, resultado),), _ = self._lote([(dados, praticado or {})], catalogo)
            self._acesso("apurar", numero)
        return numero, resultado

    def importar(self, notas, catalogo):
        """Grava todas as notas ou nenhuma. 

        `refeitas`: quantas notas anteriores a soma do dia obrigou a refazer.
        `substituidas`: notas que já existiam com outra data de emissão ou outro valor.
        """
        with self._c:
            gravadas, self.refeitas = self._lote(notas, catalogo)
            self._acesso(f"importar {len(gravadas)} nota(s)" + (f", refazer {self.refeitas} pela soma do dia" if self.refeitas else "")
                         + (f", substituir a(s) nota(s) {', '.join(s['numero'] for s in self.substituidas)}" if self.substituidas else ""))
        return [numero for numero, _ in gravadas]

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


def _soma(resultado, catalogo):
    return [[i[c] for c in SOMA] for i in resultado["itens"] if i["grupo"] in catalogo.grupos_somados]


def _apuracao(l):
    return {"numero": l[0], "feita_em": l[1], "feita_por": l[2], "operacao": _atual(json.loads(l[3])), "praticado": json.loads(l[4]),
            "resultado": json.loads(l[5]), "auditoria": json.loads(l[6]), "chave": l[7]}


def _atual(dados):
    """Lê a operação gravada por versão anterior. O registro não muda.

    Até a versão 0.3.1, um só campo dizia se o tomador era condomínio ou fundo.
    O "sim" não revela qual dos dois, e a nota fica com a informação faltante.
    """
    tomador = dados["tomador"]
    if "condominio_ou_fundo" in tomador:
        resposta = False if tomador["condominio_ou_fundo"] is False else None
        tomador = {c: v for c, v in tomador.items() if c != "condominio_ou_fundo"} | {"condominio": resposta, "fundo_de_investimento": resposta}
    return {**dados, "tomador": tomador}


def _agora():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
