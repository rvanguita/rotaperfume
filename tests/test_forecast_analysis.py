from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from rota_perfume.database import connection
from rota_perfume.forecast import MODEL_NAMES as BASELINE_MODEL_NAMES
from rota_perfume.forecast_analysis import (
    CALIBRATION_LEVELS,
    MODEL_NAMES,
    REPORT_JSON_PATH,
    bootstrap_total,
    build_forecast_analysis,
    calibration_table,
    diebold_mariano_table,
    load_revenue_history,
)
from rota_perfume.metadata import audit_metadata

ADVANCED_TABLES = (
    "forecast_faturamento_avancado_3m",
    "forecast_faturamento_avancado_modelos",
    "forecast_faturamento_avancado_modelos_horizonte",
    "forecast_faturamento_avancado_backtest",
    "forecast_faturamento_avancado_decomposicao",
    "forecast_faturamento_avancado_cenarios",
    "forecast_faturamento_avancado_dm",
    "forecast_faturamento_avancado_calibragem",
)


@pytest.fixture(scope="module")
def analysis() -> dict:
    return build_forecast_analysis(write_report=False, write_tables=True)


@pytest.fixture(scope="module")
def selected_model(analysis: dict) -> str:
    leaderboard = analysis["leaderboard"]
    return str(leaderboard.loc[leaderboard["selecionado"], "modelo"].iloc[0])


def test_history_contract():
    history = load_revenue_history()
    assert len(history) == 24
    assert not history[["mes", "receita"]].isna().any().any()
    expected = pd.date_range(history["mes"].min(), history["mes"].max(), freq="MS")
    assert list(history["mes"]) == list(expected)


def test_backtest_shape_and_no_leakage(analysis: dict):
    backtest = analysis["backtest"]
    assert set(backtest["modelo"]) == set(MODEL_NAMES)
    per_model = backtest.groupby("modelo").size()
    assert set(per_model) == {33}
    horizon_counts = backtest["horizonte"].value_counts().to_dict()
    assert horizon_counts == {
        1: 12 * len(MODEL_NAMES),
        2: 11 * len(MODEL_NAMES),
        3: 10 * len(MODEL_NAMES),
    }
    leaked = backtest[
        (pd.to_datetime(backtest["mes_previsto"]) <= pd.to_datetime(backtest["data_corte"]))
        | (~backtest["horizonte"].between(1, 3))
        | backtest["realizado"].isna()
        | backtest["previsto"].isna()
    ]
    assert leaked.empty


def test_backtest_tables_have_no_temporal_leakage(analysis: dict):
    with connection(read_only=True) as con:
        invalid = con.execute("""
            SELECT count(*) FROM gold.forecast_faturamento_avancado_backtest
            WHERE mes_previsto <= data_corte OR horizonte NOT BETWEEN 1 AND 3
               OR realizado IS NULL OR previsto IS NULL
        """).fetchone()[0]
    assert invalid == 0


def test_shared_baselines_reconcile_with_production_forecast(analysis: dict):
    with connection(read_only=True) as con:
        base = con.execute("""
            SELECT modelo, data_corte, mes_previsto, horizonte, previsto
            FROM gold.forecast_faturamento_backtest
        """).fetchdf()
    if base.empty:
        pytest.skip("backtest da previsão de produção não materializado")
    advanced = analysis["backtest"].copy()
    keys = ["modelo", "data_corte", "mes_previsto", "horizonte"]
    for frame in (base, advanced):
        for column in ("data_corte", "mes_previsto"):
            frame[column] = pd.to_datetime(frame[column])
    merged = base.merge(advanced, on=keys, suffixes=("_base", "_adv"))
    shared = merged[merged["modelo"].isin(BASELINE_MODEL_NAMES)]
    assert len(shared) == len(BASELINE_MODEL_NAMES) * 33
    assert np.allclose(shared["previsto_base"], shared["previsto_adv"], atol=1e-6)


def test_leaderboard_selection_and_guardrails(analysis: dict):
    leaderboard = analysis["leaderboard"]
    assert leaderboard["selecionado"].sum() == 1
    selected = leaderboard[leaderboard["selecionado"]].iloc[0]
    passes_guardrails = bool(
        selected["mase"] <= 1.0
        and abs(selected["vies_pct"]) <= 12.0
        and selected["cobertura_80_pct"] >= 50.0
    )
    assert passes_guardrails or selected["modelo"] in {"ensemble_median", "seasonal_naive_12m"}
    for column in ("mae", "rmse", "mape", "smape", "wape"):
        assert (leaderboard[column] >= 0).all()
    assert leaderboard["cobertura_80_pct"].between(0, 100).all()
    assert leaderboard["cobertura_95_pct"].between(0, 100).all()


