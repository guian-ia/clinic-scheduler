from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import re
from functools import lru_cache
from typing import Annotated, Literal
from urllib.parse import quote, unquote, urlparse

from pydantic import Field, SecretStr, ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

_PLACEHOLDER_SECRETS = frozenset(
    {
        "",
        "change-me",
        "change-me-app",
        "change-me-platform",
        "change-me-redis",
        "change-me-min-64-chars",
        "base64-32-bytes",
        "dev@12345",
        "secret",
        "password",
    }
)
_KEY_ID_PATTERN = re.compile(r"^[a-zA-Z0-9_-]{1,16}$")


def _is_placeholder(value: str) -> bool:
    normalized = value.strip().lower()
    return normalized in _PLACEHOLDER_SECRETS or normalized.startswith("change-me")


def _decode_aes256_key(raw_b64: str, field_name: str) -> bytes:
    try:
        decoded = base64.b64decode(raw_b64.strip(), validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError(f"{field_name} must be valid base64") from exc
    if len(decoded) != 32:
        raise ValueError(f"{field_name} must decode to exactly 32 bytes for AES-256-GCM")
    return decoded


def _build_postgres_url(user: str, password: str, host: str, port: int, db: str) -> str:
    return (
        f"postgresql+asyncpg://{quote(user, safe='')}:{quote(password, safe='')}"
        f"@{host}:{port}/{quote(db, safe='')}"
    )


_URL_RESERVED_PASSWORD_CHARS = frozenset({"#", "@", "/", "?", ":"})


def _extract_url_password_strict(url: str, url_name: str) -> str:
    """Extract URL password, rejecting unencoded reserved characters without leaking values."""
    scheme_sep = url.find("://")
    if scheme_sep != -1:
        rest = url[scheme_sep + 3 :]
        at_idx = rest.rfind("@")
        if at_idx != -1:
            userinfo = rest[:at_idx]
            colon_idx = userinfo.find(":")
            if colon_idx != -1:
                raw_pw = userinfo[colon_idx + 1 :]
                if any(ch in _URL_RESERVED_PASSWORD_CHARS for ch in raw_pw):
                    raise ValueError(
                        f"{url_name} contém caracteres reservados não codificados na senha; "
                        "use uma senha só com caracteres seguros (por exemplo hexadecimal) "
                        "ou codifique-a em URL"
                    )

    parsed = urlparse(url)
    if parsed.password is None:
        raise ValueError(
            f"{url_name} contém caracteres reservados não codificados na senha; "
            "use uma senha só com caracteres seguros (por exemplo hexadecimal) "
            "ou codifique-a em URL"
        )
    return unquote(parsed.password)


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=True,
        hide_input_in_errors=True,
    )

    ENV: Literal["development", "test", "staging", "production"] = "development"
    APP_NAME: str = "clinic-scheduler"
    LOG_LEVEL: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    APP_DOMAIN: str = "localhost"

    # Postgres components (used if explicit *_DATABASE_URL vars are omitted)
    POSTGRES_USER: str = "clinic_owner"
    POSTGRES_PASSWORD: SecretStr = SecretStr("")
    POSTGRES_DB: str = "clinic"
    POSTGRES_HOST: str = "localhost"
    POSTGRES_PORT: int = Field(default=5432, ge=1, le=65535)
    APP_DB_PASSWORD: SecretStr = SecretStr("")
    PLATFORM_DB_PASSWORD: SecretStr = SecretStr("")

    # Explicit async SQLAlchemy URLs
    DATABASE_URL: SecretStr | None = None
    PLATFORM_DATABASE_URL: SecretStr | None = None
    MIGRATION_DATABASE_URL: SecretStr | None = None

    # Database connection pool
    DB_POOL_SIZE: int = Field(default=10, ge=1, le=100)
    DB_MAX_OVERFLOW: int = Field(default=10, ge=0, le=100)
    DB_POOL_TIMEOUT: int = Field(default=30, ge=1, le=300)
    DB_POOL_RECYCLE: int = Field(default=1800, ge=60, le=86400)
    DB_STATEMENT_CACHE_SIZE: int = Field(default=0, ge=0, le=1024)

    # Redis
    REDIS_HOST: str = "localhost"
    REDIS_PORT: int = Field(default=6379, ge=1, le=65535)
    REDIS_PASSWORD: SecretStr = SecretStr("")
    REDIS_URL: SecretStr | None = None

    # Security & Encryption
    JWT_SECRET: SecretStr = SecretStr("")
    ACCESS_TOKEN_MINUTES: int = Field(default=15, ge=1, le=120)
    REFRESH_TOKEN_DAYS: int = Field(default=14, ge=1, le=90)
    COOKIE_SECURE: bool | None = None
    TRUSTED_PROXIES: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["127.0.0.1/32", "::1/128"]
    )
    LOGIN_LOCKOUT_THRESHOLD: int = Field(default=5, ge=1, le=20)
    LOGIN_LOCKOUT_MINUTES: int = Field(default=15, ge=1, le=1440)
    REFRESH_GRACE_WINDOW_SECONDS: int = Field(default=10, ge=0, le=60)
    RATE_LIMIT_LOGIN_IP_MAX: int = Field(default=20, ge=1, le=1000)
    RATE_LIMIT_LOGIN_IP_WINDOW_SECONDS: int = Field(default=60, ge=1, le=3600)
    RATE_LIMIT_LOGIN_EMAIL_MAX: int = Field(default=10, ge=1, le=1000)
    RATE_LIMIT_LOGIN_EMAIL_WINDOW_SECONDS: int = Field(default=300, ge=1, le=3600)
    RATE_LIMIT_REFRESH_IP_MAX: int = Field(default=30, ge=1, le=1000)
    RATE_LIMIT_REFRESH_WINDOW_SECONDS: int = Field(default=60, ge=1, le=3600)
    DATA_ENCRYPTION_KEY: SecretStr = SecretStr("")
    DATA_ENCRYPTION_ACTIVE_KEY_ID: str = "v1"
    DATA_ENCRYPTION_KEYS: SecretStr = SecretStr("")
    CORS_ORIGINS: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:3000"]
    )
    COOKIE_DOMAIN: str = "localhost"
    PUBLIC_BASE_DOMAIN: str = "localhost:3000"
    METRICS_TOKEN: SecretStr = SecretStr("")

    # Captcha (Turnstile)
    TURNSTILE_SECRET: SecretStr = SecretStr("")

    # Public Portal OTP & Limits
    OTP_HMAC_SECRET: SecretStr = SecretStr(
        "dev-only-otp-hmac-secret-do-not-use-in-prod-change-me-1234"
    )
    OTP_CLINIC_HOURLY_LIMIT: int = Field(default=50, ge=1, le=10000)
    OTP_CLINIC_DAILY_LIMIT: int = Field(default=200, ge=1, le=100000)
    WHATSAPP_ALLOW_TRIAL_OTP: bool = False
    PUBLIC_MAX_PENDING_APPOINTMENTS_PER_PHONE: int = Field(default=3, ge=1, le=20)
    BOOKING_LOCK_TIMEOUT_SECONDS: float = Field(default=3.0, ge=0.5, le=30.0)

    # WhatsApp Cloud API (Meta)
    WHATSAPP_API_BASE_URL: str = "https://graph.facebook.com/v21.0"
    WHATSAPP_PHONE_NUMBER_ID: str = ""
    WHATSAPP_ACCESS_TOKEN: SecretStr = SecretStr("")
    WHATSAPP_APP_SECRET: SecretStr = SecretStr("")
    WHATSAPP_VERIFY_TOKEN: SecretStr = SecretStr("")
    WHATSAPP_OTP_TEMPLATE_NAME: str = ""
    WHATSAPP_OTP_LANGUAGE: str = "pt_BR"

    # E-mail
    SMTP_HOST: str = ""
    SMTP_PORT: int = Field(default=587, ge=1, le=65535)
    SMTP_USER: str = ""
    SMTP_PASSWORD: SecretStr = SecretStr("")
    EMAIL_FROM: str = "agenda@seudominio.com"

    # Asaas
    ASAAS_BASE_URL: str = "https://sandbox.asaas.com/api/v3"
    ASAAS_API_KEY: SecretStr = SecretStr("")
    ASAAS_WEBHOOK_TOKEN: SecretStr = SecretStr("")

    # Seed (development only)
    SEED_PASSWORD: SecretStr = SecretStr("")

    @field_validator("CORS_ORIGINS", "TRUSTED_PROXIES", mode="before")
    @classmethod
    def _parse_cors_origins(cls, value: object) -> list[str]:
        if isinstance(value, str):
            raw = value.strip()
            if not raw:
                return []
            if raw.startswith("["):
                parsed = json.loads(raw)
                if not isinstance(parsed, list):
                    raise ValueError("CORS_ORIGINS JSON must be a list of strings")
                return [str(item).strip() for item in parsed if str(item).strip()]
            return [item.strip() for item in raw.split(",") if item.strip()]
        if isinstance(value, list):
            return [str(item).strip() for item in value if str(item).strip()]
        raise ValueError("CORS_ORIGINS must be a list or comma-separated string")

    @field_validator("DATA_ENCRYPTION_ACTIVE_KEY_ID")
    @classmethod
    def _validate_active_key_id(cls, value: str) -> str:
        cleaned = value.strip()
        if not _KEY_ID_PATTERN.match(cleaned):
            raise ValueError(
                "DATA_ENCRYPTION_ACTIVE_KEY_ID must match ^[a-zA-Z0-9_-]{1,16}$"
            )
        return cleaned

    @model_validator(mode="after")
    def _finalize_and_validate_secrets(self) -> Settings:
        if self.DATABASE_URL is None:
            self.DATABASE_URL = SecretStr(
                _build_postgres_url(
                    "app_user",
                    self.APP_DB_PASSWORD.get_secret_value(),
                    self.POSTGRES_HOST,
                    self.POSTGRES_PORT,
                    self.POSTGRES_DB,
                )
            )
        if self.PLATFORM_DATABASE_URL is None:
            self.PLATFORM_DATABASE_URL = SecretStr(
                _build_postgres_url(
                    "app_platform",
                    self.PLATFORM_DB_PASSWORD.get_secret_value(),
                    self.POSTGRES_HOST,
                    self.POSTGRES_PORT,
                    self.POSTGRES_DB,
                )
            )
        if self.MIGRATION_DATABASE_URL is None:
            self.MIGRATION_DATABASE_URL = SecretStr(
                _build_postgres_url(
                    self.POSTGRES_USER,
                    self.POSTGRES_PASSWORD.get_secret_value(),
                    self.POSTGRES_HOST,
                    self.POSTGRES_PORT,
                    self.POSTGRES_DB,
                )
            )
        if self.REDIS_URL is None:
            redis_pw = quote(self.REDIS_PASSWORD.get_secret_value(), safe="")
            self.REDIS_URL = SecretStr(
                f"redis://:{redis_pw}@{self.REDIS_HOST}:{self.REDIS_PORT}/0"
            )

        # Validate keyring syntax early in all environments
        _ = self._resolve_keyring(allow_dev_fallback=self.ENV in ("development", "test"))

        if self.ENV in ("staging", "production"):
            self._validate_production_secrets()

        return self

    def _validate_production_secrets(self) -> None:
        jwt_secret = self.JWT_SECRET.get_secret_value()
        if _is_placeholder(jwt_secret) or len(jwt_secret) < 64:
            raise ValueError(
                "JWT_SECRET must be set to a non-placeholder value of at least 64 characters "
                "in staging/production"
            )

        otp_secret = self.OTP_HMAC_SECRET.get_secret_value()
        if _is_placeholder(otp_secret) or len(otp_secret) < 32:
            raise ValueError(
                "OTP_HMAC_SECRET must be set to a non-placeholder value of at least 32 characters "
                "in staging/production"
            )
        if hmac.compare_digest(otp_secret, jwt_secret):
            raise ValueError(
                "OTP_HMAC_SECRET must be distinct from JWT_SECRET in staging/production"
            )

        if "*" in self.CORS_ORIGINS or not self.CORS_ORIGINS:
            raise ValueError(
                "CORS_ORIGINS must specify explicit origins without '*' in staging/production"
            )

        if _is_placeholder(self.METRICS_TOKEN.get_secret_value()):
            raise ValueError("METRICS_TOKEN must be configured in staging/production")

        if _is_placeholder(self.TURNSTILE_SECRET.get_secret_value()):
            raise ValueError("TURNSTILE_SECRET must be configured in staging/production")

        # Validate DB & Redis passwords independently (both standalone and URL-embedded)
        password_pairs: tuple[tuple[str, str, str, SecretStr | None], ...] = (
            (
                "POSTGRES_PASSWORD",
                self.POSTGRES_PASSWORD.get_secret_value(),
                "MIGRATION_DATABASE_URL",
                self.MIGRATION_DATABASE_URL,
            ),
            (
                "APP_DB_PASSWORD",
                self.APP_DB_PASSWORD.get_secret_value(),
                "DATABASE_URL",
                self.DATABASE_URL,
            ),
            (
                "PLATFORM_DB_PASSWORD",
                self.PLATFORM_DB_PASSWORD.get_secret_value(),
                "PLATFORM_DATABASE_URL",
                self.PLATFORM_DATABASE_URL,
            ),
            (
                "REDIS_PASSWORD",
                self.REDIS_PASSWORD.get_secret_value(),
                "REDIS_URL",
                self.REDIS_URL,
            ),
        )
        effective_passwords: dict[str, str] = {}
        for pw_name, standalone_pw, url_name, url_secret in password_pairs:
            url_pw: str | None = None
            if url_secret is not None:
                url_pw = _extract_url_password_strict(url_secret.get_secret_value(), url_name)
                if _is_placeholder(url_pw) or len(url_pw) < 12:
                    raise ValueError(
                        f"{url_name} password must be a non-placeholder secret of at least "
                        "12 characters in staging/production"
                    )
            if (standalone_pw != "" or url_secret is None) and (
                _is_placeholder(standalone_pw) or len(standalone_pw) < 12
            ):
                raise ValueError(
                    f"{pw_name} must be a non-placeholder secret of at least 12 characters "
                    "in staging/production"
                )
            if (
                url_pw is not None
                and standalone_pw != ""
                and not hmac.compare_digest(url_pw, standalone_pw)
            ):
                raise ValueError(
                    f"{pw_name} e {url_name} estão divergentes em staging/production"
                )
            effective_passwords[pw_name] = url_pw if url_pw is not None else standalone_pw

        db_pw_values = [
            effective_passwords["POSTGRES_PASSWORD"],
            effective_passwords["APP_DB_PASSWORD"],
            effective_passwords["PLATFORM_DB_PASSWORD"],
        ]
        if len(set(db_pw_values)) != len(db_pw_values):
            raise ValueError(
                "POSTGRES_PASSWORD, APP_DB_PASSWORD, and PLATFORM_DB_PASSWORD must be distinct "
                "in staging/production"
            )

    def get_otp_hmac_secret(self) -> bytes:
        """Return OTP HMAC secret bytes, failing closed in staging/production if invalid."""
        raw = self.OTP_HMAC_SECRET.get_secret_value()
        if self.ENV in ("staging", "production") and (
            _is_placeholder(raw)
            or len(raw) < 32
            or hmac.compare_digest(raw, self.JWT_SECRET.get_secret_value())
        ):
            raise ValueError("OTP_HMAC_SECRET inválido para staging/production.")
        return raw.encode("utf-8")

    def _resolve_keyring(self, *, allow_dev_fallback: bool) -> dict[str, bytes]:
        keyring: dict[str, bytes] = {}
        extra_keys_raw = self.DATA_ENCRYPTION_KEYS.get_secret_value().strip()
        if extra_keys_raw:
            try:
                parsed = json.loads(extra_keys_raw)
            except json.JSONDecodeError as exc:
                raise ValueError("DATA_ENCRYPTION_KEYS must be valid JSON") from exc
            if not isinstance(parsed, dict):
                raise ValueError("DATA_ENCRYPTION_KEYS must be a JSON object {key_id: b64_key}")
            for raw_kid, raw_val in parsed.items():
                kid = str(raw_kid).strip()
                if not _KEY_ID_PATTERN.match(kid):
                    raise ValueError(f"Invalid key id in DATA_ENCRYPTION_KEYS: {kid!r}")
                if not isinstance(raw_val, str) or _is_placeholder(raw_val):
                    raise ValueError(f"Invalid key material for key id {kid!r}")
                keyring[kid] = _decode_aes256_key(raw_val, f"DATA_ENCRYPTION_KEYS[{kid}]")

        primary_raw = self.DATA_ENCRYPTION_KEY.get_secret_value().strip()
        if primary_raw:
            if _is_placeholder(primary_raw):
                if not allow_dev_fallback:
                    raise ValueError(
                        "DATA_ENCRYPTION_KEY must be a valid base64 32-byte key "
                        "in staging/production"
                    )
                if "v1" not in keyring:
                    keyring["v1"] = hashlib.sha256(
                        f"dev-only:{self.APP_NAME}:{self.POSTGRES_DB}".encode()
                    ).digest()
            else:
                keyring.setdefault("v1", _decode_aes256_key(primary_raw, "DATA_ENCRYPTION_KEY"))
        elif allow_dev_fallback and "v1" not in keyring:
            keyring["v1"] = hashlib.sha256(
                f"dev-only:{self.APP_NAME}:{self.POSTGRES_DB}".encode()
            ).digest()

        if self.DATA_ENCRYPTION_ACTIVE_KEY_ID not in keyring:
            kid = self.DATA_ENCRYPTION_ACTIVE_KEY_ID
            raise ValueError(f"Active key id {kid!r} not found in encryption keyring")
        return keyring

    @property
    def using_dev_placeholder_secrets(self) -> bool:
        return _is_placeholder(self.DATA_ENCRYPTION_KEY.get_secret_value()) or _is_placeholder(
            self.JWT_SECRET.get_secret_value()
        )

    def get_encryption_keyring(self) -> tuple[str, dict[str, bytes]]:
        """Return (active_key_id, {key_id: 32-byte key})."""
        allow_dev_fallback = self.ENV in ("development", "test")
        return self.DATA_ENCRYPTION_ACTIVE_KEY_ID, self._resolve_keyring(
            allow_dev_fallback=allow_dev_fallback
        )

    @property
    def cookie_secure(self) -> bool:
        if self.COOKIE_SECURE is not None:
            return self.COOKIE_SECURE
        return self.ENV != "development"

    @property
    def database_url(self) -> str:
        if self.DATABASE_URL is None:
            raise ValueError("DATABASE_URL is not configured")
        return self.DATABASE_URL.get_secret_value()

    @property
    def platform_database_url(self) -> str:
        if self.PLATFORM_DATABASE_URL is None:
            raise ValueError("PLATFORM_DATABASE_URL is not configured")
        return self.PLATFORM_DATABASE_URL.get_secret_value()

    @property
    def migration_database_url(self) -> str:
        if self.MIGRATION_DATABASE_URL is None:
            raise ValueError("MIGRATION_DATABASE_URL is not configured")
        return self.MIGRATION_DATABASE_URL.get_secret_value()

    @property
    def redis_url(self) -> str:
        if self.REDIS_URL is None:
            raise ValueError("REDIS_URL is not configured")
        return self.REDIS_URL.get_secret_value()


class SettingsConfigurationError(RuntimeError):
    """Raised when application settings fail validation without exposing raw inputs."""


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached Settings instance without exposing raw secret inputs on failure."""
    try:
        return Settings()
    except ValidationError as exc:
        raise SettingsConfigurationError(format_settings_validation_error(exc)) from None


def clear_settings_cache() -> None:
    """Clear settings cache (intended for tests)."""
    get_settings.cache_clear()


def format_settings_validation_error(exc: ValidationError) -> str:
    """Format Pydantic ValidationError with field names and messages only (no inputs)."""
    parts: list[str] = []
    for err in exc.errors(include_input=False, include_url=False, include_context=False):
        loc = ".".join(str(segment) for segment in err.get("loc", ())) or "config"
        msg = str(err.get("msg", "valor inválido"))
        parts.append(f"{loc}: {msg}")
    return "; ".join(parts) if parts else "Configuração inválida."
