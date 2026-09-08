from __future__ import annotations

from .database import connection

FULLY_DOCUMENTED = {
    "fato_vendas",
    "receita_mensal",
    "ranking_marcas",
    "margem_por_categoria",
    "clientes_em_risco",
    "efeito_lancamento",
    "ruptura_por_marca",
    "jornada_recompra",
    "curva_recompra",
    "curva_recorrencia_recompra",
    "catalogo_produtos",
    "desempenho_canais",
    "funil_crm",
    "risco_estoque",
    "carteiras_orfas",
    "forecast_faturamento_backtest",
    "forecast_faturamento_modelos",
    "forecast_faturamento_3m",
    "forecast_faturamento_avancado_3m",
    "forecast_faturamento_avancado_modelos",
    "forecast_faturamento_avancado_modelos_horizonte",
    "forecast_faturamento_avancado_backtest",
    "forecast_faturamento_avancado_decomposicao",
    "forecast_faturamento_avancado_cenarios",
    "forecast_faturamento_avancado_dm",
    "forecast_faturamento_avancado_calibragem",
    "features_treino",
    "features_cliente",
    "fila_semanal",
    "fila_semanal_status",
    "retorno_ligacao",
}


def audit_metadata() -> dict[str, int]:
    with connection(read_only=True) as con:
        missing_objects = con.execute("""
            SELECT schema_name, table_name FROM duckdb_tables()
            WHERE schema_name='gold' AND (comment IS NULL OR trim(comment)='')
            UNION ALL
            SELECT schema_name, view_name FROM duckdb_views()
            WHERE schema_name='gold' AND (comment IS NULL OR trim(comment)='')
        """).fetchall()
        placeholders = ",".join("?" for _ in FULLY_DOCUMENTED)
        missing_columns = con.execute(
            f"""
            SELECT table_name, column_name FROM duckdb_columns()
            WHERE schema_name='gold' AND table_name IN ({placeholders})
              AND (comment IS NULL OR trim(comment)='')
        """,
            list(FULLY_DOCUMENTED),
        ).fetchall()
        objects = con.execute("""
            SELECT count(*) FROM (
              SELECT table_name FROM duckdb_tables() WHERE schema_name='gold'
              UNION ALL SELECT view_name FROM duckdb_views() WHERE schema_name='gold'
            )
        """).fetchone()[0]
    if missing_objects or missing_columns:
        raise AssertionError(
            f"Metadados incompletos. Objetos={missing_objects}; colunas={missing_columns[:20]}"
        )
    return {"objetos_gold": objects, "objetos_sem_comment": 0, "colunas_sem_comment": 0}
