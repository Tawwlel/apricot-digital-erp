"""FastAPI server. Run:  uvicorn app.main:app --reload --port 8000"""
from __future__ import annotations

import json
import secrets
import os
import re
from pathlib import Path
import threading
import time
from urllib.parse import urlparse
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

from . import apricot, agents, coach, audits, commerce, config, hr, inbox, insights, mailbox, browser, mailoauth, money, policy, presence, security, services, stock
from .seed import load_demo_data
from .store import get_store, store_mode

from . import backup, bots, controls, issues, licensing, mailer, register, updater  # noqa: E402
from .version import VERSION  # noqa: E402

_DESKTOP = os.environ.get("SC_BACKGROUND") == "1"
_write_lock = threading.Lock()
_SLOW_OK = ("/api/update", "/api/register", "/api/backup")  # network / disk jobs must not block the shop's writes


def _serialize_writes(request: Request):
    """One write at a time: stock and ledger updates are read-modify-write, so two staff pressing Save together
    (or a bot running beside a sale) could otherwise lose an update."""
    if request.method in ("GET", "HEAD", "OPTIONS") or request.url.path.startswith(_SLOW_OK):
        yield
        return
    with _write_lock:
        yield


app = FastAPI(dependencies=[Depends(_serialize_writes)], title="Apricot One API", version=VERSION,
              docs_url=None if _DESKTOP else "/docs", redoc_url=None, openapi_url=None if _DESKTOP else "/openapi.json")
app.add_middleware(CORSMiddleware, allow_origins=config.CORS_ORIGINS, allow_methods=["*"], allow_headers=["*"])
bearer = HTTPBearer(auto_error=False)

ROLES = Literal["co_ceo", "finance_manager", "warehouse_manager", "sales_staff", "hr_manager"]


# =============================================================== helpers / auth
_failures: dict[str, list[float]] = defaultdict(list)


def _throttle(key: str, limit: int = 5, window: int = 300) -> None:
    """Stop password / PIN guessing: 5 failures per 5 minutes."""
    now = time.time()
    _failures[key] = [t for t in _failures[key] if now - t < window]
    if len(_failures[key]) >= limit:
        raise HTTPException(429, "Too many attempts. Try again in a few minutes.")


def _fail(key: str) -> None:
    _failures[key].append(time.time())


def any_user(creds: HTTPAuthorizationCredentials | None = Depends(bearer)) -> dict:
    """Any signed-in, active account (staff or customer)."""
    payload = security.read_token(creds.credentials) if creds else None
    user = get_store().get("users", payload["sub"]) if payload else None
    if not user or user.get("active") is False:
        raise HTTPException(401, "Please sign in again.")
    return user


def current_user(user: dict = Depends(any_user)) -> dict:
    """Staff only. Customer accounts can only use the /api/portal screens."""
    if user["role"] == "customer":
        raise HTTPException(403, "Customer accounts can only use the customer portal.")
    return user


def require(*roles: str):
    def dep(user: dict = Depends(current_user)) -> dict:
        if user["role"] != "co_ceo" and user["role"] not in roles:
            raise HTTPException(403, "Your role cannot do this.")
        return user
    return dep


def vault_user(user: dict = Depends(current_user), x_vault_token: str | None = Header(default=None)) -> dict:
    """CEO vault: needs the right role flag AND a fresh PIN unlock token."""
    if not user["can_view_ceo_vault"]:
        raise HTTPException(403, "This area is only for Co-CEOs.")
    payload = security.read_token(x_vault_token or "", "vault")
    if not payload or payload["sub"] != user["id"]:
        raise HTTPException(423, "Enter your 2FA PIN to unlock the vault.")
    return user


def public_user(u: dict) -> dict:
    return {k: v for k, v in u.items() if k not in ("password_hash", "pin_hash")}


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):
    """Every crash is recorded so the Software Error Monitor can group and report it."""
    try:
        auth = request.headers.get("authorization", "")
        payload = security.read_token(auth.removeprefix("Bearer ").strip()) if auth else None
        get_store().insert("app_errors", dict(
            business_id=payload["bid"] if payload else None, source="backend",
            message=f"{type(exc).__name__}: {exc}"[:500], context=f"{request.method} {request.url.path}"))
    except Exception:  # noqa: BLE001
        pass
    return JSONResponse({"detail": "Something went wrong on our side. It has been logged."}, status_code=500)


@app.exception_handler(policy.PolicyViolation)
async def policy_violation(_: Request, exc: policy.PolicyViolation):
    return JSONResponse({"detail": str(exc)}, status_code=409)


@app.exception_handler(services.BusinessError)
async def business_error(_: Request, exc: services.BusinessError):
    return JSONResponse({"detail": str(exc)}, status_code=400)


# ===================================================================== models
class OnboardingIn(BaseModel):
    business_name: str = Field(min_length=2)
    business_role: Literal["manufacturer", "supplier", "customer", "service"]
    sector: Literal["trading", "manufacturing", "service", "lpg"] = "trading"
    business_kind: str | None = Field(default=None, max_length=60)   # e.g. "Pharmacy", or whatever the owner typed under Other
    size_mode: Literal["small", "medium", "large"] = "small"
    founders_count: int = Field(default=1, ge=1, le=20)
    owner_name: str = Field(min_length=2)
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    password: str = Field(min_length=8)
    pin: str = Field(pattern=r"^\d{4,8}$")
    mode: Literal["demo", "fresh"] = "fresh"
    currency: str = "PKR"


class LoginIn(BaseModel):
    email: str
    password: str


class PinIn(BaseModel):
    pin: str


class PinLoginIn(BaseModel):
    email: str
    pin: str


class ForgotIn(BaseModel):
    email: str


class ResetIn(BaseModel):
    email: str
    code: str = Field(pattern=r"^\d{6}$")
    password: str = Field(min_length=8)
    pin: str | None = Field(default=None, pattern=r"^\d{4,8}$")


class UserIn(BaseModel):
    full_name: str = Field(min_length=2)
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    password: str = Field(min_length=8)
    role: ROLES
    job_title: str | None = Field(default=None, max_length=60)   # e.g. Accountant, Cashier, or typed by the owner
    pin: str | None = Field(default=None, pattern=r"^\d{4,8}$")


class ProductIn(BaseModel):
    product_type: Literal["raw_material", "finished_good", "service"]
    name: str = Field(min_length=1)
    brand_company: str | None = None
    unit: str = "units"
    opening_stock: float = Field(default=0, ge=0)
    moq_threshold: float = Field(default=10, ge=0)
    cost_price: float = Field(default=0, ge=0)
    sale_price: float = Field(default=0, ge=0)
    tax_rate: float | None = Field(default=None, ge=0, le=100)   # None = business default
    warehouse_rack: str = "Rack-A1"
    barcode: str | None = Field(default=None, max_length=60)
    lead_days: int = Field(default=7, ge=0, le=365)
    conversion_cost: float = Field(default=0, ge=0)


class BusinessPatch(BaseModel):
    whatsapp: str | None = Field(default=None, max_length=30)
    business_name: str | None = Field(default=None, min_length=2)
    ntn: str | None = Field(default=None, max_length=25)
    strn: str | None = Field(default=None, max_length=25)
    address: str | None = Field(default=None, max_length=250)
    phone: str | None = Field(default=None, max_length=40)
    sales_tax_enabled: bool | None = None
    default_tax_rate: float | None = Field(default=None, ge=0, le=100)
    uses_bom: bool | None = None
    fbr_pos_id: str | None = Field(default=None, max_length=40)
    block_overdue_days: int | None = Field(default=None, ge=0, le=365)
    sector: Literal["trading", "manufacturing", "service", "lpg"] | None = None
    business_kind: str | None = Field(default=None, max_length=60)
    lpg_basis: Literal["filled", "net"] | None = None   # LPG: bill gas filled (gross - empty) or gross - weight back
    ui_mode: Literal["simple", "full"] | None = None
    logo: str | None = Field(default=None, max_length=300_000)   # small data-URL, shown on invoices
    bank_details: str | None = Field(default=None, max_length=400)
    invoice_footer: str | None = Field(default=None, max_length=300)
    invoice_style: str | None = Field(default=None, max_length=4500)   # JSON: colours, font, layout of the printed invoice
    pay_link: str | None = Field(default=None, max_length=300)   # online payment link template, e.g. https://paypal.me/you/{amount}
    setup_hidden: bool | None = None


class PartyPatch(BaseModel):
    ntn: str | None = Field(default=None, max_length=25)
    strn: str | None = Field(default=None, max_length=25)
    address: str | None = Field(default=None, max_length=200)
    location: str | None = None
    credit_days: int | None = Field(default=None, ge=0, le=365)
    credit_limit: float | None = Field(default=None, ge=0)


class ProductPatch(BaseModel):
    name: str | None = None
    brand_company: str | None = None
    unit: str | None = None
    moq_threshold: float | None = Field(default=None, ge=0)
    sale_price: float | None = Field(default=None, ge=0)
    cost_price: float | None = Field(default=None, ge=0)
    barcode: str | None = Field(default=None, max_length=60)
    tax_rate: float | None = Field(default=None, ge=-1, le=100)   # -1 = go back to the business default
    warehouse_rack: str | None = None
    lead_days: int | None = Field(default=None, ge=0, le=365)
    conversion_cost: float | None = Field(default=None, ge=0)
    archived: bool | None = None           # True = remove from the lists (past invoices keep their lines)


class LineIn(BaseModel):
    product_id: str = ""                   # empty when the line is typed in by hand (see `name`)
    name: str = ""                         # a typed-in item or service charge, not taken from the product list
    quantity: float
    unit_price: float
    expiry_date: str | None = None         # purchases of perishable goods
    kg_gross: float | None = Field(default=None, ge=0)   # LPG: weight of the filled cylinder going out
    kg_tare: float | None = Field(default=None, ge=0)    # LPG: weight of the empty cylinder
    kg_back: float | None = Field(default=None, ge=0)    # LPG: weight of the cylinder when it came back
    cyl_out: float | None = Field(default=None, ge=0)    # LPG: number of cylinders delivered
    cyl_back: float | None = Field(default=None, ge=0)   # LPG: number of empties returned
    cyl_size: float | None = Field(default=None, ge=0)   # LPG: cylinder size in kg (6, 11.8, 15, 45.4 ...)


class DealIn(BaseModel):
    order_type: Literal["sale_invoice", "purchase_order", "rfq_quote"]
    partner_name: str
    partner_location: str | None = None
    items: list[LineIn]
    logistics_type: Literal["in_house", "outsourced", "none"] = "none"
    logistics_cost: float = 0
    total_weight: float = 0
    payment_method: Literal["cash", "bank_transfer", "cheque", "credit"] = "cash"
    amount_paid: float | None = None
    due_days: int | None = None
    eta_date: str | None = None
    payment_link: bool = False             # show the business's online payment link on this invoice
    apply_tax: bool | None = None          # False = skip sales tax (e.g. unregistered supplier)
    warehouse_id: str | None = None        # which warehouse the goods leave from (sales) or arrive in (purchases)
    override_credit: bool = False          # Co-CEO only: sell even though the customer is over their credit limit
    receive_later: bool = False            # purchase orders: stock is added when the goods arrive (Receive goods)
    partner_ntn: str | None = Field(default=None, max_length=25)
    partner_strn: str | None = Field(default=None, max_length=25)
    partner_address: str | None = Field(default=None, max_length=200)


class PaymentIn(BaseModel):
    amount: float
    method: Literal["cash", "bank_transfer", "cheque"] = "cash"
    note: str = ""


class NoteIn(BaseModel):
    order_id: str
    note_type: Literal["credit_note", "return_note"]


class NotePatch(BaseModel):
    reason: str | None = Field(default=None, max_length=300)
    body: str | None = Field(default=None, max_length=3000)
    restock: bool | None = None
    quantities: dict[str, float] | None = None  # order line id -> quantity


class FbrIn(BaseModel):
    fbr_invoice_number: str = Field(max_length=60)


class BomLineIn(BaseModel):
    raw_product_id: str
    qty_per_unit: float = Field(gt=0)
    allowance_pct: float = Field(default=2, ge=0, le=50)


class BomIn(BaseModel):
    lines: list[BomLineIn] = Field(max_length=50)


class ProductionIn(BaseModel):
    finished_product_id: str
    quantity: float = Field(gt=0)
    actual_used: dict[str, float] | None = None  # raw_product_id -> real quantity used


class AdjustIn(BaseModel):
    product_id: str
    kind: Literal["wastage", "production_use", "production_output", "adjustment"]
    quantity: float
    note: str = ""
    batch_serial_number: str | None = None


class ExpenseIn(BaseModel):
    category: str = Field(min_length=2)
    amount: float = Field(gt=0)
    units_consumed: float = Field(default=0, ge=0)
    billing_month: str = Field(pattern=r"^\d{4}-\d{2}(-\d{2})?$")


class PolicyIn(BaseModel):
    agents_enabled: bool | None = None
    llm_mode: Literal["off", "local_only", "allow_cloud"] | None = None
    redact_names: bool | None = None
    max_llm_calls_per_day: int | None = Field(default=None, ge=0, le=5000)


class ErrorIn(BaseModel):
    source: Literal["frontend", "backend", "agent"] = "frontend"
    message: str
    stack: str | None = None
    context: str | None = None


# ------------------------------------------------ security layer (runs on every request)
_MAX_BODY = 30 * 1024 * 1024
_REG_OK = ("/api/health", "/api/register/")
_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1", "testserver"}


