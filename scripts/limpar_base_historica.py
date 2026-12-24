"""Remove da base histórica as cargas repetidas que contam em dobro.

Cargas antigas comparavam a linha inteira com o banco. Bastava o percentual ou o
nome do contrato mudar para a mesma combinação entrar de novo.
"""

from __future__ import annotations

import argparse
import re
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd
from sqlalchemy import inspect, text
from sqlalchemy.engine import Connection

RAIZ = Path(__file__).resolve().parents[1]
for pasta in (RAIZ / "Python", RAIZ / "Importacoes"):
    if str(pasta) not in sys.path:
        sys.path.insert(0, str(pasta))

from dashboard.carga import (  # noqa: E402
    REGRA_BASE_HISTORICA,
    formatar_inteiro,
    inserir_linhas,
    ler_csv_importacao,
)
from dashboard.database import get_db_target_label, get_engine  # noqa: E402
from importacao_historico_manutencao import (  # noqa: E402
    ARQUIVO_CSV,
    COLUNAS_DESTINO,
    PREENCHER_COMPETENCIA_SQL,
    TABELA,
    preparar_dados,
)

PREFIXO_BACKUP = f"{TABELA}_backup_"


def linhas_da_ultima_carga(banco: pd.DataFrame) -> pd.Series:
    """Marca, em cada combinação, as linhas da carga mais recente.

    Uma carga ocupa ids seguidos dentro do mês. A mesma combinação pode aparecer
    mais de uma vez no próprio arquivo, então são mantidas tantas linhas quantas
    ela já teve em uma única carga.
    """
    linhas = pd.DataFrame(
        {
            "id": banco["id"],
            "combinacao": pd.factorize(REGRA_BASE_HISTORICA.chaves(banco))[0],
            "mes": pd.factorize(banco["data_competencia"])[0],
            "frota": banco["frota"],
            "qtd": banco["qtd"],
            "percentual": pd.to_numeric(banco["percentual"], errors="coerce"),
        }
    ).sort_values(["mes", "id"])
    linhas["carga"] = linhas.groupby("mes")["id"].diff().ne(1).cumsum()
    superada = _quantidade_superada(linhas)

    # Primeiro sai a copia da mesma linha; depois, os valores antigos.
    niveis = (["combinacao", "frota", "qtd"], ["combinacao"])
    limites = []
    for nivel in niveis:
        por_carga = linhas.groupby([*nivel, "carga"])["id"].transform("size")
        limites.append(por_carga.groupby([linhas[c] for c in nivel]).transform("max"))

    linhas = linhas[~superada].sort_values("id", ascending=False)
    for nivel, limite in zip(niveis, limites, strict=True):
        linhas = linhas[linhas.groupby(nivel).cumcount().lt(limite.loc[linhas.index])]

    return banco["id"].isin(linhas["id"])


def _quantidade_superada(linhas: pd.DataFrame) -> pd.Series:
    """Quantidades das cargas que gravaram 0,05 no lugar de 5,19%.

    Quando o mês foi recarregado com a escala certa, elas estão todas repetidas,
    inclusive as de equipamentos que mudaram de código entre uma carga e outra.
    """
    com_qtd = linhas["qtd"].gt(0) & linhas["frota"].gt(0)
    fracao = linhas["qtd"] / linhas["frota"].where(com_qtd)
    percentual = linhas["percentual"]
    em_fracao = (percentual - fracao).abs().lt((percentual - fracao * 100).abs())
    carga_em_fracao = (
        em_fracao.astype(float)
        .where(com_qtd)
        .groupby(linhas["carga"])
        .transform("mean")
        .gt(0.5)
    )
    ultima_certa = (
        linhas["id"]
        .where(com_qtd & ~carga_em_fracao)
        .groupby(linhas["mes"])
        .transform("max")
    )
    return com_qtd & carga_em_fracao & linhas["id"].lt(ultima_certa)


