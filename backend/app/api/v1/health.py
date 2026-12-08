from __future__ import annotations

import asyncio
from typing import Literal

import redis.asyncio as aioredis
import structlog
from fastapi import APIRouter, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import text

from app.config.settings import get_settings
from app.database.redis import create_redis_client
from app.database.session import get_tenant_engine

logger = structlog.get_logger(__name__)

router = APIRouter(tags=["Saúde"])

_HEALTH_CHECK_TIMEOUT_SECONDS = 3.0


class LivenessResponse(BaseModel):
    status: Literal["ok"] = "ok"


class ReadinessChecks(BaseModel):
    database: Literal["ok", "error"]
    redis: Literal["ok", "error"]


class ReadinessResponse(BaseModel):
    status: Literal["ok", "degraded"]
    checks: ReadinessChecks


async def _check_database() -> bool:
    try:
        engine = get_tenant_engine()
        async with asyncio.timeout(_HEALTH_CHECK_TIMEOUT_SECONDS):
            async with engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
        return True
    except Exception as exc:
        logger.warning("health_ready_db_failed", error_class=type(exc).__name__)
        return False


async def _check_redis(request: Request) -> bool:
    ephemeral_client: aioredis.Redis | None = None
    try:
        client: aioredis.Redis | None = getattr(request.app.state, "redis", None)
        if client is None:
            settings = get_settings()
            ephemeral_client = create_redis_client(
                settings.redis_url,
                socket_connect_timeout=2.0,
                socket_timeout=2.0,
            )
            client = ephemeral_client

        async with asyncio.timeout(_HEALTH_CHECK_TIMEOUT_SECONDS):
            pong = await client.ping()
        return bool(pong)
    except Exception as exc:
        logger.warning("health_ready_redis_failed", error_class=type(exc).__name__)
        return False
    finally:
        if ephemeral_client is not None:
            await ephemeral_client.aclose()


@router.get(
    "/health/live",
    response_model=LivenessResponse,
    summary="Verificação de liveness da API",
)
async def health_live() -> LivenessResponse:
    """Confirm the API process is alive and serving HTTP."""
    return LivenessResponse(status="ok")


@router.get(
    "/health/ready",
    response_model=ReadinessResponse,
    responses={
        status.HTTP_503_SERVICE_UNAVAILABLE: {
            "model": ReadinessResponse,
            "description": "Dependência de banco ou Redis indisponível",
        }
    },
    summary="Verificação de readiness (PostgreSQL + Redis)",
)
async def health_ready(request: Request) -> JSONResponse:
    """Verify connectivity to PostgreSQL and Redis without exposing internal details."""
    db_ok, redis_ok = await asyncio.gather(
        _check_database(),
        _check_redis(request),
    )
    overall: Literal["ok", "degraded"] = "ok" if (db_ok and redis_ok) else "degraded"
    payload = ReadinessResponse(
        status=overall,
        checks=ReadinessChecks(
            database="ok" if db_ok else "error",
            redis="ok" if redis_ok else "error",
        ),
    )
    code = status.HTTP_200_OK if overall == "ok" else status.HTTP_503_SERVICE_UNAVAILABLE
    return JSONResponse(status_code=code, content=payload.model_dump(mode="json"))
