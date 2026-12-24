"""Substitui os dados do Postgres local pelos dados do Neon."""

from __future__ import annotations

import argparse
import sys

from sqlalchemy.engine import URL

if __package__:
    from . import comum
else:
    import comum


def montar_url_por_partes(args: argparse.Namespace) -> str | None:
    partes = {
        "--db-host": args.db_host,
        "--db-name": args.db_name,
        "--db-user": args.db_user,
        "--db-password": args.db_password,
    }
    if not any(partes.values()):
        return None

    faltantes = [nome for nome, valor in partes.items() if not valor]
    if faltantes:
        raise ValueError(f"preencha tambem {', '.join(faltantes)} ou informe --neon-url.")

    return URL.create(
        drivername="postgresql+psycopg2",
        username=args.db_user,
        password=args.db_password,
        host=args.db_host,
        port=args.db_port,
        database=args.db_name,
        query={"sslmode": args.db_sslmode},
    ).render_as_string(hide_password=False)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Substitui os dados locais pelos dados do Neon. "
            "Use quando quiser espelhar o banco remoto no Postgres local."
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
    # Sem padrao vindo do .env: la, DB_HOST costuma ser o proprio banco local.
    parser.add_argument("--db-host", help="Alternativa a --neon-url, em partes.")
    parser.add_argument("--db-port", type=int, default=5432)
    parser.add_argument("--db-name")
    parser.add_argument("--db-user")
    parser.add_argument("--db-password")
    parser.add_argument("--db-sslmode", default="require")
    parser.add_argument(
        "--substituir-tabelas-local",
        "--substituir_tabelas_local",
        "--replace-local-tables",
        dest="replace_local_tables",
        action="store_true",
        help="Confirma que os dados locais atuais serao trocados pelos do Neon.",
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
    try:
        neon_url = montar_url_por_partes(args) or args.neon_url
        if not neon_url:
            raise ValueError("informe --neon-url ou defina NEON_DATABASE_URL no .env.")
        local_url = comum.normalizar_url(args.local_url)
        neon_url = comum.normalizar_url(neon_url)
        comum.validar_urls(local_url, neon_url)
    except ValueError as erro:
        print(f"Erro: {erro}", file=sys.stderr)
        return 2

    local, neon = comum.criar_engine(local_url), comum.criar_engine(neon_url)
    print(f"Origem Neon: {comum.rotulo(neon_url)}")
    print(f"Destino local: {comum.rotulo(local_url)}\n")
    comum.imprimir_contagens("Contagens antes da migracao:", {"neon": neon, "local": local})

    if not args.yes:
        print(
            "\nDry run: nada foi alterado. Para substituir tudo no local, use "
            "--executar --substituir-tabelas-local."
        )
        return 0

    if not args.replace_local_tables:
        print(
            "Erro: a migracao real exige tambem --substituir-tabelas-local.",
            file=sys.stderr,
        )
        return 2

    print("\nCopiando dados do Neon para o local...")
    try:
        resultados = comum.substituir_tabelas(neon, local)
    except ValueError as erro:
        print(f"Erro: {erro}", file=sys.stderr)
        return 2
    for tabela, resultado in resultados.items():
        print(f"- {tabela}: {resultado}")
    print("\nMigracao completa. O banco local agora reflete os dados do Neon.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
