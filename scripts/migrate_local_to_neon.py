"""Substitui as tabelas do Neon pelos dados do Postgres local."""

from __future__ import annotations

import argparse
import sys

if __package__:
    from . import comum
else:
    import comum


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Substitui as tabelas do Neon pelos dados do Postgres local. "
            "Para apenas acrescentar o que falta, use append_missing_local_to_neon.py."
        )
    )
    parser.add_argument(
        "--local-url",
        default=comum.url_local_padrao(),
        help="Connection string do Postgres local. Padrao: LOCAL_DATABASE_URL.",
    )
    parser.add_argument(
        "--neon-url",
        default=comum.url_neon_padrao(),
        help="Connection string do Neon. Padrao: NEON_DATABASE_URL ou DATABASE_URL.",
    )
    parser.add_argument(
        "--substituir-tabelas-neon",
        "--substituir_tabelas_neon",
        "--replace-neon-tables",
        dest="replace_neon_tables",
        action="store_true",
        help="Confirma que os dados atuais do Neon serao trocados pelos locais.",
    )
    parser.add_argument(
        "--executar",
        "--yes",
        dest="yes",
        action="store_true",
        help="Executa a migracao. Sem isto, o script apenas mostra contagens.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if not args.neon_url:
        print("Erro: informe --neon-url ou defina NEON_DATABASE_URL.", file=sys.stderr)
        return 2

    local_url = comum.normalizar_url(args.local_url)
    neon_url = comum.normalizar_url(args.neon_url)
    try:
        comum.validar_urls(local_url, neon_url)
    except ValueError as erro:
        print(f"Erro: {erro}", file=sys.stderr)
        return 2

    local, neon = comum.criar_engine(local_url), comum.criar_engine(neon_url)
    print(f"Origem local: {comum.rotulo(local_url)}")
    print(f"Destino Neon: {comum.rotulo(neon_url)}\n")
    comum.imprimir_contagens("Contagens antes da migracao:", {"local": local, "neon": neon})

    if not args.yes:
        print(
            "\nDry run: nada foi alterado. Para substituir tudo no Neon, use "
            "--executar --substituir-tabelas-neon. Para acrescentar somente o que "
            "falta, rode scripts\\append_missing_local_to_neon.py --adicionar-dados."
        )
        return 0

    if not args.replace_neon_tables:
        print(
            "Erro: a migracao real exige tambem --substituir-tabelas-neon.",
            file=sys.stderr,
        )
        return 2

    print("\nCopiando dados do local para o Neon...")
    try:
        resultados = comum.substituir_tabelas(local, neon)
    except ValueError as erro:
        print(f"Erro: {erro}", file=sys.stderr)
        return 2
    for tabela, resultado in resultados.items():
        print(f"- {tabela}: {resultado}")
    print("\nMigracao completa.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
