# MLOps & Data Drift Monitoring

## Genel Bakış

Bu belge, log sınıflandırma modelinin production'daki davranışının izlenmesini, veri drift tespitini ve otomatik yeniden eğitim tetikleyicilerini açıklar. Evidently AI, ana drift izleme çerçevesi olarak kullanılmaktadır.

---

## Neden Drift İzleme?

Log yapıları zaman içinde değişir: yeni servisler devreye girer, hata mesajları güncellenir, yük profilleri dönüşür. Model bu değişiklikleri yakalayamazsa doğruluğu düşer ve yanlış/eksik uyarı üretir. Drift izleme bu bozulmayı önceden tespit eder.

---

## Drift Türleri ve Tespit Yöntemleri

```mermaid
flowchart TD
    subgraph Types["Drift Türleri"]
        D1[Veri Drift\nGiriş dağılımı değişimi]
        D2[Konsept Drift\nEtiket-özellik ilişkisi değişimi]
        D3[Model Drift\nTahmin kalitesi düşüşü]
    end

    subgraph Detection["Tespit"]
        M1[Evidently AI\nKolmogorov-Smirnov\nPSI, Chi-Square]
        M2[Shadow Mode\nProduction vs Referans karşılaştırma]
        M3[Performans Metrik\nF1, Precision, Recall takibi]
    end

    subgraph Action["Aksiyon"]
        A1[Uyarı: Slack / PagerDuty]
        A2[Otomatik Retraining Tetikle]
        A3[Model Rollback]
    end

    D1 --> M1 --> A1 & A2
    D2 --> M2 --> A1 & A2
    D3 --> M3 --> A1 & A2 & A3
```

---

## Evidently AI Entegrasyonu

### Referans Dataset Oluşturma

```python
# src/monitoring/drift_monitor.py

import pandas as pd
from evidently.report import Report
from evidently.metric_preset import DataDriftPreset, ClassificationPreset
from evidently.metrics import (
    ColumnDriftMetric,
    DatasetDriftMetric,
    DatasetMissingValuesSummaryMetric,
)
import mlflow
import os

class DriftMonitor:
    """
    Production log özelliklerini referans dataset ile karşılaştırır.
    Drift tespit edildiğinde MLflow üzerinden retraining trigger gönderir.
    """

    def __init__(
        self,
        reference_path: str,
        drift_threshold: float = 0.25,
        check_interval_minutes: int = 60,
    ):
        self.reference_df = pd.read_parquet(reference_path)
        self.drift_threshold = drift_threshold
        self.check_interval_minutes = check_interval_minutes
        self.mlflow_tracking_uri = os.environ["MLFLOW_TRACKING_URI"]

    def run_drift_check(self, current_df: pd.DataFrame) -> dict:
        """
        Referans ve mevcut veri arasında drift analizi çalıştırır.

        Returns:
            Drift raporu özeti ve tetikleyici kararı
        """
        report = Report(metrics=[
            DatasetDriftMetric(),
            ColumnDriftMetric(column_name="log_length"),
            ColumnDriftMetric(column_name="severity_score"),
            ColumnDriftMetric(column_name="embedding_norm"),
            DatasetMissingValuesSummaryMetric(),
        ])

        report.run(reference_data=self.reference_df, current_data=current_df)
        result = report.as_dict()

        drift_score = result["metrics"][0]["result"]["drift_share"]
        is_drifted = drift_score > self.drift_threshold

        self._log_to_mlflow(drift_score, is_drifted)

        if is_drifted:
            self._trigger_retraining(drift_score)

        return {
            "drift_score": drift_score,
            "is_drifted": is_drifted,
            "threshold": self.drift_threshold,
            "timestamp": pd.Timestamp.utcnow().isoformat(),
        }

    def _log_to_mlflow(self, drift_score: float, is_drifted: bool) -> None:
        mlflow.set_tracking_uri(self.mlflow_tracking_uri)
        with mlflow.start_run(run_name="drift_check"):
            mlflow.log_metric("drift_score", drift_score)
            mlflow.log_param("is_drifted", is_drifted)
            mlflow.log_param("threshold", self.drift_threshold)

    def _trigger_retraining(self, drift_score: float) -> None:
        """
        Retraining pipeline'ını tetikler.
        Gerçek implementasyon: Airflow DAG, MLflow Run veya Kubernetes Job başlatır.
        """
        print(f"[DRIFT ALERT] Drift skoru {drift_score:.3f} — retraining tetiklendi")
        # TODO: Airflow / Prefect retraining DAG'ını burada çağır
```

---

## İzlenen Özellikler

