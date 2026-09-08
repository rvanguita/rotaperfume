from __future__ import annotations

from .config import REFERENCE_DATE
from .database import connection, initialize

DATE = lambda column: (
    f"coalesce(try_strptime({column}, '%Y-%m-%d'), try_strptime({column}, '%d/%m/%Y'))::DATE"
)


def _comment_table(con, schema: str, table: str, description: str) -> None:
    escaped = description.replace("'", "''")
    con.execute(f"COMMENT ON TABLE {schema}.{table} IS '{escaped}'")


def silver_clientes() -> None:
    with connection() as con:
        initialize(con)
        con.execute(f"""
            CREATE OR REPLACE TABLE silver.cliente_id_map AS
            WITH normalizado AS (
              SELECT cliente_id::INTEGER AS cliente_id_original,
                     lpad(regexp_replace(trim(cnpj), '[^0-9]', '', 'g'), 14, '0') AS cnpj,
                     {DATE("data_cadastro")} AS data_cadastro
              FROM bronze.clientes
            )
            SELECT cliente_id_original,
                   first_value(cliente_id_original) OVER (
                     PARTITION BY cnpj ORDER BY data_cadastro, cliente_id_original
                   ) AS cliente_id
            FROM normalizado
        """)
        con.execute(f"""
            CREATE OR REPLACE TABLE silver.clientes AS
            WITH normalizado AS (
              SELECT cliente_id::INTEGER AS cliente_id_original,
                     lpad(regexp_replace(trim(cnpj), '[^0-9]', '', 'g'), 14, '0') AS cnpj,
                     upper(substr(regexp_replace(trim(razao_social), '\\s+', ' ', 'g'), 1, 1)) ||
                       lower(substr(regexp_replace(trim(razao_social), '\\s+', ' ', 'g'), 2)) AS razao_social,
                     trim(segmento) AS segmento, trim(cidade) AS cidade, upper(trim(uf)) AS uf,
                     trim(bairro) AS bairro, {DATE("data_cadastro")} AS data_cadastro,
                     ativo = 'S' AS ativo
              FROM bronze.clientes
            ), ranked AS (
              SELECT *, row_number() OVER (
                       PARTITION BY cnpj ORDER BY data_cadastro, cliente_id_original) AS rn,
                     list(cliente_id_original ORDER BY data_cadastro, cliente_id_original)
                       OVER (PARTITION BY cnpj) AS todos_ids
              FROM normalizado
            )
            SELECT cliente_id_original AS cliente_id, cnpj, razao_social, segmento, cidade, uf,
                   bairro, data_cadastro, ativo,
                   list_filter(todos_ids, x -> x <> cliente_id_original) AS cliente_ids_duplicados,
                   current_timestamp AS _processado_em,
                   (SELECT count(*) FROM bronze.clientes) AS _linhas_origem
            FROM ranked WHERE rn = 1
        """)
        _comment_table(con, "silver", "clientes", "Clientes normalizados e deduplicados por CNPJ.")
        _comment_table(
            con,
            "silver",
            "cliente_id_map",
            "Mapeia IDs de cliente duplicados para o registro canônico.",
        )
        total, unique, bad_date = con.execute(
            "SELECT count(*), count(DISTINCT cnpj), count(*) FILTER (WHERE data_cadastro IS NULL) FROM silver.clientes"
        ).fetchone()
        if (total, unique, bad_date) != (3000, 3000, 0):
            raise AssertionError(f"Contrato de cliente inválido: {(total, unique, bad_date)}")


def silver_pedidos() -> None:
    with connection() as con:
        con.execute(f"""
            CREATE OR REPLACE TABLE silver.pedidos AS
            SELECT p.pedido_id::INTEGER AS pedido_id,
                   coalesce(m.cliente_id, p.cliente_id::INTEGER) AS cliente_id,
                   p.vendedor_id::INTEGER AS vendedor_id,
                   {DATE("p.data_pedido")} AS data_pedido,
                   trim(p.canal) AS canal, trim(p.status) AS status,
                   p.valor_total::DECIMAL(18,2) AS valor_total,
                   p.status = 'Cancelado' AS cancelado,
                   CASE WHEN p.status = 'Cancelado' THEN 0::DECIMAL(18,2)
                        ELSE p.valor_total::DECIMAL(18,2) END AS valor_liquido,
                   year({DATE("p.data_pedido")})::INTEGER AS ano,
                   month({DATE("p.data_pedido")})::INTEGER AS mes,
                   current_timestamp AS _processado_em,
                   (SELECT count(*) FROM bronze.pedidos) AS _linhas_origem
            FROM bronze.pedidos p
            LEFT JOIN silver.cliente_id_map m ON m.cliente_id_original = p.cliente_id::INTEGER
        """)
        _comment_table(
            con, "silver", "pedidos", "Pedidos tipados; pedidos cancelados têm valor líquido zero."
        )
        invalid = con.execute("""
            SELECT count(*) FROM silver.pedidos
            WHERE data_pedido IS NULL OR (cancelado AND valor_liquido <> 0)
        """).fetchone()[0]
        if invalid:
            raise AssertionError(f"Contrato de pedido violado em {invalid} linha(s)")


