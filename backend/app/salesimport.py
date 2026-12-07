"""Import past sales from Excel. Rows are grouped into invoices, sorted oldest first, and written with their own dates,
so reports, "who owes whom" and daily closing look exactly as if each sale had been entered on the day it happened."""
from __future__ import annotations

import json
import re
from collections import defaultdict
from datetime import date, datetime, timedelta

from . import services
from .store import Store, atomic

MAX_ROWS = 5000
MONTHS = {m: i + 1 for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split())}


def _num(v, default: float | None = 0.0) -> float | None:
    if v in (None, ""):
        return default
    try:
        return float(str(v).replace(",", "").replace("%", "").strip())
    except ValueError:
        raise ValueError(f"'{v}' is not a number") from None


def parse_date(v, day_first: bool = True) -> date:
    """Excel serial numbers, ISO dates, 31/12/2025, 31-12-25, 31.12.2025 and 31-Dec-2025 all work."""
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        if 20000 < float(v) < 80000:
            return date(1899, 12, 30) + timedelta(days=int(v))
        raise ValueError(f"'{v}' is not a date")
    s = str(v or "").strip()
    if not s:
        raise ValueError("date is empty")
    if re.fullmatch(r"\d{5}(\.\d+)?", s):
        return parse_date(float(s))
    m = re.fullmatch(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?:[T ].*)?", s)
    if m:
        y, mo, d = map(int, m.groups())
    else:
        m = re.fullmatch(r"(\d{1,2})[-/. ]([A-Za-z]{3})[A-Za-z]*[-/. ,]*(\d{2,4})", s)
        if m and m.group(2).lower() in MONTHS:
            d, mo, y = int(m.group(1)), MONTHS[m.group(2).lower()], int(m.group(3))
        else:
            m = re.fullmatch(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{2,4})(?:[T ].*)?", s)
            if not m:
                raise ValueError(f"'{s}' is not a date")
            a, b, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
            d, mo = (a, b) if day_first else (b, a)
            if mo > 12 and d <= 12:
                d, mo = mo, d
    if y < 100:
        y += 2000
    try:
        out = date(y, mo, d)
    except ValueError:
        raise ValueError(f"'{s}' is not a real date") from None
    if out > date.today():
        raise ValueError(f"{out.isoformat()} is in the future")
    if out.year < 2000:
        raise ValueError(f"{out.isoformat()} is too long ago")
    return out


def parse_time(v) -> int | None:
    """Seconds since midnight from 14:30, 2:30 PM, 14:30:15 or an Excel fraction of a day (0.604 = 14:30). None if there is none."""
    if v in (None, ""):
        return None
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        f = float(v) % 1
        return int(round(f * 86400)) % 86400 if 0 <= float(v) < 80000 and (f or float(v) < 1) else None
    m = re.search(r"(\d{1,2}):(\d{2})(?::(\d{2}))?\s*([ap]\.?m\.?)?", str(v).strip(), re.I)
    if not m:
        raise ValueError(f"'{v}' is not a time")
    h, mi, se = int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)
    ap = (m.group(4) or "").lower().replace(".", "")
    if ap == "pm" and h < 12:
        h += 12
    if ap == "am" and h == 12:
        h = 0
    if h > 23 or mi > 59 or se > 59:
        raise ValueError(f"'{v}' is not a time")
    return h * 3600 + mi * 60 + se


def parse_datetime(v, day_first: bool = True) -> tuple[date, int | None]:
    """A date and, when the cell also holds a time, the time of day."""
    secs = None
    if isinstance(v, (int, float)) and not isinstance(v, bool) and 20000 < float(v) < 80000 and float(v) % 1:
        secs = parse_time(float(v) % 1)
    elif isinstance(v, datetime):
        secs = v.hour * 3600 + v.minute * 60 + v.second or None
        v = v.date()
    elif isinstance(v, str) and re.search(r"\d{1,2}:\d{2}", v):
        secs = parse_time(v)
    return parse_date(v if not isinstance(v, str) else re.sub(r"[T ]*\d{1,2}:\d{2}.*$", "", v.strip()), day_first), secs


def natural(s: str) -> list:
    """INV-2 sorts before INV-10: numbers inside a serial are compared as numbers."""
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s or "")]


def _first(r: dict, *keys):
    for k in keys:
        if r.get(k) not in (None, ""):
            return r[k]
    return None


