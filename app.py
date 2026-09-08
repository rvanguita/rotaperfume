from __future__ import annotations

import os
from datetime import date

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from rota_perfume.assistant import ask, load_profiles
from rota_perfume.config import DB_PATH, REFERENCE_DATE
from rota_perfume.database import query_df
from rota_perfume.writeback import ReturnPayload, register_return

st.set_page_config(page_title="Rota do Perfume", page_icon="🧭", layout="wide")

# Todo o texto voltado a pessoas está em português do Brasil.

PRIMARY = "#0072B2"
ACCENT = "#E69F00"
GOOD = "#009E73"
BAD = "#D55E00"

# Cores categóricas seguras para daltonismo (ordem de referência do dataviz); "Sem segmento" é cinza.
CATEGORICAL = (
    "#2a78d6",
    "#eb6834",
    "#1baf7a",
    "#eda100",
    "#e87ba4",
    "#008300",
    "#4a3aa7",
    "#e34948",
)
TOTAL_LINE = "#2b2b2b"
NO_SEGMENT_COLOR = "#9aa0a6"

CHANNEL_LABELS = {
    "Visita": "Visita em campo",
    "App": "App",
    "Telefone": "Telefone",
    "WhatsApp": "WhatsApp",
}
SEGMENT_LABELS = {
    "Perfumaria": "Perfumaria",
    "Farmácia": "Farmácia",
    "Revendedora autônoma": "Revendedora autônoma",
    "E-commerce": "E-commerce",
    "Salão de beleza": "Salão de beleza",
    "Loja de shopping": "Loja de shopping",
    "Loja de departamento": "Loja de departamento",
    "Quiosque": "Quiosque",
    "Sem segmento": "Sem segmento",
}
CATEGORY_LABELS = {
    "Eau de Parfum": "Eau de Parfum",
    "Óleo Concentrado": "Óleo Concentrado",
    "Bakhoor": "Bakhoor",
    "Body Splash": "Body Splash",
    "Kit Presente": "Kit Presente",
    "Água Perfumada": "Água Perfumada",
    "Incenso": "Incenso",
    "Difusor de Ambiente": "Difusor de Ambiente",
    "Hidratante Corporal": "Hidratante Corporal",
    "Sabonete Artesanal": "Sabonete Artesanal",
}
STATUS_LABELS = {
    "vendeu": "Vendeu",
    "vai_pensar": "Vai pensar",
    "sem_interesse": "Sem interesse",
    "nao_atendeu": "Não atendeu",
}
STAGE_LABELS = {
    "Fechado ganho": "Fechado ganho",
    "Fechado perdido": "Fechado perdido",
    "Negociação": "Negociação",
    "Proposta enviada": "Proposta enviada",
    "Prospecção": "Prospecção",
    "Qualificação": "Qualificação",
}
ORIGIN_LABELS = {
    "Feira de beleza": "Feira de beleza",
    "Inbound site": "Site (inbound)",
    "Indicação": "Indicação",
    "Instagram": "Instagram",
    "Prospecção ativa": "Prospecção ativa",
    "Reativação": "Reativação",
    "WhatsApp": "WhatsApp",
}


REFERENCE = pd.Timestamp(REFERENCE_DATE)
TRAILING_START = (REFERENCE.replace(day=1) - pd.DateOffset(months=11)).date()


def brl(value: float) -> str:
    return f"R$ {value:,.2f}"


def pct(value: float, digits: int = 1) -> str:
    if value is None or pd.isna(value):
        return "—"
    return f"{100 * value:.{digits}f}%"


def style_fig(fig):
    """Estilo compartilhado dos gráficos: margens compactas, legenda no topo, grade leve."""
    fig.update_layout(
        title_font_size=15,
        margin={"t": 54, "r": 16, "b": 8, "l": 8},
        legend={
            "orientation": "h",
            "yanchor": "bottom",
            "y": 1.02,
            "xanchor": "left",
            "x": 0,
            "title": "",
        },
        hoverlabel={"bgcolor": "white"},
        plot_bgcolor="rgba(0,0,0,0)",
    )
    fig.update_xaxes(showgrid=True, gridcolor="rgba(0,0,0,0.07)", zeroline=False)
    fig.update_yaxes(showgrid=False, zeroline=False)
    return fig


def segment_color(segment: str) -> str:
    """Cor estável por segmento de cliente; cinza para o balde não classificado."""
    order = list(SEGMENT_LABELS)
    if segment == "Sem segmento" or segment not in order:
        return NO_SEGMENT_COLOR
    return CATEGORICAL[order.index(segment) % len(CATEGORICAL)]


def total_by_type_figure(
    total: pd.DataFrame,
    per_type: pd.DataFrame,
    *,
    x: str,
    y: str,
    type_col: str,
    title: str,
    x_title: str,
    y_title: str,
    hover: str,
    label_map: dict[str, str],
    color_of=segment_color,
    x_kwargs: dict | None = None,
) -> go.Figure:
    """Uma linha ``Total`` em destaque mais uma linha fina por tipo, nos mesmos eixos."""
    fig = go.Figure()
    ordered = total.sort_values(x)
    fig.add_scatter(
        x=ordered[x],
        y=ordered[y],
        name="Total",
        mode="lines+markers",
        line={"color": TOTAL_LINE, "width": 3},
        marker={"size": 6},
        hovertemplate=f"Total · {hover}",
    )
    for value, group in per_type.groupby(type_col, sort=False):
        group = group.sort_values(x)
        name = label_map.get(value, value)
        fig.add_scatter(
            x=group[x],
            y=group[y],
            name=name,
            mode="lines+markers",
            line={"color": color_of(value), "width": 1.5},
            marker={"size": 4},
            opacity=0.9,
            hovertemplate=f"{name} · {hover}",
        )
    fig.update_layout(title=title, xaxis_title=x_title, yaxis_title=y_title)
    fig.update_yaxes(ticksuffix="%", rangemode="tozero")
    if x_kwargs:
        fig.update_xaxes(**x_kwargs)
    return style_fig(fig)


def ensure_ready() -> None:
    if not DB_PATH.exists():
        st.error("O banco de dados local ainda não existe. Rode `make pipeline` primeiro.")
        st.stop()


