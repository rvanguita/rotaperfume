from __future__ import annotations

import pytest

from rota_perfume.config import PROJECT_ROOT


@pytest.fixture(scope="session", autouse=True)
def remove_empty_mlflow_default_directory():
    yield
    default_artifact_dir = PROJECT_ROOT / "mlruns"
    if default_artifact_dir.is_dir() and not any(default_artifact_dir.iterdir()):
        default_artifact_dir.rmdir()
