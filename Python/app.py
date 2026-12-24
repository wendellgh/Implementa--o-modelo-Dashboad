import importlib.util
import tempfile
from collections.abc import Callable
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st
from dashboard.analise_falhas import render_analise_falhas
from dashboard.auth import render_login, usuario_eh_admin
from dashboard.carga import ResultadoCarga
from dashboard.config import (
    ANALISE_FALHAS_MENU_ITEM,
    APP_TITLE,
    CONSULTA_FILIAL_MG_MENU_ITEM,
    CONTANDO_FROTA_MENU_ITEM,
    DASHBOARD_2_MENU_ITEM,
    ENTRADA_DADOS_MENU_ITEM,
    MANUTENCAO_FILIAL_MENU_ITEM,
    ORACLE_DESTBOAD_MENU_ITEM,
    PAGE_CONFIG,
    SERVICOS_EXECUTADOS_MENU_ITEM,
)
from dashboard.data import (
    MOTIVO_ORCAMENTO_SEM_ITEM_BASE,
    MOTIVO_PENDENCIA_ITEMIZACAO,
    carregar_base,
    carregar_base_outra_tabela,
    carregar_os_e_servicos,
    carregar_os_fora_criterio_no_periodo,
    carregar_os_no_periodo,
    carregar_servicos_com_status,
    carregar_servicos_executados_oracle,
    contar_orcamentos,
    limpar_cache_servicos_executados,
    montar_equipamentos_por_contrato,
    montar_equipamentos_por_operadora,
    montar_evolucao_mensal,
    montar_frota_contrato_por_mes,
    montar_manutencao_por_contrato,
    montar_manutencao_por_operadora,
    montar_manutencao_por_praca,
    montar_os_por_cliente,
    montar_resumo_equipamento,
    montar_servicos_executados_por_tipo,
    montar_tabela_evolucao,
)
from dashboard.data_entry import render_entrada_dados
from dashboard.database import (
    get_db_diagnostics,
    get_db_target_info,
    get_db_target_label,
)
from dashboard.filters import aplicar_filtros, render_filtros, render_sidebar
from dashboard.manutencao_filial_teste import render_manutencao_filial_teste
from dashboard.metrics import (
    calcular_kpis,
    render_indicadores_servicos_executados,
    render_kpis,
    render_kpis_ocorrencias,
)
from dashboard.styles import aplicar_estilos_globais, render_titulo_principal
from dashboard.tables import (
    render_os_fora_criterio,
    render_tabela_detalhe,
    render_tabela_evolucao,
    render_tabela_resumo,
)
from dashboard.utils_otimizacoes import (
    cachear_normalizacoes,
    compactar_texto_busca,
    formatar_inteiro,
    normalizar_texto_busca,
)
from dashboard.visualizations import (
    render_analise_operadora_charts,
    render_dashboard_2_charts,
    render_dashboard_charts,
    render_drill_down,
    render_drill_down_os,
    render_frota_contrato_chart,
    render_resumo_chart,
)
from Oracle.arquivo_destboad import ArquivoDestboadError
from Oracle.servicos_executados_pipeline import (
    CSV_DESTBOAD_BRUTO,
    CSV_SERVICOS_EXECUTADOS,
    carregar_servicos_executados_csv,
    obter_ultima_competencia_servicos,
    salvar_servicos_executados_csv,
    transformar_destboad_em_servicos_executados,
)

FUSO_HORARIO_APLICACAO = ZoneInfo("America/Sao_Paulo")
PASTA_IMPORTACOES = Path(__file__).resolve().parents[1] / "Importacoes"
CSV_SERVICOS_EXTERNO = PASTA_IMPORTACOES / "bsa_serv_exce.csv"
CSV_BASE_HISTORICA = PASTA_IMPORTACOES / "Basehistorica.csv"
IMPORTADOR_BASE_HISTORICA = PASTA_IMPORTACOES / "importacao_historico_manutencao.py"

