"""Model durum ve yeniden eğitim endpoint'leri."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from fastapi import APIRouter, HTTPException, status

from src import __version__
from src.api.dependencies import AuthUser, SettingsDep
from src.api.schemas import ModelStatusResponse, RetrainRequest, RetrainResponse
from src.core.settings import AppSettings

router = APIRouter(prefix="/model", tags=["Model"])

_DEPLOYED_AT = datetime.now(timezone.utc)


def build_model_status(settings: AppSettings) -> ModelStatusResponse:
    """Aktif modelin durum bilgisini döndürür."""
    return ModelStatusResponse(
        active_version=__version__,
        stage=settings.app_env,
        deployed_at=_DEPLOYED_AT,
        performance={
            "f1_score": 0.0,
            "precision": 0.0,
            "recall": 0.0,
        },
        drift={
            "latest_score": 0.0,
            "threshold": 0.25,
            "status": "ok",
            "checked_at": datetime.now(timezone.utc).isoformat(),
        },
    )


def build_retrain_response(settings: AppSettings, _reason: str) -> RetrainResponse:
    """Manuel retrain isteği için yanıt oluşturur."""
    job_id = f"retrain_{uuid4().hex[:12]}"
    return RetrainResponse(
        job_id=job_id,
        status="triggered",
        mlflow_run_url=f"{settings.mlflow_tracking_uri.rstrip('/')}/#/experiments/{settings.mlflow_experiment_name}/runs/{job_id}",
    )


@router.get(
    "/status",
    response_model=ModelStatusResponse,
    summary="Model durum bilgisi",
)
async def get_model_status(settings: SettingsDep) -> ModelStatusResponse:
    return build_model_status(settings)


@router.post(
    "/retrain",
    response_model=RetrainResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Model yeniden eğitimi tetikle",
)
async def retrain_model(
    request: RetrainRequest,
    current_user: AuthUser,
    settings: SettingsDep,
) -> RetrainResponse:
    current_user.require_role("admin")

    if request.data_start and request.data_end and request.data_start > request.data_end:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="data_start data_end'den sonra olamaz",
        )

    # Gerçek ortamda burada bir job scheduler veya MLflow pipeline tetiklenir.
    return build_retrain_response(settings, request.reason)