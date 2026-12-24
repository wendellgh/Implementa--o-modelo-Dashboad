import argparse
import sys
from datetime import date
from pathlib import Path

import pandas as pd
from sqlalchemy import bindparam, text
from sqlalchemy.engine import Connection

ARQUIVO_CSV = Path(__file__).with_name("Basehistorica.csv")
PYTHON_DIR = Path(__file__).resolve().parents[1] / "Python"
if str(PYTHON_DIR) not in sys.path:
    sys.path.insert(0, str(PYTHON_DIR))

from dashboard.carga import (
    REGRA_BASE_HISTORICA,
    ResultadoCarga,
    inserir_linhas,
    ler_csv_importacao,
    separar_ausentes,
)
from dashboard.database import garantir_ddl, get_db_target_label, get_engine

TABELA = "base_historica_manutencao"
MESES_PT = {
    "jan": 1,
    "fev": 2,
    "mar": 3,
    "abr": 4,
    "mai": 5,
    "jun": 6,
    "jul": 7,
    "ago": 8,
    "set": 9,
    "out": 10,
    "nov": 11,
    "dez": 12,
}

COLUNAS_CSV_ESPERADAS = [
    "DATA",
    "ID CONTRATO",
    "CONTRATO",
    "ID OPERADORA",
    "OPERADORA",
    "COD EQUIPAMENTO",
    "EQUIPAMENTO",
    "FROTA",
    "QTD",
    "%",
]

COLUNAS_DESTINO = [
    "data_ref",
    "data_competencia",
    "id_contrato",
    "contrato",
    "id_operadora",
    "operadora",
    "cod_equipamento",
    "equipamento",
    "frota",
    "qtd",
    "percentual",
]

RENOMEAR_COLUNAS = {
    "DATA": "data_ref",
    "ID CONTRATO": "id_contrato",
    "CONTRATO": "contrato",
    "ID OPERADORA": "id_operadora",
    "OPERADORA": "operadora",
    "COD EQUIPAMENTO": "cod_equipamento",
    "EQUIPAMENTO": "equipamento",
    "FROTA": "frota",
    "QTD": "qtd",
    "%": "percentual",
}

GARANTIR_COMPETENCIA_SQL = f"""
ALTER TABLE public.{TABELA}
    ADD COLUMN IF NOT EXISTS data_competencia date
"""

PREENCHER_COMPETENCIA_SQL = f"""
UPDATE public.{TABELA}
SET data_competencia = date_trunc('month', data_ref)::date
WHERE data_ref IS NOT NULL
  AND data_competencia IS DISTINCT FROM date_trunc('month', data_ref)::date
"""


def converter_datas(valores: pd.Series) -> pd.Series:
    texto = valores.fillna("").astype(str).str.strip().str.lower()
    datas = pd.to_datetime(texto, format="%d/%m/%Y", errors="coerce")

    pendentes = datas.isna() & texto.ne("")
    if pendentes.any():
        mes_ano = texto.loc[pendentes].str.extract(
            r"^(jan|fev|mar|abr|mai|jun|jul|ago|set|out|nov|dez)/(\d{2}|\d{4})$"
        )
        datas_mes_ano = pd.Series(pd.NaT, index=texto.loc[pendentes].index)
        linhas_mes_ano = mes_ano[0].notna()
        if linhas_mes_ano.any():
            anos = mes_ano.loc[linhas_mes_ano, 1].astype(int)
            anos = anos.where(anos >= 100, anos + 2000)
            datas_mes_ano.loc[linhas_mes_ano.index[linhas_mes_ano]] = pd.to_datetime(
                {
                    "year": anos,
                    "month": mes_ano.loc[linhas_mes_ano, 0].map(MESES_PT),
                    "day": 1,
                },
                errors="coerce",
            )

        datas.loc[pendentes] = datas_mes_ano

    pendentes = datas.isna() & texto.ne("")
    if pendentes.any():
        data_numerica = pd.to_numeric(texto.loc[pendentes], errors="coerce")
        datas.loc[pendentes] = pd.to_datetime(
            data_numerica,
            unit="D",
            origin="1899-12-30",
            errors="coerce",
        )

    pendentes = datas.isna() & texto.ne("")
    if pendentes.any():
        texto_com_ano = texto.loc[pendentes].str.contains(r"\d{4}", regex=True)
        if texto_com_ano.any():
            indices_com_ano = texto_com_ano.index[texto_com_ano]
            datas.loc[indices_com_ano] = pd.to_datetime(
                texto.loc[indices_com_ano],
                dayfirst=True,
                errors="coerce",
            )

    return datas.dt.date.where(datas.notna(), None)