@app.middleware("http")
async def security_layer(request: Request, call_next):
    path = request.url.path
    if _DESKTOP:  # the desktop app only ever talks to itself
        if (request.url.hostname or "") not in _LOCAL_HOSTS:  # blocks DNS-rebinding tricks from web pages
            return JSONResponse(status_code=403, content=dict(detail="Not allowed."))
        origin = request.headers.get("origin")
        if origin and request.method not in ("GET", "HEAD", "OPTIONS") and (urlparse(origin).hostname or "") not in _LOCAL_HOSTS:
            return JSONResponse(status_code=403, content=dict(detail="Not allowed."))  # cross-site request
    try:
        if int(request.headers.get("content-length") or 0) > _MAX_BODY:
            return JSONResponse(status_code=413, content=dict(detail="That upload is too large (30 MB maximum)."))
    except ValueError:
        return JSONResponse(status_code=400, content=dict(detail="Bad request."))
    if path.startswith("/api/") and register.required() and not any(path.startswith(p) for p in _REG_OK) \
            and request.method != "OPTIONS" and not register.status()["registered"]:
        return JSONResponse(status_code=403, content=dict(detail="Please register this copy first.", code="registration_required"))
    resp = await call_next(request)
    h = resp.headers
    h["X-Content-Type-Options"] = "nosniff"
    h["X-Frame-Options"] = "DENY"
    h["Referrer-Policy"] = "no-referrer"
    h["Permissions-Policy"] = "geolocation=(), microphone=(), payment=()"
    if path.startswith("/api/"):
        h["Cache-Control"] = "no-store"
    elif _DESKTOP:
        if not path.startswith("/assets/"):
            h["Cache-Control"] = "no-cache"
        h["Content-Security-Policy"] = ("default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
                                       "script-src 'self'; connect-src 'self'; frame-src 'self' blob:; worker-src 'self' blob:; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
    return resp


class RegStartIn(BaseModel):
    email: str = Field(max_length=254)


class RegVerifyIn(BaseModel):
    email: str = Field(max_length=254)
    code: str = Field(max_length=12)


@app.get("/api/register/status")
def register_status():
    return register.status()


@app.post("/api/register/start")
def register_start(body: RegStartIn):
    try:
        return register.start(body.email)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None


@app.post("/api/register/verify")
def register_verify(body: RegVerifyIn):
    try:
        return register.verify(body.email, body.code)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None


# ------------------------------------------------ subscription (read-only when expired)
_WRITE_OK = ("/api/issues", "/api/auth/login", "/api/auth/logout", "/api/presence/ping", "/api/coach/log", "/api/browser/open", "/api/auth/pin", "/api/auth/forgot", "/api/auth/reset", "/api/auth/demo", "/api/license", "/api/vault/unlock", "/api/errors", "/api/backup", "/api/transfer/export", "/api/mail/refresh", "/api/mail/flag")


@app.middleware("http")
async def enforce_subscription(request: Request, call_next):
    if request.method not in ("GET", "HEAD", "OPTIONS") and request.url.path.startswith("/api/") \
            and request.url.path not in _WRITE_OK:
        st = licensing.status()
        if not st["writable"]:
            return JSONResponse(status_code=402, content=dict(detail=st["message"]))
        paused = controls.suspended_message()   # the publisher paused this account from the admin portal
        if paused:
            return JSONResponse(status_code=402, content=dict(detail=paused))
    return await call_next(request)


@app.on_event("startup")
def _background_jobs():
    if os.environ.get("SC_BACKGROUND") == "1":  # set by the desktop launcher only
        try:  # one time: every existing business moves to Full mode so nobody is missing features
            mark = licensing.data_dir() / "full_mode_for_all.txt"
            if not mark.exists():
                st0 = get_store()
                for b in st0.select("businesses", None):
                    if b.get("ui_mode") != "full":
                        st0.update("businesses", b["id"], dict(ui_mode="full"))
                mark.write_text("done", encoding="utf-8")
        except Exception:
            pass
        try:  # the desktop window cancels file downloads unless this is on (older launchers never turned it on)
            import webview
            webview.settings["ALLOW_DOWNLOADS"] = True
        except Exception:
            pass
        updater.start_background()
        controls.start_background(get_store)
        bots.start_background(get_store)
        audits.start_background(get_store)
        inbox.start_background(get_store)
        mailbox.set_store_getter(get_store)
        mailbox.start_background(get_store)
        _start_recurring()
        _start_watchers()
        st = get_store()
        if hasattr(st, "path"):
            backup.start_daily(st.path)


class LicenseIn(BaseModel):
    key: str = Field(min_length=20, max_length=2000)


@app.get("/api/system")
def system_info(user: dict = Depends(current_user)):
    st = get_store()
    return dict(version=VERSION, license=licensing.status(), update=dict(updater.STATE, configured=bool(updater.update_url())),
                backup=dict(latest=backup.latest(), folder=str(backup.backup_dir()) if hasattr(st, "path") else None),
                controls=controls.current(), admin_pc=controls.is_admin_pc(), install_id=licensing.install_id())


@app.post("/api/admin-portal/open")
def open_admin_portal(user: dict = Depends(require("co_ceo"))):
    """Only on the publisher's own computer (it holds admin_pc.key): open the admin portal in the browser."""
    if not controls.is_admin_pc():
        raise HTTPException(403, "Not available.")
    import webbrowser
    webbrowser.open(controls.ADMIN_URL)
    return dict(ok=True)


@app.get("/api/payment-info")
def payment_info(user: dict = Depends(current_user)):
    """Payment instructions (from payment.json, updatable) plus this installation's request code."""
    import json as _json
    f = Path(__file__).with_name("payment.json")
    try:
        info = _json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        info = {}
    biz = get_store().get("businesses", user["business_id"]) if hasattr(get_store(), "get") else None
    name = (biz or {}).get("name", "") if isinstance(biz, dict) else ""
    return dict(info, request_code=licensing.request_code(name), install_id=licensing.install_id())


@app.post("/api/license")
def set_license(body: LicenseIn, user: dict = Depends(require())):
    try:
        res = licensing.activate(body.key)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    services.trail(get_store(), user, "license", "business", user["business_id"], f"activated for {res.get('client')} until {res['expires']}")
    return res


def _transfer_pin(caller: dict, pin: str, what: str) -> None:
    key = f"transfer:{caller['id']}"; _throttle(key)
    if not caller.get("pin_hash") or not security.verify_secret(pin, caller["pin_hash"]):
        _fail(key); raise HTTPException(401, f"Wrong PIN. Nothing was {what}.")


@app.post("/api/transfer/export")
def transfer_export(body: PinIn, user: dict = Depends(require("co_ceo"))):
    """One file with all of this business's data, to open on another computer. Needs the Co-CEO's PIN."""
    import io
    import sqlite3
    import tempfile
    import zipfile
    from fastapi.responses import Response
    _transfer_pin(user, body.pin, "exported")
    st = get_store()
    if not hasattr(st, "path"):
        raise HTTPException(400, "This copy keeps its data online, so there is nothing to move.")
    biz = st.get("businesses", user["business_id"]) or {}
    with tempfile.TemporaryDirectory() as td:
        dest = Path(td) / "data.db"
        src = sqlite3.connect(st.path); out = sqlite3.connect(str(dest))
        try:
            with out:
                src.backup(out)
            with out:   # personal mailboxes never travel in a transfer file: their passwords stay on the computer that holds them
                for t in ("mail_messages", "mail_accounts"):
                    out.execute(f"DELETE FROM {t}")
        finally:
            out.close(); src.close()
        manifest = dict(app="Apricot One", version=os.environ.get("SC_APP_VERSION", ""), business=biz.get("business_name", ""),
                        exported_at=datetime.now().isoformat(timespec="seconds"), users=len(st.select("users", {"business_id": user["business_id"]})))
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(dest, "data.db"); z.writestr("manifest.json", json.dumps(manifest))
    services.trail(st, user, "export", "transfer", user["business_id"], "made a transfer file")
    name = re.sub(r"[^A-Za-z0-9]+", "-", biz.get("business_name") or "business").strip("-")[:40] or "business"
    return Response(buf.getvalue(), media_type="application/octet-stream",
                    headers={"Content-Disposition": f'attachment; filename="ApricotOne-{name}-{date.today():%Y%m%d}.apricot"'})


@app.post("/api/transfer/import")
async def transfer_import(request: Request, user: dict = Depends(require("co_ceo"))):
    """Replace this computer's data with a transfer file from another computer. A backup of what is here is made first."""
    import io
    import sqlite3
    import tempfile
    import zipfile
    _transfer_pin(user, request.headers.get("x-pin", ""), "replaced")
    raw = await request.body()
    st = get_store()
    if not hasattr(st, "path"):
        raise HTTPException(400, "This copy keeps its data online, so a file cannot replace it.")
    try:
        z = zipfile.ZipFile(io.BytesIO(raw))
        db_bytes = z.read("data.db"); manifest = json.loads(z.read("manifest.json").decode("utf-8"))
    except Exception:
        raise HTTPException(400, "That is not an Apricot One transfer file. Choose the .apricot file made by Transfer data.")
    with tempfile.TemporaryDirectory() as td:
        f = Path(td) / "incoming.db"; f.write_bytes(db_bytes)
        try:
            c = sqlite3.connect(str(f))
            ok = c.execute("PRAGMA integrity_check").fetchone()[0] == "ok" and c.execute("SELECT COUNT(*) FROM users").fetchone()[0] > 0 \
                and c.execute("SELECT COUNT(*) FROM businesses").fetchone()[0] > 0
            c.close()
        except Exception:
            ok = False
        if not ok:
            raise HTTPException(400, "That file is damaged or empty, so nothing was changed.")
        saved = backup.backup_now(st.path)      # what is here now stays recoverable
        st.restore_from(str(f))
    _resets.clear()
    try:
        (_last_file()).unlink(missing_ok=True)
    except Exception:
        pass
    return dict(ok=True, business=manifest.get("business", ""), users=manifest.get("users", 0), kept_backup=Path(saved).name)


@app.post("/api/backup")
def backup_now(user: dict = Depends(require())):
    st = get_store()
    if not hasattr(st, "path"):
        raise HTTPException(400, "Backups here only apply to the local database.")
    return dict(file=backup.backup_now(st.path))


@app.post("/api/update/check")
def check_update(user: dict = Depends(require())):
    return updater.check_and_stage()


# ====================================================================== system
@app.get("/api/health")
def health():
    return dict(status="ok", storage=store_mode(), llm_model=config.CREW_LLM_MODEL or None,
                agents_mode="llm+rules" if agents.llm_enabled() else "rules-only", version=VERSION)


# ================================================================ auth/onboarding
def _last_file():
    return licensing.data_dir() / "last_login.json"


def _remember(user: dict) -> None:
    """Remember who signed in on this computer (name and email only), so next time they only enter their PIN."""
    if user["email"].endswith("@apricot.demo"):
        return
    try:
        _last_file().write_text(json.dumps(dict(email=user["email"], name=user.get("full_name", ""))), encoding="utf-8")
    except OSError:
        pass


def _login_payload(user: dict) -> dict:
    biz = get_store().get("businesses", user["business_id"])
    if user.get("email") == DEMO_EMAIL:      # however the demo is entered, it ends 15 minutes after the first demo of the day
        left = _demo_left()
        if left <= 0:
            raise HTTPException(403, "The 15-minute demo has ended for today. Sign up to keep going, or come back tomorrow.")
        return dict(token=security.make_token(user, ttl_seconds=left), user=public_user(user), business=biz, demo_seconds=int(left))
    if user.get("role") != "customer":
        _remember(user)
        try:
            presence.sign_in(get_store(), user)
        except Exception:  # noqa: BLE001  (a log problem must never stop someone signing in)
            pass
    return dict(token=security.make_token(user), user=public_user(user), business=biz)


@app.post("/api/onboarding")
def onboarding(body: OnboardingIn):
    store = get_store()
    if store.select("users", {"email": body.email.lower()}):
        raise HTTPException(409, "That email is already registered.")
    if (weak := security.weak_password(body.password)):
        raise HTTPException(400, weak)
    biz = store.insert("businesses", dict(
        business_name=body.business_name, business_role=body.business_role, size_mode=body.size_mode,
        founders_count=body.founders_count, currency=body.currency, is_trial_mode=body.mode == "demo",
        sector=body.sector, ui_mode="full",   # every business sees every feature; Simple mode is an option they can choose
        uses_bom=body.sector == "manufacturing", lpg_basis="filled", business_kind=(body.business_kind or "").strip() or None))
    ceo = store.insert("users", dict(
        business_id=biz["id"], full_name=body.owner_name, email=body.email.lower(), role="co_ceo",
        password_hash=security.hash_secret(body.password), pin_hash=security.hash_secret(body.pin),
        can_view_ceo_vault=True))
    services.trail(store, ceo, "create", "business", biz["id"], body.business_name)
    result = _login_payload(ceo)
    if body.mode == "demo":
        result["demo"] = load_demo_data(store, biz["id"], ceo)
    return result


@app.post("/api/auth/login")
def login(body: LoginIn):
    key = f"login:{body.email.lower()}"
    _throttle(key)
    users = get_store().select("users", {"email": body.email.lower()})
    if not users or not security.verify_secret(body.password, users[0]["password_hash"]):
        _fail(key)
        raise HTTPException(401, "Wrong email or password.")
    if users[0].get("active") is False:
        raise HTTPException(403, "This account has been switched off. Ask your Co-CEO.")
    if security.needs_rehash(users[0]["password_hash"]):  # upgrade old hashes silently now that we know the password
        users[0] = get_store().update("users", users[0]["id"], dict(password_hash=security.hash_secret(body.password)))
    return _login_payload(users[0])


@app.get("/api/auth/last")
def last_login():
    """Who last signed in on this computer, if they have a PIN. Lets the app ask for just the PIN."""
    try:
        d = json.loads(_last_file().read_text(encoding="utf-8"))
        u = (get_store().select("users", {"email": (d.get("email") or "").lower()}) or [None])[0]
    except (OSError, ValueError):
        return dict(known=False)
    if not u or u.get("active") is False or not u.get("pin_hash") or u.get("role") == "customer":
        return dict(known=False)
    return dict(known=True, email=u["email"], name=u.get("full_name", ""))


@app.post("/api/auth/pin")
def login_with_pin(body: PinLoginIn):
    key = f"pinlogin:{body.email.lower()}"
    _throttle(key)
    users = get_store().select("users", {"email": body.email.lower()})
    u = users[0] if users else None
    if not u or not u.get("pin_hash") or u.get("role") == "customer" or not security.verify_secret(body.pin, u["pin_hash"]):
        _fail(key)
        raise HTTPException(401, "Wrong PIN.")
    if u.get("active") is False:
        raise HTTPException(403, "This account has been switched off. Ask your Co-CEO.")
    return _login_payload(u)


@app.post("/api/auth/logout")
def logout_now(user: dict = Depends(any_user)):
    if user.get("role") != "customer" and user.get("email") != DEMO_EMAIL:
        presence.sign_out(get_store(), user)
    return dict(ok=True)


@app.post("/api/presence/ping")
def presence_ping(user: dict = Depends(any_user)):
    if user.get("role") != "customer" and user.get("email") != DEMO_EMAIL:
        presence.ping(get_store(), user)
    return dict(ok=True)


class FontIn(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    data: str = Field(max_length=900_000)


@app.get("/api/invoice/fonts")
def invoice_fonts(user: dict = Depends(current_user)):
    return [dict(id=f["id"], name=f["name"]) for f in get_store().select("invoice_fonts", {"business_id": user["business_id"]})]


@app.get("/api/invoice/fonts/{fid}")
def invoice_font(fid: str, user: dict = Depends(current_user)):
    f = get_store().get("invoice_fonts", fid)
    if not f or f["business_id"] != user["business_id"]:
        raise HTTPException(404, "Font not found.")
    return dict(id=f["id"], name=f["name"], data=f["data"])


@app.post("/api/invoice/fonts")
def invoice_font_add(body: FontIn, user: dict = Depends(require("sales_staff", "finance_manager"))):
    import base64 as _b64
    st = get_store()
    try:
        raw = _b64.b64decode(body.data, validate=True)
    except Exception:
        raise HTTPException(400, "That is not a valid font file.")
    if len(raw) > 600_000:
        raise HTTPException(400, "That font file is too big (600 KB maximum).")
    if raw[:4] not in (b"\x00\x01\x00\x00", b"true"):
        raise HTTPException(400, "Only TrueType (.ttf) fonts can be added. Convert .otf or .woff files to .ttf first.")
    if len(st.select("invoice_fonts", {"business_id": user["business_id"]})) >= 5:
        raise HTTPException(400, "You can keep up to 5 uploaded fonts. Remove one first.")
    row = st.insert("invoice_fonts", dict(business_id=user["business_id"], name=re.sub(r"[^\w .-]", "", body.name).strip()[:40] or "My font", data=body.data))
    return dict(id=row["id"], name=row["name"])


@app.delete("/api/invoice/fonts/{fid}")
def invoice_font_remove(fid: str, user: dict = Depends(require("sales_staff", "finance_manager"))):
    st = get_store(); f = st.get("invoice_fonts", fid)
    if not f or f["business_id"] != user["business_id"]:
        raise HTTPException(404, "Font not found.")
    st.delete("invoice_fonts", fid)
    return dict(ok=True)


class BrowserOpenIn(BaseModel):
    url: str = Field(max_length=2000)
    where: Literal["here", "window"] = "here"


class BookmarkIn(BaseModel):
    url: str = Field(max_length=2000)
    title: str = Field(default="", max_length=80)


@app.get("/api/browser/bookmarks")
def browser_bookmarks(user: dict = Depends(current_user)):
    return browser.bookmarks(get_store(), user)


@app.post("/api/browser/bookmarks")
def browser_add_bookmark(body: BookmarkIn, user: dict = Depends(current_user)):
    try:
        return browser.add_bookmark(get_store(), user, body.title, body.url)
    except browser.BrowserError as e:
        raise HTTPException(400, str(e))


@app.delete("/api/browser/bookmarks/{bid}")
def browser_remove_bookmark(bid: str, user: dict = Depends(current_user)):
    try:
        browser.remove_bookmark(get_store(), user, bid)
    except browser.BrowserError as e:
        raise HTTPException(404, str(e))
    return dict(ok=True)


@app.post("/api/browser/open")
def browser_open(body: BrowserOpenIn, request: Request, user: dict = Depends(current_user)):
    """Open a website inside the Apricot One window (default) or in its own window. Typing words searches the web."""
    try:
        url = browser.normalize(body.url)
        if body.where == "window":
            browser.open_window(url, licensing.data_dir())
        else:
            browser.open_here(url, str(request.base_url), browser.bookmarks(get_store(), user))
    except browser.BrowserError as e:
        raise HTTPException(400, str(e))
    return dict(ok=True, url=url, where=body.where)


@app.get("/api/team/presence")
def team_presence(days: int = Query(default=14, ge=1, le=90), user_id: str | None = None, user: dict = Depends(require("co_ceo"))):
    """Co-CEO only: who is online now, and when each person signed in and out."""
    return presence.activity(get_store(), user["business_id"], days, user_id)


_resets: dict[str, dict] = {}


@app.post("/api/auth/forgot")
def forgot(body: ForgotIn):
    """Email a 6-digit code, but only to an address that has an account on this computer."""
    email = body.email.lower().strip()
    _throttle(f"forgot:{email}", limit=4, window=3600)
    _fail(f"forgot:{email}")
    u = (get_store().select("users", {"email": email}) or [None])[0]
    if not u or u.get("role") == "customer":
        raise HTTPException(404, "There is no account with that email on this computer. Use the email you signed up with.")
    if u.get("active") is False:
        raise HTTPException(403, "This account has been switched off. Ask your Co-CEO.")
    code = f"{secrets.randbelow(10**6):06d}"
    ok, msg = mailer.send_code(email, code)
    if not ok:
        raise HTTPException(503, msg)
    _resets[email] = dict(hash=security.hash_secret(code), exp=time.time() + 600)
    return dict(sent=True, message="A 6-digit code is on its way. It is valid for 10 minutes.")


def _portal_code_ok(email: str, code: str) -> bool:
    """A code the publisher emailed from the admin portal: valid 30 minutes, once, only for the registered email."""
    import hashlib
    if (register.status().get("email") or "").lower() != email:
        return False
    def check() -> str | None:
        r = controls.current().get("reset")
        h = hashlib.sha256(f"{code}|{licensing.install_id().upper()}".encode()).hexdigest()
        return h if r and r["exp"] > time.time() * 1000 and secrets.compare_digest(r["h"], h) else None
    h = check()
    if not h:
        try:
            controls.ping(get_store())     # the code may not have reached this copy yet
        except Exception:
            pass
        h = check()
    if not h:
        return False
    used = licensing.data_dir() / "reset_used.json"
    try:
        seen = json.loads(used.read_text(encoding="utf-8"))
    except Exception:
        seen = []
    if h in seen:
        return False
    used.write_text(json.dumps((seen + [h])[-20:]), encoding="utf-8")
    return True


@app.post("/api/auth/reset")
def reset_with_code(body: ResetIn):
    email = body.email.lower().strip()
    key = f"reset:{email}"
    _throttle(key)
    r = _resets.get(email)
    local_ok = bool(r and r["exp"] >= time.time() and security.verify_secret(body.code, r["hash"]))
    if not local_ok and not _portal_code_ok(email, body.code):
        _fail(key)
        raise HTTPException(400, "That code is wrong or has expired. Ask for a new one.")
    if (weak := security.weak_password(body.password)):
        raise HTTPException(400, weak)
    found = get_store().select("users", {"email": email})
    if not found:
        raise HTTPException(404, "There is no account with that email on this computer.")
    u = found[0]
    patch = dict(password_hash=security.hash_secret(body.password))
    if body.pin:
        patch["pin_hash"] = security.hash_secret(body.pin)
    u = get_store().update("users", u["id"], patch)
    _resets.pop(email, None)
    services.trail(get_store(), u, "reset_password", "user", u["id"], "by email code")
    return _login_payload(u)


DEMO_EMAIL = "demo@apricot.demo"
DEMO_SECONDS = 15 * 60


def _demo_left() -> float:
    """Seconds of demo left today on this computer. The 15 minutes start at the first demo of the day."""
    f = licensing.data_dir() / "demo_clock.json"
    today = date.today().isoformat()
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
    except Exception:
        d = {}
    if d.get("day") != today:
        d = dict(day=today, start=time.time())
        f.write_text(json.dumps(d), encoding="utf-8")
    return max(0.0, d["start"] + DEMO_SECONDS - time.time())


@app.post("/api/auth/demo")
def demo_login():
    """One tap into a demo business, limited to 15 minutes a day. Re-uses the demo already on this computer, or makes one."""
    left = _demo_left()
    if left <= 0:
        raise HTTPException(403, "The 15-minute demo has ended for today. Sign up to keep going, or come back tomorrow.")
    store = get_store()
    existing = store.select("users", {"email": DEMO_EMAIL})
    if existing:
        out = _login_payload(existing[0])
    else:
        out = onboarding(OnboardingIn(business_name="Demo Trading Co", business_role="supplier", sector="trading", size_mode="small",
                                      owner_name="Demo Owner", email=DEMO_EMAIL, password=f"Demo!{secrets.token_hex(6)}", pin="1234", mode="demo"))
    out["token"] = security.make_token(out["user"], ttl_seconds=left)
    out["demo_seconds"] = int(left)
    return out


@app.get("/api/demo/remaining")
def demo_remaining(user: dict = Depends(any_user)):
    return dict(seconds=int(_demo_left()) if user["email"] == DEMO_EMAIL else None)


@app.get("/api/me")
def me(user: dict = Depends(any_user)):
    return dict(user=public_user(user), business=get_store().get("businesses", user["business_id"]))


@app.post("/api/vault/unlock")
def vault_unlock(body: PinIn, user: dict = Depends(current_user)):
    if not user["can_view_ceo_vault"]:
        raise HTTPException(403, "This area is only for Co-CEOs.")
    key = f"pin:{user['id']}"
    _throttle(key)
    if not security.verify_secret(body.pin, user["pin_hash"]):
        _fail(key)
        raise HTTPException(401, "Wrong PIN.")
    return dict(vault_token=security.make_token(user, "vault"), expires_minutes=config.VAULT_TOKEN_MINUTES)


@app.post("/api/users")
def add_user(body: UserIn, user: dict = Depends(require())):
    store = get_store()
    if store.select("users", {"email": body.email.lower()}):
        raise HTTPException(409, "That email is already registered.")
    if (weak := security.weak_password(body.password)):
        raise HTTPException(400, weak)
    is_ceo = body.role == "co_ceo"
    if is_ceo and not body.pin:
        raise HTTPException(400, "A PIN is required for a new Co-CEO.")
    row = store.insert("users", dict(
        business_id=user["business_id"], full_name=body.full_name, email=body.email.lower(), role=body.role, job_title=(body.job_title or "").strip() or None,
        password_hash=security.hash_secret(body.password),
        pin_hash=security.hash_secret(body.pin) if body.pin else None, can_view_ceo_vault=is_ceo))
    services.trail(store, user, "create", "user", row["id"], f"{body.email} as {body.role}")
    return public_user(row)


@app.get("/api/users")
def list_users(user: dict = Depends(require())):
    return [public_user(u) for u in get_store().select("users", {"business_id": user["business_id"]})]


class UserPatch(BaseModel):
    full_name: str | None = Field(default=None, min_length=2)
    job_title: str | None = Field(default=None, max_length=60)
    role: ROLES | None = None
    active: bool | None = None
    phone: str | None = None


class PasswordIn(BaseModel):
    password: str = Field(min_length=8)


def _team_member(store, uid: str, user: dict) -> dict:
    row = store.get("users", uid)
    if not row or row["business_id"] != user["business_id"] or row["role"] == "customer":
        raise HTTPException(404, "Employee not found.")
    return row


@app.patch("/api/users/{uid}")
def patch_user(uid: str, body: UserPatch, user: dict = Depends(require())):
    store = get_store()
    row = _team_member(store, uid, user)
    patch = {k: v for k, v in body.model_dump().items() if v is not None}
    if row["id"] == user["id"] and (patch.get("active") is False or ("role" in patch and patch["role"] != row["role"])):
        raise HTTPException(400, "You cannot switch off or change the role of your own account.")
    if "role" in patch and "co_ceo" in (patch["role"], row["role"]) and patch["role"] != row["role"]:
        raise HTTPException(400, "Co-CEO accounts need a PIN. Create a new Co-CEO instead of changing a role.")
    if patch:
        store.update("users", uid, patch)
        services.trail(store, user, "update", "user", uid, str(patch))
    return public_user(store.get("users", uid))


class RemoveAccountIn(BaseModel):
    pin: str = Field(pattern=r"^\d{4,8}$")


def _remove_account(store, caller: dict, row: dict, pin: str, entity: str) -> dict:
    """Permanently delete an account and its sign-in. Needs the Co-CEO's own security PIN.
    The email becomes free, so the same person can be given a new account later. Past invoices and the activity log
    keep their records (the log stores the name and email as they were)."""
    key = f"rmacct:{caller['id']}"
    _throttle(key)
    if not caller.get("pin_hash") or not security.verify_secret(pin, caller["pin_hash"]):
        _fail(key)
        raise HTTPException(401, "Wrong PIN. The account was not removed.")
    if row["id"] == caller["id"]:
        raise HTTPException(400, "You cannot remove your own account.")
    for n in store.select("notifications", {"user_id": row["id"]}):
        store.delete("notifications", n["id"])
    for emp in store.select("hr_employees", {"user_id": row["id"]}):
        store.update("hr_employees", emp["id"], dict(user_id=None))
    services.trail(store, caller, "delete", entity, row["id"], f"removed {row.get('full_name', '')} <{row['email']}> ({row['role']})")
    store.delete("users", row["id"])
    try:   # forget them on this computer too, so the sign-in screen does not offer their PIN
        d = json.loads(_last_file().read_text(encoding="utf-8"))
        if (d.get("email") or "").lower() == row["email"].lower():
            _last_file().unlink()
    except (OSError, ValueError):
        pass
    _resets.pop(row["email"].lower(), None)
    return dict(ok=True)


@app.post("/api/users/{uid}/remove")
def remove_user(uid: str, body: RemoveAccountIn, user: dict = Depends(require())):
    store = get_store()
    return _remove_account(store, user, _team_member(store, uid, user), body.pin, "user")


@app.post("/api/customer-accounts/{uid}/remove")
def remove_customer_account(uid: str, body: RemoveAccountIn, user: dict = Depends(require())):
    store = get_store()
    row = store.get("users", uid)
    if not row or row["business_id"] != user["business_id"] or row["role"] != "customer":
        raise HTTPException(404, "Customer account not found.")
    return _remove_account(store, user, row, body.pin, "customer_account")


@app.post("/api/users/{uid}/password")
def reset_password(uid: str, body: PasswordIn, user: dict = Depends(require())):
    store = get_store()
    _team_member(store, uid, user)
    store.update("users", uid, {"password_hash": security.hash_secret(body.password)})
    services.trail(store, user, "reset_password", "user", uid)
    return dict(ok=True)


@app.get("/api/activity")
def staff_activity(user: dict = Depends(require())):
    """Who did what (staff actions only), newest first."""
    store = get_store()
    names = {u["id"]: u["full_name"] for u in store.select("users", {"business_id": user["business_id"]})}
    rows = store.select("audit_trail", {"business_id": user["business_id"]}, order_by="created_at", desc=True, limit=600)
    return [dict(r, who=names.get(r["user_id"], "System")) for r in rows if not r["action"].startswith("agent:")][:250]


# ---- notifications (in-app bell)
@app.get("/api/notifications")
def my_notifications(user: dict = Depends(current_user)):
    rows = get_store().select("notifications", {"user_id": user["id"]}, order_by="created_at", desc=True, limit=60)
    return dict(items=rows, unread=sum(1 for r in rows if not r["is_read"]))


@app.post("/api/notifications/read")
def read_notifications(user: dict = Depends(current_user)):
    store = get_store()
    for r in store.select("notifications", {"user_id": user["id"], "is_read": False}):
        store.update("notifications", r["id"], {"is_read": True})
    return dict(ok=True)


# ================================================================ products/parties
@app.get("/api/products")
def list_products(user: dict = Depends(current_user)):
    return [p for p in get_store().select("products", {"business_id": user["business_id"]}, order_by="name") if not p.get("archived")]


@app.post("/api/products")
def add_product(body: ProductIn, user: dict = Depends(require("warehouse_manager", "sales_staff"))):
    store = get_store()
    data = body.model_dump()
    opening = data.pop("opening_stock")
    if data["product_type"] == "service":   # a service has no stock; -1 keeps it out of every low-stock check
        opening, data["moq_threshold"], data["cost_price"] = 0, -1, data.get("cost_price") or 0
        data["unit"] = data["unit"] if data["unit"] != "units" else "service"
    p = store.insert("products", dict(business_id=user["business_id"], **data))
    if opening > 0:
        services.add_movement(store, user["business_id"], p, opening, "adjustment", "OPENING", None,
                              "Opening stock", user["id"])
    services.trail(store, user, "create", "product", p["id"], body.name)
    return store.get("products", p["id"])


@app.patch("/api/products/{product_id}")
def edit_product(product_id: str, body: ProductPatch, user: dict = Depends(require("warehouse_manager"))):
    store = get_store()
    p = store.get("products", product_id)
    if not p or p["business_id"] != user["business_id"]:
        raise HTTPException(404, "Product not found.")
    patch = {k: v for k, v in body.model_dump().items() if v is not None}
    if patch.get("archived") is True:
        left = float(p.get("current_stock") or 0)
        if left:
            raise HTTPException(400, f"{p['name']} still has {left:g} in stock. Use Stock tools to write it off or move it first, then remove it.")
        patch["moq_threshold"] = -1
    if patch.get("tax_rate") == -1:
        patch["tax_rate"] = None
    services.trail(store, user, "update", "product", product_id, str(patch))
    return store.update("products", product_id, patch)


@app.get("/api/products/{product_id}/last-order")
def last_order(product_id: str, user: dict = Depends(current_user)):
    """Data for the 'Last Order Pop-up'."""
    p = get_store().get("products", product_id)
    if not p or p["business_id"] != user["business_id"]:
        raise HTTPException(404, "Product not found.")
    return dict(product=p["name"], last_date=p["last_order_date"], last_qty=p["last_order_qty"],
                last_rate=p["last_order_rate"], last_supplier=p["last_supplier_name"],
                cost_price=p["cost_price"], sale_price=p["sale_price"], in_stock=p["current_stock"], unit=p["unit"])


@app.get("/api/business")
def get_business(user: dict = Depends(current_user)):
    return get_store().get("businesses", user["business_id"])


@app.put("/api/business")
def update_business(body: BusinessPatch, user: dict = Depends(require())):
    """Co-CEO only: tax identity and feature switches."""
    store = get_store()
    biz = store.get("businesses", user["business_id"])
    patch = {k: (v.strip() if isinstance(v, str) else v) for k, v in body.model_dump().items() if v is not None}
    if patch.get("sales_tax_enabled") and not (patch.get("strn") or biz.get("strn")):
        raise HTTPException(400, "Enter your Sales Tax Registration Number (STRN) before turning on sales tax, "
                                 "so invoices are valid.")
    if patch.get("pay_link"):
        pl = patch["pay_link"]
        if not pl.lower().startswith("https://") or " " in pl or "<" in pl or '"' in pl:
            raise HTTPException(400, "The payment link must start with https:// and contain no spaces.")
    services.trail(store, user, "update", "business", biz["id"], str(patch))
    return store.update("businesses", biz["id"], patch)


@app.patch("/api/parties/{party_id}")
def edit_party(party_id: str, body: PartyPatch, user: dict = Depends(require("sales_staff", "finance_manager"))):
    store = get_store()
    p = store.get("parties", party_id)
    if not p or p["business_id"] != user["business_id"]:
        raise HTTPException(404, "Party not found.")
    return store.update("parties", party_id, {k: v for k, v in body.model_dump().items() if v is not None})


@app.get("/api/parties")
def list_parties(party_type: Literal["customer", "supplier"] | None = None, user: dict = Depends(current_user)):
    where = {"business_id": user["business_id"]}
    if party_type:
        where["party_type"] = party_type
    return [p for p in get_store().select("parties", where, order_by="name") if not p.get("archived")]


# ==================================================================== orders
@app.get("/api/orders")
def list_orders(order_type: str | None = None, limit: int = Query(200, le=1000), user: dict = Depends(current_user)):
    where = {"business_id": user["business_id"]}
    if order_type:
        where["order_type"] = order_type
    return get_store().select("orders", where, order_by="created_at", desc=True, limit=limit)


@app.post("/api/orders")
def quick_deal(body: DealIn, user: dict = Depends(current_user)):
    if body.order_type == "sale_invoice" and user["role"] not in ("co_ceo", "sales_staff", "finance_manager"):
        raise HTTPException(403, "Your role cannot create sales invoices.")
    if body.order_type == "purchase_order" and user["role"] not in ("co_ceo", "warehouse_manager", "finance_manager"):
        raise HTTPException(403, "Your role cannot create purchase orders.")
    return services.create_deal(get_store(), user, body.model_dump())


@app.get("/api/lpg/cylinders")
def lpg_cylinders(user: dict = Depends(current_user)):
    return services.cylinders_with_customers(get_store(), user["business_id"])


class GasRateIn(BaseModel):
    rate: float = Field(gt=0, le=1_000_000)               # selling price per kg
    cost: float | None = Field(default=None, ge=0, le=1_000_000)   # what you pay per kg today (optional)
    product_ids: list[str] = Field(min_length=1, max_length=100)
    note: str = Field(default="", max_length=120)


@app.get("/api/lpg/rates")
def lpg_rates(user: dict = Depends(current_user)):
    """Today's gas rate: what each product sells at now, whether it was set today, and the last 60 changes."""
    st = get_store(); bid = user["business_id"]; today = date.today().isoformat()
    hist = sorted(st.select("lpg_rates", {"business_id": bid}), key=lambda r: (r["day"], r.get("created_at") or ""), reverse=True)
    last = {}
    for h in hist:
        last.setdefault(h["product_id"], h)
    prods = [dict(id=p["id"], name=p["name"], unit=p["unit"], rate=p["sale_price"], cost=p["cost_price"],
                  set_on=(last.get(p["id"]) or {}).get("day"), set_today=(last.get(p["id"]) or {}).get("day") == today)
             for p in st.select("products", {"business_id": bid}) if not p.get("archived") and p.get("product_type") != "service"]
    prods.sort(key=lambda p: (not (p["unit"] or "").lower().startswith("kg"), p["name"].lower()))
    days = sorted({h["day"] for h in hist}, reverse=True)[:30]
    series = []
    for d in days:
        rows = [h for h in hist if h["day"] == d]
        r = rows[0]
        series.append(dict(day=d, rate=r["rate"], cost=r["cost"], margin=round(r["rate"] - r["cost"], 2) if r.get("cost") else None, by=r["set_by"], note=r.get("note") or ""))
    return dict(today=today, products=prods, set_today=any(p["set_today"] for p in prods) if prods else False, series=series, history=hist[:60])


@app.post("/api/lpg/rates")
def lpg_set_rate(body: GasRateIn, user: dict = Depends(require("sales_staff", "finance_manager"))):
    """Set today's rate per kg for the chosen products. New invoices use it at once; old invoices never change."""
    st = get_store(); bid = user["business_id"]; today = date.today().isoformat(); n = 0
    for pid in body.product_ids:
        p = st.get("products", pid)
        if not p or p["business_id"] != bid or p.get("product_type") == "service":
            continue
        upd = dict(sale_price=round(body.rate, 2))
        if body.cost is not None:
            upd["cost_price"] = round(body.cost, 2)
        st.update("products", pid, upd)
        st.insert("lpg_rates", dict(business_id=bid, product_id=pid, product_name=p["name"], rate=round(body.rate, 2),
                                    cost=round(body.cost, 2) if body.cost is not None else (p.get("cost_price") or 0), day=today,
                                    set_by=user.get("full_name", ""), note=body.note.strip()))
        n += 1
    if not n:
        raise HTTPException(400, "Choose at least one product.")
    services.trail(st, user, "rate", "lpg", "", f"gas rate {body.rate:g}/kg on {n} product(s)")
    return dict(ok=True, updated=n)


class IssueIn(BaseModel):
    category: Literal["bug", "numbers", "idea", "billing", "other"] = "bug"
    subject: str = Field(min_length=3, max_length=120)
    body: str = Field(min_length=5, max_length=4000)
    phone: str | None = Field(default=None, max_length=40)
    include_diag: bool = True


@app.post("/api/issues")
def report_issue(body: IssueIn, user: dict = Depends(current_user)):
    """Save a report, then try to send it to the publisher right away (it is re-sent later if offline)."""
    store = get_store()
    row = store.insert("issue_reports", dict(
        business_id=user["business_id"], user_id=user["id"], user_name=user.get("full_name", ""), category=body.category,
        subject=body.subject.strip(), body=body.body.strip(), phone=(body.phone or "").strip(), include_diag=body.include_diag,
        sent=False, portal_status="new", reply=""))
    services.trail(store, user, "create", "issue_report", row["id"], body.subject[:80])
    threading.Thread(target=issues.send_one, args=(store, row), daemon=True).start()
    return row


@app.get("/api/issues")
def my_issues(user: dict = Depends(current_user)):
    rows = get_store().select("issue_reports", {"business_id": user["business_id"]}, order_by="created_at", desc=True, limit=50)
    return [r for r in rows if user["role"] == "co_ceo" or r["user_id"] == user["id"]]


@app.get("/api/orders/{order_id}")
def get_order(order_id: str, user: dict = Depends(current_user)):
    o = services.order_with_items(get_store(), user["business_id"], order_id)
    if not o:
        raise HTTPException(404, "Order not found.")
    return o


@app.post("/api/orders/{order_id}/payments")
def pay(order_id: str, body: PaymentIn, user: dict = Depends(require("finance_manager"))):
    return services.add_payment(get_store(), user, order_id, body.amount, body.method, body.note)


# ================================================================== warehouse
@app.get("/api/warehouse/overview")
def warehouse_overview(user: dict = Depends(current_user)):
    store, bid = get_store(), user["business_id"]
    products = [p for p in store.select("products", {"business_id": bid}, order_by="name") if not p.get("archived")]
    for p in products:
        p["batches"] = [dict(batch=b, remaining=r) for b, r in services.batch_balances(store, bid, p["id"])]
        p["is_low"] = p["product_type"] != "service" and p["current_stock"] <= p["moq_threshold"]
    return dict(raw_materials=[p for p in products if p["product_type"] == "raw_material"],
                finished_goods=[p for p in products if p["product_type"] == "finished_good"],
                services=[p for p in products if p["product_type"] == "service"])


@app.get("/api/warehouse/trace/{batch}")
def warehouse_trace(batch: str, user: dict = Depends(current_user)):
    return services.trace_batch(get_store(), user["business_id"], batch)


@app.post("/api/warehouse/adjust")
def warehouse_adjust(body: AdjustIn, user: dict = Depends(require("warehouse_manager"))):
    store = get_store()
    p = store.get("products", body.product_id)
    if not p or p["business_id"] != user["business_id"]:
        raise HTTPException(404, "Product not found.")
    if body.quantity == 0:
        raise HTTPException(400, "Quantity cannot be zero.")
    qty = body.quantity
    if body.kind in ("wastage", "production_use"):
        qty = -abs(qty)
    elif body.kind == "production_output":
        qty = abs(qty)
    if p["current_stock"] + qty < 0:
        raise HTTPException(400, f"Only {p['current_stock']:g} {p['unit']} in stock.")
    batch = body.batch_serial_number or (f"BATCH-PROD-{date.today():%Y%m%d}" if body.kind == "production_output" else None)
    services.add_movement(store, user["business_id"], p, qty, body.kind, batch, None, body.note, user["id"])
    services.trail(store, user, body.kind, "product", p["id"], f"{qty:+g} {body.note}")
    return store.get("products", p["id"])


@app.get("/api/products/{product_id}/bom")
def read_bom(product_id: str, user: dict = Depends(current_user)):
    return services.get_bom(get_store(), user["business_id"], product_id)


@app.put("/api/products/{product_id}/bom")
def write_bom(product_id: str, body: BomIn, user: dict = Depends(require("warehouse_manager"))):
    return services.set_bom(get_store(), user, product_id, [ln.model_dump() for ln in body.lines])


@app.post("/api/production/run")
def production_run(body: ProductionIn, user: dict = Depends(require("warehouse_manager"))):
    return services.run_production(get_store(), user, body.finished_product_id, body.quantity, body.actual_used)


@app.get("/api/production/runs")
def production_runs(user: dict = Depends(current_user)):
    store, bid = get_store(), user["business_id"]
    names = {p["id"]: p["name"] for p in store.select("products", {"business_id": bid})}
    runs = store.select("production_runs", {"business_id": bid}, order_by="created_at", desc=True, limit=50)
    return [dict(r, product_name=names.get(r["finished_product_id"], "?")) for r in runs]


# ------------------------------------------------------- credit / return notes
@app.get("/api/notes")
def list_notes(order_id: str | None = None, user: dict = Depends(current_user)):
    store, bid = get_store(), user["business_id"]
    where = {"business_id": bid, **({"order_id": order_id} if order_id else {})}
    return [services.note_view(store, n) for n in store.select("credit_notes", where, order_by="created_at", desc=True, limit=100)]


@app.post("/api/notes")
def new_note(body: NoteIn, user: dict = Depends(require("sales_staff", "finance_manager"))):
    return services.create_note(get_store(), user, body.order_id, body.note_type)


@app.patch("/api/notes/{note_id}")
def change_note(note_id: str, body: NotePatch, user: dict = Depends(require("sales_staff", "finance_manager"))):
    return services.edit_note(get_store(), user, note_id, body.model_dump())


@app.post("/api/notes/{note_id}/issue")
def send_note(note_id: str, user: dict = Depends(require("sales_staff", "finance_manager"))):
    return services.issue_note(get_store(), user, note_id)


@app.put("/api/orders/{order_id}/fbr")
def set_fbr_number(order_id: str, body: FbrIn, user: dict = Depends(require("sales_staff", "finance_manager"))):
    """Record the invoice number FBR/your POS gave this sale (live FBR submission is not built yet)."""
    store = get_store()
    o = store.get("orders", order_id)
    if not o or o["business_id"] != user["business_id"]:
        raise HTTPException(404, "Order not found.")
    services.trail(store, user, "fbr_number", "order", order_id, body.fbr_invoice_number)
    return store.update("orders", order_id, dict(fbr_invoice_number=body.fbr_invoice_number.strip() or None))


# =================================================================== finance
@app.get("/api/finance/summary")
def finance(user: dict = Depends(require("finance_manager"))):
    return services.finance_summary(get_store(), user["business_id"])


@app.get("/api/finance/ledger")
def ledger(user: dict = Depends(require("finance_manager"))):
    store, bid = get_store(), user["business_id"]
    orders = {o["id"]: o for o in store.select("orders", {"business_id": bid})}
    rows = store.select("payments", {"business_id": bid}, order_by="created_at", desc=True, limit=300)
    return [{**r, "order_number": orders.get(r["order_id"], {}).get("order_number"),
             "partner_name": orders.get(r["order_id"], {}).get("partner_name")} for r in rows]


@app.post("/api/expenses")
def upload_expense(body: ExpenseIn, user: dict = Depends(require("finance_manager"))):
    """BLIND upload: returns only a confirmation, never totals."""
    store = get_store()
    month = body.billing_month[:7] + "-01"
    cat = body.category.strip().title()
    if cat != "Custom" and any(e["category"].lower() == cat.lower() and e["billing_month"] == month
                               for e in store.select("fixed_expenses", {"business_id": user["business_id"]})):
        raise HTTPException(409, f"{cat} for {month[:7]} was already uploaded. Ask a Co-CEO to correct it.")
    row = store.insert("fixed_expenses", dict(
        business_id=user["business_id"], category=cat, amount=body.amount,
        units_consumed=body.units_consumed, billing_month=month, uploaded_by=user["id"]))
    services.trail(store, user, "upload", "expense", row["id"], f"{cat} {month[:7]}")
    money.budget_check(store, user["business_id"], cat, month)
    return dict(ok=True, message=f"{cat} bill for {month[:7]} uploaded.")


def _prev_month() -> str:
    first = date.today().replace(day=1)
    last = first.replace(day=1) - timedelta(days=1)
    return last.strftime("%Y-%m")


# ===================================================================== vault
@app.get("/api/vault/overview")
def vault_overview(user: dict = Depends(vault_user)):
    store, bid = get_store(), user["business_id"]
    expenses = store.select("fixed_expenses", {"business_id": bid})
    by_cat: dict[str, float] = defaultdict(float)
    elec: dict[str, dict] = {}
    for e in expenses:
        by_cat[e["category"]] += e["amount"]
        if e["category"].lower() == "electricity":
            elec[e["billing_month"][:7]] = dict(month=e["billing_month"][:7], units=e["units_consumed"],
                                                 amount=e["amount"], flagged=e["is_flagged_by_ai"])
    logs = store.select("ai_agent_logs", {"business_id": bid})
    return dict(
        profit_all_time=services.net_profit(store, bid),
        profit_this_month=services.net_profit(store, bid, date.today().strftime("%Y-%m")),
        profit_last_month=services.net_profit(store, bid, _prev_month()),
        sales_tax_all_time=services.tax_position(store, bid),
        sales_tax_last_month=services.tax_position(store, bid, _prev_month()),
        expense_by_category=[dict(category=k, amount=round(v, 2)) for k, v in sorted(by_cat.items(), key=lambda kv: -kv[1])],
        electricity_by_month=[elec[k] for k in sorted(elec)],
        open_alerts=sum(1 for l in logs if l["status"] == "open" and l["severity"] != "info"),
        critical_alerts=sum(1 for l in logs if l["status"] == "open" and l["severity"] == "critical"),
        llm_enabled=agents.llm_enabled())


_VISIBLE_AGENTS = {"Procurement_Agent", "Executive_Summary_Bot"}  # everything else is the hidden internal review


@app.get("/api/alerts")
def alerts(status: Literal["open", "frozen", "resolved"] | None = None, user: dict = Depends(vault_user)):
    where = {"business_id": user["business_id"]}
    if status:
        where["status"] = status
    order = {"critical": 0, "warning": 1, "info": 2}
    rows = get_store().select("ai_agent_logs", where, order_by="created_at", desc=True, limit=300)
    rows = [dict(r, agent_name=r["agent_name"] if r["agent_name"] in _VISIBLE_AGENTS else "Review") for r in rows]
    return sorted(rows, key=lambda r: order[r["severity"]])


def _alert(log_id: str, user: dict) -> dict:
    row = get_store().get("ai_agent_logs", log_id)
    if not row or row["business_id"] != user["business_id"]:
        raise HTTPException(404, "Alert not found.")
    return row


@app.post("/api/alerts/{log_id}/resolve")
def resolve_alert(log_id: str, user: dict = Depends(vault_user)):
    _alert(log_id, user)
    services.trail(get_store(), user, "resolve", "alert", log_id)
    return get_store().update("ai_agent_logs", log_id, {"status": "resolved"})


@app.post("/api/alerts/{log_id}/freeze")
def freeze_alert(log_id: str, user: dict = Depends(vault_user)):
    """[Freeze Order]: freezes the related order (if any) and marks the alert frozen."""
    store, row = get_store(), _alert(log_id, user)
    if row.get("related_order_id"):
        store.update("orders", row["related_order_id"], {"status": "frozen"})
    services.trail(store, user, "freeze", "alert", log_id, row.get("related_order_id") or "")
    return store.update("ai_agent_logs", log_id, {"status": "frozen"})


@app.post("/api/alerts/{log_id}/explain")
def explain_alert(log_id: str, user: dict = Depends(vault_user)):
    _alert(log_id, user)  # 404 if it does not exist
    return agents.explain_finding(get_store(), user["business_id"], log_id)


@app.post("/api/orders/{order_id}/unfreeze")
def unfreeze(order_id: str, user: dict = Depends(vault_user)):
    store = get_store()
    o = store.get("orders", order_id)
    if not o or o["business_id"] != user["business_id"]:
        raise HTTPException(404, "Order not found.")
    services.trail(store, user, "unfreeze", "order", order_id)
    return store.update("orders", order_id, {"status": "confirmed"})


# ======================================================== agent boundaries
def _policy_view(store, bid: str) -> dict:
    pol = policy.get_policy(store, bid)
    allowed, reason = policy.llm_status(store, bid, pol, config.CREW_LLM_MODEL, agents._base_url())
    return dict(policy=pol, hard_limits=policy.HARD_LIMITS, allowed_actions=sorted(policy.ALLOWED_AGENT_ACTIONS),
                llm=dict(model=config.CREW_LLM_MODEL or None, allowed_now=allowed, reason=reason,
                         calls_today=policy.llm_calls_today(store, bid)))


@app.get("/api/agent-policy")
def get_agent_policy(user: dict = Depends(vault_user)):
    return _policy_view(get_store(), user["business_id"])


@app.put("/api/agent-policy")
def set_agent_policy(body: PolicyIn, user: dict = Depends(vault_user)):
    """Only a Co-CEO who has unlocked the vault with their PIN can change agent boundaries."""
    store = get_store()
    pol = policy.get_policy(store, user["business_id"])
    patch = {k: v for k, v in body.model_dump().items() if v is not None}
    changes = {k: v for k, v in patch.items() if pol[k] != v}
    if changes:
        store.update("agent_policies", pol["id"], {**changes, "updated_by": user["id"]})
        services.trail(store, user, "policy_change", "agent_policy", pol["id"], str(changes))
    return _policy_view(store, user["business_id"])


@app.get("/api/agent-activity")
def agent_activity(user: dict = Depends(vault_user)):
    rows = get_store().select("audit_trail", {"business_id": user["business_id"]}, order_by="created_at", desc=True, limit=400)
    hidden = {"Audit_Bots", "Procurement_Audit_Bot", "Warehouse_Audit_Bot", "Sales_Margin_Audit_Bot",
              "Logistics_Finance_Audit_Bot", "Software_Error_Monitor", "production_bot"}
    return [r for r in rows if (r["action"].startswith("agent:") or r["action"] == "policy_change")
            and r.get("entity_id") not in hidden][:100]


# ============================================================ crew AI endpoints
@app.post("/api/crew/run-operations")
def run_operations(user: dict = Depends(require())):
    """Procurement & Bidding worker + Daily Executive Summary worker."""
    return agents.run_operations(get_store(), user["business_id"])


@app.post("/api/crew/run-audits", include_in_schema=False)
def run_audits(user: dict = Depends(require())):
    """Internal review (runs by itself every 20 minutes; this route is for tests and the MCP server only)."""
    return audits.run_all_audits(get_store(), user["business_id"])


# ============================================ personal mailboxes (up to 5 per person)
class MailAccountIn(BaseModel):
    address: str = Field(max_length=200)
    password: str = Field(min_length=1, max_length=200)
    label: str = Field(default="", max_length=60)
    provider: str = ""
    username: str = Field(default="", max_length=200)
    imap_host: str = Field(default="", max_length=253)
    imap_port: int = Field(default=0, ge=0, le=65535)
    smtp_host: str = Field(default="", max_length=253)
    smtp_port: int = Field(default=0, ge=0, le=65535)
    smtp_security: Literal["ssl", "starttls"] = "ssl"


class MailSendIn(BaseModel):
    account_id: str
    to: str = Field(max_length=2000)
    cc: str = Field(default="", max_length=2000)
    subject: str = Field(default="", max_length=300)
    body: str = Field(default="", max_length=200_000)
    attachments: list[dict] = Field(default_factory=list, max_length=10)
    reply_to_id: str | None = None


class MailFlagIn(BaseModel):
    read: bool | None = None
    starred: bool | None = None


class MailRefreshIn(BaseModel):
    account_id: str | None = None


mailbox.set_store_getter(lambda: get_store())


def _mine(user: dict, acct_id: str) -> dict:
    a = get_store().get("mail_accounts", acct_id)
    if not a or a["user_id"] != user["id"]:   # an account belongs to one person only
        raise HTTPException(404, "Mailbox not found.")
    return a


def _my_accounts(user: dict) -> list[dict]:
    return get_store().select("mail_accounts", {"user_id": user["id"]}, order_by="created_at")


@app.get("/api/mail/providers")
def mail_providers(user: dict = Depends(current_user)):
    return dict(providers=mailbox.providers_view(), max=mailbox.MAX_ACCOUNTS, oauth=mailoauth.available())


@app.get("/api/mail/discover")
def mail_discover(address: str = Query("", max_length=200), user: dict = Depends(current_user)):
    """Find the mail servers for any address (company domains included)."""
    return mailbox.discover(address)


class OAuthStartIn(BaseModel):
    provider: Literal["google", "microsoft"]
    label: str = Field(default="", max_length=60)


def _redirect_uri(request: Request) -> str:
    return f"http://localhost:{request.url.port or int(os.environ.get('SC_PORT', '8765'))}/api/mail/oauth/callback"


@app.post("/api/mail/oauth/start")
def mail_oauth_start(body: OAuthStartIn, request: Request, user: dict = Depends(current_user)):
    if user.get("email") == DEMO_EMAIL:
        raise HTTPException(403, "The demo cannot connect real mailboxes.")
    if len(_my_accounts(user)) >= mailbox.MAX_ACCOUNTS:
        raise HTTPException(400, f"You can connect up to {mailbox.MAX_ACCOUNTS} email accounts. Remove one first.")
    try:
        state, url = mailoauth.start(body.provider, user, _redirect_uri(request), body.label.strip())
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    if not os.environ.get("SC_NO_BROWSER"):
        try:
            import webbrowser
            webbrowser.open(url)      # the person's normal browser, where they are already signed in to Google / Microsoft
        except Exception:  # noqa: BLE001
            pass
    return dict(state=state, url=url)


@app.get("/api/mail/oauth/status/{state}")
def mail_oauth_status(state: str, user: dict = Depends(current_user)):
    p = mailoauth.pending(state)
    if not p or p["user_id"] != user["id"]:
        raise HTTPException(404, "This sign-in has expired. Start again.")
    acct = get_store().get("mail_accounts", p["account_id"]) if p["account_id"] else None
    return dict(status=p["status"], message=p["message"], account=mailbox.account_view(acct) if acct else None)


def _oauth_page(ok: bool, text: str) -> HTMLResponse:
    colour = "#15803d" if ok else "#b91c1c"
    return HTMLResponse(f"<!doctype html><meta charset=utf-8><title>Apricot One</title><body style=\"font:16px system-ui;display:grid;place-items:center;height:90vh;text-align:center\">"
                        f"<div><h2 style=\"color:{colour}\">{'Connected' if ok else 'Could not connect'}</h2><p>{text}</p><p>You can close this tab and go back to Apricot One.</p></div>")


@app.get("/api/mail/oauth/callback")
def mail_oauth_callback(state: str = "", code: str = "", error: str = ""):
    """Where Google / Microsoft send the person back to. The one-time state ties it to who started it."""
    p = mailoauth.take(state)
    if not p:
        return _oauth_page(False, "This sign-in link has expired or was already used. Start again from Apricot One.")
    if error or not code:
        mailoauth.set_result(state, "error", "Sign-in was cancelled." if error == "access_denied" else "The sign-in was not completed.")
        return _oauth_page(False, "The sign-in was not completed.")
    store = get_store()
    try:
        tok = mailoauth.exchange(p, code)
        addr = tok["email"]
        if not addr or not mailbox.EMAIL_RE.match(addr):
            raise ValueError("Could not read your email address from the sign-in.")
        mine = store.select("mail_accounts", {"user_id": p["user_id"]})
        if len(mine) >= mailbox.MAX_ACCOUNTS:
            raise ValueError(f"You can connect up to {mailbox.MAX_ACCOUNTS} email accounts. Remove one first.")
        if any(a["address"] == addr for a in mine):
            raise ValueError("That email address is already connected.")
        spec = mailoauth.SPECS[p["kind"]]
        acct = store.insert("mail_accounts", dict(
            business_id=p["business_id"], user_id=p["user_id"], address=addr, label=p["label"], provider=spec["provider"], username=addr,
            secret=mailbox.lock(json.dumps(dict(refresh=tok["refresh"]))), auth="oauth_" + p["kind"], imap_host=spec["imap"], imap_port=spec["imap_port"],
            imap_ssl=True, smtp_host=spec["smtp"], smtp_port=spec["smtp_port"], smtp_security=spec["smtp_security"], active=True))
        mailoauth.seed_token(acct["id"], tok["access"], tok["expires_in"])
        r = mailbox.refresh_account(store, acct)
        mailoauth.set_result(state, "done", r.get("error", ""), acct["id"])
        return _oauth_page(True, f"{addr} is now in Apricot One." + (f" Note: {r['error']}" if r.get("error") else ""))
    except ValueError as e:
        mailoauth.set_result(state, "error", str(e))
        return _oauth_page(False, str(e))
    except Exception as e:  # noqa: BLE001
        mailoauth.set_result(state, "error", "Could not finish the sign-in.")
        return _oauth_page(False, "Could not finish the sign-in: " + str(e)[:120])


@app.get("/api/mail/accounts")
def mail_accounts(user: dict = Depends(current_user)):
    store = get_store()
    msgs = store.select("mail_messages", {"user_id": user["id"], "is_read": False})
    counts: dict[str, int] = {}
    for m in msgs:
        if not m.get("hidden") and m["folder"] == "INBOX":
            counts[m["account_id"]] = counts.get(m["account_id"], 0) + 1
    return dict(accounts=[mailbox.account_view(a, counts.get(a["id"], 0)) for a in _my_accounts(user)], max=mailbox.MAX_ACCOUNTS)


@app.post("/api/mail/accounts")
def mail_add(body: MailAccountIn, user: dict = Depends(current_user)):
    if user.get("email") == DEMO_EMAIL:
        raise HTTPException(403, "The demo cannot connect real mailboxes.")
    store = get_store()
    addr = body.address.strip().lower()
    if not mailbox.EMAIL_RE.match(addr):
        raise HTTPException(400, "Enter a valid email address.")
    mine = _my_accounts(user)
    if len(mine) >= mailbox.MAX_ACCOUNTS:
        raise HTTPException(400, f"You can connect up to {mailbox.MAX_ACCOUNTS} email accounts. Remove one first.")
    if any(a["address"] == addr for a in mine):
        raise HTTPException(409, "That email address is already connected.")
    key = body.provider if body.provider in mailbox.PROVIDERS else mailbox.detect(addr)
    p = mailbox.PROVIDERS[key]
    imap_host, smtp_host = (body.imap_host or p["imap"]).strip(), (body.smtp_host or p["smtp"]).strip()
    for h in (imap_host, smtp_host):
        if not h or not mailbox.HOST_RE.match(h):
            raise HTTPException(400, "Enter the mail server names (IMAP and SMTP) for this account.")
    try:
        row = dict(business_id=user["business_id"], user_id=user["id"], address=addr, label=body.label.strip(), provider=key,
                   username=(body.username or addr).strip(), secret=mailbox.lock(body.password), imap_host=imap_host,
                   imap_port=body.imap_port or p["imap_port"], imap_ssl=True, smtp_host=smtp_host,
                   smtp_port=body.smtp_port or p["smtp_port"], smtp_security=body.smtp_security if body.smtp_host else p["smtp_security"], active=True)
        mailbox.test_connection(row)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    acct = store.insert("mail_accounts", row)
    mailbox.refresh_account(store, acct)
    return mailbox.account_view(store.get("mail_accounts", acct["id"]))


@app.delete("/api/mail/accounts/{acct_id}")
def mail_remove(acct_id: str, user: dict = Depends(current_user)):
    store = get_store()
    a = _mine(user, acct_id)
    for m in store.select("mail_messages", {"account_id": acct_id}):
        store.delete("mail_messages", m["id"])
    store.delete("mail_accounts", acct_id)
    mailoauth.forget(acct_id)
    return dict(ok=True, address=a["address"])


class MailRenameIn(BaseModel):
    label: str = Field(max_length=60)


@app.post("/api/mail/accounts/{acct_id}/rename")
def mail_rename(acct_id: str, body: MailRenameIn, user: dict = Depends(current_user)):
    _mine(user, acct_id)
    return mailbox.account_view(get_store().update("mail_accounts", acct_id, dict(label=body.label.strip())))


@app.post("/api/mail/refresh")
def mail_refresh(body: MailRefreshIn, user: dict = Depends(current_user)):
    store = get_store()
    accts = [_mine(user, body.account_id)] if body.account_id else _my_accounts(user)
    new, errors = 0, []
    for a in accts:
        r = mailbox.refresh_account(store, a)
        new += r.get("new", 0)
        if r.get("error"):
            errors.append(f"{a['address']}: {r['error']}")
    return dict(new=new, errors=errors)


@app.get("/api/mail/messages")
def mail_messages(account_id: str | None = None, folder: Literal["inbox", "unread", "starred", "sent"] = "inbox", q: str = "",
                  offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100), user: dict = Depends(current_user)):
    store = get_store()
    where = {"user_id": user["id"]}
    if account_id:
        _mine(user, account_id)
        where["account_id"] = account_id
    rows = [m for m in store.select("mail_messages", where) if not m.get("hidden")]
    if folder == "sent":
        rows = [m for m in rows if m["folder"] == "SENT"]
    else:
        rows = [m for m in rows if m["folder"] == "INBOX"]
        if folder == "unread":
            rows = [m for m in rows if not m["is_read"]]
        elif folder == "starred":
            rows = [m for m in rows if m["is_starred"]]
    if q.strip():
        t = q.strip().lower()
        rows = [m for m in rows if t in (m["subject"] + " " + m["from_name"] + " " + m["from_addr"] + " " + m["to_addr"] + " " + m["snippet"] + " " + (m.get("body_text") or "")).lower()]
    rows.sort(key=lambda m: m["sent_at"] or "", reverse=True)
    return dict(total=len(rows), messages=[mailbox.message_view(m) for m in rows[offset:offset + limit]])


def _my_message(user: dict, msg_id: str) -> dict:
    m = get_store().get("mail_messages", msg_id)
    if not m or m["user_id"] != user["id"]:
        raise HTTPException(404, "Message not found.")
    return m


@app.get("/api/mail/messages/{msg_id}")
def mail_message(msg_id: str, images: bool = False, user: dict = Depends(current_user)):
    store = get_store()
    m = _my_message(user, msg_id)
    if not m["is_read"] and m["folder"] == "INBOX":
        m = store.update("mail_messages", msg_id, dict(is_read=True))
        a = store.get("mail_accounts", m["account_id"])
        if a and m["uid"]:
            threading.Thread(target=mailbox.mark_on_server, args=(a, m["uid"], "\\Seen", True), daemon=True).start()
    return mailbox.message_view(m, full=True, images=images)


@app.post("/api/mail/messages/{msg_id}/flag")
def mail_flag(msg_id: str, body: MailFlagIn, user: dict = Depends(current_user)):
    store = get_store()
    m = _my_message(user, msg_id)
    patch = {}
    if body.read is not None:
        patch["is_read"] = body.read
    if body.starred is not None:
        patch["is_starred"] = body.starred
    m = store.update("mail_messages", msg_id, patch)
    a = store.get("mail_accounts", m["account_id"])
    if a and m["uid"]:
        if body.read is not None:
            threading.Thread(target=mailbox.mark_on_server, args=(a, m["uid"], "\\Seen", body.read), daemon=True).start()
        if body.starred is not None:
            threading.Thread(target=mailbox.mark_on_server, args=(a, m["uid"], "\\Flagged", body.starred), daemon=True).start()
    return mailbox.message_view(m)


@app.post("/api/mail/messages/{msg_id}/hide")
def mail_hide(msg_id: str, user: dict = Depends(current_user)):
    """Removes the message from Apricot One only; the mailbox itself keeps it."""
    _my_message(user, msg_id)
    get_store().update("mail_messages", msg_id, dict(hidden=True))
    return dict(ok=True)


@app.get("/api/mail/messages/{msg_id}/attachment/{index}")
def mail_attachment(msg_id: str, index: int, user: dict = Depends(current_user)):
    m = _my_message(user, msg_id)
    a = get_store().get("mail_accounts", m["account_id"])
    if not a or not m["uid"]:
        raise HTTPException(404, "Attachment not found.")
    try:
        name, ctype, data = mailbox.fetch_attachment(a, m["uid"], index)
    except ValueError as e:
        raise HTTPException(404, str(e)) from None
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, mailbox.friendly(e)) from None
    safe = re.sub(r"[^A-Za-z0-9._ -]", "_", name)[:100] or "attachment"
    return Response(content=data, media_type="application/octet-stream",
                    headers={"Content-Disposition": f'attachment; filename="{safe}"', "X-Content-Type-Options": "nosniff"})


