"""Leitura e gravação do CSV bruto da DESTBOAD."""

from __future__ import annotations

import io
import os
from datetime import date
from pathlib import Path
from uuid import uuid4

import pandas as pd

from dashboard.utils_otimizacoes import aplicar_em_valores_unicos

ORACLE_DIR = Path(__file__).resolve().parent
CSV_DESTBOAD_BRUTO = ORACLE_DIR / "saida_oracle_destboad.csv"
ENCODING_CSV = "utf-8-sig"
COLUNA_ABERTURA = "ABERTURA_OS"


class ArquivoDestboadError(ValueError):
    """O CSV bruto está danificado ou não permite a operação pedida."""


def gravar_csv_atomico(
    df: pd.DataFrame,
    caminho: str | Path,
    **opcoes_csv: object,
) -> Path:
    """Grava em um arquivo temporário e só no fim troca pelo definitivo.

    Se a gravação falhar no meio, o arquivo anterior continua intacto.
    """
    destino = Path(caminho)
    destino.parent.mkdir(parents=True, exist_ok=True)
    temporario = destino.with_name(f"{destino.name}.{uuid4().hex}.tmp")
    try:
        with temporario.open("w", encoding=ENCODING_CSV, newline="") as arquivo:
            df.to_csv(arquivo, index=False, **opcoes_csv)
            arquivo.flush()
            os.fsync(arquivo.fileno())
        os.replace(temporario, destino)
    except PermissionError as erro:
        raise ArquivoDestboadError(
            f"Não foi possível substituir {destino.name}. Se o arquivo estiver "
            "aberto no Excel, feche-o e tente de novo."
        ) from erro
    finally:
        temporario.unlink(missing_ok=True)

    return destino


def ler_csv_destboad(caminho: str | Path = CSV_DESTBOAD_BRUTO) -> pd.DataFrame:
    """Lê todas as colunas como texto; campos vazios viram ``""``."""
    arquivo = Path(caminho)
    if not arquivo.is_file():
        raise FileNotFoundError(f"Arquivo Oracle não encontrado: {arquivo}")

    danificado = (
        f"O arquivo {arquivo.name} está danificado. Faça uma consulta ao Oracle sem "
        "o filtro de data para gerá-lo de novo."
    )
    conteudo = arquivo.read_bytes()
    # Uma falha de disco deixa trechos zerados no meio do arquivo. Nem sempre o
    # leitor de CSV reclama, e as linhas perdidas sumiriam dos totais em silêncio.
    if b"\0" in conteudo:
        raise ArquivoDestboadError(danificado)

    cabecalho = conteudo.split(b"\n", 1)[0]
    separador = ";" if cabecalho.count(b";") > cabecalho.count(b",") else ","
    try:
        return pd.read_csv(
            io.BytesIO(conteudo),
            sep=separador,
            encoding=ENCODING_CSV,
            dtype=str,
            keep_default_na=False,
            low_memory=False,
        )
    except (
        pd.errors.ParserError,
        pd.errors.EmptyDataError,
        UnicodeDecodeError,
    ) as erro:
        raise ArquivoDestboadError(f"{danificado} Detalhe: {erro}") from erro


def _converter_abertura(valores: pd.Series) -> pd.Series:
    return pd.to_datetime(
        valores.str.strip(),
        format="mixed",
        dayfirst=True,
        errors="coerce",
    )


def _como_texto(df: pd.DataFrame) -> pd.DataFrame:
    """Aplica a mesma conversão que a gravação e a leitura do CSV fariam."""
    return pd.read_csv(
        io.StringIO(df.to_csv(index=False)),
        dtype=str,
        keep_default_na=False,
        low_memory=False,
    )


def mesclar_com_historico(
    novos: pd.DataFrame,
    historico: pd.DataFrame,
    data_inicio: date,
) -> pd.DataFrame:
    """Troca, no histórico, as OS abertas desde ``data_inicio`` pelas consultadas agora."""
    novos = _como_texto(novos)
    novos.columns = [str(coluna).strip().upper() for coluna in novos.columns]
    colunas_historico = [str(coluna).strip().upper() for coluna in historico.columns]

    if set(novos.columns) != set(colunas_historico) or COLUNA_ABERTURA not in novos:
        raise ArquivoDestboadError(
            "As colunas do Oracle são diferentes das do histórico salvo. Faça uma "
            "consulta sem o filtro de data para refazer o arquivo."
        )

    novos = novos[colunas_historico].set_axis(historico.columns, axis="columns")
    abertura = aplicar_em_valores_unicos(
        historico.iloc[:, colunas_historico.index(COLUNA_ABERTURA)],
        _converter_abertura,
    )
    # Sem data de abertura válida, a linha nunca volta numa consulta filtrada.
    manter = abertura.isna() | abertura.lt(pd.Timestamp(data_inicio))
    return pd.concat([historico.loc[manter], novos], ignore_index=True)
