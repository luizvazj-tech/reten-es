"""Comandos do responsável técnico: criar acesso e abrir a demonstração."""
import argparse
import getpass
import os
import secrets

from .armazenamento import PERFIS, Banco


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
    from .demonstracao import EMAIL, aplicacao
    senha = secrets.token_urlsafe(12)
    print(f"Entre com {EMAIL} e a senha {senha}", flush=True)
    aplicacao(senha, https=False).run(port=5000)


if __name__ == "__main__":
    main()
