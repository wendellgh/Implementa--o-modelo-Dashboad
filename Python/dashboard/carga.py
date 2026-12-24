"""Regras comuns às cargas de CSV no banco."""

from __future__ import annotations

import io
from dataclasses import dataclass
from pathlib import Path

import pandas as pd
from sqlalchemy.engine import Connection

from dashboard.utils_otimizacoes import (
    aplicar_em_valores_unicos,
    formatar_inteiro,
    normalizar_coluna_texto,
    normalizar_texto_busca,
)

# latin1 aceita qualquer byte e por isso fica por ultimo.
ENCODINGS_CSV = ("utf-8-sig", "cp1252", "latin1")


@dataclass(frozen=True)
class RegraChave:
    """Como reconhecer que duas linhas falam do mesmo registro.

    ``dimensoes`` liga cada código ao seu nome. O nome só entra na chave quando o
    código falta: a grafia muda de uma carga para outra (Transfacil/TRANSFACIL).
    ``medidas`` ficam fora da chave: comparar a linha inteira faz uma quantidade
    corrigida entrar como linha nova e contar em dobro.
    """

    datas: tuple[str, ...]
    dimensoes: dict[str, str]
    medidas: tuple[str, ...]

    def montar_chave(self, dados: pd.DataFrame) -> pd.DataFrame:
        chave = {coluna: normalizar_coluna_texto(dados[coluna]) for coluna in self.datas}
        for coluna_codigo, coluna_nome in self.dimensoes.items():
            codigo = normalizar_coluna_texto(dados[coluna_codigo]).str.upper()
            nome = aplicar_em_valores_unicos(
                normalizar_coluna_texto(dados[coluna_nome]),
                lambda unicos: unicos.map(normalizar_texto_busca),
            )
            chave[coluna_codigo] = codigo.where(codigo.ne(""), nome)
        return pd.DataFrame(chave, index=dados.index)

    def chaves(self, dados: pd.DataFrame) -> pd.MultiIndex:
        return pd.MultiIndex.from_frame(self.montar_chave(dados))

    def montar_medidas(self, dados: pd.DataFrame) -> pd.DataFrame:
        return pd.DataFrame(
            {
                coluna: pd.to_numeric(
                    normalizar_coluna_texto(dados[coluna]).str.replace(",", "."),
                    errors="coerce",
                ).fillna(0)
                for coluna in self.medidas
            },
            index=dados.index,
        )


REGRA_SERVICOS_EXECUTADOS = RegraChave(
    datas=("DATA_COMPETENCIA", "DATA"),
    dimensoes={
        "ID_CONTRATO": "CONTRATO",
        "ID_EQUIPAMENTO": "EQUIPAMENTO",
        "ID_OPERADORA": "OPERADORA",
        "ID_SERVICO_EXECUTADO": "SERVIC_EXECUTADO",
    },
    medidas=("QTD_SERVICO",),
)
REGRA_BASE_HISTORICA = RegraChave(
    datas=("data_competencia",),
    dimensoes={
        "id_contrato": "contrato",
        "id_operadora": "operadora",
        "cod_equipamento": "equipamento",
    },
    medidas=("frota", "qtd"),
)


@dataclass(frozen=True)
class LinhasAusentes:
    """Linhas que podem entrar no banco sem contar nada em dobro."""

    dados: pd.DataFrame
    ja_existentes: int
    combinacoes_divergentes: int


def separar_ausentes(
    dados: pd.DataFrame,
    existentes: pd.DataFrame,
    regra: RegraChave,
) -> LinhasAusentes:
    """Separa as linhas de ``dados`` cuja chave ainda não existe no banco."""
    chave_dados = regra.montar_chave(dados)
    chave_banco = regra.montar_chave(existentes)
    ja_existe = pd.Series(
        pd.MultiIndex.from_frame(chave_dados).isin(
            pd.MultiIndex.from_frame(chave_banco)
        ),
        index=dados.index,
    )

    def somar(origem: pd.DataFrame, chave: pd.DataFrame) -> pd.DataFrame:
        medidas = regra.montar_medidas(origem)
        return medidas.groupby([chave[coluna] for coluna in chave]).sum()

    no_arquivo = somar(dados.loc[ja_existe], chave_dados.loc[ja_existe])
    no_banco = somar(existentes, chave_banco).reindex(no_arquivo.index)
    return LinhasAusentes(
        dados=dados.loc[~ja_existe],
        ja_existentes=int(ja_existe.sum()),
        combinacoes_divergentes=int(no_arquivo.ne(no_banco).any(axis=1).sum()),
    )


