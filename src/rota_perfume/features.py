from __future__ import annotations

from .config import FEATURE_COLUMNS
from .database import connection


def _feature_select(reference: str, *, target: bool) -> str:
    target_sql = (
        """
        , CASE WHEN EXISTS (
            SELECT 1 FROM gold.fato_vendas futuro
            WHERE futuro.cliente_id = r.cliente_id
              AND futuro.data_pedido BETWEEN DATE '2026-08-01' AND DATE '2026-08-07'
          ) THEN 1 ELSE 0 END::INTEGER AS comprou_em_7d
    """
        if target
        else ""
    )
    return f"""
        WITH vendas AS (
          SELECT * FROM gold.fato_vendas WHERE data_pedido < DATE '{reference}'
        ), pedidos AS (
          SELECT cliente_id, pedido_id, data_pedido, sum(receita) AS receita, sum(margem) AS margem
          FROM vendas GROUP BY ALL
        ), rfm AS (
          SELECT cliente_id,
                 datediff('day', max(data_pedido), DATE '{reference}')::DOUBLE AS recencia_dias,
                 count(DISTINCT pedido_id)::DOUBLE AS frequencia_pedidos,
                 sum(receita)::DOUBLE AS valor_total,
                 (sum(receita)/nullif(count(DISTINCT pedido_id),0))::DOUBLE AS ticket_medio,
                 sum(margem)::DOUBLE AS margem_total,
                 (sum(margem)/nullif(sum(receita),0))::DOUBLE AS margem_percentual,
                 count(DISTINCT pedido_id) FILTER (
                   WHERE data_pedido >= DATE '{reference}' - INTERVAL 90 DAY)::DOUBLE AS pedidos_ultimos_90d
          FROM pedidos GROUP BY cliente_id
        ), datas AS (
          SELECT cliente_id, data_pedido,
                 datediff('day', lag(data_pedido) OVER (
                   PARTITION BY cliente_id ORDER BY data_pedido), data_pedido)::DOUBLE AS intervalo
          FROM (SELECT DISTINCT cliente_id, data_pedido FROM pedidos)
        ), ritmo AS (
          SELECT cliente_id, avg(intervalo)::DOUBLE AS intervalo_medio_dias,
                 stddev_samp(intervalo)::DOUBLE AS desvio_intervalo_dias
          FROM datas GROUP BY cliente_id
        ), oportunidades AS (
          SELECT cliente_id,
                 count(*) FILTER (WHERE NOT ganha AND NOT perdida)::DOUBLE AS oportunidades_abertas,
                 count(*) FILTER (WHERE ganha)::DOUBLE AS oportunidades_ganhas,
                 (count(*) FILTER (WHERE ganha)/nullif(count(*),0))::DOUBLE AS taxa_ganho
          FROM silver.oportunidades WHERE data_abertura < DATE '{reference}' GROUP BY cliente_id
        ), visitas AS (
          SELECT cliente_id,
                 count(*) FILTER (WHERE data_visita >= DATE '{reference}' - INTERVAL 90 DAY)::DOUBLE AS visitas_90d,
                 (count(*) FILTER (WHERE resultado='Pedido realizado')/nullif(count(*),0))::DOUBLE AS conversao_visita
          FROM silver.visitas WHERE data_visita < DATE '{reference}' GROUP BY cliente_id
        ), mix AS (
          SELECT cliente_id, count(DISTINCT sku)::DOUBLE AS skus_distintos,
                 count(DISTINCT categoria)::DOUBLE AS categorias_distintas,
                 count(DISTINCT marca)::DOUBLE AS marcas_distintas
          FROM vendas GROUP BY cliente_id
        ), marcas AS (
          SELECT cliente_id, marca, sum(receita) AS receita_marca,
                 row_number() OVER (PARTITION BY cliente_id ORDER BY sum(receita) DESC) AS rn
          FROM vendas GROUP BY cliente_id, marca
        ), lancamento AS (
          SELECT cliente_id,
                 max((data_lancamento BETWEEN DATE '{reference}' - INTERVAL 120 DAY
                                           AND DATE '{reference}')::INTEGER)::DOUBLE AS comprou_lancamento
          FROM vendas GROUP BY cliente_id
        )
        SELECT r.cliente_id,
               r.recencia_dias, r.frequencia_pedidos, r.valor_total, r.ticket_medio,
               r.margem_total, r.margem_percentual,
               t.intervalo_medio_dias, t.desvio_intervalo_dias,
               CASE WHEN t.intervalo_medio_dias > 0
                    THEN least(r.recencia_dias/t.intervalo_medio_dias, 10) END::DOUBLE AS atraso_relativo,
               r.pedidos_ultimos_90d,
               coalesce(o.oportunidades_abertas,0)::DOUBLE AS oportunidades_abertas,
               coalesce(o.oportunidades_ganhas,0)::DOUBLE AS oportunidades_ganhas,
               coalesce(o.taxa_ganho,0)::DOUBLE AS taxa_ganho,
               coalesce(v.visitas_90d,0)::DOUBLE AS visitas_90d,
               coalesce(v.conversao_visita,0)::DOUBLE AS conversao_visita,
               coalesce(m.skus_distintos,0)::DOUBLE AS skus_distintos,
               coalesce(m.categorias_distintas,0)::DOUBLE AS categorias_distintas,
               coalesce(m.marcas_distintas,0)::DOUBLE AS marcas_distintas,
               coalesce(top.receita_marca/nullif(r.valor_total,0),0)::DOUBLE AS concentracao_marca_top,
               coalesce(l.comprou_lancamento,0)::DOUBLE AS comprou_lancamento,
               DATE '{reference}' AS _referencia
               {target_sql}
        FROM rfm r
        LEFT JOIN ritmo t USING (cliente_id)
        LEFT JOIN oportunidades o USING (cliente_id)
        LEFT JOIN visitas v USING (cliente_id)
        LEFT JOIN mix m USING (cliente_id)
        LEFT JOIN marcas top ON top.cliente_id=r.cliente_id AND top.rn=1
        LEFT JOIN lancamento l USING (cliente_id)
    """


def build_features() -> dict[str, int | float]:
    with connection() as con:
        con.execute(
            f"CREATE OR REPLACE TABLE gold.features_treino AS {_feature_select('2026-08-01', target=True)}"
        )
        con.execute(
            f"CREATE OR REPLACE TABLE gold.features_cliente AS {_feature_select('2026-08-31', target=False)}"
        )
        for table, description in {
            "features_treino": "Features do cliente no corte de treino, sem vazamento temporal.",
            "features_cliente": "Features atuais do cliente usadas no scoring semanal.",
        }.items():
            con.execute(f"COMMENT ON TABLE gold.{table} IS '{description}'")
            for column in ["cliente_id", *FEATURE_COLUMNS, "_referencia"] + (
                ["comprou_em_7d"] if table == "features_treino" else []
            ):
                con.execute(
                    f"COMMENT ON COLUMN gold.{table}.{column} IS 'Campo {column} no contrato de features.'"
                )
        train_count, positives = con.execute(
            "SELECT count(*), sum(comprou_em_7d) FROM gold.features_treino"
        ).fetchone()
        score_count = con.execute("SELECT count(*) FROM gold.features_cliente").fetchone()[0]
        min_recency = con.execute("SELECT min(recencia_dias) FROM gold.features_treino").fetchone()[
            0
        ]
        if min_recency < 0:
            raise AssertionError("Vazamento temporal: recência negativa")
        return {
            "treino": train_count,
            "pontuacao": score_count,
            "positivos": positives,
            "taxa_base": positives / train_count,
        }
