# Technical Roadmap

## Genel Bakış

Bu belge, **LLM-Powered Intelligent Log Analyzer & Alerting System**'in MVP'den tam ölçekli üretim sistemine geçişini yöneten teknik yol haritasını tanımlar. Her aşama; net teslim edilebilirler, başarı kriterleri ve bağımlılıklar içerir.

---

## Yol Haritası Özeti

```mermaid
gantt
    title LLM Log Analyzer - Teknik Yol Haritası
    dateFormat  YYYY-MM
    axisFormat  %Y-%m

    section Faz 1: MVP
    Temel Altyapı Kurulumu        :done,    f1a, 2024-01, 2024-02
    Kafka Pipeline (tek topic)    :done,    f1b, 2024-02, 2024-03
    Kural Tabanlı Sınıflandırma   :done,    f1c, 2024-03, 2024-03
    REST API v1                   :done,    f1d, 2024-03, 2024-04

    section Faz 2: ML Entegrasyonu
    Triton Inference Server       :active,  f2a, 2024-04, 2024-05
    Embedding & Vektör Arama      :active,  f2b, 2024-05, 2024-06
    RAG Pipeline                  :         f2c, 2024-06, 2024-07
    LLM Gateway                   :         f2d, 2024-07, 2024-08

    section Faz 3: MLOps
    Drift Monitoring              :         f3a, 2024-08, 2024-09
    Otomatik Yeniden Eğitim       :         f3b, 2024-09, 2024-10
    Model Registry                :         f3c, 2024-10, 2024-11

    section Faz 4: Üretim
    Kubernetes Canary Deploy      :         f4a, 2024-11, 2024-12
    Multi-Tenant Mimari           :         f4b, 2024-12, 2025-01
    SLA & SLO Yönetimi            :         f4c, 2025-01, 2025-02
```

---

## Faz 1: MVP (Minimum Viable Product)

**Hedef:** Sistemi çalışır hale getir, temel log alımı ve kural tabanlı sınıflandırma.

### Teslim Edilebilirler

| ID | Bileşen | Açıklama | Durum |
|----|---------|----------|-------|
| F1-01 | Kafka Cluster | Tek broker, tek topic kurulumu | ✅ Tamamlandı |
| F1-02 | Log Preprocessor | Regex tabanlı normalize etme | ✅ Tamamlandı |
| F1-03 | Rule Engine | Kural tabanlı severity tahmini | ✅ Tamamlandı |
| F1-04 | REST API v1 | `/ingest`, `/query`, `/alerts` endpoint'leri | ✅ Tamamlandı |
| F1-05 | Docker Compose | Tüm servisler için yerel geliştirme ortamı | ✅ Tamamlandı |
| F1-06 | Temel Alerting | E-posta/Slack bildirimleri | ✅ Tamamlandı |

### MVP Mimari

```
Log Üreticileri → Kafka (1 broker) → Preprocessor → Rule Engine → Alert Manager
                                                          ↓
                                                    PostgreSQL (log store)
                                                          ↓
                                                      REST API
```

### Başarı Kriterleri

- [ ] Saniyede 1.000 log mesajı işlenebiliyor
- [ ] Kural tabanlı sınıflandırmada P99 gecikme < 50ms
- [ ] `CRITICAL` loglar için uyarı gönderim süresi < 5 saniye
- [ ] API uptime > %99 (geliştirme ortamında)

---

## Faz 2: ML Entegrasyonu

**Hedef:** Kural tabanlı sistemi, öğrenen bir ML modeli ve RAG pipeline'ı ile güçlendir.

### 2.1 — Triton Inference Server Entegrasyonu

**Tahmini Süre:** 4 hafta

```
Mevcut Durum:                   Hedef Durum:
Rule Engine                     Triton Inference Server
  └─ if "OOM" → CRITICAL          ├─ log-classifier (ONNX)
  └─ if "timeout" → ERROR         ├─ log-embedder (TensorRT)
  └─ else → INFO                  └─ anomaly-detector (PyTorch)
```

**Teknik Görevler:**

```bash
# Model dönüştürme pipeline'ı
src/
└── model_ops/
    ├── train_classifier.py       # Eğitim scripti
    ├── export_to_onnx.py         # ONNX export
    ├── optimize_tensorrt.py      # TensorRT optimizasyonu
    └── validate_model.py         # Doğruluk testi

# Triton model deposu
models/
└── log_classifier/
    ├── 1/
    │   └── model.onnx
    └── config.pbtxt
```

**Başarı Kriterleri:**
- Model doğruluğu > %92 (F1 score)
- Triton batch inference P99 < 20ms
- GPU kullanımı > %70

### 2.2 — Vektör Veritabanı ve Embedding Pipeline

**Tahmini Süre:** 3 hafta

