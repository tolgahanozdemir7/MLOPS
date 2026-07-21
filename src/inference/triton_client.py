"""
Triton Inference Server Client.

Öğretici Not:
    Triton iki protokol destekler:
    - HTTP (port 8000): Daha kolay debug, biraz daha yavaş
    - gRPC (port 8001): Daha hızlı, binary protokol, production tercih

    Bu modülde HTTP kullanıyoruz (geliştirme ve production ikisi de çalışır).
    Production'da gRPC'ye geçmek için tritonclient.grpc import edilir.

    Circuit Breaker Pattern:
    Triton erişilemez olduğunda sürekli retry yapmak sistemi yavaşlatır.
    Circuit breaker belirli sayıda hata sonrası "açılır" ve
    bir süre denemez. Bu "fail fast" prensibidir.

    Retry + Exponential Backoff:
    İlk hata → 200ms bekle
    İkinci hata → 400ms bekle
    Üçüncü hata → 800ms bekle
    Daha öngörülü ve servisi daha az zorlar.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from enum import Enum, auto

import numpy as np

from src.core.models import (
    ClassificationResult,
    LogCategory,
    SeverityLevel,
)
from src.core.settings import get_settings
from src.inference.tokenizer import LogTokenizer

logger = logging.getLogger(__name__)

# Sınıflandırma modeli — 8 kategori çıktısı
_CATEGORY_LABELS: list[LogCategory] = [
    LogCategory.INFO,
    LogCategory.WARNING,
    LogCategory.ERROR,
    LogCategory.CRITICAL,
    LogCategory.AUTH_FAILURE,
    LogCategory.PERF_DEGRADATION,
    LogCategory.ANOMALY,
    LogCategory.SECURITY,
]

_SEVERITY_THRESHOLDS: dict[str, SeverityLevel] = {
    # severity_score (0.0-1.0) → SeverityLevel
    "critical": SeverityLevel.CRITICAL,   # >= 0.75
    "high":     SeverityLevel.HIGH,       # >= 0.50
    "medium":   SeverityLevel.MEDIUM,     # >= 0.25
    "low":      SeverityLevel.LOW,        # < 0.25
}


# =============================================================
# Circuit Breaker
# =============================================================

class CircuitState(Enum):
    CLOSED = auto()    # Normal — istekler geçiyor
    OPEN = auto()      # Hatalı — istekler bloklanıyor
    HALF_OPEN = auto() # Test — bir istek geçirip kontrol ediliyor


@dataclass
class CircuitBreaker:
    """
    Circuit Breaker Pattern implementasyonu.

    Öğretici Not:
        Elektrik devresi gibi düşün:
        - CLOSED (kapalı devre): akım geçiyor, sistem çalışıyor
        - OPEN (açık devre): akım geçmiyor, sistem hatalı
        - HALF_OPEN: test amaçlı küçük akım geçiyor

        failure_threshold: Kaç hata sonra OPEN'a geçsin
        recovery_timeout: OPEN'dan HALF_OPEN'a kaç saniye sonra?
    """
    failure_threshold: int = 5
    recovery_timeout: float = 30.0
    _failure_count: int = field(default=0, init=False)
    _state: CircuitState = field(default=CircuitState.CLOSED, init=False)
    _last_failure_time: float = field(default=0.0, init=False)

    @property
    def is_open(self) -> bool:
        if self._state == CircuitState.OPEN:
            # Recovery timeout geçti mi?
            if time.monotonic() - self._last_failure_time > self.recovery_timeout:
                self._state = CircuitState.HALF_OPEN
                logger.info("Circuit breaker HALF_OPEN — test isteği gönderilecek")
                return False
            return True
        return False

    def record_success(self) -> None:
        self._failure_count = 0
        self._state = CircuitState.CLOSED

    def record_failure(self) -> None:
        self._failure_count += 1
        self._last_failure_time = time.monotonic()
        if self._failure_count >= self.failure_threshold:
            self._state = CircuitState.OPEN
            logger.warning(
                "Circuit breaker OPEN — %d hata sonrası Triton istekleri bloklanıyor",
                self._failure_count,
            )


# =============================================================
# Triton Client
# =============================================================

class TritonClientError(Exception):
    """Triton'a özel hata sınıfı."""


