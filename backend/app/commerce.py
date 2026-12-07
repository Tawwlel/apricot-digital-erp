"""Money reports, quotations, customer prices, recurring orders, purchase receiving and reorder help."""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

from . import inbox, services
from .services import BusinessError
from .store import Store, atomic

BUCKETS = ("current", "d1_30", "d31_60", "d61_90", "d90_plus")


# ---------------------------------------------------------------- receivables / payables aging
def _bucket(due: str | None, today: date) -> str:
    if not due:
        return "current"
    late = (today - date.fromisoformat(due[:10])).days
    return "current" if late <= 0 else "d1_30" if late <= 30 else "d31_60" if late <= 60 else "d61_90" if late <= 90 else "d90_plus"


def aging(store: Store, bid: str, kind: str, today: date | None = None) -> dict:
    today = today or date.today()
    otype = "sale_invoice" if kind == "receivable" else "purchase_order"
    rows: dict[str, dict] = {}
    for o in store.select("orders", {"business_id": bid}):
        bal = round(o["grand_total"] - o["amount_paid"], 2)
        if o["order_type"] != otype or bal <= 0.009:
            continue
        r = rows.setdefault(o["partner_name"], dict(party=o["partner_name"], party_id=o.get("party_id"), total=0.0,
                                                    **{b: 0.0 for b in BUCKETS}, invoices=[]))
        r[_bucket(o.get("due_date"), today)] += bal
        r["total"] += bal
        r["invoices"].append(dict(order_number=o["order_number"], due_date=o.get("due_date"), balance=bal,
                                  days_late=max((today - date.fromisoformat(o["due_date"][:10])).days, 0) if o.get("due_date") else 0))
    out = sorted(rows.values(), key=lambda r: -r["total"])
    for r in out:
        for k in ("total", *BUCKETS):
            r[k] = round(r[k], 2)
        party = store.get("parties", r["party_id"]) if r["party_id"] else None
        r["phone"] = (party or {}).get("phone")
    totals = {k: round(sum(r[k] for r in out), 2) for k in ("total", *BUCKETS)}
    return dict(kind=kind, rows=out, totals=totals)


# ---------------------------------------------------------------- profit and loss, tax, expenses (CEO vault)
def pnl(store: Store, bid: str, months: int = 12) -> dict:
    today = date.today()
    keys = []
    y, m = today.year, today.month
    for _ in range(months):
        keys.append(f"{y}-{m:02d}")
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    keys.reverse()
    series = []
    for k in keys:
        p = services.net_profit(store, bid, k)
        gross = round(p["revenue"] - p["cost_of_goods"], 2)
        series.append(dict(month=k, **p, gross_profit=gross))
    cats: dict[str, float] = defaultdict(float)
    for e in store.select("fixed_expenses", {"business_id": bid}):
        if e["billing_month"][:7] in keys:
            cats[e["category"]] += e["amount"]
    tot = {k: round(sum(s[k] for s in series), 2) for k in ("revenue", "cost_of_goods", "gross_profit", "logistics", "fixed_expenses", "net_profit")}
    return dict(series=series, totals=tot, expense_by_category=[dict(category=k, amount=round(v, 2)) for k, v in sorted(cats.items(), key=lambda kv: -kv[1])])


def tax_report(store: Store, bid: str, month: str) -> dict:
    """What goes on the monthly sales tax return: sales (output) and purchases (input) with tax, by invoice."""
    sales, buys = [], []
    for o in store.select("orders", {"business_id": bid}, order_by="created_at"):
        if not o["created_at"].startswith(month) or o["order_type"] not in ("sale_invoice", "purchase_order"):
            continue
        party = store.get("parties", o["party_id"]) if o.get("party_id") else {}
        row = dict(order_number=o["order_number"], date=o["created_at"][:10], party=o["partner_name"],
                   strn=(party or {}).get("strn"), ntn=(party or {}).get("ntn"), value=o["subtotal"], tax=o["tax_total"],
                   total=o["grand_total"], fbr_invoice_number=o.get("fbr_invoice_number"))
        (sales if o["order_type"] == "sale_invoice" else buys).append(row)
    out_t, in_t = round(sum(r["tax"] for r in sales), 2), round(sum(r["tax"] for r in buys), 2)
    return dict(month=month, sales=sales, purchases=buys, output_tax=out_t, input_tax=in_t, payable=round(out_t - in_t, 2),
                sales_value=round(sum(r["value"] for r in sales), 2), purchase_value=round(sum(r["value"] for r in buys), 2),
                missing_strn=sum(1 for r in sales if r["tax"] > 0 and not r["strn"]))


