import pandas as pd
import streamlit as st
from Oracle.arquivo_destboad import CSV_DESTBOAD_BRUTO, ler_csv_destboad

from dashboard.config import (
    BASE_QUERY,
    BASE_QUERY_2,
    STATUS_ENCERRADO,
    STATUS_ORCAMENTO,
)
from dashboard.database import garantir_ddl, get_engine
from dashboard.pracas import enriquecer_dataframe_contratos, enriquecer_dataframe_pracas
from dashboard.servicos_executados_schema import (
    GARANTIR_TABELA_SERVICOS_SQL,
    converter_datas_servicos,
)
from dashboard.servicos_manutencao_filial import carregar_servicos_manutencao_filial
from dashboard.utils_otimizacoes import (
    calcular_percentual_seguro,
    normalizar_coluna_texto,
    normalizar_texto_busca,
    serie_meses_formatada,
)

ANO_MINIMO_COMPETENCIA = 1900
# Cargas feitas fora desta tela (linha de comando, outra instancia) aparecem no
# maximo depois deste intervalo.
VALIDADE_CACHE_BANCO = "30m"
PERIODOS_OS_EM_CACHE = 12
MOTIVO_ORCAMENTO_SEM_ITEM_BASE = "Orçamento sem item-base"
MOTIVO_PENDENCIA_ITEMIZACAO = "Pendência de itemização"

COLUNAS_LINHAS_OS_PERIODO = [
    "codigo_cliente",
    "cliente",
    "numero_os",
    "id_equipamento",
    "equipamento",
    "praca",
    "data_ref",
    "data_fechamento",
    "status",
    "aba_item",
    "aba_item_numero",
    "servico_executado",
    "descricao_servico",
    "qtd_servico",
    "data_competencia",
    "id_contrato",
    "contrato",
    "id_operadora",
    "operadora",
    "nome_praca",
    "coordenacao",
]

COLUNAS_OCORRENCIAS_OS = [
    "data_ref",
    "data_competencia",
    "contrato",
    "operadora",
    "equipamento",
    "praca",
    "nome_praca",
    "coordenacao",
    "status",
]

COLUNAS_OS_FORA_CRITERIO = [
    "codigo_cliente",
    "cliente",
    "numero_os",
    "id_equipamento",
    "equipamento",
    "praca",
    "data_ref",
    "data_fechamento",
    "status",
    "itens_encontrados",
    "servicos_executados",
    "descricoes_servicos",
    "quantidade_linhas",
    "motivo_exclusao",
    "data_competencia",
    "id_contrato",
    "contrato",
    "id_operadora",
    "operadora",
    "nome_praca",
    "coordenacao",
]
COLUNAS_TABELA_SERVICOS = {
    "DATA": "data_ref",
    "DATA_COMPETENCIA": "data_competencia",
    "ID_CONTRATO": "id_contrato",
    "CONTRATO": "contrato",
    "ID_EQUIPAMENTO": "id_equipamento",
    "EQUIPAMENTO": "equipamento",
    "ID_OPERADORA": "id_operadora",
    "OPERADORA": "operadora",
    "ID_SERVICO_EXECUTADO": "id_servico_executado",
    "SERVIC_EXECUTADO": "servico_executado",
    "QTD_SERVICO": "qtd_servico",
    "PRACA": "praca",
    "NOME_PRACA": "nome_praca",
    "COORDENACAO": "coordenacao",
}
COLUNAS_DETALHE_SERVICOS = [
    "id",
    "numero_os",
    "numero_serie",
    "defeito_reclamado",
    "defeito_encontrado",
    "solucao",
    "tecnico_responsavel",
    "criado_em",
]
COLUNAS_TEXTO_SERVICOS = [
    "id_contrato",
    "contrato",
    "id_operadora",
    "operadora",
    "id_equipamento",
    "equipamento",
    "id_servico_executado",
    "servico_executado",
    "praca",
    "nome_praca",
    "coordenacao",
    "numero_os",
    "numero_serie",
    "defeito_reclamado",
    "defeito_encontrado",
    "solucao",
    "tecnico_responsavel",
    "origem",
]


def _adicionar_colunas_competencia(
    df: pd.DataFrame,
    coluna_data: str = "data_ref",
) -> pd.DataFrame:
    if df.empty or coluna_data not in df.columns:
        return df

    competencia = _remover_datas_fora_do_intervalo(df[coluna_data])

    if "data_competencia" in df.columns:
        competencia_banco = _remover_datas_fora_do_intervalo(df["data_competencia"])
        competencia = competencia_banco.fillna(competencia)

    df["data_competencia"] = competencia.dt.to_period("M").dt.to_timestamp()
    df["ano_mes"] = pd.to_numeric(
        df["data_competencia"].dt.strftime("%Y%m"),
        errors="coerce",
    ).astype("Int64")
    df["mes_ano"] = df["data_competencia"].dt.strftime("%m/%Y").fillna("")

    return df


def _remover_datas_fora_do_intervalo(datas: pd.Series) -> pd.Series:
    datas = pd.to_datetime(datas, dayfirst=True, errors="coerce")
    ano = datas.dt.year
    return datas.where(ano.isna() | ano.ge(ANO_MINIMO_COMPETENCIA))


