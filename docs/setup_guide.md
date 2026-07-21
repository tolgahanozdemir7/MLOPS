# Setup Guide

## Genel Bakış

Bu kılavuz, LLM Log Analyzer projesini yerel geliştirme ortamında ayağa kaldırmak için gereken adımları açıklar. Production deployment için bkz. [deployment_k8s.md](./deployment_k8s.md).

---

## Ön Gereksinimler

| Araç | Minimum Sürüm | Notlar |
|---|---|---|
| Docker | 24.x | Docker Compose v2 dahil |
| Python | 3.10+ | `pyenv` ile yönetilmesi önerilir |
| Git | 2.40+ | — |
| NVIDIA Driver | 525+ | GPU tabanlı Triton için zorunlu |
| NVIDIA Container Toolkit | 1.14+ | GPU tabanlı Triton için zorunlu |

---

## Ortam Değişkenleri

**Güvenlik Uyarısı:** Gerçek değerleri hiçbir zaman kaynak koduna veya Git'e commit etmeyin.

Proje kök dizininde `.env.example` dosyasını kopyalayarak `.env` oluşturun:

```bash
cp .env.example .env
```

`.env` dosyasını düzenleyin ve boş değerleri doldurun:

```dotenv
# LLM Provider
LLM_PROVIDER=openai          # openai | vllm
LLM_API_KEY=                 # OpenAI API anahtarınızı buraya yazın
LLM_MODEL=gpt-4o-mini        # Kullanmak istediğiniz model

# Vector Database
VECTOR_DB_BACKEND=milvus     # milvus | pinecone
VECTOR_DB_HOST=localhost
VECTOR_DB_PORT=19530
VECTOR_DB_API_KEY=           # Pinecone kullanıyorsanız doldurun

# Kafka
KAFKA_BOOTSTRAP_SERVERS=localhost:9092
KAFKA_CONSUMER_GROUP=log-analyzer-group

# Application
APP_ENV=development
LOG_LEVEL=DEBUG
SECRET_KEY=                  # Rastgele güçlü bir değer üretin: openssl rand -hex 32

# Elasticsearch
ELASTICSEARCH_HOST=localhost
ELASTICSEARCH_PORT=9200
ELASTICSEARCH_USERNAME=elastic
ELASTICSEARCH_PASSWORD=      # Güçlü bir şifre belirleyin

# MLflow
MLFLOW_TRACKING_URI=http://localhost:5000
```

`.env` dosyası `.gitignore`'a eklenmiş olmalıdır. Bunu doğrulayın:

```bash
grep -q ".env" .gitignore && echo "OK" || echo "HATA: .env .gitignore içinde değil!"
```

---

## Python Bağımlılıkları

### requirements.txt

```txt
# Web Framework
fastapi==0.111.0
uvicorn[standard]==0.29.0

# Kafka
confluent-kafka==2.4.0

# Triton Client
tritonclient[http,grpc]==2.46.0

# Vector DB
pymilvus==2.4.3
pinecone-client==3.2.2

# LLM & Embeddings
openai==1.30.1
sentence-transformers==3.0.0
langchain==0.2.5
langchain-openai==0.1.8

# ML & Drift Monitoring
scikit-learn==1.5.0
evidently==0.4.28
mlflow==2.13.2

# Data Processing
pandas==2.2.2
numpy==1.26.4
pydantic==2.7.4
pydantic-settings==2.3.0

# Observability
prometheus-client==0.20.0
opentelemetry-sdk==1.25.0
opentelemetry-exporter-otlp==1.25.0

# Testing
pytest==8.2.2
pytest-asyncio==0.23.7
httpx==0.27.0
```

Sanal ortam oluşturun ve bağımlılıkları yükleyin:

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install --upgrade pip
pip install -r requirements.txt
```

---

## Docker Compose ile Yerel Ortam

Tüm altyapı bileşenlerini (Kafka, Milvus, Elasticsearch, MLflow) tek komutla başlatın:

```bash
docker compose up -d
```

### docker-compose.yml (Ana Servisler)

```yaml
version: "3.9"

