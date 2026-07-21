"""
Vector Store — Milvus ile semantik log arama.

Öğretici Not:
    Vektör veritabanı nasıl çalışır?

    1. INDEX OLUŞTURMA (offline):
       Log embedding'i → Milvus'a ekle
       "Payment timeout" → [0.23, -0.87, 0.45, ...]

    2. ARAMA (online, her yeni log için):
       Yeni log embedding'i → "En benzer 5 logu bul"
       Cosine similarity ile mesafe hesapla
       Benzerlik skoru 0.0 (hiç benzer değil) - 1.0 (aynı)

    HNSW Index (Hierarchical Navigable Small World):
    Tüm vektörleri kaba kuvvetle karşılaştırmak O(n) — yavaş.
    HNSW graf yapısı ile O(log n) — çok daha hızlı.
    Küçük doğruluk kaybına karşın büyük hız kazancı.

    IVF_FLAT alternatifi:
    Vektörleri gruplara böler, sadece en yakın gruplarda arar.
    HNSW'den biraz daha yavaş ama bellek dostu.
"""

from __future__ import annotations

import logging
import os
from contextlib import contextmanager
from typing import Generator

import numpy as np

from src.core.models import SimilarIncident
from src.core.settings import get_settings

logger = logging.getLogger(__name__)

# Koleksiyon şeması sabitleri
_COLLECTION_NAME = "log_vectors"
_EMBEDDING_DIM = 384          # all-MiniLM-L6-v2 boyutu
_MAX_TEXT_PREVIEW = 512
_DEFAULT_TOP_K = 5


class VectorStoreError(Exception):
    """Vektör veritabanı hata sınıfı."""