def planejar(
    banco: pd.DataFrame,
    csv: pd.DataFrame,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Devolve a tabela limpa e as linhas que só o banco tem nos meses do CSV."""
    no_csv = REGRA_BASE_HISTORICA.chaves(banco).isin(REGRA_BASE_HISTORICA.chaves(csv))
    fora_do_csv = banco.loc[~no_csv]
    mantidas = fora_do_csv.loc[linhas_da_ultima_carga(fora_do_csv)]
    limpa = pd.concat([mantidas[COLUNAS_DESTINO], csv[COLUNAS_DESTINO]])
    so_no_banco = mantidas["data_competencia"].isin(csv["data_competencia"].unique())
    return (
        limpa.sort_values("data_competencia", kind="stable", ignore_index=True),
        mantidas.loc[so_no_banco],
    )


def imprimir_comparacao(antes: pd.DataFrame, depois: pd.DataFrame) -> None:
    def por_ano(dados: pd.DataFrame) -> pd.DataFrame:
        anos = pd.to_datetime(dados["data_competencia"]).dt.year
        return dados.groupby(anos).agg(linhas=("qtd", "size"), qtd=("qtd", "sum"))

    tabela = pd.concat(
        [por_ano(antes).add_suffix("_antes"), por_ano(depois).add_suffix("_depois")],
        axis="columns",
    )
    tabela = tabela.fillna(0).astype(int)
    tabela.loc["Total"] = tabela.sum()
    print(f"{'Ano':>6} {'Linhas':>18} {'Quantidade':>22}")
    for ano, linha in tabela.iterrows():
        linhas = f"{formatar_inteiro(linha.linhas_antes)} -> {formatar_inteiro(linha.linhas_depois)}"
        qtd = f"{formatar_inteiro(linha.qtd_antes)} -> {formatar_inteiro(linha.qtd_depois)}"
        print(f"{ano:>6} {linhas:>18} {qtd:>22}")


def limpar(conn: Connection, csv: pd.DataFrame, executar: bool) -> str | None:
    """Mostra o antes e depois e, com ``executar``, grava. Devolve o nome do backup."""
    conn.execute(text(f"LOCK TABLE public.{TABELA} IN SHARE ROW EXCLUSIVE MODE"))
    conn.execute(text(PREENCHER_COMPETENCIA_SQL))
    banco = pd.read_sql_query(text(f"SELECT * FROM public.{TABELA} ORDER BY id"), conn)
    limpa, so_no_banco = planejar(banco, csv)
    imprimir_comparacao(banco, limpa)

    if not so_no_banco.empty:
        print(
            f"\n{len(so_no_banco)} linhas existem só no banco, em meses que o CSV também "
            "tem. Elas foram mantidas; confira se faltam no CSV:"
        )
        for (mes, equipamento), grupo in so_no_banco.groupby(
            ["data_competencia", "equipamento"]
        ):
            print(f"- {mes:%m/%Y} {equipamento}: {len(grupo)} linhas, qtd {grupo.qtd.sum()}")

    if not executar:
        return None

    backup = f"{PREFIXO_BACKUP}{datetime.now():%Y%m%d_%H%M%S}"
    conn.execute(text(f"CREATE TABLE public.{backup} AS TABLE public.{TABELA}"))
    # Regravar tudo deixa cada mes em um bloco de ids seguidos: uma segunda execucao
    # reconhece uma carga so e nao remove mais nada.
    conn.execute(text(f"DELETE FROM public.{TABELA}"))
    inserir_linhas(conn, TABELA, limpa)
    return backup


def restaurar(conn: Connection, backup: str) -> int:
    if not re.fullmatch(rf"{PREFIXO_BACKUP}\d{{8}}_\d{{6}}", backup):
        raise ValueError(f"Nome de backup inválido: {backup}")
    if not inspect(conn).has_table(backup, schema="public"):
        raise ValueError(f"O backup {backup} não existe neste banco.")

    conn.execute(text(f"LOCK TABLE public.{TABELA} IN SHARE ROW EXCLUSIVE MODE"))
    conn.execute(text(f"DELETE FROM public.{TABELA}"))
    return conn.execute(
        text(f"INSERT INTO public.{TABELA} SELECT * FROM public.{backup}")
    ).rowcount


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Remove as cargas repetidas de base_historica_manutencao. As combinacoes "
            "do CSV ficam iguais ao CSV; as demais ficam com a carga mais recente."
        )
    )
    parser.add_argument("--csv", type=Path, default=ARQUIVO_CSV)
    acao = parser.add_mutually_exclusive_group()
    acao.add_argument(
        "--executar",
        action="store_true",
        help="Grava a limpeza, com backup. Sem isto, apenas mostra o antes e depois.",
    )
    acao.add_argument(
        "--restaurar",
        metavar="TABELA_BACKUP",
        help="Desfaz uma limpeza, devolvendo os dados do backup informado.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    print(f"Banco: {get_db_target_label()}\n")
    try:
        with get_engine().begin() as conn:
            if args.restaurar:
                total = restaurar(conn, args.restaurar)
                print(f"{formatar_inteiro(total)} linhas restauradas de {args.restaurar}.")
                return 0
            bruto, _ = ler_csv_importacao(args.csv)
            backup = limpar(conn, preparar_dados(bruto), args.executar)
            if backup is None:
                conn.rollback()
    except (ValueError, FileNotFoundError) as erro:
        print(f"Erro: {erro}", file=sys.stderr)
        return 2

    if backup is None:
        print("\nSimulação: nada foi alterado. Para gravar, use --executar.")
    else:
        print(
            f"\nLimpeza concluída. Backup: {backup}\n"
            f"Para desfazer: python scripts/limpar_base_historica.py --restaurar {backup}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
