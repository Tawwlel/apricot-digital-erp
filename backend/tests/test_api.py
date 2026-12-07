import pytest
from fastapi.testclient import TestClient

from app import store as store_mod
from app.main import app


@pytest.fixture()
def client(tmp_path):
    store_mod.set_store(store_mod.SqliteStore(str(tmp_path / "t.db")))
    yield TestClient(app, raise_server_exceptions=False)
    store_mod.set_store(None)


def onboard(client, mode="demo", email="ceo@x.com"):
    r = client.post("/api/onboarding", json=dict(
        business_name="Demo Textiles", business_role="manufacturer", size_mode="small", founders_count=2,
        owner_name="Owner One", email=email, password="supersecret1", pin="4321", mode=mode))
    assert r.status_code == 200, r.text
    return r.json()


def H(token, vault=None):
    h = {"Authorization": f"Bearer {token}"}
    if vault:
        h["X-Vault-Token"] = vault
    return h


def unlock(client, token, pin="4321"):
    r = client.post("/api/vault/unlock", json={"pin": pin}, headers=H(token))
    return r


def test_health_and_fresh_start(client):
    assert client.get("/api/health").json()["storage"] == "sqlite"
    data = onboard(client, "fresh")
    assert "demo" not in data
    assert client.get("/api/products", headers=H(data["token"])).json() == []


def test_duplicate_email_and_weak_password(client):
    onboard(client, "fresh")
    r = client.post("/api/onboarding", json=dict(
        business_name="Bb", business_role="supplier", owner_name="Bo", email="ceo@x.com",
        password="supersecret1", pin="1234"))
    assert r.status_code == 409
    r = client.post("/api/onboarding", json=dict(
        business_name="Bb", business_role="supplier", owner_name="Bo", email="b@x.com", password="short", pin="1234"))
    assert r.status_code == 422


def test_login_throttle(client):
    onboard(client, "fresh")
    for _ in range(5):
        assert client.post("/api/auth/login", json=dict(email="ceo@x.com", password="bad")).status_code == 401
    assert client.post("/api/auth/login", json=dict(email="ceo@x.com", password="supersecret1")).status_code == 429


def test_vault_requires_pin(client):
    token = onboard(client, "fresh")["token"]
    assert client.get("/api/vault/overview", headers=H(token)).status_code == 423
    assert unlock(client, token, "0000").status_code == 401
    vt = unlock(client, token).json()["vault_token"]
    assert client.get("/api/vault/overview", headers=H(token, vt)).status_code == 200


def test_demo_audits_find_every_planted_problem(client):
    data = onboard(client, "demo")
    token = data["token"]
    r = client.post("/api/crew/run-audits", headers=H(token))
    assert r.status_code == 200, r.text
    vt = unlock(client, token).json()["vault_token"]
    alerts = client.get("/api/alerts", headers=H(token, vt)).json()
    titles = " | ".join(a["title"] for a in alerts)
    assert "Price spike on Cotton Yarn" in titles
    assert "Sold below cost: T-Shirt Basic" in titles
    assert "Overdue payment: Export House" in titles
    assert "Overdue payment: Retail Hub" in titles
    assert "Logistics cost spike" in titles
    assert "Electricity bill spike" in titles
    assert "Fuel bill spike" in titles
    assert "High wastage: Cotton Yarn" in titles
    assert "Stock mismatch: Polyester Fabric" in titles
    assert "Repeated frontend error" in titles
    # 60-day overdue is critical, 15-day overdue is a warning
    export = next(a for a in alerts if a["title"].startswith("Overdue payment: Export House"))
    retail = next(a for a in alerts if a["title"].startswith("Overdue payment: Retail Hub"))
    assert export["severity"] == "critical" and retail["severity"] == "warning"
    # running again must not duplicate anything
    again = client.post("/api/crew/run-audits", headers=H(token)).json()
    assert again["total_new"] == 0
    # electricity bill got flagged
    ov = client.get("/api/vault/overview", headers=H(token, vt)).json()
    assert any(m["flagged"] for m in ov["electricity_by_month"])


def test_clean_business_has_no_findings(client):
    token = onboard(client, "fresh")["token"]
    r = client.post("/api/crew/run-audits", headers=H(token)).json()
    assert r["total_new"] == 0


