# Model Serving with Triton Inference Server

## Genel Bakış

Bu belge, log sınıflandırma ve embedding modellerinin NVIDIA Triton Inference Server üzerinde nasıl yapılandırıldığını açıklar. Triton; yüksek verimli, düşük gecikmeli model servis altyapısı sağlar ve HTTP/gRPC protokollerini destekler.

---

## Model Repository Yapısı

```
triton-model-repository/
├── log_embedder/
│   ├── 1/
│   │   └── model.onnx          # ONNX formatına dışa aktarılmış embedding modeli
│   └── config.pbtxt
├── log_classifier/
│   ├── 1/
│   │   └── model.onnx          # ONNX formatına dışa aktarılmış sınıflandırma modeli
│   └── config.pbtxt
└── log_analysis_ensemble/
    └── config.pbtxt            # Embed + Classify zincirini birleştiren ensemble
```

---

## Konfigürasyon Dosyaları

### log_embedder/config.pbtxt

```protobuf
name: "log_embedder"
backend: "onnxruntime"
max_batch_size: 64

input [
  {
    name: "input_ids"
    data_type: TYPE_INT64
    dims: [ -1, 512 ]   # [batch, sequence_length] — dinamik
  },
  {
    name: "attention_mask"
    data_type: TYPE_INT64
    dims: [ -1, 512 ]
  }
]

output [
  {
    name: "sentence_embedding"
    data_type: TYPE_FP32
    dims: [ -1, 384 ]   # [batch, embedding_dim]
  }
]

dynamic_batching {
  preferred_batch_size: [ 16, 32, 64 ]
  max_queue_delay_microseconds: 5000
}

instance_group [
  {
    count: 2
    kind: KIND_GPU
    gpus: [ 0 ]
  }
]

optimization {
  execution_accelerators {
    gpu_execution_accelerator: [
      {
        name: "tensorrt"
        parameters {
          key: "precision_mode"
          value: "FP16"
        }
      }
    ]
  }
}
```

---

### log_classifier/config.pbtxt

```protobuf
name: "log_classifier"
backend: "onnxruntime"
max_batch_size: 64

input [
  {
    name: "embedding"
    data_type: TYPE_FP32
    dims: [ -1, 384 ]
  }
]

output [
  {
    name: "category_logits"
    data_type: TYPE_FP32
    dims: [ -1, 8 ]     # 8 log kategorisi: INFO, WARN, ERROR, CRITICAL,
                         # AUTH_FAILURE, PERF_DEGRADATION, ANOMALY, SECURITY
  },
  {
    name: "severity_score"
    data_type: TYPE_FP32
    dims: [ -1, 1 ]     # 0.0 – 1.0 arası normalleştirilmiş önem skoru
  }
]

dynamic_batching {
  preferred_batch_size: [ 32, 64 ]
  max_queue_delay_microseconds: 3000
}

instance_group [
  {
    count: 1
    kind: KIND_GPU
    gpus: [ 0 ]
  }
]
```

---

### log_analysis_ensemble/config.pbtxt

```protobuf
name: "log_analysis_ensemble"
platform: "ensemble"
max_batch_size: 64

input [
  {
    name: "input_ids"
    data_type: TYPE_INT64
    dims: [ -1, 512 ]
  },
  {
    name: "attention_mask"
    data_type: TYPE_INT64
    dims: [ -1, 512 ]
  }
]

output [
  {
    name: "sentence_embedding"
    data_type: TYPE_FP32
    dims: [ -1, 384 ]
  },
  {
    name: "category_logits"
    data_type: TYPE_FP32
    dims: [ -1, 8 ]
  },
  {
    name: "severity_score"
    data_type: TYPE_FP32
    dims: [ -1, 1 ]
  }
]

ensemble_scheduling {
  step [
    {
      model_name: "log_embedder"
      model_version: -1
      input_map {
        key: "input_ids"
        value: "input_ids"
      }
      input_map {
        key: "attention_mask"
        value: "attention_mask"
      }
      output_map {
        key: "sentence_embedding"
        value: "embedding_output"
      }
    },
    {
      model_name: "log_classifier"
      model_version: -1
      input_map {
        key: "embedding"
        value: "embedding_output"
      }
      output_map {
        key: "category_logits"
        value: "category_logits"
      }
      output_map {
        key: "severity_score"
        value: "severity_score"
      }
    }
  ]
}
```

---

## Triton Sunucuyu Başlatma

### GPU ile (Production)

```bash
docker run --gpus all --rm \
  -p 8000:8000 \   # HTTP
  -p 8001:8001 \   # gRPC
  -p 8002:8002 \   # Metrics (Prometheus)
  -v $(pwd)/triton-model-repository:/models \
  nvcr.io/nvidia/tritonserver:24.05-py3 \
  tritonserver \
    --model-repository=/models \
    --strict-model-config=true \
    --log-verbose=1 \
    --metrics-port=8002
```