def silver_itens_produtos() -> None:
    with connection() as con:
        con.execute(f"""
            CREATE OR REPLACE TABLE silver.produtos AS
            SELECT trim(sku) AS sku, trim(descricao) AS descricao, trim(categoria) AS categoria,
                   trim(marca) AS marca, trim(nota_olfativa) AS nota_olfativa,
                   preco_tabela::DECIMAL(18,2) AS preco_tabela,
                   custo_unitario::DECIMAL(18,2) AS custo_unitario,
                   trim(unidade) AS unidade, ativo = 'S' AS ativo,
                   {DATE("data_lancamento")} AS data_lancamento,
                   current_timestamp AS _processado_em,
                   (SELECT count(*) FROM bronze.produtos) AS _linhas_origem
            FROM bronze.produtos
        """)
        con.execute("""
            CREATE OR REPLACE TABLE silver.itens_pedido AS
            SELECT i.item_id::INTEGER AS item_id, i.pedido_id::INTEGER AS pedido_id,
                   trim(i.sku) AS sku, i.quantidade::INTEGER AS quantidade,
                   abs(i.quantidade::INTEGER) AS quantidade_abs,
                   i.quantidade::INTEGER < 0 AS devolucao,
                   i.preco_praticado::DECIMAL(18,2) AS preco_praticado,
                   i.desconto_pct::DOUBLE AS desconto_pct,
                   i.valor_bruto::DECIMAL(18,2) AS valor_bruto,
                   NOT p.ativo AS sku_descontinuado,
                   current_timestamp AS _processado_em,
                   (SELECT count(*) FROM bronze.itens_pedido) AS _linhas_origem
            FROM bronze.itens_pedido i JOIN silver.produtos p USING (sku)
        """)
        _comment_table(con, "silver", "produtos", "Catálogo de produtos tipado e documentado.")
        _comment_table(
            con,
            "silver",
            "itens_pedido",
            "Itens tipados; devoluções são preservadas e sinalizadas.",
        )
        if con.execute(
            "SELECT count(*) FROM silver.itens_pedido WHERE quantidade_abs <= 0"
        ).fetchone()[0]:
            raise AssertionError("Um item tem quantidade absoluta não positiva")


