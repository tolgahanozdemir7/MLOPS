# API Reference

## Genel Bakış

Bu belge, LLM Log Analyzer sisteminin RESTful API endpoint'lerini açıklar. API, FastAPI ile oluşturulmuştur ve OpenAPI 3.1 uyumludur.

**Base URL:**
- Development: `http://localhost:8000/api/v1`
- Production: `https://${API_HOST}/api/v1`

**Authentication:** Bearer token (`Authorization: Bearer ${ACCESS_TOKEN}`)

---

## Kimlik Doğrulama

Tüm endpoint'ler (health kontrolü hariç) JWT Bearer token gerektirir.

```http
GET /api/v1/logs HTTP/1.1
Host: ${API_HOST}
Authorization: Bearer ${ACCESS_TOKEN}
Content-Type: application/json
```

Token edinmek için kurumsal kimlik sağlayıcınız (IdP) üzerinden OAuth2 akışı kullanın. API anahtarları doğrudan istemci koduna gömülmemelidir.

---

## Sağlık Kontrolü

### `GET /health`

Sistemin genel sağlık durumunu döndürür. Kimlik doğrulama gerektirmez.

**Response: 200 OK**

```json
{
  "status": "healthy",
  "version": "1.0.0",
  "timestamp": "2024-06-15T14:23:01Z",
  "components": {
    "kafka": "healthy",
    "triton": "healthy",
    "vector_db": "healthy",
    "elasticsearch": "healthy",
    "llm_gateway": "healthy"
  }
}
```

**Response: 503 Service Unavailable** (bir veya daha fazla bileşen sağlıksız)

```json
{
  "status": "degraded",
  "components": {
    "kafka": "healthy",
    "triton": "unhealthy",
    "vector_db": "healthy",
    "elasticsearch": "healthy",
    "llm_gateway": "healthy"
  }
}
```

---

## Log Yönetimi

### `POST /api/v1/logs/analyze`

Tek bir log kaydını anında analiz eder. Pipeline'ı senkron olarak tetikler ve LLM analizini döndürür.

**Request Body**

```json
{
  "message": "Payment gateway timeout after 5000ms for transaction tx_abc123",
  "level": "ERROR",
  "service": "payment-service",
  "timestamp": "2024-06-15T14:23:01.123Z",
  "metadata": {
    "trace_id": "abc123",
    "host": "prod-api-03"
  }
}
```

| Alan | Tür | Zorunlu | Açıklama |
|---|---|---|---|
| `message` | string | ✅ | Ham log metni (max 4096 karakter) |
| `level` | string | ✅ | `DEBUG`, `INFO`, `WARN`, `ERROR`, `CRITICAL` |
| `service` | string | ✅ | Kaynak servis adı |
| `timestamp` | string (ISO8601) | ❌ | Varsayılan: şimdiki zaman |
| `metadata` | object | ❌ | Ek bağlam bilgileri |

**Response: 200 OK**

```json
{
  "analysis_id": "an_550e8400",
  "log_id": "550e8400-e29b-41d4-a716-446655440000",
  "classification": {
    "category": "PERF_DEGRADATION",
    "severity": "HIGH",
    "confidence": 0.94
  },
  "llm_analysis": {
    "summary": "Payment gateway gecikmesi tespit edildi. 5000ms timeout aşımı.",
    "root_cause_hypothesis": "Downstream ödeme servisinde yüksek latency veya bağlantı havuzu tükenmesi.",
    "affected_components": ["payment-service", "payment-gateway"],
    "severity": "HIGH",
    "recommended_actions": [
      "payment-gateway servis metriklerini kontrol edin",
      "Bağlantı havuzu boyutunu gözden geçirin",
      "Circuit breaker durumunu doğrulayın"
    ],
    "requires_immediate_action": true
  },
  "similar_incidents": [
    {
      "chunk_id": "ch_abc",
      "timestamp": "2024-06-10T08:15:00Z",
      "similarity_score": 0.92,
      "preview": "Payment timeout incidents from last week..."
    }
  ],
  "processing_time_ms": 1234
}
```

**Response: 400 Bad Request**

```json
{
  "error": "validation_error",
  "detail": [
    {
      "field": "message",
      "message": "Field required"
    }
  ]
}
```

---

### `GET /api/v1/logs`

Analiz edilmiş logları listeler ve filtreler.

**Query Parameters**

| Parametre | Tür | Varsayılan | Açıklama |
|---|---|---|---|
| `page` | integer | 1 | Sayfa numarası |
| `page_size` | integer | 20 | Sayfa başına kayıt (max: 100) |
| `service` | string | — | Servis adına göre filtrele |
| `severity` | string | — | `LOW`, `MEDIUM`, `HIGH`, `CRITICAL` |
| `start_time` | string (ISO8601) | Son 24s | Başlangıç zamanı |
| `end_time` | string (ISO8601) | Şimdi | Bitiş zamanı |
| `requires_action` | boolean | — | Yalnızca aksiyon gerektirenleri listele |

