from __future__ import annotations

import hmac
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import redis.asyncio as aioredis
import structlog
from fastapi import FastAPI, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from app.api.v1.health import router as health_router
from app.api.v1.router import api_v1_router
from app.config.settings import Settings, get_settings
from app.core.errors import AuthorizationError, register_exception_handlers
from app.core.logging import configure_logging
from app.database.session import dispose_engines
from app.middlewares import AccessLogMiddleware, RequestIdMiddleware, SecurityHeadersMiddleware

logger = structlog.get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Configure logging, shared Redis pool, and clean shutdown disposal."""
    settings = get_settings()
    configure_logging(settings.LOG_LEVEL)

    if settings.using_dev_placeholder_secrets:
        logger.warning(
            "dev_placeholder_secrets_in_use",
            env=settings.ENV,
            message="Using development placeholder secrets; never deploy with these values.",
        )

    redis_client = aioredis.from_url(
        settings.redis_url,
        socket_connect_timeout=3.0,
        socket_timeout=3.0,
        decode_responses=True,
    )
    app.state.redis = redis_client
    logger.info("api_startup_complete", env=settings.ENV)

    try:
        yield
    finally:
        await redis_client.aclose()
        await dispose_engines()
        logger.info("api_shutdown_complete")


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure the FastAPI application instance."""
    cfg = settings or get_settings()
    enable_docs = cfg.ENV != "production"

    app = FastAPI(
        title="Clinic Scheduler API",
        version="0.1.0",
        description="API multi-tenant de agendamento para clínicas.",
        lifespan=lifespan,
        docs_url="/docs" if enable_docs else None,
        redoc_url="/redoc" if enable_docs else None,
        openapi_url="/openapi.json" if enable_docs else None,
    )

    register_exception_handlers(app)

    # Middlewares run outermost -> innermost in reverse order of add_middleware calls:
    # RequestIdMiddleware (outermost) -> SecurityHeadersMiddleware -> AccessLogMiddleware -> CORSMiddleware
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.CORS_ORIGINS,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=[
            "Authorization",
            "Content-Type",
            "X-Requested-With",
            "X-Request-ID",
        ],
    )
    app.add_middleware(AccessLogMiddleware)
    app.add_middleware(SecurityHeadersMiddleware, env=cfg.ENV)
    app.add_middleware(RequestIdMiddleware)

    # Root health endpoints for container probes (ADR-004) and versioned API v1 router
    app.include_router(health_router)
    app.include_router(api_v1_router)

    @app.get("/metrics", include_in_schema=False)
    async def metrics(request: Request) -> Response:
        token = get_settings().METRICS_TOKEN.get_secret_value()
        if token:
            auth_header = request.headers.get("authorization", "")
            provided = (
                auth_header.removeprefix("Bearer ")
                if auth_header.startswith("Bearer ")
                else ""
            )
            if not provided or not hmac.compare_digest(provided, token):
                raise AuthorizationError("Token de métricas inválido.")
        elif get_settings().ENV in ("staging", "production"):
            raise AuthorizationError("Endpoint de métricas desabilitado sem METRICS_TOKEN.")
        return Response(
            content=generate_latest(),
            status_code=status.HTTP_200_OK,
            media_type=CONTENT_TYPE_LATEST,
        )

    return app


app = create_app()
