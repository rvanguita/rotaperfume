from __future__ import annotations

import pandas as pd
import pytest

from rota_perfume.assistant import ask
from rota_perfume.database import connection
from rota_perfume.forecast import MODEL_NAMES, _validate_history


def _history(months: int = 19) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "mes": pd.date_range("2025-01-01", periods=months, freq="MS"),
            "receita": [1_000_000.0 + index * 10_000 for index in range(months)],
        }
    )


@pytest.mark.parametrize("problem", ["short", "missing", "duplicate", "null", "non_positive"])
def test_forecast_history_contract_rejects_invalid_series(problem: str):
    history = _history()
    if problem == "short":
        history = history.head(17)
    elif problem == "missing":
        history = history.drop(index=5).reset_index(drop=True)
    elif problem == "duplicate":
        history.loc[len(history)] = history.iloc[-1]
    elif problem == "null":
        history.loc[5, "receita"] = None
    else:
        history.loc[5, "receita"] = 0
    with pytest.raises(AssertionError):
        _validate_history(history)


def test_forecast_backtest_is_comparable_and_has_no_temporal_leakage():
    with connection(read_only=True) as con:
        counts = con.execute("""
            SELECT modelo, count(*) AS predictions
            FROM gold.forecast_faturamento_backtest
            GROUP BY modelo ORDER BY modelo
        """).fetchall()
        invalid = con.execute("""
            SELECT count(*) FROM gold.forecast_faturamento_backtest
            WHERE mes_previsto <= data_corte OR horizonte NOT BETWEEN 1 AND 3
               OR realizado IS NULL OR previsto IS NULL
        """).fetchone()[0]
    assert len(counts) == len(MODEL_NAMES) == 6
    assert {count for _, count in counts} == {33}
    assert invalid == 0


def test_forecast_selects_best_model_and_matches_expected_values():
    with connection(read_only=True) as con:
        selected = con.execute("""
            SELECT modelo, wape, mape, vies_percentual
            FROM gold.forecast_faturamento_modelos WHERE selecionado
        """).fetchone()
        rows = con.execute("""
            SELECT mes, previsao, limite_inferior_80, limite_superior_80,
                   limite_inferior_95, limite_superior_95
            FROM gold.forecast_faturamento_3m ORDER BY mes
        """).fetchall()
    assert selected[0] == "seasonal_naive_12m"
    assert float(selected[1]) == pytest.approx(10.3260713067)
    assert float(selected[2]) == pytest.approx(9.8478105957)
    assert float(selected[3]) == pytest.approx(-6.9572200827)
    assert [str(row[0]) for row in rows] == ["2026-09-01", "2026-10-01", "2026-11-01"]
    assert [float(row[1]) for row in rows] == pytest.approx(
        [4_061_587.27, 7_015_776.84, 5_118_571.17]
    )
    assert sum(float(row[1]) for row in rows) == pytest.approx(16_195_935.28)
    for _, point, lower_80, upper_80, lower_95, upper_95 in rows:
        assert 0 <= lower_95 <= lower_80 <= point <= upper_80 <= upper_95


def test_selected_seasonal_forecast_reconciles_to_prior_year_actuals():
    with connection(read_only=True) as con:
        invalid = con.execute("""
            SELECT count(*)
            FROM gold.forecast_faturamento_3m p
            JOIN gold.receita_mensal h
              ON make_date(h.ano, h.mes, 1)=p.mes - INTERVAL 1 YEAR
            WHERE p.modelo='seasonal_naive_12m'
              AND abs(p.previsao-h.receita) > 0.01
        """).fetchone()[0]
    assert invalid == 0


def test_curated_assistant_exposes_the_revenue_forecast():
    answer = ask("Qual é a previsão de faturamento para três meses?", "direcao")
    assert answer.mode == "SQL curado"
    assert answer.sql and "forecast_faturamento_3m" in answer.sql
    assert len(answer.data) == 3