**Örnek İstek**

```http
GET /api/v1/logs?service=payment-service&severity=CRITICAL&page=1&page_size=10
Authorization: Bearer ${ACCESS_TOKEN}
```

**Response: 200 OK**

```json
{
  "data": [
    {
      "log_id": "550e8400-...",
      "timestamp": "2024-06-15T14:23:01Z",
      "service": "payment-service",
      "level": "ERROR",
      "message": "Payment gateway timeout...",
      "classification": {
        "category": "PERF_DEGRADATION",
        "severity": "HIGH"
      }
    }
  ],
  "pagination": {
    "page": 1,
    "page_size": 10,
    "total": 47,
    "total_pages": 5
  }
}
```

---

### `GET /api/v1/logs/{log_id}`

Belirtilen ID'ye sahip logu ve analizini getirir.

**Path Parameters:** `log_id` — UUID formatında log ID

**Response: 200 OK** — Tam analiz nesnesi (POST /logs/analyze yanıtıyla aynı yapı)

**Response: 404 Not Found**

```json
{
  "error": "not_found",
  "detail": "Log with id 'xyz' not found"
}
```

---

## Uyarı Yönetimi

### `GET /api/v1/alerts`

Aktif ve geçmiş uyarıları listeler.

**Query Parameters**

| Parametre | Tür | Açıklama |
|---|---|---|
| `status` | string | `open`, `acknowledged`, `resolved` |
| `severity` | string | `LOW`, `MEDIUM`, `HIGH`, `CRITICAL` |
| `service` | string | Servis adı filtresi |
| `start_time` | ISO8601 | — |
| `end_time` | ISO8601 | — |

**Response: 200 OK**

```json
{
  "data": [
    {
      "alert_id": "al_abc123",
      "created_at": "2024-06-15T14:23:01Z",
      "service": "payment-service",
      "severity": "HIGH",
      "status": "open",
      "summary": "Payment gateway gecikmesi tespit edildi",
      "log_ids": ["550e8400-...", "661f9511-..."],
      "requires_immediate_action": true
    }
  ],
  "pagination": { "page": 1, "page_size": 20, "total": 3 }
}
```

---

### `PATCH /api/v1/alerts/{alert_id}`

Uyarı durumunu günceller.

**Request Body**

```json
{
  "status": "acknowledged",
  "note": "İnceleniyor — @devops-team"
}
```

**Response: 200 OK**

```json
{
  "alert_id": "al_abc123",
  "status": "acknowledged",
  "updated_at": "2024-06-15T15:00:00Z"
}
```

---

## Model & Drift

### `GET /api/v1/model/status`

Aktif modelin sürüm ve performans bilgilerini döndürür.

**Response: 200 OK**

```json
{
  "active_version": "v2.3.1",
  "stage": "production",
  "deployed_at": "2024-06-10T09:00:00Z",
  "performance": {
    "f1_score": 0.91,
    "precision": 0.93,
    "recall": 0.89,
    "evaluated_at": "2024-06-15T00:00:00Z"
  },
  "drift": {
    "latest_score": 0.12,
    "threshold": 0.25,
    "status": "ok",
    "checked_at": "2024-06-15T13:00:00Z"
  }
}
```

---

### `POST /api/v1/model/retrain`

Yeniden eğitimi manuel olarak tetikler. Yalnızca `admin` rolü.

**Request Body**

```json
{
  "reason": "Yeni log formatı eklendi — payment-service v3.0",
  "data_start": "2024-05-01T00:00:00Z",
  "data_end": "2024-06-15T00:00:00Z"
}
```

**Response: 202 Accepted**

```json
{
  "job_id": "retrain_job_abc",
  "status": "triggered",
  "mlflow_run_url": "http://${MLFLOW_HOST}/experiments/1/runs/abc"
}
```

---

## HTTP Durum Kodları

| Kod | Anlam |
|---|---|
| 200 | Başarılı |
| 202 | Kabul edildi (async işlem başlatıldı) |
| 400 | Geçersiz istek (doğrulama hatası) |
| 401 | Kimlik doğrulama gerekli |
| 403 | Yetki yok |
| 404 | Kaynak bulunamadı |
| 429 | Rate limit aşıldı |
| 500 | Sunucu hatası |
| 503 | Servis kullanılamıyor |

---

## Rate Limiting

| Endpoint | Limit |
|---|---|
| `POST /logs/analyze` | 100 istek/dakika/kullanıcı |
| `GET /logs` | 300 istek/dakika/kullanıcı |
| `POST /model/retrain` | 5 istek/saat/kullanıcı |

Rate limit aşıldığında `429` durum kodu ve `Retry-After` header döner.

---

## İlgili Belgeler

- [Architecture](./architecture.md)
- [RAG Pipeline](./rag_pipeline.md)
- [Deployment (Kubernetes)](./deployment_k8s.md)
