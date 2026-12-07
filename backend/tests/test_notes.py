"""Credit / return notes (start empty, prefilled editable text) and FBR number."""
from tests.test_api import H, client, onboard  # noqa: F401
from tests.test_pakistan import deal, setup_taxed


def sale(client):
    token, p = setup_taxed(client)
    o = deal(client, token, "sale_invoice", p["id"], 10, 1000, amount_paid=0).json()
    return token, p, o


def test_new_note_is_empty_with_prefilled_text(client):
    token, p, o = sale(client)
    n = client.post("/api/notes", headers=H(token), json=dict(order_id=o["id"], note_type="return_note")).json()
    assert n["note_number"].startswith("RN-") and n["status"] == "draft" and n["total"] == 0
    assert all(ln["quantity"] == 0 for ln in n["items"]) and "Reason" in n["body"]


def test_edit_issue_restocks_and_sets_off_balance(client):
    token, p, o = sale(client)
    stock = lambda: client.get("/api/products", headers=H(token)).json()[0]["current_stock"]
    before = stock()
    n = client.post("/api/notes", headers=H(token), json=dict(order_id=o["id"], note_type="return_note")).json()
    n = client.patch(f"/api/notes/{n['id']}", headers=H(token), json=dict(
        body="My own wording", quantities={n["items"][0]["item_id"]: 4})).json()
    assert (n["subtotal"], n["tax_total"], n["total"], n["body"]) == (4000, 720, 4720, "My own wording")
    r = client.post(f"/api/notes/{n['id']}/issue", headers=H(token)).json()
    assert r["status"] == "issued" and r["set_off"] == 4720
    assert stock() == before + 4
    assert client.get(f"/api/orders/{o['id']}", headers=H(token)).json()["amount_paid"] == 4720
    assert client.patch(f"/api/notes/{n['id']}", headers=H(token), json=dict(body="x")).status_code == 400


def test_cannot_credit_more_than_sold_or_issue_empty(client):
    token, p, o = sale(client)
    n = client.post("/api/notes", headers=H(token), json=dict(order_id=o["id"], note_type="credit_note")).json()
    assert client.post(f"/api/notes/{n['id']}/issue", headers=H(token)).status_code == 400
    r = client.patch(f"/api/notes/{n['id']}", headers=H(token), json=dict(quantities={n["items"][0]["item_id"]: 11}))
    assert r.status_code == 400


def test_fbr_number_and_pos_id(client):
    token, p, o = sale(client)
    assert client.put("/api/business", headers=H(token), json=dict(fbr_pos_id="POS-123")).json()["fbr_pos_id"] == "POS-123"
    r = client.put(f"/api/orders/{o['id']}/fbr", headers=H(token), json=dict(fbr_invoice_number="FBR-9"))
    assert r.json()["fbr_invoice_number"] == "FBR-9"