@app.post("/api/mail/send")
def mail_send(body: MailSendIn, user: dict = Depends(current_user)):
    store = get_store()
    a = _mine(user, body.account_id)
    try:
        to, cc = mailbox.split_addresses(body.to), mailbox.split_addresses(body.cc)
        if not to:
            raise ValueError("Add at least one person to send to.")
        if len(to) + len(cc) > 30:
            raise ValueError("Too many recipients (30 at most).")
        in_reply, refs = "", ""
        if body.reply_to_id:
            orig = _my_message(user, body.reply_to_id)
            in_reply, refs = orig["message_id"], orig.get("refs") or ""
        mid = mailbox.send_message(a, to, cc, body.subject.strip() or "(no subject)", body.body, body.attachments, in_reply, refs)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    now = datetime.now(timezone.utc).isoformat()
    store.insert("mail_messages", dict(business_id=user["business_id"], account_id=a["id"], user_id=user["id"], folder="SENT", uid="",
                                       message_id=mid, subject=body.subject.strip() or "(no subject)", from_name=a.get("label") or "", from_addr=a["address"],
                                       to_addr=", ".join(to), cc=", ".join(cc), sent_at=now, snippet=re.sub(r"\s+", " ", body.body)[:180],
                                       body_text=body.body, body_html="", has_attach=bool(body.attachments),
                                       attach_names="\n".join(str(x.get("name", "file")) for x in body.attachments), is_read=True, created_at=now))
    return dict(ok=True)


