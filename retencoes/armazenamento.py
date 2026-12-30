"""Gravação por escritório.

Toda leitura e gravação exige o escritório e a pessoa responsável. Apurações
e acessos não admitem alteração nem exclusão pelo banco.
"""
import json
import sqlite3
from datetime import datetime, timezone

from .cadastros import operacao as montar
from .motor import apurar

ESQUEMA = """
CREATE TABLE IF NOT EXISTS escritorio (id INTEGER PRIMARY KEY, nome TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS apuracao (
    id INTEGER PRIMARY KEY, escritorio_id INTEGER NOT NULL REFERENCES escritorio(id),
    feita_em TEXT NOT NULL, feita_por TEXT NOT NULL, operacao TEXT NOT NULL, resultado TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS apuracao_escritorio ON apuracao(escritorio_id, id);
CREATE TABLE IF NOT EXISTS acesso (
    id INTEGER PRIMARY KEY, escritorio_id INTEGER NOT NULL REFERENCES escritorio(id),
    em TEXT NOT NULL, por TEXT NOT NULL, acao TEXT NOT NULL, apuracao_id INTEGER);
""" + "".join(
    f"CREATE TRIGGER IF NOT EXISTS {t}_{o} BEFORE {o} ON {t} BEGIN SELECT RAISE(ABORT, 'registro inalterável'); END;\n"
    for t in ("apuracao", "acesso") for o in ("UPDATE", "DELETE"))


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

    def apurar(self, dados, catalogo):
        resultado = apurar(montar(dados), catalogo)
        with self._c:
            numero = self._c.execute(
                "INSERT INTO apuracao (escritorio_id, feita_em, feita_por, operacao, resultado) VALUES (?,?,?,?,?)",
                (self._e, _agora(), self._p, json.dumps(dados, ensure_ascii=False, default=str),
                 json.dumps(resultado.como_dict(), ensure_ascii=False))).lastrowid
            self._acesso("apurar", numero)
        return numero, resultado

    def consultar(self, numero):
        linha = self._c.execute(
            "SELECT feita_em, feita_por, operacao, resultado FROM apuracao WHERE id = ? AND escritorio_id = ?",
            (numero, self._e)).fetchone()
        with self._c:
            self._acesso("consultar" if linha else "consulta_negada", numero)
        if not linha:
            raise LookupError("Apuração não encontrada.")
        return {"numero": numero, "feita_em": linha[0], "feita_por": linha[1],
                "operacao": json.loads(linha[2]), "resultado": json.loads(linha[3])}

    def acessos(self):
        return self._c.execute("SELECT em, por, acao, apuracao_id FROM acesso WHERE escritorio_id = ? ORDER BY id", (self._e,)).fetchall()


def _agora():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
