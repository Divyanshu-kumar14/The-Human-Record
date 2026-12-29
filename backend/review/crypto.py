"""Authenticated encryption and hashing helpers for server-side session state."""

import base64
import binascii
import os
from hashlib import sha256

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from fastapi import HTTPException

_NONCE_LEN = 12


def sha256_bytes(value: str | bytes) -> bytes:
    raw = value.encode("utf-8") if isinstance(value, str) else value
    return sha256(raw).digest()


def session_key() -> bytes:
    raw = os.environ.get("REVIEW_SESSION_KEY", "").strip()
    if not raw:
        raise HTTPException(503, "browser_authentication_unavailable")
    try:
        padded = raw + "=" * (-len(raw) % 4)
        key = base64.urlsafe_b64decode(padded.encode("ascii"))
    except (ValueError, UnicodeEncodeError, binascii.Error):
        raise HTTPException(503, "browser_authentication_unavailable") from None
    if len(key) != 32:
        raise HTTPException(503, "browser_authentication_unavailable")
    return key


def encrypt_secret(key: bytes, plaintext: bytes, aad: bytes) -> bytes:
    nonce = os.urandom(_NONCE_LEN)
    return nonce + AESGCM(key).encrypt(nonce, plaintext, aad)


def decrypt_secret(key: bytes, blob: bytes, aad: bytes) -> bytes:
    if len(blob) < _NONCE_LEN + 17:
        raise ValueError("invalid_ciphertext")
    try:
        return AESGCM(key).decrypt(blob[:_NONCE_LEN], blob[_NONCE_LEN:], aad)
    except InvalidTag as exc:
        raise ValueError("invalid_ciphertext") from exc
