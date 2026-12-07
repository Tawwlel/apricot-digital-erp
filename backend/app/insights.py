"""Dashboard tiles, global search and Excel/CSV import."""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta

from . import services
from .services import BusinessError
from .store import Store


# ---------------------------------------------------------------- dashboard
def dashboard(store: Store, user: dict) -> dict:
    """Numbers each role may see. Profit and expenses are never here (CEO vault only)."""
    bid, role = user["business_id"], user["role"]
    ceo = role == "co_ceo"
    today, month = date.today(), date.today().strftime("%Y-%m")
    orders = store.select("orders", {"business_id": bid})
    sales = [o for o in orders if o["order_type"] == "sale_invoice"]
    biz = store.get("businesses", bid) or {}
    service = biz.get("sector") == "service"
    simple = biz.get("ui_mode") == "simple"
    all_sales, sales = sales, [o for o in sales if o.get("status") != "opening"]   # opening dues count as owed, not as sales
    out: dict = dict(role=role, tiles=[], sales_series=[])
    if ceo or role in ("sales_staff", "finance_manager"):
        day_total = round(sum(o["subtotal"] for o in sales if o["created_at"][:10] == today.isoformat()), 2)
        month_total = round(sum(o["subtotal"] for o in sales if o["created_at"].startswith(month)), 2)
        out["tiles"] += [dict(key="sales_today", label="Sales today", value=day_total, money=True),
                         dict(key="sales_month", label="Sales this month", value=month_total, money=True)]
        by_day: dict[str, float] = defaultdict(float)
        for o in sales:
            by_day[o["created_at"][:10]] += o["subtotal"]
        out["sales_series"] = [dict(day=(today - timedelta(days=i)).isoformat()[5:], sales=round(by_day.get((today - timedelta(days=i)).isoformat(), 0), 2)) for i in range(13, -1, -1)]
        out["top_customers"] = sorted(
            [dict(name=n, total=round(t, 2)) for n, t in _sum_by(sales, "partner_name", month).items()], key=lambda r: -r["total"])[:5]
    if ceo or role == "finance_manager":
        recv = sum(o["grand_total"] - o["amount_paid"] for o in all_sales)
        overdue = [o for o in all_sales if o["grand_total"] > o["amount_paid"] + 0.009 and o.get("due_date") and o["due_date"][:10] < today.isoformat()]
        pay = sum(o["grand_total"] - o["amount_paid"] for o in orders if o["order_type"] == "purchase_order")
        out["tiles"] += [dict(key="receivable", label="Customers owe us", value=round(recv, 2), money=True),
                         dict(key="overdue", label="Overdue invoices", value=len(overdue), warn=len(overdue) > 0)]
        if not service:
            out["tiles"].append(dict(key="payable", label="We owe suppliers", value=round(pay, 2), money=True))
    if not service and (ceo or role in ("warehouse_manager", "sales_staff", "finance_manager")):
        low = [p for p in store.select("products", {"business_id": bid}) if p["current_stock"] <= p["moq_threshold"]]
        out["tiles"].append(dict(key="low_stock", label="Products low on stock", value=len(low), warn=len(low) > 0))
        out["low_stock"] = [dict(name=p["name"], stock=p["current_stock"], minimum=p["moq_threshold"], unit=p["unit"]) for p in low[:6]]
    if not simple and (ceo or role in ("sales_staff", "warehouse_manager")):
        new = len(store.select("order_requests", {"business_id": bid, "status": "new"}))
        out["tiles"].append(dict(key="inbox", label="Orders waiting to confirm", value=new, warn=new > 0, go="inbox"))
    if not service and not simple and (ceo or role == "warehouse_manager"):
        waiting = [o for o in orders if o["order_type"] == "purchase_order" and o["status"] in ("ordered", "partial")]
        out["tiles"].append(dict(key="on_order", label="Purchase orders to receive", value=len(waiting), go="purchasing"))
    if not simple and (ceo or role == "hr_manager"):
        emps = store.select("hr_employees", {"business_id": bid, "active": True})
        marked = {a["employee_id"] for a in store.select("attendance", {"business_id": bid, "day": today.isoformat()})}
        out["tiles"] += [dict(key="staff", label="Employees", value=len(emps)),
                         dict(key="unmarked", label="Attendance not marked today", value=len([e for e in emps if e["id"] not in marked]), warn=bool(emps) and len(marked) < len(emps), go="hr")]
    return out