def page_home() -> None:
    st.title("Rota do Perfume")
    st.write(
        "Dos dados de origem à ação comercial: um projeto local que organiza os dados, "
        "prevê a propensão de compra e transforma os resultados em uma fila acionável."
    )
    try:
        with st.spinner("Carregando a visão geral do projeto…"):
            summary = query_df("""
                SELECT
                  (SELECT sum(linhas) FROM bronze._raw_arquivos) AS linhas_origem,
                  (SELECT count(*) FROM gold.fato_vendas) AS linhas_fato,
                  (SELECT count(DISTINCT cliente_id) FROM gold.fato_vendas) AS clientes,
                  (SELECT count(DISTINCT pedido_id) FROM gold.fato_vendas) AS pedidos,
                  (SELECT sum(receita) FROM gold.fato_vendas) AS receita,
                  (SELECT min(data_pedido) FROM gold.fato_vendas) AS inicio,
                  (SELECT max(data_pedido) FROM gold.fato_vendas) AS fim,
                  (SELECT count(*) FROM gold.catalogo_produtos) AS produtos,
                  (SELECT count(*) FROM gold.catalogo_produtos
                   WHERE NOT descontinuado) AS produtos_ativos,
                  (SELECT count(*) FROM (
                     SELECT table_name FROM duckdb_tables() WHERE schema_name='gold'
                     UNION ALL
                     SELECT view_name FROM duckdb_views() WHERE schema_name='gold'
                   )) AS objetos_gold,
                  (SELECT auc FROM gold.modelo_metricas
                   ORDER BY _treinado_em DESC LIMIT 1) AS auc,
                  (SELECT lift_top200 FROM gold.modelo_metricas
                   ORDER BY _treinado_em DESC LIMIT 1) AS lift,
                  (SELECT count(*) FROM gold.fila_semanal) AS contatos,
                  (SELECT count(DISTINCT vendedor) FROM gold.fila_semanal) AS vendedores
            """).iloc[0]
            channels = query_df("""
                SELECT * FROM gold.desempenho_canais ORDER BY receita DESC
            """)
            catalog = query_df("""
                SELECT * FROM gold.catalogo_produtos ORDER BY receita DESC, sku
            """)
    except Exception as exc:  # noqa: BLE001 - limite da página exibido ao usuário
        st.error(f"Não foi possível carregar a página inicial: {exc}")
        return

    period = (
        f"{pd.Timestamp(summary['inicio']).strftime('%m/%Y')} – "
        f"{pd.Timestamp(summary['fim']).strftime('%m/%Y')}"
    )
    metrics = st.columns(6)
    metrics[0].metric("Linhas de origem", f"{int(summary['linhas_origem']):,}")
    metrics[1].metric("Clientes com vendas", f"{int(summary['clientes']):,}")
    metrics[2].metric("Pedidos", f"{int(summary['pedidos']):,}")
    metrics[3].metric("Receita líquida", brl(float(summary["receita"])))
    metrics[4].metric(
        "Produtos", int(summary["produtos"]), f"{int(summary['produtos_ativos'])} ativos"
    )
    metrics[5].metric("Período", period)

    st.subheader("Produtos de dados do projeto")
    product_columns = st.columns(4)
    with product_columns[0].container(border=True):
        st.markdown("**Lakehouse local**")
        st.write(
            "O bronze preserva os dados de origem, o silver aplica os contratos e o gold "
            "serve os usuários."
        )
        st.caption(
            f"{int(summary['linhas_fato']):,} linhas de fato · "
            f"{int(summary['objetos_gold'])} objetos gold"
        )
    with product_columns[1].container(border=True):
        st.markdown("**Propensão de compra**")
        st.write("Um modelo local prioriza os clientes com maior chance de comprar em sete dias.")
        st.caption(f"AUC {float(summary['auc']):.3f} · lift top 200 {float(summary['lift']):.2f}×")
    with product_columns[2].container(border=True):
        st.markdown("**Ativação comercial**")
        st.write("A fila semanal combina score, carteira atual, motivo e produto sugerido.")
        st.caption(f"{int(summary['contatos'])} contatos · {int(summary['vendedores'])} vendedores")
    with product_columns[3].container(border=True):
        st.markdown("**Assistente e feedback**")
        st.write("Perguntas com SQL visível e write-back validado fecham o ciclo de aprendizado.")
        st.caption("Acesso de leitura controlado · quatro desfechos padronizados")

    st.subheader("Canais de venda")
    if channels.empty:
        st.info("Ainda não há vendas para comparar entre os canais.")
    else:
        channels = channels.copy()
        channels["channel"] = channels["canal"].map(CHANNEL_LABELS).fillna(channels["canal"])
        channel_chart = px.bar(
            channels.sort_values("receita"),
            x="receita",
            y="channel",
            orientation="h",
            title="Receita líquida por canal",
            labels={"receita": "Receita líquida (R$)", "channel": "Canal"},
            color_discrete_sequence=[PRIMARY],
            custom_data=["participacao_receita", "pedidos", "clientes", "ticket_medio"],
        )
        channel_chart.update_traces(
            hovertemplate=(
                "%{y}: R$ %{x:,.2f}<br>Participação: %{customdata[0]:.1%}"
                "<br>Pedidos: %{customdata[1]:,.0f}<br>Clientes: %{customdata[2]:,.0f}"
                "<br>Ticket médio: R$ %{customdata[3]:,.2f}<extra></extra>"
            )
        )
        left, right = st.columns([3, 2])
        left.plotly_chart(channel_chart, width="stretch")
        channel_table = channels[
            [
                "channel",
                "receita",
                "participacao_receita",
                "margem_percentual",
                "pedidos",
                "clientes",
                "ticket_medio",
                "valor_devolvido",
            ]
        ].copy()
        right.dataframe(
            channel_table,
            width="stretch",
            hide_index=True,
            column_config={
                "channel": "Canal",
                "receita": st.column_config.NumberColumn("Receita", format="R$ %.2f"),
                "participacao_receita": st.column_config.NumberColumn(
                    "Participação", format="percent"
                ),
                "margem_percentual": st.column_config.NumberColumn("Margem", format="percent"),
                "pedidos": st.column_config.NumberColumn("Pedidos", format="localized"),
                "clientes": st.column_config.NumberColumn("Clientes", format="localized"),
                "ticket_medio": st.column_config.NumberColumn("Ticket médio", format="R$ %.2f"),
                "valor_devolvido": st.column_config.NumberColumn("Devoluções", format="R$ %.2f"),
            },
        )

    st.subheader("Portfólio de produtos")
    filter_columns = st.columns([2, 2, 2, 3])
    brands = filter_columns[0].multiselect(
        "Marca", sorted(catalog["marca"].dropna().unique().tolist())
    )
    categories = filter_columns[1].multiselect(
        "Categoria",
        sorted(catalog["categoria"].dropna().unique().tolist()),
        format_func=lambda value: CATEGORY_LABELS.get(value, value),
    )
    status = filter_columns[2].selectbox("Situação", ["Somente ativos", "Todos", "Descontinuados"])
    search = filter_columns[3].text_input("Buscar produto ou SKU")
    filtered = catalog.copy()
    if brands:
        filtered = filtered[filtered["marca"].isin(brands)]
    if categories:
        filtered = filtered[filtered["categoria"].isin(categories)]
    if status == "Somente ativos":
        filtered = filtered[~filtered["descontinuado"]]
    elif status == "Descontinuados":
        filtered = filtered[filtered["descontinuado"]]
    if search.strip():
        matches = filtered["sku"].str.contains(search.strip(), case=False, regex=False) | filtered[
            "descricao"
        ].str.contains(search.strip(), case=False, regex=False)
        filtered = filtered[matches]
    if filtered.empty:
        st.info("Nenhum produto corresponde aos filtros selecionados.")
        return
    filtered = filtered.copy()
    filtered["status"] = "Disponível"
    filtered.loc[filtered["ruptura"], "status"] = "Em ruptura"
    filtered.loc[filtered["descontinuado"], "status"] = "Descontinuado"
    filtered["category"] = filtered["categoria"].map(CATEGORY_LABELS).fillna(filtered["categoria"])
    st.caption(
        f"{len(filtered)} produto(s) · {filtered['marca'].nunique()} marca(s) · "
        f"{filtered['categoria'].nunique()} categoria(s)"
    )
    category_counts = filtered.groupby("category", as_index=False).size().sort_values("size")
    chart_column, table_column = st.columns([2, 3])
    chart_column.plotly_chart(
        px.bar(
            category_counts,
            x="size",
            y="category",
            orientation="h",
            title="Produtos por categoria",
            labels={"size": "Produtos", "category": "Categoria"},
            color_discrete_sequence=[ACCENT],
        ),
        width="stretch",
    )
    table_column.dataframe(
        filtered[
            [
                "sku",
                "descricao",
                "marca",
                "category",
                "nota_olfativa",
                "preco_tabela",
                "status",
                "saldo_estoque",
                "receita",
            ]
        ],
        width="stretch",
        hide_index=True,
        height=440,
        column_config={
            "sku": "SKU",
            "descricao": "Produto",
            "marca": "Marca",
            "category": "Categoria",
            "nota_olfativa": "Nota olfativa",
            "preco_tabela": st.column_config.NumberColumn("Preço", format="R$ %.2f"),
            "status": "Situação",
            "saldo_estoque": st.column_config.NumberColumn("Estoque", format="localized"),
            "receita": st.column_config.NumberColumn("Receita", format="R$ %.2f"),
        },
    )


def page_overview() -> None:
    st.title("Visão Geral de Vendas")
    st.caption("Resultados realizados · fonte: gold.fato_vendas · atualizado pelo pipeline local")
    options = query_df("SELECT DISTINCT ano, segmento, cidade FROM gold.fato_vendas")
    year_options = sorted(int(value) for value in options["ano"].unique())
    c1, c2, c3 = st.columns(3)
    years = c1.multiselect("Ano", year_options, default=year_options)
    segments = c2.multiselect(
        "Segmento",
        sorted(str(value) for value in options["segmento"].dropna().unique()),
        format_func=lambda value: SEGMENT_LABELS.get(value, value),
    )
    cities = c3.multiselect(
        "Cidade", sorted(str(value) for value in options["cidade"].dropna().unique())
    )
    clauses, params = ["ano IN (SELECT unnest(?::INTEGER[]))"], [years]
    if segments:
        clauses.append("segmento IN (SELECT unnest(?::VARCHAR[]))")
        params.append(segments)
    if cities:
        clauses.append("cidade IN (SELECT unnest(?::VARCHAR[]))")
        params.append(cities)
    where = " AND ".join(clauses)
    with st.spinner("Consultando o lakehouse local…"):
        fact = query_df(f"SELECT * FROM gold.fato_vendas WHERE {where}", params)
    if fact.empty:
        st.info(
            "Nenhuma venda corresponde aos filtros. Amplie a seleção de ano, segmento ou cidade."
        )
        return
    revenue = float(fact["receita"].sum())
    margin = float(fact["margem"].sum())
    orders = int(fact["pedido_id"].nunique())
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Receita líquida", brl(revenue), help="Inclui devoluções negativas")
    k2.metric("Margem", brl(margin), f"{100 * margin / revenue:.1f}%")
    k3.metric("Pedidos", f"{orders:,}")
    k4.metric("Ticket médio", brl(revenue / orders))
    monthly = fact.groupby(["ano", "mes"], as_index=False)["receita"].sum()
    monthly["period"] = pd.to_datetime({"year": monthly.ano, "month": monthly.mes, "day": 1})
    brand = fact.groupby("marca", as_index=False)["receita"].sum().nlargest(10, "receita")
    category = fact.groupby("categoria", as_index=False).agg(
        receita=("receita", "sum"), margem=("margem", "sum")
    )
    category["margem_pct"] = 100 * category["margem"] / category["receita"]
    category = category.sort_values("margem_pct")
    channel = fact.groupby("canal", as_index=False)["receita"].sum().sort_values("receita")
    channel["channel"] = channel["canal"].map(CHANNEL_LABELS).fillna(channel["canal"])
    category["category"] = category["categoria"].map(CATEGORY_LABELS).fillna(category["categoria"])
    a, b = st.columns(2)
    a.plotly_chart(
        px.line(
            monthly,
            x="period",
            y="receita",
            markers=True,
            title="A receita acompanha os picos antes das datas sazonais",
            labels={"period": "Período", "receita": "Receita (R$)"},
            color_discrete_sequence=[PRIMARY],
        ),
        width="stretch",
    )
    b.plotly_chart(
        px.bar(
            brand.sort_values("receita"),
            x="receita",
            y="marca",
            orientation="h",
            title="Dez maiores marcas por receita",
            labels={"receita": "Receita (R$)", "marca": "Marca"},
            color_discrete_sequence=[ACCENT],
        ),
        width="stretch",
    )
    a, b = st.columns(2)
    a.plotly_chart(
        px.bar(
            category,
            x="margem_pct",
            y="category",
            orientation="h",
            title="Percentual de margem por categoria",
            labels={"margem_pct": "Margem (%)", "category": "Categoria"},
            color_discrete_sequence=[GOOD],
        ),
        width="stretch",
    )
    b.plotly_chart(
        px.bar(
            channel,
            x="receita",
            y="channel",
            orientation="h",
            title="Receita por canal",
            labels={"receita": "Receita (R$)", "channel": "Canal"},
            color_discrete_sequence=[PRIMARY],
        ),
        width="stretch",
    )
    clients = (
        fact.groupby(["cliente_id", "razao_social", "segmento", "cidade"], as_index=False)[
            "receita"
        ]
        .sum()
        .nlargest(20, "receita")
    )
    clients = clients.rename(
        columns={
            "cliente_id": "ID do cliente",
            "razao_social": "Cliente",
            "segmento": "Segmento",
            "cidade": "Cidade",
            "receita": "Receita",
        }
    )
    clients["Segmento"] = clients["Segmento"].map(SEGMENT_LABELS).fillna(clients["Segmento"])
    st.subheader("20 maiores clientes")
    st.dataframe(
        clients,
        width="stretch",
        hide_index=True,
        column_config={"Receita": st.column_config.NumberColumn(format="R$ %.2f")},
    )