MODO_ACRESCENTAR = "Acrescentar somente o que falta"
MODO_ATUALIZAR = "Atualizar com o arquivo"
MODO_SUBSTITUIR_MESES = "Substituir os meses do arquivo"
MODO_SUBSTITUIR_TABELA = "Substituir a tabela inteira"
AJUDA_MODOS_CARGA = {
    MODO_ACRESCENTAR: (
        "grava só as combinações que ainda não existem. Quantidades que mudaram na "
        "origem não são atualizadas."
    ),
    MODO_ATUALIZAR: (
        "grava o que falta e corrige as quantidades que mudaram. O que existe só no "
        "banco é mantido."
    ),
    MODO_SUBSTITUIR_MESES: (
        "apaga no banco os meses presentes no arquivo e grava os do arquivo. Os outros "
        "meses não mudam."
    ),
    MODO_SUBSTITUIR_TABELA: "apaga todos os meses antes de gravar o arquivo.",
}


def _equipamento_corresponde(
    valor: object,
    selecionados: list[object],
    cache_normalizacoes: dict | None = None,
) -> bool:
    """Verifica se equipamento corresponde aos filtros (otimizado - sem re-normalização)."""
    if cache_normalizacoes is None:
        cache_normalizacoes = {}

    valor_str = str(valor or "")
    equipamento = cache_normalizacoes.get(valor_str, normalizar_texto_busca(valor_str))
    equipamento_compacto = compactar_texto_busca(equipamento)

    if not equipamento:
        return False

    tokens_equipamento = set(equipamento.split())
    for selecionado in selecionados:
        selecionado_str = str(selecionado)
        filtro = cache_normalizacoes.get(selecionado_str, normalizar_texto_busca(selecionado_str))
        filtro_compacto = compactar_texto_busca(filtro)
        tokens_filtro = filtro.split()

        if not filtro:
            continue
        if filtro in equipamento or (
            filtro_compacto and filtro_compacto in equipamento_compacto
        ):
            return True
        if tokens_filtro and all(
            token in tokens_equipamento or token in equipamento_compacto
            for token in tokens_filtro
        ):
            return True

    return False


def _importar_base_historica(caminho: Path, **modo: bool) -> ResultadoCarga:
    """Usa o importador de linha de comando, que fica fora dos pacotes do app."""
    if not IMPORTADOR_BASE_HISTORICA.is_file():
        raise FileNotFoundError(
            f"Importador da base histórica não encontrado: {IMPORTADOR_BASE_HISTORICA}"
        )

    spec = importlib.util.spec_from_file_location(
        IMPORTADOR_BASE_HISTORICA.stem,
        IMPORTADOR_BASE_HISTORICA,
    )
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo.carregar_csv(caminho, **modo)


def _render_modo_carga(
    chave: str,
    modos: tuple[str, ...],
    confirmacao_tabela: str = "",
) -> dict[str, bool] | None:
    """Pergunta como carregar. Devolve None enquanto falta confirmar a escolha."""
    modo = st.radio(
        "Modo de carga no banco",
        modos,
        key=f"modo_carga_{chave}",
        help="\n\n".join(f"**{item}:** {AJUDA_MODOS_CARGA[item]}" for item in modos),
    )
    if modo == MODO_SUBSTITUIR_TABELA and not st.checkbox(
        confirmacao_tabela,
        key=f"confirmar_tabela_{chave}",
    ):
        return None

    return {
        "substituir_tabela": modo == MODO_SUBSTITUIR_TABELA,
        "substituir_periodos_csv": modo in {MODO_ATUALIZAR, MODO_SUBSTITUIR_MESES},
    }


def _mostrar_resultado_carga(resultado: ResultadoCarga) -> None:
    st.success(f"Banco atualizado: {resultado.resumo()}")
    alerta = resultado.alerta()
    if alerta:
        st.warning(alerta)


def _render_envio_csv(
    chave: str,
    rotulo: str,
    arquivo_padrao: Path,
    modo: dict[str, bool] | None,
    carregar: Callable[..., ResultadoCarga],
    ao_concluir: Callable[[], None],
) -> None:
    """Recebe um CSV, ou usa o arquivo padrão do projeto, e carrega no banco."""
    enviado = st.file_uploader(rotulo, type=["csv"], key=f"upload_{chave}")
    tem_padrao = arquivo_padrao.is_file()
    if enviado is None:
        st.caption(
            f"Sem envio, será usado o arquivo do projeto: {arquivo_padrao.name}"
            if tem_padrao
            else f"Envie um arquivo: {arquivo_padrao} não existe."
        )

    if not st.button(
        f"Carregar {enviado.name if enviado is not None else arquivo_padrao.name} no banco",
        key=f"carregar_{chave}",
        disabled=modo is None or (enviado is None and not tem_padrao),
    ):
        return

    try:
        with st.spinner("Carregando no banco..."):
            if enviado is None:
                resultado = carregar(arquivo_padrao, **modo)
            else:
                with tempfile.TemporaryDirectory() as pasta_temp:
                    caminho = Path(pasta_temp) / Path(enviado.name).name
                    caminho.write_bytes(enviado.getvalue())
                    resultado = carregar(caminho, **modo)
        ao_concluir()
        _mostrar_resultado_carga(resultado)
    # Fronteira da UI para leitura, validacao e persistencia do CSV.
    except Exception as erro:  # noqa: BLE001
        st.error("Erro ao carregar o arquivo. O banco não foi alterado.")
        st.exception(erro)