def converter_para_competencia_mensal(valores: pd.Series) -> pd.Series:
    datas = pd.to_datetime(valores, errors="coerce")
    competencia = datas.dt.to_period("M").dt.to_timestamp()
    return competencia.dt.date.where(competencia.notna(), None)


def preparar_dados(bruto: pd.DataFrame) -> pd.DataFrame:
    faltantes = [
        coluna for coluna in COLUNAS_CSV_ESPERADAS if coluna not in bruto.columns
    ]
    if faltantes:
        raise ValueError(f"Colunas ausentes no CSV: {', '.join(faltantes)}")

    dados = bruto[COLUNAS_CSV_ESPERADAS].rename(columns=RENOMEAR_COLUNAS)
    dados["data_ref"] = converter_datas(dados["data_ref"])
    dados["data_competencia"] = converter_para_competencia_mensal(dados["data_ref"])

    dados["percentual"] = (
        dados["percentual"]
        .fillna("")
        .astype(str)
        .str.replace("%", "", regex=False)
        .str.replace(",", ".", regex=False)
        .str.strip()
    )
    dados["percentual"] = pd.to_numeric(dados["percentual"], errors="coerce")

    dados["frota"] = pd.to_numeric(
        dados["frota"], errors="coerce"
    ).fillna(0).astype(int)
    dados["qtd"] = pd.to_numeric(
        dados["qtd"], errors="coerce"
    ).fillna(0).astype(int)

    for coluna in [
        "id_contrato",
        "contrato",
        "id_operadora",
        "operadora",
        "cod_equipamento",
        "equipamento",
    ]:
        dados[coluna] = dados[coluna].fillna("").astype(str).str.strip()

    return dados[COLUNAS_DESTINO]


def _somar_quantidade(conn: Connection, competencias: list[date] | None) -> int:
    if competencias is None:
        consulta, parametros = text(f"SELECT COALESCE(SUM(qtd), 0) FROM public.{TABELA}"), {}
    else:
        consulta = text(
            f"SELECT COALESCE(SUM(qtd), 0) FROM public.{TABELA} "
            "WHERE data_competencia IN :competencias"
        ).bindparams(bindparam("competencias", expanding=True))
        parametros = {"competencias": competencias}
    return int(conn.execute(consulta, parametros).scalar_one())


