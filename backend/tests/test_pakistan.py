"""Pakistan: sales tax, NTN/STRN, tax position."""
from tests.test_api import H, client, onboard, unlock  # noqa: F401


def setup_taxed(client, strn="1234567890123"):
    token = onboard(client, "fresh")["token"]
    r = client.put("/api/business", headers=H(token), json=dict(
        sales_tax_enabled=True, strn=strn, ntn="1234567-8", address="Plot 5, SITE, Karachi"))
    assert r.status_code == 200, r.text
    p = client.post("/api/products", headers=H(token), json=dict(
        product_type="finished_good", name="Fabric", unit="meters", opening_stock=1000, sale_price=1000)).json()
    return token, p


def deal(client, token, otype, pid, qty, price, **kw):
    return client.post("/api/orders", headers=H(token), json=dict(
        order_type=otype, partner_name=kw.pop("partner", "Buyer Co"),
        items=[dict(product_id=pid, quantity=qty, unit_price=price)], **kw))


def test_cannot_enable_sales_tax_without_strn(client):
    token = onboard(client, "fresh")["token"]
    r = client.put("/api/business", headers=H(token), json=dict(sales_tax_enabled=True))
    assert r.status_code == 400 and "STRN" in r.json()["detail"]
    assert client.put("/api/business", headers=H(token), json=dict(sales_tax_enabled=True, strn="1234567890123")).status_code == 200
    assert client.get("/api/business", headers=H(token)).json()["default_tax_rate"] == 18


def test_only_ceo_edits_business_settings(client):
    data = onboard(client, "demo")
    staff = next(u for u in data["demo"]["demo_users"] if u["role"] == "sales_staff")
    st = client.post("/api/auth/login", json=dict(email=staff["email"], password="demo1234")).json()["token"]
    assert client.put("/api/business", headers=H(st), json=dict(ntn="1")).status_code == 403
    assert client.get("/api/business", headers=H(st)).status_code == 200


def test_sale_adds_18_percent_tax_and_totals_are_exact(client):
    token, p = setup_taxed(client)
    r = deal(client, token, "sale_invoice", p["id"], 10, 1000).json()
    assert (r["subtotal"], r["tax_total"], r["grand_total"], r["amount_paid"]) == (10000, 1800, 11800, 11800)
    it = r["items"][0]
    assert (it["tax_rate"], it["tax_amount"], it["line_total"]) == (18, 1800, 10000)


def test_logistics_is_not_taxed_and_partial_payment_works(client):
    token, p = setup_taxed(client)
    r = deal(client, token, "sale_invoice", p["id"], 10, 1000, logistics_type="in_house", logistics_cost=500,
             payment_method="credit", amount_paid=2000).json()
    assert r["grand_total"] == 12300 and r["tax_total"] == 1800 and r["amount_paid"] == 2000


def test_exempt_product_override_and_reset(client):
    token, p = setup_taxed(client)
    client.patch(f"/api/products/{p['id']}", headers=H(token), json=dict(tax_rate=0))
    assert deal(client, token, "sale_invoice", p["id"], 1, 1000).json()["tax_total"] == 0
    client.patch(f"/api/products/{p['id']}", headers=H(token), json=dict(tax_rate=-1))   # back to default
    assert deal(client, token, "sale_invoice", p["id"], 1, 1000).json()["tax_total"] == 180
    client.put("/api/business", headers=H(token), json=dict(default_tax_rate=17))
    assert deal(client, token, "sale_invoice", p["id"], 1, 1000).json()["tax_total"] == 170


def test_quotes_and_unregistered_purchases_skip_tax(client):
    token, p = setup_taxed(client)
    assert deal(client, token, "rfq_quote", p["id"], 10, 1000, partner="Mill").json()["tax_total"] == 0
    assert deal(client, token, "purchase_order", p["id"], 10, 1000, partner="Mill", apply_tax=False).json()["tax_total"] == 0
    assert deal(client, token, "purchase_order", p["id"], 10, 1000, partner="Mill").json()["tax_total"] == 1800


def test_tax_is_off_by_default_so_existing_flows_are_unchanged(client):
    token = onboard(client, "fresh")["token"]
    p = client.post("/api/products", headers=H(token), json=dict(product_type="finished_good", name="X", opening_stock=10)).json()
    r = deal(client, token, "sale_invoice", p["id"], 2, 50).json()
    assert r["tax_total"] == 0 and r["grand_total"] == 100


def test_tax_position_and_profit_exclude_tax(client):
    token, p = setup_taxed(client)
    deal(client, token, "purchase_order", p["id"], 100, 500, partner="Supplier A")       # input tax 9,000
    deal(client, token, "sale_invoice", p["id"], 10, 1000)                              # output tax 1,800
    vh = H(token, unlock(client, token).json()["vault_token"])
    ov = client.get("/api/vault/overview", headers=vh).json()
    assert ov["sales_tax_all_time"] == dict(output_tax=1800, input_tax=9000, payable=-7200)   # refundable / carry forward
    assert ov["profit_all_time"]["revenue"] == 10000                                   # revenue is ex-tax
    finance = client.get("/api/finance/summary", headers=H(token)).json()
    assert finance["money_in_receivable"] == 0 and finance["money_out_payable"] == 0   # paid in full, tax included


def test_party_tax_ids_saved_filled_not_overwritten_and_on_invoice(client):
    token, p = setup_taxed(client)
    r = deal(client, token, "sale_invoice", p["id"], 1, 1000, partner_ntn="9999999-9", partner_strn="1112223334445",
             partner_address="Lahore Mall Road").json()
    detail = client.get(f"/api/orders/{r['id']}", headers=H(token)).json()
    assert detail["party"]["strn"] == "1112223334445" and detail["party"]["address"] == "Lahore Mall Road"
    deal(client, token, "sale_invoice", p["id"], 1, 1000, partner_strn="0000000000000", partner_ntn="1111111-1")
    party = client.get("/api/parties?party_type=customer", headers=H(token)).json()[0]
    assert party["strn"] == "1112223334445" and party["ntn"] == "9999999-9"            # existing values kept


def test_data_audit_accepts_taxed_orders(client):
    token, p = setup_taxed(client)
    deal(client, token, "sale_invoice", p["id"], 10, 1000)
    out = client.post("/api/crew/run-audits", headers=H(token)).json()
    assert out["bots"]["system"]["new"] == 0                                           # no false "total mismatch"
