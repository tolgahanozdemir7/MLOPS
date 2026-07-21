"""FastAPI uygulama giriş noktası."""

from __future__ import annotations

import asyncio
import logging
import time
from collections import defaultdict
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.middleware.cors import CORSMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.types import ASGIApp, Receive, Scope, Send

from src import __version__
from src.api.routers.alerts import router as alerts_router
from src.api.routers.logs import router as logs_router
from src.api.routers.model import router as model_router
from src.api.schemas import ComponentHealth, ErrorResponse, HealthResponse, ValidationErrorDetail
from src.core.settings import AppSettings, get_settings

logger = logging.getLogger(__name__)


class SecurityHeadersMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_wrapper(message: dict[str, object]) -> None:
            if message.get("type") == "http.response.start":
                headers = list(message.get("headers", []))
                headers.extend([
                    (b"x-content-type-options", b"nosniff"),
                    (b"x-frame-options", b"DENY"),
                    (b"referrer-policy", b"no-referrer"),
                    (b"permissions-policy", b"geolocation=(), microphone=(), camera=()"),
                    (b"cache-control", b"no-store"),
                ])
                message["headers"] = headers
            await send(message)

        await self.app(scope, receive, send_wrapper)


class RateLimitMiddleware:
    def __init__(self, app: ASGIApp, limit_per_minute: int) -> None:
        self.app = app
        self.limit_per_minute = limit_per_minute
        self._lock = asyncio.Lock()
        self._requests: dict[tuple[str, int], int] = defaultdict(int)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = str(scope.get("path", ""))
        if path in {"/health", "/openapi.json", "/docs", "/redoc"}:
            await self.app(scope, receive, send)
            return

        client = scope.get("client")
        client_ip = client[0] if client else "unknown"
        minute_bucket = int(time.time() // 60)
        key = (client_ip, minute_bucket)

        async with self._lock:
            current_count = self._requests[key] + 1
            self._requests[key] = current_count

            stale_keys = [bucket_key for bucket_key in self._requests if bucket_key[1] < minute_bucket - 1]
            for stale_key in stale_keys:
                del self._requests[stale_key]

        if current_count > self.limit_per_minute:
            response = JSONResponse(
                status_code=429,
                content={"error": "rate_limit_exceeded", "detail": "Too many requests"},
                headers={"Retry-After": "60"},
            )
            await response(scope, receive, send)
            return

        await self.app(scope, receive, send)


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Uygulama başlatılıyor | version=%s", __version__)
    yield
    logger.info("Uygulama kapatılıyor")


def _build_health_response(settings: AppSettings) -> HealthResponse:
    from src.inference.triton_client import TritonLogAnalyzer
    from src.rag.vector_store import MilvusVectorStore

    triton = TritonLogAnalyzer()
    vector_store = MilvusVectorStore()

    components = {
        "triton": ComponentHealth(
            status="healthy" if triton.health_check() else "unhealthy",
            detail="Triton inference server health check",
        ),
        "vector_db": ComponentHealth(
            status="healthy" if vector_store.health_check() else "unhealthy",
            detail="Vector store health check",
        ),
        "llm_gateway": ComponentHealth(
            status=(
                "healthy"
                if (
                    (settings.llm_provider in {"openai", "anthropic"} and bool(settings.llm_api_key.get_secret_value()))
                    or (settings.llm_provider == "vllm" and bool(settings.llm_vllm_base_url))
                )
                else "degraded"
            ),
            detail=f"Configured provider: {settings.llm_provider}",
        ),
        "kafka": ComponentHealth(
            status="healthy" if settings.kafka_bootstrap_servers else "unhealthy",
            detail="Kafka bootstrap servers configured",
        ),
        "elasticsearch": ComponentHealth(
            status="healthy" if settings.elasticsearch_url else "unhealthy",
            detail="Elasticsearch URL configured",
        ),
    }

    overall = "healthy"
    if any(component.status == "unhealthy" for component in components.values()):
        overall = "unhealthy"
    elif any(component.status == "degraded" for component in components.values()):
        overall = "degraded"

    return HealthResponse(
        status=overall,
        version=__version__,
        timestamp=datetime.now(timezone.utc),
        components=components,
    )


def create_app() -> FastAPI:
    settings = get_settings()

    app = FastAPI(
        title="LLM Log Analyzer",
        version=__version__,
        lifespan=lifespan,
        docs_url=None if settings.is_production else "/docs",
        redoc_url=None if settings.is_production else "/redoc",
        openapi_url=None if settings.is_production else "/openapi.json",
    )

    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(RateLimitMiddleware, limit_per_minute=settings.api_rate_limit_requests_per_minute)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.trusted_host_list)

    if settings.cors_origin_list:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origin_list,
            allow_credentials=False,
            allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
        )

    app.include_router(logs_router, prefix="/api/v1")
    app.include_router(alerts_router, prefix="/api/v1")
    app.include_router(model_router, prefix="/api/v1")

    @app.get("/health", response_model=HealthResponse, tags=["Health"])
    async def health() -> HealthResponse:
        return _build_health_response(settings)

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
        errors = [
            ValidationErrorDetail(field=".".join(str(part) for part in error["loc"] if part != "body"), message=str(error["msg"]))
            for error in exc.errors()
        ]
        return JSONResponse(
            status_code=422,
            content=ErrorResponse(error="validation_error", detail=errors, request_id=request.headers.get("X-Request-ID")).model_dump(),
        )

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        logger.exception("Beklenmeyen hata | path=%s", request.url.path)
        return JSONResponse(
            status_code=500,
            content=ErrorResponse(
                error="internal_server_error",
                detail="Internal server error",
                request_id=request.headers.get("X-Request-ID"),
            ).model_dump(),
        )

    return app


app = create_app()