def _pontuar_nome_cadastral(valor: object) -> tuple[int, int, int, int]:
    texto = str(valor or "").strip()
    caracteres_invalidos = texto.count("?")
    caracteres_acentuados = sum(1 for caractere in texto if ord(caractere) > 127)
    caixa_mista = int(not texto.isupper())
    return (-caracteres_invalidos, caracteres_acentuados, caixa_mista, len(texto))


def _aplicar_nomes_canonicos_por_id(
    df: pd.DataFrame,
    coluna_id: str,
    coluna_nome: str,
) -> pd.DataFrame:
    if df.empty or coluna_id not in df.columns or coluna_nome not in df.columns:
        return df

    cadastros = pd.DataFrame(
        {
            "id": normalizar_coluna_texto(df[coluna_id]),
            "nome": normalizar_coluna_texto(df[coluna_nome]),
        }
    ).drop_duplicates()
    cadastros = cadastros[cadastros["id"].ne("") & cadastros["nome"].ne("")]
    nomes_por_id = {
        id_cadastro: max(nomes, key=_pontuar_nome_cadastral)
        for id_cadastro, nomes in cadastros.groupby("id")["nome"]
    }

    if nomes_por_id:
        df[coluna_nome] = df[coluna_id].map(nomes_por_id).fillna(df[coluna_nome])

    return df


