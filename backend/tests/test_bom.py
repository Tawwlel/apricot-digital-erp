"""Optional recipes + production runs."""
from tests.test_api import H, client, onboard, unlock  # noqa: F401


def setup(client):
    t = onboard(client, "fresh")["token"]
    mk = lambda **k: client.post("/api/products", headers=H(t), json=k).json()
    yarn = mk(product_type="raw_material", name="Yarn", unit="kg", opening_stock=100)
    box = mk(product_type="raw_material", name="Carton", unit="pcs", opening_stock=10)
    tee = mk(product_type="finished_good", name="Tee", unit="pcs", sale_price=900)
    return t, yarn, box, tee


def put_bom(client, t, tee, yarn, box):
    return client.put(f"/api/products/{tee['id']}/bom", headers=H(t), json=dict(lines=[
        dict(raw_product_id=yarn["id"], qty_per_unit=0.2), dict(raw_product_id=box["id"], qty_per_unit=0.1)]))


def test_run_consumes_materials_and_creates_batch(client):
    t, yarn, box, tee = setup(client)
    assert put_bom(client, t, tee, yarn, box).status_code == 200
    r = client.post("/api/production/run", headers=H(t), json=dict(finished_product_id=tee["id"], quantity=100))
    assert r.status_code == 200, r.text
    assert r.json()["batch"].startswith("BATCH-PROD-")
    prods = {p["name"]: p for p in client.get("/api/products", headers=H(t)).json()}
    assert prods["Yarn"]["current_stock"] == 80 and prods["Carton"]["current_stock"] == 0 and prods["Tee"]["current_stock"] == 100


def test_run_without_recipe_or_enough_stock_is_refused(client):
    t, yarn, box, tee = setup(client)
    assert client.post("/api/production/run", headers=H(t), json=dict(finished_product_id=tee["id"], quantity=5)).status_code == 400
    put_bom(client, t, tee, yarn, box)
    r = client.post("/api/production/run", headers=H(t), json=dict(finished_product_id=tee["id"], quantity=500))
    assert r.status_code == 400 and "Not enough" in r.json()["detail"]


def test_overuse_beyond_allowance_raises_finding(client):
    t, yarn, box, tee = setup(client)
    put_bom(client, t, tee, yarn, box)
    client.post("/api/production/run", headers=H(t), json=dict(
        finished_product_id=tee["id"], quantity=100, actual_used={yarn["id"]: 30}))
    res = client.post("/api/crew/run-audits", headers=H(t)).json()
    assert any("Extra Yarn" in f["title"] for f in res["new_findings"]), res


def test_recipe_rejects_bad_lines(client):
    t, yarn, box, tee = setup(client)
    bad = client.put(f"/api/products/{tee['id']}/bom", headers=H(t), json=dict(lines=[
        dict(raw_product_id=tee["id"], qty_per_unit=1)]))
    assert bad.status_code == 400
