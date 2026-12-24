import json
import re
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

import pandas as pd

from Oracle.arquivo_destboad import (
    CSV_DESTBOAD_BRUTO,
    ORACLE_DIR,
    ArquivoDestboadError,
    gravar_csv_atomico,
    ler_csv_destboad,
    mesclar_com_historico,
)
from Oracle.conexao_oracle import get_oracle_engine
from Oracle.consultas_oracle import (
    QUERY_DESTBOAD,
    QUERY_DESTBOAD_COM_FILTRO_ABERTURA_OS,
    QUERY_OS_BHZ,
    QUERY_OS_NO_PERIODO,
)

DEFAULT_OS_BHZ_CSV = ORACLE_DIR / "saida_oracle_os_bhz.csv"

COMANDOS_BLOQUEADOS_REGEX = re.compile(
    r"\b(insert|update|delete|drop|alter|truncate|merge|create|grant|revoke)\b"
)


@dataclass(frozen=True)
class AtualizacaoDestboad:
    """Base completa gravada no CSV e quantos registros vieram da consulta."""

    caminho: Path
    dados: pd.DataFrame
    registros_consultados: int


def validar_select(sql: str) -> None:
    sql_limpo = sql.strip().lower()

    if not sql_limpo.startswith("select"):
        raise ValueError(
            "Somente consultas SELECT sao permitidas no Oracle."
        )

    comando = COMANDOS_BLOQUEADOS_REGEX.search(sql_limpo)
    if comando:
        raise ValueError(
            f"Comando bloqueado no Oracle: {comando.group(1)}"
        )


def limpar_registro(registro: dict) -> dict:
    registro_limpo = {}

    for chave, valor in registro.items():
        if isinstance(valor, str):
            registro_limpo[chave] = valor.strip()
        else:
            registro_limpo[chave] = valor

    return registro_limpo


def limpar_dataframe(df: pd.DataFrame) -> pd.DataFrame:
    df_limpo = df.copy()

    for coluna in df_limpo.select_dtypes(include=["string"]).columns:
        df_limpo[coluna] = df_limpo[coluna].str.strip()
    for coluna in df_limpo.select_dtypes(include=["object"]).columns:
        df_limpo[coluna] = df_limpo[coluna].map(
            lambda valor: valor.strip() if isinstance(valor, str) else valor
        )

    return df_limpo


def _normalizar_data_oracle(
    valor: date | datetime,
) -> str:

    if isinstance(valor, datetime):
        valor = valor.date()

    return valor.strftime("%Y%m%d")


def _montar_consulta_destboad(
    data_inicio: date | datetime | None = None,
) -> tuple[str, dict[str, object] | None]:

    if data_inicio is None:
        return QUERY_DESTBOAD, None

    return (
        QUERY_DESTBOAD_COM_FILTRO_ABERTURA_OS,
        {
            "data_inicio": _normalizar_data_oracle(data_inicio)
        },
    )


def consultar_oracle_dataframe(
    sql: str,
    params: dict[str, object] | None = None,
) -> pd.DataFrame:

    validar_select(sql)

    with get_oracle_engine().connect() as conexao:
        df = pd.read_sql(
            sql,
            conexao,
            params=params,
        )

    return df if df.empty else limpar_dataframe(df)


def consultar_oracle_json(
    sql: str,
    params: dict[str, object] | None = None,
) -> list[dict]:

    df = consultar_oracle_dataframe(
        sql,
        params=params,
    )

    if df.empty:
        return []

    json_texto = df.to_json(
        orient="records",
        date_format="iso",
        force_ascii=False,
    )

    resultado = json.loads(json_texto)

    return [
        limpar_registro(item)
        for item in resultado
    ]


def consultar_destboad_json(
    data_inicio: date | datetime | None = None,
) -> list[dict]:

    sql, params = _montar_consulta_destboad(data_inicio)

    return consultar_oracle_json(
        sql,
        params=params,
    )


def consultar_destboad_dataframe(
    data_inicio: date | datetime | None = None,
) -> pd.DataFrame:

    sql, params = _montar_consulta_destboad(data_inicio)

    return consultar_oracle_dataframe(
        sql,
        params=params,
    )


def consultar_os_no_periodo_dataframe(
    data_inicio: date | datetime,
    data_fim: date | datetime,
) -> pd.DataFrame:

    params = {
        "data_inicio": _normalizar_data_oracle(data_inicio),
        "data_fim": _normalizar_data_oracle(data_fim),
    }

    return consultar_oracle_dataframe(
        QUERY_OS_NO_PERIODO,
        params=params,
    )


def consultar_os_bhz_dataframe() -> pd.DataFrame:

    return consultar_oracle_dataframe(
        QUERY_OS_BHZ
    )


def atualizar_destboad_csv(
    caminho_saida: str | Path = CSV_DESTBOAD_BRUTO,
    data_inicio: date | datetime | None = None,
) -> AtualizacaoDestboad:
    """Consulta o Oracle e mantém no CSV a base completa.

    Com ``data_inicio``, o resultado é só um pedaço da base: ele substitui as OS
    do mesmo período no arquivo e preserva as anteriores. Sem registros, o arquivo
    atual não é alterado.
    """
    caminho = Path(caminho_saida)
    historico = None
    if data_inicio is not None:
        # Antes da consulta, que e demorada: sem historico, o filtro nao serve.
        if not caminho.is_file():
            raise ArquivoDestboadError(
                "Ainda não há uma base completa salva para receber só as OS novas. "
                "Faça a primeira consulta sem o filtro de data."
            )
        historico = ler_csv_destboad(caminho)

    novos = consultar_destboad_dataframe(data_inicio=data_inicio)
    if novos.empty:
        raise ArquivoDestboadError(
            "O Oracle não devolveu nenhuma OS para esta consulta. O arquivo e o "
            "banco foram mantidos como estavam."
        )

    dados = (
        novos
        if historico is None
        else mesclar_com_historico(novos, historico, data_inicio)
    )
    gravar_csv_atomico(dados, caminho)
    return AtualizacaoDestboad(
        caminho=caminho,
        dados=dados,
        registros_consultados=len(novos),
    )