def _descrever_ultima_competencia() -> str:
    try:
        ultima = obter_ultima_competencia_servicos()
    # Fronteira da UI: a tela continua util sem esta informacao.
    except Exception as erro:  # noqa: BLE001
        return f"Não foi possível conferir o último mês no banco: {erro}"

    mes = "nenhum" if ultima is None else ultima.strftime("%m/%Y")
    return f"Último mês no banco ({get_db_target_info()['title']}): {mes}"


def _consultar_destboad(
    data_inicio: date | None,
    modo: dict[str, bool] | None,
) -> None:
    from Oracle.repositorio_oracle import atualizar_destboad_csv

    with st.spinner("Consultando o Oracle..."):
        atualizacao = atualizar_destboad_csv(CSV_DESTBOAD_BRUTO, data_inicio)
        df_servicos = transformar_destboad_em_servicos_executados(atualizacao.dados)
        salvar_servicos_executados_csv(df_servicos, CSV_SERVICOS_EXECUTADOS)

    st.success(
        f"Consulta concluída: {formatar_inteiro(atualizacao.registros_consultados)} "
        f"registros do Oracle, {formatar_inteiro(len(df_servicos))} linhas de serviços."
    )
    if modo is not None:
        with st.spinner("Carregando no banco..."):
            resultado = carregar_servicos_executados_csv(CSV_SERVICOS_EXECUTADOS, **modo)
        _mostrar_resultado_carga(resultado)
    limpar_cache_servicos_executados()

    st.dataframe(df_servicos.head(100), width="stretch")
    for rotulo, caminho in (
        ("Baixar CSV Oracle bruto", CSV_DESTBOAD_BRUTO),
        ("Baixar CSV servicos_executados", CSV_SERVICOS_EXECUTADOS),
    ):
        # O arquivo so e lido no clique, e o clique nao recarrega a tela.
        st.download_button(
            rotulo,
            data=caminho.read_bytes,
            file_name=caminho.name,
            mime="text/csv",
            on_click="ignore",
        )


