"""Análise avançada da previsão de faturamento de três meses.

Este módulo é um aprofundamento aditivo e sob demanda que fica ao lado da
previsão de produção em :mod:`rota_perfume.forecast`. Ele reaproveita o motor
testado daquele módulo (contrato de histórico, forecasters pontuais de baseline,
materializador de tabelas) para que as duas implementações não divirjam em
silêncio, e nunca altera as tabelas ``gold.forecast_faturamento_*`` das quais o
app e o assistente curado dependem.

Ele produz:

* um conjunto de modelos mais amplo e defensável para amostra pequena (baselines
  + adições robustas, um ensemble por mediana e uma regressão exógena
  regularizada de calendário/pipeline), tudo em ``numpy`` / ``pandas`` /
  ``scikit-learn`` puro;
* um backtest de origem móvel com cobertura conformal leave-one-out;
* intervalos de previsão conformais por partição, por horizonte;
* um teste par a par de Diebold-Mariano do modelo selecionado contra cada rival;
* uma curva de calibração dos intervalos (cobertura nominal vs. empírica);
* uma análise exploratória (resumo, crescimento, decomposição clássica,
  ACF/PACF, testes indicativos de estacionariedade);
* visões de cenários e de bootstrap do total de três meses;
* oito tabelas documentadas ``gold.forecast_faturamento_avancado_*``;
* um relatório em Markdown (``docs/forecast-analysis.md``), um acompanhante HTML
  interativo e autocontido (``docs/forecast-analysis.html``) e um payload legível
  por máquina ``docs/forecast-analysis.json`` para renderização posterior.

Rode com ``uv run rota forecast-analysis``, ``make forecast-analysis`` ou
``python -m rota_perfume.forecast_analysis``. Ele **não** faz parte de
``rota pipeline`` / ``make check`` de propósito (isso churnaria
``docs/execution-report.md`` e deixaria o gate lento); uma adesão de uma linha
seria acrescentar ``("forecast_faturamento_avancado", build_forecast_analysis)``
a ``pipeline.TASKS`` logo após ``forecast_faturamento``.

Há apenas 24 observações mensais (dois ciclos sazonais), então cada estimativa
sazonal por mês calendário é a média de dois pontos e Holt-Winters de 12 estados
/ SARIMA sazonal não são identificáveis. A saída é um insumo de planejamento com
incerteza explícita, não uma meta de vendas.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime
from statistics import NormalDist

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from sklearn.linear_model import LinearRegression, Ridge

from .config import PROJECT_ROOT, REFERENCE_DATE
from .database import connection, initialize, query_df
from .forecast import (
    FORECAST_HORIZON,
    MINIMUM_TRAIN,
    _materialize,
    _validate_history,
)
from .forecast import (
    MODEL_NAMES as BASELINE_MODEL_NAMES,
)
from .forecast import (
    _forecast as _baseline_forecast,
)

SEASON_PERIOD = 12
BOOTSTRAP_DRAWS = 5000
BOOTSTRAP_SEED = 42
REPORT_MD_PATH = PROJECT_ROOT / "docs" / "forecast-analysis.md"
REPORT_HTML_PATH = PROJECT_ROOT / "docs" / "forecast-analysis.html"
REPORT_JSON_PATH = PROJECT_ROOT / "docs" / "forecast-analysis.json"

RIDGE_ALPHA = 1.0
CALIBRATION_LEVELS = (50, 60, 70, 80, 90, 95)

MODEL_NAMES: dict[str, str] = {
    **BASELINE_MODEL_NAMES,
    "seasonal_naive_growth": "Ingênuo sazonal com crescimento",
    "decomposition_linear_trend": "Decomposição clássica + tendência linear",
    "holt_damped_deseasonalized": "Holt amortecido sobre a série dessazonalizada",
    "theta": "Método Theta",
    "fourier_trend_k2": "Tendência com dois pares anuais de Fourier",
    "ensemble_median": "Ensemble por mediana (subconjunto robusto)",
    "exog_calendar_pipeline": "Ridge sobre regressores de calendário + pipeline CRM",
}

MODEL_FAMILY: dict[str, str] = {
    "naive": "Ingênuo",
    "moving_average_3m": "Suavização",
    "drift": "Regressão",
    "linear_trend": "Regressão",
    "fourier_trend": "Regressão",
    "seasonal_naive_12m": "Ingênuo",
    "seasonal_naive_growth": "Ingênuo",
    "decomposition_linear_trend": "Decomposição",
    "holt_damped_deseasonalized": "Suavização exponencial",
    "theta": "Theta",
    "fourier_trend_k2": "Regressão",
    "ensemble_median": "Ensemble",
    "exog_calendar_pipeline": "Regressão (exógena)",
}

MODEL_PARAMS: dict[str, int] = {
    "naive": 1,
    "moving_average_3m": 1,
    "drift": 2,
    "linear_trend": 2,
    "fourier_trend": 4,
    "seasonal_naive_12m": 1,
    "seasonal_naive_growth": 2,
    "decomposition_linear_trend": 3,
    "holt_damped_deseasonalized": 4,
    "theta": 3,
    "fourier_trend_k2": 6,
    "ensemble_median": 0,
    "exog_calendar_pipeline": 9,
}

ENSEMBLE_MEMBERS = (
    "seasonal_naive_12m",
    "seasonal_naive_growth",
    "decomposition_linear_trend",
    "theta",
    "fourier_trend",
)

# Valores críticos aproximados de Dickey-Fuller / KPSS para amostra curta (T ~ 25).
# Tratados de propósito apenas como indicativos - ver a seção de limitações do relatório.
_ADF_CRITICALS = {
    "c": {"1%": -3.75, "5%": -3.00, "10%": -2.63},
    "ct": {"1%": -4.38, "5%": -3.60, "10%": -3.24},
}
_KPSS_CRITICALS = {
    "c": {"10%": 0.347, "5%": 0.463, "1%": 0.739},
    "ct": {"10%": 0.119, "5%": 0.146, "1%": 0.216},
}


# ---------------------------------------------------------------------------
# Histórico
# ---------------------------------------------------------------------------
def load_revenue_history() -> pd.DataFrame:
    """Retorna a série mensal de receita líquida usada pela previsão de produção."""
    history = query_df("""
        SELECT make_date(ano, mes, 1) AS mes, receita::DOUBLE AS receita
        FROM gold.receita_mensal
        ORDER BY ano, mes
    """)
    history["mes"] = pd.to_datetime(history["mes"])
    _validate_history(history)
    return history.reset_index(drop=True)


def _reference_date():
    return pd.Timestamp(REFERENCE_DATE).date()


# ---------------------------------------------------------------------------
# Auxiliares sazonais
# ---------------------------------------------------------------------------
def _centered_moving_average(values: np.ndarray, period: int = SEASON_PERIOD) -> np.ndarray:
    """Média móvel centrada com pontas de meio-peso para período par."""
    n = len(values)
    trend = np.full(n, np.nan)
    half = period // 2
    if n < period + 1:
        return trend
    weights = np.ones(period + 1)
    weights[0] = weights[-1] = 0.5
    for t in range(half, n - half):
        window = values[t - half : t + half + 1]
        trend[t] = np.sum(window * weights) / period
    return trend


def _extrapolated_trend(values: np.ndarray, period: int = SEASON_PERIOD) -> np.ndarray:
    """Tendência por média móvel centrada com as bordas preenchidas por ajuste linear."""
    trend = _centered_moving_average(values, period)
    known = ~np.isnan(trend)
    if known.sum() < 2:
        slope, intercept = 0.0, float(np.nanmean(values))
    else:
        idx = np.arange(len(values))[known]
        slope, intercept = np.polyfit(idx, trend[known], 1)
    missing = ~known
    trend[missing] = intercept + slope * np.arange(len(values))[missing]
    return trend


def _multiplicative_factors(values: np.ndarray, period: int = SEASON_PERIOD) -> np.ndarray:
    """Fatores sazonais multiplicativos normalizados (média 1); uns se curto demais."""
    n = len(values)
    if n < period + 1:
        return np.ones(period)
    trend = _extrapolated_trend(values, period)
    ratio = np.where(trend > 0, values / trend, np.nan)
    factors = np.ones(period)
    for phase in range(period):
        sample = ratio[phase::period]
        sample = sample[np.isfinite(sample)]
        if sample.size:
            factors[phase] = sample.mean()
    factors = np.where((factors > 0) & np.isfinite(factors), factors, 1.0)
    return factors * period / factors.sum()


def _additive_factors(values: np.ndarray, period: int = SEASON_PERIOD) -> np.ndarray:
    """Fatores sazonais aditivos normalizados (soma 0); zeros se curto demais."""
    n = len(values)
    if n < period + 1:
        return np.zeros(period)
    trend = _extrapolated_trend(values, period)
    detrended = values - trend
    factors = np.zeros(period)
    for phase in range(period):
        sample = detrended[phase::period]
        sample = sample[np.isfinite(sample)]
        if sample.size:
            factors[phase] = sample.mean()
    return factors - factors.mean()


def _phase(index: np.ndarray | int, period: int = SEASON_PERIOD):
    return np.asarray(index) % period


# ---------------------------------------------------------------------------
# Conjunto de modelos
# ---------------------------------------------------------------------------
def _baseline(name: str) -> Callable[[np.ndarray, int], np.ndarray]:
    def forecaster(train: np.ndarray, horizon: int) -> np.ndarray:
        return np.asarray(
            _baseline_forecast(name, np.asarray(train, dtype=float), horizon), dtype=float
        )

    return forecaster


def _trailing_growth(train: np.ndarray, period: int = SEASON_PERIOD) -> float:
    size = len(train)
    if size >= 2 * period:
        recent = train[-period:].sum()
        prior = train[-2 * period : -period].sum()
        return float(recent / prior - 1.0) if prior > 0 else 0.0
    if size >= period + 1:
        ratios = train[period:] / train[:-period]
        ratios = ratios[np.isfinite(ratios)]
        return float(ratios.mean() - 1.0) if ratios.size else 0.0
    return 0.0


def _seasonal_naive_growth(train: np.ndarray, horizon: int) -> np.ndarray:
    train = np.asarray(train, dtype=float)
    growth = _trailing_growth(train)
    size = len(train)
    return np.array(
        [train[size - SEASON_PERIOD + step] * (1.0 + growth) for step in range(horizon)]
    )


def _decomposition_linear_trend(train: np.ndarray, horizon: int) -> np.ndarray:
    train = np.asarray(train, dtype=float)
    size = len(train)
    if size < SEASON_PERIOD + 1:
        return _baseline("linear_trend")(train, horizon)
    factors = _multiplicative_factors(train)
    deseasonalised = train / factors[_phase(np.arange(size))]
    model = LinearRegression().fit(np.arange(size).reshape(-1, 1), deseasonalised)
    future = np.arange(size, size + horizon)
    trend = model.predict(future.reshape(-1, 1))
    return trend * factors[_phase(future)]


def _simple_exponential_smoothing(series: np.ndarray) -> float:
    best_level, best_sse = series[0], np.inf
    for alpha in (0.1, 0.2, 0.3, 0.4, 0.5, 0.7, 0.9):
        level, sse = series[0], 0.0
        for value in series[1:]:
            sse += (value - level) ** 2
            level = alpha * value + (1.0 - alpha) * level
        if sse < best_sse:
            best_level, best_sse = level, sse
    return float(best_level)


def _theta(train: np.ndarray, horizon: int) -> np.ndarray:
    train = np.asarray(train, dtype=float)
    size = len(train)
    factors = _multiplicative_factors(train)
    deseasonalised = train / factors[_phase(np.arange(size))]
    time_index = np.arange(size)
    slope, intercept = np.polyfit(time_index, deseasonalised, 1)
    future = np.arange(size, size + horizon)
    long_term = intercept + slope * future
    theta_two = 2.0 * deseasonalised - (intercept + slope * time_index)
    short_term = _simple_exponential_smoothing(theta_two)
    combined = 0.5 * (long_term + short_term)
    return combined * factors[_phase(future)]


def _holt_damped_deseasonalized(train: np.ndarray, horizon: int) -> np.ndarray:
    train = np.asarray(train, dtype=float)
    size = len(train)
    factors = _multiplicative_factors(train)
    series = train / factors[_phase(np.arange(size))]
    best = None
    for alpha in (0.1, 0.3, 0.5, 0.7, 0.9):
        for beta in (0.05, 0.1, 0.2):
            for phi in (0.8, 0.9, 0.98, 1.0):
                level, slope, sse = series[0], series[1] - series[0], 0.0
                for value in series[1:]:
                    prediction = level + phi * slope
                    sse += (value - prediction) ** 2
                    new_level = alpha * value + (1.0 - alpha) * prediction
                    slope = beta * (new_level - level) + (1.0 - beta) * phi * slope
                    level = new_level
                if best is None or sse < best[0]:
                    best = (sse, level, slope, phi)
    _, level, slope, phi = best
    damping = np.cumsum(phi ** np.arange(1, horizon + 1))
    future = np.arange(size, size + horizon)
    return (level + damping * slope) * factors[_phase(future)]


def _fourier_trend_k2(train: np.ndarray, horizon: int) -> np.ndarray:
    train = np.asarray(train, dtype=float)
    size = len(train)
    observed = np.arange(size)
    future = np.arange(size, size + horizon)

    def design(index: np.ndarray) -> np.ndarray:
        angle = 2.0 * np.pi * index / SEASON_PERIOD
        return np.column_stack(
            [
                index,
                np.sin(angle),
                np.cos(angle),
                np.sin(2.0 * angle),
                np.cos(2.0 * angle),
            ]
        )

    model = LinearRegression().fit(design(observed), train)
    return model.predict(design(future))


def _ensemble_median(train: np.ndarray, horizon: int) -> np.ndarray:
    members = {
        "seasonal_naive_12m": _baseline("seasonal_naive_12m"),
        "seasonal_naive_growth": _seasonal_naive_growth,
        "decomposition_linear_trend": _decomposition_linear_trend,
        "theta": _theta,
        "fourier_trend": _baseline("fourier_trend"),
    }
    stacked = np.vstack(
        [np.asarray(members[name](train, horizon), dtype=float) for name in ENSEMBLE_MEMBERS]
    )
    return np.median(stacked, axis=0)


# ---------------------------------------------------------------------------
# Regressão exógena de calendário / pipeline de CRM
# ---------------------------------------------------------------------------
EXOG_COLUMNS = (
    "trend",
    "sin_1",
    "cos_1",
    "sin_2",
    "cos_2",
    "mes_pico_setor",
    "dias_uteis",
    "pipeline_lag1",
)
# Colunas contínuas padronizadas na fatia de treino antes do Ridge.
_EXOG_STANDARDIZE = (0, 6, 7)


def _business_days(period: pd.Period) -> int:
    """Contagem de dias úteis num mês calendário (feriados não são modelados)."""
    start = period.start_time.date()
    end = (period + 1).start_time.date()
    return int(np.busday_count(start, end))


def _opened_pipeline_by_month() -> dict[pd.Period, float]:
    """Valor estimado total das oportunidades de CRM abertas em cada mês calendário.

    ``data_abertura`` e ``valor_estimado`` são fixados quando a oportunidade é
    criada e nunca revisados, então este indicador antecedente não carrega
    vazamento de desfecho: o valor do mês ``m`` é totalmente conhecido no fim de ``m``.
    """
    frame = query_df("""
        SELECT date_trunc('month', data_abertura)::DATE AS mes,
               sum(valor_estimado)::DOUBLE AS valor
        FROM silver.oportunidades
        WHERE data_abertura IS NOT NULL
        GROUP BY 1
        ORDER BY 1
    """)
    return {
        pd.Timestamp(month).to_period("M"): float(value)
        for month, value in zip(frame["mes"], frame["valor"], strict=True)
    }


def _exog_regressor_matrix(history: pd.DataFrame) -> np.ndarray:
    """Matriz de regressores sem vazamento com shape ``(len(history) + horizon, 8)``.

    Colunas (ver :data:`EXOG_COLUMNS`): tendência linear, dois pares anuais de
    Fourier, um indicador de mês de pico do setor (abril/junho/outubro), a
    contagem de dias úteis do mês e o valor de pipeline aberto no mês anterior
    (lag 1). O lag de pipeline é imputado com a média de treino no primeiro mês
    e nos horizontes além do seu alcance de um mês.
    """
    n = len(history)
    total = n + FORECAST_HORIZON
    start = history["mes"].iloc[0].to_period("M")
    months = [start + step for step in range(total)]
    opened = _opened_pipeline_by_month()
    known = [opened[months[i] - 1] for i in range(1, n) if (months[i] - 1) in opened]
    fill = float(np.mean(known)) if known else 0.0
    index = np.arange(total, dtype=float)
    angle = 2.0 * np.pi * index / SEASON_PERIOD
    peak = np.array([1.0 if month.month in (4, 6, 10) else 0.0 for month in months])
    weekdays = np.array([_business_days(month) for month in months], dtype=float)
    pipeline = np.array(
        [opened.get(months[i] - 1, fill) if 1 <= i <= n else fill for i in range(total)]
    )
    return np.column_stack(
        [
            index,
            np.sin(angle),
            np.cos(angle),
            np.sin(2.0 * angle),
            np.cos(2.0 * angle),
            peak,
            weekdays,
            pipeline,
        ]
    )


def _make_exog_forecaster(history: pd.DataFrame) -> Callable[[np.ndarray, int], np.ndarray]:
    """Constrói o forecaster Ridge exógeno como um closure sobre a matriz de regressores."""
    matrix = _exog_regressor_matrix(history)
    fallback = _baseline("linear_trend")

    def forecaster(train: np.ndarray, horizon: int) -> np.ndarray:
        train = np.asarray(train, dtype=float)
        origin = len(train)
        try:
            observed = matrix[:origin].copy()
            future = matrix[origin : origin + horizon].copy()
            for column in _EXOG_STANDARDIZE:
                mean = float(observed[:, column].mean())
                std = float(observed[:, column].std())
                if std > 0.0:
                    observed[:, column] = (observed[:, column] - mean) / std
                    future[:, column] = (future[:, column] - mean) / std
                else:
                    observed[:, column] = 0.0
                    future[:, column] = 0.0
            prediction = Ridge(alpha=RIDGE_ALPHA).fit(observed, train).predict(future)
        except Exception:  # noqa: BLE001 - design degenerado cai no fallback de forma transparente
            return fallback(train, horizon)
        if not np.all(np.isfinite(prediction)):
            return fallback(train, horizon)
        return np.maximum(prediction, 0.0)

    return forecaster


def candidate_models(
    history: pd.DataFrame,
) -> dict[str, Callable[[np.ndarray, int], np.ndarray]]:
    """Retorna o conjunto ordenado de forecasters pontuais usado pela análise."""
    return {
        "naive": _baseline("naive"),
        "moving_average_3m": _baseline("moving_average_3m"),
        "drift": _baseline("drift"),
        "linear_trend": _baseline("linear_trend"),
        "fourier_trend": _baseline("fourier_trend"),
        "seasonal_naive_12m": _baseline("seasonal_naive_12m"),
        "seasonal_naive_growth": _seasonal_naive_growth,
        "decomposition_linear_trend": _decomposition_linear_trend,
        "holt_damped_deseasonalized": _holt_damped_deseasonalized,
        "theta": _theta,
        "fourier_trend_k2": _fourier_trend_k2,
        "ensemble_median": _ensemble_median,
        "exog_calendar_pipeline": _make_exog_forecaster(history),
    }


# ---------------------------------------------------------------------------
# Backtest e pontuação
# ---------------------------------------------------------------------------
def _add_loo_coverage(backtest: pd.DataFrame) -> pd.DataFrame:
    """Anexa os limites conformais 80% leave-one-out e as flags de cobertura."""
    backtest = backtest.copy()
    for column in ("limite_inferior_80", "limite_superior_80"):
        backtest[column] = np.nan
    backtest["dentro_80"] = False
    backtest["dentro_95"] = False
    for _, group in backtest.groupby(["modelo", "horizonte"], sort=False):
        absolute = group["erro_absoluto"].to_numpy(dtype=float)
        indices = group.index.to_numpy()
        for position, row_index in enumerate(indices):
            others = np.delete(absolute, position)
            if others.size == 0:
                others = absolute
            half_80 = float(np.quantile(others, 0.80))
            half_95 = float(np.quantile(others, 0.95))
            predicted = float(backtest.at[row_index, "previsto"])
            backtest.at[row_index, "limite_inferior_80"] = max(0.0, predicted - half_80)
            backtest.at[row_index, "limite_superior_80"] = predicted + half_80
            backtest.at[row_index, "dentro_80"] = bool(absolute[position] <= half_80)
            backtest.at[row_index, "dentro_95"] = bool(absolute[position] <= half_95)
    return backtest


def rolling_origin_backtest(
    history: pd.DataFrame,
    models: dict[str, Callable[[np.ndarray, int], np.ndarray]],
    generated_at: datetime,
) -> pd.DataFrame:
    """Backtest de origem móvel com janela expansível (mesmo esquema do módulo base)."""
    values = history["receita"].to_numpy(dtype=float)
    months = history["mes"].tolist()
    reference = _reference_date()
    rows: list[dict] = []
    for origin in range(MINIMUM_TRAIN, len(history)):
        horizon = min(FORECAST_HORIZON, len(history) - origin)
        train = values[:origin]
        for name, forecaster in models.items():
            predictions = np.asarray(forecaster(train, horizon), dtype=float)
            for step in range(1, horizon + 1):
                actual = float(values[origin + step - 1])
                predicted = float(predictions[step - 1])
                error = actual - predicted
                rows.append(
                    {
                        "modelo": name,
                        "data_corte": months[origin - 1].date(),
                        "mes_previsto": months[origin + step - 1].date(),
                        "horizonte": step,
                        "realizado": actual,
                        "previsto": predicted,
                        "erro": error,
                        "erro_absoluto": abs(error),
                        "erro_percentual_absoluto": abs(error) / actual,
                        "_referencia": reference,
                        "_gerado_em": generated_at,
                    }
                )
    backtest = _add_loo_coverage(pd.DataFrame(rows))
    ordered = [
        "modelo",
        "data_corte",
        "mes_previsto",
        "horizonte",
        "realizado",
        "previsto",
        "erro",
        "erro_absoluto",
        "erro_percentual_absoluto",
        "limite_inferior_80",
        "limite_superior_80",
        "dentro_80",
        "dentro_95",
        "_referencia",
        "_gerado_em",
    ]
    return backtest[ordered]


def _seasonal_naive_mae(values: np.ndarray, period: int = SEASON_PERIOD) -> float:
    return float(np.mean(np.abs(values[period:] - values[:-period])))


def _metric_row(modelo: str, group: pd.DataFrame, scale: float, generated_at: datetime) -> dict:
    actual = group["realizado"].to_numpy(dtype=float)
    predicted = group["previsto"].to_numpy(dtype=float)
    error = actual - predicted
    width = (group["limite_superior_80"] - group["limite_inferior_80"]).to_numpy(dtype=float)
    return {
        "modelo": modelo,
        "nome_modelo": MODEL_NAMES.get(modelo, modelo),
        "familia": MODEL_FAMILY.get(modelo, "Outro"),
        "parametros": MODEL_PARAMS.get(modelo, 0),
        "observacoes_backtest": len(group),
        "mae": float(np.mean(np.abs(error))),
        "rmse": float(np.sqrt(np.mean(np.square(error)))),
        "mape": float(np.mean(np.abs(error / actual)) * 100),
        "smape": float(np.mean(2 * np.abs(error) / (np.abs(actual) + np.abs(predicted))) * 100),
        "wape": float(np.sum(np.abs(error)) / np.sum(np.abs(actual)) * 100),
        "mase": float(np.mean(np.abs(error)) / scale) if scale else float("nan"),
        "vies_pct": float(np.sum(predicted - actual) / np.sum(actual) * 100),
        "cobertura_80_pct": float(group["dentro_80"].mean() * 100),
        "cobertura_95_pct": float(group["dentro_95"].mean() * 100),
        "largura_relativa_media": float(np.mean(width / actual)),
        "passou_guardrails": False,
        "selecionado": False,
        "_referencia": _reference_date(),
        "_gerado_em": generated_at,
    }


def score_models(
    backtest: pd.DataFrame, history: pd.DataFrame, generated_at: datetime
) -> pd.DataFrame:
    """Monta o ranking de modelos e marca o modelo selecionado.

    Seleção: entre os modelos que passam nos guardrails (``MASE <= 1``,
    ``|viés| <= 12%``, ``cobertura 80% >= 50%``) escolhe o menor WAPE; se nenhum
    passa, recua para o ensemble por mediana e, então, para ``seasonal_naive_12m``.
    """
    scale = _seasonal_naive_mae(history["receita"].to_numpy(dtype=float))
    rows = [
        _metric_row(modelo, group, scale, generated_at)
        for modelo, group in backtest.groupby("modelo", sort=False)
    ]
    leaderboard = pd.DataFrame(rows)
    leaderboard["passou_guardrails"] = (
        (leaderboard["mase"] <= 1.0)
        & (leaderboard["vies_pct"].abs() <= 12.0)
        & (leaderboard["cobertura_80_pct"] >= 50.0)
    )
    eligible = leaderboard[leaderboard["passou_guardrails"]]
    if not eligible.empty:
        selected = eligible.sort_values(["wape", "rmse", "mase", "modelo"]).iloc[0]["modelo"]
    elif "ensemble_median" in set(leaderboard["modelo"]):
        selected = "ensemble_median"
    else:
        selected = "seasonal_naive_12m"
    leaderboard["selecionado"] = leaderboard["modelo"] == selected
    return leaderboard.sort_values(["selecionado", "wape"], ascending=[False, True]).reset_index(
        drop=True
    )


def score_models_by_horizon(
    backtest: pd.DataFrame, history: pd.DataFrame, generated_at: datetime
) -> pd.DataFrame:
    scale = _seasonal_naive_mae(history["receita"].to_numpy(dtype=float))
    rows = []
    for (modelo, horizon), group in backtest.groupby(["modelo", "horizonte"], sort=False):
        actual = group["realizado"].to_numpy(dtype=float)
        predicted = group["previsto"].to_numpy(dtype=float)
        error = actual - predicted
        rows.append(
            {
                "modelo": modelo,
                "nome_modelo": MODEL_NAMES.get(modelo, modelo),
                "horizonte": int(horizon),
                "observacoes": len(group),
                "mae": float(np.mean(np.abs(error))),
                "rmse": float(np.sqrt(np.mean(np.square(error)))),
                "wape": float(np.sum(np.abs(error)) / np.sum(np.abs(actual)) * 100),
                "mase": float(np.mean(np.abs(error)) / scale) if scale else float("nan"),
                "vies_pct": float(np.sum(predicted - actual) / np.sum(actual) * 100),
                "_referencia": _reference_date(),
                "_gerado_em": generated_at,
            }
        )
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# Comparação de modelos (Diebold-Mariano) e calibração dos intervalos
# ---------------------------------------------------------------------------
def _newey_west_variance(values: np.ndarray, lags: int) -> float:
    """Variância de longo prazo da média amostral com pesos de Bartlett (Newey-West)."""
    n = len(values)
    centred = values - values.mean()
    variance = float(centred @ centred / n)
    for lag in range(1, lags + 1):
        weight = 1.0 - lag / (lags + 1)
        variance += 2.0 * weight * float(centred[lag:] @ centred[:-lag] / n)
    return variance


def diebold_mariano_table(
    backtest: pd.DataFrame, selected_model: str, generated_at: datetime
) -> pd.DataFrame:
    """Teste par a par de Diebold-Mariano do modelo selecionado contra cada rival.

    A perda é o erro absoluto; uma estatística negativa quer dizer que o modelo
    selecionado tem a menor perda esperada. A variância de longo prazo usa pesos
    de Bartlett sobre ``h - 1`` lags para absorver a sobreposição entre
    horizontes, a estatística carrega a correção de amostra pequena de
    Harvey-Leybourne-Newbold e o p-valor bilateral usa aproximação normal. O
    backtest tem só 33 pontos sobrepostos, então - como os testes ADF/KPSS -
    isto é indicativo.
    """
    keys = ["data_corte", "mes_previsto", "horizonte"]
    base = backtest.loc[backtest["modelo"] == selected_model, [*keys, "erro_absoluto"]]
    horizon_span = int(backtest["horizonte"].max())
    lags = max(0, horizon_span - 1)
    rows: list[dict] = []
    for modelo, group in backtest.groupby("modelo", sort=False):
        if modelo == selected_model:
            continue
        merged = base.merge(group[[*keys, "erro_absoluto"]], on=keys, suffixes=("_sel", "_riv"))
        differential = merged["erro_absoluto_sel"].to_numpy(dtype=float) - merged[
            "erro_absoluto_riv"
        ].to_numpy(dtype=float)
        pairs = int(differential.size)
        mean_diff = float(differential.mean()) if pairs else float("nan")
        variance = _newey_west_variance(differential, min(lags, max(pairs - 1, 0)))
        if pairs > 1 and variance > 0.0:
            statistic = mean_diff / np.sqrt(variance / pairs)
            correction = np.sqrt(
                max(
                    (pairs + 1 - 2 * horizon_span + horizon_span * (horizon_span - 1) / pairs)
                    / pairs,
                    0.0,
                )
            )
            statistic = float(statistic * correction) if correction > 0.0 else float(statistic)
            p_value = float(2.0 * NormalDist().cdf(-abs(statistic)))
        else:
            statistic, p_value = float("nan"), float("nan")
        if np.isfinite(p_value) and p_value < 0.05:
            verdict = (
                "selecionado significativamente melhor"
                if mean_diff < 0
                else "rival significativamente melhor"
            )
        else:
            verdict = "sem diferença significativa a 5%"
        rows.append(
            {
                "modelo": modelo,
                "nome_modelo": MODEL_NAMES.get(modelo, modelo),
                "n_pares": pairs,
                "perda": "abs_error",
                "diferenca_perda_media": mean_diff,
                "dm_estatistica": float(statistic),
                "p_valor": p_value,
                "conclusao": f"{verdict}; amostra pequena, aproximação normal",
                "_referencia": _reference_date(),
                "_gerado_em": generated_at,
            }
        )
    return pd.DataFrame(rows).sort_values("dm_estatistica").reset_index(drop=True)


def calibration_table(
    backtest: pd.DataFrame, selected_model: str, generated_at: datetime
) -> pd.DataFrame:
    """Cobertura nominal vs. empírica dos intervalos conformais do modelo selecionado.

    Em cada nível nominal, a meia-largura de um ponto de backtest é o quantil
    correspondente de todos os *outros* resíduos no mesmo horizonte (conformal
    por partição leave-one-out). Cobertura e largura do intervalo são agregadas
    sobre os três horizontes, então esta é a curva de confiabilidade por trás
    das bandas publicadas.
    """
    selected = backtest[backtest["modelo"] == selected_model]
    rows: list[dict] = []
    for level in CALIBRATION_LEVELS:
        alpha = 1.0 - level / 100.0
        covered: list[bool] = []
        widths: list[float] = []
        relative: list[float] = []
        for horizon in range(1, FORECAST_HORIZON + 1):
            group = selected[selected["horizonte"] == horizon]
            absolute = np.abs(group["erro"].to_numpy(dtype=float))
            actual = group["realizado"].to_numpy(dtype=float)
            for position in range(absolute.size):
                others = np.delete(absolute, position)
                if others.size == 0:
                    others = absolute
                half = float(np.quantile(others, _finite_sample_level(others.size, alpha)))
                covered.append(bool(absolute[position] <= half))
                widths.append(2.0 * half)
                relative.append(2.0 * half / actual[position] if actual[position] else float("nan"))
        empirical = float(np.mean(covered) * 100.0)
        rows.append(
            {
                "nivel_nominal": int(level),
                "cobertura_empirica": empirical,
                "erro_calibracao": float(level - empirical),
                "largura_absoluta_media": float(np.mean(widths)),
                "largura_relativa_media": float(np.nanmean(relative)),
                "observacoes": len(covered),
                "metodo": "leave_one_out_conformal",
                "_referencia": _reference_date(),
                "_gerado_em": generated_at,
            }
        )
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# Intervalos de previsão, previsão, cenários, bootstrap
# ---------------------------------------------------------------------------
def _finite_sample_level(count: int, alpha: float) -> float:
    return float(np.clip(np.ceil((count + 1) * (1.0 - alpha)) / count, 0.0, 1.0))


def conformal_intervals(backtest: pd.DataFrame, selected_model: str) -> dict[int, dict[str, float]]:
    """Meias-larguras conformais por partição, por horizonte, dos resíduos do modelo selecionado."""
    selected = backtest[backtest["modelo"] == selected_model]
    result: dict[int, dict[str, float]] = {}
    for horizon in range(1, FORECAST_HORIZON + 1):
        residuals = selected.loc[selected["horizonte"] == horizon, "erro"].to_numpy(dtype=float)
        absolute = np.abs(residuals)
        result[horizon] = {
            "half_80": float(np.quantile(absolute, _finite_sample_level(len(absolute), 0.20))),
            "half_95": float(np.quantile(absolute, _finite_sample_level(len(absolute), 0.05))),
            "bias": float(residuals.mean()),
            "residuos": len(absolute),
        }
    return result


def _prior_year_lookup(history: pd.DataFrame) -> dict[pd.Timestamp, float]:
    return {
        month.to_period("M"): float(revenue)
        for month, revenue in zip(history["mes"], history["receita"], strict=True)
    }


def build_forecast(
    history: pd.DataFrame,
    backtest: pd.DataFrame,
    leaderboard: pd.DataFrame,
    generated_at: datetime,
) -> pd.DataFrame:
    """Previsão de três meses: ponto, intervalos conformais 80/95, ano anterior, crescimento."""
    selected_model = str(leaderboard.loc[leaderboard["selecionado"], "modelo"].iloc[0])
    values = history["receita"].to_numpy(dtype=float)
    points = np.maximum(
        np.asarray(
            candidate_models(history)[selected_model](values, FORECAST_HORIZON), dtype=float
        ),
        0.0,
    )
    intervals = conformal_intervals(backtest, selected_model)
    prior_year = _prior_year_lookup(history)
    last_month = history["mes"].max()
    last_actual = float(values[-1])
    rows = []
    for step in range(1, FORECAST_HORIZON + 1):
        month = (last_month + pd.offsets.MonthBegin(step)).normalize()
        point = float(points[step - 1])
        previous = prior_year.get((month - pd.offsets.DateOffset(years=1)).to_period("M"))
        previous_month_value = last_actual if step == 1 else float(points[step - 2])
        half_80 = intervals[step]["half_80"]
        half_95 = intervals[step]["half_95"]
        lower_95 = max(0.0, point - half_95)
        upper_95 = point + half_95
        rows.append(
            {
                "mes": month.date(),
                "horizonte": step,
                "modelo": selected_model,
                "nome_modelo": MODEL_NAMES.get(selected_model, selected_model),
                "previsao": point,
                "ano_anterior": previous,
                "variacao_anual_pct": (point / previous - 1.0) * 100 if previous else None,
                "variacao_mensal_pct": (
                    (point / previous_month_value - 1.0) * 100 if previous_month_value else None
                ),
                "limite_inferior_80": max(0.0, point - half_80),
                "limite_superior_80": point + half_80,
                "limite_inferior_95": lower_95,
                "limite_superior_95": upper_95,
                "largura_relativa_95": (upper_95 - lower_95) / point if point else None,
                "metodo_intervalo": "split_conformal_por_horizonte",
                "_referencia": _reference_date(),
                "_gerado_em": generated_at,
            }
        )
    return pd.DataFrame(rows)


def build_scenarios(
    history: pd.DataFrame,
    forecast: pd.DataFrame,
    generated_at: datetime,
) -> pd.DataFrame:
    """Trajetórias de três meses base / otimista / pessimista sob três métodos."""
    values = history["receita"].to_numpy(dtype=float)
    growth = _trailing_growth(values)
    yoy_rates = values[SEASON_PERIOD:] / values[:-SEASON_PERIOD] - 1.0
    spread = float(np.std(yoy_rates, ddof=1))
    prior_year = _prior_year_lookup(history)
    rows: list[dict] = []
    for _, item in forecast.iterrows():
        month = pd.Timestamp(item["mes"])
        horizon = int(item["horizonte"])
        previous = prior_year.get((month - pd.offsets.DateOffset(years=1)).to_period("M"), 0.0)
        band = {
            "base": float(item["previsao"]),
            "otimista": float(item["limite_superior_80"]),
            "pessimista": float(item["limite_inferior_80"]),
        }
        growth_path = {
            "base": previous * (1.0 + growth),
            "otimista": previous * (1.0 + growth + spread),
            "pessimista": max(0.0, previous * (1.0 + growth - spread)),
        }
        premise = {
            "banda_estatistica": (
                f"conformal 80% band around the {item['nome_modelo']} point forecast"
            ),
            "premissa_de_crescimento": (
                f"prior-year month x (1 + g[{growth:+.3f}] +/- s[{spread:.3f}])"
            ),
            "combinado": "mean of the statistical-band and growth-assumption values",
        }
        for scenario in ("base", "otimista", "pessimista"):
            statistical = band[scenario]
            assumption = growth_path[scenario]
            blended = 0.5 * (statistical + assumption)
            for method, value in (
                ("banda_estatistica", statistical),
                ("premissa_de_crescimento", assumption),
                ("combinado", blended),
            ):
                rows.append(
                    {
                        "cenario": scenario,
                        "metodo": method,
                        "mes": month.date(),
                        "horizonte": horizon,
                        "valor": float(value),
                        "premissa": premise[method],
                        "_referencia": _reference_date(),
                        "_gerado_em": generated_at,
                    }
                )
    return pd.DataFrame(rows)


def bootstrap_total(
    forecast: pd.DataFrame,
    backtest: pd.DataFrame,
    selected_model: str,
    *,
    seed: int = BOOTSTRAP_SEED,
    draws: int = BOOTSTRAP_DRAWS,
) -> pd.DataFrame:
    """Bootstrap de resíduos com semente fixa do total de três meses."""
    rng = np.random.default_rng(seed)
    selected = backtest[backtest["modelo"] == selected_model]
    points = forecast.sort_values("horizonte")["previsao"].to_numpy(dtype=float)
    totals = np.zeros(draws)
    for step in range(1, FORECAST_HORIZON + 1):
        residuals = selected.loc[selected["horizonte"] == step, "erro"].to_numpy(dtype=float)
        sampled = rng.choice(residuals, size=draws, replace=True)
        totals += np.maximum(0.0, points[step - 1] + sampled)
    base_total = float(points.sum())
    quantiles = {
        "P05": 0.05,
        "P10": 0.10,
        "P25": 0.25,
        "P50": 0.50,
        "P75": 0.75,
        "P90": 0.90,
        "P95": 0.95,
    }
    return pd.DataFrame(
        [
            {
                "quantil": label,
                "total_3m": float(np.quantile(totals, value)),
                "vs_base_pct": float(np.quantile(totals, value) / base_total - 1.0) * 100,
            }
            for label, value in quantiles.items()
        ]
    )


# ---------------------------------------------------------------------------
# Análise exploratória
# ---------------------------------------------------------------------------
def _calendar_month(phase: int, start_month: int) -> int:
    return ((phase + start_month - 1) % SEASON_PERIOD) + 1


def summary_statistics(history: pd.DataFrame) -> pd.DataFrame:
    values = history["receita"].to_numpy(dtype=float)
    months = history["mes"]
    trailing = float(values[-SEASON_PERIOD:].sum())
    prior = (
        float(values[-2 * SEASON_PERIOD : -SEASON_PERIOD].sum()) if len(values) >= 24 else np.nan
    )
    rows = [
        ("observacoes", float(len(values)), "monthly points"),
        ("inicio", np.nan, months.min().strftime("%Y-%m")),
        ("fim", np.nan, months.max().strftime("%Y-%m")),
        ("media", float(values.mean()), "R$/month"),
        ("mediana", float(np.median(values)), "R$/month"),
        ("desvio_padrao", float(values.std(ddof=1)), "R$/month"),
        ("coef_variacao", float(values.std(ddof=1) / values.mean()), "dimensionless"),
        ("minimo", float(values.min()), months.iloc[int(values.argmin())].strftime("%Y-%m")),
        ("maximo", float(values.max()), months.iloc[int(values.argmax())].strftime("%Y-%m")),
        ("ultimo_valor", float(values[-1]), months.max().strftime("%Y-%m")),
        ("soma_12m", trailing, "trailing 12 months"),
        ("soma_12m_anterior", prior, "months 13-24 back"),
        (
            "crescimento_12m_pct",
            float(trailing / prior - 1.0) * 100 if prior and np.isfinite(prior) else np.nan,
            "trailing vs prior 12m",
        ),
    ]
    return pd.DataFrame(rows, columns=["metrica", "valor", "detalhe"])


def growth_table(history: pd.DataFrame) -> pd.DataFrame:
    frame = history.copy()
    frame["receita"] = frame["receita"].astype(float)
    frame["variacao_mensal_pct"] = frame["receita"].pct_change() * 100
    frame["variacao_anual_pct"] = frame["receita"].pct_change(SEASON_PERIOD) * 100
    frame["media_movel_3m"] = frame["receita"].rolling(3).mean()
    frame["soma_movel_12m"] = frame["receita"].rolling(SEASON_PERIOD).sum()
    frame["participacao_12m_pct"] = frame["receita"] / frame["soma_movel_12m"] * 100
    frame["mes"] = frame["mes"].dt.date
    return frame


def decomposition_table(history: pd.DataFrame, generated_at: datetime) -> pd.DataFrame:
    values = history["receita"].to_numpy(dtype=float)
    months = history["mes"]
    start_month = months.iloc[0].month
    trend = _extrapolated_trend(values)
    multiplicative = _multiplicative_factors(values)
    additive = _additive_factors(values)
    phases = _phase(np.arange(len(values)))
    seasonal_add = additive[phases]
    seasonal_mult = multiplicative[phases]
    residual = values - trend - seasonal_add
    residual_z = (residual - residual.mean()) / residual.std(ddof=1)
    mom = np.concatenate([[np.nan], np.diff(values) / values[:-1]])
    finite_mom = mom[np.isfinite(mom)]
    q1, q3 = np.quantile(finite_mom, [0.25, 0.75])
    iqr = q3 - q1
    outlier = (np.abs(residual_z) > 2.0) | (mom < q1 - 1.5 * iqr) | (mom > q3 + 1.5 * iqr)
    return pd.DataFrame(
        {
            "mes": months.dt.date,
            "indice": np.arange(len(values)),
            "mes_calendario": [_calendar_month(int(p), start_month) for p in phases],
            "observado": values,
            "tendencia": trend,
            "sazonal_multiplicativo": seasonal_mult,
            "sazonal_aditivo": seasonal_add,
            "residuo": residual,
            "residuo_z": residual_z,
            "outlier": outlier,
            "_referencia": _reference_date(),
            "_gerado_em": generated_at,
        }
    )


def seasonal_profile(history: pd.DataFrame) -> pd.DataFrame:
    values = history["receita"].to_numpy(dtype=float)
    start_month = history["mes"].iloc[0].month
    trend = _extrapolated_trend(values)
    detrended = values / trend
    multiplicative = _multiplicative_factors(values)
    additive = _additive_factors(values)
    rows = []
    for phase in range(SEASON_PERIOD):
        sample = detrended[phase::SEASON_PERIOD]
        first = float(sample[0]) if sample.size >= 1 else np.nan
        second = float(sample[1]) if sample.size >= 2 else np.nan
        rows.append(
            {
                "mes_calendario": _calendar_month(phase, start_month),
                "sazonal_multiplicativo": float(multiplicative[phase]),
                "sazonal_aditivo": float(additive[phase]),
                "detrended_ano1": first,
                "detrended_ano2": second,
                "dispersao": abs(first - second)
                if np.isfinite(first) and np.isfinite(second)
                else np.nan,
            }
        )
    return pd.DataFrame(rows).sort_values("mes_calendario").reset_index(drop=True)


def _autocovariance(series: np.ndarray, lag: int) -> float:
    centered = series - series.mean()
    return float(np.sum(centered[lag:] * centered[: len(series) - lag]) / len(series))


def acf_pacf_table(history: pd.DataFrame, nlags: int = 13) -> pd.DataFrame:
    values = history["receita"].to_numpy(dtype=float)
    n = len(values)
    gamma0 = _autocovariance(values, 0)
    acf = np.array([_autocovariance(values, lag) / gamma0 for lag in range(nlags + 1)])
    pacf = np.zeros(nlags + 1)
    pacf[0] = 1.0
    phi = np.zeros((nlags + 1, nlags + 1))
    if nlags >= 1:
        phi[1, 1] = acf[1]
        pacf[1] = acf[1]
    for k in range(2, nlags + 1):
        numerator = acf[k] - sum(phi[k - 1, j] * acf[k - j] for j in range(1, k))
        denominator = 1.0 - sum(phi[k - 1, j] * acf[j] for j in range(1, k))
        phi[k, k] = numerator / denominator if denominator != 0 else 0.0
        for j in range(1, k):
            phi[k, j] = phi[k - 1, j] - phi[k, k] * phi[k - 1, k - j]
        pacf[k] = phi[k, k]
    band = 1.96 / np.sqrt(n)
    lags = np.arange(1, nlags + 1)
    return pd.DataFrame(
        {
            "lag": lags,
            "acf": acf[1:],
            "acf_banda": band,
            "pacf": pacf[1:],
            "pacf_banda": band,
            "significativo": (np.abs(acf[1:]) > band) | (np.abs(pacf[1:]) > band),
        }
    )


def _adf_statistic(series: np.ndarray, trend: str) -> float:
    """Estatística t de Dickey-Fuller aumentado no coeficiente do nível defasado.

    Regressão com um lag de aumento: ``dy_t = a + g*y_{t-1} + d*dy_{t-1} + e_t``
    (mais um termo linear de tempo quando ``trend == "ct"``).
    """
    diff = np.diff(series)
    response = diff[1:]
    lagged_level = series[1:-1]
    lagged_diff = diff[:-1]
    rows = len(response)
    regressors = [lagged_level, lagged_diff, np.ones(rows)]
    if trend == "ct":
        regressors.append(np.arange(1, rows + 1, dtype=float))
    design = np.column_stack(regressors)
    beta, *_ = np.linalg.lstsq(design, response, rcond=None)
    residual = response - design @ beta
    dof = rows - design.shape[1]
    if dof <= 0:
        return float("nan")
    sigma2 = float(residual @ residual / dof)
    xtx_inv = np.linalg.inv(design.T @ design)
    standard_error = float(np.sqrt(sigma2 * xtx_inv[0, 0]))
    return float(beta[0] / standard_error) if standard_error else float("nan")


def _kpss_statistic(series: np.ndarray, trend: str) -> float:
    n = len(series)
    time_index = np.arange(1, n + 1, dtype=float)
    design = np.column_stack([np.ones(n), time_index]) if trend == "ct" else np.ones((n, 1))
    beta, *_ = np.linalg.lstsq(design, series, rcond=None)
    residual = series - design @ beta
    partial_sums = np.cumsum(residual)
    bandwidth = max(1, int(np.floor(4 * (n / 100) ** 0.25)))
    variance = float(np.sum(residual**2) / n)
    for lag in range(1, bandwidth + 1):
        weight = 1.0 - lag / (bandwidth + 1)
        variance += 2.0 * weight * float(np.sum(residual[lag:] * residual[:-lag]) / n)
    return float(np.sum(partial_sums**2) / (n**2 * variance))


def stationarity_table(history: pd.DataFrame) -> pd.DataFrame:
    values = history["receita"].to_numpy(dtype=float)
    caveat = "n=24: poder muito baixo, apenas indicativo"
    rows = []
    for spec, label in (("c", "constante"), ("ct", "constante + tendência")):
        statistic = _adf_statistic(values, spec)
        criticals = _ADF_CRITICALS[spec]
        stationary = statistic < criticals["5%"]
        rows.append(
            {
                "teste": "ADF",
                "especificacao": label,
                "estatistica": statistic,
                "critico_1pct": criticals["1%"],
                "critico_5pct": criticals["5%"],
                "critico_10pct": criticals["10%"],
                "conclusao": (
                    "estacionária (raiz unitária rejeitada a 5%)"
                    if stationary
                    else "raiz unitária não rejeitada a 5%"
                )
                + f"; {caveat}",
            }
        )
    for spec, label in (("c", "nível"), ("ct", "tendência")):
        statistic = _kpss_statistic(values, spec)
        criticals = _KPSS_CRITICALS[spec]
        nonstationary = statistic > criticals["5%"]
        rows.append(
            {
                "teste": "KPSS",
                "especificacao": label,
                "estatistica": statistic,
                "critico_1pct": criticals["1%"],
                "critico_5pct": criticals["5%"],
                "critico_10pct": criticals["10%"],
                "conclusao": (
                    "estacionariedade rejeitada a 5%"
                    if nonstationary
                    else "estacionariedade não rejeitada a 5%"
                )
                + f"; {caveat}",
            }
        )
    return pd.DataFrame(rows)


def run_eda(history: pd.DataFrame, generated_at: datetime) -> dict[str, pd.DataFrame]:
    """Retorna os frames da análise exploratória indexados por nome."""
    return {
        "summary": summary_statistics(history),
        "growth": growth_table(history),
        "decomposition": decomposition_table(history, generated_at),
        "seasonal_profile": seasonal_profile(history),
        "acf_pacf": acf_pacf_table(history),
        "stationarity": stationarity_table(history),
    }


# ---------------------------------------------------------------------------
# Comparação e reconciliação
# ---------------------------------------------------------------------------
def _base_forecast() -> pd.DataFrame | None:
    try:
        base = query_df("""
            SELECT mes, previsao FROM gold.forecast_faturamento_3m ORDER BY mes
        """)
    except Exception:  # noqa: BLE001 - a tabela base pode ainda não existir
        return None
    if base.empty:
        return None
    base["mes"] = pd.to_datetime(base["mes"]).dt.date
    return base


def comparison_table(forecast: pd.DataFrame) -> pd.DataFrame:
    base = _base_forecast()
    merged = forecast[["mes", "previsao"]].rename(columns={"previsao": "avancado"})
    if base is None:
        merged["base"] = np.nan
    else:
        merged = merged.merge(base.rename(columns={"previsao": "base"}), on="mes", how="left")
    merged["diferenca"] = merged["avancado"] - merged["base"]
    merged["diferenca_pct"] = merged["diferenca"] / merged["base"] * 100
    return merged[["mes", "base", "avancado", "diferenca", "diferenca_pct"]]


def reconciliation_table(history: pd.DataFrame, forecast: pd.DataFrame) -> pd.DataFrame:
    values = history["receita"].to_numpy(dtype=float)
    total = float(forecast["previsao"].sum())
    trailing_3m = float(values[-3:].sum())
    prior_year_3m = float(values[-SEASON_PERIOD - 3 : -SEASON_PERIOD].sum())
    return pd.DataFrame(
        [
            ("previsao_total_3m", total, "sum of the three monthly points"),
            ("realizado_3m_anterior", trailing_3m, "last three observed months"),
            ("mesmos_3_meses_ano_anterior", prior_year_3m, "Sep-Nov one year earlier"),
            (
                "variacao_anual_implicita_pct",
                (total / prior_year_3m - 1.0) * 100,
                "forecast vs same three months prior year",
            ),
            (
                "run_rate_anualizado",
                total / 3.0 * SEASON_PERIOD,
                "three-month average x 12",
            ),
        ],
        columns=["componente", "valor", "detalhe"],
    )


# ---------------------------------------------------------------------------
# Figuras
# ---------------------------------------------------------------------------
PALETTE = {"primary": "#0072B2", "accent": "#E69F00", "good": "#009E73", "bad": "#D55E00"}


def _style(fig: go.Figure) -> go.Figure:
    fig.update_layout(
        title_font_size=15,
        margin={"t": 54, "r": 16, "b": 8, "l": 8},
        legend={"orientation": "h", "yanchor": "bottom", "y": 1.02, "x": 0, "title": ""},
        hoverlabel={"bgcolor": "white"},
        plot_bgcolor="rgba(0,0,0,0)",
    )
    fig.update_xaxes(showgrid=True, gridcolor="rgba(0,0,0,0.07)", zeroline=False)
    fig.update_yaxes(showgrid=False, zeroline=False)
    return fig


def figure_history_decomposition(decomposition: pd.DataFrame) -> go.Figure:
    months = pd.to_datetime(decomposition["mes"])
    fig = go.Figure()
    fig.add_scatter(
        x=months,
        y=decomposition["observado"],
        name="Observado",
        mode="lines+markers",
        line={"color": PALETTE["primary"]},
    )
    fig.add_scatter(
        x=months,
        y=decomposition["tendencia"],
        name="Tendência (MM 12)",
        mode="lines",
        line={"color": PALETTE["accent"], "dash": "dash"},
    )
    outliers = decomposition[decomposition["outlier"]]
    if not outliers.empty:
        fig.add_scatter(
            x=pd.to_datetime(outliers["mes"]),
            y=outliers["observado"],
            name="Outlier",
            mode="markers",
            marker={"color": PALETTE["bad"], "size": 11, "symbol": "x"},
        )
    fig.update_layout(
        title="Receita líquida mensal, tendência e anomalias sinalizadas", yaxis_title="R$"
    )
    return _style(fig)


def figure_forecast_fan(history: pd.DataFrame, forecast: pd.DataFrame) -> go.Figure:
    months = history["mes"]
    forecast_months = pd.to_datetime(forecast["mes"])
    fig = go.Figure()
    fig.add_scatter(
        x=months,
        y=history["receita"],
        name="Observado",
        mode="lines+markers",
        line={"color": PALETTE["primary"]},
    )
    fig.add_scatter(
        x=pd.concat([forecast_months, forecast_months[::-1]]),
        y=pd.concat([forecast["limite_superior_95"], forecast["limite_inferior_95"][::-1]]),
        fill="toself",
        fillcolor="rgba(0,114,178,0.12)",
        line={"width": 0},
        name="Intervalo 95%",
        hoverinfo="skip",
    )
    fig.add_scatter(
        x=pd.concat([forecast_months, forecast_months[::-1]]),
        y=pd.concat([forecast["limite_superior_80"], forecast["limite_inferior_80"][::-1]]),
        fill="toself",
        fillcolor="rgba(0,114,178,0.24)",
        line={"width": 0},
        name="Intervalo 80%",
        hoverinfo="skip",
    )
    fig.add_scatter(
        x=forecast_months,
        y=forecast["previsao"],
        name="Previsão",
        mode="lines+markers",
        line={"color": PALETTE["accent"], "dash": "dash"},
    )
    fig.update_layout(title="Previsão de três meses com intervalos conformais", yaxis_title="R$")
    return _style(fig)


def figure_backtest(backtest: pd.DataFrame, selected_model: str) -> go.Figure:
    selected = backtest[backtest["modelo"] == selected_model].sort_values("mes_previsto")
    months = pd.to_datetime(selected["mes_previsto"])
    fig = go.Figure()
    fig.add_scatter(
        x=months,
        y=selected["realizado"],
        name="Realizado",
        mode="lines+markers",
        line={"color": PALETTE["primary"]},
    )
    fig.add_scatter(
        x=months,
        y=selected["previsto"],
        name="Previsão do backtest",
        mode="markers",
        marker={"color": PALETTE["accent"], "size": 9},
    )
    fig.update_layout(
        title=f"Backtest de origem móvel - {MODEL_NAMES.get(selected_model)}", yaxis_title="R$"
    )
    return _style(fig)


def figure_acf_pacf(acf_pacf: pd.DataFrame) -> go.Figure:
    fig = go.Figure()
    fig.add_bar(x=acf_pacf["lag"], y=acf_pacf["acf"], name="ACF", marker_color=PALETTE["primary"])
    fig.add_bar(x=acf_pacf["lag"], y=acf_pacf["pacf"], name="PACF", marker_color=PALETTE["accent"])
    band = float(acf_pacf["acf_banda"].iloc[0])
    for sign in (1, -1):
        fig.add_hline(y=sign * band, line={"color": "rgba(0,0,0,0.35)", "dash": "dot"})
    fig.update_layout(
        title="Autocorrelação e autocorrelação parcial",
        barmode="group",
        xaxis_title="Lag (meses)",
    )
    return _style(fig)


def figure_scenarios(scenarios: pd.DataFrame) -> go.Figure:
    blended = scenarios[scenarios["metodo"] == "combinado"]
    pivot = blended.pivot_table(index="mes", columns="cenario", values="valor")
    months = pd.to_datetime(pivot.index)
    fig = go.Figure()
    fig.add_scatter(
        x=months,
        y=pivot["otimista"],
        name="Otimista",
        mode="lines",
        line={"color": PALETTE["good"]},
    )
    fig.add_scatter(
        x=months,
        y=pivot["pessimista"],
        name="Pessimista",
        mode="lines",
        fill="tonexty",
        fillcolor="rgba(0,158,115,0.12)",
        line={"color": PALETTE["bad"]},
    )
    fig.add_scatter(
        x=months,
        y=pivot["base"],
        name="Base",
        mode="lines+markers",
        line={"color": PALETTE["primary"]},
    )
    fig.update_layout(
        title="Faixa de cenários combinados (trajetória de três meses)", yaxis_title="R$"
    )
    return _style(fig)


def figure_calibration(calibration: pd.DataFrame) -> go.Figure:
    fig = go.Figure()
    fig.add_scatter(
        x=[40, 100],
        y=[40, 100],
        name="Calibração perfeita",
        mode="lines",
        line={"color": "rgba(0,0,0,0.35)", "dash": "dot"},
        hoverinfo="skip",
    )
    fig.add_scatter(
        x=calibration["nivel_nominal"],
        y=calibration["cobertura_empirica"],
        name="Cobertura empírica",
        mode="lines+markers",
        line={"color": PALETTE["primary"]},
        hovertemplate="Nominal %{x}%<br>Empírico %{y:.1f}%<extra></extra>",
    )
    fig.update_layout(
        title="Calibração dos intervalos de previsão (conformal leave-one-out)",
        xaxis_title="Nível nominal (%)",
        yaxis_title="Cobertura empírica (%)",
    )
    return _style(fig)


def build_figures(
    history: pd.DataFrame,
    eda: dict[str, pd.DataFrame],
    backtest: pd.DataFrame,
    forecast: pd.DataFrame,
    scenarios: pd.DataFrame,
    calibration: pd.DataFrame,
    selected_model: str,
) -> dict[str, go.Figure]:
    return {
        "history_decomposition": figure_history_decomposition(eda["decomposition"]),
        "forecast_fan": figure_forecast_fan(history, forecast),
        "backtest": figure_backtest(backtest, selected_model),
        "calibration": figure_calibration(calibration),
        "acf_pacf": figure_acf_pacf(eda["acf_pacf"]),
        "scenarios": figure_scenarios(scenarios),
    }


# ---------------------------------------------------------------------------
# Renderização do relatório
# ---------------------------------------------------------------------------
def _brl(value) -> str:
    if value is None or (isinstance(value, float) and not np.isfinite(value)) or pd.isna(value):
        return "—"
    return f"R$ {float(value):,.2f}"


def _pct(value, digits: int = 1) -> str:
    if value is None or (isinstance(value, float) and not np.isfinite(value)) or pd.isna(value):
        return "—"
    return f"{float(value):.{digits}f}%"


def _num(value, digits: int = 3) -> str:
    if value is None or (isinstance(value, float) and not np.isfinite(value)) or pd.isna(value):
        return "—"
    return f"{float(value):,.{digits}f}"


def _cell(value) -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    if value is None or (isinstance(value, float) and not np.isfinite(value)) or pd.isna(value):
        return "—"
    if isinstance(value, float):
        return f"{value:,.4g}"
    return str(value)


def _md_table(frame: pd.DataFrame, formatters: dict[str, Callable] | None = None) -> str:
    formatters = formatters or {}
    headers = list(frame.columns)
    lines = [
        "| " + " | ".join(str(h) for h in headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    for _, row in frame.iterrows():
        cells = [formatters.get(column, _cell)(row[column]) for column in headers]
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def _growth_display(frame: pd.DataFrame) -> pd.DataFrame:
    display = pd.DataFrame(
        {
            "Mês": frame["mes"].astype(str),
            "Receita": frame["receita"].map(_brl),
            "Var. mensal %": frame["variacao_mensal_pct"].map(_pct),
            "Var. anual %": frame["variacao_anual_pct"].map(_pct),
            "Média móvel 3m": frame["media_movel_3m"].map(_brl),
            "Soma móvel 12m": frame["soma_movel_12m"].map(_brl),
            "Participação nos 12m": frame["participacao_12m_pct"].map(_pct),
        }
    )
    return display


def _leaderboard_display(frame: pd.DataFrame) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "Modelo": frame["nome_modelo"],
            "Família": frame["familia"],
            "k": frame["parametros"],
            "Obs": frame["observacoes_backtest"],
            "MAE": frame["mae"].map(_brl),
            "RMSE": frame["rmse"].map(_brl),
            "MAPE %": frame["mape"].map(_pct),
            "sMAPE %": frame["smape"].map(_pct),
            "WAPE %": frame["wape"].map(_pct),
            "MASE": frame["mase"].map(lambda v: _num(v, 3)),
            "Viés %": frame["vies_pct"].map(_pct),
            "Cob. 80%": frame["cobertura_80_pct"].map(_pct),
            "Cob. 95%": frame["cobertura_95_pct"].map(_pct),
            "Largura rel.": frame["largura_relativa_media"].map(lambda v: _num(v, 3)),
            "Guardrails": frame["passou_guardrails"].map(lambda v: "sim" if v else "não"),
            "Selecionado": frame["selecionado"].map(lambda v: "sim" if v else "não"),
        }
    )


def _forecast_display(frame: pd.DataFrame) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "Mês": frame["mes"].astype(str),
            "H": frame["horizonte"],
            "Ano anterior": frame["ano_anterior"].map(_brl),
            "Previsão": frame["previsao"].map(_brl),
            "Var. anual %": frame["variacao_anual_pct"].map(_pct),
            "Var. mensal %": frame["variacao_mensal_pct"].map(_pct),
            "Lim. inf. 80%": frame["limite_inferior_80"].map(_brl),
            "Lim. sup. 80%": frame["limite_superior_80"].map(_brl),
            "Lim. inf. 95%": frame["limite_inferior_95"].map(_brl),
            "Lim. sup. 95%": frame["limite_superior_95"].map(_brl),
            "Largura % do ponto": frame["largura_relativa_95"].map(lambda v: _pct(100 * v)),
        }
    )


def _scenario_display(scenarios: pd.DataFrame) -> pd.DataFrame:
    method_labels = {
        "banda_estatistica": "Banda estatística",
        "premissa_de_crescimento": "Premissa de crescimento",
        "combinado": "Combinado",
    }
    scenario_labels = {"base": "Base", "otimista": "Otimista", "pessimista": "Pessimista"}
    rows = []
    for (scenario, method), group in scenarios.groupby(["cenario", "metodo"], sort=False):
        group = group.sort_values("horizonte")
        monthly = {pd.Timestamp(m).strftime("%b"): v for m, v in zip(group["mes"], group["valor"])}
        rows.append(
            {
                "Cenário": scenario_labels.get(scenario, scenario.capitalize()),
                "Método": method_labels.get(method, method),
                **{month: _brl(value) for month, value in monthly.items()},
                "Total 3 meses": _brl(group["valor"].sum()),
                "Premissa": group["premissa"].iloc[0],
            }
        )
    return pd.DataFrame(rows)


def _dm_display(frame: pd.DataFrame) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "Modelo rival": frame["nome_modelo"],
            "Pares": frame["n_pares"],
            "Dif. média de perda (R$)": frame["diferenca_perda_media"].map(_brl),
            "Estatística DM": frame["dm_estatistica"].map(lambda v: _num(v, 3)),
            "p-valor": frame["p_valor"].map(lambda v: _num(v, 3)),
            "Conclusão": frame["conclusao"],
        }
    )


def _calibration_display(frame: pd.DataFrame) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "Nível nominal %": frame["nivel_nominal"],
            "Empírico %": frame["cobertura_empirica"].map(_pct),
            "Lacuna de calibração (pp)": frame["erro_calibracao"].map(lambda v: _num(v, 1)),
            "Largura média": frame["largura_absoluta_media"].map(_brl),
            "Largura rel.": frame["largura_relativa_media"].map(lambda v: _num(v, 3)),
            "Obs": frame["observacoes"],
        }
    )


def render_markdown_report(frames: dict) -> str:
    """Renderiza o relatório analítico completo em Markdown a partir dos frames montados."""
    history = frames["history"]
    forecast = frames["forecast"]
    leaderboard = frames["leaderboard"]
    selected = leaderboard[leaderboard["selecionado"]].iloc[0]
    total = float(forecast["previsao"].sum())
    generated = frames["generated_at"].strftime("%Y-%m-%d %H:%M UTC")
    lines: list[str] = []
    lines.append("# Previsão de faturamento de três meses — relatório analítico")
    lines.append("")
    lines.append(
        f"Gerado em {generated} · data de referência {REFERENCE_DATE} · "
        f"histórico {history['mes'].min():%Y-%m} → {history['mes'].max():%Y-%m} "
        f"({len(history)} observações mensais)."
    )
    lines.append("")
    lines.append("## 1. Resumo executivo")
    lines.append("")
    lines.append(
        f"- **Modelo selecionado:** {selected['nome_modelo']} (`{selected['modelo']}`), "
        f"escolhido pelo menor WAPE entre os candidatos que passam nos guardrails."
    )
    lines.append(
        f"- **Total previsto para três meses:** {_brl(total)} "
        f"({_brl(forecast['previsao'].iloc[0])} / {_brl(forecast['previsao'].iloc[1])} / "
        f"{_brl(forecast['previsao'].iloc[2])})."
    )
    lines.append(
        f"- **Acurácia no backtest (selecionado):** WAPE {_pct(selected['wape'])}, "
        f"MAPE {_pct(selected['mape'])}, MASE {_num(selected['mase'], 3)}, "
        f"viés {_pct(selected['vies_pct'])}, cobertura 80% {_pct(selected['cobertura_80_pct'])}."
    )
    bootstrap = frames["bootstrap"]
    low = bootstrap.loc[bootstrap["quantil"] == "P05", "total_3m"].iloc[0]
    high = bootstrap.loc[bootstrap["quantil"] == "P95", "total_3m"].iloc[0]
    lines.append(
        f"- **Faixa P05–P95 do total de três meses:** {_brl(low)} – {_brl(high)} "
        f"(bootstrap de resíduos com semente fixa, {BOOTSTRAP_DRAWS} amostragens)."
    )
    lines.append("")
    lines.append(
        "> Há apenas 24 observações mensais (dois ciclos sazonais). Trate isto como um insumo "
        "de planejamento com incerteza explícita, não como meta de vendas."
    )
    lines.append("")

    lines.append("## 2. Metodologia")
    lines.append("")
    lines.append(
        "- **Série:** receita líquida mensal de `gold.receita_mensal` (mesma fonte da previsão "
        "de produção em `gold.forecast_faturamento_3m`)."
    )
    lines.append(
        "- **Modelos:** seis baselines transparentes reaproveitados sem alteração de "
        "`rota_perfume.forecast` mais sete adições defensáveis para amostra pequena "
        "(seasonal-naive com crescimento, decomposição clássica + tendência linear, Holt "
        "amortecido sobre a série dessazonalizada, o método Theta, uma tendência de Fourier "
        "com dois harmônicos, um ensemble por mediana do subconjunto robusto e uma regressão "
        "Ridge sobre regressores exógenos — tendência linear, dois pares anuais de Fourier, um "
        "indicador de mês de pico do setor (abril/junho/outubro), a contagem de dias úteis do "
        "mês e o valor de pipeline de CRM aberto no mês anterior)."
    )
    lines.append(
        "- **Backtest:** origem móvel com janela expansível, primeira origem em 12 meses, "
        "horizontes 1–3 — 33 previsões fora da amostra por modelo, esquema idêntico ao do "
        "módulo base."
    )
    lines.append(
        "- **Seleção:** menor WAPE entre os modelos que passam nos guardrails "
        "(MASE ≤ 1, |viés| ≤ 12%, cobertura 80% ≥ 50%); recua para o ensemble por mediana e, "
        "então, para o seasonal-naive."
    )
    lines.append(
        "- **Comparação de modelos:** um teste de Diebold–Mariano par a par (perda por erro "
        "absoluto, variância de longo prazo de Bartlett, correção de amostra pequena de "
        "Harvey–Leybourne–Newbold) verifica se a vantagem do modelo selecionado sobre cada "
        "rival é estatisticamente real."
    )
    lines.append(
        "- **Intervalos de previsão:** conformal por partição, por horizonte, sobre os "
        "resíduos de backtest do modelo selecionado. Com ~10 resíduos por horizonte o nível "
        "95% satura, então a banda de 95% fica perto do pior erro de backtest e a cobertura é "
        "aproximada; a tabela de calibração reporta a cobertura empírica em cada nível nominal."
    )
    lines.append("")

    sections = [
        ("3. Receita mensal histórica e crescimento", _growth_display(frames["eda"]["growth"])),
        ("4. Estatísticas descritivas da série", _summary_display(frames["eda"]["summary"])),
        (
            "5. Componentes da decomposição sazonal",
            _decomposition_display(frames["eda"]["decomposition"]),
        ),
        (
            "6. Perfil dos fatores sazonais",
            _seasonal_profile_display(frames["eda"]["seasonal_profile"]),
        ),
        ("7. Diagnósticos de autocorrelação", _acf_display(frames["eda"]["acf_pacf"])),
        (
            "8. Testes de estacionariedade (indicativos)",
            _stationarity_display(frames["eda"]["stationarity"]),
        ),
        ("9. Ranking de modelos (geral)", _leaderboard_display(leaderboard)),
        ("10. Ranking de modelos por horizonte", _horizon_display(frames["leaderboard_horizon"])),
        (
            "11. Comparação de modelos (Diebold–Mariano vs. selecionado)",
            _dm_display(frames["dm"]),
        ),
        (
            "12. Backtest de origem móvel do modelo selecionado",
            _backtest_display(frames["backtest"], selected["modelo"]),
        ),
        ("13. Previsão de três meses", _forecast_display(forecast)),
        (
            "14. Calibração dos intervalos de previsão",
            _calibration_display(frames["calibration"]),
        ),
        ("15. Reconciliação da previsão", _reconciliation_display(frames["reconciliation"])),
        ("16. Tabela de cenários", _scenario_display(frames["scenarios"])),
        ("17. Distribuição do total de três meses (bootstrap)", _bootstrap_display(bootstrap)),
        ("18. Previsão avançada vs. modelo base", _comparison_display(frames["comparison"])),
    ]
    for title, table in sections:
        lines.append(f"## {title}")
        lines.append("")
        lines.append(_md_table(table))
        lines.append("")

    lines.append("## 19. Limitações")
    lines.append("")
    for note in _LIMITATIONS:
        lines.append(f"- {note}")
    lines.append("")
    return "\n".join(lines)


_LIMITATIONS = (
    (
        "Apenas 24 observações mensais (dois ciclos sazonais): cada estimativa sazonal por mês "
        "calendário é a média de dois pontos; Holt-Winters de 12 estados e SARIMA sazonal não "
        "são identificáveis e ficam deliberadamente de fora."
    ),
    (
        "O único direcionador exógeno é o pipeline de CRM. O valor de pipeline aberto antecede "
        "a receita em cerca de um mês (ciclo ≈ 36 dias), então o regressor é imputado pela sua "
        "média além do horizonte 1 e o modelo exógeno se apoia em tendência e sazonalidade nos "
        "horizontes 2–3. Campanhas de marketing, mudanças de preço, inflação, demanda macro e "
        "churn de carteira/vendedor continuam não modelados, e uma quebra estrutural não seria "
        "antecipada."
    ),
    (
        "Os p-valores de Diebold–Mariano usam uma aproximação normal sobre 33 pontos de "
        "backtest sobrepostos; como os testes ADF/KPSS, são indicativos, não confirmatórios."
    ),
    (
        "Os intervalos de previsão são livres de distribuição, mas aproximados: ~10 resíduos "
        "por horizonte, o nível 95% satura no pior erro de backtest e a permutabilidade dos "
        "resíduos é questionável sob tendência."
    ),
    (
        "Os meses de 2024-09 e 2024-10 são mantidos (volume de pedidos ~2x e depois ~0,5x do "
        "normal); eles afetam as primeiras origens do backtest e as colunas de variação anual."
    ),
    "É um insumo de planejamento com incerteza explícita, não uma meta de vendas ou um compromisso.",
)


def _summary_display(frame: pd.DataFrame) -> pd.DataFrame:
    currency_metrics = {
        "media",
        "mediana",
        "desvio_padrao",
        "minimo",
        "maximo",
        "ultimo_valor",
        "soma_12m",
        "soma_12m_anterior",
    }

    def render(row):
        if not np.isfinite(row["valor"]):
            return "—"
        if row["metrica"] in currency_metrics:
            return _brl(row["valor"])
        if row["metrica"].endswith("_pct"):
            return _pct(row["valor"])
        return _num(row["valor"], 3)

    return pd.DataFrame(
        {
            "Métrica": frame["metrica"],
            "Valor": [render(row) for _, row in frame.iterrows()],
            "Detalhe": frame["detalhe"],
        }
    )


def _decomposition_display(frame: pd.DataFrame) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "Mês": frame["mes"].astype(str),
            "Mês calend.": frame["mes_calendario"],
            "Observado": frame["observado"].map(_brl),
            "Tendência": frame["tendencia"].map(_brl),
            "Sazonal (mult.)": frame["sazonal_multiplicativo"].map(lambda v: _num(v, 3)),
            "Sazonal (adit.)": frame["sazonal_aditivo"].map(_brl),
            "Resíduo": frame["residuo"].map(_brl),
            "Resíduo z": frame["residuo_z"].map(lambda v: _num(v, 2)),
            "Outlier": frame["outlier"].map(lambda v: "sim" if v else "não"),
        }
    )


def _seasonal_profile_display(frame: pd.DataFrame) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "Mês calend.": frame["mes_calendario"],
            "Fator mult.": frame["sazonal_multiplicativo"].map(lambda v: _num(v, 3)),
            "Fator adit.": frame["sazonal_aditivo"].map(_brl),
            "Sem tendência A1": frame["detrended_ano1"].map(lambda v: _num(v, 3)),
            "Sem tendência A2": frame["detrended_ano2"].map(lambda v: _num(v, 3)),
            "Dispersão": frame["dispersao"].map(lambda v: _num(v, 3)),
        }
    )


def _acf_display(frame: pd.DataFrame) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "Lag": frame["lag"],
            "ACF": frame["acf"].map(lambda v: _num(v, 3)),
            "±banda": frame["acf_banda"].map(lambda v: _num(v, 3)),
            "PACF": frame["pacf"].map(lambda v: _num(v, 3)),
            "Significativo": frame["significativo"].map(lambda v: "sim" if v else "não"),
        }
    )


def _stationarity_display(frame: pd.DataFrame) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "Teste": frame["teste"],
            "Especificação": frame["especificacao"],
            "Estatística": frame["estatistica"].map(lambda v: _num(v, 3)),
            "1%": frame["critico_1pct"].map(lambda v: _num(v, 3)),
            "5%": frame["critico_5pct"].map(lambda v: _num(v, 3)),
            "10%": frame["critico_10pct"].map(lambda v: _num(v, 3)),
            "Conclusão": frame["conclusao"],
        }
    )


def _horizon_display(frame: pd.DataFrame) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "Modelo": frame["nome_modelo"],
            "H": frame["horizonte"],
            "Obs": frame["observacoes"],
            "MAE": frame["mae"].map(_brl),
            "RMSE": frame["rmse"].map(_brl),
            "WAPE %": frame["wape"].map(_pct),
            "MASE": frame["mase"].map(lambda v: _num(v, 3)),
            "Viés %": frame["vies_pct"].map(_pct),
        }
    )


def _backtest_display(backtest: pd.DataFrame, selected_model: str) -> pd.DataFrame:
    selected = backtest[backtest["modelo"] == selected_model].sort_values(
        ["mes_previsto", "horizonte"]
    )
    return pd.DataFrame(
        {
            "Corte": selected["data_corte"].astype(str),
            "Mês previsto": selected["mes_previsto"].astype(str),
            "H": selected["horizonte"],
            "Realizado": selected["realizado"].map(_brl),
            "Previsto": selected["previsto"].map(_brl),
            "Erro": selected["erro"].map(_brl),
            "Erro abs. %": (selected["erro_percentual_absoluto"] * 100).map(_pct),
            "Dentro 80%": selected["dentro_80"].map(lambda v: "sim" if v else "não"),
            "Dentro 95%": selected["dentro_95"].map(lambda v: "sim" if v else "não"),
        }
    )


def _reconciliation_display(frame: pd.DataFrame) -> pd.DataFrame:
    def render(row):
        if row["componente"].endswith("_pct"):
            return _pct(row["valor"])
        return _brl(row["valor"])

    return pd.DataFrame(
        {
            "Componente": frame["componente"],
            "Valor": [render(row) for _, row in frame.iterrows()],
            "Detalhe": frame["detalhe"],
        }
    )


def _bootstrap_display(frame: pd.DataFrame) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "Quantil": frame["quantil"],
            "Total 3 meses": frame["total_3m"].map(_brl),
            "vs. base %": frame["vs_base_pct"].map(_pct),
        }
    )


def _comparison_display(frame: pd.DataFrame) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "Mês": frame["mes"].astype(str),
            "Previsão base": frame["base"].map(_brl),
            "Previsão avançada": frame["avancado"].map(_brl),
            "Diferença": frame["diferenca"].map(_brl),
            "Diferença %": frame["diferenca_pct"].map(_pct),
        }
    )


def render_html_report(frames: dict, figures: dict[str, go.Figure]) -> str:
    """Renderiza um acompanhante HTML interativo e autocontido do relatório Markdown."""
    blocks: list[str] = []
    first = True
    order = [
        "history_decomposition",
        "forecast_fan",
        "backtest",
        "calibration",
        "acf_pacf",
        "scenarios",
    ]
    titles = {
        "history_decomposition": "Histórico &amp; decomposição",
        "forecast_fan": "Gráfico de leque da previsão",
        "backtest": "Backtest do modelo selecionado",
        "calibration": "Calibração dos intervalos de previsão",
        "acf_pacf": "Autocorrelação",
        "scenarios": "Faixa de cenários",
    }
    for key in order:
        blocks.append(f"<h2>{titles[key]}</h2>")
        blocks.append(
            figures[key].to_html(
                full_html=False,
                include_plotlyjs="inline" if first else False,
                default_height="420px",
            )
        )
        first = False
    markdown = render_markdown_report(frames)
    table_html = _markdown_tables_to_html(markdown)
    generated = frames["generated_at"].strftime("%Y-%m-%d %H:%M UTC")
    return _HTML_TEMPLATE.format(generated=generated, figures="\n".join(blocks), tables=table_html)


def _markdown_tables_to_html(markdown: str) -> str:
    html_lines: list[str] = []
    rows: list[list[str]] = []

    def flush() -> None:
        if not rows:
            return
        header, *body = rows
        html_lines.append("<table><thead><tr>")
        html_lines.extend(f"<th>{cell}</th>" for cell in header)
        html_lines.append("</tr></thead><tbody>")
        for line in body:
            if set("".join(line)) <= {"-", " "}:
                continue
            html_lines.append("<tr>" + "".join(f"<td>{cell}</td>" for cell in line) + "</tr>")
        html_lines.append("</tbody></table>")
        rows.clear()

    for raw in markdown.splitlines():
        line = raw.strip()
        if line.startswith("|") and line.endswith("|"):
            rows.append([cell.strip() for cell in line.strip("|").split("|")])
            continue
        flush()
        if line.startswith("## "):
            html_lines.append(f"<h2>{line[3:]}</h2>")
        elif line.startswith("# "):
            html_lines.append(f"<h1>{line[2:]}</h1>")
        elif line.startswith("> "):
            html_lines.append(f"<blockquote>{line[2:]}</blockquote>")
        elif line.startswith("- "):
            html_lines.append(f"<p>• {line[2:]}</p>")
        elif line:
            html_lines.append(f"<p>{line}</p>")
    flush()
    return "\n".join(html_lines)


_HTML_TEMPLATE = """<!doctype html>
<html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Rota do Perfume — Análise da previsão de faturamento</title>
<style>
 body {{ font-family: -apple-system, Segoe UI, Roboto, sans-serif; margin: 0 auto;
        max-width: 1040px; padding: 24px; color: #1a1a1a; }}
 h1 {{ font-size: 1.6rem; }} h2 {{ font-size: 1.15rem; margin-top: 2rem; }}
 table {{ border-collapse: collapse; width: 100%; font-size: 0.82rem; margin: 0.5rem 0 1.5rem; }}
 th, td {{ border: 1px solid #d9d9d9; padding: 4px 8px; text-align: right; }}
 th:first-child, td:first-child {{ text-align: left; }}
 thead th {{ background: #f2f6f9; }}
 blockquote {{ border-left: 3px solid #0072B2; margin: 1rem 0; padding: 0.25rem 0.9rem;
              background: #f6f9fb; }}
 tbody tr:nth-child(even) {{ background: #fafafa; }}
</style></head><body>
<h1>Rota do Perfume — Análise da previsão de faturamento de três meses</h1>
<p>Gerado em {generated}. Gráficos interativos seguidos das tabelas analíticas completas.</p>
{figures}
{tables}
</body></html>
"""


# ---------------------------------------------------------------------------
# Materialização
# ---------------------------------------------------------------------------
TABLE_COMMENTS: dict[str, str] = {
    "forecast_faturamento_avancado_3m": (
        "Previsão avançada de receita líquida de três meses com intervalos de previsão "
        "conformais por partição, comparação com o ano anterior e taxas de crescimento."
    ),
    "forecast_faturamento_avancado_modelos": (
        "Métricas de erro de backtest comparáveis, cobertura dos intervalos e guardrails "
        "de seleção para cada modelo candidato da previsão avançada."
    ),
    "forecast_faturamento_avancado_modelos_horizonte": (
        "Métricas de erro do backtest da previsão avançada quebradas por horizonte de previsão."
    ),
    "forecast_faturamento_avancado_backtest": (
        "Previsões de origem móvel para cada candidato avançado com flags de cobertura "
        "conformal leave-one-out; nenhuma observação prevê o próprio mês ou um mês futuro."
    ),
    "forecast_faturamento_avancado_decomposicao": (
        "Decomposição sazonal clássica da receita líquida mensal: tendência por média "
        "móvel, fatores sazonais multiplicativos e aditivos, resíduo e flags de outlier."
    ),
    "forecast_faturamento_avancado_cenarios": (
        "Cenários de receita de três meses base, otimista e pessimista sob os métodos "
        "de banda estatística, premissa de crescimento e combinado."
    ),
    "forecast_faturamento_avancado_dm": (
        "Teste par a par de Diebold-Mariano do modelo selecionado contra cada rival no "
        "backtest de origem móvel: perda por erro absoluto, variância de longo prazo de "
        "Bartlett, correção de Harvey-Leybourne-Newbold, p-valor por aproximação normal."
    ),
    "forecast_faturamento_avancado_calibragem": (
        "Cobertura nominal versus empírica dos intervalos conformais leave-one-out do "
        "modelo selecionado, agregada por horizonte, com a largura média do intervalo."
    ),
}

COLUMN_COMMENTS: dict[str, dict[str, str]] = {
    "forecast_faturamento_avancado_3m": {
        "mes": "Primeiro dia do mês previsto.",
        "horizonte": "Número de meses após o último mês observado.",
        "modelo": "Identificador estável do modelo de previsão selecionado.",
        "nome_modelo": "Nome legível do modelo selecionado.",
        "previsao": "Previsão pontual da receita líquida.",
        "ano_anterior": "Receita líquida observada no mesmo mês calendário um ano antes.",
        "variacao_anual_pct": "Previsão pontual frente ao mês do ano anterior, em porcentagem.",
        "variacao_mensal_pct": "Previsão pontual frente ao mês anterior, em porcentagem.",
        "limite_inferior_80": "Limite inferior do intervalo de previsão conformal por partição de 80%.",
        "limite_superior_80": "Limite superior do intervalo de previsão conformal por partição de 80%.",
        "limite_inferior_95": "Limite inferior do intervalo de previsão conformal por partição de 95%.",
        "limite_superior_95": "Limite superior do intervalo de previsão conformal por partição de 95%.",
        "largura_relativa_95": "Largura do intervalo de 95% dividida pela previsão pontual.",
        "metodo_intervalo": "Método usado para construir os intervalos de previsão.",
        "_referencia": "Data de referência de negócio usada para produzir a previsão.",
        "_gerado_em": "Timestamp UTC de quando a previsão foi gerada.",
    },
    "forecast_faturamento_avancado_modelos": {
        "modelo": "Identificador estável do modelo candidato.",
        "nome_modelo": "Nome legível do modelo.",
        "familia": "Agrupamento por família de modelo.",
        "parametros": "Número aproximado de parâmetros estimados.",
        "observacoes_backtest": "Número de previsões de origem móvel avaliadas.",
        "mae": "Erro absoluto médio em unidades monetárias.",
        "rmse": "Raiz do erro quadrático médio em unidades monetárias.",
        "mape": "Erro percentual absoluto médio, em porcentagem.",
        "smape": "Erro percentual absoluto médio simétrico, em porcentagem.",
        "wape": "Erro percentual absoluto ponderado, em porcentagem.",
        "mase": "Erro absoluto escalado médio contra o seasonal naive de todo o histórico.",
        "vies_pct": "Viés agregado de previsão com sinal, em porcentagem.",
        "cobertura_80_pct": "Parcela dos intervalos leave-one-out de 80% que contiveram o realizado.",
        "cobertura_95_pct": "Parcela dos intervalos leave-one-out de 95% que contiveram o realizado.",
        "largura_relativa_media": "Largura média do intervalo de 80% dividida pelo valor realizado.",
        "passou_guardrails": "Se o modelo passou nos guardrails de seleção.",
        "selecionado": "Indica o modelo escolhido para a previsão publicada.",
        "_referencia": "Data de referência de negócio usada para a análise.",
        "_gerado_em": "Timestamp UTC de quando a comparação de modelos foi gerada.",
    },
    "forecast_faturamento_avancado_modelos_horizonte": {
        "modelo": "Identificador estável do modelo candidato.",
        "nome_modelo": "Nome legível do modelo.",
        "horizonte": "Horizonte de previsão em meses.",
        "observacoes": "Número de previsões de origem móvel neste horizonte.",
        "mae": "Erro absoluto médio em unidades monetárias.",
        "rmse": "Raiz do erro quadrático médio em unidades monetárias.",
        "wape": "Erro percentual absoluto ponderado, em porcentagem.",
        "mase": "Erro absoluto escalado médio contra o seasonal naive de todo o histórico.",
        "vies_pct": "Viés agregado de previsão com sinal, em porcentagem.",
        "_referencia": "Data de referência de negócio usada para a análise.",
        "_gerado_em": "Timestamp UTC de quando a quebra foi gerada.",
    },
    "forecast_faturamento_avancado_backtest": {
        "modelo": "Identificador estável do modelo candidato.",
        "data_corte": "Último mês visível ao modelo para esta previsão de backtest.",
        "mes_previsto": "Mês histórico previsto sem usar observações futuras.",
        "horizonte": "Horizonte de previsão em meses.",
        "realizado": "Receita líquida observada para o mês previsto.",
        "previsto": "Previsão de receita fora da amostra.",
        "erro": "Receita observada menos a receita prevista.",
        "erro_absoluto": "Erro absoluto de previsão.",
        "erro_percentual_absoluto": "Erro absoluto dividido pela receita observada.",
        "limite_inferior_80": "Limite inferior conformal leave-one-out de 80% para esta previsão.",
        "limite_superior_80": "Limite superior conformal leave-one-out de 80% para esta previsão.",
        "dentro_80": "Se o realizado caiu dentro do intervalo leave-one-out de 80%.",
        "dentro_95": "Se o realizado caiu dentro do intervalo leave-one-out de 95%.",
        "_referencia": "Data de referência de negócio usada para a análise.",
        "_gerado_em": "Timestamp UTC de quando o backtest foi gerado.",
    },
    "forecast_faturamento_avancado_decomposicao": {
        "mes": "Primeiro dia do mês.",
        "indice": "Posição do mês no histórico (base zero).",
        "mes_calendario": "Número do mês calendário (1-12).",
        "observado": "Receita líquida observada.",
        "tendencia": "Tendência por média móvel centrada de 12 meses, estendida linearmente nas bordas.",
        "sazonal_multiplicativo": "Fator sazonal multiplicativo do mês calendário.",
        "sazonal_aditivo": "Fator sazonal aditivo do mês calendário.",
        "residuo": "Observado menos tendência menos fator sazonal aditivo.",
        "residuo_z": "Resíduo padronizado.",
        "outlier": "Sinalizado quando o resíduo ou o crescimento mês a mês é extremo.",
        "_referencia": "Data de referência de negócio usada para a análise.",
        "_gerado_em": "Timestamp UTC de quando a decomposição foi gerada.",
    },
    "forecast_faturamento_avancado_cenarios": {
        "cenario": "Nome do cenário: base, otimista ou pessimista.",
        "metodo": "Método do cenário: banda estatística, premissa de crescimento ou combinado.",
        "mes": "Primeiro dia do mês previsto.",
        "horizonte": "Número de meses após o último mês observado.",
        "valor": "Valor de receita do cenário para o mês.",
        "premissa": "Descrição legível da premissa do cenário.",
        "_referencia": "Data de referência de negócio usada para a análise.",
        "_gerado_em": "Timestamp UTC de quando os cenários foram gerados.",
    },
    "forecast_faturamento_avancado_dm": {
        "modelo": "Identificador estável do modelo rival comparado com o modelo selecionado.",
        "nome_modelo": "Nome legível do modelo rival.",
        "n_pares": "Número de pontos de backtest de origem móvel alinhados na comparação.",
        "perda": "Função de perda usada no teste (erro absoluto).",
        "diferenca_perda_media": "Perda média do selecionado menos a do rival; negativa favorece o selecionado.",
        "dm_estatistica": "Estatística de Diebold-Mariano com correção de Harvey-Leybourne-Newbold.",
        "p_valor": "P-valor bilateral por aproximação normal; indicativo para amostra pequena.",
        "conclusao": "Veredito em linguagem simples ao nível de 5% com a ressalva de amostra pequena.",
        "_referencia": "Data de referência de negócio usada para a análise.",
        "_gerado_em": "Timestamp UTC de quando o teste foi gerado.",
    },
    "forecast_faturamento_avancado_calibragem": {
        "nivel_nominal": "Nível nominal do intervalo de previsão, em porcentagem.",
        "cobertura_empirica": "Parcela dos intervalos conformais que contiveram o realizado, em porcento.",
        "erro_calibracao": "Nível nominal menos cobertura empírica, em pontos percentuais.",
        "largura_absoluta_media": "Largura média do intervalo em unidades monetárias neste nível.",
        "largura_relativa_media": "Largura média do intervalo dividida pelo valor realizado.",
        "observacoes": "Número de pontos de backtest agregados sobre os horizontes.",
        "metodo": "Método de construção do intervalo (conformal por partição leave-one-out).",
        "_referencia": "Data de referência de negócio usada para a análise.",
        "_gerado_em": "Timestamp UTC de quando a tabela de calibração foi gerada.",
    },
}


def materialize(frames: dict) -> None:
    """Grava as tabelas gold da previsão avançada com comentários completos de tabela e coluna."""
    payload = {
        "forecast_faturamento_avancado_3m": frames["forecast"],
        "forecast_faturamento_avancado_modelos": frames["leaderboard"],
        "forecast_faturamento_avancado_modelos_horizonte": frames["leaderboard_horizon"],
        "forecast_faturamento_avancado_backtest": frames["backtest"],
        "forecast_faturamento_avancado_decomposicao": frames["eda"]["decomposition"],
        "forecast_faturamento_avancado_cenarios": frames["scenarios"],
        "forecast_faturamento_avancado_dm": frames["dm"],
        "forecast_faturamento_avancado_calibragem": frames["calibration"],
    }
    with connection() as con:
        initialize(con)
        for table, frame in payload.items():
            _materialize(con, table, frame, TABLE_COMMENTS[table], COLUMN_COMMENTS[table])


# ---------------------------------------------------------------------------
# Payload JSON
# ---------------------------------------------------------------------------
def _json_records(frame: pd.DataFrame) -> list[dict]:
    """Frame -> lista de dicts seguros para JSON (datas como ISO, NaN/inf como null)."""
    safe = frame.copy()
    for column in safe.columns:
        if pd.api.types.is_datetime64_any_dtype(safe[column]):
            safe[column] = safe[column].map(
                lambda value: None if pd.isna(value) else pd.Timestamp(value).isoformat()
            )
        elif safe[column].dtype == object:
            safe[column] = safe[column].map(
                lambda value: value.isoformat() if hasattr(value, "isoformat") else value
            )
    return json.loads(safe.to_json(orient="records"))


def build_payload(frames: dict) -> dict:
    """Monta o payload legível por máquina gravado em ``docs/forecast-analysis.json``."""
    history = frames["history"]
    leaderboard = frames["leaderboard"]
    backtest = frames["backtest"]
    selected_model = str(leaderboard.loc[leaderboard["selecionado"], "modelo"].iloc[0])
    selected_backtest = backtest[backtest["modelo"] == selected_model].sort_values(
        ["mes_previsto", "horizonte"]
    )
    return {
        "gerado_em": frames["generated_at"].strftime("%Y-%m-%dT%H:%M:%SZ"),
        "referencia": str(REFERENCE_DATE),
        "resumo": frames["resumo"],
        "historia": [
            {"mes": pd.Timestamp(month).strftime("%Y-%m-%d"), "receita": float(revenue)}
            for month, revenue in zip(history["mes"], history["receita"], strict=True)
        ],
        "forecast": _json_records(frames["forecast"]),
        "leaderboard": _json_records(leaderboard),
        "leaderboard_horizonte": _json_records(frames["leaderboard_horizon"]),
        "diebold_mariano": _json_records(frames["dm"]),
        "calibragem": _json_records(frames["calibration"]),
        "cenarios": _json_records(frames["scenarios"]),
        "reconciliacao": _json_records(frames["reconciliation"]),
        "bootstrap": _json_records(frames["bootstrap"]),
        "backtest_selecionado": [
            {
                "mes_previsto": pd.Timestamp(row["mes_previsto"]).strftime("%Y-%m-%d"),
                "horizonte": int(row["horizonte"]),
                "realizado": float(row["realizado"]),
                "previsto": float(row["previsto"]),
            }
            for _, row in selected_backtest.iterrows()
        ],
        "tabelas": {
            "forecast": _json_records(_forecast_display(frames["forecast"])),
            "leaderboard": _json_records(_leaderboard_display(leaderboard)),
            "diebold_mariano": _json_records(_dm_display(frames["dm"])),
            "calibragem": _json_records(_calibration_display(frames["calibration"])),
            "cenarios": _json_records(_scenario_display(frames["scenarios"])),
            "reconciliacao": _json_records(_reconciliation_display(frames["reconciliation"])),
        },
    }


# ---------------------------------------------------------------------------
# Orquestrador
# ---------------------------------------------------------------------------
def build_forecast_analysis(*, write_tables: bool = True, write_report: bool = True) -> dict:
    """Roda a análise avançada completa de previsão.

    Retorna um dict com as métricas de resumo, cada frame intermediário em
    ``frames`` e os relatórios renderizados em ``relatorio_md`` /
    ``relatorio_html``.
    """
    generated_at = datetime.now(UTC)
    history = load_revenue_history()
    models = candidate_models(history)
    backtest = rolling_origin_backtest(history, models, generated_at)
    leaderboard = score_models(backtest, history, generated_at)
    leaderboard_horizon = score_models_by_horizon(backtest, history, generated_at)
    selected_model = str(leaderboard.loc[leaderboard["selecionado"], "modelo"].iloc[0])
    forecast = build_forecast(history, backtest, leaderboard, generated_at)
    scenarios = build_scenarios(history, forecast, generated_at)
    bootstrap = bootstrap_total(forecast, backtest, selected_model)
    eda = run_eda(history, generated_at)
    reconciliation = reconciliation_table(history, forecast)
    comparison = comparison_table(forecast)
    dm = diebold_mariano_table(backtest, selected_model, generated_at)
    calibration = calibration_table(backtest, selected_model, generated_at)

    frames = {
        "history": history,
        "backtest": backtest,
        "leaderboard": leaderboard,
        "leaderboard_horizon": leaderboard_horizon,
        "forecast": forecast,
        "scenarios": scenarios,
        "bootstrap": bootstrap,
        "eda": eda,
        "reconciliation": reconciliation,
        "comparison": comparison,
        "dm": dm,
        "calibration": calibration,
        "generated_at": generated_at,
    }

    if write_tables:
        materialize(frames)

    selected = leaderboard.loc[leaderboard["selecionado"]].iloc[0]
    frames["resumo"] = {
        "modelo": selected_model,
        "nome_modelo": str(selected["nome_modelo"]),
        "meses": len(forecast),
        "previsao_total": float(forecast["previsao"].sum()),
        "wape": float(selected["wape"]),
        "mase": float(selected["mase"]),
        "cobertura_80": float(selected["cobertura_80_pct"]),
    }

    report_md = render_markdown_report(frames)
    figures = build_figures(
        history, eda, backtest, forecast, scenarios, calibration, selected_model
    )
    report_html = render_html_report(frames, figures)
    payload = build_payload(frames)
    frames["relatorio_md"] = report_md
    frames["relatorio_html"] = report_html
    frames["payload"] = payload

    if write_report:
        REPORT_MD_PATH.parent.mkdir(parents=True, exist_ok=True)
        REPORT_MD_PATH.write_text(report_md, encoding="utf-8")
        REPORT_HTML_PATH.write_text(report_html, encoding="utf-8")
        REPORT_JSON_PATH.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )

    return frames


def main() -> None:
    result = build_forecast_analysis()
    print(result["resumo"])


if __name__ == "__main__":
    main()
