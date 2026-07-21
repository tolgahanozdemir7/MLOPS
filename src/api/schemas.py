"""
API Request/Response şemaları.

Öğretici Not:
    Domain modelleri (models.py) ile API şemaları neden ayrı?

    Domain modeli = iş mantığının dili
    API şeması = dış dünyaya açılan arayüz

    Farklar:
    - API'de bazı alanlar isteğe bağlı (client göndermez)
    - API'de bazı hesaplanan alanlar vardır
    - Domain modeli değiştiğinde API versiyonu korunabilir
    - Güvenlik: domain modeli içindeki secret alanlar API'ye sızmaz

    Input şemaları: Client'dan gelen veri (POST body)
    Output şemaları: Client'a dönen veri (Response)
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


# =============================================================
# Log Endpoint Şemaları
# =============================================================

class LogAnalyzeRequest(BaseModel):
    """POST /api/v1/logs/analyze — istek gövdesi."""

    message: str = Field(
        ...,
        min_length=1,
        max_length=4096,
        description="Ham log mesajı",
        examples=["Payment gateway timeout after 5000ms for transaction tx_abc123"],
    )
    level: str = Field(
        default="INFO",
        pattern=r"^(DEBUG|INFO|WARN|WARNING|ERROR|CRITICAL|FATAL)$",
        description="Log seviyesi",
    )
    service: str = Field(
        ...,
        min_length=1,
        max_length=128,
        description="Kaynak servis adı",
        examples=["payment-service"],
    )
    timestamp: datetime | None = Field(
        default=None,
        description="ISO 8601 UTC — belirtilmezse şimdiki zaman",
    )
    metadata: dict[str, Any] = Field(
        default_factory=dict,
        description="trace_id, span_id gibi ek bağlam",
    )

    model_config = {
        "json_schema_extra": {
            "example": {
                "message": "Payment gateway timeout after 5000ms",
                "level": "ERROR",
                "service": "payment-service",
                "metadata": {"trace_id": "abc-123"},
            }
        }
    }


class ClassificationOut(BaseModel):
    """Sınıflandırma sonucu — API çıktısı."""
    category: str
    severity: str
    confidence: float


class SimilarIncidentOut(BaseModel):
    """Benzer geçmiş olay — API çıktısı."""
    chunk_id: str
    service: str
    timestamp: str
    similarity_score: float
    preview: str


class LLMAnalysisOut(BaseModel):
    """LLM analiz sonucu — API çıktısı."""
    summary: str
    root_cause_hypothesis: str
    affected_components: list[str]
    severity: str
    recommended_actions: list[str]
    requires_immediate_action: bool


class LogAnalyzeResponse(BaseModel):
    """POST /api/v1/logs/analyze — yanıt gövdesi."""
    analysis_id: str
    log_id: str
    classification: ClassificationOut
    llm_analysis: LLMAnalysisOut | None
    similar_incidents: list[SimilarIncidentOut]
    processing_time_ms: int


class LogListItem(BaseModel):
    """GET /api/v1/logs listesindeki tek kayıt."""
    log_id: str
    analysis_id: str
    timestamp: datetime
    service: str
    level: str
    message_preview: str = Field(description="İlk 200 karakter")
    category: str
    severity: str


class PaginationMeta(BaseModel):
    """Sayfalama metadata."""
    page: int
    page_size: int
    total: int
    total_pages: int


class LogListResponse(BaseModel):
    """GET /api/v1/logs — yanıt gövdesi."""
    data: list[LogListItem]
    pagination: PaginationMeta


# =============================================================
# Alert Endpoint Şemaları
# =============================================================

class AlertOut(BaseModel):
    """Uyarı kaydı — API çıktısı."""
    alert_id: str
    created_at: datetime
    service: str
    severity: str
    status: str
    summary: str
    log_ids: list[str]
    requires_immediate_action: bool


class AlertListResponse(BaseModel):
    """GET /api/v1/alerts — yanıt gövdesi."""
    data: list[AlertOut]
    pagination: PaginationMeta


class AlertUpdateRequest(BaseModel):
    """PATCH /api/v1/alerts/{id} — istek gövdesi."""
    status: str = Field(
        ...,
        pattern=r"^(acknowledged|resolved|suppressed)$",
    )
    note: str | None = Field(default=None, max_length=1024)


# =============================================================
# Model/Drift Şemaları
# =============================================================

class ModelStatusResponse(BaseModel):
    """GET /api/v1/model/status — yanıt gövdesi."""
    active_version: str
    stage: str
    deployed_at: datetime | None
    performance: dict[str, float]
    drift: dict[str, Any]


class RetrainRequest(BaseModel):
    """POST /api/v1/model/retrain — istek gövdesi."""
    reason: str = Field(..., min_length=5, max_length=512)
    data_start: datetime | None = None
    data_end: datetime | None = None


class RetrainResponse(BaseModel):
    """POST /api/v1/model/retrain — yanıt gövdesi."""
    job_id: str
    status: str
    mlflow_run_url: str | None


# =============================================================
# Health Check Şeması
# =============================================================

class ComponentHealth(BaseModel):
    """Tek bileşen sağlık durumu."""
    status: str  # healthy | unhealthy | degraded
    latency_ms: float | None = None
    detail: str | None = None


class HealthResponse(BaseModel):
    """GET /health — yanıt gövdesi."""
    status: str  # healthy | degraded | unhealthy
    version: str
    timestamp: datetime
    components: dict[str, ComponentHealth]


# =============================================================
# Hata Şemaları
# =============================================================

class ValidationErrorDetail(BaseModel):
    field: str
    message: str


class ErrorResponse(BaseModel):
    """Standart hata yanıtı."""
    error: str
    detail: str | list[ValidationErrorDetail]
    request_id: str | None = None