def silver_crm_financeiro() -> None:
    with connection() as con:
        con.execute(f"""
            CREATE OR REPLACE TABLE silver.vendedores AS
            SELECT vendedor_id::INTEGER AS vendedor_id, trim(nome) AS nome, trim(regiao) AS regiao,
                   upper(trim(uf)) AS uf, {DATE("data_admissao")} AS data_admissao,
                   {DATE("data_desligamento")} AS data_desligamento,
                   meta_mensal::DECIMAL(18,2) AS meta_mensal,
                   {DATE("data_desligamento")} IS NULL AS ativo,
                   current_timestamp AS _processado_em,
                   (SELECT count(*) FROM bronze.vendedores) AS _linhas_origem
            FROM bronze.vendedores
        """)
        con.execute(f"""
            CREATE OR REPLACE TABLE silver.carteira AS
            SELECT c.carteira_id::INTEGER AS carteira_id,
                   coalesce(m.cliente_id, c.cliente_id::INTEGER) AS cliente_id,
                   c.vendedor_id::INTEGER AS vendedor_id,
                   {DATE("c.data_inicio")} AS data_inicio, {DATE("c.data_fim")} AS data_fim,
                   ({DATE("c.data_fim")} IS NULL AND v.data_desligamento IS NULL) AS vigente,
                   ({DATE("c.data_fim")} IS NULL AND v.data_desligamento IS NOT NULL) AS orfao_vendedor_desligado,
                   current_timestamp AS _processado_em,
                   (SELECT count(*) FROM bronze.carteira) AS _linhas_origem
            FROM bronze.carteira c
            LEFT JOIN silver.cliente_id_map m ON m.cliente_id_original = c.cliente_id::INTEGER
            JOIN silver.vendedores v ON v.vendedor_id = c.vendedor_id::INTEGER
        """)
        con.execute(f"""
            CREATE OR REPLACE TABLE silver.oportunidades AS
            SELECT o.oportunidade_id::INTEGER AS oportunidade_id,
                   coalesce(m.cliente_id, o.cliente_id::INTEGER) AS cliente_id,
                   o.vendedor_id::INTEGER AS vendedor_id, trim(o.origem) AS origem,
                   {DATE("o.data_abertura")} AS data_abertura, trim(o.etapa) AS etapa,
                   o.probabilidade_pct::DOUBLE AS probabilidade_pct,
                   o.valor_estimado::DECIMAL(18,2) AS valor_estimado,
                   {DATE("o.data_fechamento")} AS data_fechamento,
                   try_cast(o.ciclo_dias AS INTEGER) AS ciclo_dias, trim(o.motivo_perda) AS motivo_perda,
                   trim(o.etapa) = 'Fechado ganho' AS ganha,
                   trim(o.etapa) = 'Fechado perdido' AS perdida,
                   current_timestamp AS _processado_em,
                   (SELECT count(*) FROM bronze.oportunidades) AS _linhas_origem
            FROM bronze.oportunidades o
            LEFT JOIN silver.cliente_id_map m ON m.cliente_id_original = o.cliente_id::INTEGER
        """)
        con.execute(f"""
            CREATE OR REPLACE TABLE silver.visitas AS
            SELECT v.visita_id::INTEGER AS visita_id,
                   coalesce(m.cliente_id, v.cliente_id::INTEGER) AS cliente_id,
                   v.vendedor_id::INTEGER AS vendedor_id, {DATE("v.data_visita")} AS data_visita,
                   trim(v.resultado) AS resultado, try_cast(v.duracao_min AS INTEGER) AS duracao_min,
                   current_timestamp AS _processado_em,
                   (SELECT count(*) FROM bronze.visitas) AS _linhas_origem
            FROM bronze.visitas v
            LEFT JOIN silver.cliente_id_map m ON m.cliente_id_original = v.cliente_id::INTEGER
        """)
        con.execute(f"""
            CREATE OR REPLACE TABLE silver.pagamentos AS
            SELECT pagamento_id::INTEGER AS pagamento_id, pedido_id::INTEGER AS pedido_id,
                   trim(forma_pagamento) AS forma_pagamento, try_cast(parcelas AS INTEGER) AS parcelas,
                   valor::DECIMAL(18,2) AS valor, taxa_pct::DOUBLE AS taxa_pct,
                   valor_liquido::DECIMAL(18,2) AS valor_liquido,
                   {DATE("data_vencimento")} AS data_vencimento,
                   {DATE("data_pagamento")} AS data_pagamento,
                   trim(status_pagamento) AS status_pagamento,
                   current_timestamp AS _processado_em,
                   (SELECT count(*) FROM bronze.pagamentos) AS _linhas_origem
            FROM bronze.pagamentos
        """)
        con.execute(f"""
            CREATE OR REPLACE TABLE silver.estoque AS
            SELECT {DATE("data_snapshot")} AS data_snapshot, trim(sku) AS sku,
                   saldo::INTEGER AS saldo, saldo::INTEGER = 0 AS ruptura,
                   current_timestamp AS _processado_em,
                   (SELECT count(*) FROM bronze.estoque) AS _linhas_origem
            FROM bronze.estoque
        """)
        descriptions = {
            "vendedores": "Vendedores tipados com status de atividade.",
            "carteira": "Carteiras de clientes com vigência e vínculos órfãos expostos.",
            "oportunidades": "Oportunidades de CRM com desfechos normalizados.",
            "visitas": "Histórico de visitas de venda tipado.",
            "pagamentos": "Pagamentos e recebimentos tipados.",
            "estoque": "Snapshots de estoque com flag de ruptura.",
        }
        for table, description in descriptions.items():
            _comment_table(con, "silver", table, description)


def gold_dimensoes() -> None:
    with connection() as con:
        con.execute(f"""
            CREATE OR REPLACE TABLE gold.dim_cliente AS
            SELECT c.cliente_id, c.cnpj, c.razao_social, c.segmento, c.cidade, c.uf,
                   c.data_cadastro,
                   min(p.data_pedido) FILTER (WHERE NOT p.cancelado) AS primeiro_pedido,
                   max(p.data_pedido) FILTER (WHERE NOT p.cancelado) AS ultimo_pedido,
                   count(DISTINCT p.pedido_id) FILTER (WHERE NOT p.cancelado) AS total_pedidos,
                   coalesce(sum(p.valor_liquido), 0)::DECIMAL(18,2) AS receita_acumulada,
                   datediff('day', max(p.data_pedido) FILTER (WHERE NOT p.cancelado), DATE '{REFERENCE_DATE}') AS dias_sem_comprar
            FROM silver.clientes c LEFT JOIN silver.pedidos p USING (cliente_id)
            GROUP BY ALL
        """)
        con.execute("""
            CREATE OR REPLACE TABLE gold.dim_produto AS
            SELECT sku, descricao, marca, categoria, nota_olfativa, custo_unitario,
                   preco_tabela, data_lancamento, NOT ativo AS descontinuado
            FROM silver.produtos
        """)
        con.execute("""
            CREATE OR REPLACE TABLE gold.dim_vendedor AS
            SELECT vendedor_id, nome, regiao, uf, data_admissao, data_desligamento,
                   meta_mensal, ativo
            FROM silver.vendedores
        """)
        con.execute("""
            CREATE OR REPLACE TABLE gold.dim_calendario AS
            SELECT d::DATE AS data, year(d)::INTEGER AS ano, month(d)::INTEGER AS mes,
                   strftime(d, '%B') AS nome_mes, quarter(d)::INTEGER AS trimestre,
                   strftime(d, '%A') AS dia_semana, month(d) IN (4, 6, 10) AS mes_pico_setor
            FROM generate_series(DATE '2024-09-01', DATE '2026-08-31', INTERVAL 1 DAY) t(d)
        """)
        for table, desc in {
            "dim_cliente": "Dimensão de cliente conformada, uma linha por CNPJ.",
            "dim_produto": "Dimensão de produto conformada, uma linha por SKU.",
            "dim_vendedor": "Dimensão de vendedor conformada.",
            "dim_calendario": "Calendário do período analisado com a sazonalidade do setor.",
        }.items():
            _comment_table(con, "gold", table, desc)