def page_sales_team() -> None:
    st.title("Equipe de Vendas")
    st.caption(
        f"Desempenho da força de vendas · últimos 12 meses ({TRAILING_START:%m/%Y} – "
        f"{REFERENCE:%m/%Y}) · fonte: gold.mart_vendas_por_vendedor + gold.dim_vendedor"
    )
    try:
        rep_month = query_df(
            """
            SELECT m.vendedor_id, m.vendedor, make_date(m.ano, m.mes, 1) AS periodo,
                   m.receita, m.margem, m.meta, m.clientes_atendidos,
                   v.regiao, v.uf, v.ativo
            FROM gold.mart_vendas_por_vendedor m
            JOIN gold.dim_vendedor v USING (vendedor_id)
            ORDER BY m.vendedor_id, periodo
            """
        )
        channel_rep = query_df(
            """
            SELECT vendedor_id, canal, sum(receita) AS receita
            FROM gold.fato_vendas
            WHERE data_pedido >= ?::DATE
            GROUP BY vendedor_id, canal
            """,
            [str(TRAILING_START)],
        )
    except Exception as exc:  # noqa: BLE001 - limite da página exibido ao usuário
        st.error(f"Não foi possível carregar a página da equipe de vendas: {exc}")
        return

    for frame, columns in ((rep_month, ["receita", "margem", "meta"]), (channel_rep, ["receita"])):
        frame[columns] = frame[columns].astype(float)
    rep_month["periodo"] = pd.to_datetime(rep_month["periodo"])

    regions = sorted(rep_month["regiao"].dropna().unique().tolist())
    f1, f2 = st.columns([3, 2])
    picked_regions = f1.multiselect("Região", regions, default=regions)
    status = f2.selectbox("Situação do vendedor", ["Somente ativos", "Todos", "Somente desligados"])
    if not picked_regions:
        st.info("Selecione ao menos uma região para ver o desempenho da equipe de vendas.")
        return

    scoped = rep_month[rep_month["regiao"].isin(picked_regions)]
    if status == "Somente ativos":
        scoped = scoped[scoped["ativo"]]
    elif status == "Somente desligados":
        scoped = scoped[~scoped["ativo"]]
    if scoped.empty:
        st.info("Nenhum vendedor corresponde aos filtros de região e situação selecionados.")
        return

    trailing = scoped[scoped["periodo"] >= REFERENCE.replace(day=1) - pd.DateOffset(months=11)]
    trailing = trailing.copy()
    trailing["rev_per_customer"] = trailing["receita"] / trailing["clientes_atendidos"].where(
        trailing["clientes_atendidos"] > 0
    )
    per_rep = trailing.groupby(
        ["vendedor_id", "vendedor", "regiao", "uf", "ativo"], as_index=False
    ).agg(
        receita=("receita", "sum"),
        margem=("margem", "sum"),
        meta=("meta", "sum"),
        clientes_med=("clientes_atendidos", "mean"),
        rev_per_customer=("rev_per_customer", "mean"),
        active_months=("receita", lambda column: int((column > 0).sum())),
    )
    per_rep["margem_pct"] = per_rep["margem"] / per_rep["receita"].where(per_rep["receita"] != 0)
    per_rep["attainment"] = per_rep["receita"] / per_rep["meta"].where(per_rep["meta"] > 0)

    last3 = REFERENCE.replace(day=1) - pd.DateOffset(months=2)
    prior3 = REFERENCE.replace(day=1) - pd.DateOffset(months=5)
    recent = trailing[trailing["periodo"] >= last3].groupby("vendedor_id")["receita"].sum()
    earlier = (
        trailing[(trailing["periodo"] >= prior3) & (trailing["periodo"] < last3)]
        .groupby("vendedor_id")["receita"]
        .sum()
    )
    trend = ((recent - earlier) / earlier.where(earlier > 0)).rename("trend_pct")
    per_rep = per_rep.merge(trend, on="vendedor_id", how="left")

    total_reps = int(per_rep.shape[0])
    active_reps = int(per_rep["ativo"].sum())
    team_revenue = float(per_rep["receita"].sum())
    team_quota = float(per_rep["meta"].sum())
    attainment = team_revenue / team_quota if team_quota else float("nan")
    below = int((per_rep["attainment"] < 1).sum())
    active_revenue = float(per_rep.loc[per_rep["ativo"], "receita"].sum())

    k1, k2, k3, k4, k5 = st.columns(5)
    k1.metric("Vendedores no recorte", f"{total_reps}", f"{active_reps} ativos")
    k2.metric(
        "Receita por vendedor ativo",
        brl(active_revenue / active_reps) if active_reps else "—",
        help="Receita dos últimos 12 meses dividida pelo número de vendedores ativos no recorte",
    )
    k3.metric("Atingimento de meta da equipe", pct(attainment), "alvo 100%")
    k4.metric("Vendedores abaixo da meta", f"{below}", f"{pct(below / total_reps)} do recorte")
    k5.metric(
        "Receita / cliente (mediana)",
        brl(float(per_rep["rev_per_customer"].median())),
        help="Receita mensal por cliente atendido, no vendedor mediano",
    )

    ranked = per_rep.dropna(subset=["attainment"]).sort_values("attainment").copy()
    ranked["label"] = ranked["vendedor"] + "  ·  " + ranked["regiao"]
    ranked["quota_status"] = (
        ranked["attainment"].ge(1).map({True: "Bate a meta", False: "Abaixo da meta"})
    )
    attainment_fig = px.bar(
        ranked,
        x="attainment",
        y="label",
        orientation="h",
        title="Atingimento de meta nos últimos 12 meses por vendedor",
        labels={"attainment": "Receita ÷ meta", "label": ""},
        color="quota_status",
        color_discrete_map={"Bate a meta": GOOD, "Abaixo da meta": BAD},
        custom_data=["receita", "meta", "clientes_med"],
    )
    attainment_fig.add_vline(x=1, line_dash="dash", line_color="#555")
    attainment_fig.update_traces(
        hovertemplate=(
            "%{y}<br>Atingimento: %{x:.0%}<br>Receita: R$ %{customdata[0]:,.0f}"
            "<br>Meta: R$ %{customdata[1]:,.0f}"
            "<br>Clientes/mês (méd.): %{customdata[2]:.0f}<extra></extra>"
        )
    )
    attainment_fig.update_xaxes(tickformat=".0%")
    attainment_fig.update_layout(showlegend=False, height=max(360, 22 * len(ranked)))
    st.plotly_chart(style_fig(attainment_fig), width="stretch")

    monthly = trailing.groupby("periodo", as_index=False).agg(
        revenue=("receita", "sum"), quota=("meta", "sum")
    )
    monthly_long = monthly.melt("periodo", ["revenue", "quota"], "series", "value")
    monthly_long["series"] = monthly_long["series"].map(
        {"revenue": "Receita", "quota": "Capacidade de meta"}
    )
    capacity_fig = px.line(
        monthly_long,
        x="periodo",
        y="value",
        color="series",
        markers=True,
        title="Receita mensal frente à capacidade de meta",
        labels={"periodo": "Período", "value": "R$", "series": ""},
        color_discrete_map={"Receita": PRIMARY, "Capacidade de meta": ACCENT},
    )
    capacity_fig.update_yaxes(rangemode="tozero")

    by_region = (
        scoped[scoped["periodo"] >= REFERENCE.replace(day=1) - pd.DateOffset(months=11)]
        .groupby("regiao", as_index=False)
        .agg(receita=("receita", "sum"), meta=("meta", "sum"), reps=("vendedor_id", "nunique"))
    )
    by_region["attainment"] = by_region["receita"] / by_region["meta"].where(by_region["meta"] > 0)
    by_region = by_region.sort_values("receita")
    by_region["tag"] = by_region["attainment"].map(lambda value: f"{value:.0%} da meta")
    region_fig = px.bar(
        by_region,
        x="receita",
        y="regiao",
        orientation="h",
        text="tag",
        title="Receita e atingimento de meta por região",
        labels={"receita": "Receita dos últimos 12 meses (R$)", "regiao": "Região"},
        color_discrete_sequence=[PRIMARY],
        custom_data=["reps", "attainment"],
    )
    region_fig.update_traces(
        textposition="outside",
        hovertemplate=(
            "%{y}<br>Receita: R$ %{x:,.0f}<br>Vendedores: %{customdata[0]}"
            "<br>Atingimento: %{customdata[1]:.0%}<extra></extra>"
        ),
    )

    left, right = st.columns(2)
    left.plotly_chart(style_fig(capacity_fig), width="stretch")
    right.plotly_chart(style_fig(region_fig), width="stretch")

    scatter = per_rep.dropna(subset=["rev_per_customer", "clientes_med"])
    productivity_fig = px.scatter(
        scatter,
        x="clientes_med",
        y="rev_per_customer",
        size="receita",
        color="regiao",
        hover_name="vendedor",
        title="Cobertura de contas vs. valor por conta",
        labels={
            "clientes_med": "Clientes atendidos por mês (méd.)",
            "rev_per_customer": "Receita mensal por cliente (R$)",
            "regiao": "Região",
        },
        size_max=26,
    )
    if not scatter.empty:
        productivity_fig.add_vline(
            x=float(scatter["clientes_med"].median()), line_dash="dot", line_color="#999"
        )
        productivity_fig.add_hline(
            y=float(scatter["rev_per_customer"].median()), line_dash="dot", line_color="#999"
        )

    top_reps = per_rep.nlargest(10, "receita")
    mix = channel_rep.merge(top_reps[["vendedor_id", "vendedor"]], on="vendedor_id")
    left, right = st.columns(2)
    left.plotly_chart(style_fig(productivity_fig), width="stretch")
    if mix.empty:
        right.info("Sem vendas por canal para os vendedores do recorte.")
    else:
        mix["canal"] = mix["canal"].map(CHANNEL_LABELS).fillna(mix["canal"])
        mix["share"] = mix["receita"] / mix.groupby("vendedor_id")["receita"].transform("sum")
        order = top_reps.sort_values("receita")["vendedor"].tolist()
        mix_fig = px.bar(
            mix,
            x="share",
            y="vendedor",
            color="canal",
            orientation="h",
            title="Mix de canais dos dez vendedores de maior receita",
            labels={"share": "Participação na receita", "vendedor": "", "canal": "Canal"},
            category_orders={"vendedor": order},
        )
        mix_fig.update_xaxes(tickformat=".0%")
        right.plotly_chart(style_fig(mix_fig), width="stretch")

    st.subheader("Placar dos vendedores")
    scorecard = per_rep.sort_values("receita", ascending=False).copy()
    scorecard["status"] = scorecard["ativo"].map({True: "Ativo", False: "Desligado"})
    st.dataframe(
        scorecard[
            [
                "vendedor",
                "regiao",
                "uf",
                "status",
                "receita",
                "margem_pct",
                "attainment",
                "clientes_med",
                "rev_per_customer",
                "trend_pct",
                "active_months",
            ]
        ],
        width="stretch",
        hide_index=True,
        height=430,
        column_config={
            "vendedor": "Vendedor",
            "regiao": "Região",
            "uf": "UF",
            "status": "Situação",
            "receita": st.column_config.NumberColumn("Receita 12m", format="R$ %.0f"),
            "margem_pct": st.column_config.NumberColumn("Margem", format="percent"),
            "attainment": st.column_config.NumberColumn("Atingimento de meta", format="percent"),
            "clientes_med": st.column_config.NumberColumn("Clientes/mês (méd.)", format="%.0f"),
            "rev_per_customer": st.column_config.NumberColumn(
                "Receita / cliente", format="R$ %.0f"
            ),
            "trend_pct": st.column_config.NumberColumn("Tendência 3m", format="percent"),
            "active_months": st.column_config.NumberColumn("Meses ativos", format="localized"),
        },
    )

    top_region = by_region.sort_values("receita", ascending=False).iloc[0]
    region_share = float(top_region["receita"]) / float(by_region["receita"].sum())
    rep_share = float(top_region["reps"]) / total_reps
    worst = per_rep.dropna(subset=["attainment"]).sort_values("attainment").iloc[0]
    billing = per_rep[per_rep["receita"] > 0]["receita"]
    spread = float(billing.max()) / float(billing.min()) if not billing.empty else 0.0
    dismissed_share = (
        float(per_rep.loc[~per_rep["ativo"], "receita"].sum()) / team_revenue
        if team_revenue
        else 0.0
    )
    st.subheader("O que se destaca nesta seleção")
    bullets = [
        (
            f"- **{below} de {total_reps}** vendedores ({pct(below / total_reps)}) estão abaixo da "
            f"meta nos últimos 12 meses; a maior lacuna é **{worst['vendedor']}** em "
            f"{worst['regiao']}, com **{worst['attainment']:.0%}** do alvo."
        ),
        (
            f"- **{top_region['regiao']}** gera **{pct(region_share)}** da receita do recorte "
            f"com **{pct(rep_share)}** dos vendedores — a maior concentração regional."
        ),
        (
            f"- O maior vendedor fatura **{spread:.1f}×** o de menor faturamento na janela — uma "
            f"dispersão ampla a reduzir com coaching ou rebalanceamento de território."
        ),
    ]
    if dismissed_share > 0:
        bullets.append(
            f"- Vendedores desligados ainda respondem por **{pct(dismissed_share)}** da receita "
            f"recente; essas carteiras precisam de reatribuição para proteger o run rate."
        )
    st.markdown("\n".join(bullets))