def run(store: Store, user: dict, rows: list[dict], dry_run: bool, opts: dict) -> dict:
    bid = user["business_id"]
    if len(rows) > MAX_ROWS:
        raise services.BusinessError(f"Import at most {MAX_ROWS} sale lines at a time.")
    day_first = opts.get("date_order", "day") != "month"
    default_paid = opts.get("default_paid", "full")
    create_missing = opts.get("create_missing", True)
    affect_stock = bool(opts.get("affect_stock", False))
    cur = (store.get("businesses", bid) or {}).get("currency") or "PKR"

    customers = {p["name"].lower(): p for p in store.select("parties", {"business_id": bid, "party_type": "customer"}) if not p.get("archived")}
    products = {p["name"].lower(): p for p in store.select("products", {"business_id": bid}) if not p.get("archived")}
    taken = {o["order_number"] for o in store.select("orders", {"business_id": bid, "order_type": "sale_invoice"})}

    errors: list[dict] = []
    bad_keys: set[tuple] = set()          # invoices that have at least one unreadable line: the whole invoice is held back
    groups: dict[tuple, dict] = {}
    order_of: list[tuple] = []
    for i, raw in enumerate(rows, start=2):
        r = {str(k).strip().lower().replace(" ", "_"): (v.strip() if isinstance(v, str) else v) for k, v in raw.items() if k is not None}
        if not any(v not in (None, "") for v in r.values()):
            continue
        no0 = str(_first(r, "invoice_no", "invoice", "invoice_number", "inv_no", "bill_no", "serial_no", "serial") or "").strip()
        try:
            d, secs = parse_datetime(r.get("date"), day_first)
            if secs is None and r.get("time") not in (None, ""):
                secs = parse_time(r.get("time"))
            cust = str(_first(r, "customer", "client", "party") or "").strip()
            item = str(_first(r, "item", "product", "description") or "").strip()
            if not cust:
                raise ValueError("customer is empty")
            if not item:
                raise ValueError("item is empty")
            qty = _num(r.get("qty") if r.get("qty") not in (None, "") else r.get("quantity"), None)
            price = _num(_first(r, "price", "rate", "unit_price"), None)
            amount = _num(r.get("amount"), None)
            if qty is None:
                qty = 1.0 if (price is not None or amount is not None) else None
            if qty is None or qty <= 0:
                raise ValueError("quantity must be more than zero")
            if price is None and amount is not None:
                price = round(amount / qty, 4)
            if price is None or price <= 0:
                raise ValueError("price (or amount) must be more than zero")
            tax = _num(r.get("tax"), 0.0)
            if tax < 0 or tax > 100:
                raise ValueError("tax must be between 0 and 100")
            no = str(_first(r, "invoice_no", "invoice", "invoice_number", "inv_no", "bill_no", "serial_no", "serial") or "").strip()
            key = ("no", no.lower()) if no else ("day", d.isoformat(), cust.lower())
            g = groups.get(key)
            if g is None:
                g = groups[key] = dict(no=no, date=d, customer=cust, lines=[], paid=[], status=set(), method="", due=None, rows=[], secs=None)
                order_of.append(key)
            elif g["date"] != d or g["customer"].lower() != cust.lower():
                raise ValueError(f"invoice {no} appears with a different date or customer on another row")
            g["rows"].append(i)
            if secs is not None and (g["secs"] is None or secs < g["secs"]):
                g["secs"] = secs
            g["lines"].append(dict(item=item, qty=qty, price=price, tax=tax, cost=_num(r.get("cost"), None)))
            p = _num(_first(r, "paid", "amount_paid", "received"), None)
            if p is not None:
                g["paid"].append(p)
            st = str(r.get("status") or "").strip().lower()
            if st:
                g["status"].add(st)
            if r.get("method"):
                g["method"] = str(r["method"]).strip().lower()
            if r.get("due_date"):
                g["due"] = parse_date(r["due_date"], day_first)
        except ValueError as e:
            errors.append(dict(row=i, error=str(e)))
            if no0:
                bad_keys.add(("no", no0.lower()))

    bad_rows = {e["row"] for e in errors}
    invoices, skipped = [], 0
    for key in order_of:
        g = groups[key]
        if key in bad_keys or any(rn in bad_rows for rn in g["rows"]):
            skipped += 1                       # one bad line holds back its whole invoice, so no invoice is half imported
            errors.append(dict(row=g["rows"][0], error=f"invoice {g['no'] or g['customer']} skipped because of the error above"))
            continue
        if g["no"] and g["no"] in taken:
            errors.append(dict(row=g["rows"][0], error=f"invoice {g['no']} already exists, skipped")); skipped += 1
            continue
        subtotal = round(sum(l["qty"] * l["price"] for l in g["lines"]), 2)
        tax_total = round(sum(l["qty"] * l["price"] * l["tax"] / 100 for l in g["lines"]), 2)
        total = round(subtotal + tax_total, 2)
        if g["paid"]:
            paid = g["paid"][0] if len(set(g["paid"])) == 1 else round(sum(g["paid"]), 2)
        elif any(s.startswith(("paid", "cleared", "received")) for s in g["status"]):
            paid = total
        elif any(s.startswith(("unpaid", "credit", "due", "pending", "open")) for s in g["status"]):
            paid = 0.0
        else:
            paid = total if default_paid == "full" else 0.0
        if paid < 0 or paid > total + 0.01:
            errors.append(dict(row=g["rows"][0], error=f"amount paid {paid:g} is more than the invoice total {total:g}, skipped")); skipped += 1
            continue
        paid = min(paid, total)
        invoices.append(dict(g, subtotal=subtotal, tax_total=tax_total, total=total, paid=round(paid, 2)))

    # oldest first: by date, then time of day (9:00 when the file has none), then serial number (INV-2 before INV-10), then file order
    invoices.sort(key=lambda g: (g["date"], g["secs"] if g["secs"] is not None else 9 * 3600, natural(g["no"]), g["rows"][0]))
    new_customers = sorted({g["customer"] for g in invoices if g["customer"].lower() not in customers})
    new_products = sorted({l["item"] for g in invoices for l in g["lines"] if l["item"].lower() not in products})
    if (new_customers or new_products) and not create_missing:
        raise services.BusinessError(f"{len(new_customers)} customer(s) and {len(new_products)} product(s) in the file are not in your lists yet. Tick 'Add missing customers and products' or import them first.")
    summary = dict(invoices=len(invoices), lines=sum(len(g["lines"]) for g in invoices), total=round(sum(g["total"] for g in invoices), 2),
                   paid=round(sum(g["paid"] for g in invoices), 2), unpaid=round(sum(g["total"] - g["paid"] for g in invoices), 2),
                   first=invoices[0]["date"].isoformat() if invoices else None, last=invoices[-1]["date"].isoformat() if invoices else None,
                   new_customers=len(new_customers), new_products=len(new_products), currency=cur)
    preview = [dict(date=g["date"].isoformat(), number=g["no"] or "(auto)", customer=g["customer"], lines=len(g["lines"]), total=g["total"], paid=g["paid"]) for g in invoices[:10]]
    out = dict(ok=len(invoices), created=0, updated=0, errors=errors[:200], error_count=len(errors), skipped=skipped, dry_run=dry_run, batch_id=None, summary=summary, preview=preview)
    if dry_run or not invoices:
        return out
    batch_id = _write(store, user, invoices, customers, products, taken, create_missing, affect_stock)
    out.update(created=len(invoices), batch_id=batch_id)
    return out


