"""Inventory helpers: warehouses and transfers, damaged bin, stock counts, expiry, costing, slow stock, smart reorder, supplier ratings."""
from __future__ import annotations

import math
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

from . import services
from .services import BusinessError
from .store import Store


def _d(v):
    try:
        return date.fromisoformat(str(v)[:10]) if v else None
    except ValueError:
        return None


def _levels(store: Store, bid: str) -> tuple[dict, dict, dict]:
    """(warehouses by id, products by id, qty[(product_id, warehouse_id)]). Legacy stock counts as Main warehouse."""
    whs = {w["id"]: w for w in services.ensure_warehouses(store, bid)}
    default_id = next(w["id"] for w in whs.values() if w["is_default"])
    prods = {p["id"]: p for p in store.select("products", {"business_id": bid})}
    qty: dict[tuple[str, str], float] = defaultdict(float)
    for m in store.select("stock_movements", {"business_id": bid}):
        qty[(m["product_id"], m.get("warehouse_id") or default_id)] += m["quantity"]
    for pid, p in prods.items():
        others = sum(v for (pp, w), v in qty.items() if pp == pid and w != default_id and whs.get(w, {}).get("kind") == "normal")
        qty[(pid, default_id)] = round(float(p["current_stock"]) - others, 2)
    return whs, prods, qty


# ============================================================ 1. warehouses and transfers
def warehouses_view(store: Store, bid: str) -> list[dict]:
    whs, prods, qty = _levels(store, bid)
    out = []
    for w in whs.values():
        items = [(pid, q) for (pid, wid), q in qty.items() if wid == w["id"] and q > 0.0001]
        out.append(dict(**w, products=len(items), units=round(sum(q for _, q in items), 2),
                        value=round(sum(q * prods[pid]["cost_price"] for pid, q in items), 2)))
    out.sort(key=lambda w: (w["kind"] == "damaged", not w["is_default"], w["name"]))
    return out


def warehouse_stock(store: Store, bid: str, wid: str) -> dict:
    whs, prods, qty = _levels(store, bid)
    w = whs.get(wid)
    if not w:
        raise BusinessError("Warehouse not found.")
    rows = []
    for (pid, ww), q in qty.items():
        if ww != wid or abs(q) < 0.0001:
            continue
        p = prods[pid]
        batches = services.batch_balances(store, bid, pid, wid)
        rows.append(dict(product_id=pid, name=p["name"], type=p["product_type"], unit=p["unit"], quantity=q, barcode=p.get("barcode"),
                         value=round(q * p["cost_price"], 2), batches=[dict(batch=b, remaining=r) for b, r in batches]))
    rows.sort(key=lambda r: r["name"].lower())
    return dict(warehouse=w, rows=rows, value=round(sum(r["value"] for r in rows), 2))


def warehouse_save(store: Store, user: dict, wid: str | None, name: str | None, active: bool | None, make_default: bool = False) -> dict:
    bid = user["business_id"]
    whs = services.ensure_warehouses(store, bid)
    if wid is None:
        nm = (name or "").strip()
        if len(nm) < 2:
            raise BusinessError("Give the warehouse a name.")
        if any(w["name"].lower() == nm.lower() for w in whs):
            raise BusinessError("You already have a warehouse with that name.")
        row = store.insert("warehouses", dict(business_id=bid, name=nm, kind="normal"))
        services.trail(store, user, "create", "warehouse", row["id"], nm)
        return row
    w = next((x for x in whs if x["id"] == wid), None)
    if not w:
        raise BusinessError("Warehouse not found.")
    patch = {}
    if name is not None and name.strip():
        if any(x["name"].lower() == name.strip().lower() and x["id"] != wid for x in whs):
            raise BusinessError("You already have a warehouse with that name.")
        patch["name"] = name.strip()
    if active is False:
        if w["is_default"] or w["kind"] == "damaged":
            raise BusinessError("The Main warehouse and the Damaged bin cannot be switched off.")
        left = warehouse_stock(store, bid, wid)["rows"]
        if left:
            raise BusinessError("Move the stock out of this warehouse before switching it off.")
        patch["active"] = False
    elif active is True:
        patch["active"] = True
    if make_default:
        if w["kind"] != "normal":
            raise BusinessError("The Damaged bin cannot be the main warehouse.")
        for x in whs:
            if x["is_default"] and x["id"] != wid:
                store.update("warehouses", x["id"], dict(is_default=False))
        patch["is_default"] = True
    services.trail(store, user, "update", "warehouse", wid, str(patch))
    return store.update("warehouses", wid, patch)