def page_revenue_forecast() -> None:
    st.title("Previsão de Faturamento")
    st.caption(
        f"Projeção de receita líquida para três meses após {REFERENCE:%m/%Y} · fontes Gold locais"
    )
    try:
        history = query_df("""
            SELECT make_date(ano, mes, 1) AS mes, receita
            FROM gold.receita_mensal ORDER BY ano, mes
        """)
        forecast = query_df("SELECT * FROM gold.forecast_faturamento_3m ORDER BY mes")
        models = query_df("""
            SELECT * FROM gold.forecast_faturamento_modelos
            ORDER BY wape, rmse, modelo
        """)
        backtest = query_df("""
            SELECT * FROM gold.forecast_faturamento_backtest
            ORDER BY mes_previsto, horizonte, modelo
        """)
    except Exception as exc:  # noqa: BLE001 - limite da página exibido ao usuário
        st.error(f"Não foi possível carregar a previsão de faturamento: {exc}")
        return

    monetary_columns = [
        "previsao",
        "limite_inferior_80",
        "limite_superior_80",
        "limite_inferior_95",
        "limite_superior_95",
    ]
    history["receita"] = history["receita"].astype(float)
    forecast[monetary_columns] = forecast[monetary_columns].astype(float)
    history["mes"] = pd.to_datetime(history["mes"])
    forecast["mes"] = pd.to_datetime(forecast["mes"])
    selected = models.loc[models["selecionado"]].iloc[0]

    k1, k2, k3, k4 = st.columns(4)
    k1.metric(
        "Previsão do próximo mês",
        brl(float(forecast.iloc[0]["previsao"])),
        forecast.iloc[0]["mes"].strftime("%m/%Y"),
    )
    k2.metric("Previsão de três meses", brl(float(forecast["previsao"].sum())))
    k3.metric("Modelo selecionado", str(selected["nome_modelo"]))
    k4.metric(
        "WAPE no backtest",
        f"{float(selected['wape']):.2f}%",
        f"MAPE {float(selected['mape']):.2f}%",
    )

    figure = go.Figure()
    figure.add_trace(
        go.Scatter(
            x=forecast["mes"],
            y=forecast["limite_superior_95"],
            mode="lines",
            line={"width": 0},
            hoverinfo="skip",
            showlegend=False,
        )
    )
    figure.add_trace(
        go.Scatter(
            x=forecast["mes"],
            y=forecast["limite_inferior_95"],
            mode="lines",
            line={"width": 0},
            fill="tonexty",
            fillcolor="rgba(0,114,178,0.10)",
            name="Intervalo empírico 95%",
            hovertemplate="Lim. inf. 95%: R$ %{y:,.0f}<extra></extra>",
        )
    )
    figure.add_trace(
        go.Scatter(
            x=forecast["mes"],
            y=forecast["limite_superior_80"],
            mode="lines",
            line={"width": 0},
            hoverinfo="skip",
            showlegend=False,
        )
    )
    figure.add_trace(
        go.Scatter(
            x=forecast["mes"],
            y=forecast["limite_inferior_80"],
            mode="lines",
            line={"width": 0},
            fill="tonexty",
            fillcolor="rgba(0,114,178,0.20)",
            name="Intervalo empírico 80%",
            hovertemplate="Lim. inf. 80%: R$ %{y:,.0f}<extra></extra>",
        )
    )
    figure.add_trace(
        go.Scatter(
            x=history["mes"],
            y=history["receita"],
            mode="lines+markers",
            name="Receita líquida realizada",
            line={"color": PRIMARY, "width": 2},
            hovertemplate="%{x|%b %Y}<br>Realizado: R$ %{y:,.0f}<extra></extra>",
        )
    )
    forecast_line = pd.concat(
        [
            history.tail(1).rename(columns={"receita": "previsao"})[["mes", "previsao"]],
            forecast[["mes", "previsao"]],
        ],
        ignore_index=True,
    )
    figure.add_trace(
        go.Scatter(
            x=forecast_line["mes"],
            y=forecast_line["previsao"],
            mode="lines+markers",
            name="Previsão",
            line={"color": ACCENT, "width": 3, "dash": "dash"},
            hovertemplate="%{x|%b %Y}<br>Previsão: R$ %{y:,.0f}<extra></extra>",
        )
    )
    figure.update_layout(
        title="Receita observada e previsão de três meses",
        yaxis_title="Receita líquida (R$)",
        xaxis_title="Mês",
        hovermode="x unified",
    )
    st.plotly_chart(style_fig(figure), width="stretch")

    historical_lookup = history.set_index("mes")["receita"]
    forecast_table = forecast.copy()
    forecast_table["Mesmo mês do ano anterior"] = (
        forecast_table["mes"] - pd.DateOffset(years=1)
    ).map(historical_lookup)
    forecast_table["Previsão vs. ano anterior"] = (
        forecast_table["previsao"] / forecast_table["Mesmo mês do ano anterior"] - 1
    )
    forecast_table = forecast_table.rename(
        columns={
            "mes": "Mês",
            "previsao": "Previsão",
            "limite_inferior_80": "Lim. inf. 80%",
            "limite_superior_80": "Lim. sup. 80%",
            "limite_inferior_95": "Lim. inf. 95%",
            "limite_superior_95": "Lim. sup. 95%",
        }
    )
    st.subheader("Tabela da previsão de três meses")
    st.dataframe(
        forecast_table[
            [
                "Mês",
                "Mesmo mês do ano anterior",
                "Previsão",
                "Previsão vs. ano anterior",
                "Lim. inf. 80%",
                "Lim. sup. 80%",
                "Lim. inf. 95%",
                "Lim. sup. 95%",
            ]
        ],
        width="stretch",
        hide_index=True,
        column_config={
            "Mês": st.column_config.DateColumn(format="MMM YYYY"),
            "Mesmo mês do ano anterior": st.column_config.NumberColumn(format="R$ %.2f"),
            "Previsão": st.column_config.NumberColumn(format="R$ %.2f"),
            "Previsão vs. ano anterior": st.column_config.NumberColumn(format="percent"),
            "Lim. inf. 80%": st.column_config.NumberColumn(format="R$ %.2f"),
            "Lim. sup. 80%": st.column_config.NumberColumn(format="R$ %.2f"),
            "Lim. inf. 95%": st.column_config.NumberColumn(format="R$ %.2f"),
            "Lim. sup. 95%": st.column_config.NumberColumn(format="R$ %.2f"),
        },
    )

    st.subheader("Ranking de modelos")
    leaderboard = models[
        [
            "nome_modelo",
            "observacoes_backtest",
            "mae",
            "rmse",
            "mape",
            "wape",
            "vies_percentual",
            "selecionado",
        ]
    ].rename(
        columns={
            "nome_modelo": "Modelo",
            "observacoes_backtest": "Previsões no backtest",
            "mae": "MAE",
            "rmse": "RMSE",
            "mape": "MAPE",
            "wape": "WAPE",
            "vies_percentual": "Viés",
            "selecionado": "Selecionado",
        }
    )
    st.dataframe(
        leaderboard,
        width="stretch",
        hide_index=True,
        column_config={
            "MAE": st.column_config.NumberColumn(format="R$ %.0f"),
            "RMSE": st.column_config.NumberColumn(format="R$ %.0f"),
            "MAPE": st.column_config.NumberColumn(format="%.2f%%"),
            "WAPE": st.column_config.NumberColumn(format="%.2f%%"),
            "Viés": st.column_config.NumberColumn(format="%.2f%%"),
        },
    )

    with st.expander("Detalhes do backtest do modelo selecionado"):
        selected_backtest = backtest[backtest["modelo"] == selected["modelo"]].copy()
        selected_backtest["mes_previsto"] = pd.to_datetime(selected_backtest["mes_previsto"])
        selected_backtest["data_corte"] = pd.to_datetime(selected_backtest["data_corte"])
        st.dataframe(
            selected_backtest[
                [
                    "data_corte",
                    "mes_previsto",
                    "horizonte",
                    "realizado",
                    "previsto",
                    "erro_absoluto",
                    "erro_percentual_absoluto",
                ]
            ].rename(
                columns={
                    "data_corte": "Corte de treino",
                    "mes_previsto": "Mês previsto",
                    "horizonte": "Horizonte",
                    "realizado": "Realizado",
                    "previsto": "Previsto",
                    "erro_absoluto": "Erro absoluto",
                    "erro_percentual_absoluto": "Erro percentual absoluto",
                }
            ),
            width="stretch",
            hide_index=True,
            column_config={
                "Corte de treino": st.column_config.DateColumn(format="MMM YYYY"),
                "Mês previsto": st.column_config.DateColumn(format="MMM YYYY"),
                "Realizado": st.column_config.NumberColumn(format="R$ %.2f"),
                "Previsto": st.column_config.NumberColumn(format="R$ %.2f"),
                "Erro absoluto": st.column_config.NumberColumn(format="R$ %.2f"),
                "Erro percentual absoluto": st.column_config.NumberColumn(format="percent"),
            },
        )

    st.info(
        "Uso para decisão: planeje estoque, cobrança e capacidade comercial em torno da "
        "previsão base, testando as decisões contra o intervalo de 80%."
    )
    st.warning(
        "A série tem apenas 24 observações mensais. Os intervalos são empíricos, não têm "
        "cobertura garantida, e a previsão não inclui campanhas futuras, mudanças de preço, "
        "inflação ou choques macroeconômicos. É um insumo de planejamento, não uma meta de vendas."
    )


