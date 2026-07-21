# Data Pipeline

## Genel Bakış

Bu belge, Apache Kafka tabanlı log ingestion pipeline'ını ve ham log işleme süreçlerini açıklar. Pipeline; yapılandırılmış, yarı yapılandırılmış ve serbest metin formatındaki logları alır, normalleştirir ve analiz için hazır hale getirir.

---

## Pipeline Akış Diyagramı

```mermaid
flowchart LR
    subgraph Sources["Log Kaynakları"]
        S1[Uygulama Logları\nJSON / plaintext]
        S2[Sistem Logları\nsyslog / journald]
        S3[Güvenlik Logları\nCEF / LEEF]
    end

    subgraph Kafka["Apache Kafka"]
        T1[logs.raw]
        T2[logs.classified]
        T3[logs.alerts]
    end

    subgraph Processing["İşleme"]
        P1[Log Preprocessor\nparse + normalize]
        P2[Feature Extractor\nenrich + vectorize]
        P3[Log Classifier\nTriton inference]
    end

    subgraph Storage["Depolama"]
        ES[(Elasticsearch)]
        VDB[(Vector DB)]
    end

    S1 & S2 & S3 --> T1
    T1 --> P1
    P1 --> P2
    P2 -->|vektörler| VDB
    P2 --> P3
    P3 --> T2
    T2 --> ES
    P3 -->|anormallik| T3
```

---

## Kafka Topic Yapısı

### `logs.raw`

Ham, işlenmemiş log kayıtlarının alındığı topic. Tüm kaynaklar buraya yazar.

| Parametre | Değer | Açıklama |
|---|---|---|
| Partition sayısı | 6 | Kaynak servis sayısına göre artırılabilir |
| Retention | 7 gün | Ham log yedekleme için |
| Key | `service_name` | Aynı servisten gelen loglar aynı partition'a gider |
| Value format | JSON (envelope) | Bkz. Log Envelope Schema |

### `logs.classified`

Preprocessor ve classifier'dan geçmiş zenginleştirilmiş loglar.

| Parametre | Değer |
|---|---|
| Partition sayısı | 6 |
| Retention | 30 gün |
| Key | `log_id` (UUID) |

### `logs.alerts`

Yalnızca anormallik veya kritik olarak sınıflandırılan loglar.

| Parametre | Değer |
|---|---|
| Partition sayısı | 3 |
| Retention | 90 gün |
| Key | `alert_id` (UUID) |

---

## Log Envelope Şeması

Tüm kaynaklar Kafka'ya aşağıdaki JSON formatında yazmalıdır:

```json
{
  "log_id": "550e8400-e29b-41d4-a716-446655440000",
  "timestamp": "2024-06-15T14:23:01.123Z",
  "source": {
    "service": "payment-service",
    "host": "prod-api-03",
    "environment": "production",
    "version": "2.3.1"
  },
  "level": "ERROR",
  "message": "Payment gateway timeout after 5000ms",
  "metadata": {
    "trace_id": "abc123",
    "span_id": "def456",
    "user_id_hash": "sha256:...",
    "request_id": "req_789"
  }
}
```

> **Güvenlik Notu:** `user_id` gibi PII içeren alanlar kaynak tarafında hash'lenmiş olarak gönderilmelidir. Ham kullanıcı kimliği pipeline içinde yer almamalıdır.

---

## Log Preprocessor

### Görevler

1. **Parse**: Farklı log formatlarını (JSON, syslog, CEF) ortak şemaya dönüştürme
2. **Normalize**: Timestamp standartlaştırma (ISO 8601 UTC), log level normalizasyonu
3. **Enrich**: IP → coğrafi konum, servis metadata ekleme
4. **Filter**: Test / debug loglarını üretim pipeline'ından dışlama
5. **Sanitize**: Hassas verileri (kredi kartı numarası, şifre patternleri) maskeleme

### Sanitizasyon Kuralları

