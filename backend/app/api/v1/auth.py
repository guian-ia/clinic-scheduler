from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    get_platform_session,
    get_redis_client,
    require_active_clinic,
)
from app.config.settings import Settings, get_settings
from app.core.clock import Clock, get_clock
from app.core.errors import AuthorizationError
from app.core.security import hash_email_for_audit
from app.core.tenancy import AuthenticatedUser
from app.middlewares.rate_limit import SlidingWindowRateLimiter, extract_client_ip
from app.schemas.auth import (
    AUTH_ERROR_RESPONSES,
    AccessTokenResponse,
    LoginRequest,
    MeResponse,
)
from app.services.auth import AuthService

router = APIRouter(prefix="/auth", tags=["Autenticação"])

_REFRESH_COOKIE_NAME = "refresh_token"
_REFRESH_COOKIE_PATH = "/api/v1/auth"


def _set_refresh_cookie(response: Response, token: str, settings: Settings) -> None:
    response.set_cookie(
        key=_REFRESH_COOKIE_NAME,
        value=token,
        max_age=settings.REFRESH_TOKEN_DAYS * 86400,
        path=_REFRESH_COOKIE_PATH,
        domain=settings.COOKIE_DOMAIN if settings.COOKIE_DOMAIN != "localhost" else None,
        secure=settings.cookie_secure,
        httponly=True,
        samesite="strict",
    )


def _clear_refresh_cookie(response: Response, settings: Settings) -> None:
    response.delete_cookie(
        key=_REFRESH_COOKIE_NAME,
        path=_REFRESH_COOKIE_PATH,
        domain=settings.COOKIE_DOMAIN if settings.COOKIE_DOMAIN != "localhost" else None,
        secure=settings.cookie_secure,
        httponly=True,
        samesite="strict",
    )


def _require_csrf_header(request: Request) -> None:
    if not request.headers.get("x-requested-with"):
        raise AuthorizationError("Header X-Requested-With obrigatório.")


@router.post(
    "/login",
    response_model=AccessTokenResponse,
    responses={
        401: AUTH_ERROR_RESPONSES[401],
        403: AUTH_ERROR_RESPONSES[403],
        422: AUTH_ERROR_RESPONSES[422],
        429: AUTH_ERROR_RESPONSES[429],
    },
    summary="Autenticar usuário e emitir access token + refresh cookie",
)
async def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    session: Annotated[AsyncSession, Depends(get_platform_session)],
    settings: Annotated[Settings, Depends(get_settings)],
    clock: Annotated[Clock, Depends(get_clock)],
) -> AccessTokenResponse:
    client_ip = extract_client_ip(request, settings.TRUSTED_PROXIES)
    limiter = SlidingWindowRateLimiter(get_redis_client(request))
    now_ms = int(clock.now().timestamp() * 1000)

    await limiter.enforce(
        key=f"rl:auth:login:ip:{client_ip}",
        max_requests=settings.RATE_LIMIT_LOGIN_IP_MAX,
        window_seconds=settings.RATE_LIMIT_LOGIN_IP_WINDOW_SECONDS,
        now_ms=now_ms,
    )
    await limiter.enforce(
        key=f"rl:auth:login:email:{hash_email_for_audit(payload.email)}",
        max_requests=settings.RATE_LIMIT_LOGIN_EMAIL_MAX,
        window_seconds=settings.RATE_LIMIT_LOGIN_EMAIL_WINDOW_SECONDS,
        now_ms=now_ms,
    )

    service = AuthService(session=session, settings=settings, clock=clock)
    request_id = getattr(request.state, "request_id", None)
    tokens = await service.login(
        email=payload.email,
        password=payload.password,
        ip=client_ip,
        user_agent=request.headers.get("user-agent"),
        request_id=str(request_id) if request_id is not None else None,
    )
    _set_refresh_cookie(response, tokens.refresh_token, settings)
    return AccessTokenResponse(
        access_token=tokens.access_token,
        expires_in=tokens.expires_in,
    )


@router.post(
    "/refresh",
    response_model=AccessTokenResponse,
    responses={
        401: AUTH_ERROR_RESPONSES[401],
        403: AUTH_ERROR_RESPONSES[403],
        429: AUTH_ERROR_RESPONSES[429],
    },
    summary="Rotacionar refresh token via cookie HttpOnly",
)
async def refresh_token(
    request: Request,
    response: Response,
    session: Annotated[AsyncSession, Depends(get_platform_session)],
    settings: Annotated[Settings, Depends(get_settings)],
    clock: Annotated[Clock, Depends(get_clock)],
) -> AccessTokenResponse:
    _require_csrf_header(request)
    client_ip = extract_client_ip(request, settings.TRUSTED_PROXIES)
    limiter = SlidingWindowRateLimiter(get_redis_client(request))
    now_ms = int(clock.now().timestamp() * 1000)

    await limiter.enforce(
        key=f"rl:auth:refresh:ip:{client_ip}",
        max_requests=settings.RATE_LIMIT_REFRESH_IP_MAX,
        window_seconds=settings.RATE_LIMIT_REFRESH_WINDOW_SECONDS,
        now_ms=now_ms,
    )

    service = AuthService(session=session, settings=settings, clock=clock)
    request_id = getattr(request.state, "request_id", None)
    tokens = await service.refresh(
        raw_refresh_token=request.cookies.get(_REFRESH_COOKIE_NAME),
        ip=client_ip,
        user_agent=request.headers.get("user-agent"),
        request_id=str(request_id) if request_id is not None else None,
    )
    _set_refresh_cookie(response, tokens.refresh_token, settings)
    return AccessTokenResponse(
        access_token=tokens.access_token,
        expires_in=tokens.expires_in,
    )


@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={403: AUTH_ERROR_RESPONSES[403]},
    summary="Revogar refresh token atual e limpar cookie",
)
async def logout(
    request: Request,
    response: Response,
    session: Annotated[AsyncSession, Depends(get_platform_session)],
    settings: Annotated[Settings, Depends(get_settings)],
    clock: Annotated[Clock, Depends(get_clock)],
) -> Response:
    _require_csrf_header(request)
    client_ip = extract_client_ip(request, settings.TRUSTED_PROXIES)
    request_id = getattr(request.state, "request_id", None)

    service = AuthService(session=session, settings=settings, clock=clock)
    await service.logout(
        raw_refresh_token=request.cookies.get(_REFRESH_COOKIE_NAME),
        ip=client_ip,
        request_id=str(request_id) if request_id is not None else None,
    )
    _clear_refresh_cookie(response, settings)
    response.status_code = status.HTTP_204_NO_CONTENT
    return response


@router.get(
    "/me",
    response_model=MeResponse,
    responses={
        401: AUTH_ERROR_RESPONSES[401],
        403: AUTH_ERROR_RESPONSES[403],
    },
    summary="Retornar perfil, permissões e status da clínica do usuário autenticado",
)
async def get_me(
    user: Annotated[AuthenticatedUser, Depends(require_active_clinic(allow_suspended=False))],
) -> MeResponse:
    return MeResponse(
        user_id=user.user_id,
        email=user.email,
        full_name=user.full_name,
        role=user.role,
        clinic_id=user.clinic_id,
        clinic_status=user.clinic_status,
        professional_id=user.professional_id,
        permissions=user.permissions,
    )
