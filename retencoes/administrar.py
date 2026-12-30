"""Comandos do responsável técnico: criar acesso e abrir a demonstração."""
import argparse
import getpass
import os
import secrets
import tempfile
from pathlib import Path

from .armazenamento import PERFIS, Banco

DADOS = Path(__file__).parent / "dados"


def main():
    p = argparse.ArgumentParser(prog="python3 -m retencoes.administrar")
    s = p.add_subparsers(dest="comando", required=True)
    novo = s.add_parser("criar-acesso", help="cria escritório, se preciso, e usuário")
    novo.add_argument("email")
    novo.add_argument("--perfil", choices=PERFIS, default="operador")
    onde = novo.add_mutually_exclusive_group(required=True)
    onde.add_argument("--novo-escritorio", metavar="NOME")
    onde.add_argument("--escritorio", type=int, metavar="NUMERO")
    s.add_parser("demonstracao", help="abre o sistema com dados fictícios em banco temporário")
    a = p.parse_args()
    if a.comando == "criar-acesso":
        banco = Banco(os.environ.get("RETENCOES_BANCO", "retencoes.db"))
        senha = getpass.getpass("Senha (mínimo de 12 caracteres): ")
        numero = a.escritorio or banco.criar_escritorio(a.novo_escritorio)
        banco.criar_usuario(numero, a.email, senha, a.perfil)
        print(f"Acesso criado no escritório {numero}.")
        return
    from .importacao import ler
    from .regras import Catalogo
    from .web import criar
    regras = DADOS / "demonstracao.json"
    with tempfile.TemporaryDirectory() as pasta:
        caminho, senha = f"{pasta}/demo.db", secrets.token_urlsafe(12)
        banco, catalogo = Banco(caminho), Catalogo.carregar(regras)
        escritorio = banco.criar_escritorio("Escritório Fictício")
        banco.criar_usuario(escritorio, "demo@exemplo.invalid", senha, "operador")
        notas = ler((DADOS / "demonstracao.csv").read_bytes(), catalogo.grupos)
        banco.escritorio(escritorio, "demo@exemplo.invalid").importar(notas, catalogo)
        banco.fechar()
        print(f"Entre com demo@exemplo.invalid e a senha {senha}", flush=True)
        criar(caminho, regras, secrets.token_hex(32), https=False).run(port=5000)


if __name__ == "__main__":
    main()
