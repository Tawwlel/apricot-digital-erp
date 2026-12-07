"""Password / PIN hashing and signed tokens (no external crypto services)."""
import base64
import hashlib
import hmac
import os
from datetime import datetime, timedelta, timezone

import jwt

from . import config

_ITERATIONS = 600_000  # OWASP 2023 guidance for PBKDF2-SHA256; older hashes still verify and are upgraded at next sign-in
_WEAK = {"password", "password1", "12345678", "123456789", "1234567890", "qwertyui", "qwerty123", "11111111", "00000000", "abcd1234", "iloveyou", "admin123", "letmein1", "welcome1"}


def weak_password(pw: str) -> str | None:
    """Returns a message if the password is too easy to guess."""
    p = pw.lower()
    if p in _WEAK or len(set(p)) < 4 or p.isdigit() and len(p) < 10:
        return "That password is too easy to guess. Use a longer mix of letters and numbers."
    return None


def needs_rehash(stored: str | None) -> bool:
    try:
        return int((stored or "").split("$")[1]) < _ITERATIONS
    except (IndexError, ValueError):
        return False


def hash_secret(secret: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", secret.encode(), salt, _ITERATIONS)
    return "pbkdf2${}${}${}".format(_ITERATIONS, base64.b64encode(salt).decode(), base64.b64encode(digest).decode())


def verify_secret(secret: str, stored: str | None) -> bool:
    if not stored:
        return False
    try:
        _, iters, salt_b64, digest_b64 = stored.split("$")
        digest = hashlib.pbkdf2_hmac("sha256", secret.encode(), base64.b64decode(salt_b64), int(iters))
        return hmac.compare_digest(digest, base64.b64decode(digest_b64))
    except (ValueError, TypeError):
        return False


def make_token(user: dict, kind: str = "access", ttl_seconds: float | None = None) -> str:
    ttl = timedelta(hours=config.ACCESS_TOKEN_HOURS) if kind == "access" else timedelta(minutes=config.VAULT_TOKEN_MINUTES)
    if ttl_seconds is not None:
        ttl = timedelta(seconds=ttl_seconds)
    payload = {
        "sub": user["id"],
        "bid": user["business_id"],
        "kind": kind,
        "exp": datetime.now(timezone.utc) + ttl,
    }
    return jwt.encode(payload, config.JWT_SECRET, algorithm="HS256")


def read_token(token: str, kind: str = "access") -> dict | None:
    try:
        payload = jwt.decode(token, config.JWT_SECRET, algorithms=["HS256"])
    except jwt.PyJWTError:
        return None
    return payload if payload.get("kind") == kind else None