def carregar_csv(
    caminho_csv: Path,
    substituir_tabela: bool = False,
    substituir_periodos_csv: bool = False,
) -> ResultadoCarga:
    """Carrega o CSV em uma única transação: ou tudo é gravado, ou nada muda.

    A combinação de mês, contrato, operadora e equipamento identifica o registro.

    - ``substituir_periodos_csv``: troca as combinações do arquivo e mantém as que
      só existem no banco, como as digitadas na tela Entrada de Dados.
    - ``substituir_tabela``: apaga a tabela inteira antes de gravar.
    - nenhum dos dois: grava só as combinações que ainda não existem.
    """
    bruto, linhas_vazias = ler_csv_importacao(Path(caminho_csv))
    dados = preparar_dados(bruto)
    if dados.empty:
        raise ValueError(f"O arquivo {caminho_csv.name} não tem nenhuma linha para carregar.")

    sem_data = dados["data_ref"].isna()
    if sem_data.any():
        exemplos = ", ".join(bruto.loc[sem_data, "DATA"].unique()[:3])
        raise ValueError(
            f"{int(sem_data.sum())} linhas estão sem uma data válida (ex.: '{exemplos}'). "
            "Corrija o arquivo antes de carregar."
        )

    garantir_ddl("base_historica_competencia", GARANTIR_COMPETENCIA_SQL)
    competencias = None if substituir_tabela else sorted(dados["data_competencia"].unique())
    linhas_removidas = ja_existentes = divergentes = so_no_banco = 0
    with get_engine().begin() as conn:
        # Impede duas cargas ao mesmo tempo; as leituras do dashboard continuam.
        conn.execute(text(f"LOCK TABLE public.{TABELA} IN SHARE ROW EXCLUSIVE MODE"))
        conn.execute(text(PREENCHER_COMPETENCIA_SQL))
        total_antes = _somar_quantidade(conn, competencias)

        if substituir_tabela:
            linhas_removidas = conn.execute(text(f"DELETE FROM public.{TABELA}")).rowcount
        else:
            existentes = pd.read_sql_query(text(f"SELECT * FROM public.{TABELA}"), conn)
            if substituir_periodos_csv:
                chaves_banco = REGRA_BASE_HISTORICA.chaves(existentes)
                trocar = chaves_banco.isin(REGRA_BASE_HISTORICA.chaves(dados))
                nos_meses = existentes["data_competencia"].isin(competencias)
                so_no_banco = chaves_banco[nos_meses & ~trocar].nunique()
                linhas_removidas = conn.execute(
                    text(f"DELETE FROM public.{TABELA} WHERE id = ANY(:ids)"),
                    {"ids": existentes.loc[trocar, "id"].tolist()},
                ).rowcount
            else:
                ausentes = separar_ausentes(dados, existentes, REGRA_BASE_HISTORICA)
                dados = ausentes.dados
                ja_existentes = ausentes.ja_existentes
                divergentes = ausentes.combinacoes_divergentes

        inserir_linhas(conn, TABELA, dados)
        total_depois = _somar_quantidade(conn, competencias)

    return ResultadoCarga(
        linhas_inseridas=len(dados),
        linhas_removidas=linhas_removidas,
        linhas_ja_existentes=ja_existentes,
        combinacoes_divergentes=divergentes,
        combinacoes_so_no_banco=so_no_banco,
        linhas_vazias=linhas_vazias,
        total_antes=total_antes,
        total_depois=total_depois,
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Importa Basehistorica.csv para base_historica_manutencao."
    )
    parser.add_argument(
        "--csv",
        type=Path,
        default=ARQUIVO_CSV,
        help=f"Caminho do CSV. Padrao: {ARQUIVO_CSV}",
    )
    modo = parser.add_mutually_exclusive_group(required=True)
    modo.add_argument(
        "--adicionar-dados",
        "--adicionar_dados",
        "--append",
        dest="append",
        action="store_true",
        help=(
            "Insere somente as combinacoes de mes, contrato, operadora e "
            "equipamento que ainda nao existem. Exemplo: use para adicionar Maio "
            "quando o banco ja tem dados ate Abril."
        ),
    )
    modo.add_argument(
        "--replace-table",
        action="store_true",
        help="Apaga public.base_historica_manutencao inteira antes da carga.",
    )
    modo.add_argument(
        "--replace-periods",
        action="store_true",
        help=(
            "Grava o que falta e corrige o que mudou nos meses do CSV. O que so "
            "existe no banco e mantido e contado no resultado."
        ),
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    print(f"Destino: {get_db_target_label()}")
    resultado = carregar_csv(
        args.csv,
        substituir_tabela=args.replace_table,
        substituir_periodos_csv=args.replace_periods,
    )
    print(resultado.resumo())
    if resultado.alerta():
        print(f"Atencao: {resultado.alerta()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
