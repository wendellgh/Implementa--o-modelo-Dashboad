from __future__ import annotations

import argparse
import sys
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
from sqlalchemy import bindparam, text
from sqlalchemy.engine import Connection

PYTHON_DIR = Path(__file__).resolve().parents[1]
if str(PYTHON_DIR) not in sys.path:
    sys.path.insert(0, str(PYTHON_DIR))

from dashboard.carga import (
    REGRA_SERVICOS_EXECUTADOS,
    ResultadoCarga,
    inserir_linhas,
    ler_csv_importacao,
    separar_ausentes,
)
from dashboard.pracas import enriquecer_dataframe_pracas
from dashboard.servicos_executados_schema import (
    ANO_DATA_MAXIMO,
    ANO_DATA_MINIMO,
    COLUNAS_SERVICOS_EXECUTADOS,
    GARANTIR_TABELA_SERVICOS_SQL,
    competencia_mensal_date,
    converter_datas_servicos,
    normalizar_servicos_executados,
)
from dashboard.utils_otimizacoes import normalizar_coluna_texto
from Oracle.arquivo_destboad import (
    CSV_DESTBOAD_BRUTO,
    ORACLE_DIR,
    gravar_csv_atomico,
    ler_csv_destboad,
)

CSV_SERVICOS_EXECUTADOS = ORACLE_DIR / "servicos_executados.csv"
TABELA_DESTINO = "servicos_executados"
FUSO_HORARIO_APLICACAO = ZoneInfo("America/Sao_Paulo")

COLUNAS_DESTINO = COLUNAS_SERVICOS_EXECUTADOS

PREENCHER_COMPETENCIA_SQL = f"""
UPDATE public.{TABELA_DESTINO}
SET "DATA_COMPETENCIA" = date_trunc(
    'month',
    CASE
        WHEN trim("DATA") ~ '^[0-9]{{2}}/[0-9]{{2}}/[0-9]{{4}}$'
            THEN to_date(trim("DATA"), 'DD/MM/YYYY')
        WHEN trim("DATA") ~ '^[0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}}$'
            THEN trim("DATA")::date
        ELSE NULL
    END
)::date
WHERE "DATA_COMPETENCIA" IS NULL
  AND trim("DATA") <> '';
"""

# O Oracle usa codigos so com numeros (000059); os CSVs externos, letras e numeros
# (COT1). E o que permite trocar os meses de uma origem sem apagar a outra.
CODIGO_ORACLE_REGEX = "^[0-9]+$"
EH_CODIGO_ORACLE_SQL = f"""(COALESCE(trim("ID_CONTRATO"), '') ~ '{CODIGO_ORACLE_REGEX}')"""

QUANTIDADE_SQL = """
CASE
    WHEN trim("QTD_SERVICO") ~ '^[0-9]+([.,][0-9]+)?$'
        THEN replace(trim("QTD_SERVICO"), ',', '.')::numeric
    ELSE 0
END
"""

COLUNAS_ORACLE_MINIMAS = [
    "COD_CLIETE",
    "NOME",
    "PRODUTO",
    "SERVICO_EXEC",
    "ABA_QUANT",
]


def _normalizar_colunas(df: pd.DataFrame) -> pd.DataFrame:
    df_normalizado = df.copy()
    df_normalizado.columns = [
        str(coluna).strip().upper() for coluna in df_normalizado.columns
    ]
    return df_normalizado


def _texto(df: pd.DataFrame, coluna: str, padrao: str = "") -> pd.Series:
    if coluna not in df.columns:
        return pd.Series(padrao, index=df.index, dtype="object")

    return df[coluna].fillna(padrao).astype(str).str.strip()


def _primeira_coluna_preenchida(
    df: pd.DataFrame,
    colunas: list[str],
    padrao: str = "",
) -> pd.Series:
    resultado = pd.Series(padrao, index=df.index, dtype="object")

    for coluna in colunas:
        if coluna not in df.columns:
            continue

        valores = _texto(df, coluna)
        resultado = resultado.where(resultado.astype(str).str.strip().ne(""), valores)

    return resultado


