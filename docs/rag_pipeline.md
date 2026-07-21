# RAG Pipeline

## Genel Bakış

Bu belge, log analizi için uygulanan Retrieval-Augmented Generation (RAG) stratejisini açıklar. RAG pipeline; geçmiş log bağlamını semantik olarak alır, LLM'e zenginleştirilmiş prompt gönderir ve böylece doğru, bağlama dayalı analiz üretir.

---

## Neden RAG?

Log analizi için LLM'e salt ham log metni vermek yetersizdir:
- LLM, sistem'in normal davranış profilini bilmez
- Benzer geçmiş anomaliler model bağlamında yer almaz
- Uzun log dizileri context window'u aşar

RAG bu sorunları şu şekilde çözer: anlık log → vektör arama → ilgili geçmiş loglar + runbook → LLM'e birleşik prompt.

---

## Pipeline Akış Diyagramı

```mermaid
flowchart TD
    subgraph Indexing["📥 İndeksleme (Offline)"]
        HL[Geçmiş Loglar] --> CHK[Chunker]
        RB[Runbook / SOP Dokümanları] --> CHK
        CHK --> EMB[Triton Embedder]
        EMB --> VDB[(Milvus\nlog_vectors koleksiyonu)]
    end

    subgraph Retrieval["🔍 Sorgu Zamanı (Online)"]
        NL[Yeni Log] --> QEMB[Triton Embedder]
        QEMB --> SIM{Benzerlik Arama\nTop-K}
        VDB --> SIM
        SIM --> CTX[Bağlam Birleştirici]
        NL --> CTX
    end

    subgraph Generation["🧠 Üretim"]
        CTX --> PT[Prompt Builder]
        PT --> LLM[LLM Gateway]
        LLM --> OUT[Analiz + Öneri]
        OUT --> AG[Alert Generator]
    end
```

---

## Log Chunking Stratejisi

Log chunking, uzun log dizilerini anlam bütünlüğü korunarak vektöre uygun parçalara bölme sürecidir.

### Chunking Kuralları

```python
# src/rag/chunker.py

from dataclasses import dataclass
from typing import list

@dataclass
class LogChunk:
    chunk_id: str
    service: str
    start_timestamp: str
    end_timestamp: str
    log_count: int
    text: str          # Birleştirilmiş log metni
    severity_max: str  # En yüksek önem seviyesi


class LogChunker:
    """
    Stratejiler:
    1. Temporal: Zaman penceresine göre gruplama (varsayılan: 5 dakika)
    2. Semantic: Benzer konulu logları gruplama (trace_id, request_id)
    3. Session: Oturum/transaction bazlı gruplama
    """

    def __init__(
        self,
        strategy: str = "temporal",
        window_minutes: int = 5,
        max_tokens: int = 400,   # Triton model limiti altında tut
    ):
        self.strategy = strategy
        self.window_minutes = window_minutes
        self.max_tokens = max_tokens

    def chunk(self, logs: list[dict]) -> list[LogChunk]:
        if self.strategy == "temporal":
            return self._temporal_chunk(logs)
        elif self.strategy == "session":
            return self._session_chunk(logs)
        raise ValueError(f"Bilinmeyen strateji: {self.strategy}")

    def _temporal_chunk(self, logs: list[dict]) -> list[LogChunk]:
        """5 dakikalık pencereler halinde logları gruplar."""
        ...
```

### Token Sınırı Yönetimi

| Parametre | Değer | Açıklama |
|---|---|---|
| Max chunk tokens | 400 | Embedding modeli güvenli limiti |
| Overlap | 50 token | Pencereler arası bağlam sürekliliği |
| Max context tokens | 3000 | LLM prompt'una gönderilecek toplam bağlam |

---

## Vektör Veritabanı: Milvus

### Koleksiyon Şeması

```python
# src/rag/vector_store.py

from pymilvus import (
    CollectionSchema,
    FieldSchema,
    DataType,
    Collection,
    connections,
)
import os

def connect_milvus() -> None:
    """Milvus bağlantısı — kimlik bilgileri ortam değişkenlerinden okunur."""
    connections.connect(
        alias="default",
        host=os.environ["VECTOR_DB_HOST"],
        port=os.environ["VECTOR_DB_PORT"],
        # Kimlik doğrulama gerekiyorsa:
        # token=os.environ["VECTOR_DB_API_KEY"],
    )

LOG_VECTOR_SCHEMA = CollectionSchema(
    fields=[
        FieldSchema(name="chunk_id",         dtype=DataType.VARCHAR, max_length=64, is_primary=True),
        FieldSchema(name="service",           dtype=DataType.VARCHAR, max_length=128),
        FieldSchema(name="start_timestamp",   dtype=DataType.VARCHAR, max_length=32),
        FieldSchema(name="severity_max",      dtype=DataType.VARCHAR, max_length=16),
        FieldSchema(name="log_count",         dtype=DataType.INT32),
        FieldSchema(name="text_preview",      dtype=DataType.VARCHAR, max_length=512),
        FieldSchema(name="embedding",         dtype=DataType.FLOAT_VECTOR, dim=384),
    ],
    description="Log chunk vektörleri — semantik arama için"
)

def create_collection() -> Collection:
    col = Collection(name="log_vectors", schema=LOG_VECTOR_SCHEMA)
    # IVF_FLAT indeksi — hız/doğruluk dengesi için
    col.create_index(
        field_name="embedding",
        index_params={
            "metric_type": "COSINE",
            "index_type": "IVF_FLAT",
            "params": {"nlist": 1024},
        },
    )
    return col
```