def render_consulta_destboad_oracle() -> None:
    st.subheader(ORACLE_DESTBOAD_MENU_ITEM)

    if not usuario_eh_admin():
        st.warning("A consulta Oracle está disponível apenas para administradores.")
        return

    st.info(
        "A consulta atualiza os arquivos locais. Para atualizar também o dashboard, "
        "mantenha a carga no banco marcada."
    )
    st.caption(_descrever_ultima_competencia())

    hoje = datetime.now(FUSO_HORARIO_APLICACAO).date()
    filtrar_por_abertura = st.checkbox(
        "Consultar somente OS abertas a partir de uma data",
        help=(
            "Deixa a consulta mais rápida. As OS abertas antes da data continuam no "
            "arquivo, mas sem as mudanças feitas no Oracle desde a última consulta "
            "completa."
        ),
    )
    data_inicio = st.date_input(
        "OS abertas a partir de",
        value=hoje - timedelta(days=365),
        max_value=hoje,
        format="DD/MM/YYYY",
        disabled=not filtrar_por_abertura,
    )

    carregar_apos_consulta = st.checkbox("Carregar no banco após consultar", value=True)
    modo = _render_modo_carga(
        "oracle",
        (MODO_SUBSTITUIR_MESES, MODO_ACRESCENTAR, MODO_SUBSTITUIR_TABELA),
        "Confirmo que a tabela servicos_executados será apagada, inclusive os dados "
        "que vieram do CSV externo.",
    )

    if st.button(
        "Consultar Oracle",
        type="primary",
        disabled=carregar_apos_consulta and modo is None,
    ):
        try:
            _consultar_destboad(
                data_inicio if filtrar_por_abertura else None,
                modo if carregar_apos_consulta else None,
            )
        # Fronteira da UI para erros combinados de Oracle, CSV e banco.
        except Exception as erro:  # noqa: BLE001
            st.error("A atualização não foi concluída.")
            st.exception(erro)

    tem_csv = CSV_SERVICOS_EXECUTADOS.is_file()
    if st.button("Carregar último CSV no banco", disabled=modo is None or not tem_csv):
        try:
            with st.spinner("Carregando no banco..."):
                resultado = carregar_servicos_executados_csv(
                    CSV_SERVICOS_EXECUTADOS,
                    **modo,
                )
            limpar_cache_servicos_executados()
            _mostrar_resultado_carga(resultado)
        # Fronteira da UI para leitura e carga do CSV.
        except Exception as erro:  # noqa: BLE001
            st.error("Erro ao carregar o CSV. O banco não foi alterado.")
            st.exception(erro)
    if tem_csv:
        gerado_em = datetime.fromtimestamp(
            CSV_SERVICOS_EXECUTADOS.stat().st_mtime,
            FUSO_HORARIO_APLICACAO,
        )
        st.caption(f"Último CSV gerado em {gerado_em:%d/%m/%Y às %H:%M}.")

    st.divider()
    st.subheader("Importar CSV externo")
    st.caption(
        "Para serviços executados que não vieram do Oracle. Esta carga nunca altera "
        "os dados do Oracle."
    )
    modo_externo = _render_modo_carga(
        "externo",
        (MODO_ACRESCENTAR, MODO_SUBSTITUIR_MESES),
    )
    _render_envio_csv(
        "servicos_externo",
        "Enviar CSV externo de serviços executados",
        CSV_SERVICOS_EXTERNO,
        modo_externo,
        carregar_servicos_executados_csv,
        limpar_cache_servicos_executados,
    )

    st.divider()
    st.subheader("Importar base histórica")
    st.caption(
        "Grava em `base_historica_manutencao`, a tabela que alimenta os gráficos de "
        "manutenção e frota."
    )
    modo_base = _render_modo_carga(
        "base_historica",
        (MODO_ACRESCENTAR, MODO_ATUALIZAR, MODO_SUBSTITUIR_TABELA),
        "Confirmo que a tabela base_historica_manutencao será apagada, inclusive os "
        "lançamentos feitos na tela Entrada de Dados.",
    )
    _render_envio_csv(
        "base_historica",
        "Enviar Basehistorica.csv",
        CSV_BASE_HISTORICA,
        modo_base,
        _importar_base_historica,
        carregar_base.clear,
    )


def render_consulta_filial_mg() -> None:
    st.subheader(CONSULTA_FILIAL_MG_MENU_ITEM)

    if not usuario_eh_admin():
        st.warning("A consulta Oracle está disponível apenas para administradores.")
        return

    st.info(
        "O botão consulta a tabela OS_STATUS_FILIAL no Oracle e salva o resultado "
        "como CSV na pasta Python/Oracle."
    )

    if st.button("Consultar Filial MG e salvar CSV", type="primary"):
        try:
            from Oracle.arquivo_destboad import gravar_csv_atomico
            from Oracle.repositorio_oracle import (
                DEFAULT_OS_BHZ_CSV,
                consultar_os_bhz_dataframe,
            )

            with st.spinner("Consultando Filial MG no Oracle..."):
                df_os_bhz = consultar_os_bhz_dataframe()
                if df_os_bhz.empty:
                    st.warning(
                        "O Oracle não devolveu nenhum registro. O CSV anterior foi "
                        "mantido."
                    )
                    return
                gravar_csv_atomico(df_os_bhz, DEFAULT_OS_BHZ_CSV)

            st.success(
                "Consulta realizada e CSV salvo: "
                f"{formatar_inteiro(len(df_os_bhz))} registros."
            )
            st.caption(f"CSV salvo em: {DEFAULT_OS_BHZ_CSV}")
            st.dataframe(
                df_os_bhz.head(100),
                width="stretch",
                hide_index=True,
            )
            st.download_button(
                "Baixar CSV da Filial MG",
                data=DEFAULT_OS_BHZ_CSV.read_bytes,
                file_name=DEFAULT_OS_BHZ_CSV.name,
                mime="text/csv",
                on_click="ignore",
            )
        # Fronteira da UI para falhas de conexao, consulta e gravacao do CSV.
        except Exception as erro:  # noqa: BLE001
            st.error("Erro ao consultar a Filial MG no Oracle.")
            st.exception(erro)


