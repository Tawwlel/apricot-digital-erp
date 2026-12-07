"""One-click Google and Microsoft sign-in for the mailbox (OAuth 2.0 for installed apps, with PKCE).

The person signs in on Google's / Microsoft's own page in their normal browser, so Apricot One never sees their
password. What we keep is a refresh token (encrypted on this computer) that can be revoked from the Google or
Microsoft account page at any time.

The publisher registers the app once with each company and puts the public client ids in oauth_clients.json
(next to this file, so updates carry it) or in the SC_GOOGLE_CLIENT_ID / SC_MS_CLIENT_ID settings.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import threading
import time
from pathlib import Path
from urllib.parse import urlencode

SPECS: dict[str, dict] = {
    "google": dict(
        name="Google", provider="gmail", mail_provider="gmail",
        auth_url="https://accounts.google.com/o/oauth2/v2/auth", token_url="https://oauth2.googleapis.com/token",
        scope="https://mail.google.com/ openid email",
        extra=dict(access_type="offline", prompt="consent"),
        imap="imap.gmail.com", imap_port=993, smtp="smtp.gmail.com", smtp_port=465, smtp_security="ssl"),
    "microsoft": dict(
        name="Microsoft", provider="outlook", mail_provider="outlook",
        auth_url="https://login.microsoftonline.com/common/oauth2/v2.0/authorize", token_url="https://login.microsoftonline.com/common/oauth2/v2.0/token",
        scope="offline_access openid email profile https://outlook.office.com/IMAP.AccessAsUser.All https://outlook.office.com/SMTP.Send",
        extra=dict(prompt="select_account"),
        imap="outlook.office365.com", imap_port=993, smtp="smtp.office365.com", smtp_port=587, smtp_security="starttls"),
}

PENDING_SECONDS = 600
_pending: dict[str, dict] = {}
_tokens: dict[str, tuple[str, float]] = {}
_lock = threading.Lock()


def _clients() -> dict:
    """{google: {id, secret}, microsoft: {id}} from the shipped file, the data folder, or settings."""
    out: dict = {}
    for f in (Path(__file__).with_name("oauth_clients.json"), Path(os.environ.get("SC_DATA_DIR") or ".") / "oauth_clients.json"):
        try:
            out.update(json.loads(f.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass
    if os.environ.get("SC_GOOGLE_CLIENT_ID"):
        out["google"] = dict(id=os.environ["SC_GOOGLE_CLIENT_ID"], secret=os.environ.get("SC_GOOGLE_CLIENT_SECRET", ""))
    if os.environ.get("SC_MS_CLIENT_ID"):
        out["microsoft"] = dict(id=os.environ["SC_MS_CLIENT_ID"])
    return {k: v for k, v in out.items() if isinstance(v, dict) and v.get("id")}


def available() -> dict[str, bool]:
    c = _clients()
    return {k: k in c for k in SPECS}


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def start(kind: str, user: dict, redirect_uri: str, label: str = "") -> tuple[str, str]:
    """Returns (state, url the person must open)."""
    if kind not in SPECS or kind not in _clients():
        raise ValueError("One-click sign-in is not set up for this provider yet. Use an app password instead.")
    spec, client = SPECS[kind], _clients()[kind]
    verifier = _b64(secrets.token_bytes(48))
    state = secrets.token_urlsafe(32)
    now = time.time()
    with _lock:
        for k in [k for k, v in _pending.items() if now - v["created"] > PENDING_SECONDS]:
            _pending.pop(k, None)
        _pending[state] = dict(kind=kind, user_id=user["id"], business_id=user["business_id"], verifier=verifier, redirect=redirect_uri,
                               label=label, created=now, status="waiting", message="", account_id="")
    q = dict(client_id=client["id"], redirect_uri=redirect_uri, response_type="code", scope=spec["scope"], state=state,
             code_challenge=_b64(hashlib.sha256(verifier.encode()).digest()), code_challenge_method="S256", **spec["extra"])
    return state, f"{spec['auth_url']}?{urlencode(q)}"


def pending(state: str) -> dict | None:
    with _lock:
        p = _pending.get(state)
        return dict(p) if p else None


def set_result(state: str, status: str, message: str = "", account_id: str = "") -> None:
    with _lock:
        if state in _pending:
            _pending[state].update(status=status, message=message, account_id=account_id)


def take(state: str) -> dict | None:
    """One use only: a state can finish a sign-in once."""
    with _lock:
        p = _pending.get(state)
        if not p or p["status"] != "waiting" or time.time() - p["created"] > PENDING_SECONDS:
            return None
        p["status"] = "working"
        return dict(p)


def _post(url: str, data: dict) -> dict:
    import httpx
    r = httpx.post(url, data=data, timeout=15, headers={"accept": "application/json"})
    try:
        j = r.json()
    except ValueError:
        j = {}
    if r.status_code >= 400 or "error" in j:
        raise ValueError(j.get("error_description") or j.get("error") or f"sign-in service answered {r.status_code}")
    return j


def exchange(p: dict, code: str) -> dict:
    """Authorization code -> tokens and the person's email address."""
    spec, client = SPECS[p["kind"]], _clients()[p["kind"]]
    data = dict(grant_type="authorization_code", code=code, redirect_uri=p["redirect"], client_id=client["id"], code_verifier=p["verifier"])
    if client.get("secret"):
        data["client_secret"] = client["secret"]
    j = _post(spec["token_url"], data)
    if not j.get("refresh_token"):
        raise ValueError("The sign-in did not allow Apricot One to stay connected. Try again and accept every permission.")
    return dict(refresh=j["refresh_token"], access=j.get("access_token", ""), expires_in=int(j.get("expires_in", 3000)), email=_email_from(j.get("id_token", "")))