def correct_expense(store: Store, user: dict, expense_id: str, patch: dict) -> dict:
    e = store.get("fixed_expenses", expense_id)
    if not e or e["business_id"] != user["business_id"]:
        raise BusinessError("Expense not found.")
    clean = {k: patch[k] for k in ("amount", "units_consumed", "category") if patch.get(k) is not None}
    if "category" in clean:
        clean["category"] = clean["category"].strip().title()
    services.trail(store, user, "correct", "expense", expense_id, str(clean))
    return store.update("fixed_expenses", expense_id, {**clean, "is_flagged_by_ai": False})


# ---------------------------------------------------------------- customer statement
def statement(store: Store, bid: str, party_id: str) -> dict:
    party = store.get("parties", party_id)
    if not party or party["business_id"] != bid:
        raise BusinessError("Customer not found.")
    orders = [o for o in store.select("orders", {"business_id": bid, "party_id": party_id}, order_by="created_at")
              if o["order_type"] in ("sale_invoice", "purchase_order")]
    ids = {o["id"] for o in orders}
    sign = 1 if party["party_type"] == "customer" else -1   # customer owes us; we owe suppliers
    lines = []
    for o in orders:
        lines.append(dict(date=o["created_at"][:10], ref=o["order_number"], text="Invoice" if sign == 1 else "Purchase order",
                          debit=o["grand_total"], credit=0.0))
    for p in store.select("payments", {"business_id": bid}):
        if p["order_id"] in ids:
            o = next(x for x in orders if x["id"] == p["order_id"])
            lines.append(dict(date=p["created_at"][:10], ref=o["order_number"], text=f"Payment ({p['method'].replace('_', ' ')})",
                              debit=0.0, credit=p["amount"]))
    for n in store.select("credit_notes", {"business_id": bid, "status": "issued"}):
        if n["order_id"] in ids:
            o = next(x for x in orders if x["id"] == n["order_id"])
            lines.append(dict(date=n["created_at"][:10], ref=n["note_number"], text=n["note_type"].replace("_", " ").title(),
                              debit=0.0, credit=n["total"]))
    lines.sort(key=lambda r: (r["date"], r["debit"] == 0))
    bal = 0.0
    for r in lines:
        bal = round(bal + r["debit"] - r["credit"], 2)
        r["balance"] = bal
    return dict(party=dict(id=party["id"], name=party["name"], phone=party.get("phone"), address=party.get("address"),
                           ntn=party.get("ntn"), strn=party.get("strn")), lines=lines, balance=bal,
                as_of=date.today().isoformat(), kind=party["party_type"])


# ---------------------------------------------------------------- customer prices
def price_for(store: Store, bid: str, party_id: str | None, product: dict) -> float:
    if party_id:
        for r in store.select("customer_prices", {"party_id": party_id, "product_id": product["id"]}):
            return r["price"]
    return product["sale_price"]


def set_customer_price(store: Store, bid: str, party_id: str, product_id: str, price: float | None) -> list[dict]:
    party, product = store.get("parties", party_id), store.get("products", product_id)
    if not party or party["business_id"] != bid or not product or product["business_id"] != bid:
        raise BusinessError("Customer or product not found.")
    existing = next(iter(store.select("customer_prices", {"party_id": party_id, "product_id": product_id})), None)
    if price is None or price <= 0:
        if existing:
            store.update("customer_prices", existing["id"], dict(price=0))
    elif existing:
        store.update("customer_prices", existing["id"], dict(price=price))
    else:
        store.insert("customer_prices", dict(business_id=bid, party_id=party_id, product_id=product_id, price=price))
    return list_customer_prices(store, bid, party_id)


def list_customer_prices(store: Store, bid: str, party_id: str) -> list[dict]:
    products = {p["id"]: p for p in store.select("products", {"business_id": bid})}
    return [dict(id=r["id"], product_id=r["product_id"], product=products[r["product_id"]]["name"], price=r["price"],
                 standard=products[r["product_id"]]["sale_price"])
            for r in store.select("customer_prices", {"party_id": party_id}) if r["price"] > 0 and r["product_id"] in products]


# ---------------------------------------------------------------- quotations
def _lines(store: Store, bid: str, items: list[dict]) -> list[dict]:
    out = []
    for i in items:
        p = store.get("products", i["product_id"])
        if not p or p["business_id"] != bid:
            raise BusinessError("Product not found.")
        q, pr = float(i["quantity"]), float(i["unit_price"])
        if q <= 0 or pr <= 0:
            raise BusinessError(f"Quantity and price for {p['name']} must be above zero.")
        out.append(dict(product_id=p["id"], product_name=p["name"], quantity=q, unit_price=pr))
    if not out:
        raise BusinessError("Add at least one product.")
    return out


