from __future__ import annotations

from .database import connection

QUEUE_COLUMNS = {
    "vendedor": "Nome do vendedor atribuído.",
    "ordem": "Prioridade dentro da carteira do vendedor.",
    "cliente_id": "Identificador canônico do cliente.",
    "razao_social": "Nome do cliente.",
    "cidade": "Cidade do cliente.",
    "uf": "UF do cliente.",
    "score": "Probabilidade estimada de compra em até sete dias.",
    "faixa": "Quartil do score.",
    "ticket_medio": "Receita média por pedido.",
    "motivo": "Motivo legível da priorização.",
    "sugestao": "Produto disponível sugerido para o contato.",
    "_referencia": "Semana de referência da fila.",
    "versao": "Versão do modelo usada para gerar o score.",
}


def build_queue() -> dict[str, int | float]:
    with connection() as con:
        con.execute("""
            CREATE OR REPLACE TABLE gold.fila_semanal AS
            WITH elegiveis AS (
              SELECT s.*, f.ticket_medio, f.atraso_relativo, f.intervalo_medio_dias,
                     f.recencia_dias, f.comprou_lancamento, f.valor_total,
                     d.razao_social, d.cidade, d.uf, v.nome AS vendedor
              FROM gold.score_propensao s
              JOIN gold.features_cliente f USING (cliente_id)
              JOIN gold.dim_cliente d USING (cliente_id)
              JOIN silver.carteira c USING (cliente_id)
              JOIN silver.vendedores v USING (vendedor_id)
              WHERE c.vigente AND NOT c.orfao_vendedor_desligado AND v.ativo
              QUALIFY row_number() OVER (PARTITION BY s.cliente_id ORDER BY c.data_inicio DESC)=1
            ), top200 AS (
              SELECT * FROM elegiveis ORDER BY score DESC LIMIT 200
            ), marca_preferida AS (
              SELECT cliente_id, marca,
                     row_number() OVER (PARTITION BY cliente_id ORDER BY sum(receita) DESC) AS rn
              FROM gold.fato_vendas GROUP BY cliente_id, marca
            ), estoque_atual AS (
              SELECT e.* FROM silver.estoque e
              QUALIFY row_number() OVER (PARTITION BY sku ORDER BY data_snapshot DESC)=1
            ), sugestoes AS (
              SELECT t.cliente_id, p.sku, p.descricao,
                     row_number() OVER (PARTITION BY t.cliente_id ORDER BY e.saldo DESC, p.sku) AS rn
              FROM top200 t JOIN marca_preferida m ON m.cliente_id=t.cliente_id AND m.rn=1
              JOIN silver.produtos p ON p.marca=m.marca AND p.ativo
              JOIN estoque_atual e ON e.sku=p.sku AND e.saldo>0
              WHERE NOT EXISTS (
                SELECT 1 FROM gold.fato_vendas f WHERE f.cliente_id=t.cliente_id AND f.sku=p.sku
                  AND f.data_pedido >= t._referencia - INTERVAL 90 DAY)
            )
            SELECT t.vendedor,
                   row_number() OVER (PARTITION BY t.vendedor ORDER BY t.score DESC)::INTEGER AS ordem,
                   t.cliente_id, t.razao_social, t.cidade, t.uf, t.score, t.faixa,
                   t.ticket_medio,
                   CASE WHEN t.atraso_relativo > 3 THEN
                          printf('Costuma comprar a cada %.0f dias e está há %.0f dias sem pedido. Risco de concorrência.', t.intervalo_medio_dias, t.recencia_dias)
                        WHEN t.atraso_relativo > 1.5 THEN
                          printf('No momento %.1f vezes atrás do ciclo de compra habitual.', t.atraso_relativo)
                        WHEN t.comprou_lancamento = 1 THEN 'Comprou um lançamento recente. Alta chance de repetir.'
                        WHEN t.valor_total >= quantile_cont(t.valor_total, .9) OVER () THEN
                          printf('Cliente de alto valor com R$ %.2f de receita no período. Manter próximo.', t.valor_total)
                        ELSE 'Em dia. Contato de manutenção de relacionamento.' END AS motivo,
                   coalesce(s.sku || ' · ' || s.descricao, 'Revisar o mix de produtos atual') AS sugestao,
                   t._referencia, t.versao
            FROM top200 t LEFT JOIN sugestoes s ON s.cliente_id=t.cliente_id AND s.rn=1
        """)
        con.execute(
            "COMMENT ON TABLE gold.fila_semanal IS 'Os 200 clientes elegíveis com maior probabilidade de compra na semana.'"
        )
        for column, description in QUEUE_COLUMNS.items():
            escaped = description.replace("'", "''")
            con.execute(f"COMMENT ON COLUMN gold.fila_semanal.{column} IS '{escaped}'")
        con.execute("""
            CREATE OR REPLACE MACRO gold.priorizar_carteira(p_vendedor, p_quantos) AS TABLE
              SELECT * FROM gold.fila_semanal WHERE vendedor=p_vendedor ORDER BY ordem LIMIT p_quantos
        """)
        con.execute("""
            CREATE OR REPLACE MACRO gold.contexto_cliente(p_cliente_id) AS TABLE
              SELECT cliente_id, razao_social, max(data_pedido) AS ultima_compra,
                     count(DISTINCT pedido_id) AS pedidos, sum(receita) AS receita,
                     sum(receita)/nullif(count(DISTINCT pedido_id),0) AS ticket_medio,
                     mode(marca) AS marca_preferida
              FROM gold.fato_vendas WHERE cliente_id=p_cliente_id GROUP BY cliente_id, razao_social
        """)
        con.execute("""
            CREATE OR REPLACE MACRO gold.sugerir_produtos(p_cliente_id) AS TABLE
              SELECT sku, max(marca) AS marca, max(categoria) AS categoria, max(data_pedido) AS ultima_compra,
                     sum(receita) AS receita_historica
              FROM gold.fato_vendas WHERE cliente_id=p_cliente_id
              GROUP BY sku HAVING max(data_pedido) < DATE '2026-08-31' - INTERVAL 90 DAY
              ORDER BY receita_historica DESC LIMIT 10
        """)
        con.execute("""
            CREATE OR REPLACE MACRO gold.checar_disponibilidade(p_sku) AS TABLE
              SELECT sku, data_snapshot, saldo, ruptura FROM silver.estoque
              WHERE sku=p_sku ORDER BY data_snapshot DESC LIMIT 1
        """)
        count, empty, invalid, sellers = con.execute("""
            SELECT count(*), count(*) FILTER (WHERE motivo IS NULL OR trim(motivo)=''),
                   count(*) FILTER (WHERE score NOT BETWEEN 0 AND 1), count(DISTINCT vendedor)
            FROM gold.fila_semanal
        """).fetchone()
        if (count, empty, invalid) != (200, 0, 0):
            raise AssertionError(f"Contrato da fila inválido: {(count, empty, invalid)}")
        expected = float(
            con.execute("SELECT sum(score*ticket_medio) FROM gold.fila_semanal").fetchone()[0]
        )
        return {"contatos": count, "vendedores": sellers, "receita_esperada": expected}


