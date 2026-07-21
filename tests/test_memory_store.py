from __future__ import annotations

from datetime import datetime, timezone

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
from src.storage.memory_store import MemoryStore


def _make_analyzed_log(*, severity: SeverityLevel = SeverityLevel.CRITICAL, requires_action: bool = True) -> AnalyzedLog:
    raw_log = RawLogEntry(
        log_id="log-1",
        timestamp=datetime.now(timezone.utc),
        level=LogLevel.ERROR,
        message="Payment gateway timeout after 5000ms",
        source=LogSource(service="payment-service", host="api-01"),
        metadata=LogMetadata(trace_id="trace-1"),
    )
    classification = ClassificationResult(
        category=LogCategory.PERF_DEGRADATION,
        severity=severity,
        confidence=0.97,
    )
    llm_analysis = LLMAnalysis(
        summary="Payment timeout detected",
        root_cause_hypothesis="Downstream latency",
        affected_components=["payment-service"],
        severity=severity,
        recommended_actions=["Inspect downstream service"],
        requires_immediate_action=requires_action,
    )
    return AnalyzedLog(
        log_id=raw_log.log_id,
        original_log=raw_log,
        classification=classification,
        llm_analysis=llm_analysis,
        processing_time_ms=120,
    )


def test_save_analyzed_log_creates_alert_for_critical_issue() -> None:
    store = MemoryStore()
    analyzed = _make_analyzed_log()

    alert = store.save_analyzed_log(analyzed)

    assert alert is not None
    assert alert.service == "payment-service"
    assert alert.severity == SeverityLevel.CRITICAL
    assert alert.requires_immediate_action is True
    assert store.list_logs()[0].log_id == "log-1"
    assert store.get_log("log-1") is not None
    assert store.get_alert(alert.alert_id) is not None


def test_list_filters_and_update_alert() -> None:
    store = MemoryStore()
    analyzed = _make_analyzed_log(severity=SeverityLevel.HIGH)
    alert = store.save_analyzed_log(analyzed)

    assert alert is not None

    alerts = store.list_alerts(status="open", severity="HIGH", service="payment-service")
    assert len(alerts) == 1

    updated = store.update_alert(
        alert.alert_id,
        status="acknowledged",
        note="Investigating",
        acknowledged_by="admin@example.com",
    )

    assert updated.status == "acknowledged"
    assert updated.acknowledged_by == "admin@example.com"
    assert updated.resolution_note == "Investigating"