```python
# src/pipeline/sanitizer.py

import re
from typing import str

SENSITIVE_PATTERNS = {
    "credit_card": re.compile(r"\b(?:\d[ -]?){13,16}\b"),
    "password_field": re.compile(r'(?i)(password|passwd|pwd)\s*[:=]\s*\S+'),
    "bearer_token": re.compile(r'Bearer\s+[A-Za-z0-9\-._~+/]+=*'),
    "aws_key": re.compile(r'AKIA[0-9A-Z]{16}'),
}

def sanitize_message(message: str) -> str:
    """Log mesajındaki hassas verileri maskeler."""
    for pattern_name, pattern in SENSITIVE_PATTERNS.items():
        message = pattern.sub(f"[REDACTED:{pattern_name}]", message)
    return message
```

### Kafka Consumer Konfigürasyonu

```python
# src/pipeline/consumer.py

from confluent_kafka import Consumer, KafkaError
from pydantic_settings import BaseSettings

class KafkaConfig(BaseSettings):
    bootstrap_servers: str
    consumer_group: str
    auto_offset_reset: str = "earliest"
    enable_auto_commit: bool = False  # Manuel commit — veri kaybı riskini azaltır

    class Config:
        env_prefix = "KAFKA_"

def create_consumer(config: KafkaConfig) -> Consumer:
    return Consumer({
        "bootstrap.servers": config.bootstrap_servers,
        "group.id": config.consumer_group,
        "auto.offset.reset": config.auto_offset_reset,
        "enable.auto.commit": config.enable_auto_commit,
        "security.protocol": "SASL_SSL",        # Production'da zorunlu
        "sasl.mechanisms": "PLAIN",
        "sasl.username": "${KAFKA_SASL_USERNAME}",  # Ortam değişkeninden okunur
        "sasl.password": "${KAFKA_SASL_PASSWORD}",  # Ortam değişkeninden okunur
    })
```

---

## Feature Extractor

Log metni → embedding vektörü dönüşümü Triton'a gönderilmeden önce şu adımlar uygulanır:

```
Ham Mesaj
    → Temizleme (whitespace, özel karakter normalizasyonu)
    → Template çıkarma ("Connection refused at {host}:{port}" gibi)
    → Token sayısı kontrolü (max 512 token — model limiti)
    → Triton HTTP endpoint'e gönderim
    → Vektör → Milvus'a yazma
```

### Batch İşleme

Yüksek verim için loglar batch halinde işlenir:

| Parametre | Varsayılan | Açıklama |
|---|---|---|
| `batch_size` | 64 | Tek Triton isteğindeki log sayısı |
| `batch_timeout_ms` | 500 | Batch dolmasa bile gönderme süresi |
| `max_retries` | 3 | Triton hatalarında yeniden deneme |
| `retry_backoff_ms` | 200 | Üstel geri çekilme başlangıcı |

---

## Hata Yönetimi

```mermaid
flowchart TD
    M[Mesaj Alındı] --> V{Geçerli mi?}
    V -->|Evet| P[İşle]
    V -->|Hayır| DLQ[Dead Letter Queue\nlogs.dlq]
    P --> T{Triton Erişilebilir?}
    T -->|Evet| OK[Başarıyla İşlendi\nOffset commit]
    T -->|Hayır| R{Retry < 3?}
    R -->|Evet| W[Bekle + Retry]
    R -->|Hayır| DLQ
    W --> T
```

### Dead Letter Queue

Geçersiz veya işlenemeyen mesajlar `logs.dlq` topic'ine yazılır. Bu topic:
- 30 günlük retention
- Günlük otomatik alert (DLQ mesaj sayısı > 100)
- Manuel inceleme ve yeniden işleme için altyapı içerir

---

## Monitoring Metrikleri

Pipeline aşağıdaki Prometheus metriklerini yayınlar:

| Metrik | Tür | Açıklama |
|---|---|---|
| `pipeline_messages_consumed_total` | Counter | Okunan toplam mesaj |
| `pipeline_messages_processed_total` | Counter | Başarıyla işlenen mesaj |
| `pipeline_dlq_messages_total` | Counter | DLQ'ya yazılan mesaj |
| `pipeline_processing_duration_seconds` | Histogram | Mesaj işleme süresi |
| `pipeline_batch_size` | Histogram | Ortalama batch boyutu |
| `pipeline_triton_errors_total` | Counter | Triton bağlantı/inference hataları |

---

## İlgili Belgeler

- [Architecture](./architecture.md)
- [Model Serving (Triton)](./model_serving.md)
- [RAG Pipeline](./rag_pipeline.md)
- [MLOps & Drift Monitoring](./mlops_drift.md)
