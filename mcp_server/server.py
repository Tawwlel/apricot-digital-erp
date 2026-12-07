"""MCP server for the SupplyChain SaaS.

Lets any MCP client (Claude Desktop, Claude Code, other agents) operate the
business through the same REST API, roles and PIN vault as the app. It never
touches the database directly, so every rule and audit trail still applies.

Environment variables:
  SC_API_URL    default http://127.0.0.1:8000
  SC_EMAIL      login email of the user the tools act as
  SC_PASSWORD   that user's password
  SC_PIN        optional - the Co-CEO 2FA PIN; without it vault tools are refused
"""
from __future__ import annotations

import os
from typing import Literal

import httpx
from mcp.server.fastmcp import FastMCP

API = os.environ.get("SC_API_URL", "http://127.0.0.1:8000").rstrip("/")
mcp = FastMCP("supplychain-saas")


class _Session:
    token: str | None = None
    vault: str | None = None


S = _Session()


def _client() -> httpx.Client:
    return httpx.Client(base_url=API, timeout=120)


def _call(method: str, path: str, *, vault: bool = False, **kw):
    """Call the API, signing in (and unlocking the vault) automatically."""
    for attempt in (1, 2):
        with _client() as c:
            if not S.token:
                email, password = os.environ.get("SC_EMAIL"), os.environ.get("SC_PASSWORD")
                if not email or not password:
                    raise RuntimeError("Set SC_EMAIL and SC_PASSWORD for the MCP server.")
                r = c.post("/api/auth/login", json={"email": email, "password": password})
                if r.status_code != 200:
                    raise RuntimeError(r.json().get("detail", "Login failed"))
                S.token = r.json()["token"]
            headers = {"Authorization": f"Bearer {S.token}"}
            if vault:
                if not S.vault:
                    pin = os.environ.get("SC_PIN")
                    if not pin:
                        raise RuntimeError("This tool needs the CEO vault. Set SC_PIN for a Co-CEO user.")
                    r = c.post("/api/vault/unlock", json={"pin": pin}, headers=headers)
                    if r.status_code != 200:
                        raise RuntimeError(r.json().get("detail", "Vault unlock failed"))
                    S.vault = r.json()["vault_token"]
                headers["X-Vault-Token"] = S.vault
            r = c.request(method, path, headers=headers, **kw)
        if r.status_code in (401, 423) and attempt == 1:  # token expired: sign in again
            S.token = S.vault = None
            continue
        if r.status_code >= 400:
            try:
                detail = r.json().get("detail", r.text)
            except ValueError:
                detail = r.text
            raise RuntimeError(f"{r.status_code}: {detail}")
        return r.json()


def _find_product(name: str) -> dict:
    products = _call("GET", "/api/products")
    hits = [p for p in products if name.lower() in p["name"].lower()]
    if not hits:
        raise RuntimeError(f"No product matches '{name}'. Known: {', '.join(p['name'] for p in products)}")
    exact = [p for p in hits if p["name"].lower() == name.lower()]
    return (exact or hits)[0]


# ------------------------------------------------------------------ read tools
@mcp.tool()
def health() -> dict:
    """Check the API is up and which storage / agent mode it runs in."""
    return _call("GET", "/api/health")


@mcp.tool()
def list_products(low_stock_only: bool = False) -> list[dict]:
    """List products with stock, minimum level, rack and last order details."""
    rows = _call("GET", "/api/products")
    if low_stock_only:
        rows = [p for p in rows if p["current_stock"] <= p["moq_threshold"]]
    return [{k: p[k] for k in ("name", "product_type", "unit", "current_stock", "moq_threshold", "cost_price",
                               "sale_price", "warehouse_rack", "last_order_rate", "last_supplier_name")} for p in rows]


@mcp.tool()
def last_order_info(product_name: str) -> dict:
    """The 'Last Order Pop-up': last date, quantity, rate and supplier for a product."""
    return _call("GET", f"/api/products/{_find_product(product_name)['id']}/last-order")


@mcp.tool()
def list_orders(order_type: Literal["sale_invoice", "purchase_order", "rfq_quote"] | None = None,
                limit: int = 20) -> list[dict]:
    """Recent orders, newest first. Shows number, partner, totals, balance and status."""
    rows = _call("GET", "/api/orders", params={"order_type": order_type, "limit": limit} if order_type else {"limit": limit})
    return [dict(order_number=o["order_number"], type=o["order_type"], partner=o["partner_name"],
                 batch=o["batch_serial_number"], total=o["grand_total"],
                 balance=round(o["grand_total"] - o["amount_paid"], 2), status=o["status"],
                 date=o["created_at"][:10]) for o in rows]


