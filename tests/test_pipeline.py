from __future__ import annotations

from rota_perfume.assistant import _validate_sql, ask, deterministic_id, load_profiles
from rota_perfume.database import connection
from rota_perfume.metadata import audit_metadata
from rota_perfume.queue import ensure_return_table
from rota_perfume.transforms import quality_tests
from rota_perfume.writeback import ReturnPayload, register_return


def test_core_numbers_and_quality_contracts():
    values = quality_tests()
    assert values["linhas_fato"] == 191_080
    assert values["receita_gold"] == 102_303_828.05
    with connection(read_only=True) as con:
        assert con.execute("SELECT count(*) FROM silver.clientes").fetchone()[0] == 3_000
        assert (
            con.execute("SELECT count(*) FROM silver.itens_pedido WHERE devolucao").fetchone()[0]
            == 2_327
        )
        assert (
            con.execute(
                "SELECT count(*) FROM silver.itens_pedido WHERE sku_descontinuado"
            ).fetchone()[0]
            == 76
        )
        assert (
            con.execute("SELECT count(*) FROM silver.pedidos WHERE cancelado").fetchone()[0] == 957
        )
        assert (
            con.execute(
                "SELECT count(*) FROM silver.carteira WHERE orfao_vendedor_desligado"
            ).fetchone()[0]
            == 441
        )
        assert con.execute("SELECT count(*) FROM gold.features_treino").fetchone()[0] == 2_815
        assert (
            con.execute("SELECT sum(comprou_em_7d) FROM gold.features_treino").fetchone()[0] == 285
        )
        assert con.execute("SELECT count(*) FROM gold.fila_semanal").fetchone()[0] == 200
        assert (
            con.execute("SELECT count(DISTINCT vendedor) FROM gold.fila_semanal").fetchone()[0]
            == 35
        )


def test_metadata_is_complete():
    assert audit_metadata()["colunas_sem_comment"] == 0


def test_repurchase_curve_uses_a_fixed_complete_window():
    with connection(read_only=True) as con:
        curve = con.execute("""
            SELECT dias, sum(clientes_elegiveis) AS elegiveis,
                   sum(clientes_recompraram) AS recompraram
            FROM gold.curva_recompra GROUP BY dias ORDER BY dias
        """).fetchdf()
        assert curve["dias"].tolist() == [7, 14, 30, 45, 60, 90, 120, 180]
        assert curve["elegiveis"].nunique() == 1
        assert int(curve["elegiveis"].iloc[0]) > 0
        assert curve["recompraram"].is_monotonic_increasing
        assert (curve["recompraram"] <= curve["elegiveis"]).all()
        assert (
            con.execute("""
                SELECT count(*) FROM gold.jornada_recompra
                WHERE janela_completa_180d AND segunda_compra IS NOT NULL
                  AND segunda_compra <= primeira_compra
            """).fetchone()[0]
            == 0
        )


def test_monthly_repurchase_recurrence_is_cohort_safe():
    with connection(read_only=True) as con:
        invalid = con.execute("""
            SELECT count(*) FROM gold.curva_recorrencia_recompra
            WHERE meses_desde_primeira_compra NOT BETWEEN 0 AND 12
               OR clientes_ativos > clientes_coorte
               OR taxa_recorrencia NOT BETWEEN 0 AND 1
               OR coorte_mes + meses_desde_primeira_compra * INTERVAL 1 MONTH
                    > DATE '2026-08-01'
        """).fetchone()[0]
        assert invalid == 0
        assert (
            con.execute("""
                SELECT count(*) FROM gold.curva_recorrencia_recompra
                WHERE meses_desde_primeira_compra=0
                  AND (clientes_ativos<>clientes_coorte OR taxa_recorrencia<>1)
            """).fetchone()[0]
            == 0
        )


def test_curated_assistant_is_transparent_and_deterministic():
    question = "Quanto vale a fila desta semana?"
    answer = ask(question, "direcao")
    assert answer.sql and "score*ticket_medio" in answer.sql
    assert answer.mode == "SQL curado"
    assert answer.question_id == deterministic_id(question)
    assert not answer.data.empty


def test_assistant_rejects_mutation_and_out_of_scope_source():
    sources = load_profiles()["direcao"]["sources"]
    for sql in ("DELETE FROM gold.fila_semanal", "SELECT * FROM bronze.clientes"):
        try:
            _validate_sql(sql, sources)
        except ValueError:
            pass
        else:
            raise AssertionError(f"Unsafe SQL was accepted: {sql}")


def test_writeback_validates_and_persists():
    with connection(read_only=True) as con:
        cliente_id, vendedor, referencia = con.execute("""
            SELECT cliente_id, vendedor, _referencia FROM gold.fila_semanal LIMIT 1
        """).fetchone()
    payload = ReturnPayload(
        cliente_id=cliente_id,
        vendedor=vendedor,
        status="vendeu",
        comentario="pytest",
        referencia=referencia,
    )
    register_return(payload, "pytest@local.test")
    ensure_return_table()
    with connection() as con:
        assert (
            con.execute(
                "SELECT count(*) FROM gold.retorno_ligacao WHERE registrado_por='pytest@local.test'"
            ).fetchone()[0]
            == 1
        )
        con.execute("DELETE FROM gold.retorno_ligacao WHERE registrado_por='pytest@local.test'")


def test_writeback_rejects_invalid_status():
    try:
        ReturnPayload(
            cliente_id=1,
            vendedor="Test",
            status="talvez",
            comentario="invalid",
            referencia="2026-08-31",
        )
    except ValueError:
        pass
    else:
        raise AssertionError("A status outside the contract was accepted")
