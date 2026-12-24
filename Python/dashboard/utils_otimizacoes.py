"""Funções reutilizadas pelos módulos do dashboard."""

import re
import unicodedata
from collections.abc import Callable

import pandas as pd

NOMES_MESES = {
    "curto": (
        "Jan", "Fev", "Mar", "Abr", "Mai", "Jun",
        "Jul", "Ago", "Set", "Out", "Nov", "Dez",
    ),
    "longo": (
        "JANEIRO", "FEVEREIRO", "MARÇO", "ABRIL", "MAIO", "JUNHO",
        "JULHO", "AGOSTO", "SETEMBRO", "OUTUBRO", "NOVEMBRO", "DEZEMBRO",
    ),
}


def formatar_inteiro(valor: int) -> str:
    """Separa os milhares com ponto: ``1.234.567``."""
    return f"{valor:,}".replace(",", ".")


def normalizar_coluna_texto(series: pd.Series) -> pd.Series:
    """Preenche vazios, converte para texto e remove espaços das bordas."""
    return series.fillna("").astype(str).str.strip()


def aplicar_em_valores_unicos(
    valores: pd.Series,
    funcao: Callable[[pd.Series], pd.Series],
) -> pd.Series:
    """Aplica ``funcao`` uma vez por valor distinto e devolve a série completa.

    As bases têm centenas de milhares de linhas, mas poucos milhares de datas,
    contratos e praças diferentes.
    """
    codigos, unicos = pd.factorize(valores, use_na_sentinel=False)
    resultado = funcao(pd.Series(unicos))
    return pd.Series(
        resultado.to_numpy()[codigos],
        index=valores.index,
        name=valores.name,
        dtype=resultado.dtype,
    )


def formatar_mes(data_mes: pd.Timestamp, formato: str = "curto") -> str:
    """Formata o mês em português: ``Jan/22`` (curto) ou ``JANEIRO/22`` (longo)."""
    data_mes = pd.Timestamp(data_mes)
    return f"{NOMES_MESES[formato][data_mes.month - 1]}/{data_mes:%y}"


def serie_meses_formatada(series: pd.Series, formato: str = "curto") -> pd.Series:
    return series.apply(lambda mes: formatar_mes(mes, formato))


def calcular_percentual_seguro(
    numerador: pd.Series,
    denominador: pd.Series,
    decimais: int = 2,
    fill_value: float = 0.0,
) -> pd.Series:
    """Calcula o percentual linha a linha, com ``fill_value`` onde o divisor é zero."""
    resultado = pd.Series(fill_value, index=numerador.index, dtype=float)
    mask = denominador != 0

    if mask.any():
        resultado.loc[mask] = (
            numerador.loc[mask] / denominador.loc[mask] * 100
        ).round(decimais)

    return resultado


def remover_acentos(texto: str) -> str:
    return "".join(
        caractere
        for caractere in unicodedata.normalize("NFKD", texto)
        if not unicodedata.combining(caractere)
    )


def normalizar_texto_busca(valor: object) -> str:
    """Maiúsculas, sem acentos e com qualquer pontuação trocada por um espaço."""
    texto = remover_acentos(str(valor or "").strip().upper())
    return " ".join(re.sub(r"[^A-Z0-9]+", " ", texto).split())


def compactar_texto_busca(valor: object) -> str:
    return normalizar_texto_busca(valor).replace(" ", "")


def cachear_normalizacoes(textos: list[str]) -> dict[str, str]:
    return {texto: normalizar_texto_busca(texto) for texto in textos}