@app.post("/api/mail/messages/{msg_id}/to-order")
def mail_to_order(msg_id: str, user: dict = Depends(require("sales_staff", "finance_manager", "warehouse_manager"))):
    """Turn a customer's email into an order request for the sales team to review."""
    store = get_store()
    m = _my_message(user, msg_id)
    bid = user["business_id"]
    party = next((p for p in store.select("parties", {"business_id": bid, "party_type": "customer"})
                  if (p.get("email") or "").strip().lower() == m["from_addr"]), None)
    text = (m["subject"] + "\n" + (m["body_text"] or ""))[:3000]
    items, unmatched = inbox.parse_order_text(store, bid, text)
    row = inbox.create_request(store, bid, source="email", party=party, party_name=(party or {}).get("name") or m["from_name"] or m["from_addr"],
                               items=items, note=("Could not read: " + "; ".join(unmatched[:5]))[:500] if unmatched else "", raw_text=text, user_id=user["id"])
    return dict(request=row, matched_customer=bool(party), items=len(items))


# ============================================ order inbox (portal + WhatsApp) and customer accounts
class WhatsAppIn(BaseModel):
    text: str = Field(min_length=2, max_length=3000)
    party_id: str | None = None
    sender_name: str | None = None
    sender_phone: str | None = None