@atomic
def _write(store: Store, user: dict, invoices: list[dict], customers: dict, products: dict, taken: set, create_missing: bool, affect_stock: bool) -> str:
    bid = user["business_id"]
    year = date.today().year
    n = len(store.select("orders", {"business_id": bid})) + 1
    made = dict(orders=[], parties=[], products=[])
    wh = services.ensure_warehouses(store, bid)
    per_day: dict[str, int] = defaultdict(int)
    for g in invoices:
        c = customers.get(g["customer"].lower())
        if c is None:
            c = store.insert("parties", dict(business_id=bid, party_type="customer", name=g["customer"]))
            customers[g["customer"].lower()] = c; made["parties"].append(c["id"])
        number = g["no"]
        if not number:
            while True:
                number = f"INV-{n:05d}"; n += 1
                if number not in taken:
                    break
        taken.add(number)
        k = per_day[g["date"].isoformat()]; per_day[g["date"].isoformat()] += 1
        base = g["secs"] if g["secs"] is not None else 9 * 3600 + k      # no time in the file: 9:00 plus one second per invoice, so the order within a day is kept
        base = min(base, 86399)
        stamp = f"{g['date'].isoformat()}T{base // 3600:02d}:{(base // 60) % 60:02d}:{base % 60:02d}+00:00"
        due = g["due"] or (g["date"] + timedelta(days=int(c.get("credit_days") or 30)))
        method = g["method"] if g["method"] in ("cash", "bank_transfer", "cheque", "credit") else ("bank_transfer" if g["method"].startswith("bank") else "cash" if g["paid"] else "credit")
        if method == "credit" and g["paid"]:
            method = "cash"
        o = store.insert("orders", dict(business_id=bid, order_number=number, order_type="sale_invoice", party_id=c["id"], partner_name=c["name"],
                                        batch_serial_number="IMPORT", subtotal=g["subtotal"], tax_total=g["tax_total"], grand_total=g["total"], amount_paid=g["paid"],
                                        payment_method=method, due_date=due.isoformat() if g["paid"] < g["total"] else None, status="confirmed", created_by=user["id"], created_at=stamp))
        made["orders"].append(o["id"])
        for l in g["lines"]:
            p = products.get(l["item"].lower())
            if p is None:
                p = store.insert("products", dict(business_id=bid, product_type="finished_good", name=l["item"], unit="units", current_stock=0, moq_threshold=10,
                                                  cost_price=l["cost"] or 0, sale_price=l["price"], warehouse_rack="Rack-A1"))
                products[l["item"].lower()] = p; made["products"].append(p["id"])
            cost = l["cost"] if l["cost"] is not None else p["cost_price"]
            rate = round(l["qty"] * l["price"] * l["tax"] / 100, 2)
            store.insert("order_items", dict(business_id=bid, order_id=o["id"], product_id=p["id"], product_name=p["name"], quantity=l["qty"], unit_price=l["price"], unit_cost=cost,
                                             line_total=round(l["qty"] * l["price"], 2), tax_rate=l["tax"], tax_amount=rate, created_at=stamp))
            if affect_stock and p["product_type"] != "service":
                services.add_movement(store, bid, p, -l["qty"], "sale_out", None, o["id"], "Imported sale", user["id"], stamp)
                p = store.get("products", p["id"]); products[l["item"].lower()] = p
        if g["paid"] > 0:
            store.insert("payments", dict(business_id=bid, order_id=o["id"], direction="in", amount=g["paid"], method=method, note="Imported sale", created_at=stamp))
    services.trail(store, user, "import", "sales", "", f"{len(made['orders'])} past invoices")
    return store.insert("import_batches", dict(business_id=bid, kind="sales", ids=json.dumps(made), summary=f"{len(made['orders'])} past invoices added"))["id"]


