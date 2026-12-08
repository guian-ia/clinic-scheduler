from __future__ import annotations

import re

import phonenumbers
from pydantic import BaseModel, Field

HEX_COLOR_PATTERN = re.compile(r"^#[0-9a-fA-F]{6}$")
SLUG_PATTERN = re.compile(r"^[a-z0-9]([a-z0-9-]{1,38}[a-z0-9])$")


class PaginatedResponse[T](BaseModel):
    """Standard offset/limit paginated response (§9.3)."""

    items: list[T]
    total: int = Field(ge=0)
    limit: int = Field(ge=1, le=100)
    offset: int = Field(ge=0)


def validate_e164_phone(raw_phone: str) -> str:
    """Parse and normalize a phone number to strict E.164 format."""
    cleaned = raw_phone.strip()
    if not cleaned.startswith("+"):
        raise ValueError(
            "Telefone deve estar no formato internacional E.164 (ex.: +5511999990000)."
        )
    try:
        parsed = phonenumbers.parse(cleaned, None)
    except phonenumbers.NumberParseException as exc:
        raise ValueError("Telefone inválido para formato E.164.") from exc
    if not phonenumbers.is_valid_number(parsed):
        raise ValueError("Número de telefone inválido.")
    return phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164)