def quote_view(row: dict) -> dict:
    items = json.loads(row.get("items") or "[]")
    sub = round(sum(i["quantity"] * i["unit_price"] for i in items), 2)
    expired = row["status"] in ("draft", "sent") and bool(row.get("valid_until")) and row["valid_until"][:10] < date.today().isoformat()
    return {**row, "items": items, "subtotal": sub, "status": "expired" if expired else row["status"]}


def create_quote(store: Store, user: dict, *, party_id: str | None, party_name: str, items: list[dict], valid_days: int = 15,
                 notes: str = "") -> dict:
    bid = user["business_id"]
    party = store.get("parties", party_id) if party_id else None
    if party and party["business_id"] != bid:
        party = None
    name = (party["name"] if party else party_name).strip()
    if not name:
        raise BusinessError("Customer name is required.")
    number = f"QUO-{len(store.select('quotations', {'business_id': bid})) + 1:05d}"
    row = store.insert("quotations", dict(business_id=bid, number=number, party_id=party["id"] if party else None, party_name=name,
                                          items=json.dumps(_lines(store, bid, services.resolve_free_lines(store, user, items))), notes=notes[:500],
                                          valid_until=(date.today() + timedelta(days=valid_days)).isoformat(), created_by=user["id"]))
    services.trail(store, user, "create", "quotation", row["id"], number)
    return quote_view(row)


def convert_quote(store: Store, user: dict, quote_id: str) -> dict:
    q = store.get("quotations", quote_id)
    if not q or q["business_id"] != user["business_id"]:
        raise BusinessError("Quotation not found.")
    if q["status"] in ("accepted", "rejected"):
        raise BusinessError(f"This quotation is already {q['status']}.")
    v = quote_view(q)
    if v["status"] == "expired":
        raise BusinessError("This quotation has expired. Create a new one or extend it first.")
    party = store.get("parties", q["party_id"]) if q.get("party_id") else None
    order = services.create_deal(store, user, dict(
        order_type="sale_invoice", partner_name=q["party_name"], partner_location=(party or {}).get("location"),
        items=[dict(product_id=i["product_id"], quantity=i["quantity"], unit_price=i["unit_price"]) for i in v["items"]],
        payment_method="credit", amount_paid=0, due_days=(party or {}).get("credit_days") or 30))
    store.update("quotations", quote_id, dict(status="accepted", order_id=order["id"]))
    return order


# ---------------------------------------------------------------- recurring orders (become requests staff confirm)
def create_recurring(store: Store, user: dict, *, party_id: str, items: list[dict], every: str, start: str | None) -> dict:
    bid = user["business_id"]
    party = store.get("parties", party_id)
    if not party or party["business_id"] != bid or party["party_type"] != "customer":
        raise BusinessError("Customer not found.")
    if every not in ("weekly", "monthly"):
        raise BusinessError("Repeat must be weekly or monthly.")
    row = store.insert("recurring_orders", dict(business_id=bid, party_id=party_id, party_name=party["name"],
                                                items=json.dumps(_lines(store, bid, items)), every=every,
                                                next_run=start or inbox._next_due(every)))
    services.trail(store, user, "create", "recurring_order", row["id"], party["name"])
    return row


def run_recurring(store: Store, bid: str, today: date | None = None) -> int:
    today = today or date.today()
    n = 0
    for r in store.select("recurring_orders", {"business_id": bid}):
        if not r["active"] or not r.get("next_run") or r["next_run"][:10] > today.isoformat():
            continue
        party = store.get("parties", r["party_id"])
        items = json.loads(r["items"])
        for i in items:  # use today's price for this customer
            p = store.get("products", i["product_id"])
            if p:
                i["unit_price"] = price_for(store, bid, r["party_id"], p)
        inbox.create_request(store, bid, source="recurring", party=party, party_name=r["party_name"], items=items,
                             note=f"Repeat order ({r['every']})")
        store.update("recurring_orders", r["id"], dict(last_run=today.isoformat(), next_run=inbox._next_due(r["every"], today)))
        n += 1
    return n