services:
  zookeeper:
    image: confluentinc/cp-zookeeper:7.6.1
    environment:
      ZOOKEEPER_CLIENT_PORT: 2181
    healthcheck:
      test: ["CMD", "nc", "-z", "localhost", "2181"]
      interval: 10s
      retries: 5

  kafka:
    image: confluentinc/cp-kafka:7.6.1
    depends_on:
      zookeeper:
        condition: service_healthy
    ports:
      - "9092:9092"
    environment:
      KAFKA_BROKER_ID: 1
      KAFKA_ZOOKEEPER_CONNECT: zookeeper:2181
      KAFKA_ADVERTISED_LISTENERS: PLAINTEXT://localhost:9092
      KAFKA_AUTO_CREATE_TOPICS_ENABLE: "true"
    healthcheck:
      test: ["CMD", "kafka-broker-api-versions", "--bootstrap-server", "localhost:9092"]
      interval: 15s
      retries: 5

  milvus:
    image: milvusdb/milvus:v2.4.5
    ports:
      - "19530:19530"
    environment:
      ETCD_ENDPOINTS: etcd:2379
      MINIO_ADDRESS: minio:9000
    volumes:
      - milvus_data:/var/lib/milvus

  elasticsearch:
    image: docker.elastic.co/elasticsearch/elasticsearch:8.13.4
    ports:
      - "9200:9200"
    environment:
      - discovery.type=single-node
      - ELASTIC_PASSWORD=${ELASTICSEARCH_PASSWORD}
      - xpack.security.enabled=true
    volumes:
      - es_data:/usr/share/elasticsearch/data

  mlflow:
    image: ghcr.io/mlflow/mlflow:v2.13.2
    ports:
      - "5000:5000"
    command: mlflow server --host 0.0.0.0 --port 5000
    volumes:
      - mlflow_data:/mlflow

volumes:
  milvus_data:
  es_data:
  mlflow_data:
```

> **Not:** Triton Inference Server GPU gerektirdiği için Docker Compose dışında ayrıca başlatılır. Bkz. [model_serving.md](./model_serving.md).

---

## Servis Sağlık Kontrolü

Tüm servisler ayağa kalktıktan sonra:

```bash
# Kafka
docker compose exec kafka kafka-topics --bootstrap-server localhost:9092 --list

# Elasticsearch
curl -u elastic:${ELASTICSEARCH_PASSWORD} http://localhost:9200/_cluster/health

# Milvus
python -c "from pymilvus import connections; connections.connect(); print('Milvus OK')"

# MLflow
curl http://localhost:5000/health
```

---

## İlk Kafka Topic Kurulumu

```bash
docker compose exec kafka kafka-topics \
  --bootstrap-server localhost:9092 \
  --create --if-not-exists \
  --topic logs.raw \
  --partitions 6 \
  --replication-factor 1

docker compose exec kafka kafka-topics \
  --bootstrap-server localhost:9092 \
  --create --if-not-exists \
  --topic logs.classified \
  --partitions 6 \
  --replication-factor 1

docker compose exec kafka kafka-topics \
  --bootstrap-server localhost:9092 \
  --create --if-not-exists \
  --topic logs.alerts \
  --partitions 3 \
  --replication-factor 1
```

---

## Uygulamayı Başlatma

```bash
# API sunucusu
uvicorn src.api.main:app --reload --host 0.0.0.0 --port 8000

# Log consumer (ayrı terminal)
python -m src.pipeline.consumer

# Drift monitor (ayrı terminal)
python -m src.monitoring.drift_monitor
```

---

## Testleri Çalıştırma

```bash
# Tüm testler
pytest tests/ -v

# Sadece unit testler
pytest tests/unit/ -v

# Coverage raporu
pytest tests/ --cov=src --cov-report=html
```

---

## Sorun Giderme

| Sorun | Olası Neden | Çözüm |
|---|---|---|
| Kafka bağlantı hatası | Container henüz hazır değil | `docker compose ps` ile durum kontrol edin |
| Milvus connection refused | etcd / minio bağımlılığı | `docker compose logs milvus` inceleyin |
| `LLM_API_KEY` eksik | `.env` düzenlenmemiş | `.env` dosyasını kontrol edin |
| CUDA not found | Driver / toolkit kurulu değil | NVIDIA Container Toolkit kurun |

---

## İlgili Belgeler

- [Architecture](./architecture.md)
- [Data Pipeline](./data_pipeline.md)
- [Model Serving](./model_serving.md)