class DecideIn(BaseModel):
    override_credit: bool = False
    items: list[LineIn] | None = None
    party_id: str | None = None
    reason: str = ""


class CustomerAccountIn(BaseModel):
    party_id: str | None = None
    name: str = Field(min_length=2)
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    password: str = Field(min_length=8)
    phone: str | None = None


def _sales(user: dict = Depends(current_user)) -> dict:
    if user["role"] not in ("co_ceo", "sales_staff", "warehouse_manager", "finance_manager"):
        raise HTTPException(403, "Your role cannot handle customer orders.")
    return user


@app.get("/api/inbox")
def inbox_list(status: Literal["new", "approved", "rejected"] | None = None, user: dict = Depends(_sales)):
    where = {"business_id": user["business_id"]}
    if status:
        where["status"] = status
    return [inbox.view(r) for r in get_store().select("order_requests", where, order_by="created_at", desc=True, limit=200)]


@app.post("/api/inbox/whatsapp")
def inbox_whatsapp(body: WhatsAppIn, user: dict = Depends(_sales)):
    """A staff member pastes a customer's WhatsApp message; the app reads the items and notifies the team."""
    store, bid = get_store(), user["business_id"]
    party = store.get("parties", body.party_id) if body.party_id else (inbox.find_party_by_phone(store, bid, body.sender_phone or "") if body.sender_phone else None)
    if party and party["business_id"] != bid:
        party = None
    items, unmatched = inbox.parse_order_text(store, bid, body.text)
    note = ("Could not read: " + "; ".join(unmatched)) if unmatched else ""
    row = inbox.create_request(store, bid, source="whatsapp", party=party, party_name=(party or {}).get("name") or body.sender_name or "",
                               items=items, note=note, raw_text=body.text, user_id=user["id"])
    return dict(row, unmatched=unmatched)