| Özellik | Drift Testi | Eşik |
|---|---|---|
| `log_length` | Kolmogorov-Smirnov | p-value < 0.05 |
| `severity_score` | Kolmogorov-Smirnov | p-value < 0.05 |
| `embedding_norm` | Kolmogorov-Smirnov | p-value < 0.05 |
| `predicted_category` | Chi-Square | PSI > 0.25 |
| `service_distribution` | Chi-Square | PSI > 0.20 |
| `error_rate_per_service` | Statistical process control | 3σ sınırı |

---

## Yeniden Eğitim Tetikleyicileri

Aşağıdaki koşullardan herhangi biri karşılandığında otomatik retraining başlatılır:

```yaml
# config/retraining_triggers.yaml

triggers:
  drift:
    dataset_drift_share: 0.25       # > %25 özellik drift'i
    min_samples_required: 10000     # Yeterli yeni veri olduğunda

  performance:
    f1_score_degradation: 0.05      # F1 > %5 düşüş
    false_negative_rate: 0.15       # Kritik logların > %15'i kaçırılıyor

  scheduled:
    cron: "0 2 * * 0"              # Her Pazar gece 02:00 UTC (haftalık)

  manual:
    enabled: true                   # API üzerinden manuel tetikleme
```

---

## Model Performans İzleme

### Sınıflandırma Raporu (Production)

```python
# src/monitoring/performance_monitor.py

from evidently.report import Report
from evidently.metric_preset import ClassificationPreset

def generate_classification_report(
    predictions_df: pd.DataFrame,
) -> str:
    """
    Etiketlenmiş production tahminleri üzerinde performans raporu üretir.
    predictions_df: ['prediction', 'label', 'severity_score'] sütunlarını içermelidir.
    """
    report = Report(metrics=[ClassificationPreset()])
    report.run(
        reference_data=None,
        current_data=predictions_df,
    )
    output_path = "/tmp/classification_report.html"
    report.save_html(output_path)
    return output_path
```

### Performans Dashboard'u

Tüm metrikler Prometheus üzerinden Grafana'ya aktarılır:

| Prometheus Metriği | Açıklama |
|---|---|
| `model_prediction_total` | Toplam tahmin sayısı (kategori etiketiyle) |
| `model_confidence_histogram` | Güven skoru dağılımı |
| `model_drift_score` | Anlık drift skoru |
| `model_f1_score` | Günlük F1 skoru (etiketlenmiş örneklerden) |
| `retraining_triggered_total` | Tetiklenen retraining sayısı |

---

## MLflow Model Yönetimi

```
MLflow Model Registry Akışı:

  Eğitim → "Staging" aşaması → Drift/Performans testi → "Production" aşaması
       ↑                                                         |
       |___________________ Drift tespit edildi ________________|
```

```python
# scripts/promote_model.py

import mlflow
import os

mlflow.set_tracking_uri(os.environ["MLFLOW_TRACKING_URI"])
client = mlflow.tracking.MlflowClient()

def promote_to_production(model_name: str, version: str) -> None:
    """Modeli Staging'den Production'a terfi ettirir."""
    client.transition_model_version_stage(
        name=model_name,
        version=version,
        stage="Production",
        archive_existing_versions=True,  # Eski production versiyonu arşivle
    )
    print(f"{model_name} v{version} Production'a alındı.")
```

---

## Retraining Pipeline

```mermaid
flowchart LR
    T[Trigger\nDrift / Schedule / Manual]
    --> DC[Veri Toplama\nKafka + Elasticsearch]
    --> DV[Veri Doğrulama\nGreat Expectations]
    --> TR[Model Eğitimi\nMLflow Run]
    --> EV[Değerlendirme\nTest seti F1 > 0.85]
    --> PR[Staging'e Kayıt\nMLflow Registry]
    --> CV[Canary Validation\n%5 traffic]
    --> PM[Production'a Terfi]
```

---

## Uyarı Politikası

| Durum | Kanal | Öncelik |
|---|---|---|
| Drift skoru 0.25 – 0.40 | Slack #mlops-alerts | Bilgi |
| Drift skoru > 0.40 | Slack + PagerDuty | Uyarı |
| F1 > %10 düşüş | PagerDuty | Kritik |
| Retraining başarısız | PagerDuty | Kritik |
| Model rollback tetiklendi | Slack + PagerDuty | Kritik |

---

## İlgili Belgeler

- [Architecture](./architecture.md)
- [Data Pipeline](./data_pipeline.md)
- [Model Serving (Triton)](./model_serving.md)
- [Deployment (Kubernetes)](./deployment_k8s.md)
