"""Password hashing and signed session cookies (stdlib only)."""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 200_000)
    return f"pbkdf2${salt.hex()}${dk.hex()}"


def check_password(password: str, stored: str) -> bool:
    try:
        _, salt_hex, dk_hex = stored.split("$")
    except ValueError:
        return False
    dk = hashlib.pbkdf2_hmac(
        "sha256", password.encode(), bytes.fromhex(salt_hex), 200_000)
    return hmac.compare_digest(dk.hex(), dk_hex)


def _secret() -> bytes:
    return os.environ.get("SECRET_KEY", "dev-only-change-me").encode()


def make_session(user_id: int) -> str:
    sig = hmac.new(_secret(), str(user_id).encode(),
                   hashlib.sha256).hexdigest()
    return f"{user_id}.{sig}"


def read_session(cookie_value: str | None) -> int | None:
    if not cookie_value or "." not in cookie_value:
        return None
    uid, sig = cookie_value.split(".", 1)
    expected = hmac.new(_secret(), uid.encode(),
                        hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return None
    try:
        return int(uid)
    except ValueError:
        return None
