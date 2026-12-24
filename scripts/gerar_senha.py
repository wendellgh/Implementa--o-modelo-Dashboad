"""Gera a linha do .env que troca a senha de um usuário do dashboard.

Uso: python scripts/gerar_senha.py admin
"""

from __future__ import annotations

import argparse
import getpass
import sys
from pathlib import Path

PYTHON_DIR = Path(__file__).resolve().parents[1] / "Python"
sys.path.insert(0, str(PYTHON_DIR))

from dashboard.config import USUARIOS_APP  # noqa: E402
from dashboard.senhas import gerar_hash_senha  # noqa: E402

TAMANHO_MINIMO_SENHA = 8


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("usuario", choices=sorted(USUARIOS_APP))
    usuario = parser.parse_args().usuario

    senha = getpass.getpass(f"Nova senha de '{usuario}': ")
    if len(senha) < TAMANHO_MINIMO_SENHA:
        print(
            f"Erro: use pelo menos {TAMANHO_MINIMO_SENHA} caracteres.",
            file=sys.stderr,
        )
        return 2
    if senha != getpass.getpass("Repita a senha: "):
        print("Erro: as senhas não conferem.", file=sys.stderr)
        return 2

    print("\nCole esta linha no .env da raiz e reinicie o dashboard:\n")
    print(f"DASHBOARD_SENHA_HASH_{usuario.upper()}={gerar_hash_senha(senha)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