@atomic
def undo(store: Store, user: dict, batch: dict) -> dict:
    """Remove exactly what one sales import added. Refuses if any of those invoices has since been paid, credited or changed."""
    bid = user["business_id"]
    made = json.loads(batch["ids"])
    pays = defaultdict(list)
    for p in store.select("payments", {"business_id": bid}):
        pays[p["order_id"]].append(p)
    notes = {c["order_id"] for c in store.select("credit_notes", {"business_id": bid})}
    touched = []
    for oid in made["orders"]:
        o = store.get("orders", oid)
        if not o:
            continue
        mine = pays.get(oid, [])
        if oid in notes or len(mine) > 1 or (mine and any(p["note"] != "Imported sale" for p in mine)) or abs(sum(p["amount"] for p in mine) - o["amount_paid"]) > 0.01:
            touched.append(o["order_number"])
    if touched:
        raise services.BusinessError(f"{len(touched)} imported invoice(s) have since been paid, credited or changed (for example {touched[0]}), so this import cannot be undone safely.")
    moves = defaultdict(list)
    for m in store.select("stock_movements", {"business_id": bid}):
        if m.get("order_id") in set(made["orders"]) and m["note"] == "Imported sale":
            moves[m["product_id"]].append(m)
    for pid, ms in moves.items():
        p = store.get("products", pid)
        back = -sum(m["quantity"] for m in ms)
        if back:
            services.add_movement(store, bid, p, back, "adjustment", None, None, "Sales import undone", user["id"])
    for oid in made["orders"]:
        for it in store.select("order_items", {"order_id": oid}):
            store.delete("order_items", it["id"])
        for p in pays.get(oid, []):
            store.delete("payments", p["id"])
        store.delete("orders", oid)
    for pid in made["products"]:
        if not any(i["product_id"] == pid for i in store.select("order_items", {"business_id": bid})):
            store.update("products", pid, dict(archived=True, moq_threshold=-1))
    for cid in made["parties"]:
        if not store.select("orders", {"business_id": bid, "party_id": cid}):
            store.update("parties", cid, dict(archived=True))
    store.update("import_batches", batch["id"], dict(undone=True))
    services.trail(store, user, "undo_import", "sales", batch["id"], batch["summary"])
    return dict(removed=len(made["orders"]))
