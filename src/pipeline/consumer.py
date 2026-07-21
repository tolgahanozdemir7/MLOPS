"""
Kafka Consumer — logs.raw topic'ini dinler.

Öğretici Not:
    enable.auto.commit = False neden önemli?

    AUTO COMMIT (tehlikeli):
        Mesaj okunur → 100ms sonra otomatik commit
        Eğer 50ms'de uygulama çökerse → mesaj işlenmedi ama commit edildi
        → VERİ KAYBI

    MANUEL COMMIT (güvenli):
        Mesaj okunur → işlenir → başarılıyla tamamlanırsa commit
        Uygulama çökerse → mesaj tekrar okunur
        → AT-LEAST-ONCE garanti

    Dead Letter Queue (DLQ):
        İşlenemeyen mesajlar kaybolmaz, logs.dlq'ya yazılır.
        Daha sonra manuel inceleme yapılabilir.
"""

from __future__ import annotations

import json
import logging
import signal
import time
from typing import Callable

from confluent_kafka import Consumer, KafkaError, KafkaException, Producer
from prometheus_client import Counter, Histogram

from src.core.models import RawLogEntry
from src.core.settings import get_settings
from src.pipeline.preprocessor import LogPreprocessor

logger = logging.getLogger(__name__)

# =============================================================
# Prometheus Metrikleri
# Öğretici Not: Metrikler global tanımlanır — sadece bir kez oluşturulur.
# =============================================================

MESSAGES_CONSUMED = Counter(
    "pipeline_messages_consumed_total",
    "Kafka'dan okunan toplam mesaj sayısı",
    ["topic"],
)
MESSAGES_PROCESSED = Counter(
    "pipeline_messages_processed_total",
    "Başarıyla işlenen mesaj sayısı",
)
MESSAGES_DLQ = Counter(
    "pipeline_dlq_messages_total",
    "Dead Letter Queue'ya yazılan mesaj sayısı",
    ["reason"],
)
PROCESSING_DURATION = Histogram(
    "pipeline_processing_duration_seconds",
    "Mesaj işleme süresi",
    buckets=[0.01, 0.05, 0.1, 0.5, 1.0, 2.0, 5.0],
)