def transfer(store: Store, user: dict, product_id: str, from_id: str, to_id: str, qty: float, note: str = "",
             kind: str = "transfer") -> dict:
    """Move stock between warehouses keeping its batch tags. Moving into the Damaged bin removes it from sellable stock."""
    bid = user["business_id"]
    p = store.get("products", product_id)
    if not p or p["business_id"] != bid:
        raise BusinessError("Product not found.")
    if from_id == to_id:
        raise BusinessError("Choose two different warehouses.")
    if qty <= 0:
        raise BusinessError("Quantity must be above zero.")
    whs = {w["id"]: w for w in services.ensure_warehouses(store, bid)}
    if from_id not in whs or to_id not in whs:
        raise BusinessError("Warehouse not found.")
    have = services.wh_level(store, bid, p, from_id)
    if have + 0.0001 < qty:
        raise BusinessError(f"Only {have:g} {p['unit']} of {p['name']} in {whs[from_id]['name']}.")
    left = qty
    text = f"{note}".strip() or f"{whs[from_id]['name']} to {whs[to_id]['name']}"
    for b, rem in services.batch_balances(store, bid, product_id, from_id):
        if left <= 1e-9:
            break
        take = min(rem, left)
        services.add_movement(store, bid, p, -take, "transfer_out", b, None, text, user["id"], None, from_id)
        services.add_movement(store, bid, p, take, "transfer_in", b, None, text, user["id"], None, to_id)
        left = round(left - take, 4)
    if left > 1e-9:
        services.add_movement(store, bid, p, -left, "transfer_out", None, None, text, user["id"], None, from_id)
        services.add_movement(store, bid, p, left, "transfer_in", None, None, text, user["id"], None, to_id)
    services.trail(store, user, kind, "product", product_id, f"{qty:g} {whs[from_id]['name']} -> {whs[to_id]['name']} {note}")
    return dict(product=p["name"], quantity=qty, from_name=whs[from_id]["name"], to_name=whs[to_id]["name"],
                stock_after=store.get("products", product_id)["current_stock"])


# ============================================================ 8. damaged and returned bin
def damaged_bin(store: Store, bid: str) -> dict:
    whs = services.ensure_warehouses(store, bid)
    bin_ = next(w for w in whs if w["kind"] == "damaged")
    data = warehouse_stock(store, bid, bin_["id"])
    notes = {}
    for m in store.select("stock_movements", {"business_id": bid, "warehouse_id": bin_["id"]}, order_by="created_at"):
        if m["quantity"] > 0:
            notes[m["product_id"]] = (m.get("note") or "", m["created_at"][:10])
    for r in data["rows"]:
        r["reason"], r["since"] = notes.get(r["product_id"], ("", None))
    return dict(warehouse=bin_, rows=data["rows"], value=data["value"])


def mark_damaged(store: Store, user: dict, product_id: str, qty: float, from_id: str | None, reason: str) -> dict:
    bid = user["business_id"]
    if not (reason or "").strip():
        raise BusinessError("Say what happened (damaged, expired, returned faulty...).")
    whs = services.ensure_warehouses(store, bid)
    bin_ = next(w for w in whs if w["kind"] == "damaged")
    src = from_id or next(w["id"] for w in whs if w["is_default"])
    return transfer(store, user, product_id, src, bin_["id"], qty, reason.strip(), "damage")