@dataclass(frozen=True)
class ResultadoCarga:
    """O que uma carga mudou. Os totais somam a quantidade dos meses do arquivo."""

    linhas_inseridas: int
    linhas_removidas: int = 0
    linhas_ja_existentes: int = 0
    combinacoes_divergentes: int = 0
    combinacoes_so_no_banco: int = 0
    linhas_vazias: int = 0
    total_antes: int = 0
    total_depois: int = 0

    def resumo(self) -> str:
        partes = [f"{formatar_inteiro(self.linhas_inseridas)} linhas gravadas"]
        if self.linhas_removidas:
            partes.append(
                f"{formatar_inteiro(self.linhas_removidas)} antigas substituídas"
            )
        if self.linhas_ja_existentes:
            partes.append(
                f"{formatar_inteiro(self.linhas_ja_existentes)} já existiam no banco"
            )
        if self.linhas_vazias:
            partes.append(f"{formatar_inteiro(self.linhas_vazias)} vazias ignoradas")

        return (
            f"{', '.join(partes)}. Quantidade total nos meses do arquivo: "
            f"{formatar_inteiro(self.total_antes)} antes, "
            f"{formatar_inteiro(self.total_depois)} depois."
        )

    def alerta(self) -> str | None:
        partes = []
        if self.combinacoes_divergentes:
            partes.append(
                f"{formatar_inteiro(self.combinacoes_divergentes)} combinações do "
                "arquivo já estão no banco com outra quantidade e não foram alteradas. "
                "Para corrigi-las, use o modo de atualização."
            )
        if self.combinacoes_so_no_banco:
            partes.append(
                f"{formatar_inteiro(self.combinacoes_so_no_banco)} combinações desses "
                "meses existem só no banco e foram mantidas. Confira se faltam no arquivo."
            )
        return " ".join(partes) or None


def inserir_linhas(conn: Connection, tabela: str, dados: pd.DataFrame) -> None:
    """Grava com COPY, dentro da transação de ``conn``.

    Com 50 mil linhas leva 0,3 s, contra 9 s do INSERT, e em banco remoto a
    diferença é maior.
    """
    arquivo = io.StringIO()
    # O marcador separa o nulo do texto vazio, que o CSV escreveria do mesmo jeito.
    dados.to_csv(arquivo, index=False, header=False, na_rep=r"\N")
    arquivo.seek(0)
    colunas = ", ".join(f'"{coluna}"' for coluna in dados.columns)
    with conn.connection.cursor() as cursor:
        cursor.copy_expert(
            f"COPY public.{tabela} ({colunas}) "
            r"FROM STDIN WITH (FORMAT csv, NULL '\N')",
            arquivo,
        )


def ler_csv_importacao(caminho: Path) -> tuple[pd.DataFrame, int]:
    """Lê um CSV com ``;`` como texto e descarta as linhas vazias.

    Devolve também a quantidade descartada: planilhas exportadas costumam trazer
    milhares de linhas só com os separadores.
    """
    if not caminho.is_file():
        raise FileNotFoundError(f"Arquivo não encontrado: {caminho}")

    conteudo = caminho.read_bytes()
    if b"\0" in conteudo:
        raise ValueError(
            f"O arquivo {caminho.name} está danificado (tem trechos zerados). "
            "Gere-o de novo antes de carregar."
        )

    # O arquivo inteiro e decodificado: testar so as primeiras linhas escolheria a
    # codificacao errada quando o primeiro acento aparece mais adiante.
    for encoding in ENCODINGS_CSV:
        try:
            texto = conteudo.decode(encoding)
            break
        except UnicodeDecodeError:
            continue

    bruto = pd.read_csv(
        io.StringIO(texto),
        sep=";",
        dtype=str,
        keep_default_na=False,
        low_memory=False,
    )
    bruto.columns = bruto.columns.str.strip()
    vazias = bruto.apply(lambda coluna: coluna.str.strip()).eq("").all(axis=1)
    return bruto.loc[~vazias].reset_index(drop=True), int(vazias.sum())