def gold_fato_vendas() -> None:
    with connection() as con:
        con.execute("""
            CREATE OR REPLACE TABLE gold.fato_vendas AS
            SELECT i.item_id, p.pedido_id, p.data_pedido, p.ano, p.mes, p.canal,
                   p.cliente_id, c.razao_social, c.segmento, c.cidade,
                   p.vendedor_id, i.sku, pr.categoria, pr.marca, pr.nota_olfativa,
                   pr.data_lancamento, i.quantidade, i.preco_praticado,
                   i.valor_bruto::DECIMAL(18,2) AS receita,
                   (i.quantidade * pr.custo_unitario)::DECIMAL(18,2) AS custo,
                   (i.valor_bruto - i.quantidade * pr.custo_unitario)::DECIMAL(18,2) AS margem,
                   i.devolucao
            FROM silver.itens_pedido i
            JOIN silver.pedidos p USING (pedido_id)
            JOIN silver.produtos pr USING (sku)
            JOIN gold.dim_cliente c USING (cliente_id)
            WHERE NOT p.cancelado
        """)
        _comment_table(
            con,
            "gold",
            "fato_vendas",
            "Uma linha por item de pedido não cancelado; devoluções seguem negativas.",
        )
        comments = {
            "item_id": "Identificador único do item.",
            "pedido_id": "Pedido que contém o item.",
            "data_pedido": "Data da venda.",
            "ano": "Ano da venda.",
            "mes": "Mês da venda.",
            "canal": "Canal de venda.",
            "cliente_id": "Cliente canônico da venda.",
            "razao_social": "Razão social do cliente.",
            "segmento": "Segmento do cliente.",
            "cidade": "Cidade do cliente.",
            "vendedor_id": "Vendedor atribuído.",
            "sku": "Código do produto.",
            "categoria": "Categoria comercial do produto.",
            "marca": "Marca do produto.",
            "nota_olfativa": "Família olfativa do produto.",
            "data_lancamento": "Data de lançamento do SKU.",
            "quantidade": "Quantidade líquida; negativa para devoluções.",
            "preco_praticado": "Preço unitário praticado.",
            "receita": "Receita líquida; devoluções são negativas.",
            "custo": "Quantidade multiplicada pelo custo unitário.",
            "margem": "Receita menos o custo do produto; não inclui frete.",
            "devolucao": "Indica uma devolução preservada na receita líquida.",
        }
        for column, description in comments.items():
            escaped = description.replace("'", "''")
            con.execute(f"COMMENT ON COLUMN gold.fato_vendas.{column} IS '{escaped}'")


