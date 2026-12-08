from __future__ import annotations

import base64

import pytest
from sqlalchemy.dialects import postgresql

from app.config.settings import clear_settings_cache
from app.core.crypto import EncryptionError, KeyringCipher
from app.database.types import EncryptedBytes


def test_aes_gcm_roundtrip_and_key_rotation() -> None:
    key_v1 = b"\x01" * 32
    key_v2 = b"\x02" * 32

    cipher_v1 = KeyringCipher("v1", {"v1": key_v1})
    plaintext = "1990-05-14 | Observação médica administrativa"
    encrypted = cipher_v1.encrypt(plaintext)

    assert encrypted.startswith(b"v1:")
    assert plaintext.encode("utf-8") not in encrypted
    assert cipher_v1.decrypt(encrypted) == plaintext
    assert cipher_v1.needs_rotation(encrypted) is False

    cipher_v2 = KeyringCipher("v2", {"v1": key_v1, "v2": key_v2})
    assert cipher_v2.decrypt(encrypted) == plaintext
    assert cipher_v2.needs_rotation(encrypted) is True

    rotated = cipher_v2.rotate(encrypted)
    assert rotated.startswith(b"v2:")
    assert cipher_v2.decrypt(rotated) == plaintext
    assert cipher_v2.needs_rotation(rotated) is False


def test_tampered_ciphertext_or_key_prefix_fails_authentication() -> None:
    key_v1 = b"\x03" * 32
    key_v2 = b"\x04" * 32
    cipher = KeyringCipher("v1", {"v1": key_v1, "v2": key_v2})

    token = bytearray(cipher.encrypt("dados sensíveis"))
    token[-1] ^= 0xFF
    with pytest.raises(EncryptionError):
        cipher.decrypt(bytes(token))

    valid = cipher.encrypt("dados sensíveis")
    swapped_prefix = b"v2:" + valid.split(b":", 1)[1]
    with pytest.raises(EncryptionError):
        cipher.decrypt(swapped_prefix)


def test_encrypted_bytes_type_decorator_roundtrip(monkeypatch: pytest.MonkeyPatch) -> None:
    key_b64 = base64.b64encode(b"\x09" * 32).decode("ascii")
    monkeypatch.setenv("DATA_ENCRYPTION_KEY", key_b64)
    clear_settings_cache()

    decorator = EncryptedBytes()
    dialect = postgresql.dialect()

    assert decorator.process_bind_param(None, dialect) is None
    assert decorator.process_result_value(None, dialect) is None

    bound = decorator.process_bind_param("Paciente com restrição de horário", dialect)
    assert isinstance(bound, bytes)
    assert b"Paciente" not in bound

    # Simulate asyncpg returning memoryview
    decoded = decorator.process_result_value(memoryview(bound), dialect)
    assert decoded == "Paciente com restrição de horário"
