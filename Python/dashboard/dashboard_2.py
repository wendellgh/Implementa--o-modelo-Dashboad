"""Página de teste Dashboard 2: OS do Oracle, do resumo para o detalhe."""

import html
from datetime import date

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from dashboard.config import ROTULOS_STATUS_OS
from dashboard.data import (
    contar_orcamentos,
    montar_evolucao_mensal,
    montar_servicos_executados_por_tipo,
)
from dashboard.filters import aplicar_filtros
from dashboard.metrics import TOOLTIP_ORCAMENTOS
from dashboard.styles import tema_claro_ativo
from dashboard.tables import _estilizar_dataframe
from dashboard.utils_otimizacoes import formatar_inteiro, formatar_mes
from dashboard.visualizations import (
    _cor_texto_tema,
    _formatar_periodo_grafico,
    estilizar_figura,
)

MESES_EVOLUCAO = 12
ITENS_LISTA = 5
PRACAS_NA_FAIXA = 4
# Fins de semana e feriados podem deixar os últimos dias de um mês completo sem OS.
FOLGA_FIM_DO_MES = pd.Timedelta(days=3)
COR_DESTAQUE = "#257DE0"
COR_NEUTRA = "#5F7383"
# (tema claro, tema escuro). Azul, laranja, verde-água e amarelo identificam praças.
CORES_PRACAS = (
    ("#257DE0", "#338CED"),
    ("#F47230", "#E76624"),
    ("#00B894", "#00A888"),
    ("#F2A600", "#D28E05"),
)
COR_OUTRAS = ("#94A3B8", "#64748B")
COR_EQUIPAMENTOS = ("#6A4CE2", "#9887EF")
COR_SERVICOS = ("#EE7FAC", "#E24D8B")

Periodo = tuple[pd.Timestamp, pd.Timestamp]


def _inicio_do_mes(data: object) -> pd.Timestamp:
    return pd.Timestamp(data).to_period("M").to_timestamp()


def obter_mes_em_andamento(ultima_os: pd.Timestamp, hoje: date) -> pd.Timestamp:
    """Primeiro mês ainda incompleto, pela data de hoje ou pela última OS do arquivo."""
    return _inicio_do_mes(min(pd.Timestamp(hoje), ultima_os + FOLGA_FIM_DO_MES))


def obter_periodo_anterior(periodo: Periodo) -> Periodo:
    """Mesma quantidade de meses, imediatamente antes do período."""
    inicio, fim = _inicio_do_mes(periodo[0]), _inicio_do_mes(periodo[1])
    meses = (fim.year - inicio.year) * 12 + fim.month - inicio.month + 1
    return inicio - pd.DateOffset(months=meses), inicio - pd.Timedelta(days=1)


def obter_janela_evolucao(periodo: Periodo, primeiro_mes: pd.Timestamp) -> Periodo:
    """12 meses até o fim do período, ou o período inteiro quando ele é maior."""
    inicio, fim = _inicio_do_mes(periodo[0]), _inicio_do_mes(periodo[1])
    inicio_janela = min(inicio, fim - pd.DateOffset(months=MESES_EVOLUCAO - 1))
    return max(inicio_janela, min(primeiro_mes, inicio)), fim


def calcular_media_mensal(
    evolucao: pd.DataFrame,
    mes_em_andamento: pd.Timestamp,
) -> float | None:
    completos = evolucao.loc[evolucao["mes"].lt(mes_em_andamento), "total_qtd"]
    return None if completos.empty else float(completos.mean())


def montar_ranking(df: pd.DataFrame, categoria: str, valor: str) -> pd.DataFrame:
    """Total e participação de cada categoria preenchida, do maior para o menor."""
    ranking = (
        df[df[categoria].fillna("").str.strip().ne("")]
        .groupby(categoria, as_index=False)
        .agg(total=(valor, "sum"))
        .rename(columns={categoria: "categoria"})
        .sort_values(["total", "categoria"], ascending=[False, True])
        .reset_index(drop=True)
    )
    ranking = ranking[ranking["total"].gt(0)]
    ranking["participacao"] = ranking["total"] / ranking["total"].sum() * 100
    return ranking


def atribuir_cores_pracas(exibidas: list[str], historico: list[str]) -> dict[str, int]:
    """Posição de cada praça na paleta.

    As maiores do histórico têm cor fixa, para que mudar o filtro não troque a cor
    delas. As demais usam as cores que sobrarem.
    """
    fixas = {praca: i for i, praca in enumerate(historico[: len(CORES_PRACAS)])}
    cores = {praca: fixas[praca] for praca in exibidas if praca in fixas}
    livres = (i for i in range(len(CORES_PRACAS)) if i not in cores.values())
    for praca in exibidas:
        if praca not in cores:
            cores[praca] = next(livres)
    return cores