def gold_marts() -> None:
    with connection() as con:
        con.execute(f"""
            CREATE OR REPLACE TABLE gold.mart_vendas_por_vendedor AS
            WITH meses AS (
              SELECT DISTINCT date_trunc('month', data)::DATE AS periodo, ano, mes
              FROM gold.dim_calendario
            ), grade AS (
              SELECT v.*, m.periodo, m.ano, m.mes
              FROM gold.dim_vendedor v CROSS JOIN meses m
              WHERE m.periodo >= date_trunc('month', v.data_admissao)
                AND m.periodo <= date_trunc(
                  'month', least(
                    coalesce(v.data_desligamento, DATE '{REFERENCE_DATE}'), DATE '{REFERENCE_DATE}'
                  )
                )
            ), vendas AS (
              SELECT vendedor_id, ano, mes,
                     sum(receita)::DECIMAL(18,2) AS receita,
                     sum(margem)::DECIMAL(18,2) AS margem,
                     count(DISTINCT cliente_id) AS clientes_atendidos,
                     count(DISTINCT pedido_id) AS pedidos
              FROM gold.fato_vendas
              GROUP BY vendedor_id, ano, mes
            )
            SELECT g.vendedor_id, g.nome AS vendedor, g.ano, g.mes,
                   coalesce(v.receita, 0)::DECIMAL(18,2) AS receita,
                   coalesce(v.margem, 0)::DECIMAL(18,2) AS margem,
                   g.meta_mensal AS meta,
                   coalesce(v.receita, 0) / nullif(g.meta_mensal, 0) AS atingimento,
                   coalesce(v.clientes_atendidos, 0) AS clientes_atendidos,
                   coalesce(v.receita, 0) / nullif(v.pedidos, 0) AS ticket_medio
            FROM grade g
            LEFT JOIN vendas v USING (vendedor_id, ano, mes)
        """)
        con.execute("""
            CREATE OR REPLACE TABLE gold.mart_produto_performance AS
            WITH base AS (
              SELECT sku, marca, categoria, ano, mes, sum(receita) AS receita,
                     sum(margem) AS margem, sum(quantidade) AS quantidade
              FROM gold.fato_vendas GROUP BY ALL
            ), abc AS (
              SELECT *, sum(receita) OVER (PARTITION BY ano, mes ORDER BY receita DESC) /
                        nullif(sum(receita) OVER (PARTITION BY ano, mes), 0) AS receita_acumulada_pct
              FROM base
            )
            SELECT *, margem / nullif(receita, 0) AS margem_percentual,
                   CASE WHEN receita_acumulada_pct <= .8 THEN 'A'
                        WHEN receita_acumulada_pct <= .95 THEN 'B' ELSE 'C' END AS curva_abc
            FROM abc
        """)
        con.execute(f"""
            CREATE OR REPLACE TABLE gold.mart_financeiro_recebimento AS
            SELECT year(data_vencimento)::INTEGER AS ano, month(data_vencimento)::INTEGER AS mes,
                   sum(valor)::DECIMAL(18,2) AS valor_a_receber,
                   sum(CASE WHEN data_pagamento IS NOT NULL THEN valor_liquido ELSE 0 END)::DECIMAL(18,2) AS recebido,
                   sum(valor) FILTER (
                     WHERE data_pagamento IS NULL AND data_vencimento <= DATE '{REFERENCE_DATE}'
                   )::DECIMAL(18,2) AS vencido,
                   sum(valor) FILTER (
                     WHERE data_pagamento IS NULL AND data_vencimento > DATE '{REFERENCE_DATE}'
                   )::DECIMAL(18,2) AS a_vencer,
                   count(*) FILTER (
                     WHERE data_pagamento IS NULL AND data_vencimento <= DATE '{REFERENCE_DATE}'
                   ) AS titulos_vencidos,
                   count(*) FILTER (
                     WHERE data_pagamento IS NULL AND data_vencimento > DATE '{REFERENCE_DATE}'
                   ) AS titulos_a_vencer,
                   avg(greatest(datediff('day', data_vencimento, data_pagamento), 0)) AS atraso_medio_dias,
                   sum(valor - valor_liquido) FILTER (
                     WHERE data_pagamento IS NOT NULL
                   )::DECIMAL(18,2) AS custo_taxa
            FROM silver.pagamentos GROUP BY ALL
        """)
        for table, desc in {
            "mart_vendas_por_vendedor": "Desempenho de vendas por vendedor e mês.",
            "mart_produto_performance": "Receita, margem e curva ABC por SKU e mês.",
            "mart_financeiro_recebimento": "Recebimentos e custos financeiros por data de vencimento.",
        }.items():
            _comment_table(con, "gold", table, desc)