def resolve_damaged(store: Store, user: dict, product_id: str, qty: float, action: str, to_id: str | None, note: str = "") -> dict:
    bid = user["business_id"]
    p = store.get("products", product_id)
    if not p or p["business_id"] != bid:
        raise BusinessError("Product not found.")
    whs = services.ensure_warehouses(store, bid)
    bin_ = next(w for w in whs if w["kind"] == "damaged")
    have = services.wh_level(store, bid, p, bin_["id"])
    if qty <= 0 or qty > have + 0.0001:
        raise BusinessError(f"Only {have:g} {p['unit']} in the damaged bin.")
    if action == "restock":
        dest = to_id or next(w["id"] for w in whs if w["is_default"])
        return transfer(store, user, product_id, bin_["id"], dest, qty, note or "Checked and put back in stock", "restock")
    if action not in ("write_off", "return_to_supplier"):
        raise BusinessError("Choose restock, write off or return to supplier.")
    left = qty
    mtype = "wastage" if action == "write_off" else "supplier_return_out"
    label = "Written off" if action == "write_off" else "Returned to supplier"
    for b, rem in services.batch_balances(store, bid, product_id, bin_["id"]):
        if left <= 1e-9:
            break
        take = min(rem, left)
        services.add_movement(store, bid, p, -take, mtype, b, None, f"{label}. {note}".strip(), user["id"], None, bin_["id"])
        left = round(left - take, 4)
    if left > 1e-9:
        services.add_movement(store, bid, p, -left, mtype, None, None, f"{label}. {note}".strip(), user["id"], None, bin_["id"])
    services.trail(store, user, action, "product", product_id, f"{qty:g} {note}")
    return dict(product=p["name"], quantity=qty, action=action, value=round(qty * p["cost_price"], 2))


# ============================================================ 3. stock counts
def counts_list(store: Store, bid: str) -> list[dict]:
    whs = {w["id"]: w["name"] for w in services.ensure_warehouses(store, bid)}
    out = []
    for c in store.select("stock_counts", {"business_id": bid}, order_by="created_at", desc=True, limit=60):
        lines = store.select("stock_count_lines", {"count_id": c["id"]})
        out.append(dict(**c, warehouse=whs.get(c["warehouse_id"], "?"), lines=len(lines),
                        counted=sum(1 for ln in lines if ln["counted"] is not None)))
    return out


def count_start(store: Store, user: dict, warehouse_id: str | None, note: str = "") -> dict:
    bid = user["business_id"]
    whs = services.ensure_warehouses(store, bid)
    wid = warehouse_id or next(w["id"] for w in whs if w["is_default"])
    if wid not in {w["id"] for w in whs}:
        raise BusinessError("Warehouse not found.")
    if any(c["warehouse_id"] == wid and c["status"] == "open" for c in store.select("stock_counts", {"business_id": bid})):
        raise BusinessError("There is already an open count for this warehouse. Finish or cancel it first.")
    number = f"CNT-{len(store.select('stock_counts', {'business_id': bid})) + 1:04d}"
    c = store.insert("stock_counts", dict(business_id=bid, number=number, warehouse_id=wid, note=note[:200], created_by=user["id"]))
    _, prods, qty = _levels(store, bid)
    for pid, p in sorted(prods.items(), key=lambda kv: kv[1]["name"].lower()):
        store.insert("stock_count_lines", dict(business_id=bid, count_id=c["id"], product_id=pid, product_name=p["name"],
                                               expected=max(qty.get((pid, wid), 0.0), 0.0) if True else 0))
    services.trail(store, user, "start", "stock_count", c["id"], number)
    return count_view(store, bid, c["id"])


def count_view(store: Store, bid: str, count_id: str) -> dict:
    c = store.get("stock_counts", count_id)
    if not c or c["business_id"] != bid:
        raise BusinessError("Stock count not found.")
    prods = {p["id"]: p for p in store.select("products", {"business_id": bid})}
    lines = []
    for ln in store.select("stock_count_lines", {"count_id": count_id}):
        p = prods.get(ln["product_id"], {})
        diff = None if ln["counted"] is None else round(ln["counted"] - ln["expected"], 2)
        lines.append(dict(**ln, unit=p.get("unit", ""), barcode=p.get("barcode"), diff=diff,
                          diff_value=None if diff is None else round(diff * p.get("cost_price", 0), 2)))
    lines.sort(key=lambda r: r["product_name"].lower())
    done = [ln for ln in lines if ln["diff"] is not None]
    whs = {w["id"]: w["name"] for w in services.ensure_warehouses(store, bid)}
    return dict(**c, warehouse=whs.get(c["warehouse_id"], "?"), lines=lines, counted=len(done), total=len(lines),
                differences=sum(1 for ln in done if abs(ln["diff"]) > 0.0001),
                shortage_value=round(sum(ln["diff_value"] for ln in done if ln["diff_value"] < 0), 2),
                surplus_value=round(sum(ln["diff_value"] for ln in done if ln["diff_value"] > 0), 2))


