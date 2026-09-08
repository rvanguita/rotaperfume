from __future__ import annotations

import sys
from datetime import UTC, datetime, timedelta

import pytest

from rota_perfume import cli
from rota_perfume.assistant import _validate_sql, load_profiles
from rota_perfume.database import connection
from rota_perfume.queue import ensure_return_table
from rota_perfume.writeback import ReturnPayload, register_return


@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM gold.fila_semanal",
        "SELECT * FROM bronze.clientes",
        "SELECT * FROM read_csv('/etc/passwd')",
        "SELECT * FROM read_parquet('https://example.test/file.parquet')",
        "SELECT * FROM gold.fila_semanal; DROP TABLE gold.fila_semanal",
        "COPY gold.fila_semanal TO '/tmp/fila.csv'",
    ],
)
def test_assistant_blocks_mutation_external_io_and_unapproved_sources(sql: str):
    with pytest.raises(ValueError):
        _validate_sql(sql, load_profiles()["direcao"]["sources"])


def test_assistant_accepts_a_cte_over_an_allowed_source():
    sql = """
        WITH fila AS (SELECT cliente_id, score FROM gold.fila_semanal)
        SELECT cliente_id, score FROM fila ORDER BY score DESC LIMIT 10
    """
    assert _validate_sql(sql, load_profiles()["direcao"]["sources"]).startswith("WITH fila")


def test_writeback_rejects_unknown_client_wrong_seller_and_invalid_email():
    with connection(read_only=True) as con:
        cliente_id, vendedor, referencia = con.execute("""
            SELECT cliente_id, vendedor, _referencia FROM gold.fila_semanal LIMIT 1
        """).fetchone()
    valid = ReturnPayload(
        cliente_id=cliente_id,
        vendedor=vendedor,
        status="nao_atendeu",
        comentario="contract test",
        referencia=referencia,
    )
    for payload, email in (
        (valid.model_copy(update={"cliente_id": 999_999}), "pytest@local.test"),
        (valid.model_copy(update={"vendedor": "Incorrect representative"}), "pytest@local.test"),
        (valid, "email-invalido"),
    ):
        with pytest.raises(ValueError):
            register_return(payload, email)


@pytest.mark.parametrize(
    "changes",
    [
        {"cliente_id": 0},
        {"vendedor": "   "},
        {"status": "status_inexistente"},
        {"comentario": "x" * 501},
    ],
)
def test_writeback_revalidates_programmatically_modified_payloads(changes: dict):
    with connection(read_only=True) as con:
        cliente_id, vendedor, referencia = con.execute("""
            SELECT cliente_id, vendedor, _referencia FROM gold.fila_semanal LIMIT 1
        """).fetchone()
    valid = ReturnPayload(
        cliente_id=cliente_id,
        vendedor=vendedor,
        status="nao_atendeu",
        comentario="teste",
        referencia=referencia,
    )
    with pytest.raises(ValueError):
        register_return(valid.model_copy(update=changes), "pytest@local.test")


def test_writeback_survives_idempotent_table_setup():
    marker = "pytest-safety@local.test"
    with connection(read_only=True) as con:
        cliente_id, vendedor, referencia = con.execute("""
            SELECT cliente_id, vendedor, _referencia FROM gold.fila_semanal LIMIT 1
        """).fetchone()
    try:
        register_return(
            ReturnPayload(
                cliente_id=cliente_id,
                vendedor=vendedor,
                status="vai_pensar",
                comentario="persist after IF NOT EXISTS",
                referencia=referencia,
            ),
            marker,
        )
        ensure_return_table()
        with connection(read_only=True) as con:
            assert (
                con.execute(
                    "SELECT count(*) FROM gold.retorno_ligacao WHERE registrado_por=?", [marker]
                ).fetchone()[0]
                == 1
            )
    finally:
        with connection() as con:
            con.execute("DELETE FROM gold.retorno_ligacao WHERE registrado_por=?", [marker])


def test_outcome_from_an_old_queue_does_not_mark_current_assignment_complete():
    marker = "pytest-old-queue@local.test"
    with connection(read_only=True) as con:
        cliente_id, vendedor, referencia = con.execute("""
            SELECT f.cliente_id, f.vendedor, f._referencia
            FROM gold.fila_semanal f
            WHERE NOT EXISTS (
              SELECT 1 FROM gold.retorno_ligacao r
              WHERE r.cliente_id=f.cliente_id AND r.vendedor=f.vendedor
                AND r._referencia=f._referencia
            )
            LIMIT 1
        """).fetchone()
    try:
        with connection() as con:
            con.execute(
                """
                INSERT INTO gold.retorno_ligacao
                (cliente_id, vendedor, status, comentario, registrado_em,
                 registrado_por, _referencia)
                VALUES (?, ?, 'vendeu', 'old queue', ?, ?, ?)
                """,
                [cliente_id, vendedor, datetime.now(UTC), marker, referencia - timedelta(days=7)],
            )
        with connection(read_only=True) as con:
            current_status = con.execute(
                """
                SELECT status FROM gold.fila_semanal_status
                WHERE cliente_id=? AND vendedor=? AND _referencia=?
                """,
                [cliente_id, vendedor, referencia],
            ).fetchone()[0]
        assert current_status is None
    finally:
        with connection() as con:
            con.execute("DELETE FROM gold.retorno_ligacao WHERE registrado_por=?", [marker])


def test_reset_is_dry_run_by_default(monkeypatch, tmp_path, capsys):
    target = tmp_path / "var"
    target.mkdir()
    artifact = target / "artifact.db"
    artifact.write_text("preserve", encoding="utf-8")
    monkeypatch.setattr(cli, "VAR_DIR", target)
    monkeypatch.setattr(sys, "argv", ["rota", "reset"])
    cli.main()
    assert artifact.read_text(encoding="utf-8") == "preserve"
    assert "Apenas simulação" in capsys.readouterr().out


def test_reset_with_confirmation_only_removes_the_configured_target(monkeypatch, tmp_path, capsys):
    target = tmp_path / "var"
    target.mkdir()
    (target / "artifact.db").write_text("remove", encoding="utf-8")
    neighbor = tmp_path / "source.csv"
    neighbor.write_text("preserve", encoding="utf-8")
    monkeypatch.setattr(cli, "VAR_DIR", target)
    monkeypatch.setattr(sys, "argv", ["rota", "reset", "--confirm"])
    cli.main()
    assert not target.exists()
    assert neighbor.read_text(encoding="utf-8") == "preserve"
    assert "dados de origem e o código foram preservados" in capsys.readouterr().out
