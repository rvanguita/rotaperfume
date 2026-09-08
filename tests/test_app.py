from __future__ import annotations

import pytest
from streamlit.testing.v1 import AppTest

from rota_perfume.config import PROJECT_ROOT


@pytest.mark.parametrize(
    "page,expected_metrics",
    [
        ("Início", 6),
        ("Visão Geral de Vendas", 4),
        ("Previsão de Faturamento", 4),
        ("Equipe de Vendas", 5),
        ("Insights Operacionais", 16),
        ("Recompra & Insights", 4),
        ("Fila Semanal", 4),
        ("Perguntar", 0),
        ("Acompanhamento", 0),
    ],
)
def test_streamlit_pages_render(page: str, expected_metrics: int):
    app = AppTest.from_file(PROJECT_ROOT / "app.py", default_timeout=30).run()
    app.sidebar.radio[0].set_value(page).run()
    assert not app.exception
    expected_title = "Rota do Perfume" if page == "Início" else page
    assert any(title.value == expected_title for title in app.title)
    assert len(app.metric) == expected_metrics


def test_home_is_the_default_page():
    app = AppTest.from_file(PROJECT_ROOT / "app.py", default_timeout=30).run()
    assert not app.exception
    assert app.sidebar.radio[0].value == "Início"
    assert any(title.value == "Rota do Perfume" for title in app.title)


def test_home_handles_an_empty_product_search():
    app = AppTest.from_file(PROJECT_ROOT / "app.py", default_timeout=30).run()
    search = next(item for item in app.text_input if item.label == "Buscar produto ou SKU")
    search.set_value("product-that-does-not-exist").run()
    assert not app.exception
    assert any("Nenhum produto corresponde" in item.value for item in app.info)


def test_sales_team_handles_empty_region_filter():
    app = AppTest.from_file(PROJECT_ROOT / "app.py", default_timeout=30).run()
    app.sidebar.radio[0].set_value("Equipe de Vendas").run()
    region_filter = next(item for item in app.multiselect if item.label == "Região")
    region_filter.set_value([]).run()
    assert not app.exception
    assert any("Selecione ao menos uma região" in item.value for item in app.info)


def test_revenue_forecast_renders_selected_model_and_total():
    app = AppTest.from_file(PROJECT_ROOT / "app.py", default_timeout=30).run()
    app.sidebar.radio[0].set_value("Previsão de Faturamento").run()
    assert not app.exception
    metrics = {metric.label: metric.value for metric in app.metric}
    assert metrics["Previsão do próximo mês"] == "R$ 4,061,587.27"
    assert metrics["Previsão de três meses"] == "R$ 16,195,935.28"
    assert metrics["Modelo selecionado"] == "Ingênuo sazonal (12 meses)"
    assert metrics["WAPE no backtest"] == "10.33%"


def test_sales_team_dismissed_only_scope_renders():
    app = AppTest.from_file(PROJECT_ROOT / "app.py", default_timeout=30).run()
    app.sidebar.radio[0].set_value("Equipe de Vendas").run()
    status_filter = next(item for item in app.selectbox if item.label == "Situação do vendedor")
    status_filter.set_value("Somente desligados").run()
    assert not app.exception


def test_operational_insights_exposes_reconciled_risk_metrics():
    app = AppTest.from_file(PROJECT_ROOT / "app.py", default_timeout=30).run()
    app.sidebar.radio[0].set_value("Insights Operacionais").run()
    assert not app.exception
    metrics = {metric.label: metric.value for metric in app.metric}
    assert metrics["Recebíveis vencidos"] == "R$ 5,196,718.95"
    assert metrics["Pipeline em aberto"] == "R$ 199,553,343.99"
    assert metrics["SKUs em ruptura"] == "36"
    assert metrics["Clientes sem dono ativo"] == "441"


def test_insights_handles_empty_segment_filter():
    app = AppTest.from_file(PROJECT_ROOT / "app.py", default_timeout=30).run()
    app.sidebar.radio[0].set_value("Recompra & Insights").run()
    segment_filter = next(item for item in app.multiselect if item.label == "Segmento")
    segment_filter.set_value([]).run()
    assert not app.exception
    assert any("Selecione ao menos um segmento" in item.value for item in app.info)


def test_insights_renders_monthly_cohorts():
    app = AppTest.from_file(PROJECT_ROOT / "app.py", default_timeout=30).run()
    app.sidebar.radio[0].set_value("Recompra & Insights").run()
    period = next(item for item in app.radio if item.label == "Período da coorte")
    period.set_value("Mensal").run()
    assert not app.exception
    cohorts = next(item for item in app.multiselect if item.label == "Coortes exibidas")
    assert cohorts.options


def test_forecast_analysis_page_renders_after_generation():
    from rota_perfume.forecast_analysis import build_forecast_analysis

    build_forecast_analysis(write_report=False, write_tables=True)
    app = AppTest.from_file(PROJECT_ROOT / "app.py", default_timeout=60).run()
    app.sidebar.radio[0].set_value("Análise de Previsão").run()
    assert not app.exception
    assert any(title.value == "Análise de Previsão" for title in app.title)
    assert len(app.metric) == 4
    assert any("Modelo:" in metric.label for metric in app.metric)
    assert any("Ranking de modelos" in item.value for item in app.subheader)


def test_curated_question_runs_and_displays_sql():
    app = AppTest.from_file(PROJECT_ROOT / "app.py", default_timeout=30).run()
    app.sidebar.radio[0].set_value("Perguntar").run()
    consult = next(item for item in app.button if item.label == "Perguntar")
    consult.click().run()
    assert not app.exception
    assert app.code
    assert any("revise o SQL" in item.value for item in app.warning)