def _open_count(store: Store, bid: str, count_id: str) -> dict:
    c = store.get("stock_counts", count_id)
    if not c or c["business_id"] != bid:
        raise BusinessError("Stock count not found.")
    if c["status"] != "open":
        raise BusinessError("This count is already closed.")
    return c


def count_set(store: Store, user: dict, count_id: str, entries: list[dict]) -> dict:
    bid = user["business_id"]
    _open_count(store, bid, count_id)
    lines = {ln["id"]: ln for ln in store.select("stock_count_lines", {"count_id": count_id})}
    for e in entries:
        ln = lines.get(e.get("line_id", ""))
        if not ln:
            continue
        patch = {}
        if "counted" in e:
            v = e["counted"]
            if v is not None and float(v) < 0:
                raise BusinessError("Counted quantity cannot be negative.")
            patch["counted"] = None if v is None else float(v)
        if e.get("reason") is not None:
            patch["reason"] = str(e["reason"])[:120]
        if patch:
            store.update("stock_count_lines", ln["id"], patch)
    return count_view(store, bid, count_id)


def count_scan(store: Store, user: dict, count_id: str, code: str, qty: float = 1) -> dict:
    """A scanned barcode adds `qty` to that product's counted quantity."""
    bid = user["business_id"]
    _open_count(store, bid, count_id)
    code = code.strip()
    p = next((x for x in store.select("products", {"business_id": bid}) if (x.get("barcode") or "").strip() == code), None)
    if not p:
        raise BusinessError(f"No product has the barcode {code}.")
    ln = next((x for x in store.select("stock_count_lines", {"count_id": count_id}) if x["product_id"] == p["id"]), None)
    if not ln:
        raise BusinessError("That product is not on this count sheet.")
    new = round((ln["counted"] or 0) + qty, 3)
    store.update("stock_count_lines", ln["id"], dict(counted=new))
    return dict(line_id=ln["id"], product=p["name"], counted=new, expected=ln["expected"])


def count_post(store: Store, user: dict, count_id: str) -> dict:
    bid = user["business_id"]
    c = _open_count(store, bid, count_id)
    adjusted, short, extra = 0, 0.0, 0.0
    for ln in store.select("stock_count_lines", {"count_id": count_id}):
        if ln["counted"] is None:
            continue
        p = store.get("products", ln["product_id"])
        now = services.wh_level(store, bid, p, c["warehouse_id"])
        diff = round(ln["counted"] - now, 3)
        if abs(diff) < 0.0001:
            continue
        services.add_movement(store, bid, p, diff, "count_adjust", None, None,
                              f"Stock count {c['number']}" + (f": {ln['reason']}" if ln.get("reason") else ""), user["id"], None, c["warehouse_id"])
        adjusted += 1
        if diff < 0:
            short += -diff * p["cost_price"]
        else:
            extra += diff * p["cost_price"]
    store.update("stock_counts", count_id, dict(status="posted", posted_at=services.now_iso()))
    services.trail(store, user, "post", "stock_count", count_id, f"{c['number']} adjusted {adjusted}, short {short:,.2f}, extra {extra:,.2f}")
    return dict(number=c["number"], adjusted=adjusted, shortage_value=round(short, 2), surplus_value=round(extra, 2))


def count_cancel(store: Store, user: dict, count_id: str) -> dict:
    c = _open_count(store, user["business_id"], count_id)
    services.trail(store, user, "cancel", "stock_count", count_id, c["number"])
    return store.update("stock_counts", count_id, dict(status="cancelled"))


