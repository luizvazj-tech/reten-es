"""Demonstração com dados e regras fictícios.

O banco é temporário: tudo o que for importado some quando o serviço reinicia.
"""
import os
import secrets
import tempfile
from pathlib import Path

from .armazenamento import Banco
from .importacao import ler
from .regras import Catalogo
from .web import criar

DADOS = Path(__file__).parent / "dados"
EMAIL = "demo@exemplo.invalid"


def aplicacao(senha=None, https=True):
    senha = senha or os.environ["RETENCOES_DEMO_SENHA"]
    caminho = str(Path(tempfile.mkdtemp()) / "demonstracao.db")
    regras = DADOS / "demonstracao.json"
    banco, catalogo = Banco(caminho), Catalogo.carregar(regras)
    escritorio = banco.criar_escritorio("Escritório Fictício")
    banco.criar_usuario(escritorio, EMAIL, senha, "operador")
    notas = ler((DADOS / "demonstracao.csv").read_bytes(), catalogo.grupos)
    banco.escritorio(escritorio, EMAIL).importar(notas, catalogo)
    banco.fechar()
    return criar(caminho, regras, os.environ.get("RETENCOES_CHAVE") or secrets.token_hex(32), https=https)
