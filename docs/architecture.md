# System Architecture

## Genel Bakış

Bu belge, LLM-Powered Intelligent Log Analyzer & Alerting System'in üst düzey mimari tasarımını açıklar. Sistem; yüksek hacimli log akışlarını gerçek zamanlı olarak alır, sınıflandırır, semantik olarak analiz eder ve anormallikler için akıllı uyarılar üretir.

---

## Mimari Diyagram

```mermaid
flowchart TD
    subgraph Ingest["📥 Ingestion Layer"]
        A[Application Services] -->|structured logs| K[Apache Kafka]
        B[Infrastructure Agents] -->|system logs| K
        C[Security Sensors] -->|audit logs| K
    end

    subgraph Processing["⚙️ Processing Layer"]
        K -->|log stream| PP[Log Preprocessor]
        PP -->|normalized logs| FE[Feature Extractor]
        FE -->|embeddings request| TS[Triton Inference Server]
        TS -->|embedding vectors| VDB[(Vector DB\nMilvus / Pinecone)]
    end

    subgraph Intelligence["🧠 Intelligence Layer"]
        FE -->|classification request| TS
        TS -->|classification scores| CL[Log Classifier]
        VDB -->|similar log context| RAG[RAG Pipeline]
        RAG -->|enriched context| LLM[LLM Gateway\nOpenAI / vLLM]
        LLM -->|analysis & summary| AG[Alert Generator]
    end

    subgraph Observability["📊 Observability Layer"]
        CL --> DR[Drift Monitor\nEvidently AI]
        AG --> AM[Alert Manager\nPagerDuty / Slack]
        DR -->|retrain trigger| MLF[MLflow / Retraining Pipeline]
        AG --> ES[(Elasticsearch\nLog Store)]
    end

    subgraph APILayer["🔌 API Layer"]
        AG --> API[FastAPI REST API]
        ES --> API
        API --> UI[Dashboard / Grafana]
    end
```

---

## Bileşen Tanımları

### Apache Kafka

| Özellik | Değer |
|---|---|
| Rol | Merkezi log akış platformu |
| Topic yapısı | `logs.raw`, `logs.classified`, `logs.alerts` |
| Retention | Yapılandırılabilir (varsayılan: 7 gün) |
| Partition stratejisi | Service name'e göre key-based partitioning |

Kafka, sistemin tüm giriş katmanını oluşturur. Tüm kaynaklardan gelen loglar önce Kafka'ya yazılır; bu sayede işleme bileşenleri bağımsız ölçeklenebilir.

---

### Triton Inference Server

Triton, iki ayrı model grubunu barındırır:

1. **Embedding Modeli** — Log metinlerini vektöre dönüştürür (ör. `sentence-transformers/all-MiniLM-L6-v2`)
2. **Sınıflandırma Modeli** — Logu kategori ve önem derecesine göre etiketler

```
triton-model-repository/
├── log_embedder/
│   ├── 1/
│   │   └── model.onnx
│   └── config.pbtxt
└── log_classifier/
    ├── 1/
    │   └── model.onnx
    └── config.pbtxt
```

Triton, HTTP/gRPC üzerinden erişilir. Kimlik doğrulama için servis mesh (Istio) veya API Gateway katmanı kullanılır. **Model repository'ye doğrudan dış erişim verilmemelidir.**

---

### Vector Database (Milvus / Pinecone)

| Özellik | Açıklama |
|---|---|
| Amaç | Geçmiş log vektörlerinin semantik arama için saklanması |
| Koleksiyon | `log_vectors` |
| Vektör boyutu | 384 (MiniLM-L6) |
| Benzerlik metriği | Cosine similarity |
| TTL | Yapılandırılabilir (varsayılan: 30 gün) |

Vektör veritabanı kimlik bilgileri `${VECTOR_DB_API_KEY}` ve `${VECTOR_DB_HOST}` ortam değişkenleri üzerinden sağlanmalıdır.

---

### LLM Gateway

Sistem, LLM erişimini bir gateway katmanı üzerinden soyutlar. Bu katman:
- Rate limiting ve retry mekanizması sağlar
- Prompt injection koruması uygular
- Model maliyetlerini izler
- Gerektiğinde farklı sağlayıcılar arasında geçiş yapar (OpenAI → vLLM self-hosted)

LLM API anahtarı **asla kodda yer almamalıdır**. `${LLM_API_KEY}` ortam değişkeni veya Kubernetes Secret üzerinden enjekte edilmelidir.

---

## Veri Akışı Özeti

```
Log Kaynağı
    → Kafka (raw topic)
    → Preprocessor (parse, normalize, enrich)
    → Triton (embed + classify)
    → [Milvus için vektör indeksleme]
    → RAG Pipeline (context retrieval)
    → LLM (analiz üretimi)
    → Alert Generator
    → [Elasticsearch'e kayıt + PagerDuty/Slack bildirimi]
```

---

## Güvenlik Notları

- Bileşenler arası iletişim TLS ile şifrelenmelidir.
- Triton ve Vector DB iç ağda (private subnet) konumlandırılmalıdır.
- LLM Gateway üzerinden geçen tüm promptlar loglanmalı ve denetlenmelidir.
- Kubernetes ortamında servisler arası kimlik doğrulama için Istio mTLS kullanılmalıdır.
- Gizli bilgiler için bkz. [deployment_k8s.md](./deployment_k8s.md) — Kubernetes Secrets bölümü.

---

## İlgili Belgeler

- [Data Pipeline](./data_pipeline.md)
- [Model Serving (Triton)](./model_serving.md)
- [RAG Pipeline](./rag_pipeline.md)
- [Deployment (Kubernetes)](./deployment_k8s.md)
