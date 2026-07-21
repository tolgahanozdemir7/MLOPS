# Contributing Guide

## Genel Bakış

Bu belge, **LLM-Powered Intelligent Log Analyzer & Alerting System** projesine katkıda bulunmak isteyen geliştiriciler için standart kuralları, iş akışlarını ve beklentileri tanımlar. Kaliteli, sürdürülebilir ve güvenli bir kod tabanı oluşturmak için bu kılavuzu dikkatlice oku.

---

## İçindekiler

1. [Geliştirme Ortamı Kurulumu](#1-geliştirme-ortamı-kurulumu)
2. [Branching Stratejisi](#2-branching-stratejisi)
3. [Commit Mesajı Standartları](#3-commit-mesajı-standartları)
4. [Pull Request Süreci](#4-pull-request-süreci)
5. [Kod Kalitesi ve Linting](#5-kod-kalitesi-ve-linting)
6. [Test Gereksinimleri](#6-test-gereksinimleri)
7. [Dokümantasyon Standartları](#7-dokümantasyon-standartları)
8. [Güvenlik Politikası](#8-güvenlik-politikası)
9. [Davranış Kuralları](#9-davranış-kuralları)

---

## 1. Geliştirme Ortamı Kurulumu

Projeye katkıda bulunmadan önce yerel geliştirme ortamını hazırlamalısın. Detaylı kurulum için `setup_guide.md` belgesine başvur.

### Hızlı Başlangıç

```bash
# 1. Repository'yi fork'la ve klonla
git clone https://github.com/YOUR_USERNAME/llm-log-analyzer.git
cd llm-log-analyzer

# 2. Upstream remote'u ekle
git remote add upstream https://github.com/ORG/llm-log-analyzer.git

# 3. Python sanal ortamı oluştur
python -m venv .venv
source .venv/bin/activate        # Linux/macOS
.venv\Scripts\activate           # Windows

# 4. Bağımlılıkları yükle (geliştirme araçları dahil)
pip install -r requirements.txt
pip install -r requirements-dev.txt

# 5. Pre-commit hook'larını etkinleştir
pre-commit install
```

### Gerekli Araçlar

| Araç | Versiyon | Kullanım Amacı |
|------|----------|---------------|
| Python | >= 3.10 | Ana dil |
| Docker & Docker Compose | >= 24.0 | Servis orkestrasyonu |
| kubectl | >= 1.28 | Kubernetes yönetimi |
| pre-commit | >= 3.5 | Git hook yönetimi |
| pytest | >= 7.4 | Test çalıştırıcı |

---

## 2. Branching Stratejisi

Proje **GitFlow** stratejisini temel alan şu branch yapısını kullanır:

```
main          ← Üretim kodu (korumalı, doğrudan push yasak)
│
develop       ← Entegrasyon branch'i (korumalı)
│
├── feature/  ← Yeni özellikler
├── fix/      ← Hata düzeltmeleri
├── docs/     ← Sadece dokümantasyon değişiklikleri
├── refactor/ ← Yeniden yapılandırma (davranış değişikliği yok)
└── hotfix/   ← Üretim acil düzeltmeleri (main'den açılır)
```

### Branch Adlandırma Kuralları

```
feature/TICKET-123-kafka-consumer-optimization
fix/TICKET-456-vector-search-timeout
docs/update-rag-pipeline-guide
hotfix/TICKET-789-triton-oom-crash
```

> **Kural:** Her branch mutlaka bir ticket numarasına referans içermeli.  
> `main` ve `develop` branch'lerine doğrudan push **yasaktır**.

---

## 3. Commit Mesajı Standartları

Proje **Conventional Commits** spesifikasyonunu kullanır.

### Format

```
<type>(<scope>): <kısa açıklama>

[isteğe bağlı gövde - neden yapıldığı, ne değişti]

[isteğe bağlı footer - BREAKING CHANGE, issue referansları]
```

### Geçerli Tipler

| Tip | Kullanım Durumu |
|-----|----------------|
| `feat` | Yeni özellik |
| `fix` | Hata düzeltme |
| `docs` | Sadece dokümantasyon |
| `style` | Kod formatı (mantık değişikliği yok) |
| `refactor` | Yeniden yapılandırma |
| `test` | Test ekleme veya güncelleme |
| `chore` | Build, CI, bağımlılık güncellemeleri |
| `perf` | Performans iyileştirmesi |

### Örnekler

```
feat(kafka): add dead-letter-queue support for failed log events

fix(triton): resolve gRPC timeout when batch size exceeds 512

docs(rag): clarify Milvus index configuration steps

perf(embedding): switch to async batch embedding, reduces latency 40%

BREAKING CHANGE: LOG_KAFKA_TOPIC env variable renamed to KAFKA_LOG_TOPIC
Closes #234
```

---

## 4. Pull Request Süreci

### PR Açmadan Önce Kontrol Listesi

- [ ] Branch, `develop`'tan açıldı (hotfix hariç)
- [ ] `upstream/develop`'a göre rebase yapıldı
- [ ] Tüm testler başarılı: `pytest --cov=src tests/`
- [ ] Linting temiz: `ruff check . && mypy src/`
- [ ] İlgili dokümantasyon güncellendi
- [ ] `CHANGELOG.md` güncellendi (büyük değişiklikler için)

### PR Şablonu

PR açarken aşağıdaki yapıyı kullan:

```markdown
## Özet
<!-- Değişikliği 2-3 cümleyle açıkla -->

## Değişiklik Türü
- [ ] Yeni özellik (feat)
- [ ] Hata düzeltme (fix)
- [ ] Yeniden yapılandırma (refactor)
- [ ] Dokümantasyon (docs)
- [ ] Diğer: ___

## Test Edildi mi?
- [ ] Unit testler eklendi/güncellendi
- [ ] Integration testler geçiyor
- [ ] Manuel test yapıldı (varsa adımları yaz)

## İlgili Issue
Closes #ISSUE_NUMBER

## Ekran Görüntüsü / Log Çıktısı (varsa)
```

### Review Süreci

```
Geliştirici → PR Açar
     ↓
CI Pipeline (otomatik: lint + test + build)
     ↓
En az 1 reviewer onayı
     ↓
Maintainer: Squash & Merge → develop
```

> **Not:** CI pipeline başarısız olan PR'lar merge edilmez.

---

## 5. Kod Kalitesi ve Linting

Proje şu araçları zorunlu kılar:

### Araçlar ve Konfigürasyon

```toml
# pyproject.toml

[tool.ruff]
line-length = 100
select = ["E", "F", "I", "N", "UP", "ANN", "S", "B"]
ignore = ["ANN101", "ANN102"]

[tool.mypy]
python_version = "3.10"
strict = true
ignore_missing_imports = true

[tool.pytest.ini_options]
testpaths = ["tests"]
asyncio_mode = "auto"
```

### Komutlar

```bash
# Kod formatla
ruff format .

# Lint kontrolü
ruff check .

# Tip kontrolü
mypy src/

# Tüm kontrolleri çalıştır
make lint
```

### Pre-commit Hook'ları

`.pre-commit-config.yaml` içindeki hook'lar her commit öncesi otomatik çalışır:

```yaml
repos:
  - repo: https://github.com/astral-sh/ruff-pre-commit
    rev: v0.4.0
    hooks:
      - id: ruff
        args: [--fix]
      - id: ruff-format

  - repo: https://github.com/pre-commit/mirrors-mypy
    rev: v1.8.0
    hooks:
      - id: mypy
        additional_dependencies: [types-requests]

  - repo: https://github.com/pre-commit/pre-commit-hooks
    rev: v4.5.0
    hooks:
      - id: trailing-whitespace
      - id: end-of-file-fixer
      - id: check-yaml
      - id: check-json
      - id: detect-private-key
```

---

## 6. Test Gereksinimleri

### Test Piramidi

```
        ┌──────────────────┐
        │   E2E Tests      │  ← Az sayıda, kritik akışlar
        │   (10%)          │
        ├──────────────────┤
        │ Integration Tests│  ← Servis sınırları
        │   (30%)          │
        ├──────────────────┤
        │   Unit Tests     │  ← İş mantığı, hızlı
        │   (60%)          │
        └──────────────────┘
```

### Test Yazma Kuralları

```python
# DOĞRU: Açıklayıcı test ismi, düzenlenmiş arrange/act/assert
def test_log_classifier_returns_critical_for_oom_pattern():
    # Arrange
    raw_log = "FATAL: Out of memory - kill process 1234"
    classifier = LogClassifier(model_path="tests/fixtures/mock_model")

    # Act
    result = classifier.predict(raw_log)

    # Assert
    assert result.severity == Severity.CRITICAL
    assert result.confidence >= 0.90
```

### Kapsam Eşiği

```bash
# Minimum %80 kapsam zorunludur
pytest --cov=src --cov-fail-under=80 tests/
```

### Test Dizini Yapısı

```
tests/
├── unit/
│   ├── test_log_preprocessor.py
│   ├── test_feature_extractor.py
│   └── test_alert_router.py
├── integration/
│   ├── test_kafka_consumer.py
│   ├── test_triton_client.py
│   └── test_milvus_connector.py
├── e2e/
│   └── test_full_pipeline.py
└── fixtures/
    ├── sample_logs.json
    └── mock_model/
```

---

## 7. Dokümantasyon Standartları

### Kod İçi Dokümantasyon

```python
def classify_log(log_entry: LogEntry, threshold: float = 0.85) -> ClassificationResult:
    """
    Verilen log girdisini önceden eğitilmiş model ile sınıflandırır.

    Args:
        log_entry: Normalize edilmiş log objesi. `LogEntry` dataclass'ına bakın.
        threshold: Minimum güven skoru. Bu değerin altındaki tahminler
                   `UNKNOWN` olarak işaretlenir. Varsayılan: 0.85.

    Returns:
        ClassificationResult: Tahmin edilen severity, label ve confidence içerir.

    Raises:
        TritonConnectionError: Triton Inference Server erişilemez olduğunda.
        InvalidLogFormatError: Log girdisi beklenen şemayı karşılamadığında.

    Example:
        >>> entry = LogEntry(message="Connection refused", source="nginx")
        >>> result = classify_log(entry)
        >>> print(result.severity)
        Severity.ERROR
    """
```

### `/docs` Güncellemeleri

Kod değişikliğin ilgili bir `/docs/*.md` dosyasını etkiliyorsa, aynı PR içinde güncelle. Ayrı bir "docs PR" açma.

---

## 8. Güvenlik Politikası

### Asla Commit Etme

- API anahtarları, şifreler, token'lar
- `.env` dosyaları (`.env.example` → evet, `.env` → hayır)
- Özel sertifikalar veya SSH anahtarları
- Üretim veritabanı bağlantı bilgileri

### Güvenlik Açığı Bildirme

Güvenlik açığı keşfedersen **asla public issue açma**. Bunun yerine:

1. `security@project-domain.com` adresine şifreli e-posta gönder
2. GitHub'ın "Private Security Advisory" özelliğini kullan
3. 90 gün responsible disclosure süresine uy

---

## 9. Davranış Kuralları

Bu proje [Contributor Covenant](https://www.contributor-covenant.org/version/2/1/code_of_conduct/) v2.1'i benimser.

### Temel İlkeler

- Kapsayıcı ve saygılı bir dil kullan
- Farklı bakış açılarına ve deneyimlere saygı göster
- Yapıcı eleştiriyi güleryüzle kabul et
- Topluluk için en iyi olanı önceliklendir

### Kabul Edilemez Davranışlar

- Cinsiyetçi, ırkçı veya dışlayıcı dil
- Trolleme, kişisel saldırılar, hakaret
- Taciz (public veya private)
- Başkalarının özel bilgilerini izinsiz paylaşma

---

## Hızlı Referans Kartı

```
Yeni Feature       → feature/TICKET-XXX-kısa-açıklama
Hata Düzeltme      → fix/TICKET-XXX-kısa-açıklama
Commit Formatı     → feat(scope): mesaj
Test Eşiği         → %80 minimum kapsam
Lint               → ruff + mypy (CI'da zorunlu)
PR Hedefi          → develop branch
Reviewer           → En az 1 onay
```

---

*Bu belge değiştiğinde tüm katkıda bulunanlar bilgilendirilir. Son güncelleme: v1.0.0*