def test_freeze_and_resolve(client):
    token = onboard(client, "demo")["token"]
    client.post("/api/crew/run-audits", headers=H(token))
    vt = unlock(client, token).json()["vault_token"]
    alerts = client.get("/api/alerts", headers=H(token, vt)).json()
    below = next(a for a in alerts if a["title"].startswith("Sold below cost"))
    assert client.post(f"/api/alerts/{below['id']}/freeze", headers=H(token, vt)).json()["status"] == "frozen"
    assert client.get(f"/api/orders/{below['related_order_id']}", headers=H(token)).json()["status"] == "frozen"
    spike = next(a for a in alerts if a["title"].startswith("Price spike"))
    assert client.post(f"/api/alerts/{spike['id']}/resolve", headers=H(token, vt)).json()["status"] == "resolved"
    # resolved findings are not raised again
    assert client.post("/api/crew/run-audits", headers=H(token)).json()["total_new"] == 0


def test_quick_deal_flow_and_batch_tracing(client):
    token = onboard(client, "fresh")["token"]
    p = client.post("/api/products", headers=H(token), json=dict(
        product_type="finished_good", name="Widget", unit="units", moq_threshold=5, sale_price=100)).json()
    po = client.post("/api/orders", headers=H(token), json=dict(
        order_type="purchase_order", partner_name="Acme Supply", partner_location="Karachi",
        items=[dict(product_id=p["id"], quantity=100, unit_price=50)],
        logistics_type="outsourced", logistics_cost=500, payment_method="bank_transfer"))
    assert po.status_code == 200, po.text
    po = po.json()
    assert po["grand_total"] == 5500 and po["batch_serial_number"].startswith("BATCH-")
    prod = client.get("/api/products", headers=H(token)).json()[0]
    assert prod["current_stock"] == 100 and prod["last_order_rate"] == 50 and prod["last_supplier_name"] == "Acme Supply"
    info = client.get(f"/api/products/{p['id']}/last-order", headers=H(token)).json()
    assert info["last_qty"] == 100 and info["last_rate"] == 50
    sale = client.post("/api/orders", headers=H(token), json=dict(
        order_type="sale_invoice", partner_name="Buyer Co",
        items=[dict(product_id=p["id"], quantity=40, unit_price=90)], payment_method="credit", amount_paid=1000))
    assert sale.status_code == 200, sale.text
    sale = sale.json()
    assert sale["items"][0]["source_batch"] == po["batch_serial_number"]
    assert sale["amount_paid"] == 1000 and sale["due_date"]
    trace = client.get(f"/api/warehouse/trace/{po['batch_serial_number']}", headers=H(token)).json()
    assert trace["bought_from"] == ["Acme Supply"]
    assert trace["sold_to"][0]["customer"] == "Buyer Co" and trace["remaining"] == 60


def test_deal_validation(client):
    token = onboard(client, "fresh")["token"]
    p = client.post("/api/products", headers=H(token), json=dict(
        product_type="finished_good", name="W", opening_stock=5)).json()
    def sale(qty, price):
        return client.post("/api/orders", headers=H(token), json=dict(
            order_type="sale_invoice", partner_name="X", items=[dict(product_id=p["id"], quantity=qty, unit_price=price)]))
    assert "Not enough stock" in sale(10, 5).json()["detail"]
    assert sale(0, 5).status_code == 400
    assert sale(1, 0).status_code == 400
    assert client.post("/api/orders", headers=H(token), json=dict(
        order_type="sale_invoice", partner_name="", items=[])).status_code == 400
    assert client.get("/api/products", headers=H(token)).json()[0]["current_stock"] == 5  # nothing written


def test_blind_expense_upload_and_roles(client):
    data = onboard(client, "demo")
    staff = {u["role"]: u for u in data["demo"]["demo_users"]}
    fin = client.post("/api/auth/login", json=dict(email=staff["finance_manager"]["email"], password="demo1234")).json()
    ft = fin["token"]
    r = client.post("/api/expenses", headers=H(ft), json=dict(category="rent", amount=150000, billing_month="2025-01"))
    assert r.status_code == 200 and set(r.json()) == {"ok", "message"}   # blind: no totals
    assert client.post("/api/expenses", headers=H(ft), json=dict(category="rent", amount=1, billing_month="2025-01")).status_code == 409
    assert client.get("/api/vault/overview", headers=H(ft)).status_code == 403
    assert unlock(client, ft).status_code == 403
    assert client.get("/api/finance/summary", headers=H(ft)).status_code == 200
    sales = client.post("/api/auth/login", json=dict(email=staff["sales_staff"]["email"], password="demo1234")).json()["token"]
    assert client.get("/api/finance/summary", headers=H(sales)).status_code == 403
    assert client.post("/api/crew/run-audits", headers=H(sales)).status_code == 403


