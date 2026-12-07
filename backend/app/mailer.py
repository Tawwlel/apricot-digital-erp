"""Outgoing email, sent for this copy by the publisher's website (the app itself holds no mail password).

Two kinds: a 6-digit reset code to a user, and a summary report to the email this copy was registered with.
Needs the internet and a registered copy. Never raises: returns (ok, message).
"""
from __future__ import annotations

import json
import os
import urllib.parse

import httpx

from . import licensing, register


def mail_url() -> str:
    explicit = os.environ.get("SC_MAIL_URL", "").strip()
    if explicit:
        return explicit
    base = os.environ.get("SC_UPDATE_URL", "").strip()
    return urllib.parse.urljoin(base, "/api/app/mail") if base.lower().startswith("https://") else ""


def _send(kind: str, to: str, **fields) -> tuple[bool, str]:
    url = mail_url()
    st = register.status()
    if not url or not st.get("registered") or not st.get("email"):
        return False, "Email needs an internet connection and a registered copy of Apricot One."
    try:
        proof = json.loads(register._file().read_text(encoding="utf-8")).get("proof", "")
    except (OSError, ValueError):
        return False, "This copy is not registered yet."
    body = dict(kind=kind, to=to, email=st["email"], install_id=licensing.install_id(), proof=proof, **fields)
    try:
        r = httpx.post(url, json=body, timeout=20)
        d = r.json()
        if r.status_code == 200 and d.get("ok"):
            return True, "sent"
        if r.status_code == 429:
            return False, "Too many emails were requested. Please try again later."
        return False, "The email could not be sent right now."
    except Exception:
        return False, "Could not reach the internet. Check your connection and try again."


def send_code(to: str, code: str) -> tuple[bool, str]:
    return _send("code", to, code=code)


def send_report(subject: str, text: str) -> tuple[bool, str]:
    st = register.status()
    return _send("report", st.get("email") or "", subject=subject, text=text)