def _avancado_pronto() -> bool:
    try:
        query_df("SELECT 1 FROM gold.forecast_faturamento_avancado_3m LIMIT 1")
    except Exception:  # noqa: BLE001 - tabela ausente até rodar a análise
        return False
    return True


def page_analise_previsao() -> None:
    st.title("Análise de Previsão")
    st.caption(
        f"Estudo avançado da previsão de faturamento de três meses após {REFERENCE:%m/%Y} · "
        "fontes gold.forecast_faturamento_avancado_*"
    )

    if not _avancado_pronto():
        st.info(
            "As tabelas `gold.forecast_faturamento_avancado_*` ainda não foram geradas. "
            "Rode `make forecast-analysis` ou gere agora."
        )
        if st.button("Gerar análise agora", type="primary"):
            with st.spinner("Executando a análise avançada… (~5 s)"):
                from rota_perfume.forecast_analysis import build_forecast_analysis

                build_forecast_analysis(write_report=False, write_tables=True)
            st.rerun()
        return

    from rota_perfume.forecast_analysis import (
        _calibration_display,
        _dm_display,
        _forecast_display,
        _leaderboard_display,
        _scenario_display,
        bootstrap_total,
    )

    history = query_df("""
        SELECT make_date(ano, mes, 1) AS mes, receita::DOUBLE AS receita
        FROM gold.receita_mensal ORDER BY ano, mes
    """)
    history["mes"] = pd.to_datetime(history["mes"])
    forecast = query_df("SELECT * FROM gold.forecast_faturamento_avancado_3m ORDER BY horizonte")
    leaderboard = query_df("""
        SELECT * FROM gold.forecast_faturamento_avancado_modelos ORDER BY wape, rmse, modelo
    """)
    dm = query_df("SELECT * FROM gold.forecast_faturamento_avancado_dm ORDER BY dm_estatistica")
    calibration = query_df("""
        SELECT * FROM gold.forecast_faturamento_avancado_calibragem ORDER BY nivel_nominal
    """)
    scenarios = query_df("""
        SELECT * FROM gold.forecast_faturamento_avancado_cenarios ORDER BY metodo, cenario, horizonte
    """)
    backtest = query_df("""
        SELECT * FROM gold.forecast_faturamento_avancado_backtest
        ORDER BY mes_previsto, horizonte, modelo
    """)
    forecast["mes"] = pd.to_datetime(forecast["mes"])

    selected = leaderboard.loc[leaderboard["selecionado"]].iloc[0]
    selected_model = str(selected["modelo"])
    total = float(forecast["previsao"].sum())
    prior_3m = float(
        history.set_index("mes").reindex(forecast["mes"] - pd.DateOffset(years=1))["receita"].sum()
    )
    boot = bootstrap_total(
        forecast[["previsao", "horizonte"]],
        backtest[["modelo", "horizonte", "erro"]],
        selected_model,
    )
    p05 = float(boot.loc[boot["quantil"] == "P05", "total_3m"].iloc[0])
    p95 = float(boot.loc[boot["quantil"] == "P95", "total_3m"].iloc[0])

    monthly_split = " / ".join(brl(v) for v in forecast.sort_values("horizonte")["previsao"])
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Previsão · 3 meses", brl(total), monthly_split)
    k2.metric(
        "Var. anual (mesmos 3 meses)",
        f"{(total / prior_3m - 1) * 100:+.1f}%" if prior_3m else "—",
        f"{brl(prior_3m)} no ano anterior",
    )
    k3.metric(
        f"Modelo: {selected['nome_modelo']}",
        f"WAPE {float(selected['wape']):.1f}%",
        f"MASE {float(selected['mase']):.2f} · cobertura 80% {float(selected['cobertura_80_pct']):.0f}%",
    )
    k4.metric("Faixa P05–P95 (3 meses)", f"{brl(p05)} – {brl(p95)}", "bootstrap, 5.000 amostragens")

    fan = go.Figure()
    fan.add_scatter(
        x=history["mes"],
        y=history["receita"],
        name="Realizado",
        mode="lines+markers",
        line={"color": "#2a78d6", "width": 2},
        hovertemplate="%{x|%b %Y}<br>R$ %{y:,.0f}<extra>Realizado</extra>",
    )
    fmonths = pd.concat([forecast["mes"], forecast["mes"][::-1]])
    fan.add_scatter(
        x=fmonths,
        y=pd.concat([forecast["limite_superior_95"], forecast["limite_inferior_95"][::-1]]),
        fill="toself",
        fillcolor="rgba(42,120,214,0.12)",
        line={"width": 0},
        name="Intervalo 95%",
        hoverinfo="skip",
    )
    fan.add_scatter(
        x=fmonths,
        y=pd.concat([forecast["limite_superior_80"], forecast["limite_inferior_80"][::-1]]),
        fill="toself",
        fillcolor="rgba(42,120,214,0.24)",
        line={"width": 0},
        name="Intervalo 80%",
        hoverinfo="skip",
    )
    fan.add_scatter(
        x=forecast["mes"],
        y=forecast["previsao"],
        name="Previsão",
        mode="lines+markers",
        line={"color": "#eb6834", "width": 3, "dash": "dash"},
        hovertemplate="%{x|%b %Y}<br>R$ %{y:,.0f}<extra>Previsão</extra>",
    )
    fan.update_layout(
        title="Receita mensal e previsão de três meses com intervalos conformais",
        yaxis_title="Receita líquida (R$)",
        xaxis_title="Mês",
        hovermode="x unified",
    )
    st.plotly_chart(style_fig(fan), width="stretch")

    st.subheader("Previsão de três meses")
    st.dataframe(_forecast_display(forecast), width="stretch", hide_index=True)

    st.subheader("Ranking de modelos")
    st.dataframe(_leaderboard_display(leaderboard), width="stretch", hide_index=True)

    st.subheader("Comparação de modelos (Diebold–Mariano vs. selecionado)")
    st.dataframe(_dm_display(dm), width="stretch", hide_index=True)
    st.caption(
        "Amostra pequena (33 pontos sobrepostos): p-valores por aproximação normal, indicativos."
    )

    st.subheader("Calibração dos intervalos de previsão")
    left, right = st.columns([1, 1])
    reliability = go.Figure()
    reliability.add_scatter(
        x=[40, 100],
        y=[40, 100],
        mode="lines",
        name="Calibração perfeita",
        line={"color": "rgba(0,0,0,0.35)", "dash": "dot"},
        hoverinfo="skip",
    )
    reliability.add_scatter(
        x=calibration["nivel_nominal"],
        y=calibration["cobertura_empirica"],
        mode="lines+markers",
        name="Cobertura empírica",
        line={"color": "#2a78d6", "width": 2},
        hovertemplate="Nominal %{x}%<br>Empírico %{y:.1f}%<extra></extra>",
    )
    reliability.update_layout(
        title="Nominal vs. empírico (conformal leave-one-out)",
        xaxis_title="Nível nominal (%)",
        yaxis_title="Cobertura empírica (%)",
    )
    reliability.update_xaxes(range=[45, 100])
    reliability.update_yaxes(range=[45, 100])
    left.plotly_chart(style_fig(reliability), width="stretch")
    right.dataframe(_calibration_display(calibration), width="stretch", hide_index=True)

    st.subheader("Tabela de cenários")
    st.dataframe(_scenario_display(scenarios), width="stretch", hide_index=True)

    st.subheader(f"Backtest de origem móvel — {selected['nome_modelo']}")
    sel_bt = backtest[backtest["modelo"] == selected_model].copy()
    sel_bt["mes_previsto"] = pd.to_datetime(sel_bt["mes_previsto"])
    actual = sel_bt.sort_values("mes_previsto").drop_duplicates("mes_previsto")
    bt_fig = go.Figure()
    bt_fig.add_scatter(
        x=actual["mes_previsto"],
        y=actual["realizado"],
        name="Realizado",
        mode="lines+markers",
        line={"color": "#2a78d6", "width": 2},
        hovertemplate="%{x|%b %Y}<br>R$ %{y:,.0f}<extra>Realizado</extra>",
    )
    bt_fig.add_scatter(
        x=sel_bt["mes_previsto"],
        y=sel_bt["previsto"],
        name="Previsão do backtest (h1–3)",
        mode="markers",
        marker={"color": "#eb6834", "size": 7, "opacity": 0.75},
        hovertemplate="%{x|%b %Y}<br>R$ %{y:,.0f}<extra>Previsão</extra>",
    )
    bt_fig.update_layout(
        title="Previsões fora da amostra vs. realizado", yaxis_title="Receita líquida (R$)"
    )
    st.plotly_chart(style_fig(bt_fig), width="stretch")


