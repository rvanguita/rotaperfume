from __future__ import annotations

from datetime import UTC, datetime

import numpy as np
import pandas as pd
from sklearn.linear_model import LinearRegression

from .config import REFERENCE_DATE
from .database import connection

FORECAST_HORIZON = 3
MINIMUM_HISTORY = 18
MINIMUM_TRAIN = 12

MODEL_NAMES = {
    "naive": "Último valor",
    "moving_average_3m": "Média móvel de três meses",
    "drift": "Drift",
    "linear_trend": "Tendência linear",
    "fourier_trend": "Tendência com termos de Fourier anuais",
    "seasonal_naive_12m": "Ingênuo sazonal (12 meses)",
}

FORECAST_COLUMNS = {
    "mes": "Primeiro dia do mês previsto.",
    "horizonte": "Número de meses após o último mês observado.",
    "previsao": "Previsão pontual da receita líquida.",
    "limite_inferior_80": "Limite inferior do intervalo empírico de previsão de 80%.",
    "limite_superior_80": "Limite superior do intervalo empírico de previsão de 80%.",
    "limite_inferior_95": "Limite inferior do intervalo empírico de previsão de 95%.",
    "limite_superior_95": "Limite superior do intervalo empírico de previsão de 95%.",
    "modelo": "Identificador estável do modelo de previsão selecionado.",
    "_referencia": "Data de referência de negócio usada para produzir a previsão.",
    "_gerado_em": "Timestamp UTC de quando a previsão foi gerada.",
}

BACKTEST_COLUMNS = {
    "modelo": "Identificador estável do modelo candidato.",
    "data_corte": "Último mês visível ao modelo para esta previsão de backtest.",
    "mes_previsto": "Mês histórico previsto sem usar observações futuras.",
    "horizonte": "Horizonte de previsão em meses.",
    "realizado": "Receita líquida observada para o mês previsto.",
    "previsto": "Previsão de receita fora da amostra.",
    "erro": "Receita observada menos a receita prevista.",
    "erro_absoluto": "Erro absoluto de previsão.",
    "erro_percentual_absoluto": "Erro absoluto dividido pela receita observada.",
    "_referencia": "Data de referência de negócio usada para a análise.",
    "_gerado_em": "Timestamp UTC de quando o backtest foi gerado.",
}

METRIC_COLUMNS = {
    "modelo": "Stable identifier of the candidate model.",
    "nome_modelo": "Nome legível do modelo.",
    "observacoes_backtest": "Número de previsões de origem móvel avaliadas.",
    "mae": "Erro absoluto médio em unidades monetárias.",
    "rmse": "Raiz do erro quadrático médio em unidades monetárias.",
    "mape": "Erro percentual absoluto médio, em porcentagem.",
    "wape": "Erro percentual absoluto ponderado, em porcentagem.",
    "vies_percentual": "Viés agregado de previsão com sinal, em porcentagem.",
    "selecionado": "Indica o modelo com o menor WAPE.",
    "_referencia": "Data de referência de negócio usada para a análise.",
    "_gerado_em": "Timestamp UTC de quando a comparação de modelos foi gerada.",
}


def _load_history() -> pd.DataFrame:
    with connection(read_only=True) as con:
        history = con.execute("""
            SELECT make_date(ano, mes, 1) AS mes, receita::DOUBLE AS receita
            FROM gold.receita_mensal
            ORDER BY ano, mes
        """).fetchdf()
    history["mes"] = pd.to_datetime(history["mes"])
    return history


def _validate_history(history: pd.DataFrame) -> None:
    if len(history) < MINIMUM_HISTORY:
        raise AssertionError(
            f"A previsão de faturamento exige ao menos {MINIMUM_HISTORY} observações mensais"
        )
    if history[["mes", "receita"]].isna().any().any():
        raise AssertionError("O histórico da previsão de faturamento contém valores nulos")
    if history["mes"].duplicated().any():
        raise AssertionError("O histórico da previsão de faturamento contém meses duplicados")
    expected = pd.date_range(history["mes"].min(), history["mes"].max(), freq="MS")
    observed_periods = history["mes"].dt.to_period("M").tolist()
    expected_periods = expected.to_period("M").tolist()
    if observed_periods != expected_periods:
        raise AssertionError(
            "O histórico da previsão de faturamento deve ser uma série mensal contígua"
        )
    if (history["receita"] <= 0).any():
        raise AssertionError(
            "O histórico da previsão de faturamento deve ter receita mensal positiva"
        )


def _forecast(model: str, train: np.ndarray, horizon: int) -> np.ndarray:
    size = len(train)
    steps = np.arange(1, horizon + 1)
    future = np.arange(size, size + horizon)
    if model == "naive":
        return np.repeat(train[-1], horizon)
    if model == "moving_average_3m":
        return np.repeat(train[-3:].mean(), horizon)
    if model == "drift":
        return train[-1] + steps * (train[-1] - train[0]) / (size - 1)
    if model == "linear_trend":
        fitted = LinearRegression().fit(np.arange(size).reshape(-1, 1), train)
        return fitted.predict(future.reshape(-1, 1))
    if model == "fourier_trend":
        observed = np.arange(size)
        design = np.column_stack(
            [observed, np.sin(2 * np.pi * observed / 12), np.cos(2 * np.pi * observed / 12)]
        )
        future_design = np.column_stack(
            [future, np.sin(2 * np.pi * future / 12), np.cos(2 * np.pi * future / 12)]
        )
        return LinearRegression().fit(design, train).predict(future_design)
    if model == "seasonal_naive_12m":
        return np.array([train[size - 12 + step] for step in range(horizon)])
    raise ValueError(f"Modelo de previsão desconhecido: {model}")


