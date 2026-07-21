"""
FastAPI Dependency Injection tanımları.

Öğretici Not:
    FastAPI'de Depends() ile dependency injection:

        @app.get("/logs")
        async def get_logs(
            settings: AppSettings = Depends(get_settings),  # otomatik inject
            db: ElasticsearchClient = Depends(get_es_client),
        ):
            ...

    Faydaları:
    1. Her endpoint bağımlılıklarını açıkça beyan eder
    2. Test'te mock ile değiştirme kolay:
           app.dependency_overrides[get_es_client] = lambda: FakeClient()
    3. Singleton'lar (settings, db) bir kez oluşturulur

    get_current_user:
    JWT token decode eder → User nesnesine dönüştürür.
    Token geçersizse 401 döner — endpoint kodu hiç çalışmaz.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, HTTPException, Security, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from src.core.settings import AppSettings, get_settings
from src.inference.triton_client import TritonLogAnalyzer
from src.rag.pipeline import RAGPipeline

logger = logging.getLogger(__name__)

# Bearer token scheme — Swagger UI'da "Authorize" butonu gösterir
_bearer_scheme = HTTPBearer(auto_error=True)


# =============================================================
# Auth
# =============================================================

@dataclass
class CurrentUser:
    """Decode edilmiş JWT'den gelen kullanıcı bilgisi."""
    user_id: str
    email: str
    roles: list[str]

    def has_role(self, role: str) -> bool:
        return role in self.roles

    def require_role(self, role: str) -> None:
        """Rol yoksa 403 fırlatır."""
        if not self.has_role(role):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Bu işlem için '{role}' rolü gereklidir.",
            )


async def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials, Security(_bearer_scheme)],
    settings: Annotated[AppSettings, Depends(get_settings)],
) -> CurrentUser:
    """
    Bearer token'ı doğrular ve CurrentUser döndürür.

    Token geçersizse → 401 Unauthorized
    """
    from jose import JWTError, jwt  # type: ignore[import]

    token = credentials.credentials
    try:
        payload = jwt.decode(
            token,
            settings.secret_key.get_secret_value(),
            algorithms=[settings.jwt_algorithm],
            issuer=settings.jwt_issuer,
            audience=settings.jwt_audience,
            options={
                "require_exp": True,
                "require_iat": True,
                "require_sub": True,
            },
        )
        user_id: str = payload.get("sub", "")
        email: str = payload.get("email", "")
        roles_value = payload.get("roles", [])

        if not isinstance(roles_value, list) or not all(isinstance(role, str) for role in roles_value):
            raise JWTError("roles alanı geçersiz")

        roles: list[str] = roles_value

        if not user_id:
            raise JWTError("sub eksik")
        if not isinstance(email, str) or not email.strip():
            raise JWTError("email eksik")

        return CurrentUser(user_id=user_id, email=email, roles=roles)

    except JWTError as e:
        logger.warning("Geçersiz token: %s", e)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Geçersiz veya süresi dolmuş token.",
            headers={"WWW-Authenticate": "Bearer"},
        ) from e


# =============================================================
# Servis Bağımlılıkları — Singleton'lar
# =============================================================

# Modül seviyesinde singleton'lar
# Bu nesneler uygulama başlarken bir kez oluşturulur
_triton_analyzer: TritonLogAnalyzer | None = None
_rag_pipeline: RAGPipeline | None = None


def get_triton_analyzer() -> TritonLogAnalyzer:
    """TritonLogAnalyzer singleton'ı döndürür."""
    global _triton_analyzer
    if _triton_analyzer is None:
        _triton_analyzer = TritonLogAnalyzer()
    return _triton_analyzer


def get_rag_pipeline() -> RAGPipeline:
    """RAGPipeline singleton'ı döndürür."""
    global _rag_pipeline
    if _rag_pipeline is None:
        _rag_pipeline = RAGPipeline()
    return _rag_pipeline


# =============================================================
# Tip kısayolları — endpoint imzalarını kısa tutar
# =============================================================

AuthUser = Annotated[CurrentUser, Depends(get_current_user)]
TritonDep = Annotated[TritonLogAnalyzer, Depends(get_triton_analyzer)]
RAGDep = Annotated[RAGPipeline, Depends(get_rag_pipeline)]
SettingsDep = Annotated[AppSettings, Depends(get_settings)]