def page_queue() -> None:
    st.title("Fila Semanal")
    st.caption("Prioridade prevista · fonte: gold.fila_semanal · o score não é receita realizada")
    summary = query_df("""
        WITH ultima_metrica AS (
          SELECT * FROM gold.modelo_metricas ORDER BY _treinado_em DESC LIMIT 1
        )
        SELECT count(*) AS contatos, count(DISTINCT f.vendedor) AS vendedores,
               sum(score*ticket_medio) AS receita_esperada, sum(score) AS conversoes_estimadas,
               max(m.acertos_top200) AS acertos_top200, max(m.taxa_base) AS taxa_base,
               count(*) FILTER (WHERE f.status IS NOT NULL) AS trabalhados,
               count(*) FILTER (WHERE f.status='vendeu') AS venderam
        FROM gold.fila_semanal_status f CROSS JOIN ultima_metrica m
    """).iloc[0]
    k1, k2, k3, k4 = st.columns(4)
    k1.metric(
        "Contatos da semana", int(summary["contatos"]), f"{int(summary['vendedores'])} vendedores"
    )
    k2.metric("Receita esperada", brl(float(summary["receita_esperada"])), "estimativa")
    k3.metric(
        "Conversões estimadas",
        f"{float(summary['conversoes_estimadas']):.1f}",
        f"{int(summary['acertos_top200'])} acertos históricos no top 200",
        help=(
            "Soma das probabilidades calibradas; a taxa-base de treino é "
            f"{100 * float(summary['taxa_base']):.1f}%."
        ),
    )
    k4.metric("Já contatados", int(summary["trabalhados"]), f"{int(summary['venderam'])} venderam")
    sellers = query_df("SELECT DISTINCT vendedor FROM gold.fila_semanal ORDER BY vendedor")[
        "vendedor"
    ].tolist()
    seller = st.selectbox("Vendedor", ["Todos os vendedores", *sellers])
    where, params = (
        ("", []) if seller == "Todos os vendedores" else ("WHERE f.vendedor=?", [seller])
    )
    data = query_df(
        f"""
        SELECT f.* FROM gold.fila_semanal_status f
        {where} ORDER BY f.score DESC
    """,
        params,
    )
    if data.empty:
        st.info(
            "Este vendedor não tem contatos atribuídos porque a fila global prioriza as "
            "carteiras mais quentes."
        )
        return
    st.caption(f"Exibindo {len(data)} contato(s) de {data['vendedor'].nunique()} vendedor(es).")
    display = data[
        [
            "ordem",
            "razao_social",
            "cidade",
            "uf",
            "vendedor",
            "score",
            "faixa",
            "motivo",
            "sugestao",
            "status",
        ]
    ].copy()
    display["score"] = (100 * display["score"]).round(0).astype(int).astype(str) + "%"
    display["status"] = display["status"].map(STATUS_LABELS).fillna(display["status"])
    display = display.rename(
        columns={
            "ordem": "Prioridade",
            "razao_social": "Cliente",
            "cidade": "Cidade",
            "uf": "UF",
            "vendedor": "Vendedor",
            "score": "Score",
            "faixa": "Faixa",
            "motivo": "Motivo",
            "sugestao": "Produto sugerido",
            "status": "Situação",
        }
    )
    st.dataframe(display, width="stretch", hide_index=True, height=430)
    pending = data[data["status"].isna()]
    if pending.empty:
        st.success("Todos os contatos exibidos já têm um desfecho registrado.")
        return
    labels = {
        f"{row['razao_social']} · {row['vendedor']} · {int(row['cliente_id'])}": index
        for index, row in pending.iterrows()
    }
    selected = st.selectbox("Registrar desfecho para", labels)
    row = pending.loc[labels[selected]]
    comment = st.text_input("Comentário", max_chars=500, key=f"comment-{row['cliente_id']}")
    status_labels = {
        "Vendeu": "vendeu",
        "Vai pensar": "vai_pensar",
        "Sem interesse": "sem_interesse",
        "Não atendeu": "nao_atendeu",
    }
    cols = st.columns(4)
    for column, (label, status) in zip(cols, status_labels.items()):
        if column.button(label, width="stretch"):
            try:
                register_return(
                    ReturnPayload(
                        cliente_id=int(row["cliente_id"]),
                        vendedor=row["vendedor"],
                        status=status,
                        comentario=comment,
                        referencia=date.fromisoformat(str(row["_referencia"])[:10]),
                    ),
                    st.session_state.user_email,
                )
                st.success("Desfecho registrado. A página vai atualizar.")
                st.rerun()
            except Exception as exc:  # noqa: BLE001 - limite exibido ao usuário
                st.error(f"Não foi possível registrar o desfecho: {exc}")


def page_ask() -> None:
    st.title("Perguntar")
    st.caption(f"Identidade local: {st.session_state.user_email} · roda em DuckDB neste computador")
    profiles = load_profiles()
    profile_name = st.selectbox(
        "Público", list(profiles), format_func=lambda key: profiles[key]["title"]
    )
    suggestions = list(profiles[profile_name]["questions"])
    suggestion = st.selectbox("Pergunta sugerida", suggestions)
    question = st.text_input("Ou escreva uma pergunta", value=suggestion)
    if st.button("Perguntar", type="primary"):
        with st.spinner("Gerando e validando a consulta…"):
            try:
                answer = ask(question, profile_name)
            except Exception as exc:  # noqa: BLE001 - limite exibido ao usuário
                st.error(f"Não foi possível responder: {exc}")
                return
        st.write(answer.text)
        st.caption(f"Modo: {answer.mode} · ID determinístico: {answer.question_id}")
        if answer.sql:
            with st.expander("SQL gerado", expanded=True):
                st.code(answer.sql, language="sql")
        if not answer.data.empty:
            st.dataframe(answer.data, width="stretch", hide_index=True)
        st.warning(
            "Esta resposta foi gerada por IA ou por uma regra curada — revise o SQL e a fonte "
            "antes de decidir."
        )


def page_followup() -> None:
    st.title("Acompanhamento")
    data = query_df("""
        SELECT f.vendedor, count(*) AS na_fila,
               count(*) FILTER (WHERE f.status IS NOT NULL) AS trabalhados,
               count(*) FILTER (WHERE f.status='vendeu') AS vendeu,
               count(*) FILTER (WHERE f.status='vai_pensar') AS vai_pensar,
               count(*) FILTER (WHERE f.status='sem_interesse') AS sem_interesse,
               count(*) FILTER (WHERE f.status='nao_atendeu') AS nao_atendeu
        FROM gold.fila_semanal_status f
        GROUP BY f.vendedor ORDER BY trabalhados DESC, f.vendedor
    """)
    worked = int(data["trabalhados"].sum())
    sold = int(data["vendeu"].sum())
    if worked == 0:
        st.info(
            "Nenhum desfecho foi registrado. As métricas aparecem depois que a equipe registra "
            "as ligações, e os desfechos viram dado de treino."
        )
        return
    st.subheader(f"{worked} de 200 contatos concluídos; {sold} converteram em pedidos")
    chart = data.melt(
        id_vars="vendedor",
        value_vars=["trabalhados", "vendeu"],
        var_name="resultado",
        value_name="contatos",
    )
    chart["resultado"] = chart["resultado"].map(
        {"trabalhados": "Concluídos", "vendeu": "Converteram"}
    )
    st.plotly_chart(
        px.bar(
            chart,
            x="vendedor",
            y="contatos",
            color="resultado",
            barmode="group",
            labels={
                "vendedor": "Vendedor",
                "contatos": "Contatos",
                "resultado": "Desfecho",
            },
            color_discrete_map={"Concluídos": PRIMARY, "Converteram": GOOD},
        ),
        width="stretch",
    )
    followup = data.rename(
        columns={
            "vendedor": "Vendedor",
            "na_fila": "Na fila",
            "trabalhados": "Concluídos",
            "vendeu": "Venderam",
            "vai_pensar": "Vão pensar",
            "sem_interesse": "Sem interesse",
            "nao_atendeu": "Não atenderam",
        }
    )
    st.dataframe(followup, width="stretch", hide_index=True)


