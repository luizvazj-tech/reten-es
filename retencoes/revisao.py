"""Painel de consulta com as regras reais, para revisão, sem notas.

Só oferece a consulta e as regras, a quem tiver a senha. Nenhuma nota pode ser
importada, e o banco temporário guarda apenas o usuário e os acessos.
"""
import os
import secrets
import tempfile
from pathlib import Path

from .armazenamento import Banco
from .regras import CAMINHO
from .web import criar

EMAIL = "revisao@exemplo.invalid"


def aplicacao(senha=None, https=True):
    senha = senha or os.environ["RETENCOES_REVISAO_SENHA"]
    caminho = str(Path(tempfile.mkdtemp()) / "revisao.db")
    banco = Banco(caminho)
    banco.criar_usuario(banco.criar_escritorio("Revisão"), EMAIL, senha, "leitura")
    banco.fechar()
    return criar(caminho, CAMINHO, os.environ.get("RETENCOES_CHAVE") or secrets.token_hex(32), https=https, so_consulta=True)