def gold_metricas() -> None:
    with connection() as con:
        statements = {
            "receita_mensal": """SELECT f.ano, f.mes, max(c.nome_mes) AS nome_mes,
                bool_or(c.mes_pico_setor) AS mes_pico_setor, sum(f.receita) AS receita,
                sum(f.margem) AS margem, count(DISTINCT f.pedido_id) AS pedidos
                FROM gold.fato_vendas f JOIN gold.dim_calendario c ON c.data=f.data_pedido GROUP BY f.ano,f.mes""",
            "ranking_marcas": """SELECT marca, sum(receita) AS receita, sum(margem) AS margem,
                sum(margem)/nullif(sum(receita),0) AS margem_percentual,
                sum(receita)/nullif(sum(sum(receita)) OVER (),0) AS participacao_percentual
                FROM gold.fato_vendas GROUP BY marca""",
            "margem_por_categoria": """SELECT categoria, sum(receita) AS receita, sum(margem) AS margem,
                sum(margem)/nullif(sum(receita),0) AS margem_percentual
                FROM gold.fato_vendas GROUP BY categoria""",
            "clientes_em_risco": """SELECT cliente_id, razao_social, segmento, cidade, dias_sem_comprar,
                receita_acumulada / nullif(greatest(datediff('month', primeiro_pedido, ultimo_pedido)+1,1),0) AS receita_media_mensal
                FROM gold.dim_cliente WHERE dias_sem_comprar > 90""",
            "efeito_lancamento": """SELECT sku, marca, categoria,
                sum(receita) FILTER (WHERE data_pedido <= data_lancamento + INTERVAL 120 DAY) AS receita_primeiros_120d,
                sum(receita) FILTER (WHERE data_pedido > data_lancamento + INTERVAL 120 DAY) AS receita_restante
                FROM gold.fato_vendas GROUP BY ALL""",
            "ruptura_por_marca": """SELECT p.marca, count(*) AS snapshots,
                avg(e.ruptura::INTEGER) AS percentual_ruptura
                FROM silver.estoque e JOIN silver.produtos p USING (sku) GROUP BY p.marca""",
            "jornada_recompra": f"""WITH compras_por_dia AS (
                  SELECT cliente_id, data_pedido, sum(receita) AS receita
                  FROM gold.fato_vendas
                  GROUP BY cliente_id, data_pedido
                  HAVING sum(receita) > 0
                ), ordenadas AS (
                  SELECT *, row_number() OVER (
                    PARTITION BY cliente_id ORDER BY data_pedido
                  ) AS ordem
                  FROM compras_por_dia
                ), jornada AS (
                  SELECT cliente_id,
                         min(data_pedido) FILTER (WHERE ordem=1) AS primeira_compra,
                         min(data_pedido) FILTER (WHERE ordem=2) AS segunda_compra
                  FROM ordenadas GROUP BY cliente_id
                )
                SELECT j.cliente_id, coalesce(c.segmento, 'Sem segmento') AS segmento,
                       j.primeira_compra, j.segunda_compra,
                       datediff('day', j.primeira_compra, j.segunda_compra) AS dias_ate_recompra,
                       j.primeira_compra <= DATE '{REFERENCE_DATE}' - INTERVAL 180 DAY
                         AS janela_completa_180d
                FROM jornada j JOIN gold.dim_cliente c USING (cliente_id)""",
            "curva_recompra": """WITH horizontes(dias) AS (
                  VALUES (7), (14), (30), (45), (60), (90), (120), (180)
                ), elegiveis AS (
                  SELECT * FROM gold.jornada_recompra WHERE janela_completa_180d
                )
                SELECT e.segmento, h.dias,
                       count(*) AS clientes_elegiveis,
                       count(*) FILTER (
                         WHERE e.dias_ate_recompra BETWEEN 1 AND h.dias
                       ) AS clientes_recompraram,
                       count(*) FILTER (
                         WHERE e.dias_ate_recompra BETWEEN 1 AND h.dias
                       )::DOUBLE / nullif(count(*), 0) AS taxa_recompra
                FROM elegiveis e CROSS JOIN horizontes h
                GROUP BY e.segmento, h.dias""",
            "curva_recorrencia_recompra": f"""WITH compras_por_mes AS (
                  SELECT cliente_id, date_trunc('month', data_pedido)::DATE AS mes_compra,
                         sum(receita) AS receita
                  FROM gold.fato_vendas
                  GROUP BY cliente_id, date_trunc('month', data_pedido)::DATE
                  HAVING sum(receita) > 0
                ), primeira_compra AS (
                  SELECT cliente_id, min(mes_compra) AS coorte_mes
                  FROM compras_por_mes GROUP BY cliente_id
                ), atividade AS (
                  SELECT p.cliente_id, f.coorte_mes, p.mes_compra,
                         coalesce(c.segmento, 'Sem segmento') AS segmento,
                         datediff('month', f.coorte_mes, p.mes_compra)::INTEGER
                           AS meses_desde_primeira_compra
                  FROM compras_por_mes p JOIN primeira_compra f USING (cliente_id)
                  JOIN gold.dim_cliente c USING (cliente_id)
                ), coortes AS (
                  SELECT f.coorte_mes, coalesce(c.segmento, 'Sem segmento') AS segmento,
                         count(*) AS clientes_coorte
                  FROM primeira_compra f JOIN gold.dim_cliente c USING (cliente_id)
                  GROUP BY f.coorte_mes, coalesce(c.segmento, 'Sem segmento')
                )
                SELECT c.coorte_mes, c.segmento,
                       h.meses_desde_primeira_compra::INTEGER AS meses_desde_primeira_compra,
                       c.clientes_coorte,
                       count(DISTINCT a.cliente_id) AS clientes_ativos,
                       count(DISTINCT a.cliente_id)::DOUBLE /
                         nullif(c.clientes_coorte, 0) AS taxa_recorrencia
                FROM coortes c
                CROSS JOIN range(0, 13) h(meses_desde_primeira_compra)
                LEFT JOIN atividade a
                 ON a.coorte_mes=c.coorte_mes
                 AND a.segmento=c.segmento
                 AND a.meses_desde_primeira_compra=h.meses_desde_primeira_compra
                WHERE c.coorte_mes + h.meses_desde_primeira_compra * INTERVAL 1 MONTH
                      <= date_trunc('month', DATE '{REFERENCE_DATE}')
                GROUP BY c.coorte_mes, c.segmento, h.meses_desde_primeira_compra,
                         c.clientes_coorte""",
            "catalogo_produtos": """WITH vendas AS (
                  SELECT sku, sum(quantidade) AS unidades_vendidas,
                         sum(receita) AS receita, sum(margem) AS margem,
                         count(DISTINCT pedido_id) AS pedidos,
                         count(DISTINCT cliente_id) AS clientes,
                         max(data_pedido) AS ultima_venda
                  FROM gold.fato_vendas GROUP BY sku
                ), estoque_atual AS (
                  SELECT sku, data_snapshot, saldo, ruptura
                  FROM silver.estoque
                  QUALIFY row_number() OVER (
                    PARTITION BY sku ORDER BY data_snapshot DESC
                  )=1
                )
                SELECT p.sku, p.descricao, p.marca, p.categoria, p.nota_olfativa,
                       p.preco_tabela, p.descontinuado,
                       coalesce(v.unidades_vendidas, 0) AS unidades_vendidas,
                       coalesce(v.receita, 0) AS receita,
                       coalesce(v.margem, 0) AS margem,
                       coalesce(v.margem, 0)/nullif(v.receita, 0) AS margem_percentual,
                       coalesce(v.pedidos, 0) AS pedidos,
                       coalesce(v.clientes, 0) AS clientes,
                       v.ultima_venda, e.data_snapshot AS data_estoque,
                       coalesce(e.saldo, 0) AS saldo_estoque,
                       coalesce(e.ruptura, true) AS ruptura
                FROM gold.dim_produto p
                LEFT JOIN vendas v USING (sku)
                LEFT JOIN estoque_atual e USING (sku)""",
            "desempenho_canais": """SELECT canal, sum(receita) AS receita,
                       sum(receita)/nullif(sum(sum(receita)) OVER (), 0) AS participacao_receita,
                       sum(margem) AS margem,
                       sum(margem)/nullif(sum(receita), 0) AS margem_percentual,
                       count(DISTINCT pedido_id) AS pedidos,
                       count(DISTINCT cliente_id) AS clientes,
                       sum(receita)/nullif(count(DISTINCT pedido_id), 0) AS ticket_medio,
                       -sum(receita) FILTER (WHERE receita < 0) AS valor_devolvido,
                       -sum(receita) FILTER (WHERE receita < 0) /
                         nullif(sum(receita) FILTER (WHERE receita > 0), 0)
                         AS percentual_devolucao
                FROM gold.fato_vendas GROUP BY canal""",
            "funil_crm": f"""SELECT origem, etapa,
                       count(*) AS oportunidades,
                       count(DISTINCT cliente_id) AS clientes,
                       sum(valor_estimado)::DECIMAL(18,2) AS valor_estimado,
                       sum(valor_estimado * probabilidade_pct / 100)::DECIMAL(18,2)
                         AS valor_ponderado,
                       avg(ciclo_dias) FILTER (WHERE ganha OR perdida) AS ciclo_medio_dias,
                       avg(datediff('day', data_abertura, DATE '{REFERENCE_DATE}'))
                         FILTER (WHERE NOT ganha AND NOT perdida) AS idade_media_aberta_dias
                FROM silver.oportunidades GROUP BY origem, etapa""",
            "risco_estoque": f"""WITH estoque_atual AS (
                  SELECT sku, data_snapshot, saldo
                  FROM silver.estoque
                  QUALIFY row_number() OVER (
                    PARTITION BY sku ORDER BY data_snapshot DESC
                  )=1
                ), vendas_90d AS (
                  SELECT sku, sum(receita) AS receita_90d, sum(margem) AS margem_90d,
                         count(DISTINCT pedido_id) AS pedidos_90d,
                         count(DISTINCT cliente_id) AS clientes_90d
                  FROM gold.fato_vendas
                  WHERE data_pedido > DATE '{REFERENCE_DATE}' - INTERVAL 90 DAY
                    AND data_pedido <= DATE '{REFERENCE_DATE}'
                  GROUP BY sku
                )
                SELECT p.sku, p.descricao, p.marca, p.categoria, p.ativo,
                       e.data_snapshot,
                       coalesce(e.saldo, 0) AS saldo,
                       CASE WHEN coalesce(e.saldo, 0)=0 THEN 'Ruptura'
                            WHEN e.saldo <= 5 THEN 'Estoque baixo' ELSE 'Disponível' END
                         AS status_estoque,
                       coalesce(v.receita_90d, 0)::DECIMAL(18,2) AS receita_90d,
                       coalesce(v.margem_90d, 0)::DECIMAL(18,2) AS margem_90d,
                       coalesce(v.pedidos_90d, 0) AS pedidos_90d,
                       coalesce(v.clientes_90d, 0) AS clientes_90d
                FROM silver.produtos p
                LEFT JOIN estoque_atual e USING (sku)
                LEFT JOIN vendas_90d v USING (sku)""",
            "carteiras_orfas": f"""WITH orfas AS (
                  SELECT c.cliente_id, c.vendedor_id, c.data_inicio
                  FROM silver.carteira c
                  WHERE c.orfao_vendedor_desligado
                  QUALIFY row_number() OVER (
                    PARTITION BY c.cliente_id ORDER BY c.data_inicio DESC, c.carteira_id DESC
                  )=1
                ), vendas AS (
                  SELECT cliente_id, max(data_pedido) AS ultima_compra,
                         sum(receita)::DECIMAL(18,2) AS receita_historica,
                         sum(receita) FILTER (
                           WHERE data_pedido >= DATE '{REFERENCE_DATE}' - INTERVAL 12 MONTH
                         )::DECIMAL(18,2) AS receita_12m
                  FROM gold.fato_vendas GROUP BY cliente_id
                )
                SELECT o.cliente_id, c.razao_social, c.segmento, c.cidade, c.uf,
                       o.vendedor_id, v.nome AS antigo_vendedor, v.data_desligamento,
                       x.ultima_compra, coalesce(x.receita_historica, 0) AS receita_historica,
                       coalesce(x.receita_12m, 0) AS receita_12m
                FROM orfas o JOIN gold.dim_cliente c USING (cliente_id)
                JOIN gold.dim_vendedor v USING (vendedor_id)
                LEFT JOIN vendas x USING (cliente_id)""",
        }
        descriptions = {
            "receita_mensal": "Como receita, margem e pedidos variam a cada mês?",
            "ranking_marcas": "Quais marcas lideram receita, margem e participação de mercado?",
            "margem_por_categoria": "Quais categorias de alto giro produzem margem baixa?",
            "clientes_em_risco": "Quais clientes não compram há mais de 90 dias?",
            "efeito_lancamento": "Quanto um lançamento vende nos seus primeiros 120 dias?",
            "ruptura_por_marca": "Quais marcas mais sofrem ruptura de estoque?",
            "jornada_recompra": "Quanto tempo cada cliente leva entre a primeira e a segunda compra observada?",
            "curva_recompra": "Que parcela da coorte fixa de 180 dias recompra em cada horizonte?",
            "curva_recorrencia_recompra": "Que parcela de cada coorte mensal volta a comprar de M+0 a M+12?",
            "catalogo_produtos": "Quais produtos compõem o portfólio e como vão em vendas e estoque?",
            "desempenho_canais": "Como receita, margem, clientes, pedidos e devoluções se distribuem por canal?",
            "funil_crm": "Onde as oportunidades de CRM se concentram e qual a idade do pipeline aberto?",
            "risco_estoque": "Quais produtos têm risco de estoque e exposição de receita recente?",
            "carteiras_orfas": "Quais clientes seguem atribuídos a vendedores desligados?",
        }
        for name, select in statements.items():
            con.execute(f"CREATE OR REPLACE VIEW gold.{name} AS {select}")
            escaped = descriptions[name].replace("'", "''")
            con.execute(f"COMMENT ON VIEW gold.{name} IS '{escaped}'")
            columns = con.execute(
                "SELECT column_name FROM duckdb_columns() WHERE schema_name='gold' AND table_name=?",
                [name],
            ).fetchall()
            for (column,) in columns:
                detail = f"Campo {column} usado para responder: {descriptions[name]}".replace(
                    "'", "''"
                )
                con.execute(f"COMMENT ON COLUMN gold.{name}.{column} IS '{detail}'")