def _datas_mes_ano(df: pd.DataFrame) -> pd.Series:
    if "MES" not in df.columns or "ANO" not in df.columns:
        return pd.Series(pd.NaT, index=df.index, dtype="datetime64[ns]")

    mes = pd.to_numeric(_texto(df, "MES"), errors="coerce")
    ano = pd.to_numeric(_texto(df, "ANO"), errors="coerce")
    valores_validos = (
        mes.between(1, 12)
        & ano.between(ANO_DATA_MINIMO, ANO_DATA_MAXIMO)
    )

    data_texto = pd.Series("", index=df.index, dtype="object")
    data_texto.loc[valores_validos] = (
        "01/"
        + mes.loc[valores_validos].astype("Int64").astype(str).str.zfill(2)
        + "/"
        + ano.loc[valores_validos].astype("Int64").astype(str)
    )

    return converter_datas_servicos(data_texto)


def _hoje() -> date:
    return datetime.now(FUSO_HORARIO_APLICACAO).date()


def _datas_servico(df: pd.DataFrame, hoje: date) -> pd.Series:
    """Data de fechamento da OS; na falta dela, a de abertura ou MES/ANO.

    Um fechamento no futuro é erro de digitação na origem. Usá-lo jogaria o
    serviço em um mês que ainda não existe, fora de todos os totais.
    """
    datas = pd.Series(pd.NaT, index=df.index, dtype="datetime64[ns]")

    if "FECHAMENTO_OS" in df.columns:
        fechamento = converter_datas_servicos(df["FECHAMENTO_OS"])
        datas = datas.fillna(fechamento.where(fechamento.le(pd.Timestamp(hoje))))
    if "ABERTURA_OS" in df.columns:
        datas = datas.fillna(converter_datas_servicos(df["ABERTURA_OS"]))

    return datas.fillna(_datas_mes_ano(df))


def _formatar_datas(datas: pd.Series) -> pd.Series:
    return datas.dt.strftime("%d/%m/%Y").where(datas.notna(), None)


def validar_colunas_destboad(df_destboad: pd.DataFrame) -> None:
    faltantes = [
        coluna for coluna in COLUNAS_ORACLE_MINIMAS if coluna not in df_destboad.columns
    ]
    if faltantes:
        raise ValueError(f"Colunas ausentes no CSV Oracle: {faltantes}")

    tem_data_os = "FECHAMENTO_OS" in df_destboad.columns or "ABERTURA_OS" in df_destboad.columns
    tem_mes_ano = "MES" in df_destboad.columns and "ANO" in df_destboad.columns
    if not tem_data_os and not tem_mes_ano:
        raise ValueError(
            "CSV Oracle sem coluna de data esperada. Informe FECHAMENTO_OS, "
            "ABERTURA_OS ou MES/ANO."
        )