def _backtest(history: pd.DataFrame, generated_at: datetime) -> pd.DataFrame:
    values = history["receita"].to_numpy(dtype=float)
    rows: list[dict] = []
    for origin in range(MINIMUM_TRAIN, len(history)):
        horizon = min(FORECAST_HORIZON, len(history) - origin)
        train = values[:origin]
        for model in MODEL_NAMES:
            predictions = _forecast(model, train, horizon)
            for step, prediction in enumerate(predictions, start=1):
                actual = float(values[origin + step - 1])
                error = actual - float(prediction)
                rows.append(
                    {
                        "modelo": model,
                        "data_corte": history.iloc[origin - 1]["mes"].date(),
                        "mes_previsto": history.iloc[origin + step - 1]["mes"].date(),
                        "horizonte": step,
                        "realizado": actual,
                        "previsto": float(prediction),
                        "erro": error,
                        "erro_absoluto": abs(error),
                        "erro_percentual_absoluto": abs(error) / actual,
                        "_referencia": pd.Timestamp(REFERENCE_DATE).date(),
                        "_gerado_em": generated_at,
                    }
                )
    return pd.DataFrame(rows)


def _model_metrics(backtest: pd.DataFrame, generated_at: datetime) -> pd.DataFrame:
    rows = []
    for model, frame in backtest.groupby("modelo", sort=False):
        actual = frame["realizado"].to_numpy(dtype=float)
        predicted = frame["previsto"].to_numpy(dtype=float)
        error = actual - predicted
        rows.append(
            {
                "modelo": model,
                "nome_modelo": MODEL_NAMES[model],
                "observacoes_backtest": len(frame),
                "mae": float(np.mean(np.abs(error))),
                "rmse": float(np.sqrt(np.mean(np.square(error)))),
                "mape": float(np.mean(np.abs(error / actual)) * 100),
                "wape": float(np.sum(np.abs(error)) / np.sum(np.abs(actual)) * 100),
                "vies_percentual": float(np.sum(predicted - actual) / np.sum(actual) * 100),
                "selecionado": False,
                "_referencia": pd.Timestamp(REFERENCE_DATE).date(),
                "_gerado_em": generated_at,
            }
        )
    metrics = pd.DataFrame(rows).sort_values(["wape", "rmse", "modelo"]).reset_index(drop=True)
    metrics.loc[0, "selecionado"] = True
    return metrics


def _future_forecast(
    history: pd.DataFrame,
    backtest: pd.DataFrame,
    selected_model: str,
    generated_at: datetime,
) -> pd.DataFrame:
    values = history["receita"].to_numpy(dtype=float)
    predictions = _forecast(selected_model, values, FORECAST_HORIZON)
    horizon_one_errors = backtest.loc[
        (backtest["modelo"] == selected_model) & (backtest["horizonte"] == 1),
        "erro_absoluto",
    ].to_numpy(dtype=float)
    width_80, width_95 = np.quantile(horizon_one_errors, [0.80, 0.95], method="linear")
    last_month = history["mes"].max()
    rows = []
    for step, prediction in enumerate(predictions, start=1):
        point = max(0.0, float(prediction))
        rows.append(
            {
                "mes": (last_month + pd.offsets.MonthBegin(step)).date(),
                "horizonte": step,
                "previsao": point,
                "limite_inferior_80": max(0.0, point - float(width_80)),
                "limite_superior_80": point + float(width_80),
                "limite_inferior_95": max(0.0, point - float(width_95)),
                "limite_superior_95": point + float(width_95),
                "modelo": selected_model,
                "_referencia": pd.Timestamp(REFERENCE_DATE).date(),
                "_gerado_em": generated_at,
            }
        )
    return pd.DataFrame(rows)


def _materialize(
    con,
    table: str,
    frame: pd.DataFrame,
    description: str,
    columns: dict[str, str],
) -> None:
    source_name = f"{table}_df"
    con.register(source_name, frame)
    con.execute(f"CREATE OR REPLACE TABLE gold.{table} AS SELECT * FROM {source_name}")
    escaped_description = description.replace("'", "''")
    con.execute(f"COMMENT ON TABLE gold.{table} IS '{escaped_description}'")
    for column, detail in columns.items():
        escaped_detail = detail.replace("'", "''")
        con.execute(f"COMMENT ON COLUMN gold.{table}.{column} IS '{escaped_detail}'")
    con.unregister(source_name)


def build_revenue_forecast() -> dict[str, float | int | str]:
    history = _load_history()
    _validate_history(history)
    generated_at = datetime.now(UTC)
    backtest = _backtest(history, generated_at)
    metrics = _model_metrics(backtest, generated_at)
    selected_model = str(metrics.loc[metrics["selecionado"], "modelo"].iloc[0])
    forecast = _future_forecast(history, backtest, selected_model, generated_at)
    with connection() as con:
        _materialize(
            con,
            "forecast_faturamento_backtest",
            backtest,
            "Previsões de faturamento de origem móvel usadas para avaliar os modelos.",
            BACKTEST_COLUMNS,
        )
        _materialize(
            con,
            "forecast_faturamento_modelos",
            metrics,
            "Métricas de erro comparáveis para cada modelo candidato de previsão de faturamento.",
            METRIC_COLUMNS,
        )
        _materialize(
            con,
            "forecast_faturamento_3m",
            forecast,
            "Previsão de receita líquida de três meses com intervalos empíricos de previsão.",
            FORECAST_COLUMNS,
        )
    selected = metrics.loc[metrics["selecionado"]].iloc[0]
    return {
        "modelo": selected_model,
        "meses": len(forecast),
        "previsao_total": float(forecast["previsao"].sum()),
        "wape": float(selected["wape"]),
        "mape": float(selected["mape"]),
    }