### CPU ile (Geliştirme / Test)

```bash
docker run --rm \
  -p 8000:8000 -p 8001:8001 -p 8002:8002 \
  -v $(pwd)/triton-model-repository:/models \
  nvcr.io/nvidia/tritonserver:24.05-py3-cpu \
  tritonserver \
    --model-repository=/models \
    --strict-model-config=false
```

> **Güvenlik Notu:** Triton'un HTTP ve gRPC portları (8000, 8001) yalnızca internal network'te erişilebilir olmalıdır. Public internet'e açılmamalıdır. Kubernetes ortamında ClusterIP servisi kullanın.

---

## Python Client Örneği

```python
# src/inference/triton_client.py

import tritonclient.http as httpclient
import numpy as np
from typing import tuple

class TritonLogAnalyzer:
    def __init__(self, url: str = "localhost:8000"):
        # URL ortam değişkeninden okunmalıdır
        self.client = httpclient.InferenceServerClient(url=url)

    def analyze(
        self,
        input_ids: np.ndarray,
        attention_mask: np.ndarray,
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """
        Log batch'ini embedding + sınıflandırma pipeline'ından geçirir.

        Args:
            input_ids: shape (batch, 512)
            attention_mask: shape (batch, 512)

        Returns:
            embeddings: (batch, 384)
            category_logits: (batch, 8)
            severity_scores: (batch, 1)
        """
        inputs = [
            httpclient.InferInput("input_ids", input_ids.shape, "INT64"),
            httpclient.InferInput("attention_mask", attention_mask.shape, "INT64"),
        ]
        inputs[0].set_data_from_numpy(input_ids)
        inputs[1].set_data_from_numpy(attention_mask)

        outputs = [
            httpclient.InferRequestedOutput("sentence_embedding"),
            httpclient.InferRequestedOutput("category_logits"),
            httpclient.InferRequestedOutput("severity_score"),
        ]

        response = self.client.infer(
            model_name="log_analysis_ensemble",
            inputs=inputs,
            outputs=outputs,
        )

        return (
            response.as_numpy("sentence_embedding"),
            response.as_numpy("category_logits"),
            response.as_numpy("severity_score"),
        )
```

---

## Model Güncelleme (Hot Reload)

Triton, model repository'yi izler. Yeni model versiyonu eklemek için:

```bash
# Yeni ONNX modelini kopyala
cp new_model.onnx triton-model-repository/log_classifier/2/model.onnx

# Triton otomatik olarak tespit eder ve yükler
# Model repo polling interval: 5 saniye (varsayılan)
```

Aktif versiyon değiştirmek için:

```bash
curl -X POST http://localhost:8000/v2/repository/models/log_classifier/load \
  -H "Content-Type: application/json" \
  -d '{"parameters": {"version": "2"}}'
```

---

## Sağlık Kontrolü ve Metrikler

```bash
# Sunucu canlılık kontrolü
curl http://localhost:8000/v2/health/live

# Model hazır mı?
curl http://localhost:8000/v2/models/log_analysis_ensemble/ready

# Prometheus metrikleri
curl http://localhost:8002/metrics | grep nv_inference
```

Önemli Triton metrikleri:

| Metrik | Açıklama |
|---|---|
| `nv_inference_request_success` | Başarılı inference sayısı |
| `nv_inference_queue_duration_us` | Kuyruğta bekleme süresi (µs) |
| `nv_inference_compute_duration_us` | GPU'da hesaplama süresi (µs) |
| `nv_gpu_utilization` | GPU kullanım yüzdesi |
| `nv_gpu_memory_used_bytes` | Kullanılan GPU belleği |

---

## Model Dışa Aktarma (PyTorch → ONNX)

```python
# scripts/export_to_onnx.py

import torch
from transformers import AutoTokenizer, AutoModel

model_name = "sentence-transformers/all-MiniLM-L6-v2"
tokenizer = AutoTokenizer.from_pretrained(model_name)
model = AutoModel.from_pretrained(model_name)
model.eval()

dummy_input = tokenizer(
    ["sample log message"],
    return_tensors="pt",
    padding="max_length",
    max_length=512,
    truncation=True,
)

torch.onnx.export(
    model,
    (dummy_input["input_ids"], dummy_input["attention_mask"]),
    "triton-model-repository/log_embedder/1/model.onnx",
    input_names=["input_ids", "attention_mask"],
    output_names=["sentence_embedding"],
    dynamic_axes={
        "input_ids": {0: "batch", 1: "sequence"},
        "attention_mask": {0: "batch", 1: "sequence"},
        "sentence_embedding": {0: "batch"},
    },
    opset_version=17,
)
print("Model başarıyla dışa aktarıldı.")
```

---

## İlgili Belgeler

- [Architecture](./architecture.md)
- [Data Pipeline](./data_pipeline.md)
- [RAG Pipeline](./rag_pipeline.md)
- [Deployment (Kubernetes)](./deployment_k8s.md)