### Top-K Arama

```python
def search_similar_logs(
    query_embedding: list[float],
    top_k: int = 5,
    filter_service: str | None = None,
) -> list[dict]:
    """
    Verilen embedding'e en benzer log chunk'larını döndürür.

    Args:
        query_embedding: 384 boyutlu sorgu vektörü
        top_k: Döndürülecek sonuç sayısı
        filter_service: Belirli bir servisle sınırla (opsiyonel)
    """
    col = Collection("log_vectors")
    col.load()

    expr = f'service == "{filter_service}"' if filter_service else None

    results = col.search(
        data=[query_embedding],
        anns_field="embedding",
        param={"metric_type": "COSINE", "params": {"nprobe": 64}},
        limit=top_k,
        expr=expr,
        output_fields=["service", "start_timestamp", "severity_max", "text_preview"],
    )
    return [hit.fields | {"score": hit.score} for hit in results[0]]
```

---

## Pinecone Alternatifi

Milvus yerine Pinecone kullanılıyorsa:

```python
# src/rag/pinecone_store.py

from pinecone import Pinecone
import os

def get_pinecone_index():
    """Pinecone istemcisi — API anahtarı ortam değişkeninden okunur."""
    pc = Pinecone(api_key=os.environ["VECTOR_DB_API_KEY"])
    return pc.Index(os.environ["PINECONE_INDEX_NAME"])
```

> **Güvenlik Notu:** `VECTOR_DB_API_KEY` değeri hiçbir zaman kaynak koduna gömülmemelidir. Kubernetes ortamında Secret olarak yönetilmeli; bkz. [deployment_k8s.md](./deployment_k8s.md).

---

## Prompt Builder

```python
# src/rag/prompt_builder.py

SYSTEM_PROMPT = """Sen bir production sistem uzmanısın. 
Sana verilen log analiz görevini aşağıdaki kurallara göre yanıtla:
1. Somut kanıtlara dayalı analiz yap.
2. Spekülatif olmayan, uygulanabilir öneriler sun.
3. Kritik güvenlik bulgularını açıkça belirt.
4. Yanıtını JSON formatında döndür."""

def build_prompt(current_log: str, context_chunks: list[dict]) -> str:
    context_text = "\n---\n".join(
        f"[{c['start_timestamp']} | {c['service']} | {c['severity_max']}]\n{c['text_preview']}"
        for c in context_chunks
    )
    return f"""## Mevcut Log
{current_log}

## Benzer Geçmiş Olaylar (Semantik Arama)
{context_text}

## Görev
Bu logu analiz et. Olası kök neden, etki alanı ve önerilen aksiyon adımlarını JSON olarak döndür:
{{
  "summary": "...",
  "root_cause_hypothesis": "...",
  "affected_components": [...],
  "severity": "LOW|MEDIUM|HIGH|CRITICAL",
  "recommended_actions": [...],
  "requires_immediate_action": true|false
}}"""
```

---

## LLM Gateway

```python
# src/rag/llm_gateway.py

import os
from openai import OpenAI

def get_llm_client() -> OpenAI:
    """OpenAI istemcisi — API anahtarı ortam değişkeninden okunur."""
    return OpenAI(api_key=os.environ["LLM_API_KEY"])

def analyze_log(prompt: str) -> dict:
    client = get_llm_client()
    response = client.chat.completions.create(
        model=os.environ.get("LLM_MODEL", "gpt-4o-mini"),
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user",   "content": prompt},
        ],
        response_format={"type": "json_object"},
        temperature=0.1,       # Deterministik analiz için düşük sıcaklık
        max_tokens=1024,
        timeout=30,
    )
    return response.choices[0].message.content
```

---

## Performans Hedefleri

| Metrik | Hedef |
|---|---|
| Vektör arama gecikmesi | < 50ms (p99) |
| LLM yanıt süresi | < 5s (p95) |
| Toplam RAG pipeline süresi | < 6s uçtan uca |
| Indexing throughput | > 500 chunk/saniye |

---

## İlgili Belgeler

- [Architecture](./architecture.md)
- [Model Serving (Triton)](./model_serving.md)
- [MLOps & Drift Monitoring](./mlops_drift.md)
- [API Reference](./api_reference.md)
