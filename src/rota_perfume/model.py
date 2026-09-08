from __future__ import annotations

from datetime import UTC, datetime

import mlflow
import mlflow.sklearn
import numpy as np
import pandas as pd
from mlflow import MlflowClient
from sklearn.calibration import CalibratedClassifierCV
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.inspection import permutation_importance
from sklearn.metrics import brier_score_loss, roc_auc_score
from sklearn.model_selection import StratifiedKFold, cross_val_predict, train_test_split

from .config import FEATURE_COLUMNS, MLFLOW_ARTIFACTS, MLFLOW_DB, PROJECT_ROOT
from .database import connection


def _tracking_uri() -> str:
    return f"sqlite:///{MLFLOW_DB.as_posix()}"


def _remove_empty_default_artifact_dir() -> None:
    default_artifact_dir = PROJECT_ROOT / "mlruns"
    if default_artifact_dir.is_dir() and not any(default_artifact_dir.iterdir()):
        default_artifact_dir.rmdir()


def _set_experiment() -> None:
    name = "rotaperfume-local"
    client = MlflowClient(tracking_uri=_tracking_uri(), registry_uri=_tracking_uri())
    experiment = client.get_experiment_by_name(name)
    if experiment is None:
        experiment_id = client.create_experiment(
            name,
            artifact_location=MLFLOW_ARTIFACTS.resolve().as_uri(),
        )
    else:
        experiment_id = experiment.experiment_id
    mlflow.set_experiment(experiment_id=experiment_id)
    _remove_empty_default_artifact_dir()


