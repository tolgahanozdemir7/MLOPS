"""
Log Preprocessor — Ham logları normalize eder.

Öğretici Not:
    Preprocessing, "garbage in, garbage out" sorununu çözer.
    ML modeline kirli veri verirsen çıktı da kirli olur.

    Bu modül şunları yapar:
    1. Farklı formatları canonical forma dönüştürür
    2. Timestamp'i UTC ISO 8601'e normalize eder
    3. Log seviyesini standartlaştırır
    4. Hassas verileri sanitize eder
    5. Boş/geçersiz logları filtreler
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone

from src.core.models import LogLevel, LogMetadata, LogSource, RawLogEntry
from src.pipeline.sanitizer import sanitize_message

logger = logging.getLogger(__name__)


class LogPreprocessor:
    """
    Ham log verilerini RawLogEntry modeline dönüştürür.

    Desteklenen formatlar:
    - JSON (yapılandırılmış log)
    - Syslog (RFC 3164 / RFC 5424)
    - Plaintext (free-form)
    """

    # Log seviyesi normalizasyon haritası
    _LEVEL_MAP: dict[str, LogLevel] = {
        "trace": LogLevel.DEBUG,
        "debug": LogLevel.DEBUG,
        "info": LogLevel.INFO,
        "information": LogLevel.INFO,
        "notice": LogLevel.INFO,
        "warn": LogLevel.WARN,
        "warning": LogLevel.WARN,
        "err": LogLevel.ERROR,
        "error": LogLevel.ERROR,
        "crit": LogLevel.CRITICAL,
        "critical": LogLevel.CRITICAL,
        "fatal": LogLevel.CRITICAL,
        "emerg": LogLevel.CRITICAL,
        "alert": LogLevel.CRITICAL,
    }

    def process(self, raw_bytes: bytes, source_service: str = "unknown") -> RawLogEntry | None:
        """
        Ham Kafka mesajını RawLogEntry'ye dönüştürür.

        Args:
            raw_bytes: Kafka'dan gelen ham mesaj
            source_service: Varsayılan servis adı (log'da belirtilmemişse)

        Returns:
            RawLogEntry veya parse edilemezse None

        Not: None döndürmek yerine exception fırlatmıyoruz çünkü
             pipeline bir mesajı parse edemezse devam etmeli,
             mesajı DLQ'ya yazmalı.
        """
        try:
            raw_str = raw_bytes.decode("utf-8").strip()
        except UnicodeDecodeError:
            logger.warning("UTF-8 decode hatası — mesaj atlanıyor")
            return None

        if not raw_str:
            logger.debug("Boş mesaj alındı — atlanıyor")
            return None

        # JSON formatını dene
        if raw_str.startswith("{"):
            return self._parse_json(raw_str, source_service)

        # Plaintext/syslog
        return self._parse_plaintext(raw_str, source_service)

    def _parse_json(self, raw_str: str, default_service: str) -> RawLogEntry | None:
        """JSON formatındaki logu parse eder."""
        try:
            data = json.loads(raw_str)
        except json.JSONDecodeError as e:
            logger.warning("JSON parse hatası: %s | İlk 100 karakter: %s", e, raw_str[:100])
            return None

        # Mesajı sanitize et
        message_raw = str(data.get("message", data.get("msg", raw_str[:200])))
        message = sanitize_message(message_raw)

        # Seviyeyi normalize et
        level_raw = str(data.get("level", data.get("severity", "INFO"))).lower()
        level = self._LEVEL_MAP.get(level_raw, LogLevel.INFO)

        # Timestamp parse
        ts = self._parse_timestamp(data.get("timestamp", data.get("time", data.get("@timestamp"))))

        # Kaynak bilgisi
        source_data = data.get("source", {})
        if isinstance(source_data, dict):
            service = source_data.get("service", default_service)
            host = source_data.get("host", data.get("host", "unknown"))
            env = source_data.get("environment", "production")
            version = source_data.get("version")
        else:
            service = data.get("service", default_service)
            host = data.get("host", "unknown")
            env = "production"
            version = None

        try:
            return RawLogEntry(
                level=level,
                message=message,
                timestamp=ts,
                source=LogSource(
                    service=service,
                    host=host,
                    environment=env,
                    version=version,
                ),
                metadata=LogMetadata(
                    trace_id=data.get("trace_id"),
                    span_id=data.get("span_id"),
                    request_id=data.get("request_id"),
                ),
            )
        except ValueError as e:
            logger.warning("RawLogEntry oluşturma hatası: %s", e)
            return None

    def _parse_plaintext(self, raw_str: str, default_service: str) -> RawLogEntry:
        """
        Plaintext/syslog formatını parse eder.
        Örnek: "2024-06-15 14:23:01 ERROR payment-service Connection timeout"
        """
        parts = raw_str.split(maxsplit=3)
        level = LogLevel.INFO
        message = raw_str

        # Log seviyesini bulmaya çalış
        for i, part in enumerate(parts):
            normalized = part.strip("[]():").upper()
            if normalized.lower() in self._LEVEL_MAP:
                level = self._LEVEL_MAP[normalized.lower()]
                message = " ".join(parts[i + 1:]) if i + 1 < len(parts) else raw_str
                break

        return RawLogEntry(
            level=level,
            message=sanitize_message(message),
            source=LogSource(service=default_service, host="unknown"),
        )

    @staticmethod
    def _parse_timestamp(ts_value: object) -> datetime:
        """
        Çeşitli timestamp formatlarını UTC datetime'a dönüştürür.
        Parse edilemezse şimdiki zamanı kullanır.
        """
        if ts_value is None:
            return datetime.now(timezone.utc)

        if isinstance(ts_value, (int, float)):
            # Unix timestamp (saniye veya milisaniye)
            if ts_value > 1e12:
                ts_value = ts_value / 1000  # ms → saniye
            return datetime.fromtimestamp(float(ts_value), tz=timezone.utc)

        if isinstance(ts_value, str):
            formats = [
                "%Y-%m-%dT%H:%M:%S.%fZ",
                "%Y-%m-%dT%H:%M:%SZ",
                "%Y-%m-%dT%H:%M:%S%z",
                "%Y-%m-%d %H:%M:%S",
                "%b %d %H:%M:%S",  # syslog formatı
            ]
            for fmt in formats:
                try:
                    dt = datetime.strptime(ts_value, fmt)
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=timezone.utc)
                    return dt
                except ValueError:
                    continue

        logger.debug("Timestamp parse edilemedi: %s — şimdiki zaman kullanılıyor", ts_value)
        return datetime.now(timezone.utc)
