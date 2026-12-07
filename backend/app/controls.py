"""Owner controls and status ping.

Every ~10 minutes (and at start) a registered copy of the app tells the publisher's portal a small status:
email, business name, version, number of user accounts and licence state. Nothing else: no invoices, customers,
products, balances or any other business data. The portal answers with this client's controls:
feature switches, an optional message, and a stop switch. The last answer is kept on disk, so the app keeps
working offline. If the portal cannot be reached, nothing changes (it never locks a client out because of a
network problem; expiry itself is enforced by the signed licence key, offline).
"""
from __future__ import annotations

import json
import os
import platform
import threading
import time
import urllib.parse
from pathlib import Path

import httpx

from . import keys, licensing, register
from .version import VERSION

FEATURES = ("profit", "pdf_editor", "pay_links", "ask", "templates", "import", "quick", "money", "stocktools", "inbox", "mail", "hr", "vault")
_lock = threading.Lock()
STATE: dict = dict(last_ping=None, ok=None)


def _file() -> Path:
    return licensing.data_dir() / "controls.json"


def ping_url() -> str:
    explicit = os.environ.get("SC_PING_URL", "").strip()
    if explicit:
        return explicit
    base = os.environ.get("SC_UPDATE_URL", "").strip()
    if not base.lower().startswith("https://"):
        return ""
    return urllib.parse.urljoin(base, "/api/app/ping")


def _reset(r) -> dict | None:
    """A one-time reset code the publisher emailed to this copy's registered address: only its hash and expiry."""
    if isinstance(r, dict) and isinstance(r.get("h"), str) and len(r["h"]) == 64:
        try:
            return dict(h=r["h"], exp=float(r.get("exp") or 0))
        except (TypeError, ValueError):
            return None
    return None


def _clean(c: dict | None) -> dict:
    c = c if isinstance(c, dict) else {}
    feats = c.get("features") if isinstance(c.get("features"), dict) else {}
    return dict(features={k: bool(feats.get(k, True)) for k in FEATURES},
                message=str(c.get("message") or "")[:300], suspended=bool(c.get("suspended")),
                suspended_message=str(c.get("suspended_message") or "")[:300],
                updates_paused=bool(c.get("updates_paused")), force_check=int(c.get("force_check") or 0),
                reset=_reset(c.get("reset")))


def current() -> dict:
    """The last controls the portal sent. Everything on when none has ever arrived."""
    try:
        return _clean(json.loads(_file().read_text(encoding="utf-8")).get("controls"))
    except (OSError, ValueError):
        return _clean(None)


def suspended_message() -> str | None:
    c = current()
    return (c["suspended_message"] or "This account has been paused. Please contact sales@apricotdigital.xyz.") if c["suspended"] else None


def _payload(store) -> dict | None:
    st = register.status()
    if not st.get("registered") or not st.get("email"):
        return None
    try:
        proof = json.loads(register._file().read_text(encoding="utf-8")).get("proof", "")
    except (OSError, ValueError):
        return None
    lic = licensing.status()
    biz = (store.select("businesses", None, limit=1) or [{}])[0]
    users = len([u for u in store.select("users", None) if u.get("active", True)])
    return dict(install_id=licensing.install_id(), email=st["email"], proof=proof, version=os.environ.get("SC_APP_VERSION") or VERSION,
                business=biz.get("business_name", ""), sector=biz.get("sector", ""), kind=biz.get("business_kind") or "", users=users, os=platform.system(),
                health=_health(store),
                lic=dict(state=lic.get("state"), plan=lic.get("plan"), expires=lic.get("expires"), client=lic.get("client")))


def _health(store) -> dict | None:
    try:
        from . import health
        return health.summary(store)
    except Exception:
        return None


def ping(store, url: str | None = None) -> dict:
    """One status ping. Never raises; on any problem the stored controls stay as they were."""
    url = url or ping_url()
    with _lock:
        STATE["last_ping"] = time.strftime("%Y-%m-%d %H:%M")
    if not url:
        return dict(STATE, ok=False)
    try:
        body = _payload(store)
        if not body:
            STATE["ok"] = False
            return dict(STATE)
        r = httpx.post(url, json=body, timeout=15)
        data = r.json()
        if r.status_code == 200 and data.get("ok"):
            before = current().get("force_check", 0)
            new = _clean(data.get("controls"))
            _file().write_text(json.dumps(dict(controls=new, at=time.time())), encoding="utf-8")
            STATE["ok"] = True
            try:   # send reports that were written offline, and bring back the publisher's replies
                from . import issues
                issues.sync_replies(store, data.get("reports"))
                issues.send_pending(store)
            except Exception:
                pass
            if new["force_check"] and new["force_check"] != before:   # the publisher asked this copy to look for an update now
                from . import updater
                updater.check_and_stage(force=True)
        else:
            STATE["ok"] = False
    except Exception:  # offline, server down, bad reply: keep what we have
        STATE["ok"] = False
    return dict(STATE)


def start_background(store_getter, every_minutes: float = 10) -> None:
    def loop():
        time.sleep(8)
        while True:
            try:
                ping(store_getter())
            except Exception:
                pass
            time.sleep(every_minutes * 60)
    threading.Thread(target=loop, daemon=True, name="status-ping").start()


# ---------------------------------------------------------------- the publisher's own PC
def is_admin_pc() -> bool:
    """True only on a computer that holds admin_pc.key: a signature, made with the publisher's private update key,
    over this installation's id. Lets the owner's own copy show an 'Admin portal' button. Nobody else has one."""
    import base64
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    try:
        sig = (licensing.data_dir() / "admin_pc.key").read_text(encoding="utf-8").strip()
        pub = Ed25519PublicKey.from_public_bytes(base64.b64decode(keys.UPDATE_PUBLIC_B64))
        pub.verify(base64.urlsafe_b64decode(sig + "=" * (-len(sig) % 4)), f"admin-pc|{licensing.install_id()}".encode())
        return True
    except (OSError, ValueError, InvalidSignature):
        return False


ADMIN_URL = "https://apricotdigital.xyz/admin"
