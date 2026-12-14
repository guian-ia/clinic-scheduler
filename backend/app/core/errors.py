from __future__ import annotations

from typing import Any

import structlog
from fastapi import FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

logger = structlog.get_logger(__name__)

# PostgreSQL SQLSTATE codes
EXCLUSION_VIOLATION = "23P01"
DEADLOCK_DETECTED = "40P01"
SERIALIZATION_FAILURE = "40001"
LOCK_NOT_AVAILABLE = "55P03"
UNIQUE_VIOLATION = "23505"
FOREIGN_KEY_VIOLATION = "23503"
CHECK_VIOLATION = "23514"
INSUFFICIENT_PRIVILEGE = "42501"

_PROBLEM_MEDIA_TYPE = "application/problem+json"
_PROBLEM_TYPE_BASE = "https://clinic-scheduler.local/problems"


class ValidationFieldError(BaseModel):
    """Sanitized field-level validation error."""

    field: str
    message: str
    error_type: str


class ProblemDetail(BaseModel):
    """RFC 7807 Problem Details response model."""

    type: str
    title: str
    status: int
    detail: str
    code: str
    request_id: str | None = None
    errors: list[ValidationFieldError] = Field(default_factory=list)


class AppError(Exception):
    """Base domain/application error mapped to RFC 7807 problem+json."""

    status_code: int = status.HTTP_500_INTERNAL_SERVER_ERROR
    error_code: str = "internal_error"
    title: str = "Erro interno"

    def __init__(
        self,
        detail: str | None = None,
        *,
        status_code: int | None = None,
        error_code: str | None = None,
        title: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.detail = detail or self.title
        if status_code is not None:
            self.status_code = status_code
        if error_code is not None:
            self.error_code = error_code
        if title is not None:
            self.title = title
        self.headers = headers or {}
        super().__init__(self.detail)


class SlotUnavailableError(AppError):
    status_code = status.HTTP_409_CONFLICT
    error_code = "slot_unavailable"
    title = "Horário indisponível"


class ConflictError(AppError):
    status_code = status.HTTP_409_CONFLICT
    error_code = "conflict"
    title = "Conflito de dados"


class PastDateError(AppError):
    status_code = status.HTTP_422_UNPROCESSABLE_CONTENT
    error_code = "past_date"
    title = "Data no passado"


class MinBookingNoticeError(AppError):
    status_code = status.HTTP_422_UNPROCESSABLE_CONTENT
    error_code = "min_booking_notice"
    title = "Antecedência mínima não atendida"


class BookingHorizonError(AppError):
    status_code = status.HTTP_422_UNPROCESSABLE_CONTENT
    error_code = "booking_horizon_exceeded"
    title = "Fora do horizonte de agendamento"


class CancellationWindowError(AppError):
    status_code = status.HTTP_422_UNPROCESSABLE_CONTENT
    error_code = "cancellation_window_closed"
    title = "Janela de cancelamento encerrada"


class InvalidStatusTransitionError(AppError):
    status_code = status.HTTP_422_UNPROCESSABLE_CONTENT
    error_code = "invalid_status_transition"
    title = "Transição de status inválida"


class PlanLimitError(AppError):
    status_code = status.HTTP_402_PAYMENT_REQUIRED
    error_code = "plan_limit_reached"
    title = "Limite do plano atingido"


class ClinicSuspendedError(AppError):
    status_code = status.HTTP_403_FORBIDDEN
    error_code = "clinic_suspended"
    title = "Clínica suspensa"


class AuthenticationError(AppError):
    status_code = status.HTTP_401_UNAUTHORIZED
    error_code = "authentication_failed"
    title = "Falha de autenticação"


class AuthorizationError(AppError):
    status_code = status.HTTP_403_FORBIDDEN
    error_code = "forbidden"
    title = "Acesso negado"


class NotFoundError(AppError):
    status_code = status.HTTP_404_NOT_FOUND
    error_code = "not_found"
    title = "Recurso não encontrado"


class RateLimitError(AppError):
    status_code = status.HTTP_429_TOO_MANY_REQUESTS
    error_code = "rate_limit_exceeded"
    title = "Limite de requisições excedido"


class ServiceUnavailableError(AppError):
    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    error_code = "service_unavailable"
    title = "Serviço temporariamente indisponível"


def extract_pg_sqlstate(exc: BaseException) -> str | None:
    """Extract PostgreSQL SQLSTATE across SQLAlchemy/asyncpg exception wrappers."""
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        for attr in ("sqlstate", "pgcode"):
            val = getattr(current, attr, None)
            if isinstance(val, str) and val:
                return val
        orig = getattr(current, "orig", None)
        if isinstance(orig, BaseException) and id(orig) not in seen:
            current = orig
            continue
        current = current.__cause__ or current.__context__
    return None


def _get_request_id(request: Request) -> str | None:
    rid = getattr(request.state, "request_id", None)
    return str(rid) if rid is not None else None


def _problem_response(
    *,
    request: Request,
    status_code: int,
    code: str,
    title: str,
    detail: str,
    errors: list[ValidationFieldError] | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    problem = ProblemDetail(
        type=f"{_PROBLEM_TYPE_BASE}/{code}",
        title=title,
        status=status_code,
        detail=detail,
        code=code,
        request_id=_get_request_id(request),
        errors=errors or [],
    )
    return JSONResponse(
        status_code=status_code,
        content=problem.model_dump(mode="json"),
        media_type=_PROBLEM_MEDIA_TYPE,
        headers=headers,
    )


async def _handle_app_error(request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, AppError):
        return await _handle_unexpected_error(request, exc)
    return _problem_response(
        request=request,
        status_code=exc.status_code,
        code=exc.error_code,
        title=exc.title,
        detail=exc.detail,
        headers=exc.headers or None,
    )


async def _handle_validation_error(request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, RequestValidationError):
        return await _handle_unexpected_error(request, exc)
    safe_errors: list[ValidationFieldError] = []
    for err in exc.errors():
        loc_parts = [str(part) for part in err.get("loc", ())]
        safe_errors.append(
            ValidationFieldError(
                field=".".join(loc_parts),
                message=str(err.get("msg", "Valor inválido")),
                error_type=str(err.get("type", "validation_error")),
            )
        )
    return _problem_response(
        request=request,
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        code="validation_error",
        title="Dados de entrada inválidos",
        detail="Um ou mais campos da requisição são inválidos.",
        errors=safe_errors,
    )


async def _handle_http_exception(request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, HTTPException):
        return await _handle_unexpected_error(request, exc)
    detail = exc.detail if isinstance(exc.detail, str) else "Erro na requisição."
    code_map: dict[int, tuple[str, str]] = {
        400: ("bad_request", "Requisição inválida"),
        401: ("unauthorized", "Não autenticado"),
        403: ("forbidden", "Acesso negado"),
        404: ("not_found", "Recurso não encontrado"),
        405: ("method_not_allowed", "Método não permitido"),
        409: ("conflict", "Conflito"),
        429: ("rate_limit_exceeded", "Limite de requisições excedido"),
    }
    code, title = code_map.get(exc.status_code, ("http_error", "Erro HTTP"))
    headers = dict(exc.headers) if exc.headers else None
    return _problem_response(
        request=request,
        status_code=exc.status_code,
        code=code,
        title=title,
        detail=detail,
        headers=headers,
    )


async def _handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
    logger.exception(
        "unhandled_exception",
        path=request.url.path,
        method=request.method,
        error_class=type(exc).__name__,
    )
    return _problem_response(
        request=request,
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        code="internal_error",
        title="Erro interno do servidor",
        detail="Ocorreu um erro inesperado ao processar sua solicitação.",
    )


def register_exception_handlers(app: FastAPI) -> None:
    """Attach RFC 7807 exception handlers to the FastAPI application."""
    handlers: dict[Any, Any] = {
        AppError: _handle_app_error,
        RequestValidationError: _handle_validation_error,
        HTTPException: _handle_http_exception,
        Exception: _handle_unexpected_error,
    }
    for exc_cls, handler in handlers.items():
        app.add_exception_handler(exc_cls, handler)
