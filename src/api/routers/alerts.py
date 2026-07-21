"""Alert yönetim endpoint'leri."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Query, status

from src.api.dependencies import AuthUser
from src.api.schemas import (
    AlertListResponse,
    AlertOut,
    AlertUpdateRequest,
    PaginationMeta,
)
from src.storage.memory_store import get_store

router = APIRouter(prefix="/alerts", tags=["Alerts"])


@router.get(
    "",
    response_model=AlertListResponse,
    summary="Uyarıları listele",
)
async def list_alerts(
    current_user: AuthUser,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    alert_status: str | None = Query(
        default=None,
        alias="status",
        pattern=r"^(open|acknowledged|resolved|suppressed)$",
    ),
    severity: str | None = Query(
        default=None,
        pattern=r"^(LOW|MEDIUM|HIGH|CRITICAL)$",
    ),
    service: str | None = Query(default=None),
) -> AlertListResponse:
    """Aktif ve geçmiş uyarıları filtreli şekilde listeler."""
    items = get_store().list_alerts(
        status=alert_status,
        severity=severity,
        service=service,
    )
    start = (page - 1) * page_size
    end = start + page_size
    page_items = items[start:end]

    return AlertListResponse(
        data=[
            AlertOut(
                alert_id=item.alert_id,
                created_at=item.created_at,
                service=item.service,
                severity=item.severity.value,
                status=item.status.value,
                summary=item.summary,
                log_ids=item.log_ids,
                requires_immediate_action=item.requires_immediate_action,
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


@router.patch(
    "/{alert_id}",
    response_model=AlertOut,
    summary="Uyarı durumunu güncelle",
)
async def update_alert(
    alert_id: Annotated[str, Path(description="Uyarı ID")],
    body: AlertUpdateRequest,
    current_user: AuthUser,
) -> AlertOut:
    """
    Uyarı durumunu acknowledged / resolved / suppressed olarak günceller.

    Öğretici Not:
    acknowledged_by alanı current_user.email'den doldurulur.
    Kim onayladı? Audit trail için önemli.
    """
    current_user.require_role("admin")
    store = get_store()
    if store.get_alert(alert_id) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Alert bulunamadı: {alert_id}",
        )

    try:
        updated = store.update_alert(
            alert_id,
            status=body.status,
            note=body.note,
            acknowledged_by=current_user.email,
        )
    except KeyError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Alert bulunamadı: {alert_id}",
        ) from exc

    return AlertOut(
        alert_id=updated.alert_id,
        created_at=updated.created_at,
        service=updated.service,
        severity=updated.severity.value,
        status=updated.status.value,
        summary=updated.summary,
        log_ids=updated.log_ids,
        requires_immediate_action=updated.requires_immediate_action,
    )


@router.get(
    "/{alert_id}",
    response_model=AlertOut,
    summary="Tek uyarı detayı",
    description="Tek uyarıyı getirir.",
)
async def get_alert(
    alert_id: str,
    current_user: AuthUser,
) -> AlertOut:
    alert = get_store().get_alert(alert_id)
    if alert is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Alert bulunamadı: {alert_id}",
        )

    return AlertOut(
        alert_id=alert.alert_id,
        created_at=alert.created_at,
        service=alert.service,
        severity=alert.severity.value,
        status=alert.status.value,
        summary=alert.summary,
        log_ids=alert.log_ids,
        requires_immediate_action=alert.requires_immediate_action,
    )