```mermaid
flowchart LR
    A[Ham Log] --> B[Tokenizer]
    B --> C[Embedding Model\nTriton]
    C --> D[768-dim Vektör]
    D --> E{İndex Tipi}
    E -->|Üretim| F[Milvus Cluster\nHNSW Index]
    E -->|Geliştirme| G[Milvus Lite\nFlat Index]
    F --> H[Benzer Log Arama\nTop-K: 5]
```

**Teknik Kararlar:**

| Karar | Seçenek | Neden |
|-------|---------|-------|
| Vektör DB | Milvus | Self-hosted, GDPR uyumlu, büyük ölçek |
| Embedding Model | `all-MiniLM-L6-v2` → TensorRT | Hız/kalite dengesi |
| İndex | HNSW (M=16, ef=200) | ANN aramasında %99+ geri çağırma |
| Chunk Boyutu | 512 token, 64 overlap | Log bağlamını koruma |

### 2.3 — RAG Pipeline

**Tahmini Süre:** 4 hafta

```
Yeni Anormallik Logu
       ↓
  Embedding Üretimi (Triton)
       ↓
  Milvus'ta Top-5 Benzer Log Arama
       ↓
  Prompt Yapısı:
  ┌─────────────────────────────────┐
  │ System: "Sen bir log analiz..." │
  │ Context: [5 benzer örnek]       │
  │ Query: "Bu logu analiz et..."   │
  └─────────────────────────────────┘
       ↓
  LLM (GPT-4 / vLLM)
       ↓
  Yapılandırılmış JSON Yanıt
  { "severity": "CRITICAL",
    "root_cause": "...",
    "action": "..." }
```

**Başarı Kriterleri:**
- RAG pipeline P95 gecikme < 2 saniye
- LLM yanıt kalitesi (insan değerlendirmesi) > %85
- Yanlış pozitif uyarı oranı < %5

### 2.4 — LLM Gateway

**Tahmini Süre:** 3 hafta

```python
# LLM Gateway: Sağlayıcı bağımsız soyutlama
class LLMGateway:
    providers = {
        "openai":   OpenAIProvider,     # Üretim
        "vllm":     vLLMProvider,       # Self-hosted (maliyet optimizasyonu)
        "anthropic": AnthropicProvider, # Yedek
    }

    # Özellikler:
    # - Otomatik fallback zinciri
    # - Token maliyet takibi
    # - Rate limiting & retry
    # - Prompt şablon yönetimi
```

---

## Faz 3: MLOps ve Gözlemlenebilirlik

**Hedef:** Modelleri izle, drift'i tespit et ve yeniden eğitimi otomatikleştir.

### 3.1 — Drift Monitoring

**Tahmini Süre:** 3 hafta

```mermaid
flowchart TD
    A[Canlı Log Akışı] --> B[Feature Store\nRedis]
    B --> C[Evidently AI\nDrift Detector]
    C -->|drift_score > 0.15| D{Alarm Tipi}
    D -->|Veri Drifti| E[Slack Bildirimi\n+ Jira Ticket]
    D -->|Model Drifti| F[Otomatik Yeniden Eğitim\nTetikleyicisi]
    F --> G[MLflow Experiment]
    G -->|Yeni Model Daha İyi?| H[Model Registry\nv2.x Staging]
    H -->|Onay Sonrası| I[Üretim Dağıtımı]
```

**İzlenen Metrikler:**

| Metrik | Eşik | Aksiyon |
|--------|------|---------|
| PSI (Population Stability Index) | > 0.2 | Kritik uyarı |
| KL Divergence (özellik dist.) | > 0.15 | Yeniden eğitim tetikle |
| Model Doğruluğu (rolling 24h) | < %88 | Acil uyarı |
| Veri Kalitesi Skoru | < %95 | Pipeline durdur |

### 3.2 — Otomatik Yeniden Eğitim Pipeline'ı

**Tahmini Süre:** 4 hafta

```
Drift Tespiti
     ↓
Airflow DAG: retrain_log_classifier
     ├── 1. Veri toplama (son 30 gün)
     ├── 2. Veri doğrulama (Great Expectations)
     ├── 3. Model eğitimi (distributed, Ray Train)
     ├── 4. Değerlendirme (>= mevcut modelden iyi mi?)
     ├── 5. ONNX export + TensorRT optimizasyonu
     └── 6. MLflow'a kayıt → Staging
```

### 3.3 — Model Registry

**Tahmini Süre:** 2 hafta

```
MLflow Model Registry Aşamaları:
  Staging → [Manuel Onay] → Production → [Otomatik Arşiv] → Archived

Model Metadata:
  - Eğitim verisi versiyonu (DVC hash)
  - Performans metrikleri (F1, precision, recall)
  - Drift skoru (eğitim anındaki)
  - Dağıtım geçmişi
  - Sorumluluk sahibi (owner)
```

**Başarı Kriterleri:**
- Drift tespiti P95 < 30 dakika
- Yeniden eğitim pipeline süresi < 4 saat
- Model geçmişi tam izlenebilirlik (end-to-end lineage)

---

## Faz 4: Tam Ölçekli Üretim