def page_operational_insights() -> None:
    st.title("Insights Operacionais")
    st.caption(f"Riscos prontos para decisão em {REFERENCE:%d/%m/%Y} · fontes Gold reconciliadas")
    finance_tab, crm_tab, inventory_tab, portfolio_tab = st.tabs(
        ["Recebíveis", "Funil CRM", "Estoque", "Carteiras órfãs"]
    )

    with finance_tab:
        finance = query_df("""
            SELECT make_date(ano, mes, 1) AS periodo,
                   valor_a_receber, recebido, coalesce(vencido, 0) AS vencido,
                   coalesce(a_vencer, 0) AS a_vencer,
                   titulos_vencidos, titulos_a_vencer, atraso_medio_dias, custo_taxa
            FROM gold.mart_financeiro_recebimento ORDER BY periodo
        """)
        for column in [
            "valor_a_receber",
            "recebido",
            "vencido",
            "a_vencer",
            "atraso_medio_dias",
            "custo_taxa",
        ]:
            finance[column] = finance[column].astype(float)
        overdue_value = float(finance["vencido"].sum())
        upcoming_value = float(finance["a_vencer"].sum())
        overdue_items = int(finance["titulos_vencidos"].sum())
        fees = float(finance["custo_taxa"].sum())
        k1, k2, k3, k4 = st.columns(4)
        k1.metric("Recebíveis vencidos", brl(overdue_value), f"{overdue_items:,} títulos")
        k2.metric("Em aberto, a vencer", brl(upcoming_value))
        k3.metric("Taxas de pagamento", brl(fees))
        k4.metric("Atraso médio de pagamento", f"{finance['atraso_medio_dias'].mean():.1f} dias")
        exposure = finance.melt(
            id_vars="periodo",
            value_vars=["vencido", "a_vencer"],
            var_name="status",
            value_name="value",
        )
        exposure["status"] = exposure["status"].map({"vencido": "Vencido", "a_vencer": "A vencer"})
        finance_fig = px.bar(
            exposure,
            x="periodo",
            y="value",
            color="status",
            title="Valor em aberto por mês de vencimento",
            labels={"periodo": "Mês de vencimento", "value": "Valor (R$)", "status": ""},
            color_discrete_map={"Vencido": BAD, "A vencer": ACCENT},
        )
        st.plotly_chart(style_fig(finance_fig), width="stretch")
        st.info(
            "Ação: priorize a cobrança dos saldos vencidos antes de ampliar crédito; os saldos "
            "a vencer são mostrados à parte e não são classificados como inadimplência."
        )

    with crm_tab:
        crm = query_df("SELECT * FROM gold.funil_crm")
        for column in [
            "valor_estimado",
            "valor_ponderado",
            "ciclo_medio_dias",
            "idade_media_aberta_dias",
        ]:
            crm[column] = crm[column].astype(float)
        open_mask = ~crm["etapa"].isin(["Fechado ganho", "Fechado perdido"])
        won = int(crm.loc[crm["etapa"] == "Fechado ganho", "oportunidades"].sum())
        lost = int(crm.loc[crm["etapa"] == "Fechado perdido", "oportunidades"].sum())
        open_count = int(crm.loc[open_mask, "oportunidades"].sum())
        open_value = float(crm.loc[open_mask, "valor_estimado"].sum())
        weighted_value = float(crm.loc[open_mask, "valor_ponderado"].sum())
        k1, k2, k3, k4 = st.columns(4)
        k1.metric("Oportunidades abertas", f"{open_count:,}")
        k2.metric("Pipeline em aberto", brl(open_value))
        k3.metric("Pipeline ponderado pela probabilidade", brl(weighted_value))
        k4.metric("Desfechos fechados", f"{won:,} ganhas", f"{lost:,} perdidas")
        by_stage = (
            crm.groupby("etapa", as_index=False)[["oportunidades", "valor_estimado"]]
            .sum()
            .sort_values("valor_estimado")
        )
        by_stage["stage"] = by_stage["etapa"].map(STAGE_LABELS).fillna(by_stage["etapa"])
        crm_fig = px.bar(
            by_stage,
            x="valor_estimado",
            y="stage",
            orientation="h",
            text="oportunidades",
            title="Valor do pipeline e volume de oportunidades por etapa",
            labels={"valor_estimado": "Valor estimado (R$)", "stage": "Etapa"},
            color_discrete_sequence=[PRIMARY],
        )
        crm_fig.update_traces(texttemplate="%{text:,} oportunidades", textposition="outside")
        st.plotly_chart(style_fig(crm_fig), width="stretch")
        open_detail = crm.loc[open_mask].copy()
        open_detail["Etapa"] = open_detail["etapa"].map(STAGE_LABELS).fillna(open_detail["etapa"])
        open_detail["Origem"] = (
            open_detail["origem"].map(ORIGIN_LABELS).fillna(open_detail["origem"])
        )
        st.dataframe(
            open_detail[
                [
                    "Origem",
                    "Etapa",
                    "oportunidades",
                    "valor_estimado",
                    "valor_ponderado",
                    "idade_media_aberta_dias",
                ]
            ].rename(
                columns={
                    "oportunidades": "Oportunidades",
                    "valor_estimado": "Valor estimado",
                    "valor_ponderado": "Valor ponderado",
                    "idade_media_aberta_dias": "Idade média (dias)",
                }
            ),
            width="stretch",
            hide_index=True,
            column_config={
                "Valor estimado": st.column_config.NumberColumn(format="R$ %.2f"),
                "Valor ponderado": st.column_config.NumberColumn(format="R$ %.2f"),
            },
        )

    with inventory_tab:
        inventory = query_df("""
            SELECT * FROM gold.risco_estoque
            WHERE status_estoque <> 'Disponível'
            ORDER BY receita_90d DESC, sku
        """)
        inventory[["receita_90d", "margem_90d"]] = inventory[["receita_90d", "margem_90d"]].astype(
            float
        )
        stockouts = int((inventory["status_estoque"] == "Ruptura").sum())
        active_stockouts = int(
            ((inventory["status_estoque"] == "Ruptura") & inventory["ativo"]).sum()
        )
        low_stock = int((inventory["status_estoque"] == "Estoque baixo").sum())
        revenue_exposure = float(inventory["receita_90d"].sum())
        customers_exposed = int(inventory["clientes_90d"].sum())
        k1, k2, k3, k4 = st.columns(4)
        k1.metric("SKUs em ruptura", stockouts, f"{active_stockouts} ativos")
        k2.metric("SKUs com estoque baixo", low_stock, "1–5 unidades")
        k3.metric("Receita exposta em 90 dias", brl(revenue_exposure))
        k4.metric("Relações cliente-SKU", f"{customers_exposed:,}")
        top_inventory = inventory.head(15).sort_values("receita_90d").copy()
        inventory_fig = px.bar(
            top_inventory,
            x="receita_90d",
            y="sku",
            color="status_estoque",
            orientation="h",
            title="Produtos de maior receita recente com risco de estoque",
            labels={"receita_90d": "Receita nos 90 dias anteriores (R$)", "sku": "SKU"},
            color_discrete_map={"Ruptura": BAD, "Estoque baixo": ACCENT},
            hover_data=["descricao", "marca", "saldo"],
        )
        st.plotly_chart(style_fig(inventory_fig), width="stretch")
        inventory_display = inventory.head(30).copy()
        inventory_display["Categoria"] = (
            inventory_display["categoria"]
            .map(CATEGORY_LABELS)
            .fillna(inventory_display["categoria"])
        )
        st.dataframe(
            inventory_display[
                ["sku", "descricao", "marca", "Categoria", "saldo", "status_estoque", "receita_90d"]
            ].rename(
                columns={
                    "sku": "SKU",
                    "descricao": "Produto",
                    "marca": "Marca",
                    "saldo": "Unidades",
                    "status_estoque": "Situação de estoque",
                    "receita_90d": "Receita 90d",
                }
            ),
            width="stretch",
            hide_index=True,
            column_config={"Receita 90d": st.column_config.NumberColumn(format="R$ %.2f")},
        )

    with portfolio_tab:
        orphaned = query_df("SELECT * FROM gold.carteiras_orfas ORDER BY receita_12m DESC")
        orphaned[["receita_historica", "receita_12m"]] = orphaned[
            ["receita_historica", "receita_12m"]
        ].astype(float)
        clients = int(orphaned["cliente_id"].nunique())
        historical_revenue = float(orphaned["receita_historica"].sum())
        trailing_revenue = float(orphaned["receita_12m"].sum())
        former_reps = int(orphaned["vendedor_id"].nunique())
        k1, k2, k3, k4 = st.columns(4)
        k1.metric("Clientes sem dono ativo", f"{clients:,}")
        k2.metric("Receita histórica", brl(historical_revenue))
        k3.metric("Receita nos últimos 12 meses", brl(trailing_revenue))
        k4.metric("Ex-donos desligados", former_reps)
        by_owner = (
            orphaned.groupby("antigo_vendedor", as_index=False)
            .agg(customers=("cliente_id", "nunique"), revenue_12m=("receita_12m", "sum"))
            .sort_values("revenue_12m")
        )
        owner_fig = px.bar(
            by_owner,
            x="revenue_12m",
            y="antigo_vendedor",
            orientation="h",
            text="customers",
            title="Receita recente sem atribuição por ex-dono",
            labels={
                "revenue_12m": "Receita nos últimos 12 meses (R$)",
                "antigo_vendedor": "Ex-dono",
            },
            color_discrete_sequence=[BAD],
        )
        owner_fig.update_traces(texttemplate="%{text:,} clientes", textposition="outside")
        st.plotly_chart(style_fig(owner_fig), width="stretch")
        orphaned_display = orphaned.head(30).copy()
        orphaned_display["Segmento"] = (
            orphaned_display["segmento"].map(SEGMENT_LABELS).fillna(orphaned_display["segmento"])
        )
        st.dataframe(
            orphaned_display[
                [
                    "razao_social",
                    "Segmento",
                    "cidade",
                    "uf",
                    "antigo_vendedor",
                    "ultima_compra",
                    "receita_12m",
                ]
            ].rename(
                columns={
                    "razao_social": "Cliente",
                    "cidade": "Cidade",
                    "uf": "UF",
                    "antigo_vendedor": "Ex-dono",
                    "ultima_compra": "Última compra",
                    "receita_12m": "Receita 12m",
                }
            ),
            width="stretch",
            hide_index=True,
            column_config={"Receita 12m": st.column_config.NumberColumn(format="R$ %.2f")},
        )
        st.warning(
            "Ação: reatribua estas carteiras a vendedores ativos antes de a próxima fila "
            "semanal ser gerada."
        )