def descrever_variacao(atual: int, anterior: int) -> tuple[str, str]:
    """Texto da variação e se ela é ``alta``, ``queda`` ou ``neutra``."""
    if anterior == 0:
        return "Sem entradas no período anterior", "neutra"
    percentual = f"{abs(atual / anterior - 1) * 100:.1f}".replace(".", ",")
    if percentual == "0,0":
        return "Estável", "neutra"
    if atual > anterior:
        return f"▲ {percentual}%", "alta"
    return f"▼ {percentual}%", "queda"


def _render_card(
    titulo: str,
    valor: str,
    icone: str,
    detalhe: str,
    tom: str = "neutra",
    tooltip: str = "",
) -> None:
    claro = tema_claro_ativo()
    cor = {
        "alta": "#C62828" if claro else "#FF7B72",
        "queda": "#1B7F3B" if claro else "#4ADE80",
    }.get(tom, "var(--tacom-muted)")
    st.markdown(
        f'<div class="kpi-card" data-icon="{icone}" '
        f'title="{html.escape(tooltip, quote=True)}">'
        f'<div class="kpi-title">{html.escape(titulo)}</div>'
        f'<div class="kpi-value">{html.escape(valor)}</div>'
        f'<div style="margin-top:.5rem;font-size:.8rem;line-height:1.25;color:{cor}">'
        f"{html.escape(detalhe)}</div></div>",
        unsafe_allow_html=True,
    )


def _render_secao(titulo: str) -> None:
    st.markdown(
        f'<div class="section-title">{html.escape(titulo)}</div>',
        unsafe_allow_html=True,
    )


def _render_evolucao(
    evolucao: pd.DataFrame,
    periodo: Periodo,
    media: float | None,
    mes_em_andamento: pd.Timestamp,
) -> None:
    no_periodo = evolucao["mes"].between(periodo[0], periodo[1])
    rotulos = [
        formatar_mes(mes) + ("<br>em andamento" if mes >= mes_em_andamento else "")
        for mes in evolucao["mes"]
    ]
    valores = evolucao["total_qtd"].astype(int)
    fig = go.Figure(
        go.Bar(
            x=rotulos,
            y=valores,
            marker_color=[COR_DESTAQUE if dentro else COR_NEUTRA for dentro in no_periodo],
            text=[formatar_inteiro(valor) for valor in valores],
            textposition="inside",
            insidetextanchor="middle",
            insidetextfont={"color": "#FFFFFF", "size": 14},
            hovertemplate="%{x}<br>%{text} entradas<extra></extra>",
        )
    )
    if media is not None:
        fig.add_hline(y=media, line_dash="dash", line_color=_cor_texto_tema(), line_width=1.5)
    fig = estilizar_figura(fig)
    legenda_media = (
        "" if media is None else f" · tracejado: média de {formatar_inteiro(round(media))}/mês"
    )
    fig.update_layout(
        title_text=f"Entradas por mês<br><sup>Azul: período filtrado{legenda_media}</sup>",
        height=380,
        margin={"t": 75},
        showlegend=False,
    )
    fig.update_xaxes(type="category")
    fig.update_yaxes(
        showticklabels=False,
        showgrid=False,
        range=[0, max(1, valores.max(), media or 0) * 1.15],
    )
    st.plotly_chart(fig, width="stretch", key="dashboard_2_evolucao")


def _cor_do_tema(cores: tuple[str, str]) -> str:
    return cores[0] if tema_claro_ativo() else cores[1]


def _formatar_participacao(valor: float) -> str:
    return "<1%" if valor < 1 else f"{valor:.0f}%"


def _limpar_nome(nome: str) -> str:
    return " ".join(nome.split()).rstrip(" .")


def _html_linha(
    nome: str,
    total: int,
    participacao: float,
    *,
    cor_marcador: str = "",
    subtitulo: str = "",
    barra: tuple[float, str] | None = None,
) -> str:
    nome = html.escape(_limpar_nome(nome), quote=True)
    marcador = (
        f'<span style="flex:none;width:10px;height:10px;border-radius:3px;'
        f'background:{cor_marcador}"></span>'
        if cor_marcador
        else ""
    )
    complemento = (
        f'<div style="font-size:.75rem;color:var(--tacom-muted)">{html.escape(subtitulo)}</div>'
        if subtitulo
        else ""
    )
    trilho = (
        f'<div style="margin-top:.35rem;height:6px;border-radius:3px;'
        f'width:{barra[0]:.1f}%;min-width:4px;background:{barra[1]}"></div>'
        if barra
        else ""
    )
    return (
        '<div style="padding:.5rem 0"><div style="display:flex;align-items:center;gap:.6rem">'
        f'{marcador}<div style="flex:1;min-width:0"><div title="{nome}" style="overflow:hidden;'
        'text-overflow:ellipsis;white-space:nowrap;font-size:.9rem;'
        f'color:var(--tacom-text)">{nome}</div>{complemento}</div>'
        '<div style="flex:none;font-size:.95rem;font-weight:700;color:var(--tacom-text)">'
        f"{formatar_inteiro(int(total))}</div>"
        '<div style="flex:none;width:2.6rem;text-align:right;font-size:.8rem;'
        f'color:var(--tacom-muted)">{html.escape(_formatar_participacao(participacao))}</div>'
        f"</div>{trilho}</div>"
    )


