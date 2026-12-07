"""Offline subscription licence: a signed key issued by the publisher, checked on this computer.

No client data is sent anywhere. States: trial -> (key) active -> grace (7 days) -> readonly.
"""
from __future__ import annotations

import base64
import json
import os
from datetime import date, datetime, timedelta
from pathlib import Path

from . import keys

TRIAL_DAYS = 14
GRACE_DAYS = 7
PREFIX = "SC1"


def data_dir() -> Path:
    d = os.environ.get("SC_DATA_DIR")
    if not d:
        from . import config
        d = os.path.dirname(os.path.abspath(config.SQLITE_PATH)) or "."
    p = Path(d)
    p.mkdir(parents=True, exist_ok=True)
    return p


def _b64d(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def install_id() -> str:
    """A random id for this installation (created once). Keys can be tied to it so one key is not shared."""
    st = _load()
    if not st.get("install_id"):
        import uuid
        st["install_id"] = uuid.uuid4().hex[:12].upper()
        _save(st)
    return st["install_id"]


def request_code(business: str = "") -> str:
    """What the client sends you together with the payment screenshot."""
    body = base64.urlsafe_b64encode(json.dumps(dict(i=install_id(), b=business[:60])).encode()).decode().rstrip("=")
    return f"RQ1.{body}"


def parse_request(code: str) -> dict:
    try:
        prefix, body = code.strip().split(".")
        assert prefix == "RQ1"
        d = json.loads(_b64d(body))
        return dict(install=d["i"], business=d.get("b", ""))
    except Exception:
        raise ValueError("This is not a valid request code.") from None


def verify_key(key: str, install: str | None = None) -> dict:
    """Return the licence payload or raise ValueError."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    try:
        prefix, body, sig = key.strip().split(".")
        if prefix != PREFIX:
            raise ValueError
        pub = Ed25519PublicKey.from_public_bytes(base64.b64decode(keys.LICENSE_PUBLIC_B64))
        pub.verify(_b64d(sig), body.encode())
        payload = json.loads(_b64d(body))
        if "days" in payload:  # prepaid key: the period starts when it is first activated, not when it was issued
            int(payload["days"]); int(payload["id"]); datetime.strptime(payload["activate_by"], "%Y-%m-%d")
        else:
            datetime.strptime(payload["expires"], "%Y-%m-%d")
    except (ValueError, KeyError, InvalidSignature, json.JSONDecodeError):
        raise ValueError("This licence key is not valid. Check that you copied all of it.") from None
    if payload.get("install") and install is not None and payload["install"] != install:
        raise ValueError("This key was issued for a different installation. Send your own request code to get a key.")
    return payload


def _check_email_bound(payload: dict) -> None:
    """A key issued to an email address works only on a copy registered (and verified) with that same email."""
    want = (payload.get("email") or "").strip().lower()
    if not want:
        return
    from . import register  # lazy: register imports this module
    st = register.status()
    have = (st.get("email") or "").strip().lower() if st.get("registered") else ""
    if not have:
        raise ValueError(f"This key belongs to {want}. Register this copy with that email address first.")
    if have != want:
        raise ValueError(f"This key belongs to a different email address ({_mask(want)}). You registered with {_mask(have)}.")


def _mask(e: str) -> str:
    name, _, dom = e.partition("@")
    return (name[:2] + "***@" + dom) if dom else e


def _state_file() -> Path:
    return data_dir() / "license.json"


def _load() -> dict:
    try:
        return json.loads(_state_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save(st: dict) -> None:
    _state_file().write_text(json.dumps(st), encoding="utf-8")


def status(today: date | None = None) -> dict:
    st = _load()
    real = today or date.today()
    last = date.fromisoformat(st["last_seen"]) if st.get("last_seen") else real
    now = max(real, last)  # setting the clock back does not buy more time
    changed = False
    if not st.get("first_run"):
        st["first_run"], changed = now.isoformat(), True
    if st.get("last_seen") != now.isoformat():
        st["last_seen"], changed = now.isoformat(), True
    if changed:
        _save(st)

    payload = None
    if st.get("key"):
        try:
            payload = verify_key(st["key"], st.get("install_id"))
            _check_email_bound(payload)
        except ValueError:
            payload = None
    if payload:
        if "days" in payload:
            start = date.fromisoformat(st.get("key_start") or now.isoformat())
            payload = dict(payload, expires=(start + timedelta(days=int(payload["days"]))).isoformat())
        exp = date.fromisoformat(payload["expires"])
        if now <= exp:
            state, days, msg = "active", (exp - now).days, f"Subscription active until {exp:%d %b %Y}."
        elif now <= exp + timedelta(days=GRACE_DAYS):
            days = (exp + timedelta(days=GRACE_DAYS) - now).days
            state, msg = "grace", f"Subscription expired on {exp:%d %b %Y}. Renew within {days} day(s) or the app becomes read-only."
        else:
            state, days, msg = "readonly", 0, "Subscription expired. The app is read-only: you can view and export, not add new records. Enter a new licence key."
        return dict(state=state, days_left=days, client=payload.get("client"), expires=payload["expires"],
                    plan=payload.get("plan"), writable=state != "readonly", message=msg)
    end = date.fromisoformat(st["first_run"]) + timedelta(days=TRIAL_DAYS)
    if now <= end:
        d = (end - now).days
        return dict(state="trial", days_left=d, client=None, expires=end.isoformat(), plan="trial", writable=True,
                    message=f"Free trial: {d} day(s) left.")
    return dict(state="readonly", days_left=0, client=None, expires=end.isoformat(), plan="trial", writable=False,
                message="Free trial ended. The app is read-only. Enter your licence key to continue.")


def activate(key: str) -> dict:
    payload = verify_key(key, install_id())
    _check_email_bound(payload)
    st = _load()
    if "days" in payload:
        kid = str(payload["id"])
        used = st.get("used_keys", [])
        current = st.get("key", "").strip() == key.strip()
        if not current and kid in used:
            raise ValueError("This licence key has already been used on this computer.")
        if not current:
            if date.today() > date.fromisoformat(payload["activate_by"]):
                raise ValueError("This licence key was not activated in time. Ask us for a new one.")
            st["key_start"] = date.today().isoformat()
            st["used_keys"] = used + [kid]
    else:
        st.pop("key_start", None)
    st["key"] = key.strip()
    _save(st)
    return status()
