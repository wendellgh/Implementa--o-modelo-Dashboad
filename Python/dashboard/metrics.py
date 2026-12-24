import html

import pandas as pd
import streamlit as st

from dashboard.utils_otimizacoes import formatar_inteiro

MESES_MEDIA_MENSAL_ANUAL = 12


def _calcular_entrada_media_mensal_anual(
    df_evolucao_mensal: pd.DataFrame | None,
) -> int:
    if (
        df_evolucao_mensal is None
        or df_evolucao_mensal.empty
        or "total_qtd" not in df_evolucao_mensal.columns
    ):
        return 0

    total_12_meses = pd.to_numeric(
        df_evolucao_mensal["total_qtd"],
        errors="coerce",
    ).fillna(0).sum()

    return round(float(total_12_meses) / MESES_MEDIA_MENSAL_ANUAL)


def calcular_kpis(
    df_resumo: pd.DataFrame,
    df_evolucao_mensal: pd.DataFrame | None = None,
) -> dict[str, float | int | str]:
    entrada_media_mensal = _calcular_entrada_media_mensal_anual(df_evolucao_mensal)

    if df_resumo.empty:
        return {
            "entrada_media_mensal": entrada_media_mensal,
            "total_qtd": 0,
            "total_frota": 0,
            "percentual_geral": 0.0,
            "mtbf_horas": "N/D",
        }

    total_qtd = int(df_resumo["total_qtd"].sum())
    total_frota = int(df_resumo["total_frota"].sum())
    percentual_geral = round((total_qtd / total_frota) * 100, 2) if total_frota else 0.0
    mtbf_horas = round(total_frota * 24 * 30 / total_qtd) if total_qtd else "N/D"

    return {
        "entrada_media_mensal": entrada_media_mensal,
        "total_qtd": total_qtd,
        "total_frota": total_frota,
        "percentual_geral": percentual_geral,
        "mtbf_horas": mtbf_horas,
    }


def _render_card(
    titulo: str,
    valor: str,
    icone: str = "⚙️",
    tooltip: str | None = None,
) -> None:
    atributo_tooltip = (
        f' title="{html.escape(tooltip, quote=True)}"' if tooltip else ""
    )
    st.markdown(
        f"""
        <div class="kpi-card" data-icon="{html.escape(icone, quote=True)}"{atributo_tooltip}>
            <div class="kpi-title">{html.escape(titulo)}</div>
            <div class="kpi-value">{html.escape(valor)}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_kpis(kpis: dict[str, float | int | str]) -> None:
    c1, c2, c3, c4, c5 = st.columns(5)

    with c1:
        _render_card(
            "Total de equipamentos alocados no período",
            formatar_inteiro(int(kpis["total_frota"])),
            "🚌",
        )
    with c2:
        _render_card(
            "Equipamentos com Entrada em Manutenção",
            formatar_inteiro(int(kpis["total_qtd"])),
            "⚙️",
        )
    with c3:
        _render_card(
            "Equips. em Manutenção x Frota %",
            f"{float(kpis['percentual_geral']):.2f}%",
            "📊",
        )
    with c4:
        _render_card(
            "Média de Manutenção Anual",
            formatar_inteiro(int(kpis["entrada_media_mensal"])),
            "📈",
        )
    with c5:
        _render_card(
            "MTBF (Horas)",
            formatar_inteiro(int(kpis["mtbf_horas"]))
            if isinstance(kpis["mtbf_horas"], (int, float))
            else str(kpis["mtbf_horas"]),
            "⏱️",
        )


TOOLTIP_ORCAMENTOS = (
    "OS com STATUS = ORCAMENTO e ABA_ITEM = 1 no período de abertura. Não dependem do "
    "filtro de status e só entram nos outros números se ele incluir Orçamento."
)


def render_kpis_ocorrencias(
    kpis: dict[str, float | int | str],
    total_orcamentos: int,
) -> None:
    """Indicadores que não dependem da frota."""
    c1, c2, c3 = st.columns(3)

    with c1:
        _render_card(
            "Equipamentos com Entrada em Manutenção",
            formatar_inteiro(int(kpis["total_qtd"])),
            "⚙️",
        )
    with c2:
        _render_card(
            "Média de Manutenção Anual",
            formatar_inteiro(int(kpis["entrada_media_mensal"])),
            "📈",
        )
    with c3:
        _render_card(
            "Orçamentos",
            formatar_inteiro(total_orcamentos),
            "📝",
            TOOLTIP_ORCAMENTOS,
        )


def render_indicadores_servicos_executados(
    total_servicos: int,
    total_os_periodo: int | None,
    total_orcamentos: int | None = None,
    total_orcamentos_sem_item_base: int | None = None,
    total_pendencias_itemizacao: int | None = None,
) -> None:
    (
        coluna_servicos,
        coluna_os_periodo,
        coluna_total_orcamentos,
        coluna_orcamentos,
        coluna_pendencias,
    ) = st.columns(5)

    with coluna_servicos:
        _render_card("Total de Serviços Executados", formatar_inteiro(total_servicos))

    with coluna_os_periodo:
        valor = "N/D" if total_os_periodo is None else formatar_inteiro(total_os_periodo)
        _render_card(
            "Ocorrências de OS no período",
            valor,
            "📋",
            (
                "Cada ocorrência corresponde a uma linha com ABA_ITEM = 1, "
                "usada para representar a OS uma única vez."
            ),
        )

    with coluna_total_orcamentos:
        _render_card(
            "Orçamentos",
            "N/D" if total_orcamentos is None else formatar_inteiro(total_orcamentos),
            "📝",
            TOOLTIP_ORCAMENTOS,
        )

    with coluna_orcamentos:
        valor = (
            "N/D"
            if total_orcamentos_sem_item_base is None
            else formatar_inteiro(total_orcamentos_sem_item_base)
        )
        _render_card(
            "Orçamentos sem item-base",
            valor,
            "📝",
            (
                "OS em orçamento sem ABA_ITEM preenchido; não entram na "
                "contagem de ocorrências."
            ),
        )

    with coluna_pendencias:
        valor = (
            "N/D"
            if total_pendencias_itemizacao is None
            else formatar_inteiro(total_pendencias_itemizacao)
        )
        _render_card(
            "Pendências de itemização",
            valor,
            "⚠️",
            (
                "OS sem ABA_ITEM = 1 que possuem outros itens ou exigem "
                "conferência cadastral."
            ),
        )

    st.caption(
        "Ocorrências de OS: uma linha por OS com ABA_ITEM = 1. "
        "Os demais itens permanecem destinados à contagem dos serviços executados."
    )