def test_operations_agent_rfq_and_digest_without_llm(client):
    token = onboard(client, "demo")["token"]
    r = client.post("/api/crew/run-operations", headers=H(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["procurement"]["low_stock_products"] >= 1
    dye = next(i for i in body["procurement"]["items"] if i["product"] == "Dye Blue")
    assert "Gulshan Colors" in dye["recommendation"]          # cheapest quote wins
    assert dye["rfqs"] and "Request for Quotation" in dye["rfqs"][0]["email"]
    assert body["digest"]["narrative"] and body["digest"]["llm_used"] is False
    vt = unlock(client, token).json()["vault_token"]
    agents = {a["agent_name"] for a in client.get("/api/alerts", headers=H(token, vt)).json()}
    assert {"Procurement_Agent", "Executive_Summary_Bot"} <= agents


def test_finance_and_profit(client):
    token = onboard(client, "demo")["token"]
    fin = client.get("/api/finance/summary", headers=H(token)).json()
    assert fin["money_in_receivable"] > 0 and fin["money_out_payable"] > 0 and fin["overdue_count"] == 2
    vt = unlock(client, token).json()["vault_token"]
    ov = client.get("/api/vault/overview", headers=H(token, vt)).json()
    p = ov["profit_all_time"]
    assert round(p["revenue"] - p["cost_of_goods"] - p["logistics"] - p["fixed_expenses"], 2) == p["net_profit"]
    assert len(ov["expense_by_category"]) == 5 and len(ov["electricity_by_month"]) == 3


def test_error_reporting_and_backend_crash_logging(client):
    token = onboard(client, "fresh")["token"]
    for _ in range(5):
        assert client.post("/api/errors", headers=H(token), json=dict(
            source="frontend", message="Boom", context="Home")).status_code == 200
    out = client.post("/api/crew/run-audits", headers=H(token)).json()
    assert out["bots"]["system"]["new"] == 1


def test_warehouse_adjust(client):
    token = onboard(client, "fresh")["token"]
    p = client.post("/api/products", headers=H(token), json=dict(
        product_type="raw_material", name="Yarn", unit="kg", opening_stock=100)).json()
    r = client.post("/api/warehouse/adjust", headers=H(token), json=dict(product_id=p["id"], kind="wastage", quantity=10))
    assert r.json()["current_stock"] == 90
    assert client.post("/api/warehouse/adjust", headers=H(token), json=dict(
        product_id=p["id"], kind="wastage", quantity=500)).status_code == 400


def test_utility_audit_ignores_non_consecutive_months(client):
    token = onboard(client, "fresh")["token"]
    # no demo data here: the staff account is the CEO, so upload through the finance role-free CEO path
    for month, amt in (("2025-03", 1000), ("2026-08", 9000)):
        assert client.post("/api/expenses", headers=H(token), json=dict(
            category="Electricity", amount=amt, billing_month=month)).status_code == 200
    assert client.post("/api/crew/run-audits", headers=H(token)).json()["total_new"] == 0   # 17 months apart
    for month, amt in (("2026-09", 20000),):
        client.post("/api/expenses", headers=H(token), json=dict(category="Electricity", amount=amt, billing_month=month))
    out = client.post("/api/crew/run-audits", headers=H(token)).json()
    assert out["total_new"] == 1 and "2026-09" in out["new_findings"][0]["title"]       # consecutive + >20%


def test_rfq_goes_only_to_relevant_suppliers(client):
    token = onboard(client, "demo")["token"]
    body = client.post("/api/crew/run-operations", headers=H(token)).json()
    dye = next(i for i in body["procurement"]["items"] if i["product"] == "Dye Blue")
    assert {r["supplier"] for r in dye["rfqs"]} == {"Karachi Dyes Co", "Gulshan Colors"}
