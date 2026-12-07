"""Order requests (customer portal + WhatsApp), customer accounts and customers' own stock/restock alerts.

An order request is NOT an invoice: a staff member reviews it, then approving it creates the real sale invoice
(which deducts stock). Customers only ever see their own records.
"""
from __future__ import annotations

import json
import re
import secrets
from datetime import date, timedelta
from difflib import SequenceMatcher

from . import security, services
from .store import Store

SALES_TEAM = ("sales_staff", "warehouse_manager")


# ------------------------------------------------------------------ text -> items

def _norm(t: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", " ", t.lower()).strip()


def _best_product(text: str, products: list[dict]) -> tuple[dict | None, float]:
    t, best, score = _norm(text), None, 0.0
    if not t:
        return None, 0.0
    for p in products:
        n = _norm(p["name"])
        if not n:
            continue
        r = SequenceMatcher(None, t, n).ratio()
        if n in t or t in n:
            r = max(r, 0.85 if min(len(n), len(t)) >= 3 else r)
        words_t, words_n = set(t.split()), set(n.split())
        if words_n and words_n <= words_t:
            r = max(r, 0.9)
        if r > score:
            best, score = p, r
    return (best, score) if score >= 0.6 else (None, score)


_UNIT_WORDS = r"(?:pcs?|pieces?|units?|kgs?|bags?|boxes|box|meters?|metres?|mtrs?|rolls?|cartons?|dozens?|dz|x|×|of)"


def parse_order_text(store: Store, bid: str, text: str) -> tuple[list[dict], list[str]]:
    """Turn 'please send 50 shirts, bedsheet x 20, 2 dozen towels' into matched lines + lines that could not be read."""
    products = [p for p in store.select("products", {"business_id": bid}) if p["product_type"] == "finished_good"]
    items: dict[str, dict] = {}
    unmatched: list[str] = []
    for seg in re.split(r"[\n;,]+|\band\b", text or "", flags=re.I):
        seg = seg.strip(" \t-•*.")
        if len(seg) < 2:
            continue
        num = re.search(r"\d+(?:[.,]\d+)?", seg)
        if num:
            quantity = float(num.group(0).replace(",", "."))
            rest = seg[:num.start()] + " " + seg[num.end():]
            dozen = bool(re.search(r"\b(dozens?|dz)\b", rest, re.I))
            name = re.sub(rf"\b{_UNIT_WORDS}\b\.?", " ", rest, flags=re.I)
            product, _ = _best_product(name, products)
            if not product:  # the digits may belong to the product name (e.g. "Shirt 2XL")
                product, _ = _best_product(seg, products)
                quantity = 1.0 if product else quantity
            if product and dozen and (product.get("unit") or "").lower() not in ("dozen", "dozens", "dz"):
                quantity *= 12
        else:
            product, _ = _best_product(seg, products)
            quantity = 1.0
        if not product or quantity <= 0:
            unmatched.append(seg)
            continue
        line = items.setdefault(product["id"], dict(product_id=product["id"], product_name=product["name"], quantity=0.0,
                                                    unit_price=product["sale_price"]))
        line["quantity"] = round(line["quantity"] + quantity, 3)
    return list(items.values()), unmatched


# ------------------------------------------------------------------ requests
def digits(phone: str | None) -> str:
    return re.sub(r"\D", "", phone or "")


def find_party_by_phone(store: Store, bid: str, phone: str) -> dict | None:
    d = digits(phone)[-10:]
    if len(d) < 7:
        return None
    return next((p for p in store.select("parties", {"business_id": bid, "party_type": "customer"})
                 if digits(p.get("phone"))[-10:] == d), None)


def create_request(store: Store, bid: str, *, source: str, party: dict | None, party_name: str, items: list[dict],
                   note: str = "", raw_text: str = "", user_id: str | None = None) -> dict:
    if party and source != "recurring":  # this customer's agreed prices
        from . import commerce
        for i in items:
            p = store.get("products", i["product_id"])
            if p:
                i["unit_price"] = commerce.price_for(store, bid, party["id"], p)
    row = store.insert("order_requests", dict(
        business_id=bid, party_id=party["id"] if party else None, party_name=party_name or "Unknown sender",
        source=source, items=json.dumps(items), note=note[:500], raw_text=raw_text[:3000], decided_by=None))
    where = {"portal": "customer portal", "whatsapp": "WhatsApp", "recurring": "repeat order", "email": "email"}.get(source, source)
    lines = "\n".join(f"- {i['product_name']} x {i['quantity']:g}" for i in items) or "(could not read items: open and edit)"
    services.notify(store, bid, f"New order from {row['party_name']} ({where})", lines, roles=SALES_TEAM,
                    kind="order", entity="order_request", entity_id=row["id"])
    return view(row)


def view(row: dict) -> dict:
    try:
        items = json.loads(row.get("items") or "[]")
    except ValueError:
        items = []
    return {**row, "items": items}


def approve(store: Store, user: dict, req_id: str, items: list[dict] | None = None, override_credit: bool = False) -> dict:
    bid = user["business_id"]
    req = store.get("order_requests", req_id)
    if not req or req["business_id"] != bid:
        raise services.BusinessError("Order request not found.")
    if req["status"] != "new":
        raise services.BusinessError("This request was already handled.")
    lines = items if items is not None else view(req)["items"]
    lines = [dict(product_id=i["product_id"], quantity=float(i["quantity"]), unit_price=float(i["unit_price"])) for i in lines
             if float(i.get("quantity") or 0) > 0]
    if not lines:
        raise services.BusinessError("Add at least one product line before approving.")
    party = store.get("parties", req["party_id"]) if req.get("party_id") else None
    if not party:
        raise services.BusinessError("Choose which customer this order is for first.")
    order = services.create_deal(store, user, dict(
        order_type="sale_invoice", partner_name=party["name"], partner_location=party.get("location"), items=lines,
        payment_method="credit", amount_paid=0, due_days=party.get("credit_days") or 30,
        override_credit=override_credit))
    store.update("order_requests", req_id, dict(status="approved", order_id=order["id"], decided_by=user["id"], items=json.dumps(lines)))
    for ln in lines:  # the customer's own stock goes up by what we deliver
        for r in store.select("customer_rules", {"party_id": party["id"], "product_id": ln["product_id"]}):
            patch = dict(on_hand=r["on_hand"] + ln["quantity"])
            if r["restock_every"] in ("weekly", "monthly"):
                patch["next_due"] = _next_due(r["restock_every"])
            store.update("customer_rules", r["id"], patch)
    _tell_customer(store, bid, party["id"], f"Order approved: {order['order_number']}",
                   f"Your order was confirmed. Invoice {order['order_number']} for {order['grand_total']:,.2f}.")
    services.trail(store, user, "approve", "order_request", req_id, order["order_number"])
    return order


def reject(store: Store, user: dict, req_id: str, reason: str) -> dict:
    req = store.get("order_requests", req_id)
    if not req or req["business_id"] != user["business_id"]:
        raise services.BusinessError("Order request not found.")
    if req["status"] != "new":
        raise services.BusinessError("This request was already handled.")
    row = store.update("order_requests", req_id, dict(status="rejected", reason=reason[:300], decided_by=user["id"]))
    if row.get("party_id"):
        _tell_customer(store, user["business_id"], row["party_id"], "Order not accepted", reason or "Please contact us.")
    services.trail(store, user, "reject", "order_request", req_id, reason)
    return view(row)


# ------------------------------------------------------------------ customer accounts
def create_customer_account(store: Store, user: dict, *, party_id: str | None, name: str, email: str, password: str,
                            phone: str | None = None) -> dict:
    bid = user["business_id"]
    if store.select("users", {"email": email.lower()}):
        raise services.BusinessError("That email is already registered.")
    if party_id:
        party = store.get("parties", party_id)
        if not party or party["business_id"] != bid or party["party_type"] != "customer":
            raise services.BusinessError("Customer not found.")
    else:
        party = next((p for p in store.select("parties", {"business_id": bid, "party_type": "customer"})
                      if p["name"].lower() == name.strip().lower()), None) \
            or store.insert("parties", dict(business_id=bid, party_type="customer", name=name.strip(), phone=phone))
    if phone and not party.get("phone"):
        party = store.update("parties", party["id"], dict(phone=phone))
    row = store.insert("users", dict(business_id=bid, full_name=name.strip() or party["name"], email=email.lower(), role="customer",
                                     password_hash=security.hash_secret(password), can_view_ceo_vault=False,
                                     party_id=party["id"], phone=phone))
    services.trail(store, user, "create", "customer_account", row["id"], f"{email} for {party['name']}")
    return {k: v for k, v in row.items() if k not in ("password_hash", "pin_hash")} | dict(party_name=party["name"])


def _tell_customer(store: Store, bid: str, party_id: str, title: str, body: str, kind: str = "order") -> None:
    for u in store.select("users", {"business_id": bid, "party_id": party_id}):
        if u["role"] == "customer" and u.get("active") is not False:
            store.insert("notifications", dict(business_id=bid, user_id=u["id"], kind=kind, title=title[:200], body=body[:1000]))


# ------------------------------------------------------------------ customers' own stock + restock alerts
def _next_due(every: str, frm: date | None = None) -> str | None:
    days = {"weekly": 7, "monthly": 30}.get(every)
    return ((frm or date.today()) + timedelta(days=days)).isoformat() if days else None


def rule_status(r: dict, today: date | None = None) -> dict:
    today = today or date.today()
    low = r["min_qty"] > 0 and r["on_hand"] < r["min_qty"]
    due = bool(r.get("next_due")) and r["next_due"][:10] <= today.isoformat()
    return {**r, "low": low, "due": due}


def save_rule(store: Store, bid: str, party_id: str, data: dict) -> dict:
    product = store.get("products", data["product_id"])
    if not product or product["business_id"] != bid or product["product_type"] != "finished_good":
        raise services.BusinessError("Product not found.")
    every = data.get("restock_every") or "none"
    if every not in ("none", "weekly", "monthly"):
        raise services.BusinessError("Restock must be none, weekly or monthly.")
    patch = dict(min_qty=max(float(data.get("min_qty") or 0), 0), restock_every=every,
                 restock_qty=max(float(data.get("restock_qty") or 0), 0), last_alert=None)
    if data.get("on_hand") is not None:
        patch["on_hand"] = max(float(data["on_hand"]), 0)
    existing = next(iter(store.select("customer_rules", {"party_id": party_id, "product_id": product["id"]})), None)
    if every == "none":
        patch["next_due"] = None
    elif not (existing and existing["restock_every"] == every and existing.get("next_due")):
        patch["next_due"] = _next_due(every)
    if existing:
        return store.update("customer_rules", existing["id"], patch)
    return store.insert("customer_rules", dict(business_id=bid, party_id=party_id, product_id=product["id"],
                                               product_name=product["name"], **patch))


def check_alerts(store: Store, bid: str, party_id: str | None = None) -> int:
    """Notify the customer and the sales team once per situation: stock below the customer's minimum, or restock day reached."""
    n, today = 0, date.today().isoformat()
    for r in store.select("customer_rules", {"business_id": bid}):
        if party_id and r["party_id"] != party_id:
            continue
        s = rule_status(r)
        key = f"due:{r['next_due']}" if s["due"] else (f"low:{r['on_hand']:g}" if s["low"] else None)
        if not key or r.get("last_alert") == key:
            continue
        party = store.get("parties", r["party_id"]) or {}
        why = (f"Restock day reached for {r['product_name']}" if s["due"]
               else f"Low stock: {r['product_name']} ({r['on_hand']:g} left, minimum {r['min_qty']:g})")
        suggest = f" Suggested order: {r['restock_qty']:g}." if r["restock_qty"] else ""
        _tell_customer(store, bid, r["party_id"], why, "Open the portal and order in one tap." + suggest, "alert")
        services.notify(store, bid, f"{party.get('name', 'Customer')}: {why}", suggest.strip(), roles=("sales_staff",), kind="alert")
        store.update("customer_rules", r["id"], dict(last_alert=key))
        n += 1
    return n


def check_everyone(store: Store) -> None:
    for b in store.select("businesses"):
        try:
            check_alerts(store, b["id"])
        except Exception:  # noqa: BLE001
            pass


def new_secret() -> str:
    return secrets.token_urlsafe(24)


def start_background(store_getter, every_minutes: int = 30) -> None:
    import threading
    import time

    def loop():
        time.sleep(45)
        while True:
            check_everyone(store_getter())
            time.sleep(every_minutes * 60)
    threading.Thread(target=loop, daemon=True, name="restock").start()