@app.post("/api/inbox/{req_id}/approve")
def inbox_approve(req_id: str, body: DecideIn, user: dict = Depends(_sales)):
    if user["role"] not in ("co_ceo", "sales_staff", "finance_manager"):
        raise HTTPException(403, "Your role cannot create sales invoices.")
    store = get_store()
    if body.party_id:
        req = store.get("order_requests", req_id)
        party = store.get("parties", body.party_id)
        if req and req["business_id"] == user["business_id"] and party and party["business_id"] == user["business_id"]:
            store.update("order_requests", req_id, dict(party_id=party["id"], party_name=party["name"]))
    items = [i.model_dump() for i in body.items] if body.items is not None else None
    return inbox.approve(store, user, req_id, items, body.override_credit)


@app.post("/api/inbox/{req_id}/reject")
def inbox_reject(req_id: str, body: DecideIn, user: dict = Depends(_sales)):
    return inbox.reject(get_store(), user, req_id, body.reason)


@app.get("/api/whatsapp/setup")
def whatsapp_setup(user: dict = Depends(require())):
    store = get_store()
    biz = store.get("businesses", user["business_id"])
    if not biz.get("whatsapp_secret"):
        biz = store.update("businesses", biz["id"], dict(whatsapp_secret=inbox.new_secret()))
    return dict(number=biz.get("whatsapp"), secret=biz["whatsapp_secret"], path="/api/whatsapp/incoming")


@app.post("/api/whatsapp/incoming", include_in_schema=False)
def whatsapp_incoming(body: dict, x_wa_secret: str | None = Header(default=None)):
    """For a hosted WhatsApp relay later: POST {from, name, text} with the secret from Settings."""
    store = get_store()
    biz = next((b for b in store.select("businesses") if x_wa_secret and b.get("whatsapp_secret") == x_wa_secret), None)
    if not biz:
        raise HTTPException(401, "Unknown secret.")
    text = str(body.get("text") or "")[:3000]
    party = inbox.find_party_by_phone(store, biz["id"], str(body.get("from") or ""))
    items, unmatched = inbox.parse_order_text(store, biz["id"], text)
    note = ("Could not read: " + "; ".join(unmatched)) if unmatched else ""
    return inbox.create_request(store, biz["id"], source="whatsapp", party=party,
                                party_name=(party or {}).get("name") or str(body.get("name") or body.get("from") or ""),
                                items=items, note=note, raw_text=text)


@app.get("/api/customer-accounts")
def customer_accounts(user: dict = Depends(require())):
    store = get_store()
    parties = {p["id"]: p for p in store.select("parties", {"business_id": user["business_id"]})}
    return [{k: v for k, v in u.items() if k not in ("password_hash", "pin_hash")} | dict(party_name=(parties.get(u.get("party_id")) or {}).get("name"))
            for u in store.select("users", {"business_id": user["business_id"], "role": "customer"})]


@app.post("/api/customer-accounts")
def customer_account_create(body: CustomerAccountIn, user: dict = Depends(require())):
    return inbox.create_customer_account(get_store(), user, party_id=body.party_id, name=body.name, email=body.email,
                                         password=body.password, phone=body.phone)


@app.patch("/api/customer-accounts/{uid}")
def customer_account_patch(uid: str, body: UserPatch, user: dict = Depends(require())):
    store = get_store()
    row = store.get("users", uid)
    if not row or row["business_id"] != user["business_id"] or row["role"] != "customer":
        raise HTTPException(404, "Customer account not found.")
    if body.active is not None:
        store.update("users", uid, dict(active=body.active))
        services.trail(store, user, "update", "customer_account", uid, f"active={body.active}")
    return public_user(store.get("users", uid))


@app.post("/api/customer-accounts/{uid}/password")
def customer_account_password(uid: str, body: PasswordIn, user: dict = Depends(require())):
    store = get_store()
    row = store.get("users", uid)
    if not row or row["business_id"] != user["business_id"] or row["role"] != "customer":
        raise HTTPException(404, "Customer account not found.")
    store.update("users", uid, dict(password_hash=security.hash_secret(body.password)))
    services.trail(store, user, "reset_password", "customer_account", uid)
    return dict(ok=True)


# ------------------------------------------------------------------ customer portal (customers only)
class PortalLine(BaseModel):
    product_id: str
    quantity: float = Field(gt=0)


class PortalOrderIn(BaseModel):
    items: list[PortalLine] = Field(min_length=1)
    note: str = Field(default="", max_length=500)


class RuleIn(BaseModel):
    product_id: str
    min_qty: float = Field(default=0, ge=0)
    on_hand: float | None = Field(default=None, ge=0)
    restock_every: Literal["none", "weekly", "monthly"] = "none"
    restock_qty: float = Field(default=0, ge=0)


def portal_user(user: dict = Depends(any_user)) -> dict:
    if user["role"] != "customer" or not user.get("party_id"):
        raise HTTPException(403, "This area is for customer accounts.")
    return user


@app.get("/api/portal/home")
def portal_home(user: dict = Depends(portal_user)):
    store, bid, pid = get_store(), user["business_id"], user["party_id"]
    inbox.check_alerts(store, bid, pid)
    biz = store.get("businesses", bid)
    catalog = [dict(id=p["id"], name=p["name"], unit=p["unit"], price=commerce.price_for(store, bid, pid, p), available=p["current_stock"] > 0,
                    brand=p.get("brand_company"))
               for p in store.select("products", {"business_id": bid}, order_by="name") if p["product_type"] == "finished_good"]
    orders = [o for o in store.select("orders", {"business_id": bid, "party_id": pid}, order_by="created_at", desc=True, limit=60)
              if o["order_type"] == "sale_invoice"]
    reqs = [inbox.view(r) for r in store.select("order_requests", {"business_id": bid, "party_id": pid}, order_by="created_at", desc=True, limit=40)]
    rules = [inbox.rule_status(r) for r in store.select("customer_rules", {"party_id": pid})]
    return dict(
        business=dict(name=biz["business_name"], whatsapp=biz.get("whatsapp"), phone=biz.get("phone"), currency=biz["currency"]),
        customer=dict(name=(store.get("parties", pid) or {}).get("name"), user=user["full_name"]),
        catalog=catalog,
        orders=[{k: o[k] for k in ("id", "order_number", "created_at", "grand_total", "amount_paid", "status", "due_date")} for o in orders],
        balance=round(sum(o["grand_total"] - o["amount_paid"] for o in orders), 2),
        requests=reqs, rules=rules)


@app.post("/api/portal/orders")
def portal_order(body: PortalOrderIn, user: dict = Depends(portal_user)):
    store, bid = get_store(), user["business_id"]
    items = []
    for ln in body.items:
        p = store.get("products", ln.product_id)
        if not p or p["business_id"] != bid or p["product_type"] != "finished_good":
            raise HTTPException(400, "That product is not available.")
        items.append(dict(product_id=p["id"], product_name=p["name"], quantity=ln.quantity, unit_price=p["sale_price"]))
    party = store.get("parties", user["party_id"])
    return inbox.create_request(store, bid, source="portal", party=party, party_name=party["name"], items=items,
                                note=body.note, user_id=user["id"])


@app.get("/api/portal/orders/{order_id}")
def portal_order_detail(order_id: str, user: dict = Depends(portal_user)):
    o = services.order_with_items(get_store(), user["business_id"], order_id)
    if not o or o.get("party_id") != user["party_id"] or o["order_type"] != "sale_invoice":
        raise HTTPException(404, "Order not found.")
    return {k: v for k, v in o.items() if k not in ("created_by",)} | dict(items=[{k: i[k] for k in ("product_name", "quantity", "unit_price", "line_total", "tax_amount")} for i in o["items"]])


@app.put("/api/portal/rules")
def portal_rule(body: RuleIn, user: dict = Depends(portal_user)):
    store = get_store()
    try:
        row = inbox.save_rule(store, user["business_id"], user["party_id"], body.model_dump())
    except services.BusinessError as e:
        raise HTTPException(400, str(e)) from None
    inbox.check_alerts(store, user["business_id"], user["party_id"])
    return inbox.rule_status(store.get("customer_rules", row["id"]))