def ensure_return_table() -> None:
    with connection() as con:
        con.execute("""
            CREATE TABLE IF NOT EXISTS gold.retorno_ligacao (
              cliente_id INTEGER, vendedor VARCHAR,
              status VARCHAR CHECK (status IN ('vendeu','vai_pensar','sem_interesse','nao_atendeu')),
              comentario VARCHAR CHECK (length(comentario) <= 500),
              registrado_em TIMESTAMP, registrado_por VARCHAR, _referencia DATE
            )
        """)
        con.execute(
            "COMMENT ON TABLE gold.retorno_ligacao IS 'Desfecho registrado pela equipe após cada ligação; o pipeline não sobrescreve.'"
        )
        for column, description in {
            "cliente_id": "Cliente contatado.",
            "vendedor": "Vendedor atribuído.",
            "status": "Desfecho padronizado da ligação.",
            "comentario": "Observação opcional do vendedor.",
            "registrado_em": "Timestamp de quando o desfecho foi registrado.",
            "registrado_por": "Identidade local que registrou o desfecho.",
            "_referencia": "Semana da fila que originou o contato.",
        }.items():
            escaped = description.replace("'", "''")
            con.execute(f"COMMENT ON COLUMN gold.retorno_ligacao.{column} IS '{escaped}'")
        con.execute("""
            CREATE OR REPLACE VIEW gold.fila_semanal_status AS
            WITH ultimo AS (
              SELECT * FROM gold.retorno_ligacao
              QUALIFY row_number() OVER (
                PARTITION BY cliente_id, vendedor, _referencia ORDER BY registrado_em DESC
              )=1
            )
            SELECT f.*, r.status, r.comentario, r.registrado_em, r.registrado_por
            FROM gold.fila_semanal f
            LEFT JOIN ultimo r
              ON r.cliente_id=f.cliente_id AND r.vendedor=f.vendedor
             AND r._referencia=f._referencia
        """)
        con.execute(
            "COMMENT ON VIEW gold.fila_semanal_status IS "
            "'Fila semanal atual enriquecida com o último desfecho da mesma atribuição.'"
        )
        status_columns = {
            **QUEUE_COLUMNS,
            "status": "Último desfecho padronizado para esta atribuição semanal.",
            "comentario": "Última observação opcional de desfecho para esta atribuição semanal.",
            "registrado_em": "Timestamp do último desfecho para esta atribuição semanal.",
            "registrado_por": "Identidade local que registrou o último desfecho.",
        }
        for column, description in status_columns.items():
            escaped = description.replace("'", "''")
            con.execute(f"COMMENT ON COLUMN gold.fila_semanal_status.{column} IS '{escaped}'")