class MilvusVectorStore:
    """
    Milvus üzerinde log embedding'lerini depolar ve arar.

    Özellikler:
    - Lazy connection (ilk kullanımda bağlan)
    - Connection retry
    - Batch upsert (toplu ekleme)
    - Metadata filtreli arama
    """

    def __init__(self) -> None:
        self._settings = get_settings()
        self._connected = False

    def connect(self) -> None:
        """Milvus'a bağlanır ve koleksiyonu hazırlar."""
        if self._connected:
            return

        try:
            from pymilvus import Collection, connections  # type: ignore[import]

            connections.connect(
                alias="default",
                host=self._settings.vector_db_host,
                port=self._settings.vector_db_port,
                # API key varsa ekle (Milvus Cloud için)
                **(
                    {"token": self._settings.vector_db_api_key.get_secret_value()}
                    if self._settings.vector_db_api_key
                    else {}
                ),
            )

            self._ensure_collection()
            self._connected = True
            logger.info(
                "Milvus bağlantısı kuruldu: %s:%s",
                self._settings.vector_db_host,
                self._settings.vector_db_port,
            )
        except Exception as e:
            raise VectorStoreError(f"Milvus bağlantısı kurulamadı: {e}") from e

    def _ensure_collection(self) -> None:
        """Koleksiyon yoksa oluşturur, varsa yükler."""
        from pymilvus import (  # type: ignore[import]
            Collection,
            CollectionSchema,
            DataType,
            FieldSchema,
            utility,
        )

        if not utility.has_collection(_COLLECTION_NAME):
            logger.info("Koleksiyon oluşturuluyor: %s", _COLLECTION_NAME)
            schema = CollectionSchema(
                fields=[
                    FieldSchema(
                        name="chunk_id",
                        dtype=DataType.VARCHAR,
                        max_length=64,
                        is_primary=True,
                        auto_id=False,
                    ),
                    FieldSchema(name="service",         dtype=DataType.VARCHAR, max_length=128),
                    FieldSchema(name="start_timestamp", dtype=DataType.VARCHAR, max_length=32),
                    FieldSchema(name="severity_max",    dtype=DataType.VARCHAR, max_length=16),
                    FieldSchema(name="log_count",       dtype=DataType.INT32),
                    FieldSchema(
                        name="text_preview",
                        dtype=DataType.VARCHAR,
                        max_length=_MAX_TEXT_PREVIEW,
                    ),
                    FieldSchema(
                        name="embedding",
                        dtype=DataType.FLOAT_VECTOR,
                        dim=_EMBEDDING_DIM,
                    ),
                ],
                description="Log chunk vektörleri — semantik arama",
            )
            col = Collection(name=_COLLECTION_NAME, schema=schema)

            # HNSW index oluştur
            # M=16: her düğümün max komşu sayısı
            # ef_construction=200: index kalitesi (yüksek = iyi ama yavaş build)
            col.create_index(
                field_name="embedding",
                index_params={
                    "metric_type": "COSINE",
                    "index_type": "HNSW",
                    "params": {"M": 16, "efConstruction": 200},
                },
            )
            logger.info("HNSW index oluşturuldu")

        # Koleksiyonu belleğe yükle (arama için gerekli)
        col = Collection(_COLLECTION_NAME)
        col.load()

    def upsert(self, records: list[dict[str, object]]) -> int:
        """
        Embedding kayıtlarını Milvus'a ekler/günceller.

        Args:
            records: Her biri şu anahtarları içeren dict listesi:
                     chunk_id, service, start_timestamp, severity_max,
                     log_count, text_preview, embedding

        Returns:
            Eklenen kayıt sayısı
        """
        if not records:
            return 0

        self.connect()

        from pymilvus import Collection  # type: ignore[import]

        col = Collection(_COLLECTION_NAME)

        # Milvus sütun bazlı veri bekler (satır değil)
        data = {
            "chunk_id":        [r["chunk_id"] for r in records],
            "service":         [r["service"] for r in records],
            "start_timestamp": [r["start_timestamp"] for r in records],
            "severity_max":    [r["severity_max"] for r in records],
            "log_count":       [int(r["log_count"]) for r in records],
            "text_preview":    [str(r["text_preview"])[:_MAX_TEXT_PREVIEW] for r in records],
            "embedding":       [r["embedding"] for r in records],
        }

        col.upsert([
            data["chunk_id"],
            data["service"],
            data["start_timestamp"],
            data["severity_max"],
            data["log_count"],
            data["text_preview"],
            data["embedding"],
        ])
        col.flush()

        logger.debug("Milvus upsert: %d kayıt", len(records))
        return len(records)

    def search_similar(
        self,
        query_embedding: np.ndarray,
        top_k: int = _DEFAULT_TOP_K,
        filter_service: str | None = None,
        min_similarity: float = 0.5,
    ) -> list[SimilarIncident]:
        """
        Sorgu embedding'ine en benzer log chunk'larını döndürür.

        Args:
            query_embedding: 384 boyutlu numpy array
            top_k: Kaç sonuç isteniyor
            filter_service: Belirli servisle sınırla (None = hepsi)
            min_similarity: Minimum benzerlik skoru filtresi

        Returns:
            Benzerliğe göre sıralı SimilarIncident listesi
        """
        self.connect()

        from pymilvus import Collection  # type: ignore[import]

        col = Collection(_COLLECTION_NAME)

        # Scalar filter (opsiyonel)
        expr = f'service == "{filter_service}"' if filter_service else None

        # ef: arama genişliği — yüksek = daha doğru ama yavaş
        search_params = {"metric_type": "COSINE", "params": {"ef": 64}}

        results = col.search(
            data=[query_embedding.tolist()],
            anns_field="embedding",
            param=search_params,
            limit=top_k,
            expr=expr,
            output_fields=[
                "service",
                "start_timestamp",
                "severity_max",
                "text_preview",
            ],
        )

        incidents = []
        for hit in results[0]:
            similarity = float(hit.score)
            if similarity < min_similarity:
                continue
            incidents.append(
                SimilarIncident(
                    chunk_id=str(hit.id),
                    service=hit.fields["service"],
                    timestamp=hit.fields["start_timestamp"],
                    severity_max=hit.fields["severity_max"],
                    similarity_score=round(similarity, 4),
                    text_preview=hit.fields["text_preview"],
                )
            )

        return incidents

    def health_check(self) -> bool:
        """Milvus bağlantısını kontrol eder."""
        try:
            from pymilvus import utility  # type: ignore[import]
            self.connect()
            return utility.has_collection(_COLLECTION_NAME)
        except Exception as e:
            logger.warning("Milvus sağlık kontrolü başarısız: %s", e)
            return False
