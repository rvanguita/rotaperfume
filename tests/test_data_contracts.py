from __future__ import annotations

from mlflow import MlflowClient

from rota_perfume.config import (
    EXPECTED_ROWS,
    FEATURE_COLUMNS,
    MLFLOW_ARTIFACTS,
    PROJECT_ROOT,
    SOURCE_DATA,
    SOURCES,
)
from rota_perfume.database import connection
from rota_perfume.model import _tracking_uri


def test_raw_inventory_and_bronze_preserve_the_source_contract():
    assert sum(EXPECTED_ROWS.values()) == 313_551
    with connection(read_only=True) as con:
        inventory = dict(
            con.execute(
                "SELECT replace(arquivo, '.csv', ''), linhas FROM bronze._raw_arquivos"
            ).fetchall()
        )
        assert inventory == EXPECTED_ROWS
        for tables in SOURCES.values():
            for table in tables:
                columns = con.execute(
                    """SELECT column_name, data_type FROM duckdb_columns()
                       WHERE schema_name='bronze' AND table_name=? ORDER BY column_index""",
                    [table],
                ).fetchall()
                assert columns[-2:] == [
                    ("_ingerido_em", "TIMESTAMP WITH TIME ZONE"),
                    ("_arquivo_origem", "VARCHAR"),
                ]
                assert all(data_type == "VARCHAR" for _, data_type in columns[:-2])
                assert (
                    con.execute(f"SELECT count(*) FROM bronze.{table}").fetchone()[0]
                    == inventory[table]
                )


def test_gold_fact_has_stable_grain_keys_and_signs():
    with connection(read_only=True) as con:
        result = con.execute("""
            SELECT count(*) AS linhas, count(DISTINCT item_id) AS itens,
                   count(*) FILTER (
                     WHERE item_id IS NULL OR pedido_id IS NULL OR cliente_id IS NULL
                       OR sku IS NULL OR data_pedido IS NULL
                   ) AS chaves_nulas,
                   count(*) FILTER (WHERE devolucao AND receita >= 0) AS devolucoes_invalidas,
                   count(*) FILTER (WHERE NOT devolucao AND receita < 0) AS vendas_invalidas
            FROM gold.fato_vendas
        """).fetchone()
        assert result == (191_080, 191_080, 0, 0, 0)
        mart_revenue = con.execute("""
            SELECT round(sum(receita), 2) FROM gold.mart_produto_performance
        """).fetchone()[0]
        fact_revenue = con.execute("""
            SELECT round(sum(receita), 2) FROM gold.fato_vendas
        """).fetchone()[0]
        assert mart_revenue == fact_revenue


def test_home_catalog_and_channels_reconcile_with_gold():
    with connection(read_only=True) as con:
        catalog = con.execute("""
            SELECT count(*), count(DISTINCT sku),
                   count(*) FILTER (WHERE NOT descontinuado),
                   count(*) FILTER (WHERE saldo_estoque < 0),
                   round(sum(receita), 2)
            FROM gold.catalogo_produtos
        """).fetchone()
        fact_revenue = con.execute(
            "SELECT round(sum(receita), 2) FROM gold.fato_vendas"
        ).fetchone()[0]
        assert catalog == (292, 292, 262, 0, fact_revenue)
        channels = con.execute("""
            SELECT count(*), count(DISTINCT canal), round(sum(receita), 2),
                   round(sum(participacao_receita), 8), sum(pedidos)
            FROM gold.desempenho_canais
        """).fetchone()
        total_orders = con.execute(
            "SELECT count(DISTINCT pedido_id) FROM gold.fato_vendas"
        ).fetchone()[0]
        assert channels == (4, 4, fact_revenue, 1.0, total_orders)


