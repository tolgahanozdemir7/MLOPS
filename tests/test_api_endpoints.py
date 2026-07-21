from __future__ import annotations

import os

import numpy as np
from fastapi.testclient import TestClient

os.environ.setdefault("APP_ENV", "development")
os.environ.setdefault("SECRET_KEY", "x" * 32)
os.environ.setdefault("JWT_ISSUER", "issuer")
os.environ.setdefault("JWT_AUDIENCE", "audience")
os.environ.setdefault("LLM_API_KEY", "test-key")
os.environ.setdefault("ELASTICSEARCH_PASSWORD", "elastic-key")
os.environ.setdefault("TRUSTED_HOSTS", "testserver,localhost,127.0.0.1")
os.environ.setdefault("CORS_ALLOW_ORIGINS", "")

from src.api.dependencies import CurrentUser, get_current_user, get_rag_pipeline, get_triton_analyzer
from src.api.main import app
from src.core.models import (
    AnalyzedLog,
    ClassificationResult,
    LLMAnalysis,
    LogCategory,
    LogLevel,
    LogMetadata,
    LogSource,
    RawLogEntry,
    SeverityLevel,
)
from src.storage.memory_store import get_store


class FakeTriton:
    def analyze_batch(self, messages: list[str]):
        embedding = np.zeros(384, dtype=np.float32)
        classification = ClassificationResult(
            category=LogCategory.PERF_DEGRADATION,
            severity=SeverityLevel.CRITICAL,
            confidence=0.99,
        )
        return [(embedding, classification) for _ in messages]


class FakeRAG:
    def analyze(self, *, log_entry, embedding, classification):
        return AnalyzedLog(
            log_id=log_entry.log_id,
            original_log=log_entry,
            classification=classification,
            llm_analysis=LLMAnalysis(
                summary="Critical timeout detected",
                root_cause_hypothesis="Downstream service latency",
                affected_components=[log_entry.source.service],
                severity=SeverityLevel.CRITICAL,
                recommended_actions=["Inspect downstream service"],
                requires_immediate_action=True,
            ),
            similar_incidents=[],
            processing_time_ms=42,
        )


def _override_user() -> CurrentUser:
    return CurrentUser(user_id="user-1", email="admin@example.com", roles=["admin"])


def _override_non_admin_user() -> CurrentUser:
    return CurrentUser(user_id="user-2", email="viewer@example.com", roles=["viewer"])


def setup_module() -> None:
    get_store().clear()
    app.dependency_overrides[get_current_user] = _override_user
    app.dependency_overrides[get_triton_analyzer] = lambda: FakeTriton()
    app.dependency_overrides[get_rag_pipeline] = lambda: FakeRAG()


def teardown_module() -> None:
    app.dependency_overrides.clear()
    get_store().clear()


def test_logs_analyze_and_retrieve() -> None:
    client = TestClient(app)

    response = client.post(
        "/api/v1/logs/analyze",
        json={
            "message": "Payment gateway timeout after 5000ms",
            "level": "ERROR",
            "service": "payment-service",
            "metadata": {"trace_id": "trace-1", "host": "api-01"},
        },
    )

    assert response.status_code == 200
    payload = response.json()
    log_id = payload["log_id"]

    list_response = client.get("/api/v1/logs")
    assert list_response.status_code == 200
    assert list_response.json()["pagination"]["total"] >= 1

    detail_response = client.get(f"/api/v1/logs/{log_id}")
    assert detail_response.status_code == 200
    assert detail_response.json()["log_id"] == log_id


def test_health_and_security_headers() -> None:
    client = TestClient(app)

    response = client.get("/health")

    assert response.status_code == 200
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["cache-control"] == "no-store"


def test_detail_routes_return_not_found_for_missing_resources() -> None:
    client = TestClient(app)

    log_response = client.get("/api/v1/logs/not-found")
    alert_response = client.get("/api/v1/alerts/not-found")

    assert log_response.status_code == 404
    assert alert_response.status_code == 404


def test_alert_detail_and_update_flow() -> None:
    client = TestClient(app)

    analyze = client.post(
        "/api/v1/logs/analyze",
        json={
            "message": "Database timeout after 10s",
            "level": "CRITICAL",
            "service": "db-service",
            "metadata": {"host": "db-01"},
        },
    )
    assert analyze.status_code == 200

    alerts = client.get("/api/v1/alerts")
    assert alerts.status_code == 200
    assert alerts.json()["pagination"]["total"] >= 1

    alert_id = alerts.json()["data"][0]["alert_id"]
    alert_detail = client.get(f"/api/v1/alerts/{alert_id}")
    assert alert_detail.status_code == 200

    update = client.patch(
        f"/api/v1/alerts/{alert_id}",
        json={"status": "acknowledged", "note": "Investigating"},
    )
    assert update.status_code == 200
    assert update.json()["status"] == "acknowledged"


def test_model_status_and_retrain() -> None:
    client = TestClient(app)

    status_response = client.get("/api/v1/model/status")
    assert status_response.status_code == 200
    assert status_response.json()["active_version"] == "1.0.0"

    retrain_response = client.post(
        "/api/v1/model/retrain",
        json={"reason": "New data format"},
    )
    assert retrain_response.status_code == 202
    assert retrain_response.json()["status"] == "triggered"


def test_admin_only_routes_reject_non_admin_users() -> None:
    client = TestClient(app)

    app.dependency_overrides[get_current_user] = _override_non_admin_user
    try:
        retrain_response = client.post(
            "/api/v1/model/retrain",
            json={"reason": "Need retraining"},
        )
        assert retrain_response.status_code == 403

        alert_response = client.post(
            "/api/v1/logs/analyze",
            json={
                "message": "Timeout in auth service",
                "level": "CRITICAL",
                "service": "auth-service",
                "metadata": {"host": "auth-01"},
            },
        )
        assert alert_response.status_code == 200
        alert_id = client.get("/api/v1/alerts").json()["data"][0]["alert_id"]

        patch_response = client.patch(
            f"/api/v1/alerts/{alert_id}",
            json={"status": "resolved", "note": "Done"},
        )
        assert patch_response.status_code == 403
    finally:
        app.dependency_overrides[get_current_user] = _override_user