def _email_from(id_token: str) -> str:
    try:
        body = id_token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        return str(claims.get("email") or claims.get("preferred_username") or "").lower()
    except Exception:  # noqa: BLE001
        return ""


def access_token(acct: dict, store_getter=None) -> str:
    """A valid access token for an OAuth account, refreshed when needed. Saves a rotated refresh token."""
    from . import mailbox
    with _lock:
        hit = _tokens.get(acct["id"])
    if hit and hit[1] > time.time() + 60:
        return hit[0]
    kind = "google" if acct["auth"].endswith("google") else "microsoft"
    spec, client = SPECS[kind], _clients().get(kind)
    if not client:
        raise ValueError("One-click sign-in is not set up in this copy of Apricot One. Add the account again with an app password.")
    refresh = json.loads(mailbox.unlock(acct["secret"]))["refresh"]
    data = dict(grant_type="refresh_token", refresh_token=refresh, client_id=client["id"])
    if client.get("secret"):
        data["client_secret"] = client["secret"]
    try:
        j = _post(spec["token_url"], data)
    except ValueError as e:
        if "invalid_grant" in str(e) or "expired" in str(e).lower() or "revoked" in str(e).lower():
            raise ValueError(f"{spec['name']} sign-in has expired or was revoked. Remove this account and add it again.") from None
        raise
    new = j.get("refresh_token")
    if new and new != refresh and store_getter:
        try:
            store_getter().update("mail_accounts", acct["id"], dict(secret=mailbox.lock(json.dumps(dict(refresh=new)))))
        except Exception:  # noqa: BLE001
            pass
    with _lock:
        _tokens[acct["id"]] = (j["access_token"], time.time() + int(j.get("expires_in", 3000)))
    return j["access_token"]


def forget(acct_id: str) -> None:
    with _lock:
        _tokens.pop(acct_id, None)


def seed_token(acct_id: str, access: str, expires_in: int) -> None:
    with _lock:
        _tokens[acct_id] = (access, time.time() + expires_in)
