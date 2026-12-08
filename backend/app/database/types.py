from __future__ import annotations

from typing import Any

from sqlalchemy.engine import Dialect
from sqlalchemy.types import LargeBinary, TypeDecorator, UserDefinedType

from app.core.crypto import get_keyring_cipher


class CIText(UserDefinedType[str]):
    """PostgreSQL case-insensitive text extension type (citext)."""

    cache_ok = True

    def get_col_spec(self, **_kw: Any) -> str:
        return "CITEXT"

    def bind_processor(self, _dialect: Dialect) -> Any:
        def process(value: str | None) -> str | None:
            return value

        return process

    def result_processor(self, _dialect: Dialect, _coltype: Any) -> Any:
        def process(value: Any) -> str | None:
            if value is None:
                return None
            return str(value)

        return process


class EncryptedBytes(TypeDecorator[str]):
    """Store UTF-8 sensitive strings encrypted with AES-256-GCM in PostgreSQL bytea."""

    impl = LargeBinary
    cache_ok = True

    def process_bind_param(self, value: str | None, _dialect: Dialect) -> bytes | None:
        if value is None:
            return None
        return get_keyring_cipher().encrypt(value)

    def process_result_value(
        self,
        value: bytes | bytearray | memoryview | None,
        _dialect: Dialect,
    ) -> str | None:
        if value is None:
            return None
        return get_keyring_cipher().decrypt(bytes(value))
