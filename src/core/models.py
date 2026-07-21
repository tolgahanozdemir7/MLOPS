"""
Domain modelleri — Sistemin temel veri yapıları.

Öğretici Not:
    Bu dosya sistemin "dilini" tanımlar. Tüm katmanlar bu modelleri kullanır.
    Pydantic modelleri:
    - Otomatik validasyon yapar (str geldi, int bekliyorduk → hata)
    - JSON serialize/deserialize eder
    - IDE otomatik tamamlama sağlar (tip güvenliği)
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from enum import Enum

from pydantic import BaseModel, Field, field_validator


# =============================================================
# Enum Tanımları — Sabit değer kümeleri
# =============================================================

class LogLevel(str, Enum):
    """Standart log seviyeleri."""
    DEBUG = "DEBUG"
    INFO = "INFO"
    WARN = "WARN"
    ERROR = "ERROR"
    CRITICAL = "CRITICAL"


class LogCategory(str, Enum):
    """
    ML modelinin tahmin ettiği log kategorileri.
    Her kategori farklı müdahale gerektir.
    """
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"
    CRITICAL = "CRITICAL"
    AUTH_FAILURE = "AUTH_FAILURE"         # Güvenlik ihlali şüphesi
    PERF_DEGRADATION = "PERF_DEGRADATION" # Performans bozulması
    ANOMALY = "ANOMALY"                   # Bilinmeyen anormallik
    SECURITY = "SECURITY"                 # Güvenlik olayı


class SeverityLevel(str, Enum):
    """Uyarı öncelik seviyeleri."""
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class AlertStatus(str, Enum):
    """Uyarının yaşam döngüsü."""
    OPEN = "open"
    ACKNOWLEDGED = "acknowledged"
    RESOLVED = "resolved"
    SUPPRESSED = "suppressed"


# =============================================================
# Temel Log Modelleri
# =============================================================

class LogSource(BaseModel):
    """Log'un kaynağını tanımlar."""
    service: str = Field(..., min_length=1, max_length=128, description="Servis adı")
    host: str = Field(..., min_length=1, max_length=256, description="Hostname")
    environment: str = Field(default="production", pattern=r"^(development|staging|production)$")
    version: str | None = Field(default=None, max_length=32)


class LogMetadata(BaseModel):
    """İzlenebilirlik için trace/span bilgileri."""
    trace_id: str | None = Field(default=None, max_length=64)
    span_id: str | None = Field(default=None, max_length=64)
    request_id: str | None = Field(default=None, max_length=64)
    # NOT: user_id gibi PII alanlar buraya eklenmez.
    # Gerekiyorsa hash'lenmiş hali gönderilir.


class RawLogEntry(BaseModel):
    """
    Kafka'ya yazılan ham log kaydı.

    Tüm kaynaklardan gelen loglar bu yapıya dönüştürülür.
    Bu "canonical format" (standart format) olarak adlandırılır.
    """
    log_id: str = Field(
        default_factory=lambda: str(uuid.uuid4()),
        description="UUID formatında benzersiz log ID",
    )
    timestamp: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        description="ISO 8601 UTC zaman damgası",
    )
    level: LogLevel
    message: str = Field(..., min_length=1, max_length=4096)
    source: LogSource
    metadata: LogMetadata = Field(default_factory=LogMetadata)

    @field_validator("message")
    @classmethod
    def message_must_not_contain_raw_secrets(cls, v: str) -> str:
        """
        Basit bir güvenlik kontrolü: mesaj belirgin secret pattern içeriyor mu?
        Not: Daha kapsamlı sanitizasyon pipeline/sanitizer.py'de yapılır.
        """
        import re
        aws_key_pattern = re.compile(r"AKIA[0-9A-Z]{16}")
        if aws_key_pattern.search(v):
            raise ValueError("Log mesajı AWS erişim anahtarı içeriyor — reddedildi")
        return v

    model_config = {
        "json_schema_extra": {
            "example": {
                "level": "ERROR",
                "message": "Payment gateway timeout after 5000ms",
                "source": {
                    "service": "payment-service",
                    "host": "prod-api-03",
                    "environment": "production",
                    "version": "2.3.1",
                },
                "metadata": {"trace_id": "abc123", "request_id": "req_789"},
            }
        }
    }


# =============================================================
# Sınıflandırma Sonuçları
# =============================================================

class ClassificationResult(BaseModel):
    """Triton'dan dönen sınıflandırma sonucu."""
    category: LogCategory
    severity: SeverityLevel
    confidence: float = Field(..., ge=0.0, le=1.0, description="0.0 - 1.0 arası güven skoru")
    category_scores: dict[str, float] = Field(
        default_factory=dict,
        description="Tüm kategoriler için ham skorlar",
    )


# =============================================================
# RAG & LLM Sonuçları
# =============================================================

class SimilarIncident(BaseModel):
    """Vektör aramadan dönen benzer geçmiş olay."""
    chunk_id: str
    service: str
    timestamp: str
    severity_max: str
    similarity_score: float = Field(..., ge=0.0, le=1.0)
    text_preview: str


class LLMAnalysis(BaseModel):
    """LLM'den dönen yapılandırılmış analiz."""
    summary: str = Field(..., max_length=512)
    root_cause_hypothesis: str = Field(..., max_length=1024)
    affected_components: list[str] = Field(default_factory=list)
    severity: SeverityLevel
    recommended_actions: list[str] = Field(default_factory=list)
    requires_immediate_action: bool = Field(default=False)


# =============================================================
# Analiz Sonucu (Tam Bileşik Model)
# =============================================================

class AnalyzedLog(BaseModel):
    """
    Pipeline'dan çıkan tam analiz sonucu.
    Bu nesne Elasticsearch'e kaydedilir ve API'den döndürülür.
    """
    analysis_id: str = Field(default_factory=lambda: f"an_{uuid.uuid4().hex[:8]}")
    log_id: str
    original_log: RawLogEntry
    classification: ClassificationResult
    llm_analysis: LLMAnalysis | None = None  # LLM hatası durumunda None olabilir
    similar_incidents: list[SimilarIncident] = Field(default_factory=list)
    processing_time_ms: int = Field(default=0, ge=0)
    analyzed_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


# =============================================================
# Alert Modeli
# =============================================================

class Alert(BaseModel):
    """Uyarı kaydı — Alert Manager tarafından oluşturulur."""
    alert_id: str = Field(default_factory=lambda: f"al_{uuid.uuid4().hex[:8]}")
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    service: str
    severity: SeverityLevel
    status: AlertStatus = Field(default=AlertStatus.OPEN)
    summary: str
    log_ids: list[str] = Field(default_factory=list)
    analysis_ids: list[str] = Field(default_factory=list)
    requires_immediate_action: bool = Field(default=False)
    acknowledged_by: str | None = None
    resolution_note: str | None = None