def test_forecast_interval_nesting_and_months(analysis: dict):
    forecast = analysis["forecast"].sort_values("mes")
    assert [str(m) for m in forecast["mes"]] == ["2026-09-01", "2026-10-01", "2026-11-01"]
    assert list(forecast["horizonte"]) == [1, 2, 3]
    for _, row in forecast.iterrows():
        assert (
            0
            <= row["limite_inferior_95"]
            <= row["limite_inferior_80"]
            <= row["previsao"]
            <= row["limite_superior_80"]
            <= row["limite_superior_95"]
        )


def test_forecast_prior_year_and_yoy_consistency(analysis: dict):
    forecast = analysis["forecast"]
    with connection(read_only=True) as con:
        monthly = con.execute("""
            SELECT make_date(ano, mes, 1) AS mes, receita FROM gold.receita_mensal
        """).fetchdf()
    lookup = {
        pd.Timestamp(m).to_period("M"): float(v) for m, v in zip(monthly["mes"], monthly["receita"])
    }
    for _, row in forecast.iterrows():
        prior_key = (pd.Timestamp(row["mes"]) - pd.offsets.DateOffset(years=1)).to_period("M")
        assert row["ano_anterior"] == pytest.approx(lookup[prior_key])
        expected_yoy = (row["previsao"] / row["ano_anterior"] - 1.0) * 100
        assert row["variacao_anual_pct"] == pytest.approx(expected_yoy, rel=1e-6)


def test_total_reconciles_across_outputs(analysis: dict):
    forecast_total = float(analysis["forecast"]["previsao"].sum())
    assert analysis["resumo"]["previsao_total"] == pytest.approx(forecast_total)
    assert f"R$ {forecast_total:,.2f}" in analysis["relatorio_md"]


def test_scenarios_are_ordered_and_blended_is_the_mean(analysis: dict):
    scenarios = analysis["scenarios"]
    wide = scenarios.pivot_table(index=["metodo", "mes"], columns="cenario", values="valor")
    assert (wide["pessimista"] <= wide["base"] + 1e-6).all()
    assert (wide["base"] <= wide["otimista"] + 1e-6).all()
    band = scenarios[scenarios["metodo"] == "banda_estatistica"].set_index(["cenario", "mes"])[
        "valor"
    ]
    growth = scenarios[scenarios["metodo"] == "premissa_de_crescimento"].set_index(
        ["cenario", "mes"]
    )["valor"]
    blended = scenarios[scenarios["metodo"] == "combinado"].set_index(["cenario", "mes"])["valor"]
    assert np.allclose(
        blended.sort_index(), 0.5 * (band.sort_index() + growth.sort_index()), atol=1e-6
    )


def test_decomposition_identities(analysis: dict):
    decomposition = analysis["eda"]["decomposition"]
    reconstructed = (
        decomposition["tendencia"] + decomposition["sazonal_aditivo"] + decomposition["residuo"]
    )
    assert np.allclose(decomposition["observado"], reconstructed, atol=1e-3)
    additive_factors = decomposition.groupby("mes_calendario")["sazonal_aditivo"].first()
    multiplicative_factors = decomposition.groupby("mes_calendario")[
        "sazonal_multiplicativo"
    ].first()
    assert additive_factors.sum() == pytest.approx(0.0, abs=1e-3)
    assert multiplicative_factors.mean() == pytest.approx(1.0, abs=1e-6)


def test_metadata_audit_passes_with_advanced_tables(analysis: dict):
    with connection(read_only=True) as con:
        present = {
            row[0]
            for row in con.execute("""
                SELECT table_name FROM duckdb_tables() WHERE schema_name='gold'
            """).fetchall()
        }
    assert set(ADVANCED_TABLES) <= present
    result = audit_metadata()
    assert result["colunas_sem_comment"] == 0
    assert result["objetos_sem_comment"] == 0