def page_insights() -> None:
    st.title("Recompra & Insights")
    st.caption("Comportamento observado · coorte fixa com acompanhamento de 180 dias · fontes gold")
    curve_by_segment = query_df("""
        SELECT segmento, dias, clientes_elegiveis, clientes_recompraram, taxa_recompra
        FROM gold.curva_recompra ORDER BY segmento, dias
    """)
    segments = sorted(curve_by_segment["segmento"].tolist())
    segments = sorted(set(segments))
    selected_segments = st.multiselect(
        "Segmento",
        segments,
        default=segments,
        format_func=lambda value: SEGMENT_LABELS.get(value, value),
    )
    if not selected_segments:
        st.info("Selecione ao menos um segmento para calcular a curva de recompra.")
        return
    selected = curve_by_segment[curve_by_segment["segmento"].isin(selected_segments)]
    curve = (
        selected.groupby("dias", as_index=False)[["clientes_elegiveis", "clientes_recompraram"]]
        .sum()
        .sort_values("dias")
    )
    curve["taxa_recompra"] = curve["clientes_recompraram"] / curve["clientes_elegiveis"]
    journey = query_df(
        """SELECT segmento, dias_ate_recompra FROM gold.jornada_recompra
           WHERE janela_completa_180d AND segmento IN (
             SELECT unnest(?::VARCHAR[])
           )""",
        [selected_segments],
    )
    repurchased = journey["dias_ate_recompra"].dropna()
    repurchased = repurchased[(repurchased >= 1) & (repurchased <= 180)]
    rate_30 = float(curve.loc[curve["dias"] == 30, "taxa_recompra"].iloc[0])
    rate_90 = float(curve.loc[curve["dias"] == 90, "taxa_recompra"].iloc[0])
    median_days = round(float(repurchased.median())) if not repurchased.empty else 0
    eligible = int(curve["clientes_elegiveis"].iloc[0])
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Recompra em até 30 dias", f"{100 * rate_30:.1f}%")
    k2.metric("Recompra em até 90 dias", f"{100 * rate_90:.1f}%")
    k3.metric("Tempo mediano até a recompra", f"{median_days} dias")
    k4.metric("Clientes na coorte", f"{eligible:,}")
    curve["taxa_pct"] = 100 * curve["taxa_recompra"]
    per_segment_curve = selected.assign(taxa_pct=100 * selected["taxa_recompra"])
    st.plotly_chart(
        total_by_type_figure(
            curve,
            per_segment_curve,
            x="dias",
            y="taxa_pct",
            type_col="segmento",
            title="Curva de recompra acumulada — total e por segmento",
            x_title="Dias após a primeira compra",
            y_title="Clientes que recompraram (%)",
            hover="em até %{x} dias: %{y:.1f}%<extra></extra>",
            label_map=SEGMENT_LABELS,
        ),
        width="stretch",
    )

    st.subheader("Recorrência de recompra por segmento")
    st.caption(
        "M+0 é o mês de entrada na coorte; os pontos seguintes mostram quem comprou de novo "
        "em cada mês posterior. Total e uma linha por segmento, agregados sobre os períodos de "
        "primeira compra selecionados."
    )
    recurrence = query_df(
        """SELECT coorte_mes, segmento, meses_desde_primeira_compra,
                  clientes_coorte, clientes_ativos, taxa_recorrencia
           FROM gold.curva_recorrencia_recompra
           WHERE segmento IN (SELECT unnest(?::VARCHAR[]))
           ORDER BY coorte_mes, meses_desde_primeira_compra""",
        [selected_segments],
    )
    granularity = st.radio("Período da coorte", ["Trimestral", "Mensal"], horizontal=True)
    recurrence["coorte_mes"] = pd.to_datetime(recurrence["coorte_mes"])
    if granularity == "Trimestral":
        recurrence["coorte"] = recurrence["coorte_mes"].dt.to_period("Q").astype(str)
    else:
        recurrence["coorte"] = recurrence["coorte_mes"].dt.strftime("%Y-%m")
    cohorts = sorted(recurrence["coorte"].drop_duplicates().tolist())
    default_cohorts = cohorts[-6:]
    selected_cohorts = st.multiselect("Coortes exibidas", cohorts, default=default_cohorts)
    window = recurrence[recurrence["coorte"].isin(selected_cohorts)]
    if window.empty:
        st.info("Selecione ao menos uma coorte para comparar a recorrência.")
    else:
        group_keys = ["clientes_coorte", "clientes_ativos"]
        per_segment_rec = window.groupby(
            ["segmento", "meses_desde_primeira_compra"], as_index=False
        )[group_keys].sum()
        per_segment_rec["taxa_pct"] = (
            100 * per_segment_rec["clientes_ativos"] / per_segment_rec["clientes_coorte"]
        )
        total_rec = window.groupby("meses_desde_primeira_compra", as_index=False)[group_keys].sum()
        total_rec["taxa_pct"] = 100 * total_rec["clientes_ativos"] / total_rec["clientes_coorte"]
        st.plotly_chart(
            total_by_type_figure(
                total_rec,
                per_segment_rec,
                x="meses_desde_primeira_compra",
                y="taxa_pct",
                type_col="segmento",
                title="Recorrência de recompra — total e por segmento",
                x_title="Meses desde a primeira compra",
                y_title="Clientes que compraram no mês (%)",
                hover="M+%{x}: %{y:.1f}%<extra></extra>",
                label_map=SEGMENT_LABELS,
                x_kwargs={"dtick": 1, "tickprefix": "M+"},
            ),
            width="stretch",
        )
        st.caption(
            "Cada ponto usa apenas as coortes que já completaram aquele mês; "
            "os períodos futuros ficam de fora do denominador."
        )

    segment_90 = selected[selected["dias"] == 90].copy()
    segment_90["taxa_pct"] = 100 * segment_90["taxa_recompra"]
    segment_90 = segment_90.sort_values("taxa_pct")
    segment_90["segment"] = (
        segment_90["segmento"].map(SEGMENT_LABELS).fillna(segment_90["segmento"])
    )
    st.plotly_chart(
        px.bar(
            segment_90,
            x="taxa_pct",
            y="segment",
            orientation="h",
            title="Recompra em até 90 dias por segmento",
            labels={"taxa_pct": "Clientes que recompraram (%)", "segment": "Segmento"},
            color_discrete_sequence=[GOOD],
        ).update_xaxes(ticksuffix="%", rangemode="tozero"),
        width="stretch",
    )

    insights = query_df(
        """
        WITH base AS (
          SELECT * FROM gold.fato_vendas
          WHERE segmento IN (SELECT unnest(?::VARCHAR[]))
        ), cliente AS (
          SELECT cliente_id, sum(receita) AS receita
          FROM base GROUP BY cliente_id
        ), concentracao AS (
          SELECT sum(receita) AS receita_total,
                 sum(receita) FILTER (WHERE posicao <= 20) AS receita_top20
          FROM (
            SELECT *, row_number() OVER (ORDER BY receita DESC) AS posicao FROM cliente
          )
        ), devolucao AS (
          SELECT sum(receita) FILTER (WHERE receita > 0) AS receita_positiva,
                 -sum(receita) FILTER (WHERE receita < 0) AS valor_devolvido
          FROM base
        ), risco AS (
          SELECT count(*) AS clientes_risco, sum(receita_media_mensal) AS receita_mensal_risco
          FROM gold.clientes_em_risco
          WHERE segmento IN (SELECT unnest(?::VARCHAR[]))
        ), mensal AS (
          SELECT ano, mes, sum(receita) AS receita FROM base GROUP BY ano, mes
        ), sazonalidade AS (
          SELECT avg(receita) FILTER (WHERE mes IN (4, 6, 10)) AS media_pico,
                 avg(receita) FILTER (WHERE mes IN (12, 1)) AS media_vale
          FROM mensal
        )
        SELECT c.receita_top20/c.receita_total AS concentracao_top20,
               d.valor_devolvido, d.valor_devolvido/d.receita_positiva AS impacto_devolucao,
               r.clientes_risco, r.receita_mensal_risco,
               s.media_pico/s.media_vale-1 AS ganho_sazonal
        FROM concentracao c CROSS JOIN devolucao d CROSS JOIN risco r CROSS JOIN sazonalidade s
    """,
        [selected_segments, selected_segments],
    ).iloc[0]
    clients_at_risk = f"{int(insights['clientes_risco']):,}".replace(",", ".")
    st.subheader("Insights acionáveis adicionais para esta seleção")
    st.markdown(
        "\n".join(
            [
                f"- Os 20 maiores clientes concentram **{100 * float(insights['concentracao_top20']):.1f}%** da receita; reter esse grupo merece acompanhamento dedicado.",
                f"- As devoluções reduziram a receita em **{brl(float(insights['valor_devolvido']))}**, ou **{100 * float(insights['impacto_devolucao']):.2f}%** da receita positiva.",
                f"- **{clients_at_risk}** clientes não compram há mais de 90 dias, o que representa **{brl(float(insights['receita_mensal_risco']))}** de receita mensal média histórica.",
                f"- Nos meses de pico do setor, a receita mensal média fica **{100 * float(insights['ganho_sazonal']):.1f}%** acima da média de dezembro e janeiro.",
            ]
        )
    )
    st.caption(
        "A primeira compra é a primeira observada no conjunto de dados. Pedidos com receita "
        "líquida não positiva não contam como ocasião de compra; compras no mesmo dia contam como uma."
    )


PAGES = {
    "Início": page_home,
    "Visão Geral de Vendas": page_overview,
    "Previsão de Faturamento": page_revenue_forecast,
    "Análise de Previsão": page_analise_previsao,
    "Equipe de Vendas": page_sales_team,
    "Insights Operacionais": page_operational_insights,
    "Recompra & Insights": page_insights,
    "Fila Semanal": page_queue,
    "Perguntar": page_ask,
    "Acompanhamento": page_followup,
}


def render() -> None:
    ensure_ready()
    if "user_email" not in st.session_state:
        st.session_state.user_email = os.getenv("LOCAL_USER_EMAIL", "user@local.test")
    st.sidebar.title("Rota do Perfume")
    st.session_state.user_email = st.sidebar.text_input(
        "Identidade local", st.session_state.user_email
    )
    page = st.sidebar.radio("Navegação", list(PAGES))
    PAGES[page]()


if __name__ == "__main__":
    render()