def montar_servicos_executados_dashboard(
    filtros: dict[str, object],
) -> tuple[pd.DataFrame | None, bool]:
    """Serviços por tipo, e se eles são de todo o histórico em vez do período."""
    try:
        df_servicos = carregar_base_outra_tabela()
    # Mantem o restante do dashboard disponivel se esta fonte falhar.
    except Exception as erro:  # noqa: BLE001
        st.warning(f"Erro ao carregar servicos_executados: {erro}")
        return None, False

    if df_servicos.empty:
        return None, False

    servicos = _aplicar_filtros_servicos_dashboard(df_servicos, filtros)
    fora_do_periodo = servicos.empty
    if fora_do_periodo:
        servicos = _aplicar_filtros_servicos_dashboard(
            df_servicos,
            {**filtros, "periodo": None},
        )

    return montar_servicos_executados_por_tipo(servicos), (
        fora_do_periodo and not servicos.empty
    )


def _aplicar_filtros_servicos_dashboard(
    df_servicos: pd.DataFrame,
    filtros: dict[str, object],
) -> pd.DataFrame:
    servicos_filtrados = aplicar_filtros(df_servicos, filtros)
    filtro_equipamento = filtros.get("filtro_equipamento", [])

    if not servicos_filtrados.empty or not filtro_equipamento:
        return servicos_filtrados

    filtros_sem_equipamento = {**filtros, "filtro_equipamento": []}
    candidatos = aplicar_filtros(df_servicos, filtros_sem_equipamento)
    if candidatos.empty or "equipamento" not in candidatos.columns:
        return servicos_filtrados

    equipamentos_selecionados = (
        list(filtro_equipamento)
        if isinstance(filtro_equipamento, (list, tuple, set))
        else [filtro_equipamento]
    )

    # Criar cache de normalizações para evitar recalcular
    cache = cachear_normalizacoes(
        equipamentos_selecionados + candidatos["equipamento"].unique().tolist()
    )

    mascara = candidatos["equipamento"].apply(
        lambda equipamento: _equipamento_corresponde(
            equipamento,
            equipamentos_selecionados,
            cache,
        )
    )
    servicos_por_equipamento = candidatos[mascara]
    if servicos_por_equipamento.empty:
        return servicos_filtrados

    return servicos_por_equipamento


def _render_pagina_dashboard(df_base: pd.DataFrame) -> None:
    filtros = render_filtros(df_base, "Dashboard")
    df_filtrado = aplicar_filtros(df_base, filtros)
    resumo = montar_resumo_equipamento(df_filtrado)
    evolucao_12_meses = montar_evolucao_mensal(
        aplicar_filtros(df_base, {**filtros, "periodo": None}),
        limite_meses=12,
    )
    servicos, servicos_fora_do_periodo = montar_servicos_executados_dashboard(filtros)

    render_kpis(calcular_kpis(resumo, evolucao_12_meses))
    st.write("")
    render_dashboard_charts(
        resumo,
        evolucao_12_meses,
        montar_evolucao_mensal(df_filtrado, periodo=filtros["periodo"]),
        montar_manutencao_por_contrato(df_filtrado),
        montar_equipamentos_por_contrato(df_filtrado),
        servicos,
        montar_manutencao_por_operadora(df_filtrado),
        servicos_fora_do_periodo=servicos_fora_do_periodo,
    )