def _render_bloco(titulo: str, legenda: str, conteudo: str) -> None:
    with st.container(border=True, height="stretch"):
        st.markdown(
            '<div style="padding:.25rem .25rem .5rem"><div style="font-size:1.05rem;'
            f'font-weight:700;color:var(--tacom-text)">{html.escape(titulo)}</div>'
            '<div style="margin-bottom:.6rem;font-size:.8rem;color:var(--tacom-muted)">'
            f"{html.escape(legenda)}</div>{conteudo}</div>",
            unsafe_allow_html=True,
        )


def _render_pracas(pracas: pd.DataFrame, cores: dict[str, str]) -> None:
    if pracas.empty:
        _render_bloco("Entradas por praça", "Sem dados para os filtros selecionados.", "")
        return

    partes = [
        (linha.categoria, linha.total, linha.participacao, cores[linha.categoria])
        for linha in pracas.head(PRACAS_NA_FAIXA).itertuples()
    ]
    demais = pracas.iloc[PRACAS_NA_FAIXA:]
    if not demais.empty:
        partes.append(
            (
                f"Outras {len(demais)} praças" if len(demais) > 1 else demais["categoria"].iloc[0],
                demais["total"].sum(),
                demais["participacao"].sum(),
                _cor_do_tema(COR_OUTRAS),
            )
        )
    faixa = "".join(
        f'<div title="{html.escape(nome, quote=True)}: {formatar_inteiro(int(total))} '
        f'({html.escape(_formatar_participacao(participacao))})" '
        f'style="flex:{participacao:.3f} 1 0;min-width:3px;background:{cor}"></div>'
        for nome, total, participacao, cor in partes
    )
    linhas = "".join(
        _html_linha(nome, total, participacao, cor_marcador=cor)
        for nome, total, participacao, cor in partes
    )
    _render_bloco(
        "Entradas por praça",
        f"{len(pracas)} praças com entradas no período",
        '<div style="display:flex;gap:2px;height:40px;margin-bottom:.8rem;'
        f'border-radius:6px;overflow:hidden">{faixa}</div>{linhas}',
    )


def _render_lista(
    ranking: pd.DataFrame,
    titulo: str,
    cor: str,
    *,
    praca_por_item: dict[str, str] | None = None,
    cores_pracas: dict[str, str] | None = None,
) -> None:
    if ranking.empty:
        _render_bloco(titulo, "Sem dados para os filtros selecionados.", "")
        return

    exibidos = ranking.head(ITENS_LISTA)
    maior = exibidos["total"].max()
    linhas = []
    for item in exibidos.itertuples():
        praca = (praca_por_item or {}).get(item.categoria, "")
        linhas.append(
            _html_linha(
                item.categoria,
                item.total,
                item.participacao,
                subtitulo=praca.title(),
                barra=(item.total / maior * 100, (cores_pracas or {}).get(praca, cor)),
            )
        )
    legenda = (
        f"{len(exibidos)} maiores de {len(ranking)} · "
        f"{exibidos['participacao'].sum():.0f}% do total"
    )
    if cores_pracas:
        legenda += " · cor da praça"
    _render_bloco(titulo, legenda, "".join(linhas))


def _render_detalhe(filtradas: pd.DataFrame, rankings: dict[str, pd.DataFrame]) -> None:
    detalhe = filtradas.sort_values("data_ref", ascending=False)
    tabelas = {
        nome: pd.DataFrame(
            {
                nome: ranking["categoria"].map(_limpar_nome),
                "Quantidade": ranking["total"],
                "% do total": ranking["participacao"].round(1),
            }
        )
        for nome, ranking in rankings.items()
    }
    tabelas["Entradas"] = pd.DataFrame(
        {
            "Abertura": detalhe["data_ref"].dt.strftime("%d/%m/%Y"),
            "Praça": detalhe["nome_praca"],
            "Cliente": detalhe["contrato"],
            "Equipamento": detalhe["equipamento"],
            "Status": detalhe["status"].map(ROTULOS_STATUS_OS).fillna("Sem status"),
        }
    )
    with st.expander("Ver listas completas"):
        for aba, tabela in zip(st.tabs(list(tabelas)), tabelas.values(), strict=True):
            with aba:
                st.dataframe(_estilizar_dataframe(tabela), width="stretch", hide_index=True)


