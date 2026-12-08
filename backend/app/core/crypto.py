from __future__ import annotations

import os
from collections.abc import Mapping

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.config.settings import get_settings

_NONCE_SIZE = 12


class EncryptionError(Exception):
    """Raised when field-level encryption or decryption fails."""


class KeyringCipher:
    """AES-256-GCM cipher with versioned key-id prefix and AAD binding."""

    def __init__(self, active_key_id: str, keyring: Mapping[str, bytes]) -> None:
        if active_key_id not in keyring:
            raise EncryptionError("Active encryption key id not present in keyring")
        for kid, key in keyring.items():
            if len(key) != 32:
                raise EncryptionError(f"Key {kid!r} must be exactly 32 bytes")
        self._active_key_id = active_key_id
        self._ciphers: dict[str, AESGCM] = {kid: AESGCM(key) for kid, key in keyring.items()}

    @property
    def active_key_id(self) -> str:
        return self._active_key_id

    def encrypt(self, plaintext: str) -> bytes:
        """Encrypt UTF-8 text into b'<key_id>:' + nonce(12) + ciphertext + tag(16)."""
        nonce = os.urandom(_NONCE_SIZE)
        aad = self._active_key_id.encode("ascii")
        ciphertext = self._ciphers[self._active_key_id].encrypt(
            nonce,
            plaintext.encode("utf-8"),
            aad,
        )
        return aad + b":" + nonce + ciphertext

    def decrypt(self, token: bytes) -> str:
        """Decrypt versioned AES-256-GCM payload and return UTF-8 plaintext."""
        sep = token.find(b":")
        if sep <= 0:
            raise EncryptionError("Malformed encrypted payload: missing key version prefix")

        raw_kid = token[:sep]
        payload = token[sep + 1 :]
        if len(payload) < _NONCE_SIZE + 16:
            raise EncryptionError("Malformed encrypted payload: truncated ciphertext")

        try:
            key_id = raw_kid.decode("ascii")
        except UnicodeDecodeError as exc:
            raise EncryptionError("Malformed encrypted payload: invalid key id encoding") from exc

        cipher = self._ciphers.get(key_id)
        if cipher is None:
            raise EncryptionError(f"Unknown encryption key id: {key_id!r}")

        nonce = payload[:_NONCE_SIZE]
        ciphertext = payload[_NONCE_SIZE:]
        try:
            plaintext_bytes = cipher.decrypt(nonce, ciphertext, raw_kid)
        except InvalidTag as exc:
            raise EncryptionError("Failed to authenticate encrypted payload") from exc

        try:
            return plaintext_bytes.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise EncryptionError("Decrypted payload is not valid UTF-8") from exc

    def needs_rotation(self, token: bytes) -> bool:
        """Return True when ciphertext was encrypted by a non-active key id."""
        sep = token.find(b":")
        if sep <= 0:
            return True
        return token[:sep] != self._active_key_id.encode("ascii")

    def rotate(self, token: bytes) -> bytes:
        """Decrypt with historical key and re-encrypt using active_key_id."""
        return self.encrypt(self.decrypt(token))


def get_keyring_cipher() -> KeyringCipher:
    """Build a KeyringCipher from current Settings."""
    active_key_id, keyring = get_settings().get_encryption_keyring()
    return KeyringCipher(active_key_id=active_key_id, keyring=keyring)
