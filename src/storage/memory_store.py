"""Thread-safe in-memory store for analyzed logs and alerts."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from threading import RLock
from typing import Iterable

from src.core.models import Alert, AlertStatus, AnalyzedLog, SeverityLevel


@dataclass
class MemoryStore:
    _lock: RLock = field(default_factory=RLock, init=False, repr=False)
    _logs: dict[str, AnalyzedLog] = field(default_factory=dict, init=False, repr=False)
    _alerts: dict[str, Alert] = field(default_factory=dict, init=False, repr=False)
    _log_to_alert: dict[str, str] = field(default_factory=dict, init=False, repr=False)

    def save_analyzed_log(self, analyzed_log: AnalyzedLog) -> Alert | None:
        with self._lock:
            self._logs[analyzed_log.log_id] = analyzed_log

            if not self._should_create_alert(analyzed_log):
                return None

            alert = self._upsert_alert_from_log(analyzed_log)
            return alert

    def list_logs(
        self,
        *,
        service: str | None = None,
        severity: str | None = None,
        requires_action: bool | None = None,
    ) -> list[AnalyzedLog]:
        with self._lock:
            logs: Iterable[AnalyzedLog] = self._logs.values()
            items = sorted(logs, key=lambda item: item.analyzed_at, reverse=True)
            filtered = [item for item in items if self._matches_log(item, service=service, severity=severity, requires_action=requires_action)]
            return filtered

    def list_alerts(
        self,
        *,
        status: str | None = None,
        severity: str | None = None,
        service: str | None = None,
    ) -> list[Alert]:
        with self._lock:
            items = sorted(self._alerts.values(), key=lambda item: item.updated_at, reverse=True)
            return [item for item in items if self._matches_alert(item, status=status, severity=severity, service=service)]

    def update_alert(self, alert_id: str, *, status: str, note: str | None, acknowledged_by: str | None) -> Alert:
        with self._lock:
            if alert_id not in self._alerts:
                raise KeyError(alert_id)

            alert = self._alerts[alert_id]
            alert.status = AlertStatus(status)
            alert.updated_at = datetime.now(timezone.utc)
            if note:
                alert.resolution_note = note
            if acknowledged_by and status == AlertStatus.ACKNOWLEDGED.value:
                alert.acknowledged_by = acknowledged_by
            if status == AlertStatus.RESOLVED.value and note:
                alert.resolution_note = note
            self._alerts[alert_id] = alert
            return alert

    def get_alert(self, alert_id: str) -> Alert | None:
        with self._lock:
            return self._alerts.get(alert_id)

    def get_log(self, log_id: str) -> AnalyzedLog | None:
        with self._lock:
            return self._logs.get(log_id)

    def clear(self) -> None:
        with self._lock:
            self._logs.clear()
            self._alerts.clear()
            self._log_to_alert.clear()

    def _should_create_alert(self, analyzed_log: AnalyzedLog) -> bool:
        severity = analyzed_log.classification.severity
        immediate = bool(analyzed_log.llm_analysis and analyzed_log.llm_analysis.requires_immediate_action)
        return severity in {SeverityLevel.HIGH, SeverityLevel.CRITICAL} or immediate

    def _upsert_alert_from_log(self, analyzed_log: AnalyzedLog) -> Alert:
        existing_id = self._log_to_alert.get(analyzed_log.log_id)
        summary = analyzed_log.llm_analysis.summary if analyzed_log.llm_analysis else analyzed_log.classification.category.value
        severity = analyzed_log.llm_analysis.severity if analyzed_log.llm_analysis else analyzed_log.classification.severity
        requires_action = bool(analyzed_log.llm_analysis and analyzed_log.llm_analysis.requires_immediate_action)

        if existing_id and existing_id in self._alerts:
            alert = self._alerts[existing_id]
            if analyzed_log.log_id not in alert.log_ids:
                alert.log_ids.append(analyzed_log.log_id)
            if analyzed_log.analysis_id not in alert.analysis_ids:
                alert.analysis_ids.append(analyzed_log.analysis_id)
            alert.summary = summary
            alert.severity = severity
            alert.requires_immediate_action = requires_action
            alert.updated_at = analyzed_log.analyzed_at
        else:
            alert = Alert(
                service=analyzed_log.original_log.source.service,
                severity=severity,
                summary=summary,
                log_ids=[analyzed_log.log_id],
                analysis_ids=[analyzed_log.analysis_id],
                requires_immediate_action=requires_action,
            )
            self._alerts[alert.alert_id] = alert
            self._log_to_alert[analyzed_log.log_id] = alert.alert_id

        self._alerts[alert.alert_id] = alert
        return alert

    @staticmethod
    def _matches_log(
        analyzed_log: AnalyzedLog,
        *,
        service: str | None,
        severity: str | None,
        requires_action: bool | None,
    ) -> bool:
        if service and analyzed_log.original_log.source.service != service:
            return False
        if severity and analyzed_log.classification.severity.value != severity:
            return False
        if requires_action is not None:
            actual = bool(analyzed_log.llm_analysis and analyzed_log.llm_analysis.requires_immediate_action)
            if actual != requires_action:
                return False
        return True

    @staticmethod
    def _matches_alert(
        alert: Alert,
        *,
        status: str | None,
        severity: str | None,
        service: str | None,
    ) -> bool:
        if status and alert.status.value != status:
            return False
        if severity and alert.severity.value != severity:
            return False
        if service and alert.service != service:
            return False
        return True


_STORE = MemoryStore()


def get_store() -> MemoryStore:
    return _STORE