# ============================================================ 4. batches and expiry
def expiry_report(store: Store, bid: str, within_days: int = 60, today: date | None = None) -> dict:
    today = today or date.today()
    prods = {p["id"]: p for p in store.select("products", {"business_id": bid})}
    rows = []
    for b in store.select("batch_info", {"business_id": bid}):
        p = prods.get(b["product_id"])
        exp = _d(b.get("expiry_date"))
        if not p or not exp:
            continue
        bal = dict(services.batch_balances(store, bid, p["id"]))
        rem = bal.get(b["batch"], 0.0)
        if rem <= 0.0001:
            continue
        left = (exp - today).days
        state = "expired" if left < 0 else "soon" if left <= 30 else "watch" if left <= within_days else "ok"
        if state == "ok":
            continue
        rows.append(dict(id=b["id"], product_id=p["id"], product=p["name"], unit=p["unit"], batch=b["batch"], expiry_date=exp.isoformat(),
                         days_left=left, remaining=rem, value=round(rem * p["cost_price"], 2), state=state))
    rows.sort(key=lambda r: r["days_left"])
    return dict(rows=rows, expired_value=round(sum(r["value"] for r in rows if r["state"] == "expired"), 2),
                at_risk_value=round(sum(r["value"] for r in rows if r["state"] in ("soon", "watch")), 2),
                expired=sum(1 for r in rows if r["state"] == "expired"), soon=sum(1 for r in rows if r["state"] == "soon"))


def batch_list(store: Store, bid: str, product_id: str) -> list[dict]:
    exp = services.batch_expiry(store, bid, product_id)
    today = date.today()
    return [dict(batch=b, remaining=r, expiry_date=exp.get(b), days_left=(_d(exp[b]) - today).days if exp.get(b) else None)
            for b, r in services.batch_balances(store, bid, product_id)]


def batch_set_expiry(store: Store, user: dict, product_id: str, batch: str, expiry: str | None, mfg: str | None) -> dict:
    bid = user["business_id"]
    p = store.get("products", product_id)
    if not p or p["business_id"] != bid:
        raise BusinessError("Product not found.")
    if expiry and _d(expiry) is None:
        raise BusinessError("Expiry date must look like 2027-03-31.")
    row = next(iter(store.select("batch_info", {"business_id": bid, "product_id": product_id, "batch": batch})), None)
    if not row:
        row = store.insert("batch_info", dict(business_id=bid, product_id=product_id, batch=batch))
    services.trail(store, user, "expiry", "product", product_id, f"{batch} {expiry}")
    return store.update("batch_info", row["id"], dict(expiry_date=expiry or None, mfg_date=mfg or None, last_alert=None))


def check_expiry(store: Store, bid: str) -> int:
    n = 0
    for r in expiry_report(store, bid, 30)["rows"]:
        row = store.get("batch_info", r["id"])
        if row.get("last_alert") == r["state"] or r["state"] not in ("expired", "soon"):
            continue
        services.notify(store, bid, f"{'Expired' if r['state'] == 'expired' else 'Expiring soon'}: {r['product']}",
                        f"Batch {r['batch']}: {r['remaining']:g} {r['unit']}, expiry {r['expiry_date']}.", roles=("warehouse_manager",),
                        kind="alert", entity="product", entity_id=r["product_id"])
        store.update("batch_info", r["id"], dict(last_alert=r["state"]))
        n += 1
    return n


