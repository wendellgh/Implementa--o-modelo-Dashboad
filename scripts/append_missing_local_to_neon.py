"""Acrescenta no Neon o que existe no Postgres local e ainda falta lá."""

from __future__ import annotations

import argparse
import sys

import pandas as pd
from sqlalchemy import text
from sqlalchemy.engine import Connection

if __package__:
    from . import comum
else:
    import comum

from dashboard.carga import (
    REGRA_BASE_HISTORICA,
    REGRA_SERVICOS_EXECUTADOS,
    LinhasAusentes,
    inserir_linhas,
    separar_ausentes,
)

REGRAS = {
    comum.TABELA_BASE_HISTORICA: REGRA_BASE_HISTORICA,
    comum.TABELA_SERVICOS: REGRA_SERVICOS_EXECUTADOS,
}


def ler_tabela(conn: Connection, tabela: str) -> pd.DataFrame:
    # O id e proprio de cada banco: o Neon gera o dele para as linhas novas.
    return pd.read_sql_query(text(f"SELECT * FROM public.{tabela}"), conn).drop(
        columns="id",
        errors="ignore",
    )


def planejar(local: Connection, neon: Connection) -> dict[str, LinhasAusentes]:
    return {
        tabela: separar_ausentes(ler_tabela(local, tabela), ler_tabela(neon, tabela), regra)
        for tabela, regra in REGRAS.items()
    }


def imprimir_plano(plano: dict[str, LinhasAusentes]) -> None:
    for tabela, ausentes in plano.items():
        print(
            f"- {tabela}: adicionar={len(ausentes.dados)} "
            f"ja_existentes={ausentes.ja_existentes} "
            f"com_outra_quantidade={ausentes.combinacoes_divergentes}"
        )
    if any(ausentes.combinacoes_divergentes for ausentes in plano.values()):
        print(
            "Combinacoes com outra quantidade nao sao alteradas. Para igualar os "
            "bancos, use migrate_local_to_neon.py."
        )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Adiciona no Neon as linhas que existem no Postgres local, "
            "mas ainda nao existem no Neon. Nao apaga nem substitui dados."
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
        "--adicionar-dados",
        "--adicionar_dados",
        "--executar",
        "--yes",
        dest="yes",
        action="store_true",
        help="Executa a adicao. Sem isto, apenas mostra o que seria inserido.",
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

    if not args.yes:
        with local.connect() as conn_local, neon.connect() as conn_neon:
            imprimir_plano(planejar(conn_local, conn_neon))
        print("\nDry run: nada foi alterado. Para inserir, use --adicionar-dados.")
        return 0

    comum.garantir_schema(neon)
    with local.connect() as conn_local, neon.begin() as conn_neon:
        plano = planejar(conn_local, conn_neon)
        imprimir_plano(plano)
        for tabela, ausentes in plano.items():
            inserir_linhas(conn_neon, tabela, ausentes.dados)
        print(f"- {comum.TABELA_OS_FILIAL}: {comum.copiar_os_filial(conn_local, conn_neon)}")
        comum.sincronizar_ids(conn_neon)

    print("\nConcluido. Os dados que ja estavam no Neon foram preservados.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