def transformar_destboad_em_servicos_executados(
    df_destboad: pd.DataFrame,
    agrupar_por_mes: bool = True,
    hoje: date | None = None,
) -> pd.DataFrame:
    df_oracle = _normalizar_colunas(df_destboad)

    if df_oracle.empty:
        return pd.DataFrame(columns=COLUNAS_DESTINO)

    validar_colunas_destboad(df_oracle)

    quantidade = pd.to_numeric(
        _texto(df_oracle, "ABA_QUANT").str.replace(",", ".", regex=False),
        errors="coerce",
    ).fillna(0)

    datas = _datas_servico(df_oracle, hoje or _hoje())
    contrato_id = _texto(df_oracle, "COD_CLIETE")
    contrato = _texto(df_oracle, "NOME")

    df_servicos = pd.DataFrame(
        {
            "DATA": _formatar_datas(datas),
            "DATA_COMPETENCIA": _formatar_datas(
                datas.dt.to_period("M").dt.to_timestamp()
            ),
            "ID_CONTRATO": contrato_id,
            "CONTRATO": contrato,
            "ID_EQUIPAMENTO": _texto(df_oracle, "PRODUTO"),
            "EQUIPAMENTO": _primeira_coluna_preenchida(
                df_oracle,
                ["DESCRICAO", "SERIE_PRODUTO"],
            ),
            "ID_OPERADORA": contrato_id,
            "OPERADORA": contrato,
            "ID_SERVICO_EXECUTADO": _texto(df_oracle, "SERVICO_EXEC"),
            "SERVIC_EXECUTADO": _primeira_coluna_preenchida(
                df_oracle,
                ["ABA_DESCSE", "ABA_DESCRI", "AAG_DESCRI"],
            ),
            "QTD_SERVICO": quantidade,
            "PRACA": _texto(df_oracle, "A1_PRACA"),
        }
    )

    df_servicos = enriquecer_dataframe_pracas(
        df_servicos,
        coluna_praca="PRACA",
        coluna_nome_praca="NOME_PRACA",
        coluna_coordenacao="COORDENACAO",
    )

    df_servicos = df_servicos[
        df_servicos["ID_SERVICO_EXECUTADO"].str.strip().ne("")
        | df_servicos["SERVIC_EXECUTADO"].str.strip().ne("")
    ].copy()

    if agrupar_por_mes and not df_servicos.empty:
        colunas_agrupamento = [
            coluna for coluna in COLUNAS_DESTINO if coluna not in {"DATA", "QTD_SERVICO"}
        ]
        df_servicos = (
            df_servicos.groupby(colunas_agrupamento, dropna=False, as_index=False)
            .agg(QTD_SERVICO=("QTD_SERVICO", "sum"))
        )
        df_servicos["DATA"] = df_servicos["DATA_COMPETENCIA"]

    return normalizar_servicos_executados(df_servicos)


def salvar_servicos_executados_csv(
    df_servicos: pd.DataFrame,
    caminho_csv: str | Path = CSV_SERVICOS_EXECUTADOS,
) -> Path:
    return gravar_csv_atomico(
        normalizar_servicos_executados(df_servicos),
        caminho_csv,
        sep=";",
    )


def transformar_destboad_csv(
    caminho_entrada: str | Path = CSV_DESTBOAD_BRUTO,
    caminho_saida: str | Path = CSV_SERVICOS_EXECUTADOS,
    agrupar_por_mes: bool = True,
) -> tuple[Path, int]:
    df_destboad = ler_csv_destboad(caminho_entrada)
    df_servicos = transformar_destboad_em_servicos_executados(
        df_destboad,
        agrupar_por_mes=agrupar_por_mes,
    )
    caminho = salvar_servicos_executados_csv(df_servicos, caminho_saida)
    return caminho, len(df_servicos)