# ============================================================ 5. recipe costing
def costing(store: Store, bid: str, raw_change_pct: float = 0.0) -> dict:
    """True cost and margin per finished good from its recipe at today's raw material prices (optionally +/- a price change)."""
    prods = {p["id"]: p for p in store.select("products", {"business_id": bid})}
    boms: dict[str, list[dict]] = defaultdict(list)
    for b in store.select("bom_items", {"business_id": bid}):
        boms[b["finished_product_id"]].append(b)
    k = 1 + raw_change_pct / 100.0
    rows = []
    for p in prods.values():
        if p["product_type"] != "finished_good":
            continue
        lines, mat, make = [], 0.0, None
        for b in boms.get(p["id"], []):
            raw = prods.get(b["raw_product_id"])
            if not raw:
                continue
            q = b["qty_per_unit"] * (1 + (b.get("allowance_pct") or 0) / 100)
            cost = round(q * raw["cost_price"] * k, 2)
            mat += cost
            lines.append(dict(raw=raw["name"], unit=raw["unit"], qty=round(q, 4), unit_cost=round(raw["cost_price"] * k, 2), cost=cost,
                              stock=raw["current_stock"], can_make=math.floor(raw["current_stock"] / q) if q > 0 else None))
        conv = float(p.get("conversion_cost") or 0)
        total = round(mat + conv, 2) if lines else None
        price = p["sale_price"]
        margin = round(price - total, 2) if total is not None else None
        rows.append(dict(product_id=p["id"], name=p["name"], unit=p["unit"], has_recipe=bool(lines), lines=lines,
                         material_cost=round(mat, 2), conversion_cost=conv, total_cost=total, book_cost=p["cost_price"],
                         sale_price=price, margin=margin, margin_pct=round(100 * margin / price, 1) if margin is not None and price > 0 else None,
                         can_make=min((ln["can_make"] for ln in lines if ln["can_make"] is not None), default=None)))
    rows.sort(key=lambda r: (r["margin_pct"] is None, r["margin_pct"] if r["margin_pct"] is not None else 0))
    return dict(rows=rows, raw_change_pct=raw_change_pct, losing_money=sum(1 for r in rows if r["margin"] is not None and r["margin"] < 0))


# ============================================================ 6. slow and dead stock
def slow_stock(store: Store, bid: str, days: int = 60, today: date | None = None) -> dict:
    today = today or date.today()
    last_out: dict[str, date] = {}
    for m in store.select("stock_movements", {"business_id": bid}):
        if m["quantity"] < 0 and m["movement_type"] in ("sale_out", "production_use"):
            d = _d(m["created_at"])
            if d and (m["product_id"] not in last_out or d > last_out[m["product_id"]]):
                last_out[m["product_id"]] = d
    rows = []
    for p in store.select("products", {"business_id": bid}):
        if p["current_stock"] <= 0:
            continue
        seen = last_out.get(p["id"])
        since = seen or _d(p["created_at"]) or today
        idle = (today - since).days
        if idle < days:
            continue
        rows.append(dict(product_id=p["id"], name=p["name"], type=p["product_type"], unit=p["unit"], stock=p["current_stock"],
                         last_moved=seen.isoformat() if seen else None, days_idle=idle, never_sold=seen is None,
                         value=round(p["current_stock"] * p["cost_price"], 2), level="dead" if idle >= days * 2 else "slow"))
    rows.sort(key=lambda r: -r["value"])
    return dict(rows=rows, days=days, total_value=round(sum(r["value"] for r in rows), 2),
                dead_value=round(sum(r["value"] for r in rows if r["level"] == "dead"), 2))