@mcp.tool()
def warehouse_overview() -> dict:
    """Raw materials and finished goods with stock, racks and remaining quantity per batch."""
    return _call("GET", "/api/warehouse/overview")


@mcp.tool()
def trace_batch(batch_serial_number: str) -> dict:
    """Which supplier a batch was bought from and which customers received it."""
    return _call("GET", f"/api/warehouse/trace/{batch_serial_number}")


@mcp.tool()
def finance_summary() -> dict:
    """Receivables, payables, cash/bank/cheque balances and overdue count (no expenses or profit)."""
    s = _call("GET", "/api/finance/summary")
    s["open_invoices"] = len(s["open_invoices"])
    return s


# ------------------------------------------------------------------ action tools
@mcp.tool()
def create_quick_deal(order_type: Literal["sale_invoice", "purchase_order", "rfq_quote"], partner_name: str,
                      product_name: str, quantity: float, unit_price: float,
                      logistics_type: Literal["in_house", "outsourced", "none"] = "none", logistics_cost: float = 0,
                      payment_method: Literal["cash", "bank_transfer", "cheque", "credit"] = "cash",
                      amount_paid: float | None = None, partner_location: str | None = None) -> dict:
    """Create a sale invoice, purchase order or RFQ quote for one product. Updates stock and batch tracking."""
    p = _find_product(product_name)
    o = _call("POST", "/api/orders", json=dict(
        order_type=order_type, partner_name=partner_name, partner_location=partner_location,
        items=[dict(product_id=p["id"], quantity=quantity, unit_price=unit_price)],
        logistics_type=logistics_type, logistics_cost=logistics_cost, payment_method=payment_method,
        amount_paid=amount_paid))
    return dict(order_number=o["order_number"], batch=o["batch_serial_number"], grand_total=o["grand_total"],
                amount_paid=o["amount_paid"], status=o["status"])


@mcp.tool()
def record_software_error(message: str, context: str = "") -> dict:
    """Report a software error so the Software Error Monitor bot can group and flag repeats."""
    return _call("POST", "/api/errors", json=dict(source="agent", message=message, context=context))


# ------------------------------------------------------------------ agent tools
@mcp.tool()
def run_audits() -> dict:
    """Run all audit bots (procurement, warehouse, sales, logistics/finance, software errors). Co-CEO only."""
    r = _call("POST", "/api/crew/run-audits")
    return dict(total_new=r["total_new"], bots=r["bots"],
                new_findings=[f"[{f['severity']}] {f['title']}" for f in r["new_findings"]])


@mcp.tool()
def run_operations() -> dict:
    """Run the Procurement & Bidding worker (RFQ drafts, quote comparison) and the daily executive digest. Co-CEO only."""
    r = _call("POST", "/api/crew/run-operations")
    return dict(low_stock=[dict(product=i["product"], stock=i["stock"], recommendation=i["recommendation"])
                           for i in r["procurement"]["items"]], digest=r["digest"]["narrative"])


# ------------------------------------------------------------------ vault tools
@mcp.tool()
def list_alerts(status: Literal["open", "frozen", "resolved"] = "open") -> list[dict]:
    """Audit and agent alerts, most severe first. Needs the CEO vault (SC_PIN)."""
    rows = _call("GET", "/api/alerts", vault=True, params={"status": status})
    return [dict(id=a["id"], severity=a["severity"], agent=a["agent_name"], title=a["title"],
                 detail=a["action_taken_or_finding"][:600], order_id=a.get("related_order_id")) for a in rows]


@mcp.tool()
def resolve_alert(alert_id: str) -> dict:
    """Mark an alert as resolved (it will not be raised again). Needs the CEO vault."""
    return _call("POST", f"/api/alerts/{alert_id}/resolve", vault=True)


@mcp.tool()
def freeze_order_for_alert(alert_id: str) -> dict:
    """[Freeze Order]: freeze the order behind an alert and mark the alert frozen. Needs the CEO vault."""
    return _call("POST", f"/api/alerts/{alert_id}/freeze", vault=True)


@mcp.tool()
def explain_alert(alert_id: str) -> dict:
    """Plain-English explanation and three next steps for an alert. Needs the CEO vault."""
    return _call("POST", f"/api/alerts/{alert_id}/explain", vault=True)


@mcp.tool()
def vault_overview() -> dict:
    """Net profit, expense breakdown and electricity trend. Needs the CEO vault."""
    return _call("GET", "/api/vault/overview", vault=True)


if __name__ == "__main__":
    mcp.run()