def _preencher_pracas_por_contrato(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty or "contrato" not in df.columns:
        return df

    enriquecido_por_contrato = enriquecer_dataframe_contratos(
        df[["contrato"]].copy(),
        coluna_contrato="contrato",
        coluna_praca="praca",
        coluna_nome_praca="nome_praca",
        coluna_coordenacao="coordenacao",
    )

    resultado = df.copy()
    for coluna in ["praca", "nome_praca", "coordenacao"]:
        if coluna not in resultado.columns:
            resultado[coluna] = ""

        atual = resultado[coluna].fillna("").astype(str).str.strip()
        por_contrato = (
            enriquecido_por_contrato[coluna].fillna("").astype(str).str.strip()
        )
        resultado[coluna] = atual.where(atual.ne(""), por_contrato)

    return enriquecer_dataframe_pracas(
        resultado,
        coluna_praca="praca",
        coluna_nome_praca="nome_praca",
        coluna_coordenacao="coordenacao",
    )


def _obter_serie_competencia(df: pd.DataFrame) -> pd.Series:
    if "data_competencia" in df.columns:
        datas = _remover_datas_fora_do_intervalo(df["data_competencia"])
        return datas.dt.to_period("M").dt.to_timestamp()

    datas = _remover_datas_fora_do_intervalo(df["data_ref"])
    return datas.dt.to_period("M").dt.to_timestamp()


@st.cache_data(ttl=VALIDADE_CACHE_BANCO, show_spinner="Carregando base histórica...")
def carregar_base() -> pd.DataFrame:
    df = pd.read_sql(BASE_QUERY, get_engine())

    if df.empty:
        return df

    df["data_ref"] = _remover_datas_fora_do_intervalo(df["data_ref"])
    df = _adicionar_colunas_competencia(df)

    for coluna in ["qtd", "frota", "percentual"]:
        df[coluna] = pd.to_numeric(df[coluna], errors="coerce").fillna(0)

    for coluna in ["id_contrato", "contrato", "id_operadora", "operadora", "cod_equipamento", "equipamento"]:
        df[coluna] = df[coluna].fillna("").astype(str).str.strip()

    df = _aplicar_nomes_canonicos_por_id(df, "id_contrato", "contrato")
    df = _aplicar_nomes_canonicos_por_id(df, "id_operadora", "operadora")
    df = enriquecer_dataframe_contratos(
        df,
        coluna_contrato="contrato",
        coluna_praca="praca",
        coluna_nome_praca="nome_praca",
        coluna_coordenacao="coordenacao",
    )

    return df


def _preparar_dados_servicos(
    dados_servicos: pd.DataFrame,
    origem: str,
) -> pd.DataFrame:
    dados_servicos = dados_servicos.copy()
    dados_servicos["origem"] = origem

    for coluna in COLUNAS_DETALHE_SERVICOS:
        if coluna not in dados_servicos.columns:
            dados_servicos[coluna] = pd.NaT if coluna == "criado_em" else ""

    if dados_servicos.empty:
        return dados_servicos

    colunas_obrigatorias = ["data_ref", "servico_executado", "qtd_servico"]
    colunas_ausentes = [
        coluna for coluna in colunas_obrigatorias if coluna not in dados_servicos.columns
    ]
    if colunas_ausentes:
        raise KeyError(
            "Colunas ausentes na fonte de serviços executados: "
            f"{', '.join(colunas_ausentes)}. "
            f"Colunas retornadas: {', '.join(dados_servicos.columns)}"
        )

    dados_servicos["data_ref"] = converter_datas_servicos(dados_servicos["data_ref"])
    dados_servicos = _adicionar_colunas_competencia(dados_servicos)
    dados_servicos["qtd_servico"] = pd.to_numeric(
        dados_servicos["qtd_servico"],
        errors="coerce",
    ).fillna(0)

    for coluna in COLUNAS_TEXTO_SERVICOS:
        if coluna in dados_servicos.columns:
            dados_servicos[coluna] = (
                dados_servicos[coluna].fillna("").astype(str).str.strip()
            )

    dados_servicos = _aplicar_nomes_canonicos_por_id(
        dados_servicos,
        "id_contrato",
        "contrato",
    )
    dados_servicos = _aplicar_nomes_canonicos_por_id(
        dados_servicos,
        "id_operadora",
        "operadora",
    )
    dados_servicos = _aplicar_nomes_canonicos_por_id(
        dados_servicos,
        "id_equipamento",
        "equipamento",
    )
    dados_servicos = enriquecer_dataframe_pracas(
        dados_servicos,
        coluna_praca="praca",
        coluna_nome_praca="nome_praca",
        coluna_coordenacao="coordenacao",
    )
    return _preencher_pracas_por_contrato(dados_servicos)


@st.cache_data(ttl=VALIDADE_CACHE_BANCO, show_spinner="Carregando serviços executados...")
def carregar_servicos_executados_oracle() -> pd.DataFrame:
    garantir_ddl("servicos_executados", GARANTIR_TABELA_SERVICOS_SQL)
    dados_servicos = pd.read_sql(BASE_QUERY_2, get_engine())
    return _preparar_dados_servicos(dados_servicos, origem="Oracle")


@st.cache_data(ttl=VALIDADE_CACHE_BANCO, show_spinner=False)
def carregar_servicos_executados_manutencao_filial() -> pd.DataFrame:
    dados_servicos = carregar_servicos_manutencao_filial()
    return _preparar_dados_servicos(
        dados_servicos,
        origem="Manutenção Filial",
    )


def _combinar_fontes_servicos(*fontes: pd.DataFrame) -> pd.DataFrame:
    fontes_preenchidas = [fonte for fonte in fontes if not fonte.empty]
    if fontes_preenchidas:
        return pd.concat(fontes_preenchidas, ignore_index=True, sort=False)
    if fontes:
        return fontes[0].copy()
    return pd.DataFrame()


@st.cache_data(ttl=VALIDADE_CACHE_BANCO, show_spinner=False)
def carregar_base_outra_tabela() -> pd.DataFrame:
    fontes = (
        carregar_servicos_executados_oracle(),
        carregar_servicos_executados_manutencao_filial(),
    )
    return _combinar_fontes_servicos(*fontes)


@st.cache_data(max_entries=1, show_spinner="Separando os serviços por status...")
def _carregar_servicos_por_status_csv(
    caminho_csv: str,
    versao_arquivo: int,
) -> pd.DataFrame:
    from Oracle.servicos_executados_pipeline import (
        transformar_destboad_em_servicos_executados,
    )

    dados = carregar_destboad_bruto(caminho_csv, versao_arquivo)
    servicos = pd.concat(
        [
            transformar_destboad_em_servicos_executados(linhas).assign(status=status)
            for status, linhas in dados.groupby(dados["STATUS"].str.strip().str.upper())
        ],
        ignore_index=True,
    ).rename(columns=COLUNAS_TABELA_SERVICOS)
    return _preparar_dados_servicos(servicos, origem="Oracle")


def carregar_servicos_com_status() -> pd.DataFrame:
    """Serviços executados com o status da OS, que a tabela do banco não guarda.

    As linhas do Oracle vêm do CSV bruto. O que só existe no banco (CSV externo e
    manutenção filial) é serviço já feito e entra como encerrado.
    """
    if not CSV_DESTBOAD_BRUTO.is_file():
        raise FileNotFoundError(f"Arquivo Oracle não encontrado: {CSV_DESTBOAD_BRUTO}")

    do_banco = carregar_base_outra_tabela()
    veio_do_oracle = do_banco["origem"].eq("Oracle") & do_banco[
        "id_contrato"
    ].str.fullmatch(r"\d+")
    return _combinar_fontes_servicos(
        _carregar_servicos_por_status_csv(
            str(CSV_DESTBOAD_BRUTO),
            CSV_DESTBOAD_BRUTO.stat().st_mtime_ns,
        ),
        do_banco[~veio_do_oracle].assign(status=STATUS_ENCERRADO),
    )


def contar_orcamentos(df_os: pd.DataFrame, filtros: dict[str, object]) -> int:
    """OS em orçamento nos filtros da tela, qualquer que seja o status escolhido."""
    from dashboard.filters import aplicar_filtros

    return len(aplicar_filtros(df_os, {**filtros, "filtro_status": [STATUS_ORCAMENTO]}))


def _carregar_destboad_csv_dataframe(caminho_csv: str) -> pd.DataFrame:
    return ler_csv_destboad(caminho_csv)


@st.cache_resource(max_entries=1, show_spinner="Lendo o arquivo do Oracle...")
def carregar_destboad_bruto(caminho_csv: str, versao_arquivo: int) -> pd.DataFrame:
    """CSV bruto compartilhado por todas as páginas e sessões.

    O objeto não é copiado a cada uso: quem chama não pode alterá-lo.
    ``versao_arquivo`` faz parte da chave do cache e muda quando o arquivo é trocado.
    """
    _ = versao_arquivo
    dados = _carregar_destboad_csv_dataframe(caminho_csv)
    return dados.set_axis(
        [str(coluna).strip().upper() for coluna in dados.columns],
        axis="columns",
    )


def _primeiro_preenchido_por_os(dados: pd.DataFrame, chaves: list[str]) -> pd.DataFrame:
    """Primeiro valor não vazio de cada coluna de texto, por OS."""
    colunas = [
        "cliente",
        "id_equipamento",
        "equipamento",
        "praca",
        "id_contrato",
        "contrato",
        "id_operadora",
        "operadora",
        "nome_praca",
        "coordenacao",
    ]
    textos = dados[colunas].where(dados[colunas].ne(""))
    return textos.groupby([dados[chave] for chave in chaves]).first().fillna("")


def _juntar_distintos_por_os(
    dados: pd.DataFrame,
    chaves: list[str],
    coluna: str,
    separador: str,
) -> pd.Series:
    distintos = dados.loc[dados[coluna].ne(""), [*chaves, coluna]].drop_duplicates()
    return distintos.groupby(chaves, sort=False)[coluna].agg(separador.join)


def montar_os_fora_criterio(df_linhas_periodo: pd.DataFrame) -> pd.DataFrame:
    """Retorna uma linha por OS que não possui nenhum ABA_ITEM igual a 1."""
    vazio = pd.DataFrame(columns=COLUNAS_OS_FORA_CRITERIO)
    if df_linhas_periodo.empty:
        return vazio

    chaves = ["codigo_cliente", "numero_os"]
    item = pd.to_numeric(df_linhas_periodo["aba_item_numero"], errors="coerce")
    tem_item_base = item.eq(1).groupby(
        [df_linhas_periodo[chave] for chave in chaves]
    ).transform("any")
    dados = df_linhas_periodo.loc[~tem_item_base].copy()
    if dados.empty:
        return vazio

    for coluna in COLUNAS_LINHAS_OS_PERIODO:
        if coluna not in {
            "data_ref",
            "data_fechamento",
            "data_competencia",
            "aba_item_numero",
            "qtd_servico",
        }:
            dados[coluna] = normalizar_coluna_texto(dados[coluna])
    dados["aba_item_numero"] = item.loc[dados.index]

    status = dados["status"].map(normalizar_texto_busca)
    grupos = pd.DataFrame(
        {
            "tem_status": status.ne(""),
            "outro_status": ~status.isin(["", "ORCAMENTO"]),
            "tem_item": dados["aba_item"].ne(""),
        }
    ).groupby([dados[chave] for chave in chaves]).any()
    somente_orcamento = (
        grupos["tem_status"] & ~grupos["outro_status"] & ~grupos["tem_item"]
    )

    por_os = dados.groupby(chaves)
    itens_em_ordem = dados.sort_values(
        ["aba_item_numero", "aba_item"],
        na_position="last",
    )
    resultado = _primeiro_preenchido_por_os(dados, chaves).assign(
        data_ref=por_os["data_ref"].max(),
        data_fechamento=por_os["data_fechamento"].max(),
        status=_juntar_distintos_por_os(dados, chaves, "status", " | "),
        itens_encontrados=_juntar_distintos_por_os(
            itens_em_ordem, chaves, "aba_item", ", "
        ),
        servicos_executados=_juntar_distintos_por_os(
            dados, chaves, "servico_executado", " | "
        ),
        descricoes_servicos=_juntar_distintos_por_os(
            dados, chaves, "descricao_servico", " | "
        ),
        quantidade_linhas=por_os.size(),
        motivo_exclusao=somente_orcamento.map(
            {
                True: MOTIVO_ORCAMENTO_SEM_ITEM_BASE,
                False: MOTIVO_PENDENCIA_ITEMIZACAO,
            }
        ),
    )
    colunas_juntadas = [
        "status",
        "itens_encontrados",
        "servicos_executados",
        "descricoes_servicos",
    ]
    resultado[colunas_juntadas] = resultado[colunas_juntadas].fillna("")

    resultado = _adicionar_colunas_competencia(resultado.reset_index())
    return resultado.reindex(columns=COLUNAS_OS_FORA_CRITERIO).sort_values(
        ["motivo_exclusao", "data_ref", "numero_os"],
        ascending=[False, False, True],
        na_position="last",
    ).reset_index(drop=True)


@st.cache_data(max_entries=PERIODOS_OS_EM_CACHE, show_spinner="Carregando OS do período...")
def _carregar_linhas_os_no_periodo_csv(
    caminho_csv: str,
    versao_arquivo: int,
    data_inicio: object,
    data_fim: object,
) -> pd.DataFrame:
    return _montar_linhas_os_no_periodo(
        carregar_destboad_bruto(caminho_csv, versao_arquivo),
        data_inicio,
        data_fim,
    )


def _montar_linhas_os_no_periodo(
    dados: pd.DataFrame,
    data_inicio: object,
    data_fim: object,
) -> pd.DataFrame:

    colunas_obrigatorias = [
        "COD_CLIETE",
        "NOME",
        "OS",
        "PRODUTO",
        "ABERTURA_OS",
        "ABA_ITEM",
    ]
    colunas_ausentes = [
        coluna for coluna in colunas_obrigatorias if coluna not in dados.columns
    ]
    if colunas_ausentes:
        raise KeyError(
            "Colunas ausentes no arquivo saida_oracle_destboad.csv: "
            f"{', '.join(colunas_ausentes)}"
        )

    datas_abertura = converter_datas_servicos(dados["ABERTURA_OS"])
    inicio = pd.Timestamp(data_inicio)
    fim = pd.Timestamp(data_fim)
    dados = dados.loc[datas_abertura.between(inicio, fim)].copy()
    datas_abertura = datas_abertura.loc[dados.index]
    if dados.empty:
        return pd.DataFrame(columns=COLUNAS_LINHAS_OS_PERIODO)

    def texto_coluna(coluna: str) -> pd.Series:
        if coluna not in dados.columns:
            return pd.Series("", index=dados.index, dtype="object")
        return dados[coluna].fillna("").astype(str).str.strip()

    descricao = texto_coluna("DESCRICAO")
    serie_produto = texto_coluna("SERIE_PRODUTO")
    equipamento = descricao.where(descricao.ne(""), serie_produto)
    datas_fechamento = converter_datas_servicos(texto_coluna("FECHAMENTO_OS"))
    aba_item = texto_coluna("ABA_ITEM")

    resultado = pd.DataFrame(
        {
            "codigo_cliente": texto_coluna("COD_CLIETE"),
            "cliente": texto_coluna("NOME"),
            "numero_os": texto_coluna("OS"),
            "id_equipamento": texto_coluna("PRODUTO"),
            "equipamento": equipamento,
            "praca": texto_coluna("A1_PRACA"),
            "data_ref": datas_abertura,
            "data_fechamento": datas_fechamento,
            "status": texto_coluna("STATUS"),
            "aba_item": aba_item,
            "aba_item_numero": pd.to_numeric(aba_item, errors="coerce"),
            "servico_executado": texto_coluna("SERVICO_EXEC"),
            "descricao_servico": texto_coluna("ABA_DESCSE"),
            "qtd_servico": pd.to_numeric(
                texto_coluna("ABA_QUANT").str.replace(",", ".", regex=False),
                errors="coerce",
            ).fillna(0),
        }
    )

    resultado = _adicionar_colunas_competencia(resultado)
    resultado["id_contrato"] = resultado["codigo_cliente"]
    resultado["contrato"] = resultado["cliente"]
    resultado["id_operadora"] = resultado["codigo_cliente"]
    resultado["operadora"] = resultado["cliente"]
    resultado = resultado[
        resultado["cliente"].ne("") & resultado["numero_os"].ne("")
    ].copy()

    resultado = enriquecer_dataframe_pracas(
        resultado,
        coluna_praca="praca",
        coluna_nome_praca="nome_praca",
        coluna_coordenacao="coordenacao",
    )
    resultado = _preencher_pracas_por_contrato(resultado).reset_index(drop=True)
    return resultado.reindex(columns=COLUNAS_LINHAS_OS_PERIODO)


def _carregar_linhas_os_no_periodo(
    data_inicio: object,
    data_fim: object,
) -> pd.DataFrame:
    if not CSV_DESTBOAD_BRUTO.is_file():
        raise FileNotFoundError(f"Arquivo Oracle não encontrado: {CSV_DESTBOAD_BRUTO}")

    return _carregar_linhas_os_no_periodo_csv(
        str(CSV_DESTBOAD_BRUTO),
        CSV_DESTBOAD_BRUTO.stat().st_mtime_ns,
        data_inicio,
        data_fim,
    )


def carregar_os_no_periodo(
    data_inicio: object,
    data_fim: object,
) -> pd.DataFrame:
    linhas = _carregar_linhas_os_no_periodo(data_inicio, data_fim)
    return linhas.loc[linhas["aba_item_numero"].eq(1)].reset_index(drop=True)


@st.cache_data(max_entries=1, show_spinner="Carregando ocorrências de OS...")
def _carregar_os_e_servicos_csv(
    caminho_csv: str,
    versao_arquivo: int,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    linhas = _montar_linhas_os_no_periodo(
        carregar_destboad_bruto(caminho_csv, versao_arquivo),
        pd.Timestamp.min,
        pd.Timestamp.max,
    )
    # O Oracle nao informa a frota; as colunas existem so para reaproveitar os
    # agrupamentos da base historica.
    ocorrencias = (
        linhas.loc[linhas["aba_item_numero"].eq(1), COLUNAS_OCORRENCIAS_OS]
        .reset_index(drop=True)
        .assign(qtd=1, frota=0, percentual=0.0)
    )
    dimensoes = [c for c in COLUNAS_OCORRENCIAS_OS if c != "data_ref"]
    servicos = (
        linhas.drop(columns="servico_executado")
        .rename(columns={"descricao_servico": "servico_executado"})
        .groupby([*dimensoes, "servico_executado"], as_index=False)["qtd_servico"]
        .sum()
    )
    return ocorrencias, servicos


def carregar_os_e_servicos() -> tuple[pd.DataFrame, pd.DataFrame]:
    """OS e serviços do Oracle, com o status, no mês de abertura.

    A primeira tabela tem uma linha por ABA_ITEM = 1, no formato da base histórica.
    """
    if not CSV_DESTBOAD_BRUTO.is_file():
        raise FileNotFoundError(f"Arquivo Oracle não encontrado: {CSV_DESTBOAD_BRUTO}")

    return _carregar_os_e_servicos_csv(
        str(CSV_DESTBOAD_BRUTO),
        CSV_DESTBOAD_BRUTO.stat().st_mtime_ns,
    )


def carregar_os_fora_criterio_no_periodo(
    data_inicio: object,
    data_fim: object,
) -> pd.DataFrame:
    linhas = _carregar_linhas_os_no_periodo(data_inicio, data_fim)
    return montar_os_fora_criterio(linhas)


def _limpar_cache_os() -> None:
    carregar_destboad_bruto.clear()
    _carregar_linhas_os_no_periodo_csv.clear()
    _carregar_os_e_servicos_csv.clear()
    _carregar_servicos_por_status_csv.clear()


carregar_os_no_periodo.clear = _limpar_cache_os  # type: ignore[attr-defined]
carregar_os_fora_criterio_no_periodo.clear = _limpar_cache_os  # type: ignore[attr-defined]


def montar_os_por_cliente(df_filtrado: pd.DataFrame) -> pd.DataFrame:
    colunas = ["codigo_cliente", "cliente", "quantidade_os"]
    if df_filtrado.empty:
        return pd.DataFrame(columns=colunas)

    resultado = (
        df_filtrado.groupby(["codigo_cliente", "cliente"], as_index=False)
        .agg(quantidade_os=("numero_os", "size"))
        .sort_values(
            ["quantidade_os", "cliente"],
            ascending=[False, True],
        )
    )

    resultado["quantidade_os"] = resultado["quantidade_os"].astype(int)
    return resultado[colunas].reset_index(drop=True)


def limpar_cache_servicos_executados() -> None:
    carregar_servicos_executados_oracle.clear()
    carregar_servicos_executados_manutencao_filial.clear()
    carregar_base_outra_tabela.clear()
    carregar_os_no_periodo.clear()
    carregar_dimensao_pracas_servicos.clear()


@st.cache_data(ttl=VALIDADE_CACHE_BANCO, show_spinner=False)
def carregar_dimensao_pracas_servicos() -> pd.DataFrame:
    dados_servicos = carregar_base_outra_tabela()
    colunas = ["praca", "nome_praca", "coordenacao"]
    dimensao = dados_servicos.reindex(columns=colunas).copy()

    if dimensao.empty:
        return dimensao

    for coluna in colunas:
        dimensao[coluna] = dimensao[coluna].fillna("").astype(str).str.strip()

    dimensao = enriquecer_dataframe_pracas(
        dimensao,
        coluna_praca="praca",
        coluna_nome_praca="nome_praca",
        coluna_coordenacao="coordenacao",
    )

    return dimensao.drop_duplicates().reset_index(drop=True)


def montar_servicos_executados_por_tipo(df_filtrado: pd.DataFrame) -> pd.DataFrame:
    if df_filtrado.empty:
        return pd.DataFrame(columns=["servico_executado", "quantidade_servicos"])

    resumo = (
        df_filtrado[df_filtrado["servico_executado"].fillna("").str.strip().ne("")]
        .groupby("servico_executado", as_index=False)
        .agg(quantidade_servicos=("qtd_servico", "sum"))
        .sort_values("quantidade_servicos", ascending=False)
    )

    resumo["quantidade_servicos"] = resumo["quantidade_servicos"].astype(int)

    return resumo


def montar_resumo_equipamento(df_filtrado: pd.DataFrame) -> pd.DataFrame:
    if df_filtrado.empty:
        return pd.DataFrame(
            columns=[
                "equipamento",
                "total_qtd",
                "total_frota",
                "media_percentual",
                "percentual_recalculado",
            ]
        )

    resumo = (
        df_filtrado.groupby("equipamento", as_index=False)
        .agg(
            total_qtd=("qtd", "sum"),
            total_frota=("frota", "sum"),
            media_percentual=("percentual", "mean"),
        )
        .sort_values("equipamento")
    )

    # Vetorizado: 50x mais rápido que .apply(axis=1)
    resumo["percentual_recalculado"] = calcular_percentual_seguro(
        resumo["total_qtd"],
        resumo["total_frota"],
        decimais=2,
    )

    resumo["media_percentual"] = resumo["media_percentual"].round(2)
    resumo["total_qtd"] = resumo["total_qtd"].astype(int)
    resumo["total_frota"] = resumo["total_frota"].astype(int)

    return resumo


def montar_equipamentos_por_contrato(df_filtrado: pd.DataFrame) -> pd.DataFrame:
    if df_filtrado.empty:
        return pd.DataFrame(columns=["contrato", "mes", "quantidade_equipamentos"])

    df_aux = df_filtrado[df_filtrado["contrato"].ne("")].copy()
    if df_aux.empty:
        return pd.DataFrame(columns=["contrato", "mes", "quantidade_equipamentos"])

    df_aux["mes"] = _obter_serie_competencia(df_aux)
    mes_mais_recente_por_contrato = df_aux.groupby("contrato")["mes"].transform("max")
    df_mes_recente = df_aux[df_aux["mes"].eq(mes_mais_recente_por_contrato)]

    equipamentos_contrato = (
        df_mes_recente.groupby(["contrato", "mes"], as_index=False)
        .agg(quantidade_equipamentos=("frota", "sum"))
        .sort_values("quantidade_equipamentos", ascending=False)
        .head(10)
    )

    equipamentos_contrato["quantidade_equipamentos"] = equipamentos_contrato[
        "quantidade_equipamentos"
    ].astype(int)

    return equipamentos_contrato


def montar_manutencao_por_contrato(df_filtrado: pd.DataFrame) -> pd.DataFrame:
    if df_filtrado.empty:
        return pd.DataFrame(columns=["contrato", "quantidade_manutencao"])

    df_aux = df_filtrado[df_filtrado["contrato"].ne("")].copy()
    if df_aux.empty:
        return pd.DataFrame(columns=["contrato", "quantidade_manutencao"])

    manutencao_contrato = (
        df_aux.groupby("contrato", as_index=False)
        .agg(quantidade_manutencao=("qtd", "sum"))
        .sort_values("quantidade_manutencao", ascending=False)
        .head(5)
    )

    manutencao_contrato["quantidade_manutencao"] = manutencao_contrato[
        "quantidade_manutencao"
    ].astype(int)

    return manutencao_contrato


def montar_manutencao_por_praca(df_filtrado: pd.DataFrame) -> pd.DataFrame:
    if df_filtrado.empty:
        return pd.DataFrame(columns=["nome_praca", "quantidade_manutencao"])

    return (
        df_filtrado[df_filtrado["nome_praca"].ne("")]
        .groupby("nome_praca", as_index=False)
        .agg(quantidade_manutencao=("qtd", "sum"))
        .sort_values("quantidade_manutencao", ascending=False)
        .head(5)
    )


def montar_manutencao_por_operadora(df_filtrado: pd.DataFrame) -> pd.DataFrame:
    colunas = [
        "operadora",
        "quantidade_manutencao",
        "total_frota",
        "percentual_manutencao_frota",
    ]
    if df_filtrado.empty:
        return pd.DataFrame(columns=colunas)

    df_aux = df_filtrado[df_filtrado["operadora"].ne("")].copy()
    if df_aux.empty:
        return pd.DataFrame(columns=colunas)

    df_aux["qtd"] = pd.to_numeric(df_aux["qtd"], errors="coerce").fillna(0)
    df_aux["frota"] = pd.to_numeric(df_aux["frota"], errors="coerce").fillna(0)

    manutencao_operadora = (
        df_aux.groupby("operadora", as_index=False)
        .agg(
            quantidade_manutencao=("qtd", "sum"),
            total_frota=("frota", "sum"),
        )
        .sort_values("quantidade_manutencao", ascending=False)
        .head(5)
    )

    # Vetorizado: 50x mais rápido que .apply(axis=1)
    manutencao_operadora["percentual_manutencao_frota"] = calcular_percentual_seguro(
        manutencao_operadora["quantidade_manutencao"],
        manutencao_operadora["total_frota"],
        decimais=2,
    )

    manutencao_operadora["quantidade_manutencao"] = manutencao_operadora[
        "quantidade_manutencao"
    ].astype(int)
    manutencao_operadora["total_frota"] = manutencao_operadora["total_frota"].astype(
        int
    )

    return manutencao_operadora


def montar_equipamentos_por_operadora(df_filtrado: pd.DataFrame) -> pd.DataFrame:
    colunas = [
        "operadora",
        "equipamento",
        "quantidade_manutencao",
        "total_operadora",
        "competencia_inicio",
        "competencia_fim",
    ]
    if df_filtrado.empty:
        return pd.DataFrame(columns=colunas)

    df_aux = df_filtrado[
        df_filtrado["operadora"].ne("") & df_filtrado["equipamento"].ne("")
    ].copy()
    if df_aux.empty:
        return pd.DataFrame(columns=colunas)

    df_aux["qtd"] = pd.to_numeric(df_aux["qtd"], errors="coerce").fillna(0)
    df_aux = df_aux[df_aux["qtd"].gt(0)]
    if df_aux.empty:
        return pd.DataFrame(columns=colunas)

    df_aux["competencia"] = _obter_serie_competencia(df_aux)
    df_aux = df_aux[df_aux["competencia"].notna()]
    if df_aux.empty:
        return pd.DataFrame(columns=colunas)

    equipamentos_operadora = (
        df_aux.groupby(["operadora", "equipamento"], as_index=False)
        .agg(
            quantidade_manutencao=("qtd", "sum"),
            competencia_inicio=("competencia", "min"),
            competencia_fim=("competencia", "max"),
        )
    )
    totais_operadora = (
        equipamentos_operadora.groupby("operadora", as_index=False)
        .agg(total_operadora=("quantidade_manutencao", "sum"))
        .sort_values("total_operadora", ascending=False)
        .head(10)
    )
    equipamentos_operadora = equipamentos_operadora.merge(
        totais_operadora,
        on="operadora",
        how="inner",
    ).sort_values(
        ["total_operadora", "operadora", "quantidade_manutencao"],
        ascending=[False, True, False],
    )

    equipamentos_operadora["quantidade_manutencao"] = equipamentos_operadora[
        "quantidade_manutencao"
    ].astype(int)
    equipamentos_operadora["total_operadora"] = equipamentos_operadora[
        "total_operadora"
    ].astype(int)

    return equipamentos_operadora[colunas]


def montar_frota_contrato_por_mes(df_filtrado: pd.DataFrame) -> pd.DataFrame:
    colunas = ["mes", "mes_label", "contrato", "quantidade_frota"]
    if df_filtrado.empty:
        return pd.DataFrame(columns=colunas)

    df_aux = df_filtrado[
        df_filtrado["contrato"].ne("")
        & df_filtrado["equipamento"].str.contains("CCIT", case=False, na=False)
        & ~df_filtrado["equipamento"].str.contains("CONNECTION", case=False, na=False)
    ].copy()
    if df_aux.empty:
        return pd.DataFrame(columns=colunas)

    df_aux["mes"] = _obter_serie_competencia(df_aux)
    df_aux = df_aux[df_aux["mes"].notna()]
    if df_aux.empty:
        return pd.DataFrame(columns=colunas)

    mes_mais_recente = df_aux["mes"].max()
    df_mes_recente = df_aux[df_aux["mes"].eq(mes_mais_recente)]

    frota_contrato = (
        df_mes_recente.groupby(["mes", "contrato"], as_index=False)
        .agg(quantidade_frota=("frota", "sum"))
        .sort_values("quantidade_frota", ascending=False)
        .head(6)
    )

    # Consolidado: usa função centralizada de formatação
    frota_contrato["mes_label"] = serie_meses_formatada(
        frota_contrato["mes"],
        formato="curto"
    )
    frota_contrato["quantidade_frota"] = frota_contrato["quantidade_frota"].astype(int)

    return frota_contrato[colunas]


def _evolucao_mensal_vazia(
    meses_referencia: pd.DatetimeIndex | None = None,
) -> pd.DataFrame:
    colunas = ["mes", "total_qtd", "total_frota", "percentual_qtd_x_frota"]
    if meses_referencia is None:
        return pd.DataFrame(columns=colunas)

    evolucao = pd.DataFrame({"mes": meses_referencia})
    evolucao["total_qtd"] = 0
    evolucao["total_frota"] = 0
    evolucao["percentual_qtd_x_frota"] = 0.0
    return evolucao[colunas]


def montar_evolucao_mensal(
    df_filtrado: pd.DataFrame,
    limite_meses: int | None = None,
    periodo: tuple[pd.Timestamp, pd.Timestamp] | None = None,
) -> pd.DataFrame:
    meses_referencia = None
    if isinstance(periodo, tuple) and len(periodo) == 2:
        mes_inicial = pd.Timestamp(periodo[0]).to_period("M").to_timestamp()
        mes_final = pd.Timestamp(periodo[1]).to_period("M").to_timestamp()
        if mes_inicial <= mes_final:
            meses_referencia = pd.date_range(mes_inicial, mes_final, freq="MS")

    if df_filtrado.empty:
        return _evolucao_mensal_vazia(meses_referencia)

    df_aux = df_filtrado.copy()
    df_aux["mes"] = _obter_serie_competencia(df_aux)
    df_aux = df_aux[df_aux["mes"].notna()]
    if df_aux.empty:
        return _evolucao_mensal_vazia(meses_referencia)

    if meses_referencia is not None:
        df_aux = df_aux[
            df_aux["mes"].between(meses_referencia.min(), meses_referencia.max())
        ]
    elif limite_meses is not None and limite_meses > 0:
        mes_final = df_aux["mes"].max()
        mes_inicial = mes_final - pd.DateOffset(months=limite_meses - 1)
        meses_referencia = pd.date_range(mes_inicial, mes_final, freq="MS")
        df_aux = df_aux[df_aux["mes"].between(mes_inicial, mes_final)]

    if df_aux.empty:
        return _evolucao_mensal_vazia(meses_referencia)

    evolucao = (
        df_aux.groupby("mes", as_index=False)
        .agg(
            total_qtd=("qtd", "sum"),
            total_frota=("frota", "sum"),
        )
        .sort_values("mes")
    )

    if meses_referencia is not None:
        evolucao = (
            pd.DataFrame({"mes": meses_referencia})
            .merge(evolucao, on="mes", how="left")
            .fillna({"total_qtd": 0, "total_frota": 0})
        )

    evolucao["percentual_qtd_x_frota"] = calcular_percentual_seguro(
        evolucao["total_qtd"],
        evolucao["total_frota"],
        decimais=2,
    )

    evolucao["total_qtd"] = evolucao["total_qtd"].astype(int)
    evolucao["total_frota"] = evolucao["total_frota"].astype(int)

    return evolucao


def montar_tabela_evolucao(df_filtrado: pd.DataFrame) -> pd.DataFrame:
    if df_filtrado.empty:
        return pd.DataFrame(
            columns=["mes", "equipamento", "total_qtd", "total_frota", "percentual_qtd_x_frota"]
        )

    df_aux = df_filtrado.copy()
    df_aux["mes"] = _obter_serie_competencia(df_aux)

    evolucao = (
        df_aux.groupby(["mes", "equipamento"], as_index=False)
        .agg(
            total_qtd=("qtd", "sum"),
            total_frota=("frota", "sum"),
        )
        .sort_values(["mes", "equipamento"])
    )

    evolucao["percentual_qtd_x_frota"] = calcular_percentual_seguro(
        evolucao["total_qtd"],
        evolucao["total_frota"],
        decimais=2,
    )

    evolucao["total_qtd"] = evolucao["total_qtd"].astype(int)
    evolucao["total_frota"] = evolucao["total_frota"].astype(int)

    return evolucao