**Hedef:** Yüksek erişilebilirlik, çok kiracılı mimari ve SLA yönetimi.

### 4.1 — Kubernetes Canary Dağıtımı

**Tahmini Süre:** 3 hafta

```
Mevcut Trafik Dağılımı → Yeni Sürüm Dağıtımında:

v1.x (Stable): ████████████████ 90%
v2.x (Canary): ████             10%

Canary Koşulları:
  ✅ Hata oranı < %1
  ✅ P99 gecikme artışı < %15
  ✅ Drift skoru stabil

Tam Geçiş:
v2.x (Stable): ████████████████████ 100%
```

Detaylı Kubernetes dağıtım kılavuzu için `deployment_k8s.md` belgesine bakın.

### 4.2 — Multi-Tenant Mimari

**Tahmini Süre:** 6 hafta

```
                    ┌─────────────────────────────────┐
                    │        API Gateway               │
                    │  (Kong / AWS API Gateway)        │
                    └─────────┬───────────┬────────────┘
                              │           │
                    ┌─────────▼──┐   ┌────▼────────┐
                    │  Tenant A  │   │  Tenant B   │
                    │ Namespace  │   │  Namespace  │
                    │ ─────────  │   │ ─────────── │
                    │ Kafka NS-A │   │ Kafka NS-B  │
                    │ Milvus Col │   │ Milvus Col  │
                    │ (isolated) │   │ (isolated)  │
                    └────────────┘   └─────────────┘
```

**İzolasyon Katmanları:**

| Katman | İzolasyon Yöntemi |
|--------|-------------------|
| Veri | Ayrı Kafka topic'leri |
| Vektörler | Milvus collection izolasyonu |
| API | JWT + tenant claim |
| Compute | K8s namespace + resource quota |
| Faturalama | Token + işlem bazlı |

### 4.3 — SLA ve SLO Yönetimi

**Tahmini Süre:** 3 hafta

**Hedef SLO'lar:**

| Metrik | SLO Hedefi | Ölçüm Yöntemi |
|--------|-----------|---------------|
| API Kullanılabilirlik | %99.9 (monthly) | Blackbox probe |
| Log Alım Gecikmesi P99 | < 500ms | Kafka consumer lag |
| Uyarı Teslimat Süresi | < 30 saniye | End-to-end tracing |
| RAG Yanıt Süresi P95 | < 3 saniye | Distributed trace |
| Veri Kaybı | 0 (at-least-once) | Kafka offset monitoring |

**Hata Bütçesi:**
```
%99.9 SLO = Aylık 43.8 dakika kesinti izni
Hata bütçesi tükenmesi → Feature freeze + öncelik değişikliği
```

---

## Teknik Borç Takibi

Kasıtlı olarak ertelenen teknik kararlar:

| ID | Kalem | Faz | Neden Ertelendi |
|----|-------|-----|-----------------|
| TD-01 | Kafka Schema Registry entegrasyonu | Faz 2 sonu | MVP için overhead fazla |
| TD-02 | gRPC API (REST yerine) | Faz 3 | Başlangıç için REST yeterli |
| TD-03 | Tam immutable infrastructure | Faz 4 | Ekip olgunluğu bekleniyor |
| TD-04 | Çoklu bölge (multi-region) | Faz 4 sonu | Maliyet/fayda analizi yapılıyor |
| TD-05 | Streaming SQL (Flink) | Faz 3 | Kafka Streams ilk aşamada yeterli |

---

## Bağımlılık Haritası

```
Faz 1 (MVP)
    ↓ gerekli
Faz 2.1 (Triton) ──────────────────┐
    ↓ gerekli                       │
Faz 2.2 (Vektör DB)                 │
    ↓ gerekli                       │
Faz 2.3 (RAG) + 2.4 (LLM GW) ──────┤
    ↓ gerekli                       │
Faz 3.1 (Drift) ────────────────────┤
    ↓ gerekli                       │
Faz 3.2 (Oto. Eğitim) + 3.3 ────────┤
    ↓ gerekli                       │
Faz 4.1 (K8s Canary) ←─────────────┘
    ↓ paralel
Faz 4.2 (Multi-Tenant) + 4.3 (SLA)
```

---

## Karar Günlüğü (Architecture Decision Records)

| ADR | Karar | Tarih | Durum |
|-----|-------|-------|-------|
| ADR-001 | Vektör DB olarak Milvus seçildi (Pinecone yerine) | 2024-01 | Kabul edildi |
| ADR-002 | LLM Gateway soyutlama katmanı eklendi | 2024-03 | Kabul edildi |
| ADR-003 | ONNX → TensorRT optimizasyon pipeline'ı | 2024-04 | Değerlendiriliyor |
| ADR-004 | Kafka Streams yerine Apache Flink (Faz 3+) | 2024-05 | Açık |

---

*Son güncelleme: v1.0.0 — Bu belge her sprint sonunda güncellenir.*
