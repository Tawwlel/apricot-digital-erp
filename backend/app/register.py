"""First-run registration: the customer gives an email, receives a 6-digit code, enters it.

The code is created, emailed and CHECKED by the provider's registration service (REGISTER_URL, a small
Cloudflare Worker, see /relay), never by this app, so it cannot be skipped by editing local files. When the
code is right, the service also emails the software owner: "<email> registered at <date time>".
Until registered, the desktop build refuses every /api call except health and registration.
"""
import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

from . import keys, licensing

EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[^@\s]{2,}$")
_attempts: list[float] = []


def _file() -> Path:
    root = os.environ.get("SC_DATA_DIR") or str(Path.home())
    return Path(root) / "registration.json"


def relay_url() -> str:
    return (os.environ.get("SC_REGISTER_URL") or "").strip().rstrip("/")


def required() -> bool:
    return os.environ.get("SC_REQUIRE_REGISTRATION") == "1"


def _proof_ok(d: dict) -> bool:
    """The service signed (email, this computer). A hand-edited or copied registration file fails here."""
    import base64
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    try:
        pub = Ed25519PublicKey.from_public_bytes(base64.b64decode(keys.REGISTER_PUBLIC_B64))
        pub.verify(base64.urlsafe_b64decode(d["proof"] + "=" * (-len(d["proof"]) % 4)),
                   f"reg1|{d['email']}|{d['install_id']}".encode())
        return True
    except (InvalidSignature, KeyError, ValueError, TypeError):
        return False


def status() -> dict:
    try:
        d = json.loads(_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    ok = bool(d.get("email") and d.get("install_id") == licensing.install_id() and _proof_ok(d))
    return dict(required=required(), registered=ok or not required(), email=d.get("email") if ok else None,
                registered_at=d.get("registered_at") if ok else None, configured=bool(relay_url()))


def _post(path: str, payload: dict) -> dict:
    """The only network call (tests replace it)."""
    try:
        r = httpx.post(relay_url() + path, json=payload, timeout=20)
    except httpx.HTTPError:
        raise ValueError("Could not reach the registration service. Check your internet connection and try again.") from None
    try:
        data = r.json()
    except ValueError:
        data = {}
    if r.status_code >= 400 or not data.get("ok"):
        raise ValueError(data.get("error") or "The registration service refused the request.")
    return data


def _check_email(email: str) -> str:
    email = (email or "").strip().lower()
    if not EMAIL_RE.match(email):
        raise ValueError("Please enter a valid email address.")
    return email


def start(email: str) -> dict:
    email = _check_email(email)
    if not relay_url():
        raise ValueError("Registration is not set up in this copy. Contact sales@apricotdigital.xyz.")
    now = time.time()
    _attempts[:] = [t for t in _attempts if now - t < 600]
    if len(_attempts) >= 5:
        raise ValueError("Too many attempts. Please wait a few minutes.")
    _attempts.append(now)
    _post("/start", dict(email=email, install_id=licensing.install_id()))
    return dict(sent=True, email=email)


def verify(email: str, code: str) -> dict:
    email = _check_email(email)
    code = re.sub(r"\D", "", code or "")
    if len(code) != 6:
        raise ValueError("The code has 6 digits.")
    now = time.time()
    _attempts[:] = [t for t in _attempts if now - t < 600]
    if len(_attempts) >= 12:
        raise ValueError("Too many attempts. Please wait a few minutes.")
    _attempts.append(now)
    res = _post("/verify", dict(email=email, code=code, install_id=licensing.install_id(),
                          app_version=os.environ.get("SC_APP_VERSION", "")))
    rec = dict(email=email, install_id=licensing.install_id(), registered_at=datetime.now(timezone.utc).isoformat(),
               proof=res.get("proof", ""))
    if not _proof_ok(rec):
        raise ValueError("The registration service gave an invalid confirmation. Please try again.")
    f = _file()
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(rec), encoding="utf-8")
    return status()