@app.delete("/api/portal/rules/{rule_id}")
def portal_rule_delete(rule_id: str, user: dict = Depends(portal_user)):
    store = get_store()
    r = store.get("customer_rules", rule_id)
    if not r or r["party_id"] != user["party_id"]:
        raise HTTPException(404, "Alert not found.")
    store.update("customer_rules", rule_id, dict(min_qty=0, restock_every="none", next_due=None, restock_qty=0))
    return dict(ok=True)


@app.get("/api/portal/notifications")
def portal_notifications(user: dict = Depends(portal_user)):
    rows = get_store().select("notifications", {"user_id": user["id"]}, order_by="created_at", desc=True, limit=40)
    return dict(items=rows, unread=sum(1 for r in rows if not r["is_read"]))


@app.post("/api/portal/notifications/read")
def portal_notifications_read(user: dict = Depends(portal_user)):
    store = get_store()
    for r in store.select("notifications", {"user_id": user["id"], "is_read": False}):
        store.update("notifications", r["id"], {"is_read": True})
    return dict(ok=True)


# ============================================ money reports, sales desk, purchasing
def _recurring_loop():
    import threading
    import time

    def loop():
        time.sleep(60)
        while True:
            try:
                st = get_store()
                for b in st.select("businesses"):
                    commerce.run_recurring(st, b["id"])
            except Exception:  # noqa: BLE001
                pass
            time.sleep(3600)
    threading.Thread(target=loop, daemon=True, name="recurring").start()


_start_recurring = _recurring_loop


@app.get("/api/reports/aging")
def report_aging(kind: Literal["receivable", "payable"] = "receivable", user: dict = Depends(require("finance_manager"))):
    return commerce.aging(get_store(), user["business_id"], kind)


@app.get("/api/reports/pnl")
def report_pnl(months: int = Query(default=12, ge=1, le=36), user: dict = Depends(vault_user)):
    return commerce.pnl(get_store(), user["business_id"], months)


@app.get("/api/reports/tax")
def report_tax(month: str = Query(pattern=r"^\d{4}-\d{2}$"), user: dict = Depends(vault_user)):
    return commerce.tax_report(get_store(), user["business_id"], month)


@app.get("/api/vault/expenses")
def vault_expenses(user: dict = Depends(vault_user)):
    return get_store().select("fixed_expenses", {"business_id": user["business_id"]}, order_by="billing_month", desc=True, limit=300)


class ExpenseFix(BaseModel):
    amount: float | None = Field(default=None, ge=0)
    units_consumed: float | None = Field(default=None, ge=0)
    category: str | None = None


@app.put("/api/vault/expenses/{expense_id}")
def vault_expense_fix(expense_id: str, body: ExpenseFix, user: dict = Depends(vault_user)):
    return commerce.correct_expense(get_store(), user, expense_id, body.model_dump())


@app.get("/api/parties/{party_id}/statement")
def party_statement(party_id: str, user: dict = Depends(require("finance_manager", "sales_staff"))):
    return commerce.statement(get_store(), user["business_id"], party_id)


class CustPriceIn(BaseModel):
    product_id: str
    price: float | None = None


@app.get("/api/parties/{party_id}/prices")
def party_prices(party_id: str, user: dict = Depends(require("sales_staff", "finance_manager"))):
    p = get_store().get("parties", party_id)
    if not p or p["business_id"] != user["business_id"]:
        raise HTTPException(404, "Customer not found.")
    return commerce.list_customer_prices(get_store(), user["business_id"], party_id)


@app.put("/api/parties/{party_id}/prices")
def party_price_set(party_id: str, body: CustPriceIn, user: dict = Depends(require("sales_staff", "finance_manager"))):
    services.trail(get_store(), user, "price", "customer_price", party_id, f"{body.product_id} {body.price}")
    return commerce.set_customer_price(get_store(), user["business_id"], party_id, body.product_id, body.price)


class QuoteIn(BaseModel):
    party_id: str | None = None
    party_name: str = ""
    items: list[LineIn] = Field(min_length=1)
    valid_days: int = Field(default=15, ge=1, le=365)
    notes: str = ""


_SALES_ROLES = ("sales_staff", "finance_manager")


@app.get("/api/quotations")
def quotes(user: dict = Depends(require(*_SALES_ROLES))):
    return [commerce.quote_view(q) for q in get_store().select("quotations", {"business_id": user["business_id"]}, order_by="created_at", desc=True, limit=200)]


@app.post("/api/quotations")
def quote_create(body: QuoteIn, user: dict = Depends(require(*_SALES_ROLES))):
    return commerce.create_quote(get_store(), user, party_id=body.party_id, party_name=body.party_name,
                                 items=[i.model_dump() for i in body.items], valid_days=body.valid_days, notes=body.notes)


@app.post("/api/quotations/{qid}/status")
def quote_status(qid: str, status: Literal["sent", "rejected"], user: dict = Depends(require(*_SALES_ROLES))):
    st = get_store()
    q = st.get("quotations", qid)
    if not q or q["business_id"] != user["business_id"]:
        raise HTTPException(404, "Quotation not found.")
    return commerce.quote_view(st.update("quotations", qid, dict(status=status)))


@app.post("/api/quotations/{qid}/convert")
def quote_convert(qid: str, user: dict = Depends(require(*_SALES_ROLES))):
    return commerce.convert_quote(get_store(), user, qid)


class RecurringIn(BaseModel):
    party_id: str
    items: list[LineIn] = Field(min_length=1)
    every: Literal["weekly", "monthly"] = "monthly"
    start: str | None = None


@app.get("/api/recurring")
def recurring_list(user: dict = Depends(require(*_SALES_ROLES))):
    return [dict(r, items=json.loads(r["items"])) for r in get_store().select("recurring_orders", {"business_id": user["business_id"]}, order_by="created_at", desc=True)]


@app.post("/api/recurring")
def recurring_create(body: RecurringIn, user: dict = Depends(require(*_SALES_ROLES))):
    r = commerce.create_recurring(get_store(), user, party_id=body.party_id, items=[i.model_dump() for i in body.items], every=body.every, start=body.start)
    return dict(r, items=json.loads(r["items"]))


@app.post("/api/recurring/{rid}/toggle")
def recurring_toggle(rid: str, user: dict = Depends(require(*_SALES_ROLES))):
    st = get_store()
    r = st.get("recurring_orders", rid)
    if not r or r["business_id"] != user["business_id"]:
        raise HTTPException(404, "Not found.")
    return st.update("recurring_orders", rid, dict(active=not r["active"]))


@app.post("/api/recurring/run")
def recurring_run(user: dict = Depends(require(*_SALES_ROLES))):
    return dict(created=commerce.run_recurring(get_store(), user["business_id"]))


class ReceiveIn(BaseModel):
    lines: list[dict]


@app.post("/api/orders/{order_id}/receive")
def order_receive(order_id: str, body: ReceiveIn, user: dict = Depends(require("warehouse_manager", "finance_manager"))):
    return commerce.receive_po(get_store(), user, order_id, body.lines)


@app.get("/api/products/{product_id}/price-history")
def product_price_history(product_id: str, user: dict = Depends(require("warehouse_manager", "finance_manager"))):
    return commerce.price_history(get_store(), user["business_id"], product_id)


@app.get("/api/stock/reorder")
def stock_reorder(user: dict = Depends(require("warehouse_manager", "finance_manager"))):
    return commerce.reorder_list(get_store(), user["business_id"])


# ============================================ HR (employees, attendance, payroll), dashboard, search, import
_HR = ("hr_manager",)


class HrEmployeeIn(BaseModel):
    full_name: str = Field(min_length=2)
    designation: str | None = None
    phone: str | None = None
    monthly_salary: float = Field(default=0, ge=0)
    join_date: str | None = None


class HrEmployeePatch(BaseModel):
    full_name: str | None = None
    designation: str | None = None
    phone: str | None = None
    monthly_salary: float | None = Field(default=None, ge=0)
    active: bool | None = None


class AttendanceIn(BaseModel):
    day: str
    entries: list[dict]


class PayrollAdjustIn(BaseModel):
    employee_id: str
    bonus: float = 0
    advance: float = 0
    note: str | None = None


@app.get("/api/hr/employees")
def hr_employees(user: dict = Depends(require(*_HR))):
    return get_store().select("hr_employees", {"business_id": user["business_id"]}, order_by="full_name")


@app.post("/api/hr/employees")
def hr_employee_add(body: HrEmployeeIn, user: dict = Depends(require(*_HR))):
    return hr.add_employee(get_store(), user, body.model_dump())


@app.patch("/api/hr/employees/{emp_id}")
def hr_employee_patch(emp_id: str, body: HrEmployeePatch, user: dict = Depends(require(*_HR))):
    return hr.update_employee(get_store(), user, emp_id, body.model_dump())


@app.get("/api/hr/attendance")
def hr_day(day: str = Query(pattern=r"^\d{4}-\d{2}-\d{2}$"), user: dict = Depends(require(*_HR))):
    return hr.day_sheet(get_store(), user["business_id"], day)


@app.post("/api/hr/attendance")
def hr_mark(body: AttendanceIn, user: dict = Depends(require(*_HR))):
    return dict(marked=hr.mark_day(get_store(), user, body.day, body.entries))


@app.get("/api/hr/attendance/summary")
def hr_summary(month: str = Query(pattern=r"^\d{4}-\d{2}$"), user: dict = Depends(require(*_HR))):
    return hr.month_summary(get_store(), user["business_id"], month)


@app.get("/api/hr/payroll")
def hr_payroll(month: str = Query(pattern=r"^\d{4}-\d{2}$"), user: dict = Depends(require(*_HR))):
    return hr.payroll_view(get_store(), user["business_id"], month)


@app.post("/api/hr/payroll/prepare")
def hr_payroll_prepare(month: str = Query(pattern=r"^\d{4}-\d{2}$"), user: dict = Depends(require(*_HR))):
    return hr.prepare_payroll(get_store(), user, month)


@app.post("/api/hr/payroll/adjust")
def hr_payroll_adjust(body: PayrollAdjustIn, month: str = Query(pattern=r"^\d{4}-\d{2}$"), user: dict = Depends(require(*_HR))):
    return hr.set_adjustment(get_store(), user, month, body.employee_id, body.bonus, body.advance, body.note)


@app.post("/api/hr/payroll/finalize")
def hr_payroll_finalize(month: str = Query(pattern=r"^\d{4}-\d{2}$"), user: dict = Depends(require(*_HR))):
    return hr.finalize(get_store(), user, month)


@app.get("/api/dashboard")
def dashboard(user: dict = Depends(current_user)):
    return insights.dashboard(get_store(), user)


@app.get("/api/search")
def global_search(q: str = Query(max_length=80), user: dict = Depends(current_user)):
    return insights.search(get_store(), user, q)


class ImportIn(BaseModel):
    rows: list[dict] = Field(max_length=2000)
    dry_run: bool = True
    mode: Literal["skip", "update"] = "skip"


@app.post("/api/import/{kind}")
def import_data(kind: Literal["products", "parties"], body: ImportIn, user: dict = Depends(require("warehouse_manager", "sales_staff"))):
    return insights.import_rows(get_store(), user, kind, body.rows, body.dry_run, body.mode)


class SalesImportIn(BaseModel):
    rows: list[dict] = Field(max_length=5000)
    dry_run: bool = True
    date_order: Literal["day", "month"] = "day"
    default_paid: Literal["full", "none"] = "full"
    create_missing: bool = True
    affect_stock: bool = False


@app.post("/api/import-sales")
def import_sales(body: SalesImportIn, user: dict = Depends(require("sales_staff", "finance_manager"))):
    """Past sales from Excel: grouped into invoices, dated, and stored oldest first. dry_run only previews."""
    from . import salesimport
    return salesimport.run(get_store(), user, body.rows, body.dry_run, dict(date_order=body.date_order, default_paid=body.default_paid, create_missing=body.create_missing, affect_stock=body.affect_stock))


@app.post("/api/import/{batch_id}/undo")
def undo_import(batch_id: str, user: dict = Depends(require("warehouse_manager", "sales_staff", "finance_manager"))):
    return insights.undo_import(get_store(), user, batch_id)


# ================================================================ error monitor
@app.post("/api/errors")
def report_error(body: ErrorIn, user: dict = Depends(current_user)):
    get_store().insert("app_errors", dict(business_id=user["business_id"], **body.model_dump()))
    return dict(ok=True)


@app.get("/api/errors")
def list_errors(user: dict = Depends(vault_user)):
    return get_store().select("app_errors", {"business_id": user["business_id"]}, order_by="created_at", desc=True, limit=100)


# ============================================ finance tools: bank, forecast, bills, reminders, budgets, credit
_FIN = ("finance_manager",)


class BankImportIn(BaseModel):
    csv_text: str | None = None
    rows: list[dict] | None = None


class BankSetIn(BaseModel):
    action: Literal["match", "unmatch", "ignore"]
    payment_id: str | None = None


@app.get("/api/bank")
def bank_get(user: dict = Depends(require(*_FIN))):
    return money.bank_view(get_store(), user["business_id"])


@app.post("/api/bank/import")
def bank_import(body: BankImportIn, user: dict = Depends(require(*_FIN))):
    rows = body.rows if body.rows is not None else money.parse_statement_csv(body.csv_text or "")
    return money.bank_import(get_store(), user, rows)


@app.post("/api/bank/auto-match")
def bank_auto(user: dict = Depends(require(*_FIN))):
    return dict(matched=money.bank_auto_match(get_store(), user["business_id"]))


@app.post("/api/bank/{line_id}")
def bank_line(line_id: str, body: BankSetIn, user: dict = Depends(require(*_FIN))):
    return money.bank_set(get_store(), user, line_id, body.action, body.payment_id)


@app.get("/api/reports/cashflow")
def cashflow(days: int = Query(default=90, ge=14, le=180), user: dict = Depends(require(*_FIN))):
    """Without salaries and overheads: finance staff never see those. The vault version includes them."""
    return money.cash_forecast(get_store(), user["business_id"], days, False)


@app.get("/api/vault/cashflow")
def vault_cashflow(days: int = Query(default=90, ge=14, le=180), user: dict = Depends(vault_user)):
    return money.cash_forecast(get_store(), user["business_id"], days, True)


class BillIn(BaseModel):
    party_name: str = Field(min_length=2)
    bill_number: str | None = None
    amount: float = Field(gt=0)
    bill_date: str | None = None
    due_date: str | None = None
    note: str | None = None


class BillPayIn(BaseModel):
    amount: float = Field(gt=0)
    method: Literal["cash", "bank_transfer", "cheque"] = "bank_transfer"


@app.get("/api/bills")
def bills_get(status: Literal["open", "paid", "all"] = "open", user: dict = Depends(require(*_FIN))):
    return money.bills_list(get_store(), user["business_id"], status)


@app.post("/api/bills")
def bills_add(body: BillIn, user: dict = Depends(require(*_FIN))):
    return money.bill_create(get_store(), user, **body.model_dump())


@app.post("/api/bills/{bill_id}/pay")
def bills_pay(bill_id: str, body: BillPayIn, user: dict = Depends(require(*_FIN))):
    return money.bill_pay(get_store(), user, bill_id, body.amount, body.method)


@app.get("/api/bills/due")
def bills_due(days: int = Query(default=7, ge=0, le=60), user: dict = Depends(require(*_FIN))):
    return money.pay_this_week(get_store(), user["business_id"], days)