def _render_pagina_dashboard_2() -> None:
    """Dashboard de teste: conta as OS do Oracle em vez da base histórica."""
    try:
        ocorrencias, servicos = carregar_os_e_servicos()
    except (ArquivoDestboadError, FileNotFoundError) as erro:
        st.error(str(erro))
        return

    filtros = render_filtros(ocorrencias, DASHBOARD_2_MENU_ITEM)
    filtradas = aplicar_filtros(ocorrencias, filtros)

    # O mes atual ainda esta incompleto e puxaria a media anual para baixo.
    mes_atual = pd.Timestamp(datetime.now(FUSO_HORARIO_APLICACAO).date()).replace(day=1)
    ultimo_mes = min(
        ocorrencias["data_competencia"].max(),
        mes_atual - pd.DateOffset(months=1),
    )
    evolucao_12_meses = montar_evolucao_mensal(
        aplicar_filtros(ocorrencias, {**filtros, "periodo": None}),
        periodo=(ultimo_mes - pd.DateOffset(months=11), ultimo_mes),
    )
    evolucao_periodo = montar_evolucao_mensal(filtradas, periodo=filtros["periodo"])

    st.caption(
        "Página de teste. Conta as linhas do Oracle com ABA_ITEM = 1 e o status "
        "escolhido no filtro, no mês de abertura."
    )
    render_kpis_ocorrencias(
        calcular_kpis(evolucao_periodo, evolucao_12_meses),
        contar_orcamentos(ocorrencias, filtros),
    )
    st.write("")
    render_dashboard_2_charts(
        montar_resumo_equipamento(filtradas),
        evolucao_12_meses,
        evolucao_periodo,
        montar_manutencao_por_contrato(filtradas),
        montar_manutencao_por_praca(filtradas),
        montar_servicos_executados_por_tipo(aplicar_filtros(servicos, filtros)),
    )


def _render_pagina_resumo(df_base: pd.DataFrame) -> None:
    filtros = render_filtros(df_base, "Resumo")
    resumo = montar_resumo_equipamento(aplicar_filtros(df_base, filtros))
    render_resumo_chart(resumo)
    render_tabela_resumo(resumo)


def _render_pagina_operadora(df_base: pd.DataFrame) -> None:
    filtros = render_filtros(df_base, "Análise por Operadora")
    df_filtrado = aplicar_filtros(df_base, filtros)
    render_analise_operadora_charts(
        montar_manutencao_por_operadora(df_filtrado),
        montar_equipamentos_por_operadora(df_filtrado),
    )


def _render_pagina_tabela(df_base: pd.DataFrame) -> None:
    filtros = render_filtros(df_base, "Tabela")
    df_filtrado = aplicar_filtros(df_base, filtros)
    render_tabela_evolucao(montar_tabela_evolucao(df_filtrado))
    render_tabela_detalhe(df_filtrado)


def _render_pagina_contando_frota(df_base: pd.DataFrame) -> None:
    filtros = render_filtros(df_base, CONTANDO_FROTA_MENU_ITEM)
    render_frota_contrato_chart(
        montar_frota_contrato_por_mes(aplicar_filtros(df_base, filtros))
    )


def _render_pagina_servicos_executados(df_base: pd.DataFrame) -> None:
    indicadores_area = st.container()
    filtros = render_filtros(df_base, SERVICOS_EXECUTADOS_MENU_ITEM)

    try:
        df_servicos = carregar_servicos_com_status()
    # Sem o arquivo do Oracle, a tabela do banco ainda serve, mas nao tem o status.
    except (ArquivoDestboadError, FileNotFoundError):
        df_servicos = carregar_base_outra_tabela()
        st.warning(
            "O arquivo do Oracle não pôde ser lido: o total de serviços inclui os de "
            "orçamentos, e o filtro de status não vale para ele."
        )
    if df_servicos.empty:
        st.warning("Sem dados na tabela servicos_executados.")
        return

    servicos_filtrados = aplicar_filtros(df_servicos, filtros)
    total_servicos = int(servicos_filtrados["qtd_servico"].sum())
    data_inicio_os, data_fim_os = filtros["periodo"]

    os_filtradas = None
    total_os_periodo = None
    total_orcamentos = None
    try:
        os_periodo = carregar_os_no_periodo(data_inicio_os, data_fim_os)
        total_orcamentos = contar_orcamentos(os_periodo, filtros)
        os_filtradas = aplicar_filtros(os_periodo, filtros)
        total_os_periodo = int(montar_os_por_cliente(os_filtradas)["quantidade_os"].sum())
    # Mantem os servicos na tela se o arquivo do Oracle nao puder ser lido.
    except Exception as erro:  # noqa: BLE001
        st.warning(f"Erro ao carregar OS do arquivo Oracle: {erro}")

    os_fora_criterio = None
    total_orcamentos_sem_item_base = None
    total_pendencias_itemizacao = None
    try:
        os_fora_criterio = aplicar_filtros(
            carregar_os_fora_criterio_no_periodo(data_inicio_os, data_fim_os),
            {**filtros, "filtro_status": []},
        )
        motivos = os_fora_criterio["motivo_exclusao"]
        total_orcamentos_sem_item_base = int(
            motivos.eq(MOTIVO_ORCAMENTO_SEM_ITEM_BASE).sum()
        )
        total_pendencias_itemizacao = int(motivos.eq(MOTIVO_PENDENCIA_ITEMIZACAO).sum())
    # Mantem os servicos na tela se o arquivo do Oracle nao puder ser lido.
    except Exception as erro:  # noqa: BLE001
        st.warning(f"Erro ao classificar OS sem item-base: {erro}")

    with indicadores_area:
        render_indicadores_servicos_executados(
            total_servicos,
            total_os_periodo,
            total_orcamentos,
            total_orcamentos_sem_item_base,
            total_pendencias_itemizacao,
        )
    st.write("")
    render_os_fora_criterio(os_fora_criterio)
    st.write("")
    render_drill_down_os(os_filtradas, data_inicio_os, data_fim_os)
    st.write("")
    render_drill_down(servicos_filtrados)