def test_project_paths_and_mlflow_artifacts_use_the_repository_root():
    assert PROJECT_ROOT == SOURCE_DATA.parent
    assert SOURCE_DATA == PROJECT_ROOT / "data"
    assert MLFLOW_ARTIFACTS == PROJECT_ROOT / "var" / "mlruns"
    assert not (PROJECT_ROOT / "rotaperfume").exists()
    client = MlflowClient(tracking_uri=_tracking_uri(), registry_uri=_tracking_uri())
    experiment = client.get_experiment_by_name("rotaperfume-local")
    assert experiment is not None
    assert experiment.artifact_location == MLFLOW_ARTIFACTS.resolve().as_uri()
    default_artifact_dir = PROJECT_ROOT / "mlruns"
    assert not default_artifact_dir.exists() or not any(default_artifact_dir.rglob("*"))


def test_features_scores_model_and_queue_are_on_the_same_version():
    with connection(read_only=True) as con:
        feature_columns = {
            row[0]
            for row in con.execute("""
                SELECT column_name FROM duckdb_columns()
                WHERE schema_name='gold' AND table_name='features_cliente'
            """).fetchall()
        }
        assert set(FEATURE_COLUMNS) <= feature_columns
        score_contract = con.execute("""
            SELECT count(*), count(DISTINCT cliente_id),
                   count(*) FILTER (WHERE score NOT BETWEEN 0 AND 1 OR score IS NULL),
                   count(DISTINCT versao)
            FROM gold.score_propensao
        """).fetchone()
        assert score_contract == (2_816, 2_816, 0, 1)
        queue_contract = con.execute("""
            SELECT count(*), count(DISTINCT cliente_id),
                   count(*) FILTER (
                     WHERE score NOT BETWEEN 0 AND 1 OR motivo IS NULL OR trim(motivo)=''
                       OR sugestao IS NULL OR trim(sugestao)=''
                   ), count(DISTINCT versao)
            FROM gold.fila_semanal
        """).fetchone()
        assert queue_contract == (200, 200, 0, 1)
        latest = con.execute("""
            SELECT versao, auc, lift_top200, brier_score,
                   brier_score_sem_calibracao, calibration_gap
            FROM gold.modelo_metricas
            ORDER BY _treinado_em DESC LIMIT 1
        """).fetchone()
        versions = con.execute("""
            SELECT (SELECT max(versao) FROM gold.score_propensao),
                   (SELECT max(versao) FROM gold.fila_semanal)
        """).fetchone()
        assert versions == (latest[0], latest[0])
        assert 0.5 < float(latest[1]) < 0.99
        assert float(latest[2]) >= 2.5
        assert float(latest[3]) <= 0.075
        assert float(latest[3]) < float(latest[4])
        assert float(latest[5]) <= 0.02
    alias = MlflowClient(
        tracking_uri=_tracking_uri(), registry_uri=_tracking_uri()
    ).get_model_version_by_alias("propensao_compra", "prod")
    assert str(alias.version) == str(latest[0])


def test_queue_contains_only_active_current_assignments_and_dense_ranks():
    with connection(read_only=True) as con:
        assert (
            con.execute("""
            SELECT count(*) FROM gold.fila_semanal f
            WHERE NOT EXISTS (
              SELECT 1 FROM silver.carteira c JOIN silver.vendedores v USING (vendedor_id)
              WHERE c.cliente_id=f.cliente_id AND c.vigente
                AND NOT c.orfao_vendedor_desligado AND v.ativo AND v.nome=f.vendedor
            )
        """).fetchone()[0]
            == 0
        )
        assert (
            con.execute("""
            SELECT count(*) FROM (
              SELECT vendedor, min(ordem) AS minimo, max(ordem) AS maximo,
                     count(*) AS contatos, count(DISTINCT ordem) AS ordens
              FROM gold.fila_semanal GROUP BY vendedor
              HAVING minimo<>1 OR maximo<>contatos OR ordens<>contatos
            )
        """).fetchone()[0]
            == 0
        )
        seller = con.execute(
            "SELECT vendedor FROM gold.fila_semanal ORDER BY vendedor LIMIT 1"
        ).fetchone()[0]
        priorities = con.execute("SELECT * FROM gold.priorizar_carteira(?, 3)", [seller]).fetchall()
        assert len(priorities) == 3