def _sum_by(orders: list[dict], key: str, month: str) -> dict[str, float]:
    t: dict[str, float] = defaultdict(float)
    for o in orders:
        if o["created_at"].startswith(month):
            t[o[key]] += o["subtotal"]
    return t


# ---------------------------------------------------------------- global search
def search(store: Store, user: dict, q: str) -> list[dict]:
    q = (q or "").strip().lower()
    if len(q) < 2:
        return []
    bid, role = user["business_id"], user["role"]
    res: list[dict] = []
    for p in (x for x in store.select("products", {"business_id": bid}) if not x.get("archived")):
        hay = " ".join(str(p.get(k) or "") for k in ("name", "brand_company", "barcode", "warehouse_rack")).lower()
        if q in hay:
            res.append(dict(kind="Product", title=p["name"], sub=f"{p['current_stock']:g} {p['unit']} in stock" + (f" · barcode {p['barcode']}" if p.get("barcode") else ""),
                            go="products", exact=(p.get("barcode") or "").lower() == q))
    for p in (x for x in store.select("parties", {"business_id": bid}) if not x.get("archived")):
        if q in " ".join(str(p.get(k) or "") for k in ("name", "phone", "email", "location", "ntn", "strn")).lower():
            res.append(dict(kind="Customer" if p["party_type"] == "customer" else "Supplier", title=p["name"],
                            sub=" · ".join(x for x in (p.get("phone"), p.get("location")) if x), go="sales" if p["party_type"] == "customer" and role in ("sales_staff", "finance_manager", "co_ceo") else "orders"))
    for o in store.select("orders", {"business_id": bid}, order_by="created_at", desc=True, limit=500):
        if q in f"{o['order_number']} {o['partner_name']} {o.get('fbr_invoice_number') or ''}".lower():
            res.append(dict(kind={"sale_invoice": "Invoice", "purchase_order": "Purchase order", "rfq_quote": "Quote"}[o["order_type"]],
                            title=o["order_number"], sub=f"{o['partner_name']} · {o['grand_total']:,.2f} · {o['created_at'][:10]}", go="orders"))
    res.sort(key=lambda r: (not r.get("exact"), r["kind"]))
    return res[:40]


# ---------------------------------------------------------------- import
def _norm_keys(row: dict) -> dict:
    return {str(k).strip().lower().replace(" ", "_"): (v.strip() if isinstance(v, str) else v) for k, v in row.items() if k is not None}


def _num(v, default=0.0):
    try:
        return float(str(v).replace(",", "")) if v not in (None, "") else default
    except ValueError:
        raise ValueError(f"'{v}' is not a number") from None


_DATE_KEYS = ("date_added", "date", "created", "created_at", "added", "added_on", "since", "joined")
_SERIAL_KEYS = ("serial_no", "serial", "sr_no", "sr", "s_no", "sno", "no", "number", "code")


def _ordered(rows: list[dict]) -> list[tuple[int, dict, str | None]]:
    """Rows oldest first: by the file's date (and time) when it has one, then by serial number, then file order.
    Returns (row number in the file, row, timestamp to store or None)."""
    from .salesimport import natural, parse_datetime
    out = []
    for i, raw in enumerate(rows, start=2):
        r = _norm_keys(raw)
        stamp = None; key = (date.min, 0)
        v = next((r[k] for k in _DATE_KEYS if r.get(k) not in (None, "")), None)
        if v is not None:
            try:
                d, secs = parse_datetime(v)
                key = (d, secs if secs is not None else 9 * 3600)
                stamp = f"{d.isoformat()}T{key[1] // 3600:02d}:{(key[1] // 60) % 60:02d}:{key[1] % 60:02d}+00:00"
            except ValueError:
                pass                       # an unreadable date never blocks a product or a contact: it keeps its place in the file
        ser = next((str(r[k]) for k in _SERIAL_KEYS if r.get(k) not in (None, "")), "")
        out.append((key, natural(ser), i, raw, stamp))
    dated = any(x[4] for x in out); serialed = any(x[1] != [""] for x in out)
    out.sort(key=lambda x: (x[0] if dated else (date.min, 0), x[1] if serialed else [], x[2]))
    res, last = [], None
    for x in out:
        st = x[4]
        if st:                                   # rows with the same date and time keep their order by differing by a second
            cur = datetime.fromisoformat(st)
            if last is not None and cur <= last:
                cur = last + timedelta(seconds=1)
            last = cur; st = cur.isoformat()
        res.append((x[2], x[3], st))
    return res


