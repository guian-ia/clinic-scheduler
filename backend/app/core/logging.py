from __future__ import annotations

import logging
import re
import sys
from collections.abc import MutableMapping
from typing import Any

import structlog
from structlog.typing import EventDict, WrappedLogger

_SENSITIVE_KEY_TOKENS = (
    "password",
    "passwd",
    "secret",
    "token",
    "api_key",
    "apikey",
    "authorization",
    "cookie",
    "phone",
    "email",
    "full_name",
    "birth_date",
    "notes",
    "otp",
    "encryption_key",
    "database_url",
    "redis_url",
    "dsn",
)
_URL_CREDENTIALS_RE = re.compile(r"(://)([^:/@\s]+):([^@/\s]+)(@)")
_REDACTED = "[REDACTED]"


def _is_sensitive_key(key: str) -> bool:
    lowered = key.lower()
    return any(tok in lowered for tok in _SENSITIVE_KEY_TOKENS)


def _scrub_value(value: Any) -> Any:
    if isinstance(value, str):
        return _URL_CREDENTIALS_RE.sub(r"\1[REDACTED]:[REDACTED]\4", value)
    if isinstance(value, dict):
        return {
            k: _REDACTED if isinstance(k, str) and _is_sensitive_key(k) else _scrub_value(v)
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [_scrub_value(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_scrub_value(item) for item in value)
    return value


def scrub_sensitive_data(
    _logger: WrappedLogger,
    _method_name: str,
    event_dict: MutableMapping[str, Any],
) -> EventDict:
    """Redact PII, secrets, tokens, and credentialed URLs from structured logs."""
    for key in list(event_dict.keys()):
        if isinstance(key, str) and _is_sensitive_key(key):
            event_dict[key] = _REDACTED
        else:
            event_dict[key] = _scrub_value(event_dict[key])
    return dict(event_dict)


def configure_logging(log_level: str = "INFO") -> None:
    """Configure structlog JSON logging and quiet raw uvicorn access logs."""
    shared_processors: list[structlog.types.Processor] = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
        scrub_sensitive_data,
    ]

    structlog.configure(
        processors=[
            *shared_processors,
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )

    formatter = structlog.stdlib.ProcessorFormatter(
        foreign_pre_chain=shared_processors,
        processors=[
            structlog.stdlib.ProcessorFormatter.remove_processors_meta,
            structlog.processors.JSONRenderer(),
        ],
    )

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(formatter)

    root_logger = logging.getLogger()
    root_logger.handlers.clear()
    root_logger.addHandler(handler)
    root_logger.setLevel(getattr(logging, log_level.upper(), logging.INFO))

    # Avoid duplicate/unscrubbed query-string access logs from uvicorn
    uvicorn_access = logging.getLogger("uvicorn.access")
    uvicorn_access.handlers.clear()
    uvicorn_access.propagate = False
    uvicorn_access.setLevel(logging.WARNING)


def bind_request_context(
    *,
    request_id: str | None = None,
    clinic_id: str | None = None,
    user_id: str | None = None,
) -> None:
    """Bind request correlation fields into structlog contextvars."""
    payload: dict[str, str] = {}
    if request_id is not None:
        payload["request_id"] = request_id
    if clinic_id is not None:
        payload["clinic_id"] = clinic_id
    if user_id is not None:
        payload["user_id"] = user_id
    if payload:
        structlog.contextvars.bind_contextvars(**payload)


def clear_request_context() -> None:
    """Clear structlog contextvars at request end."""
    structlog.contextvars.clear_contextvars()