# ============================================================ 7. smart reorder
def smart_reorder(store: Store, bid: str, cover_days: int = 30, show_all: bool = False, today: date | None = None) -> dict:
    today = today or date.today()
    cutoff = (datetime.now(timezone.utc) - timedelta(days=90)).isoformat()
    used: dict[str, float] = defaultdict(float)
    for m in store.select("stock_movements", {"business_id": bid}):
        if m["quantity"] < 0 and m["created_at"] >= cutoff and m["movement_type"] in ("sale_out", "production_use"):
            used[m["product_id"]] += -m["quantity"]
    on_order: dict[str, float] = defaultdict(float)
    open_pos = {o["id"] for o in store.select("orders", {"business_id": bid, "order_type": "purchase_order"}) if o["status"] in ("ordered", "partial")}
    for it in store.select("order_items", {"business_id": bid}):
        if it["order_id"] in open_pos:
            on_order[it["product_id"]] += max(it["quantity"] - (it.get("received_qty") or 0), 0)
    rows = []
    for p in store.select("products", {"business_id": bid}, order_by="name"):
        vel = used.get(p["id"], 0) / 90.0
        lead = int(p.get("lead_days") or 7)
        stock, inbound, safety = p["current_stock"], on_order.get(p["id"], 0.0), p["moq_threshold"]
        point = vel * lead + safety
        have = stock + inbound
        if vel <= 0 and stock > safety:
            continue
        status = "order_now" if have <= point else "soon" if have <= point * 1.25 else "ok"
        if status == "ok" and not show_all:
            continue
        target = vel * (lead + cover_days) + safety
        suggest = max(math.ceil(target - have), 0) if status != "ok" else 0
        cover = round(stock / vel, 1) if vel > 0 else None
        rows.append(dict(product_id=p["id"], name=p["name"], type=p["product_type"], unit=p["unit"], stock=stock, on_order=round(inbound, 2),
                         daily_use=round(vel, 2), days_cover=cover, lead_days=lead, reorder_point=round(point, 1), suggested_qty=suggest,
                         status=status, stockout_on=(today + timedelta(days=int(cover))).isoformat() if cover is not None else None,
                         last_supplier=p.get("last_supplier_name"), last_rate=p.get("last_order_rate")))
    order = {"order_now": 0, "soon": 1, "ok": 2}
    rows.sort(key=lambda r: (order[r["status"]], r["days_cover"] if r["days_cover"] is not None else 9999))
    return dict(rows=rows, cover_days=cover_days, order_now=sum(1 for r in rows if r["status"] == "order_now"))


# ============================================================ 9. supplier ratings
def supplier_ratings(store: Store, bid: str, today: date | None = None) -> list[dict]:
    today = today or date.today()
    pos = [o for o in store.select("orders", {"business_id": bid, "order_type": "purchase_order"})]
    items_by_order: dict[str, list[dict]] = defaultdict(list)
    for it in store.select("order_items", {"business_id": bid}):
        items_by_order[it["order_id"]].append(it)
    by_sup: dict[str, list[dict]] = defaultdict(list)
    for o in pos:
        by_sup[o["partner_name"]].append(o)
    out = []
    for name, orders in by_sup.items():
        orders.sort(key=lambda o: o["created_at"])
        timed = [o for o in orders if o.get("eta_date") and o.get("received_date")]
        on_time = [o for o in timed if _d(o["received_date"]) <= _d(o["eta_date"])]
        late_open = [o for o in orders if o["status"] in ("ordered", "partial") and o.get("eta_date") and _d(o["eta_date"]) < today]
        done = [o for o in orders if o["status"] in ("confirmed", "partial")]
        ordered_q = sum(i["quantity"] for o in done for i in items_by_order[o["id"]])
        got_q = sum(min(i.get("received_qty") or 0, i["quantity"]) for o in done for i in items_by_order[o["id"]])
        fill = got_q / ordered_q if ordered_q > 0 else None
        prices: dict[str, list[float]] = defaultdict(list)
        for o in orders:
            for i in items_by_order[o["id"]]:
                prices[i["product_id"]].append(i["unit_price"])
        ch = [100 * (v[-1] - v[0]) / v[0] for v in prices.values() if len(v) >= 2 and v[0] > 0]
        avg_ch = round(sum(ch) / len(ch), 1) if ch else None
        t_score = (len(on_time) / len(timed)) if timed else None
        score = 100 * (0.5 * (t_score if t_score is not None else 0.8) - 0.1 * min(len(late_open), 3) / 3 * 0 +
                       0.3 * (fill if fill is not None else 0.8) +
                       0.2 * (1 - min(max(avg_ch or 0, 0), 20) / 20))
        score = max(0, round(score - 10 * len(late_open)))
        out.append(dict(supplier=name, orders=len(orders), spent=round(sum(o["grand_total"] for o in orders), 2),
                        on_time_pct=round(100 * t_score) if t_score is not None else None, timed_orders=len(timed),
                        fill_pct=round(100 * fill) if fill is not None else None, late_open=len(late_open),
                        price_change_pct=avg_ch, score=min(score, 100), stars=max(1, min(5, round(min(score, 100) / 20))),
                        last_order=orders[-1]["created_at"][:10]))
    out.sort(key=lambda r: (-r["score"], -r["spent"]))
    return out