def train_model() -> dict[str, float | int | str]:
    with connection(read_only=True) as con:
        train = con.execute("SELECT * FROM gold.features_treino ORDER BY cliente_id").fetchdf()
        current = con.execute("SELECT * FROM gold.features_cliente ORDER BY cliente_id").fetchdf()
    x = train[FEATURE_COLUMNS].astype(float)
    current_features = current[FEATURE_COLUMNS].astype(float)
    y = train["comprou_em_7d"].astype(int)
    x_train, x_holdout, y_train, y_holdout = train_test_split(
        x, y, test_size=0.25, random_state=42, stratify=y
    )
    baselines = {
        "auc_recencia": roc_auc_score(y_holdout, -x_holdout["recencia_dias"]),
        "auc_valor": roc_auc_score(y_holdout, x_holdout["valor_total"]),
        "auc_atraso": roc_auc_score(y_holdout, x_holdout["atraso_relativo"].fillna(0)),
    }
    raw_model = HistGradientBoostingClassifier(random_state=42)
    raw_model.fit(x_train, y_train)
    raw_holdout_score = raw_model.predict_proba(x_holdout)[:, 1]
    model = CalibratedClassifierCV(
        HistGradientBoostingClassifier(random_state=42), method="sigmoid", cv=5
    )
    model.fit(x_train, y_train)
    holdout_score = model.predict_proba(x_holdout)[:, 1]
    auc = roc_auc_score(y_holdout, holdout_score)
    brier = brier_score_loss(y_holdout, holdout_score)
    raw_brier = brier_score_loss(y_holdout, raw_holdout_score)
    calibration_gap = abs(float(holdout_score.mean()) - float(y_holdout.mean()))
    cv = StratifiedKFold(n_splits=5, shuffle=True, random_state=42)
    oof = cross_val_predict(
        CalibratedClassifierCV(
            HistGradientBoostingClassifier(random_state=42), method="sigmoid", cv=5
        ),
        x,
        y,
        cv=cv,
        method="predict_proba",
    )[:, 1]
    top = np.argsort(oof)[::-1][:200]
    hits = int(y.iloc[top].sum())
    base_rate = float(y.mean())
    lift = float((hits / 200) / base_rate)
    best_baseline = max(baselines.values())
    if auc < best_baseline + 0.05:
        raise AssertionError(
            f"O modelo não supera o baseline em 0,05: {auc:.4f} vs {best_baseline:.4f}"
        )
    if auc >= 0.99:
        raise AssertionError(f"AUC {auc:.4f} sugere vazamento")
    if lift < 2.5:
        raise AssertionError(f"Lift do top 200 insuficiente: {lift:.2f}")
    if brier > 0.075:
        raise AssertionError(f"Brier score {brier:.4f} excede o contrato de 0,075")
    if calibration_gap > 0.02:
        raise AssertionError(
            f"Lacuna de calibração {calibration_gap:.4f} excede o contrato de 0,02"
        )
    importance = permutation_importance(
        model, x_holdout, y_holdout, scoring="roc_auc", n_repeats=5, random_state=42
    )
    top_feature = FEATURE_COLUMNS[int(np.argmax(importance.importances_mean))]

    MLFLOW_ARTIFACTS.mkdir(parents=True, exist_ok=True)
    mlflow.set_tracking_uri(_tracking_uri())
    mlflow.set_registry_uri(_tracking_uri())
    _set_experiment()
    production_model = CalibratedClassifierCV(
        HistGradientBoostingClassifier(random_state=42), method="sigmoid", cv=5
    )
    production_model.fit(x, y)
    with mlflow.start_run(run_name="calibrated-hist-gradient-boosting"):
        mlflow.log_params(
            {
                "algorithm": "CalibratedClassifierCV(HistGradientBoostingClassifier)",
                "calibration_method": "sigmoid",
                "calibration_cv": 5,
                "random_state": 42,
            }
        )
        mlflow.log_metrics(
            {
                "auc": auc,
                "lift_top200": lift,
                "acertos_top200": hits,
                "taxa_base": base_rate,
                "brier_score": brier,
                "brier_score_sem_calibracao": raw_brier,
                "calibration_gap": calibration_gap,
                **baselines,
            }
        )
        info = mlflow.sklearn.log_model(
            production_model,
            artifact_path="modelo",
            registered_model_name="propensao_compra",
            input_example=x_train.head(5),
        )
    version = str(info.registered_model_version)
    client = MlflowClient(tracking_uri=_tracking_uri(), registry_uri=_tracking_uri())
    client.set_registered_model_alias("propensao_compra", "prod", version)
    loaded = mlflow.sklearn.load_model("models:/propensao_compra@prod")
    scores = loaded.predict_proba(current_features)[:, 1]
    scored = pd.DataFrame(
        {
            "cliente_id": current["cliente_id"].astype(int),
            "score": scores,
            "_referencia": current["_referencia"],
            "versao": version,
        }
    )
    ranked = scored["score"].rank(method="first", pct=True)
    scored["faixa"] = pd.cut(
        ranked,
        bins=[0, 0.25, 0.5, 0.75, 1],
        labels=["Frio", "Morno", "Quente", "Muito quente"],
        include_lowest=True,
    ).astype(str)
    calibration = pd.DataFrame({"score": holdout_score, "comprou": y_holdout.to_numpy()})
    calibration["faixa"] = pd.qcut(
        calibration["score"].rank(method="first"),
        4,
        labels=["Frio", "Morno", "Quente", "Muito quente"],
    )
    calibration = (
        calibration.groupby("faixa", observed=True)
        .agg(
            clientes=("comprou", "size"),
            compraram=("comprou", "sum"),
            taxa_de_compra=("comprou", "mean"),
            score_medio=("score", "mean"),
        )
        .reset_index()
    )
    metrics = pd.DataFrame(
        [
            {
                "versao": version,
                "auc": auc,
                "lift_top200": lift,
                "acertos_top200": hits,
                "taxa_base": base_rate,
                "brier_score": brier,
                "brier_score_sem_calibracao": raw_brier,
                "calibration_gap": calibration_gap,
                **baselines,
                "feature_numero_1": top_feature,
                "_treinado_em": datetime.now(UTC),
            }
        ]
    )
    with connection() as con:
        con.register("scored_df", scored)
        con.register("calibration_df", calibration)
        con.register("metrics_df", metrics)
        con.execute("CREATE OR REPLACE TABLE gold.score_propensao AS SELECT * FROM scored_df")
        con.execute(
            "CREATE OR REPLACE TABLE gold.calibragem_holdout AS SELECT * FROM calibration_df"
        )
        con.execute(
            "CREATE TABLE IF NOT EXISTS gold.modelo_metricas AS SELECT * FROM metrics_df WHERE false"
        )
        con.execute("ALTER TABLE gold.modelo_metricas ADD COLUMN IF NOT EXISTS brier_score DOUBLE")
        con.execute(
            "ALTER TABLE gold.modelo_metricas ADD COLUMN IF NOT EXISTS "
            "brier_score_sem_calibracao DOUBLE"
        )
        con.execute(
            "ALTER TABLE gold.modelo_metricas ADD COLUMN IF NOT EXISTS calibration_gap DOUBLE"
        )
        con.execute("INSERT INTO gold.modelo_metricas BY NAME SELECT * FROM metrics_df")
        for table, description in {
            "score_propensao": "Score de compra em sete dias para cada cliente elegível.",
            "calibragem_holdout": "Calibração do score no conjunto de validação.",
            "modelo_metricas": "Histórico local de métricas e versões do modelo.",
        }.items():
            con.execute(f"COMMENT ON TABLE gold.{table} IS '{description}'")
    _remove_empty_default_artifact_dir()
    return {
        "versao": version,
        "auc": auc,
        "lift_top200": lift,
        "acertos_top200": hits,
        "brier_score": brier,
        "calibration_gap": calibration_gap,
        **baselines,
    }
