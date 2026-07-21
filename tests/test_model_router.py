from __future__ import annotations

from pydantic import SecretStr

from src.api.routers.model import build_model_status, build_retrain_response
from src.core.settings import AppSettings


def _make_settings() -> AppSettings:
    return AppSettings(
        secret_key=SecretStr("x" * 32),
        llm_api_key=SecretStr("openai-test-key"),
        elasticsearch_password=SecretStr("elastic-test-key"),
        jwt_issuer="issuer",
        jwt_audience="audience",
        cors_allow_origins="https://example.com",
    )


def test_build_model_status_returns_safe_payload() -> None:
    settings = _make_settings()

    status = build_model_status(settings)

    assert status.stage == "development"
    assert status.active_version == "1.0.0"
    assert status.performance["f1_score"] == 0.0
    assert status.drift["status"] == "ok"


def test_build_retrain_response_generates_job_id() -> None:
    settings = _make_settings()

    response = build_retrain_response(settings, "new data format")

    assert response.status == "triggered"
    assert response.job_id.startswith("retrain_")
    assert response.mlflow_run_url is not None