def quote_ident(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def obter_ultima_competencia_servicos() -> date | None:
    """Último mês com serviços no banco, sem contar datas no futuro."""
    from dashboard.database import get_engine

    with get_engine().connect() as conn:
        if conn.execute(
            text("SELECT to_regclass(:nome_tabela)"),
            {"nome_tabela": f"public.{TABELA_DESTINO}"},
        ).scalar() is None:
            return None

        return conn.execute(
            text(
                f"""
                SELECT MAX("DATA_COMPETENCIA")
                FROM public.{TABELA_DESTINO}
                WHERE "DATA_COMPETENCIA" <= :hoje
                """
            ),
            {"hoje": _hoje()},
        ).scalar()


def _ler_servicos_para_carga(caminho: Path) -> tuple[pd.DataFrame, int]:
    """Lê e padroniza o CSV; devolve também quantas linhas vazias descartou."""
    bruto, linhas_vazias = ler_csv_importacao(caminho)
    dados = normalizar_servicos_executados(bruto)
    if dados.empty:
        raise ValueError(f"O arquivo {caminho.name} não tem nenhuma linha para carregar.")

    for coluna in COLUNAS_DESTINO:
        dados[coluna] = normalizar_coluna_texto(dados[coluna])
    dados["DATA_COMPETENCIA"] = competencia_mensal_date(dados["DATA_COMPETENCIA"])

    sem_data = int(dados["DATA_COMPETENCIA"].isna().sum())
    if sem_data:
        raise ValueError(
            f"{sem_data} linhas de {caminho.name} estão sem uma data válida. "
            "Corrija o arquivo antes de carregar."
        )
    return dados, linhas_vazias


def _somar_quantidade(conn: Connection, condicao: str, parametros: dict) -> int:
    consulta = text(
        f"SELECT COALESCE(SUM({QUANTIDADE_SQL}), 0) "
        f"FROM public.{TABELA_DESTINO} WHERE {condicao}"
    )
    if "competencias" in parametros:
        consulta = consulta.bindparams(bindparam("competencias", expanding=True))
    return int(conn.execute(consulta, parametros).scalar_one())


def _competencias_por_origem(dados: pd.DataFrame) -> dict[bool, list[date]]:
    codigo_oracle = dados["ID_CONTRATO"].str.fullmatch(r"[0-9]+")
    return {
        bool(origem): sorted(grupo.unique())
        for origem, grupo in dados["DATA_COMPETENCIA"].groupby(codigo_oracle)
    }


def _apagar_competencias(
    conn: Connection,
    competencias_por_origem: dict[bool, list[date]],
) -> int:
    removidas = 0
    for codigo_oracle, competencias in competencias_por_origem.items():
        # Meses futuros do Oracle vieram de fechamentos digitados errado; a carga
        # atual ja coloca esses servicos no mes de abertura.
        condicao_futuro = 'OR "DATA_COMPETENCIA" > :hoje' if codigo_oracle else ""
        comando = text(
            f"""
            DELETE FROM public.{TABELA_DESTINO}
            WHERE {EH_CODIGO_ORACLE_SQL} = :codigo_oracle
              AND ("DATA_COMPETENCIA" IN :competencias {condicao_futuro})
            """
        ).bindparams(bindparam("competencias", expanding=True))
        parametros = {"codigo_oracle": codigo_oracle, "competencias": competencias}
        if codigo_oracle:
            parametros["hoje"] = _hoje()
        removidas += conn.execute(comando, parametros).rowcount

    return removidas


def carregar_servicos_executados_csv(
    caminho_csv: str | Path = CSV_SERVICOS_EXECUTADOS,
    substituir_tabela: bool = False,
    substituir_periodos_csv: bool = False,
) -> ResultadoCarga:
    """Carrega o CSV em uma única transação: ou tudo é gravado, ou nada muda.

    - ``substituir_periodos_csv``: troca os meses do arquivo, apenas da mesma origem.
    - ``substituir_tabela``: apaga a tabela inteira, de todas as origens.
    - nenhum dos dois: grava só as combinações que ainda não existem no banco.
    """
    dados, linhas_vazias = _ler_servicos_para_carga(Path(caminho_csv))

    from dashboard.database import garantir_ddl, get_engine

    garantir_ddl(TABELA_DESTINO, GARANTIR_TABELA_SERVICOS_SQL)
    competencias = sorted(dados["DATA_COMPETENCIA"].unique())
    if substituir_tabela:
        escopo, parametros = "TRUE", {}
    else:
        escopo, parametros = '"DATA_COMPETENCIA" IN :competencias', {
            "competencias": competencias
        }

    linhas_removidas = ja_existentes = divergentes = 0
    with get_engine().begin() as conn:
        # Impede duas cargas ao mesmo tempo; as leituras do dashboard continuam.
        conn.execute(
            text(f"LOCK TABLE public.{TABELA_DESTINO} IN SHARE ROW EXCLUSIVE MODE")
        )
        conn.execute(text(PREENCHER_COMPETENCIA_SQL))
        total_antes = _somar_quantidade(conn, escopo, parametros)

        if substituir_tabela:
            linhas_removidas = conn.execute(
                text(f"DELETE FROM public.{TABELA_DESTINO}")
            ).rowcount
        elif substituir_periodos_csv:
            linhas_removidas = _apagar_competencias(
                conn,
                _competencias_por_origem(dados),
            )
        else:
            existentes = pd.read_sql_query(
                text(f"SELECT * FROM public.{TABELA_DESTINO}"),
                conn,
            )
            ausentes = separar_ausentes(dados, existentes, REGRA_SERVICOS_EXECUTADOS)
            dados = ausentes.dados
            ja_existentes = ausentes.ja_existentes
            divergentes = ausentes.combinacoes_divergentes

        inserir_linhas(conn, TABELA_DESTINO, dados)
        total_depois = _somar_quantidade(conn, escopo, parametros)

    return ResultadoCarga(
        linhas_inseridas=len(dados),
        linhas_removidas=linhas_removidas,
        linhas_ja_existentes=ja_existentes,
        combinacoes_divergentes=divergentes,
        linhas_vazias=linhas_vazias,
        total_antes=total_antes,
        total_depois=total_depois,
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Exporta DESTBOAD do Oracle, gera CSV no formato servicos_executados "
            "e opcionalmente carrega a tabela PostgreSQL."
        )
    )
    parser.add_argument(
        "--from-csv",
        type=Path,
        help="Usa um CSV bruto ja existente e pula a consulta Oracle.",
    )
    parser.add_argument(
        "--raw-csv",
        type=Path,
        default=CSV_DESTBOAD_BRUTO,
        help=f"Caminho do CSV bruto DESTBOAD. Padrao: {CSV_DESTBOAD_BRUTO}",
    )
    parser.add_argument(
        "--target-csv",
        type=Path,
        default=CSV_SERVICOS_EXECUTADOS,
        help=f"Caminho do CSV final. Padrao: {CSV_SERVICOS_EXECUTADOS}",
    )
    parser.add_argument(
        "--sem-agrupar-mes",
        action="store_true",
        help="Mantem as linhas detalhadas do Oracle em vez de agregar por mes.",
    )
    parser.add_argument(
        "--load-db",
        action="store_true",
        help=(
            "Carrega o CSV final na tabela servicos_executados. Por padrao, "
            "substitui no banco os meses do arquivo (--replace-periods)."
        ),
    )
    modo_carga = parser.add_mutually_exclusive_group()
    modo_carga.add_argument(
        "--replace-periods",
        action="store_true",
        help=(
            "Substitui somente os meses presentes no CSV, preservando os dados de "
            "outras origens. Este ja e o padrao."
        ),
    )
    modo_carga.add_argument(
        "--adicionar-dados",
        "--adicionar_dados",
        "--append",
        dest="append",
        action="store_true",
        help=(
            "Insere somente as combinacoes que ainda nao existem no banco. "
            "Quantidades que mudaram na origem nao sao atualizadas."
        ),
    )
    modo_carga.add_argument(
        "--replace-table",
        action="store_true",
        help=(
            "Apaga public.servicos_executados inteira antes da carga, inclusive "
            "os dados de CSVs externos."
        ),
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()

    if args.from_csv:
        csv_bruto = Path(args.from_csv)
        print(f"Usando CSV bruto existente: {csv_bruto}")
    else:
        from Oracle.repositorio_oracle import atualizar_destboad_csv

        atualizacao = atualizar_destboad_csv(args.raw_csv)
        csv_bruto = atualizacao.caminho
        print(f"CSV bruto Oracle salvo em: {csv_bruto}")

    csv_servicos, total_servicos = transformar_destboad_csv(
        csv_bruto,
        args.target_csv,
        agrupar_por_mes=not args.sem_agrupar_mes,
    )
    print(f"CSV servicos_executados salvo em: {csv_servicos}")
    print(f"Linhas prontas para carga: {total_servicos}")

    if args.load_db:
        from dashboard.database import get_db_target_label

        print(f"Destino: {get_db_target_label()}")
        resultado = carregar_servicos_executados_csv(
            csv_servicos,
            substituir_tabela=args.replace_table,
            substituir_periodos_csv=not args.replace_table and not args.append,
        )
        print(resultado.resumo())
        if resultado.alerta():
            print(f"Atencao: {resultado.alerta()}")
    else:
        print("Carga no banco nao executada. Use --load-db para carregar a tabela.")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