def import_rows(store: Store, user: dict, kind: str, rows: list[dict], dry_run: bool, mode: str = "skip") -> dict:
    """Import products or customers/suppliers. mode "skip" leaves existing records alone; "update" refreshes them.

    Every real import is recorded as a batch so it can be undone with one click.
    """
    import json
    bid = user["business_id"]
    if len(rows) > 2000:
        raise BusinessError("Import at most 2000 rows at a time.")
    if mode not in ("skip", "update"):
        raise BusinessError("Mode must be skip or update.")
    ok, errors, created, updated, new_ids = 0, [], 0, 0, []
    if kind == "products":
        have = {(p["name"].lower(), p["product_type"]): p for p in store.select("products", {"business_id": bid}) if not p.get("archived")}
        for i, raw, stamp in _ordered(rows):
            r = _norm_keys(raw)
            try:
                name = str(r.get("name") or "").strip()
                if not name:
                    raise ValueError("name is empty")
                t = str(r.get("type") or r.get("product_type") or "raw_material").lower()
                ptype = ("service" if t.startswith("serv") else "finished_good" if t.startswith("fin") or t.startswith("sale") or t.startswith("prod") or t.startswith("good")
                         else "raw_material")
                data = dict(product_type=ptype, name=name, brand_company=r.get("brand") or r.get("brand_company"), unit=str(r.get("unit") or ("service" if ptype == "service" else "units")),
                            moq_threshold=_num(r.get("min_stock") or r.get("minimum"), 10), cost_price=_num(r.get("cost_price") or r.get("cost")),
                            sale_price=_num(r.get("sale_price") or r.get("price")), warehouse_rack=str(r.get("rack") or "Rack-A1"),
                            barcode=str(r.get("barcode")) if r.get("barcode") else None)
                if r.get("tax_rate") not in (None, ""):
                    data["tax_rate"] = _num(r["tax_rate"])
                stock = _num(r.get("stock") or r.get("opening_stock"))
                if min(data["moq_threshold"], data["cost_price"], data["sale_price"], stock) < 0:
                    raise ValueError("numbers cannot be negative")
                if ptype == "service":
                    data["moq_threshold"], stock = -1, 0
                existing = have.get((name.lower(), ptype))
                if existing:
                    if mode == "skip":
                        raise ValueError("already exists, skipped")
                    if not dry_run:
                        patch = {k: v for k, v in dict(unit=data["unit"], sale_price=data["sale_price"] or existing["sale_price"],
                                                       cost_price=data["cost_price"] or existing["cost_price"], barcode=data["barcode"] or existing.get("barcode"),
                                                       brand_company=data["brand_company"] or existing.get("brand_company")).items()}
                        store.update("products", existing["id"], patch)
                        updated += 1
                    ok += 1
                    continue
                if not dry_run:
                    p = store.insert("products", dict(business_id=bid, **data, **({"created_at": stamp} if stamp else {})))
                    new_ids.append(p["id"])
                    if stock > 0:
                        services.add_movement(store, bid, p, stock, "adjustment", "OPENING", None, "Imported opening stock", user["id"])
                    created += 1
                have[(name.lower(), ptype)] = {"id": "", "sale_price": 0, "cost_price": 0}
                ok += 1
            except ValueError as e:
                errors.append(dict(row=i, error=str(e)))
    elif kind == "parties":
        have = {(p["name"].lower(), p["party_type"]): p for p in store.select("parties", {"business_id": bid}) if not p.get("archived")}
        for i, raw, stamp in _ordered(rows):
            r = _norm_keys(raw)
            try:
                name = str(r.get("name") or "").strip()
                if not name:
                    raise ValueError("name is empty")
                t = str(r.get("type") or r.get("party_type") or "customer").lower()
                ptype = "supplier" if t.startswith("sup") or t.startswith("ven") else "customer"
                data = dict(party_type=ptype, name=name, phone=str(r.get("phone") or "") or None, email=str(r.get("email") or "") or None,
                            location=str(r.get("city") or r.get("location") or "") or None, ntn=str(r.get("ntn") or "") or None,
                            strn=str(r.get("strn") or "") or None, address=str(r.get("address") or "") or None,
                            credit_days=int(_num(r.get("credit_days"), 0)))
                existing = have.get((name.lower(), ptype))
                if existing:
                    if mode == "skip":
                        raise ValueError("already exists, skipped")
                    if not dry_run:
                        store.update("parties", existing["id"], {k: v for k, v in data.items() if v not in (None, "") and k not in ("party_type", "name")})
                        updated += 1
                    ok += 1
                    continue
                if not dry_run:
                    p = store.insert("parties", dict(business_id=bid, **data, **({"created_at": stamp} if stamp else {})))
                    new_ids.append(p["id"])
                    created += 1
                have[(name.lower(), ptype)] = {"id": ""}
                ok += 1
            except ValueError as e:
                errors.append(dict(row=i, error=str(e)))
    else:
        raise BusinessError("Unknown import type.")
    batch_id = None
    if not dry_run:
        services.trail(store, user, "import", kind, "", f"{created} created, {updated} updated, {len(errors)} skipped")
        if new_ids:
            batch_id = store.insert("import_batches", dict(business_id=bid, kind=kind, ids=json.dumps(new_ids),
                                                          summary=f"{created} {kind} added"))["id"]
    return dict(ok=ok, created=created, updated=updated, errors=errors, dry_run=dry_run, batch_id=batch_id)