def render_dashboard_2(
    ocorrencias: pd.DataFrame,
    servicos: pd.DataFrame,
    filtros: dict[str, object],
    hoje: date,
) -> None:
    periodo = filtros["periodo"]
    filtradas = aplicar_filtros(ocorrencias, filtros)
    mes_em_andamento = obter_mes_em_andamento(ocorrencias["data_ref"].max(), hoje)
    primeiro_mes = ocorrencias["data_competencia"].min()

    evolucao = montar_evolucao_mensal(
        aplicar_filtros(ocorrencias, {**filtros, "periodo": None}),
        periodo=obter_janela_evolucao(periodo, primeiro_mes),
    )
    media = calcular_media_mensal(evolucao, mes_em_andamento)
    pracas = montar_ranking(filtradas, "nome_praca", "qtd")

    anterior = obter_periodo_anterior(periodo)
    if periodo[1] >= mes_em_andamento:
        variacao, tom = "Mês em andamento: sem comparação", "neutra"
    elif anterior[0] < primeiro_mes:
        variacao, tom = "Sem histórico anterior para comparar", "neutra"
    else:
        total_anterior = len(aplicar_filtros(ocorrencias, {**filtros, "periodo": anterior}))
        variacao, tom = descrever_variacao(len(filtradas), total_anterior)
        if total_anterior:
            variacao += (
                f" vs. {_formatar_periodo_grafico(*anterior)} "
                f"({formatar_inteiro(total_anterior)})"
            )

    st.caption(
        f"Página de teste · {_formatar_periodo_grafico(*periodo)} · Uma entrada é uma "
        "linha do Oracle com ABA_ITEM = 1, no mês de abertura e com o status do filtro."
    )

    c1, c2, c3, c4 = st.columns(4)
    with c1:
        _render_card(
            "Entradas em manutenção",
            formatar_inteiro(len(filtradas)),
            "⚙️",
            variacao,
            tom,
            "Comparação com a mesma quantidade de meses imediatamente anterior.",
        )
    with c2:
        _render_card(
            "Média mensal",
            "N/D" if media is None else formatar_inteiro(round(media)),
            "📈",
            "Meses completos do gráfico abaixo",
        )
    with c3:
        _render_card(
            "Orçamentos",
            formatar_inteiro(contar_orcamentos(ocorrencias, filtros)),
            "📝",
            "OS em orçamento no período",
            tooltip=TOOLTIP_ORCAMENTOS,
        )
    with c4:
        if pracas.empty:
            _render_card("Praça com mais entradas", "N/D", "📍", "Sem entradas no período")
        else:
            _render_card(
                "Praça com mais entradas",
                pracas["categoria"].iloc[0].title(),
                "📍",
                f"{formatar_inteiro(int(pracas['total'].iloc[0]))} entradas "
                f"({pracas['participacao'].iloc[0]:.0f}% do total)",
            )

    st.write("")
    with st.container(border=True):
        _render_evolucao(evolucao, periodo, media, mes_em_andamento)

    _render_secao("Onde estão as entradas")
    historico = montar_ranking(ocorrencias, "nome_praca", "qtd")["categoria"].tolist()
    indices = atribuir_cores_pracas(
        pracas["categoria"].head(PRACAS_NA_FAIXA).tolist(), historico
    )
    cores_pracas = {praca: _cor_do_tema(CORES_PRACAS[i]) for praca, i in indices.items()}
    clientes = montar_ranking(filtradas, "contrato", "qtd")
    col_praca, col_cliente = st.columns(2)
    with col_praca:
        _render_pracas(pracas, cores_pracas)
    with col_cliente:
        _render_lista(
            clientes,
            "Clientes com mais entradas",
            _cor_do_tema(COR_OUTRAS),
            praca_por_item=dict(
                zip(filtradas["contrato"], filtradas["nome_praca"], strict=True)
            ),
            cores_pracas=cores_pracas,
        )

    _render_secao("O que está sendo reparado")
    equipamentos = montar_ranking(filtradas, "equipamento", "qtd")
    tipos_servico = montar_ranking(
        montar_servicos_executados_por_tipo(aplicar_filtros(servicos, filtros)),
        "servico_executado",
        "quantidade_servicos",
    )
    col_equipamento, col_servico = st.columns(2)
    with col_equipamento:
        _render_lista(
            equipamentos, "Equipamentos com mais entradas", _cor_do_tema(COR_EQUIPAMENTOS)
        )
    with col_servico:
        _render_lista(tipos_servico, "Serviços mais executados", _cor_do_tema(COR_SERVICOS))

    _render_detalhe(
        filtradas,
        {
            "Praça": pracas,
            "Cliente": clientes,
            "Equipamento": equipamentos,
            "Serviço": tipos_servico,
        },
    )
