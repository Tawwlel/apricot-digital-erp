"""'Report an issue': a client writes to the publisher from inside the app.

The report is saved on this computer first, then sent to the publisher's portal. If the computer is offline it is sent
the next time the app reaches the internet, so nothing is lost. The publisher can reply; the reply and status come back
with the regular status ping and show in the app. Technical details (version, health findings, recent software errors)
are only attached when the sender leaves the box ticked. No invoices, customers or balances are ever attached.
"""
from __future__ import annotations

import json
import os
import platform
import urllib.parse

import httpx

from . import health, licensing, register
from .version import VERSION

CATEGORIES = ("bug", "numbers", "idea", "billing", "other")


def report_url() -> str:
    explicit = os.environ.get("SC_REPORT_URL", "").strip()
    if explicit:
        return explicit
    base = os.environ.get("SC_UPDATE_URL", "").strip()
    return urllib.parse.urljoin(base, "/api/app/report") if base.lower().startswith("https://") else ""


def _diag(store) -> dict:
    h = health.summary(store)
    errs = [str(e.get("message") or "")[:240] for e in sorted(store.select("app_errors", None), key=lambda e: str(e.get("created_at") or ""))[-5:]]
    return dict(version=os.environ.get("SC_APP_VERSION") or VERSION, os=platform.system(), health=h["status"], issues=h["issues"], errors=errs)


def send_one(store, row: dict) -> bool:
    """Send one saved report. True when the portal has it. Never raises."""
    url, st = report_url(), register.status()
    if not url or not st.get("registered") or not st.get("email"):
        return False
    try:
        proof = json.loads(register._file().read_text(encoding="utf-8")).get("proof", "")
        body = dict(email=st["email"], install_id=licensing.install_id(), proof=proof, local_id=row["id"].replace("-", "")[:32],
                    category=row["category"], subject=row["subject"], message=row["body"], by=row.get("user_name") or "", phone=row.get("phone") or "",
                    **(dict(diag=_diag(store)) if row.get("include_diag") else {}))
        r = httpx.post(url, json=body, timeout=20)
        ok = r.status_code == 200 and r.json().get("ok")
    except Exception:
        return False
    if ok:
        store.update("issue_reports", row["id"], dict(sent=True))
    return bool(ok)


def send_pending(store) -> int:
    n = 0
    for row in store.select("issue_reports", None):
        if not row.get("sent") and send_one(store, row):
            n += 1
    return n


def sync_replies(store, reports: list | None) -> None:
    """Statuses and replies the publisher set, matched back to the local copies."""
    if not isinstance(reports, list):
        return
    by_local = {r["id"].replace("-", "")[:32]: r for r in store.select("issue_reports", None)}
    for rep in reports:
        row = by_local.get(str(rep.get("id")))
        if row and (row.get("portal_status") != rep.get("status") or (row.get("reply") or "") != (rep.get("reply") or "")):
            store.update("issue_reports", row["id"], dict(portal_status=str(rep.get("status") or "new")[:10], reply=str(rep.get("reply") or "")[:1000]))