def test_analysis_is_deterministic(analysis: dict, selected_model: str):
    again = build_forecast_analysis(write_report=False, write_tables=False)
    first = analysis["forecast"].sort_values("mes")["previsao"].to_numpy()
    second = again["forecast"].sort_values("mes")["previsao"].to_numpy()
    assert np.allclose(first, second, atol=1e-9)
    boot_first = bootstrap_total(analysis["forecast"], analysis["backtest"], selected_model)
    boot_second = bootstrap_total(again["forecast"], again["backtest"], selected_model)
    assert np.allclose(boot_first["total_3m"], boot_second["total_3m"], atol=1e-6)
    for key in ("dm", "calibration"):
        numeric = analysis[key].select_dtypes("number").to_numpy()
        assert np.allclose(numeric, again[key].select_dtypes("number").to_numpy(), atol=1e-9)


def test_report_contains_the_expected_sections(analysis: dict):
    report = analysis["relatorio_md"]
    for heading in (
        "Receita mensal histórica",
        "Ranking de modelos (geral)",
        "Comparação de modelos (Diebold",
        "Previsão de três meses",
        "Calibração dos intervalos de previsão",
        "Tabela de cenários",
        "Limitações",
    ):
        assert heading in report


def test_exogenous_model_is_a_scored_backtest_candidate(analysis: dict):
    backtest = analysis["backtest"]
    exog = backtest[backtest["modelo"] == "exog_calendar_pipeline"]
    assert "exog_calendar_pipeline" in MODEL_NAMES
    assert len(exog) == 33
    assert np.isfinite(exog["previsto"].to_numpy(dtype=float)).all()
    assert (exog["previsto"] >= 0).all()
    leaked = exog[pd.to_datetime(exog["mes_previsto"]) <= pd.to_datetime(exog["data_corte"])]
    assert leaked.empty
    leaderboard = analysis["leaderboard"]
    assert (leaderboard["modelo"] == "exog_calendar_pipeline").sum() == 1


def test_diebold_mariano_table_shape_and_signs(analysis: dict, selected_model: str):
    dm = analysis["dm"]
    assert len(dm) == len(MODEL_NAMES) - 1
    assert selected_model not in set(dm["modelo"])
    assert (dm["n_pares"] == 33).all()
    assert dm["p_valor"].between(0.0, 1.0).all()
    for _, row in dm.iterrows():
        if row["diferenca_perda_media"] < 0:
            assert row["dm_estatistica"] <= 0
        elif row["diferenca_perda_media"] > 0:
            assert row["dm_estatistica"] >= 0


def test_diebold_mariano_recomputes_from_backtest(analysis: dict, selected_model: str):
    recomputed = diebold_mariano_table(
        analysis["backtest"], selected_model, analysis["generated_at"]
    )
    assert np.allclose(
        recomputed.sort_values("modelo")["dm_estatistica"].to_numpy(),
        analysis["dm"].sort_values("modelo")["dm_estatistica"].to_numpy(),
        atol=1e-9,
    )


def test_calibration_table_is_monotone_and_bounded(analysis: dict, selected_model: str):
    calibration = analysis["calibration"].sort_values("nivel_nominal").reset_index(drop=True)
    assert list(calibration["nivel_nominal"]) == list(CALIBRATION_LEVELS)
    assert calibration["cobertura_empirica"].between(0.0, 100.0).all()
    assert (calibration["largura_relativa_media"].diff().dropna() >= -1e-9).all()
    assert (calibration["observacoes"] == 33).all()
    recomputed = calibration_table(analysis["backtest"], selected_model, analysis["generated_at"])
    assert np.allclose(
        recomputed["cobertura_empirica"].to_numpy(),
        analysis["calibration"]["cobertura_empirica"].to_numpy(),
        atol=1e-9,
    )


def test_json_payload_reconciles_and_round_trips(analysis: dict):
    payload = analysis["payload"]
    # O payload precisa ser serializável em JSON exatamente como docs/forecast-analysis.json é gravado.
    payload = json.loads(json.dumps(payload, ensure_ascii=False))
    assert payload["referencia"] == "2026-08-31"
    assert payload["resumo"]["previsao_total"] == pytest.approx(
        float(analysis["forecast"]["previsao"].sum())
    )
    assert len(payload["historia"]) == 24
    assert len(payload["forecast"]) == 3
    assert len(payload["diebold_mariano"]) == len(MODEL_NAMES) - 1
    assert len(payload["calibragem"]) == len(CALIBRATION_LEVELS)
    assert len(payload["backtest_selecionado"]) == 33
    assert REPORT_JSON_PATH.name == "forecast-analysis.json"