def undo_import(store: Store, user: dict, batch_id: str) -> dict:
    """Remove exactly what one import added. Refuses if any of it has since been used in a document."""
    import json
    bid = user["business_id"]
    b = store.get("import_batches", batch_id)
    if not b or b["business_id"] != bid:
        raise BusinessError("Import not found.")
    if b.get("undone"):
        raise BusinessError("This import was already undone.")
    if b["kind"] == "sales":
        if user["role"] not in ("co_ceo", "finance_manager", "sales_staff"):
            raise BusinessError("Only the owner, finance manager or sales staff can undo a sales import.")
        from . import salesimport
        return salesimport.undo(store, user, b)
    ids = json.loads(b["ids"])
    if b["kind"] == "products":
        used = {i["product_id"] for i in store.select("order_items", {"business_id": bid})}
        moves = store.select("stock_movements", {"business_id": bid})
        blocked = [pid for pid in ids if pid in used or any(m["product_id"] == pid and m["note"] != "Imported opening stock" for m in moves)]
        if blocked:
            raise BusinessError(f"{len(blocked)} imported product(s) have already been used in orders or stock moves, so this import cannot be undone safely.")
        for pid in ids:
            p = store.get("products", pid)
            left = float(p["current_stock"])
            if left:   # the stock ledger is never edited: reverse the opening stock with a new entry
                services.add_movement(store, bid, p, -left, "adjustment", "OPENING", None, "Import undone", user["id"])
            store.update("products", pid, dict(archived=True, moq_threshold=-1))
    else:
        used = {o["party_id"] for o in store.select("orders", {"business_id": bid})}
        blocked = [pid for pid in ids if pid in used]
        if blocked:
            raise BusinessError(f"{len(blocked)} imported contact(s) already have documents, so this import cannot be undone safely.")
        for pid in ids:
            store.update("parties", pid, dict(archived=True))
    store.update("import_batches", batch_id, dict(undone=True))
    services.trail(store, user, "undo_import", b["kind"], batch_id, b["summary"])
    return dict(removed=len(ids))