class TritonLogAnalyzer:
    """
    Triton Inference Server'dan embedding ve sınıflandırma alır.

    Özellikler:
    - Otomatik retry (exponential backoff)
    - Circuit breaker koruması
    - Batch inference desteği
    - Graceful degradation (Triton down → kural tabanlı fallback)
    """

    def __init__(self) -> None:
        self._settings = get_settings()
        self._tokenizer = LogTokenizer()
        self._circuit_breaker = CircuitBreaker(
            failure_threshold=5,
            recovery_timeout=30.0,
        )
        self._client: object | None = None

    def _get_client(self) -> object:
        """HTTP client'ı lazy init eder (ilk kullanımda oluşturur)."""
        if self._client is None:
            try:
                import tritonclient.http as httpclient  # type: ignore[import]
                self._client = httpclient.InferenceServerClient(
                    url=self._settings.triton_url,
                    verbose=False,
                    connection_timeout=5.0,
                    network_timeout=float(self._settings.triton_timeout_seconds),
                )
            except Exception as e:
                raise TritonClientError(f"Triton client oluşturulamadı: {e}") from e
        return self._client

    def analyze_batch(
        self,
        messages: list[str],
        max_retries: int = 3,
    ) -> list[tuple[np.ndarray, ClassificationResult]]:
        """
        Log mesajları listesini batch olarak analiz eder.

        Args:
            messages: Log mesajları
            max_retries: Hata durumunda maksimum deneme sayısı

        Returns:
            Her mesaj için (embedding_vector, classification) tuple listesi

        Raises:
            TritonClientError: Circuit breaker açıksa veya tüm retry'lar başarısızsa
        """
        if self._circuit_breaker.is_open:
            raise TritonClientError("Circuit breaker OPEN — Triton istekleri bloklanıyor")

        # Tokenize
        input_ids, attention_mask = self._tokenizer.encode_batch(messages)

        # Retry döngüsü
        last_error: Exception | None = None
        for attempt in range(max_retries):
            try:
                result = self._call_triton(input_ids, attention_mask)
                self._circuit_breaker.record_success()
                return result
            except Exception as e:
                last_error = e
                self._circuit_breaker.record_failure()
                if attempt < max_retries - 1:
                    wait_ms = 200 * (2 ** attempt)  # 200ms, 400ms, 800ms
                    logger.warning(
                        "Triton hatası (deneme %d/%d): %s — %dms sonra tekrar",
                        attempt + 1, max_retries, e, wait_ms,
                    )
                    time.sleep(wait_ms / 1000)

        raise TritonClientError(f"Triton {max_retries} denemede başarısız: {last_error}") from last_error

    def _call_triton(
        self,
        input_ids: np.ndarray,
        attention_mask: np.ndarray,
    ) -> list[tuple[np.ndarray, ClassificationResult]]:
        """Triton HTTP API'ye istek gönderir."""
        import tritonclient.http as httpclient  # type: ignore[import]

        client = self._get_client()

        # Input tensor'ları oluştur
        inputs = [
            httpclient.InferInput(  # type: ignore[attr-defined]
                "input_ids",
                input_ids.shape,
                "INT64",
            ),
            httpclient.InferInput(  # type: ignore[attr-defined]
                "attention_mask",
                attention_mask.shape,
                "INT64",
            ),
        ]
        inputs[0].set_data_from_numpy(input_ids)
        inputs[1].set_data_from_numpy(attention_mask)

        # Çıktıları talep et
        outputs = [
            httpclient.InferRequestedOutput("sentence_embedding"),  # type: ignore[attr-defined]
            httpclient.InferRequestedOutput("category_logits"),      # type: ignore[attr-defined]
            httpclient.InferRequestedOutput("severity_score"),       # type: ignore[attr-defined]
        ]

        response = client.infer(  # type: ignore[union-attr]
            model_name=self._settings.triton_model_ensemble,
            inputs=inputs,
            outputs=outputs,
        )

        embeddings: np.ndarray = response.as_numpy("sentence_embedding")  # (batch, 384)
        category_logits: np.ndarray = response.as_numpy("category_logits")  # (batch, 8)
        severity_scores: np.ndarray = response.as_numpy("severity_score")  # (batch, 1)

        results = []
        for i in range(len(embeddings)):
            classification = self._parse_classification(
                category_logits[i],
                float(severity_scores[i][0]),
            )
            results.append((embeddings[i], classification))

        return results

    @staticmethod
    def _parse_classification(
        logits: np.ndarray,
        severity_score: float,
    ) -> ClassificationResult:
        """
        Logit'leri anlamlı ClassificationResult'a dönüştürür.

        Öğretici Not:
            Logit = ham model çıktısı (herhangi bir sayı olabilir)
            Softmax → 0-1 arası, toplamı 1 olan olasılıklar

            np.argmax en yüksek olasılıklı kategoriyi verir.
        """
        import scipy.special  # type: ignore[import]

        probabilities = scipy.special.softmax(logits)
        best_idx = int(np.argmax(probabilities))
        confidence = float(probabilities[best_idx])

        category = _CATEGORY_LABELS[best_idx]

        # Severity score → SeverityLevel
        if severity_score >= 0.75:
            severity = SeverityLevel.CRITICAL
        elif severity_score >= 0.50:
            severity = SeverityLevel.HIGH
        elif severity_score >= 0.25:
            severity = SeverityLevel.MEDIUM
        else:
            severity = SeverityLevel.LOW

        return ClassificationResult(
            category=category,
            severity=severity,
            confidence=confidence,
            category_scores={
                label.value: float(prob)
                for label, prob in zip(_CATEGORY_LABELS, probabilities)
            },
        )

    def health_check(self) -> bool:
        """Triton sunucusunun hazır olup olmadığını kontrol eder."""
        try:
            client = self._get_client()
            return bool(client.is_server_ready())  # type: ignore[union-attr]
        except Exception as e:
            logger.warning("Triton sağlık kontrolü başarısız: %s", e)
            return False
