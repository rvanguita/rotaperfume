from __future__ import annotations

from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SOURCE_DATA = PROJECT_ROOT / "data"
VAR_DIR = PROJECT_ROOT / "var"
RAW_DIR = VAR_DIR / "raw"
DB_PATH = VAR_DIR / "lakehouse_rotaperfume.duckdb"
MLFLOW_DB = VAR_DIR / "mlflow.db"
MLFLOW_ARTIFACTS = VAR_DIR / "mlruns"
REPORT_PATH = PROJECT_ROOT / "docs" / "execution-report.md"
REFERENCE_DATE = "2026-08-31"

SOURCES = {
    "erp": ["produtos", "pedidos", "itens_pedido", "pagamentos", "estoque"],
    "crm": ["clientes", "vendedores", "carteira", "oportunidades", "visitas"],
}

EXPECTED_ROWS = {
    "produtos": 292,
    "pedidos": 28_729,
    "itens_pedido": 197_724,
    "pagamentos": 27_772,
    "estoque": 8_400,
    "clientes": 3_040,
    "vendedores": 42,
    "carteira": 3_637,
    "oportunidades": 5_979,
    "visitas": 37_936,
}

FEATURE_COLUMNS = [
    "recencia_dias",
    "frequencia_pedidos",
    "valor_total",
    "ticket_medio",
    "margem_total",
    "margem_percentual",
    "intervalo_medio_dias",
    "desvio_intervalo_dias",
    "atraso_relativo",
    "pedidos_ultimos_90d",
    "oportunidades_abertas",
    "oportunidades_ganhas",
    "taxa_ganho",
    "visitas_90d",
    "conversao_visita",
    "skus_distintos",
    "categorias_distintas",
    "marcas_distintas",
    "concentracao_marca_top",
    "comprou_lancamento",
]