def _render_pagina_manutencao_filial() -> None:
    try:
        df_servicos_oracle = carregar_servicos_executados_oracle()
    # Fronteira da UI: sem as referencias, o formulario nao tem o que oferecer.
    except Exception as erro:  # noqa: BLE001
        st.error(f"Erro ao carregar as referências de serviços do Oracle: {erro}")
        return

    render_manutencao_filial_teste(df_servicos_oracle)


PAGINAS_SEM_BASE_HISTORICA = {
    DASHBOARD_2_MENU_ITEM: _render_pagina_dashboard_2,
    MANUTENCAO_FILIAL_MENU_ITEM: _render_pagina_manutencao_filial,
    ORACLE_DESTBOAD_MENU_ITEM: render_consulta_destboad_oracle,
    CONSULTA_FILIAL_MG_MENU_ITEM: render_consulta_filial_mg,
    ANALISE_FALHAS_MENU_ITEM: render_analise_falhas,
}
PAGINAS_COM_BASE_HISTORICA = {
    ENTRADA_DADOS_MENU_ITEM: render_entrada_dados,
    "Dashboard": _render_pagina_dashboard,
    "Resumo": _render_pagina_resumo,
    "Análise por Operadora": _render_pagina_operadora,
    "Tabela": _render_pagina_tabela,
    CONTANDO_FROTA_MENU_ITEM: _render_pagina_contando_frota,
    SERVICOS_EXECUTADOS_MENU_ITEM: _render_pagina_servicos_executados,
}


def _carregar_base_ou_parar() -> pd.DataFrame:
    try:
        df_base = carregar_base()
    # Fronteira principal da UI: exibe diagnostico em vez de encerrar o app.
    except Exception as error:  # noqa: BLE001
        st.error(f"Erro ao carregar dados do banco: {error}")
        st.caption(f"Destino de conexão detectado: {get_db_target_label()}")
        st.caption("Diagnóstico de secrets/env:")
        st.json(get_db_diagnostics())
        error_text = str(error).lower()
        if "localhost" in error_text or "connection refused" in error_text:
            st.info(
                "No Streamlit Cloud, configure DB remoto em Secrets: DATABASE_URL, "
                "NEON_DATABASE_URL ou DB_HOST/DB_PORT/DB_NAME/DB_USER/DB_PASSWORD."
            )
        st.stop()

    if df_base.empty:
        st.warning(
            "Sem dados na tabela base_historica_manutencao. Um administrador pode "
            f"carregá-los na página {ORACLE_DESTBOAD_MENU_ITEM}."
        )
        st.stop()

    return df_base


def main() -> None:
    st.set_page_config(**PAGE_CONFIG)
    aplicar_estilos_globais()
    render_login()

    menu = render_sidebar()
    render_titulo_principal(APP_TITLE)

    # Estas paginas continuam acessiveis com a base vazia: e por uma delas que os
    # dados entram.
    if menu in PAGINAS_SEM_BASE_HISTORICA:
        PAGINAS_SEM_BASE_HISTORICA[menu]()
        return

    PAGINAS_COM_BASE_HISTORICA[menu](_carregar_base_ou_parar())


if __name__ == "__main__":
    main()