def test_required_business_objects_exist():
    required = {
        "fato_vendas",
        "receita_mensal",
        "ranking_marcas",
        "clientes_em_risco",
        "jornada_recompra",
        "curva_recompra",
        "curva_recorrencia_recompra",
        "catalogo_produtos",
        "desempenho_canais",
        "features_cliente",
        "score_propensao",
        "fila_semanal",
        "retorno_ligacao",
        "fila_semanal_status",
        "funil_crm",
        "risco_estoque",
        "carteiras_orfas",
        "mart_financeiro_recebimento",
        "forecast_faturamento_backtest",
        "forecast_faturamento_modelos",
        "forecast_faturamento_3m",
    }
    with connection(read_only=True) as con:
        existing = {
            row[0]
            for row in con.execute("""
                SELECT table_name FROM duckdb_tables() WHERE schema_name='gold'
                UNION SELECT view_name FROM duckdb_views() WHERE schema_name='gold'
            """).fetchall()
        }
    assert required <= existing


def test_customer_dates_exclude_canceled_orders():
    with connection(read_only=True) as con:
        invalid = con.execute("""
            SELECT count(*) FROM gold.dim_cliente d
            WHERE primeiro_pedido IS DISTINCT FROM (
                    SELECT min(data_pedido) FROM silver.pedidos p
                    WHERE p.cliente_id=d.cliente_id AND NOT p.cancelado
                  )
               OR ultimo_pedido IS DISTINCT FROM (
                    SELECT max(data_pedido) FROM silver.pedidos p
                    WHERE p.cliente_id=d.cliente_id AND NOT p.cancelado
                  )
        """).fetchone()[0]
    assert invalid == 0


def test_sales_rep_mart_has_one_row_for_every_employment_month():
    with connection(read_only=True) as con:
        expected = con.execute("""
            SELECT count(*)
            FROM gold.dim_vendedor v
            CROSS JOIN (
              SELECT DISTINCT date_trunc('month', data)::DATE AS periodo
              FROM gold.dim_calendario
            ) m
            WHERE m.periodo >= date_trunc('month', v.data_admissao)
              AND m.periodo <= date_trunc(
                'month', least(
                  coalesce(v.data_desligamento, DATE '2026-08-31'), DATE '2026-08-31'
                )
              )
        """).fetchone()[0]
        actual, unique_rows = con.execute("""
            SELECT count(*), count(DISTINCT (vendedor_id, ano, mes))
            FROM gold.mart_vendas_por_vendedor
        """).fetchone()
    assert actual == unique_rows == expected


def test_operational_insight_marts_reconcile_to_fixed_sources():
    with connection(read_only=True) as con:
        finance = con.execute("""
            SELECT sum(titulos_vencidos), round(sum(vencido), 2),
                   sum(titulos_a_vencer), round(sum(a_vencer), 2),
                   round(sum(custo_taxa), 2)
            FROM gold.mart_financeiro_recebimento
        """).fetchone()
        crm = con.execute("""
            SELECT sum(oportunidades),
                   sum(oportunidades) FILTER (
                     WHERE etapa NOT IN ('Fechado ganho', 'Fechado perdido')
                   ),
                   round(sum(valor_estimado) FILTER (
                     WHERE etapa NOT IN ('Fechado ganho', 'Fechado perdido')
                   ), 2)
            FROM gold.funil_crm
        """).fetchone()
        inventory = con.execute("""
            SELECT count(*) FILTER (WHERE status_estoque='Ruptura'),
                   count(*) FILTER (WHERE status_estoque='Estoque baixo'),
                   round(sum(receita_90d) FILTER (WHERE status_estoque='Ruptura'), 2)
            FROM gold.risco_estoque
        """).fetchone()
        orphaned = con.execute("""
            SELECT count(*), count(DISTINCT cliente_id),
                   round(sum(receita_historica), 2)
            FROM gold.carteiras_orfas
        """).fetchone()
    assert tuple(map(float, finance)) == (1368, 5_196_718.95, 497, 1_525_740.65, 508_500.22)
    assert tuple(map(float, crm)) == (5_979, 3_719, 199_553_343.99)
    assert tuple(map(float, inventory)) == (36, 2, 1_741_979.45)
    assert tuple(map(float, orphaned)) == (441, 441, 16_224_918.67)