def quality_tests() -> dict[str, float | int]:
    with connection(read_only=True) as con:
        values = {
            "receita_silver": float(
                con.execute("SELECT round(sum(valor_liquido),2) FROM silver.pedidos").fetchone()[0]
            ),
            "receita_gold": float(
                con.execute("SELECT round(sum(receita),2) FROM gold.fato_vendas").fetchone()[0]
            ),
            "cnpj_duplicados": con.execute(
                "SELECT count(*)-count(DISTINCT cnpj) FROM silver.clientes"
            ).fetchone()[0],
            "datas_nulas": con.execute(
                "SELECT count(*) FROM silver.pedidos WHERE data_pedido IS NULL"
            ).fetchone()[0],
            "receita_negativa_invalida": con.execute(
                "SELECT count(*) FROM gold.fato_vendas WHERE receita < 0 AND NOT devolucao"
            ).fetchone()[0],
            "linhas_fato": con.execute("SELECT count(*) FROM gold.fato_vendas").fetchone()[0],
            "pedidos_orfaos": con.execute(
                "SELECT count(*) FROM gold.fato_vendas f ANTI JOIN silver.pedidos p USING(pedido_id)"
            ).fetchone()[0],
            "clientes_orfaos": con.execute(
                "SELECT count(*) FROM gold.fato_vendas f ANTI JOIN silver.clientes c USING(cliente_id)"
            ).fetchone()[0],
            "receita_mart": float(
                con.execute(
                    "SELECT round(sum(receita),2) FROM gold.mart_produto_performance"
                ).fetchone()[0]
            ),
            "cnpj_invalidos": con.execute(
                "SELECT count(*) FROM silver.clientes WHERE length(cnpj)<>14"
            ).fetchone()[0],
        }
    checks = [
        (
            abs(values["receita_silver"] - values["receita_gold"]) <= 0.01,
            "Receita do silver e do gold não reconciliam",
        ),
        (values["cnpj_duplicados"] == 0, "CNPJ duplicado detectado"),
        (values["datas_nulas"] == 0, "Data de pedido nula detectada"),
        (values["receita_negativa_invalida"] == 0, "Receita negativa sem devolução"),
        (140_000 <= values["linhas_fato"] <= 250_000, "Volume da fato fora da faixa"),
        (values["pedidos_orfaos"] == 0, "Pedido órfão detectado"),
        (values["clientes_orfaos"] == 0, "Cliente órfão detectado"),
        (abs(values["receita_mart"] - values["receita_gold"]) <= 0.01, "Mart não reconcilia"),
        (values["cnpj_invalidos"] == 0, "CNPJ sem 14 dígitos detectado"),
    ]
    failures = [message for passed, message in checks if not passed]
    if failures:
        raise AssertionError("; ".join(failures))
    return values
