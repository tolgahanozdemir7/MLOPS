"""
RAG Pipeline Orchestrator — Tüm bileşenleri bir araya getirir.

Öğretici Not:
    Bu modül bir "facade" (cephe) pattern'ı uygular.
    Dışarıdan tek bir metod çağrısı:
        result = rag_pipeline.analyze(log_entry, embedding)

    İçeride sırayla:
    1. Embedding → Milvus'ta benzer log ara
    2. Bulunan context + mevcut log → Prompt oluştur
    3. Prompt → LLM'e gönder
    4. LLM yanıtı → AnalyzedLog nesnesi döndür

    Async neden değil?
    Bu serviste Kafka consumer zaten thread-based.
    Triton ve Milvus çağrıları blocking HTTP.
    Tam async geçiş Faz 2'de planlanmış (roadmap.md).
"""

from __future__ import annotations

import logging
import time

import numpy as np
from prometheus_client import Counter, Histogram

from src.core.models import AnalyzedLog, ClassificationResult, RawLogEntry, SimilarIncident
from src.rag.llm_gateway import LLMGateway
from src.rag.prompt_builder import SYSTEM_PROMPT, build_analysis_prompt
from src.rag.vector_store import MilvusVectorStore, VectorStoreError

logger = logging.getLogger(__name__)

# Prometheus metrikleri
RAG_PIPELINE_DURATION = Histogram(
    "rag_pipeline_duration_seconds",
    "Uçtan uca RAG pipeline süresi",
    buckets=[0.1, 0.5, 1.0, 2.0, 5.0, 10.0],
)
RAG_VECTOR_SEARCH_HITS = Counter(
    "rag_vector_search_hits_total",
    "Vektör aramasında bulunan benzer log sayısı",
)
RAG_LLM_SKIPPED = Counter(
    "rag_llm_skipped_total",
    "LLM atlandı (düşük severity) sayısı",
)


class RAGPipeline:
    """
    Log analizi için tam RAG pipeline.

    Özellikler:
    - Severity tabanlı LLM kararı (LOW seviyeli loglar LLM'e gitmez — maliyet)
    - Milvus erişim hatası → analiz LLM'siz devam eder (graceful degradation)
    - Embedding kaydı (sonraki aramalarda kullanılmak üzere)
    """

    def __init__(
        self,
        vector_store: MilvusVectorStore | None = None,
        llm_gateway: LLMGateway | None = None,
    ) -> None:
        # Dependency injection — test'te mock geçilebilir
        self._vector_store = vector_store or MilvusVectorStore()
        self._llm_gateway = llm_gateway or LLMGateway()

    def analyze(
        self,
        log_entry: RawLogEntry,
        embedding: np.ndarray,
        classification: ClassificationResult,
        top_k: int = 5,
    ) -> AnalyzedLog:
        """
        Log girdisini tam pipeline'dan geçirir.

        Args:
            log_entry: Ham (sanitize edilmiş) log kaydı
            embedding: Triton'dan gelen 384-dim vektör
            classification: Triton'dan gelen sınıflandırma sonucu
            top_k: Milvus'tan kaç benzer log getirilsin

        Returns:
            Tam AnalyzedLog nesnesi (Elasticsearch'e yazılacak)
        """
        start = time.monotonic()

        # 1. Benzer log ara
        similar_incidents = self._retrieve_similar(
            embedding=embedding,
            service=log_entry.source.service,
            top_k=top_k,
        )

        # 2. LLM analizi — LOW severity loglar atlanır (maliyet optimizasyonu)
        llm_analysis = None
        if classification.severity.value in ("MEDIUM", "HIGH", "CRITICAL"):
            llm_analysis = self._run_llm_analysis(
                log_entry=log_entry,
                context_chunks=similar_incidents,
            )
        else:
            RAG_LLM_SKIPPED.inc()
            logger.debug(
                "LLM atlandı (severity=%s): %s",
                classification.severity.value,
                log_entry.log_id,
            )

        # 3. Embedding'i Milvus'a kaydet (gelecekteki aramalarda kullanılsın)
        self._index_log(log_entry, embedding, classification)

        processing_ms = int((time.monotonic() - start) * 1000)
        RAG_PIPELINE_DURATION.observe(time.monotonic() - start)

        return AnalyzedLog(
            log_id=log_entry.log_id,
            original_log=log_entry,
            classification=classification,
            llm_analysis=llm_analysis,
            similar_incidents=similar_incidents,
            processing_time_ms=processing_ms,
        )

    def _retrieve_similar(
        self,
        embedding: np.ndarray,
        service: str,
        top_k: int,
    ) -> list[SimilarIncident]:
        """Milvus'ta benzer logları arar. Hata durumunda boş liste döner."""
        try:
            incidents = self._vector_store.search_similar(
                query_embedding=embedding,
                top_k=top_k,
            )
            RAG_VECTOR_SEARCH_HITS.inc(len(incidents))
            return incidents
        except VectorStoreError as e:
            # Milvus down olsa bile analiz devam etsin
            logger.warning("Milvus arama hatası (pipeline devam ediyor): %s", e)
            return []

    def _run_llm_analysis(
        self,
        log_entry: RawLogEntry,
        context_chunks: list[SimilarIncident],
    ) -> object:
        """Prompt oluşturur ve LLM'e gönderir."""
        user_prompt = build_analysis_prompt(
            current_log=log_entry.message,
            service=log_entry.source.service,
            level=log_entry.level.value,
            context_chunks=context_chunks,
        )
        return self._llm_gateway.analyze(
            system_prompt=SYSTEM_PROMPT,
            user_prompt=user_prompt,
            use_fallback=True,  # LLM down olsa pipeline durmasın
        )

    def _index_log(
        self,
        log_entry: RawLogEntry,
        embedding: np.ndarray,
        classification: ClassificationResult,
    ) -> None:
        """Log embedding'ini Milvus'a kaydeder (sessiz hata)."""
        try:
            self._vector_store.upsert([{
                "chunk_id":        log_entry.log_id,
                "service":         log_entry.source.service,
                "start_timestamp": log_entry.timestamp.isoformat(),
                "severity_max":    classification.severity.value,
                "log_count":       1,
                "text_preview":    log_entry.message[:512],
                "embedding":       embedding.tolist(),
            }])
        except VectorStoreError as e:
            # Index hatası kritik değil — analiz sonucu etkilenmez
            logger.warning("Milvus index hatası (göz ardı): %s", e)