@app.get("/api/reminders")
def reminders_get(user: dict = Depends(require("finance_manager", "sales_staff"))):
    return money.reminders(get_store(), user["business_id"])


class ReminderLogIn(BaseModel):
    party_id: str
    channel: Literal["whatsapp", "email", "call"] = "whatsapp"


@app.post("/api/reminders/sent")
def reminders_sent(body: ReminderLogIn, user: dict = Depends(require("finance_manager", "sales_staff"))):
    return money.reminder_log(get_store(), user, body.party_id, body.channel)


class BudgetIn(BaseModel):
    category: str = Field(min_length=2)
    monthly_limit: float = Field(ge=0)


@app.get("/api/vault/budgets")
def budgets_get(month: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}$"), user: dict = Depends(vault_user)):
    return money.budget_status(get_store(), user["business_id"], month)


@app.put("/api/vault/budgets")
def budgets_put(body: BudgetIn, user: dict = Depends(vault_user)):
    money.budget_set(get_store(), user, body.category, body.monthly_limit)
    return money.budget_status(get_store(), user["business_id"])


@app.get("/api/parties/{party_id}/credit")
def party_credit(party_id: str, user: dict = Depends(require("sales_staff", "finance_manager"))):
    store = get_store()
    p = store.get("parties", party_id)
    if not p or p["business_id"] != user["business_id"]:
        raise HTTPException(404, "Party not found.")
    return services.credit_status(store, user["business_id"], p)


@app.get("/api/credit/overview")
def credit_overview(user: dict = Depends(require("sales_staff", "finance_manager"))):
    store, bid = get_store(), user["business_id"]
    rows = []
    for p in store.select("parties", {"business_id": bid, "party_type": "customer"}, order_by="name"):
        st = services.credit_status(store, bid, p)
        if st["owed"] > 0 or st["limit"] > 0:
            rows.append(dict(party_id=p["id"], name=p["name"], **st, over=st["limit"] > 0 and st["owed"] > st["limit"]))
    rows.sort(key=lambda r: (not r["over"], -r["owed"]))
    return rows


# ============================================ inventory tools
_WH = ("warehouse_manager",)


class WarehouseIn(BaseModel):
    name: str | None = None
    active: bool | None = None
    make_default: bool = False


class TransferIn(BaseModel):
    product_id: str
    from_id: str
    to_id: str
    quantity: float = Field(gt=0)
    note: str = ""


class DamageIn(BaseModel):
    product_id: str
    quantity: float = Field(gt=0)
    from_id: str | None = None
    reason: str = Field(min_length=2)


class ResolveIn(BaseModel):
    product_id: str
    quantity: float = Field(gt=0)
    action: Literal["restock", "write_off", "return_to_supplier"]
    to_id: str | None = None
    note: str = ""


class CountStartIn(BaseModel):
    warehouse_id: str | None = None
    note: str = ""


class CountSetIn(BaseModel):
    entries: list[dict]


class ScanIn(BaseModel):
    code: str = Field(min_length=1)
    quantity: float = 1


class ExpiryIn(BaseModel):
    product_id: str
    batch: str
    expiry_date: str | None = None
    mfg_date: str | None = None


@app.get("/api/warehouses")
def warehouses_get(user: dict = Depends(current_user)):
    return stock.warehouses_view(get_store(), user["business_id"])


@app.post("/api/warehouses")
def warehouses_add(body: WarehouseIn, user: dict = Depends(require(*_WH))):
    return stock.warehouse_save(get_store(), user, None, body.name, None)


@app.patch("/api/warehouses/{wid}")
def warehouses_edit(wid: str, body: WarehouseIn, user: dict = Depends(require(*_WH))):
    return stock.warehouse_save(get_store(), user, wid, body.name, body.active, body.make_default)


@app.get("/api/warehouses/{wid}/stock")
def warehouses_stock(wid: str, user: dict = Depends(current_user)):
    return stock.warehouse_stock(get_store(), user["business_id"], wid)


@app.post("/api/stock/transfer")
def stock_transfer(body: TransferIn, user: dict = Depends(require(*_WH))):
    return stock.transfer(get_store(), user, body.product_id, body.from_id, body.to_id, body.quantity, body.note)


@app.get("/api/stock/damaged")
def stock_damaged(user: dict = Depends(current_user)):
    return stock.damaged_bin(get_store(), user["business_id"])


@app.post("/api/stock/damaged")
def stock_mark_damaged(body: DamageIn, user: dict = Depends(require(*_WH))):
    return stock.mark_damaged(get_store(), user, body.product_id, body.quantity, body.from_id, body.reason)


@app.post("/api/stock/damaged/resolve")
def stock_resolve_damaged(body: ResolveIn, user: dict = Depends(require(*_WH))):
    return stock.resolve_damaged(get_store(), user, body.product_id, body.quantity, body.action, body.to_id, body.note)


@app.get("/api/stock/counts")
def counts_get(user: dict = Depends(require(*_WH))):
    return stock.counts_list(get_store(), user["business_id"])


@app.post("/api/stock/counts")
def counts_start(body: CountStartIn, user: dict = Depends(require(*_WH))):
    return stock.count_start(get_store(), user, body.warehouse_id, body.note)


@app.get("/api/stock/counts/{count_id}")
def counts_one(count_id: str, user: dict = Depends(require(*_WH))):
    return stock.count_view(get_store(), user["business_id"], count_id)


@app.put("/api/stock/counts/{count_id}")
def counts_set(count_id: str, body: CountSetIn, user: dict = Depends(require(*_WH))):
    return stock.count_set(get_store(), user, count_id, body.entries)


@app.post("/api/stock/counts/{count_id}/scan")
def counts_scan(count_id: str, body: ScanIn, user: dict = Depends(require(*_WH))):
    return stock.count_scan(get_store(), user, count_id, body.code, body.quantity)


@app.post("/api/stock/counts/{count_id}/post")
def counts_post(count_id: str, user: dict = Depends(require(*_WH))):
    return stock.count_post(get_store(), user, count_id)


@app.post("/api/stock/counts/{count_id}/cancel")
def counts_cancel(count_id: str, user: dict = Depends(require(*_WH))):
    return stock.count_cancel(get_store(), user, count_id)


@app.get("/api/scan/{code}")
def scan_lookup(code: str, user: dict = Depends(current_user)):
    """A scanned barcode (or typed code) -> the product, its price and where it is stored."""
    store, bid = get_store(), user["business_id"]
    code = code.strip()
    p = next((x for x in store.select("products", {"business_id": bid}) if (x.get("barcode") or "").strip() == code), None)
    if not p:
        raise HTTPException(404, f"No product has the barcode {code}.")
    whs, _, qty = stock._levels(store, bid)
    return dict(id=p["id"], name=p["name"], unit=p["unit"], type=p["product_type"], sale_price=p["sale_price"], cost_price=p["cost_price"],
                stock=p["current_stock"], barcode=p["barcode"],
                where=[dict(warehouse=whs[w]["name"], quantity=q) for (pid, w), q in qty.items() if pid == p["id"] and q > 0.0001])


@app.get("/api/stock/expiry")
def stock_expiry(days: int = Query(default=60, ge=1, le=365), user: dict = Depends(current_user)):
    return stock.expiry_report(get_store(), user["business_id"], days)


@app.get("/api/products/{product_id}/batches")
def product_batches(product_id: str, user: dict = Depends(current_user)):
    return stock.batch_list(get_store(), user["business_id"], product_id)


@app.put("/api/stock/expiry")
def stock_set_expiry(body: ExpiryIn, user: dict = Depends(require(*_WH))):
    return stock.batch_set_expiry(get_store(), user, body.product_id, body.batch, body.expiry_date, body.mfg_date)


@app.get("/api/stock/costing")
def stock_costing(raw_change: float = Query(default=0, ge=-50, le=200), user: dict = Depends(require("warehouse_manager", "finance_manager"))):
    return stock.costing(get_store(), user["business_id"], raw_change)


@app.get("/api/stock/slow")
def stock_slow(days: int = Query(default=60, ge=7, le=365), user: dict = Depends(require("warehouse_manager", "finance_manager"))):
    return stock.slow_stock(get_store(), user["business_id"], days)


@app.get("/api/stock/smart-reorder")
def stock_smart(cover_days: int = Query(default=30, ge=7, le=180), all: bool = False,
                user: dict = Depends(require("warehouse_manager", "finance_manager"))):
    return stock.smart_reorder(get_store(), user["business_id"], cover_days, all)


@app.get("/api/suppliers/ratings")
def suppliers_ratings(user: dict = Depends(require("warehouse_manager", "finance_manager"))):
    return stock.supplier_ratings(get_store(), user["business_id"])


def _watchers_loop():
    import threading
    import time

    def loop():
        time.sleep(90)
        while True:
            try:
                st = get_store()
                for b in st.select("businesses"):
                    money.bills_check_due(st, b["id"])
                    stock.check_expiry(st, b["id"])
            except Exception:  # noqa: BLE001
                pass
            time.sleep(3600)
    threading.Thread(target=loop, daemon=True, name="watchers").start()


_start_watchers = _watchers_loop


# ============================================================ Apricot One extras
@app.get("/api/reports/balance-sheet")
def balance_sheet(user: dict = Depends(require("finance_manager"))):
    return apricot.balance_sheet(get_store(), user["business_id"])


@app.get("/api/reports/profit")
def profit_report(by: Literal["customer", "item"] = "customer", start: str | None = None, end: str | None = None,
                  user: dict = Depends(require("finance_manager"))):
    return apricot.profit_report(get_store(), user["business_id"], by, start, end)


@app.get("/api/setup")
def setup_status(user: dict = Depends(current_user)):
    return apricot.setup_status(get_store(), user["business_id"])


class AskIn(BaseModel):
    question: str = Field(max_length=300)


@app.post("/api/assistant/ask")
def assistant_ask(body: AskIn, user: dict = Depends(current_user)):
    return apricot.ask(get_store(), user, body.question)



class CoachAskIn(BaseModel):
    question: str = Field(max_length=300)
    route: str = Field(default="", max_length=40)


class CoachLogIn(BaseModel):
    question: str = Field(max_length=300)
    route: str = Field(default="", max_length=40)
    answered: bool = False


class CoachTeachIn(BaseModel):
    question: str = Field(max_length=300)
    answer: str = Field(max_length=1500)
    route: str = Field(default="", max_length=40)
    from_id: str = Field(default="", max_length=64)


@app.post("/api/coach/ask")
def coach_ask(body: CoachAskIn, user: dict = Depends(current_user)):
    """Answers taught by the owner, then customer questions, then the numbers assistant. kind=none means the coach's own playbook should answer."""
    st = get_store()
    r = coach.answer(st, user, body.question, body.route)
    if r["kind"] == "none" and any(re.search(rx, body.question.lower()) for _, rx in apricot.INTENTS):
        d = apricot.ask(st, user, body.question)
        if d.get("rows") or "access" not in (d.get("answer") or ""):
            r = dict(d, kind="data")
    return r


@app.post("/api/coach/log")
def coach_log(body: CoachLogIn, user: dict = Depends(current_user)):
    if user.get("email") != DEMO_EMAIL:
        coach.log_question(get_store(), user, body.question, body.route, body.answered)
    return dict(ok=True)


@app.get("/api/coach/learned")
def coach_learned(user: dict = Depends(current_user)):
    return coach.summary(get_store(), user["business_id"])


@app.post("/api/coach/teach")
def coach_teach(body: CoachTeachIn, user: dict = Depends(require("co_ceo"))):
    try:
        return coach.teach(get_store(), user, body.question, body.answer, body.route, body.from_id)
    except services.BusinessError as e:
        raise HTTPException(400, str(e)) from None


@app.delete("/api/coach/taught/{tid}")
def coach_forget(tid: str, user: dict = Depends(require("co_ceo"))):
    st = get_store(); r = st.get("coach_taught", tid)
    if not r or r["business_id"] != user["business_id"]:
        raise HTTPException(404, "Not found")
    st.delete("coach_taught", tid)
    return dict(ok=True)


class OpeningIn(BaseModel):
    as_of: str
    stock: list[dict] = Field(default_factory=list, max_length=2000)
    customers: list[dict] = Field(default_factory=list, max_length=2000)
    suppliers: list[dict] = Field(default_factory=list, max_length=2000)


@app.post("/api/opening-balances")
def opening_balances(body: OpeningIn, user: dict = Depends(require("finance_manager"))):
    return apricot.opening_balances(get_store(), user, body.stock, body.customers, body.suppliers, body.as_of)


class BulkIn(BaseModel):
    ids: list[str] = Field(max_length=2000)
    set_price: float | None = Field(default=None, ge=0)
    price_percent: float | None = Field(default=None, ge=-90, le=500)
    set_min: float | None = Field(default=None, ge=0)
    set_unit: str | None = Field(default=None, max_length=20)


@app.post("/api/products/bulk")
def products_bulk(body: BulkIn, user: dict = Depends(require("warehouse_manager"))):
    return apricot.bulk_edit(get_store(), user, body.ids, body.set_price, body.price_percent, body.set_min, body.set_unit)


@app.get("/api/reports/daily-close")
def daily_close(day: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"), user: dict = Depends(require("finance_manager"))):
    return apricot.daily_close(get_store(), user["business_id"], day or date.today().isoformat())


class ActivityIn(BaseModel):
    title: str = Field(min_length=2, max_length=200)
    due_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    party_name: str | None = Field(default=None, max_length=120)


@app.get("/api/activities")
def activities(user: dict = Depends(current_user)):
    return apricot.activity_list(get_store(), user["business_id"])


@app.post("/api/activities")
def add_activity(body: ActivityIn, user: dict = Depends(current_user)):
    return get_store().insert("activities", dict(business_id=user["business_id"], created_by=user["id"], **body.model_dump()))


@app.post("/api/activities/{activity_id}/done")
def finish_activity(activity_id: str, user: dict = Depends(current_user)):
    st = get_store()
    a = st.get("activities", activity_id)
    if not a or a["business_id"] != user["business_id"]:
        raise HTTPException(404, "Follow-up not found.")
    return st.update("activities", activity_id, dict(done=True))


@app.get("/api/customers/last-invoice")
def customer_last_invoice(name: str = Query(max_length=120), user: dict = Depends(current_user)):
    return apricot.last_invoice(get_store(), user["business_id"], name)


class CopyIn(BaseModel):
    folder: str = Field(min_length=2, max_length=300)


@app.post("/api/backup/copy")
def backup_copy(body: CopyIn, user: dict = Depends(require())):
    """Make a fresh backup and copy it to a folder you choose, for example a USB drive or a Google Drive folder."""
    import shutil
    from pathlib import Path as _P
    st = get_store()
    if not hasattr(st, "path"):
        raise HTTPException(400, "Backups are only available for the local database.")
    dest = _P(body.folder).expanduser()
    if not dest.is_dir():
        raise HTTPException(400, "That folder does not exist. Plug in the drive or pick an existing folder.")
    src = backup.backup_now(st.path)
    try:
        shutil.copy2(src, dest / _P(src).name)
    except OSError as e:
        raise HTTPException(400, f"Could not write to that folder: {e.strerror or e}") from None
    return dict(file=str(dest / _P(src).name))


# ---- packaged desktop build: serve the built web app from the same server ----
import os as _os  # noqa: E402
from pathlib import Path as _Path  # noqa: E402

_static = _os.environ.get("SC_STATIC_DIR", "")
if _static and (_Path(_static) / "index.html").exists():
    from fastapi.staticfiles import StaticFiles  # noqa: E402

    app.mount("/", StaticFiles(directory=_static, html=True), name="web")
