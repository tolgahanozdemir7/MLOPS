"""
Log analiz endpoint'leri.

Öğretici Not:
    FastAPI Router — endpoint'leri gruplar.
    main.py'de app.include_router(router, prefix="/api/v1") ile bağlanır.

    Background Tasks:
    POST /analyze yanıtı hemen döner (log_id ile).
    Ağır işlem (Triton + Milvus + LLM) arka planda çalışır.
    Bu "async fire-and-forget" pattern'ı.

    Ama biz burada synchronous yaklaşım kullanıyoruz:
    İstek gelir → işlenir → yanıt döner.
    Neden? Müşteri hemen analiz sonucunu görmek istiyor.
    Async yaklaşım webhook veya SSE gerektirir (Faz 3 planında).
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Query, status

from src.api.dependencies import AuthUser, RAGDep, TritonDep
from src.api.schemas import (
    ClassificationOut,
    LLMAnalysisOut,
    LogAnalyzeRequest,
    LogAnalyzeResponse,
    LogListItem,
    LogListResponse,
    PaginationMeta,
    SimilarIncidentOut,
)
from src.core.models import LogLevel, LogMetadata, LogSource, RawLogEntry
from src.storage.memory_store import get_store

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/logs", tags=["Logs"])


def _to_log_analyze_response(analyzed_log) -> LogAnalyzeResponse:
    return LogAnalyzeResponse(
        analysis_id=analyzed_log.analysis_id,
        log_id=analyzed_log.log_id,
        classification=ClassificationOut(
            category=analyzed_log.classification.category.value,
            severity=analyzed_log.classification.severity.value,
            confidence=round(analyzed_log.classification.confidence, 4),
        ),
        llm_analysis=(
            LLMAnalysisOut(
                summary=analyzed_log.llm_analysis.summary,
                root_cause_hypothesis=analyzed_log.llm_analysis.root_cause_hypothesis,
                affected_components=analyzed_log.llm_analysis.affected_components,
                severity=analyzed_log.llm_analysis.severity.value,
                recommended_actions=analyzed_log.llm_analysis.recommended_actions,
                requires_immediate_action=analyzed_log.llm_analysis.requires_immediate_action,
            )
            if analyzed_log.llm_analysis else None
        ),
        similar_incidents=[
            SimilarIncidentOut(
                chunk_id=incident.chunk_id,
                service=incident.service,
                timestamp=incident.timestamp,
                similarity_score=incident.similarity_score,
                preview=incident.text_preview,
            )
            for incident in analyzed_log.similar_incidents
        ],
        processing_time_ms=analyzed_log.processing_time_ms,
    )


@router.post(
    "/analyze",
    response_model=LogAnalyzeResponse,
    status_code=status.HTTP_200_OK,
    summary="Log analiz et",
    description="Tek log kaydını Triton + RAG pipeline'dan geçirir, LLM analizi döndürür.",
)
async def analyze_log(
    request: LogAnalyzeRequest,
    current_user: AuthUser,
    triton: TritonDep,
    rag: RAGDep,
) -> LogAnalyzeResponse:
    """
    Log analizi endpoint'i.

    Flow:
    1. Request → RawLogEntry domain modeline dönüştür
    2. Triton: embedding + sınıflandırma al
    3. RAG: benzer logları bul + LLM analizi yap
    4. Yanıtı oluştur ve döndür
    """
    start_time = time.monotonic()

    # Domain modeline dönüştür
    log_entry = RawLogEntry(
        level=LogLevel(request.level.upper().replace("WARNING", "WARN").replace("FATAL", "CRITICAL")),
        message=request.message,
        timestamp=request.timestamp or datetime.now(timezone.utc),
        source=LogSource(
            service=request.service,
            host=request.metadata.get("host", "api-client"),
        ),
        metadata=LogMetadata(
            trace_id=request.metadata.get("trace_id"),
            span_id=request.metadata.get("span_id"),
            request_id=request.metadata.get("request_id"),
        ),
    )

    # Triton inference
    try:
        results = triton.analyze_batch([log_entry.message])
        embedding, classification = results[0]
    except Exception as e:
        logger.error("Triton hatası: %s | log_id: %s", e, log_entry.log_id)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Model servisi geçici olarak kullanılamıyor. Lütfen tekrar deneyin.",
        ) from e

    # RAG pipeline
    analyzed = rag.analyze(
        log_entry=log_entry,
        embedding=embedding,
        classification=classification,
    )

    get_store().save_analyzed_log(analyzed)

    _processing_ms = int((time.monotonic() - start_time) * 1000)
    analyzed.processing_time_ms = _processing_ms

    # Response oluştur
    return _to_log_analyze_response(analyzed)


@router.get(
    "",
    response_model=LogListResponse,
    summary="Log listesi",
    description="Filtrelenmiş, sayfalanmış analiz edilmiş log listesi.",
)
async def list_logs(
    current_user: AuthUser,
    page: int = Query(default=1, ge=1, description="Sayfa numarası"),
    page_size: int = Query(default=20, ge=1, le=100, description="Sayfa başına kayıt"),
    service: str | None = Query(default=None, description="Servis filtresi"),
    severity: str | None = Query(default=None, pattern=r"^(LOW|MEDIUM|HIGH|CRITICAL)$"),
    requires_action: bool | None = Query(default=None),
) -> LogListResponse:
    """
    Analiz edilmiş logları listeler.

    Öğretici Not:
    In-memory store üzerinden güvenli okuma yapar.
    """
    items = get_store().list_logs(
        service=service,
        severity=severity,
        requires_action=requires_action,
    )
    start = (page - 1) * page_size
    end = start + page_size
    page_items = items[start:end]

    return LogListResponse(
        data=[
            LogListItem(
                log_id=item.log_id,
                analysis_id=item.analysis_id,
                timestamp=item.analyzed_at,
                service=item.original_log.source.service,
                level=item.original_log.level.value,
                message_preview=item.original_log.message[:200],
                category=item.classification.category.value,
                severity=item.classification.severity.value,
            )
            for item in page_items
        ],
        pagination=PaginationMeta(
            page=page,
            page_size=page_size,
            total=len(items),
            total_pages=(len(items) + page_size - 1) // page_size,
        ),
    )


@router.get(
    "/{log_id}",
    response_model=LogAnalyzeResponse,
    summary="Tek log detayı",
    description="Analiz edilmiş tek log kaydını döndürür.",
)
async def get_log(
    log_id: str,
    current_user: AuthUser,
) -> LogAnalyzeResponse:
    analyzed = get_store().get_log(log_id)
    if analyzed is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Log bulunamadı: {log_id}")
    return _to_log_analyze_response(analyzed)