# ---------------------------------------------------------------- purchase receiving
@atomic
def receive_po(store: Store, user: dict, order_id: str, lines: list[dict]) -> dict:
    bid = user["business_id"]
    o = store.get("orders", order_id)
    if not o or o["business_id"] != bid or o["order_type"] != "purchase_order":
        raise BusinessError("Purchase order not found.")
    if o["status"] not in ("ordered", "partial"):
        raise BusinessError("This purchase order is not waiting for goods.")
    items = {i["id"]: i for i in store.select("order_items", {"order_id": order_id})}
    todo, exp_by_item = [], {}
    wh_id = next((ln.get("warehouse_id") for ln in lines if ln.get("warehouse_id")), None)
    for ln in lines:
        it = items.get(ln["item_id"])
        if ln.get("expiry_date"):
            exp_by_item[ln["item_id"]] = str(ln["expiry_date"])[:10]
        qty = float(ln["quantity"])
        if not it or qty <= 0:
            continue
        open_qty = round(it["quantity"] - (it.get("received_qty") or 0), 3)
        if qty > open_qty + 0.0001:
            raise BusinessError(f"{it['product_name']}: only {open_qty:g} still to receive.")
        todo.append((it, qty))
    if not todo:
        raise BusinessError("Enter a quantity to receive.")
    for it, qty in todo:
        product = store.get("products", it["product_id"])
        old_val = product["current_stock"] * product["cost_price"]
        services.add_movement(store, bid, product, qty, "purchase_in", o["batch_serial_number"], order_id,
                              f"Received from {o['partner_name']}", user["id"], None, wh_id)
        services.set_batch_expiry(store, bid, product["id"], o["batch_serial_number"], exp_by_item.get(it["id"]))
        new_cost = round((old_val + qty * it["unit_price"]) / max(product["current_stock"], 0.01), 2)
        store.update("products", product["id"], dict(cost_price=new_cost, last_order_date=services.now_iso(),
                                                      last_order_rate=it["unit_price"], last_order_qty=qty,
                                                      last_supplier_name=o["partner_name"]))
        store.update("order_items", it["id"], dict(received_qty=round((it.get("received_qty") or 0) + qty, 3), source_batch=o["batch_serial_number"]))
    done = all(round(i["quantity"] - store.get("order_items", i["id"])["received_qty"], 3) <= 0.0001 for i in items.values())
    store.update("orders", order_id, dict(status="confirmed" if done else "partial",
                                          **({"received_date": date.today().isoformat()} if done else {})))
    services.trail(store, user, "receive", "order", order_id, f"{o['order_number']} {'complete' if done else 'partial'}")
    return services.order_with_items(store, bid, order_id)


# ---------------------------------------------------------------- suppliers and reorder
def price_history(store: Store, bid: str, product_id: str) -> dict:
    p = store.get("products", product_id)
    if not p or p["business_id"] != bid:
        raise BusinessError("Product not found.")
    orders = {o["id"]: o for o in store.select("orders", {"business_id": bid, "order_type": "purchase_order"})}
    rows = [dict(date=orders[i["order_id"]]["created_at"][:10], supplier=orders[i["order_id"]]["partner_name"],
                 order_number=orders[i["order_id"]]["order_number"], quantity=i["quantity"], price=i["unit_price"])
            for i in store.select("order_items", {"product_id": product_id}) if i["order_id"] in orders]
    rows.sort(key=lambda r: r["date"], reverse=True)
    by_sup: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        by_sup[r["supplier"]].append(r)
    suppliers = sorted([dict(supplier=s, last_price=v[0]["price"], lowest=min(x["price"] for x in v), orders=len(v), last_date=v[0]["date"])
                        for s, v in by_sup.items()], key=lambda r: r["last_price"])
    return dict(product=p["name"], unit=p["unit"], history=rows[:60], suppliers=suppliers)


def reorder_list(store: Store, bid: str) -> list[dict]:
    """Products at or below their minimum, with a suggested quantity based on the last 90 days of use."""
    cutoff = (datetime.now(timezone.utc) - timedelta(days=90)).isoformat()
    used: dict[str, float] = defaultdict(float)
    for m in store.select("stock_movements", {"business_id": bid}):
        if m["quantity"] < 0 and m["created_at"] >= cutoff and m["movement_type"] in ("sale_out", "production_use"):
            used[m["product_id"]] += -m["quantity"]
    out = []
    for p in store.select("products", {"business_id": bid}, order_by="name"):
        if p["current_stock"] > p["moq_threshold"]:
            continue
        monthly = used.get(p["id"], 0) / 3
        suggest = max(round(max(monthly * 1.5, p["moq_threshold"] * 2) - p["current_stock"]), 1)
        out.append(dict(product_id=p["id"], name=p["name"], type=p["product_type"], unit=p["unit"], stock=p["current_stock"],
                        minimum=p["moq_threshold"], monthly_use=round(monthly, 1), suggested_qty=suggest,
                        last_supplier=p.get("last_supplier_name"), last_rate=p.get("last_order_rate")))
    return out