class LogConsumer:
    """
    Kafka Consumer wrapper.

    Özellikler:
    - Manuel commit (at-least-once semantics)
    - Dead Letter Queue desteği
    - Graceful shutdown (SIGTERM/SIGINT)
    - Prometheus metrik yayını
    - Yapılandırılabilir mesaj işleyici (callback pattern)
    """

    def __init__(
        self,
        message_handler: Callable[[RawLogEntry], None],
    ) -> None:
        self._settings = get_settings()
        self._preprocessor = LogPreprocessor()
        self._message_handler = message_handler
        self._running = False

        # Graceful shutdown için sinyal yakalama
        signal.signal(signal.SIGTERM, self._handle_shutdown)
        signal.signal(signal.SIGINT, self._handle_shutdown)

    def _build_consumer_config(self) -> dict[str, object]:
        """Consumer konfigürasyonu oluşturur."""
        config: dict[str, object] = {
            "bootstrap.servers": self._settings.kafka_bootstrap_servers,
            "group.id": self._settings.kafka_consumer_group,
            "auto.offset.reset": "earliest",
            "enable.auto.commit": False,  # KRITIK: Manuel commit
            "max.poll.interval.ms": 300_000,  # 5 dakika — uzun işlemler için
            "session.timeout.ms": 30_000,
            "heartbeat.interval.ms": 10_000,
        }

        # Production'da SASL/SSL ekle
        if self._settings.is_production:
            if (
                self._settings.kafka_sasl_username
                and self._settings.kafka_sasl_password
            ):
                config.update({
                    "security.protocol": "SASL_SSL",
                    "sasl.mechanisms": "PLAIN",
                    "sasl.username": self._settings.kafka_sasl_username.get_secret_value(),
                    "sasl.password": self._settings.kafka_sasl_password.get_secret_value(),
                })

        return config

    def _build_dlq_producer(self) -> Producer:
        """Dead Letter Queue producer'ı oluşturur."""
        return Producer({
            "bootstrap.servers": self._settings.kafka_bootstrap_servers,
            "acks": "all",          # Tüm replica'lardan onay bekle
            "retries": 3,
            "retry.backoff.ms": 500,
        })

    def run(self) -> None:
        """
        Ana consumer döngüsü.

        Bu metod bloklanır — production'da ayrı bir process/thread'de çalıştır.
        """
        consumer = Consumer(self._build_consumer_config())
        dlq_producer = self._build_dlq_producer()

        consumer.subscribe([self._settings.kafka_topic_raw])
        self._running = True

        logger.info(
            "Kafka consumer başlatıldı | topic: %s | group: %s",
            self._settings.kafka_topic_raw,
            self._settings.kafka_consumer_group,
        )

        try:
            while self._running:
                # poll() mesaj bekler, timeout sonrası None döner
                msg = consumer.poll(timeout=1.0)

                if msg is None:
                    # Mesaj yok, döngüye devam et
                    continue

                if msg.error():
                    self._handle_kafka_error(msg)
                    continue

                # Metrik artır
                MESSAGES_CONSUMED.labels(topic=msg.topic()).inc()

                # Mesajı işle
                with PROCESSING_DURATION.time():
                    success = self._process_message(msg.value(), dlq_producer)

                if success:
                    # Başarılıysa commit et (at-least-once garantisi)
                    consumer.commit(message=msg, asynchronous=False)
                    MESSAGES_PROCESSED.inc()
                else:
                    # DLQ'ya yazıldı, yine commit et (tekrar işlemeyi önle)
                    consumer.commit(message=msg, asynchronous=False)

        except KafkaException as e:
            logger.critical("Kafka kritik hatası: %s", e, exc_info=True)
            raise
        finally:
            consumer.close()
            dlq_producer.flush(timeout=10)
            logger.info("Kafka consumer kapatıldı")

    def _process_message(self, raw_bytes: bytes, dlq_producer: Producer) -> bool:
        """
        Tek mesajı işler.

        Returns:
            True: başarıyla işlendi
            False: DLQ'ya yazıldı
        """
        # Preprocess
        entry = self._preprocessor.process(raw_bytes)
        if entry is None:
            self._send_to_dlq(dlq_producer, raw_bytes, reason="parse_error")
            MESSAGES_DLQ.labels(reason="parse_error").inc()
            return False

        # İşleyiciye gönder
        try:
            self._message_handler(entry)
            return True
        except Exception as e:
            logger.error(
                "Mesaj işleyici hatası: %s | log_id: %s",
                e,
                entry.log_id,
                exc_info=True,
            )
            self._send_to_dlq(dlq_producer, raw_bytes, reason="handler_error")
            MESSAGES_DLQ.labels(reason="handler_error").inc()
            return False

    def _send_to_dlq(
        self,
        producer: Producer,
        raw_bytes: bytes,
        reason: str,
    ) -> None:
        """Başarısız mesajı Dead Letter Queue'ya yazar."""
        dlq_message = json.dumps({
            "original_message": raw_bytes.decode("utf-8", errors="replace"),
            "failed_at": time.time(),
            "reason": reason,
        }).encode("utf-8")

        try:
            producer.produce(
                topic=self._settings.kafka_topic_dlq,
                value=dlq_message,
            )
        except Exception as e:
            # DLQ yazma hatası loglansın ama ana akışı durdurmasın
            logger.error("DLQ yazma hatası: %s", e)

    @staticmethod
    def _handle_kafka_error(msg: object) -> None:
        """Kafka hata mesajlarını işler."""
        error = msg.error()  # type: ignore[union-attr]
        if error.code() == KafkaError._PARTITION_EOF:
            # Partition sonuna gelindi — normal durum
            logger.debug("Partition EOF: %s [%s]", msg.topic(), msg.partition())  # type: ignore[union-attr]
        else:
            logger.error("Kafka hatası: %s", error)

    def _handle_shutdown(self, signum: int, frame: object) -> None:
        """SIGTERM/SIGINT alındığında düzgün kapatma."""
        logger.info("Kapatma sinyali alındı (signal=%s) — consumer durduruluyor...", signum)
        self._running = False
