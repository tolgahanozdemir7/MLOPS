"""
Merkezi konfigürasyon yönetimi.

Öğretici Not:
    pydantic-settings şu sırayla değerleri okur:
    1. Ortam değişkenleri (export KEY=value)
    2. .env dosyası
    3. Field default değerleri

    Zorunlu alanlar (default'suz) eksikse uygulama BAŞLAMAZ.
    Bu "fail fast" prensibidir — sessiz hata üretmez.

Kullanım:
    from src.core.settings import get_settings
    settings = get_settings()
    print(settings.kafka_bootstrap_servers)
"""

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class AppSettings(BaseSettings):
    """Uygulama genelindeki ayarlar."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",  # .env'de tanımsız satırlar hata vermez
    )

    # ---------------------------------------------------------
    # Uygulama
    # ---------------------------------------------------------
    app_env: Literal["development", "staging", "production"] = "development"
    app_host: str = "0.0.0.0"
    app_port: int = Field(default=8000, ge=1, le=65535)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    secret_key: SecretStr = Field(..., description="JWT imzalama için gizli anahtar")
    jwt_algorithm: Literal["HS256"] = "HS256"
    jwt_issuer: str | None = Field(default=None, description="JWT issuer doğrulaması")
    jwt_audience: str | None = Field(default=None, description="JWT audience doğrulaması")
    trusted_hosts: str = Field(default="localhost,127.0.0.1", description="Trusted host listesi")
    cors_allow_origins: str = Field(default="", description="CORS origin listesi")
    api_rate_limit_requests_per_minute: int = Field(default=60, ge=1, le=10_000)

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @property
    def trusted_host_list(self) -> list[str]:
        return [host.strip() for host in self.trusted_hosts.split(",") if host.strip()]

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_allow_origins.split(",") if origin.strip()]

    @model_validator(mode="after")
    def validate_security_defaults(self) -> "AppSettings":
        secret_value = self.secret_key.get_secret_value().strip()
        if len(secret_value) < 32:
            raise ValueError("secret_key en az 32 karakter olmalı")

        if self.is_production:
            if not self.jwt_issuer:
                raise ValueError("production ortamında jwt_issuer zorunludur")
            if not self.jwt_audience:
                raise ValueError("production ortamında jwt_audience zorunludur")
            if not self.trusted_host_list:
                raise ValueError("production ortamında trusted_hosts zorunludur")
            if any(host == "*" for host in self.trusted_host_list):
                raise ValueError("production ortamında wildcard trusted host kullanılamaz")
        return self
    # ---------------------------------------------------------
    # LLM
    # ---------------------------------------------------------
    llm_provider: Literal["openai", "vllm", "anthropic"] = "openai"
    llm_api_key: SecretStr = Field(..., description="LLM API anahtarı")
    llm_model: str = "gpt-4o-mini"
    llm_vllm_base_url: str | None = Field(default=None, description="Self-hosted vLLM base URL")
    llm_max_tokens: int = Field(default=1024, ge=100, le=8192)
    llm_temperature: float = Field(default=0.1, ge=0.0, le=2.0)
    llm_timeout_seconds: int = Field(default=30, ge=5, le=120)

    @model_validator(mode="after")
    def validate_provider_urls(self) -> "AppSettings":
        if self.llm_provider == "vllm" and not self.llm_vllm_base_url:
            raise ValueError("llm_provider=vllm iken llm_vllm_base_url zorunludur")
        if self.vector_db_backend == "pinecone" and not self.pinecone_index_name:
            raise ValueError("vector_db_backend=pinecone iken pinecone_index_name zorunludur")
        return self
    # ---------------------------------------------------------
    # Kafka
    # ---------------------------------------------------------
    kafka_bootstrap_servers: str = "localhost:9092"
    kafka_consumer_group: str = "log-analyzer-group"
    kafka_topic_raw: str = "logs.raw"
    kafka_topic_classified: str = "logs.classified"
    kafka_topic_alerts: str = "logs.alerts"
    kafka_topic_dlq: str = "logs.dlq"
    kafka_sasl_username: SecretStr | None = None
    kafka_sasl_password: SecretStr | None = None

    @field_validator("kafka_bootstrap_servers")
    @classmethod
    def validate_bootstrap_servers(cls, v: str) -> str:
        """host:port formatını doğrular."""
        servers = v.split(",")
        for server in servers:
            parts = server.strip().split(":")
            if len(parts) != 2 or not parts[1].isdigit():
                raise ValueError(f"Geçersiz Kafka server formatı: {server}")
        return v

    # ---------------------------------------------------------
    # Triton
    # ---------------------------------------------------------
    triton_url: str = "localhost:8000"
    triton_grpc_url: str = "localhost:8001"
    triton_model_ensemble: str = "log_analysis_ensemble"
    triton_max_batch_size: int = Field(default=64, ge=1, le=512)
    triton_timeout_seconds: int = Field(default=10, ge=1, le=60)

    # ---------------------------------------------------------
    # Vector DB
    # ---------------------------------------------------------
    vector_db_backend: Literal["milvus", "pinecone"] = "milvus"
    vector_db_host: str = "localhost"
    vector_db_port: int = Field(default=19530, ge=1, le=65535)
    vector_db_collection: str = "log_vectors"
    vector_db_api_key: SecretStr | None = None
    pinecone_index_name: str | None = None

    # ---------------------------------------------------------
    # Elasticsearch
    # ---------------------------------------------------------
    elasticsearch_host: str = "localhost"
    elasticsearch_port: int = Field(default=9200, ge=1, le=65535)
    elasticsearch_username: str = "elastic"
    elasticsearch_password: SecretStr = Field(..., description="Elasticsearch şifresi")
    elasticsearch_index: str = "logs"

    @property
    def elasticsearch_url(self) -> str:
        return f"http://{self.elasticsearch_host}:{self.elasticsearch_port}"

    # ---------------------------------------------------------
    # MLflow
    # ---------------------------------------------------------
    mlflow_tracking_uri: str = "http://localhost:5000"
    mlflow_experiment_name: str = "log-classifier"

    # ---------------------------------------------------------
    # Alerting
    # ---------------------------------------------------------
    slack_webhook_url: SecretStr | None = None
    pagerduty_api_key: SecretStr | None = None


@lru_cache(maxsize=1)
def get_settings() -> AppSettings:
    """
    Settings singleton'ı döndürür.

    lru_cache ile sadece bir kez oluşturulur — her request'te
    .env dosyası yeniden okunmaz. Performans optimizasyonu.

    Test ortamında cache temizleme:
        get_settings.cache_clear()
    """
    return AppSettings()  # type: ignore[call-arg]
