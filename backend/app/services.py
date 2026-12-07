"""Business logic: quick deals, stock ledger, batch tracing, finance numbers."""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

from .store import Store, atomic, now_iso

POSITIVE_MOVES = ("purchase_in", "production_output")


class BusinessError(Exception):
    """A problem the user can fix (shown as HTTP 400)."""


def trail(store: Store, user: dict | None, action: str, entity: str, entity_id: str = "", detail: str = "") -> None:
    store.insert("audit_trail", dict(
        business_id=user["business_id"] if user else None,
        user_id=user["id"] if user else None,
        action=action, entity=entity, entity_id=entity_id, detail=detail[:500]))


def notify(store: Store, bid: str, title: str, body: str = "", roles: tuple[str, ...] = (), user_ids: tuple[str, ...] = (),
           kind: str = "info", entity: str = "", entity_id: str = "") -> int:
    """In-app notification for every active staff member with one of `roles` (Co-CEOs always get it) or listed in user_ids."""
    n = 0
    for u in store.select("users", {"business_id": bid}):
        if u.get("active") is False or u["role"] == "customer":
            continue
        if u["role"] == "co_ceo" or u["role"] in roles or u["id"] in user_ids:
            store.insert("notifications", dict(business_id=bid, user_id=u["id"], kind=kind, title=title[:200],
                                               body=body[:1000], entity=entity, entity_id=entity_id))
            n += 1
    return n


# ----------------------------------------------------------------- warehouses
def ensure_warehouses(store: Store, bid: str) -> list[dict]:
    """Every business has a Main warehouse and a Damaged bin (stock there is not for sale)."""
    rows = store.select("warehouses", {"business_id": bid})
    if not any(w["is_default"] for w in rows):
        main = next((w for w in rows if w["kind"] == "normal"), None)
        if main:
            store.update("warehouses", main["id"], dict(is_default=True))
        else:
            store.insert("warehouses", dict(business_id=bid, name="Main warehouse", kind="normal", is_default=True))
    if not any(w["kind"] == "damaged" for w in rows):
        store.insert("warehouses", dict(business_id=bid, name="Damaged & returns", kind="damaged", is_default=False))
    return store.select("warehouses", {"business_id": bid}, order_by="created_at")


def default_warehouse(store: Store, bid: str) -> dict:
    return next(w for w in ensure_warehouses(store, bid) if w["is_default"])


def wh_level(store: Store, bid: str, product: dict, warehouse_id: str) -> float:
    """Units of a product in one warehouse. Stock that pre-dates warehouses counts as being in the Main warehouse."""
    whs = {w["id"]: w for w in ensure_warehouses(store, bid)}
    target = whs.get(warehouse_id)
    if not target:
        raise BusinessError("Warehouse not found.")
    default_id = next(w["id"] for w in whs.values() if w["is_default"])
    sums: dict[str, float] = defaultdict(float)
    for m in store.select("stock_movements", {"business_id": bid, "product_id": product["id"]}):
        sums[m.get("warehouse_id") or default_id] += m["quantity"]
    if target["kind"] == "damaged" or warehouse_id != default_id:
        return round(sums.get(warehouse_id, 0.0), 2)
    others = sum(v for k, v in sums.items() if k != default_id and whs.get(k, {}).get("kind") == "normal")
    return round(float(product["current_stock"]) - others, 2)


# ----------------------------------------------------------------- stock ledger
def add_movement(store: Store, bid: str, product: dict, qty: float, mtype: str, batch: str | None = None,
                 order_id: str | None = None, note: str | None = None, user_id: str | None = None,
                 created_at: str | None = None, warehouse_id: str | None = None) -> dict:
    """Write one ledger row AND keep products.current_stock in step with it (stock in the Damaged bin is not counted)."""
    whs = {w["id"]: w for w in ensure_warehouses(store, bid)}
    wid = warehouse_id or next(w["id"] for w in whs.values() if w["is_default"])
    if wid not in whs:
        raise BusinessError("Warehouse not found.")
    row = dict(business_id=bid, product_id=product["id"], movement_type=mtype, quantity=qty,
               batch_serial_number=batch, order_id=order_id, note=note, created_by=user_id, warehouse_id=wid)
    if created_at:
        row["created_at"] = created_at
    mv = store.insert("stock_movements", row)
    was = float(product["current_stock"])
    if whs[wid]["kind"] == "damaged":
        return mv
    new_stock = round(was + qty, 2)
    store.update("products", product["id"], {"current_stock": new_stock})
    product["current_stock"] = new_stock
    if qty < 0 and was > product["moq_threshold"] >= new_stock and mtype not in ("adjustment", "transfer_out", "count_adjust"):
        notify(store, bid, f"Low stock: {product['name']}", f"{new_stock:g} {product['unit']} left (minimum {product['moq_threshold']:g}).",
               roles=("warehouse_manager",), kind="alert", entity="product", entity_id=product["id"])
    return mv


def batch_expiry(store: Store, bid: str, product_id: str) -> dict[str, str]:
    return {b["batch"]: b["expiry_date"][:10] for b in store.select("batch_info", {"business_id": bid, "product_id": product_id})
            if b.get("expiry_date")}


def batch_balances(store: Store, bid: str, product_id: str, warehouse_id: str | None = None) -> list[tuple[str, float]]:
    """Remaining quantity per batch. Earliest expiry first (FEFO), otherwise oldest batch first (FIFO).
    Without a warehouse: all sellable warehouses. With one: only that warehouse (works for the Damaged bin too)."""
    whs = {w["id"]: w for w in ensure_warehouses(store, bid)}
    default_id = next(w["id"] for w in whs.values() if w["is_default"])
    moves = store.select("stock_movements", {"business_id": bid, "product_id": product_id}, order_by="created_at")
    remaining: dict[str, float] = {}
    order: list[str] = []
    for m in moves:
        b = m.get("batch_serial_number")
        if not b:
            continue
        wid = m.get("warehouse_id") or default_id
        if warehouse_id is not None and wid != warehouse_id:
            continue
        if warehouse_id is None and whs.get(wid, {}).get("kind") == "damaged":
            continue
        if b not in remaining:
            remaining[b] = 0.0
            order.append(b)
        remaining[b] += m["quantity"]
    exp = batch_expiry(store, bid, product_id)
    live = [b for b in order if remaining[b] > 0.0001]
    live.sort(key=lambda b: (exp.get(b) or "9999-12-31", order.index(b)))
    return [(b, round(remaining[b], 2)) for b in live]


def set_batch_expiry(store: Store, bid: str, product_id: str, batch: str | None, expiry: str | None, mfg: str | None = None) -> None:
    if not batch or not (expiry or mfg):
        return
    row = next(iter(store.select("batch_info", {"business_id": bid, "product_id": product_id, "batch": batch})), None)
    patch = {k: v for k, v in dict(expiry_date=expiry, mfg_date=mfg).items() if v}
    if row:
        store.update("batch_info", row["id"], patch)
    else:
        store.insert("batch_info", dict(business_id=bid, product_id=product_id, batch=batch, **patch))


def next_sequence(store: Store, bid: str, prefix: str, field: str) -> str:
    year = datetime.now(timezone.utc).year
    count = len(store.select("orders", {"business_id": bid}))
    existing = {o[field] for o in store.select("orders", {"business_id": bid})}
    n = count + 1
    while True:
        code = f"{prefix}-{year}-{n:04d}" if prefix == "BATCH" else f"{prefix}-{n:05d}"
        if code not in existing:
            return code
        n += 1


# ---------------------------------------------------------------- customer credit limits
def credit_status(store: Store, bid: str, party: dict | None, today: date | None = None) -> dict:
    today = today or date.today()
    owed, worst = 0.0, 0
    if party:
        for o in store.select("orders", {"business_id": bid, "party_id": party["id"], "order_type": "sale_invoice"}):
            bal = round(o["grand_total"] - o["amount_paid"], 2)
            if bal > 0.009:
                owed += bal
                if o.get("due_date"):
                    worst = max(worst, (today - date.fromisoformat(o["due_date"][:10])).days)
    limit = float((party or {}).get("credit_limit") or 0)
    block_days = int((store.get("businesses", bid) or {}).get("block_overdue_days") or 0)
    return dict(owed=round(owed, 2), limit=limit, available=round(limit - owed, 2) if limit > 0 else None,
                oldest_overdue_days=max(worst, 0), block_overdue_days=block_days)


def check_credit(store: Store, user: dict, bid: str, party: dict, credit_amount: float, override: bool) -> None:
    """Stop a new credit sale when the customer is over their limit or too late paying. Only a Co-CEO can override."""
    if credit_amount <= 0.009:
        return
    st = credit_status(store, bid, party)
    problem = None
    if st["limit"] > 0 and st["owed"] + credit_amount > st["limit"] + 0.01:
        problem = (f"{party['name']} is over the credit limit: owes {st['owed']:,.2f}, this sale adds {credit_amount:,.2f}, "
                   f"limit is {st['limit']:,.2f}.")
    elif st["block_overdue_days"] > 0 and st["oldest_overdue_days"] > st["block_overdue_days"]:
        problem = f"{party['name']} has an invoice {st['oldest_overdue_days']} days overdue (limit {st['block_overdue_days']} days)."
    if not problem:
        return
    if override and user["role"] == "co_ceo":
        trail(store, user, "credit_override", "party", party["id"], problem)
        return
    raise BusinessError(problem + " Take a payment first, or ask the Co-CEO to approve it.")


# ------------------------------------------------------------------- quick deal
@atomic
def resolve_free_lines(store: Store, user: dict, items: list[dict]) -> list[dict]:
    """Lines typed by hand (a name, no product) become service items, so any wording works on an invoice,
    quick sale or quotation. The same name is reused next time; services never touch stock."""
    bid = user["business_id"]
    out = []
    cache: dict[str, dict] = {}
    for raw in items:
        raw = dict(raw)
        nm = (raw.get("name") or "").strip()
        if raw.get("product_id") or not nm:
            out.append(raw)
            continue
        key = nm.lower()
        prod = cache.get(key) or next((p for p in store.select("products", {"business_id": bid})
                                       if p["name"].lower() == key and not p.get("archived") and p["product_type"] == "service"), None)
        if not prod:
            prod = store.insert("products", dict(business_id=bid, product_type="service", name=nm[:120], unit="service",
                                                 moq_threshold=-1, cost_price=0, sale_price=float(raw.get("unit_price") or 0),
                                                 warehouse_rack="-", lead_days=0, conversion_cost=0))
            trail(store, user, "create", "product", prod["id"], nm[:120])
        cache[key] = prod
        raw["product_id"] = prod["id"]
        out.append(raw)
    return out


def lpg_billable_kg(biz: dict | None, raw: dict) -> float:
    """Gas to bill, from the scale readings. 'filled' = filled cylinder minus the empty cylinder.
    'net' = filled cylinder minus the weight when it came back (so leftover gas in a returned cylinder is not billed)."""
    gross, tare = float(raw.get("kg_gross") or 0), float(raw.get("kg_tare") or 0)
    back = raw.get("kg_back")
    if (biz or {}).get("lpg_basis") == "net" and back not in (None, "", 0):
        kg = gross - float(back)
    else:
        kg = gross - tare
    return round(kg, 2)


def cylinders_with_customers(store: Store, bid: str) -> list[dict]:
    """Per customer: cylinders delivered, empties returned, how many are still out, and which sizes."""
    orders = {o["id"]: o for o in store.select("orders", {"business_id": bid, "order_type": "sale_invoice"})}
    held: dict[str, dict] = {}
    for it in store.select("order_items", {"business_id": bid}):
        o = orders.get(it["order_id"])
        if not o or (not it.get("cyl_out") and not it.get("cyl_back")):
            continue
        h = held.setdefault(o["partner_name"], dict(customer=o["partner_name"], delivered=0.0, returned=0.0, last="", sizes={}))
        out, back = float(it.get("cyl_out") or 0), float(it.get("cyl_back") or 0)
        h["delivered"] += out
        h["returned"] += back
        h["last"] = max(h["last"], str(o.get("created_at") or "")[:10])
        sz = f"{float(it.get('cyl_size') or 0):g}" if it.get("cyl_size") else "?"
        h["sizes"][sz] = round(h["sizes"].get(sz, 0) + out - back, 2)
    out_rows = []
    for h in held.values():
        h["sizes"] = {k: v for k, v in h["sizes"].items() if v}
        out_rows.append(dict(h, with_customer=round(h["delivered"] - h["returned"], 2)))
    return sorted(out_rows, key=lambda r: -r["with_customer"])


def create_deal(store: Store, user: dict, data: dict, created_at: str | None = None) -> dict:
    """The '3-second deal': validates, writes order + lines + stock + payment."""
    bid = user["business_id"]
    otype = data["order_type"]
    items_in = data.get("items") or []
    if not items_in:
        raise BusinessError("Add at least one product line.")
    if any(not i.get("product_id") for i in items_in):
        if any(not (i.get("name") or "").strip() for i in items_in if not i.get("product_id")):
            raise BusinessError("Every line needs an item name.")
        items_in = resolve_free_lines(store, user, items_in)
    if otype not in ("sale_invoice", "purchase_order", "rfq_quote"):
        raise BusinessError("Unknown order type.")
    partner_name = (data.get("partner_name") or "").strip()
    if not partner_name:
        raise BusinessError("Client / supplier name is required.")

    # party (create on the fly so names are never retyped)
    ptype = "customer" if otype == "sale_invoice" else "supplier"
    party = next((p for p in store.select("parties", {"business_id": bid, "party_type": ptype})
                  if p["name"].lower() == partner_name.lower()), None)
    extra = {k: (data.get(f"partner_{k}") or "").strip() or None for k in ("ntn", "strn", "address")}
    if not party:
        party = store.insert("parties", dict(business_id=bid, party_type=ptype, name=partner_name,
                                             location=data.get("partner_location"), **extra))
    else:  # fill in blanks only, never overwrite what is on file
        fill = {k: v for k, v in extra.items() if v and not party.get(k)}
        if fill:
            party = store.update("parties", party["id"], fill)

    whs = ensure_warehouses(store, bid)
    sellable = [w for w in whs if w["kind"] == "normal" and w["active"] is not False]
    sale_wh = next((w for w in sellable if w["id"] == data.get("warehouse_id")), None) or next(w for w in sellable if w["is_default"])
    if data.get("warehouse_id") and sale_wh["id"] != data["warehouse_id"]:
        raise BusinessError("Choose a working warehouse.")

    # validate lines first, nothing is written if any line is bad
    lines = []
    for raw in items_in:
        product = store.get("products", raw.get("product_id", ""))
        if not product or product["business_id"] != bid:
            raise BusinessError("Product not found.")
        qty, price = float(raw.get("quantity", 0)), float(raw.get("unit_price", 0))
        if raw.get("kg_gross") and raw.get("kg_tare") is not None:
            qty = lpg_billable_kg(store.get("businesses", bid), raw)   # gas is billed by weight, worked out here
        if qty <= 0:
            raise BusinessError(f"Quantity for {product['name']} must be greater than zero.")
        if price <= 0:
            raise BusinessError(f"Unit price for {product['name']} must be greater than zero.")
        if otype == "sale_invoice" and product["product_type"] != "service":
            have = wh_level(store, bid, product, sale_wh["id"])
            if have < qty:
                where = "" if len(sellable) == 1 else f" in {sale_wh['name']}"
                raise BusinessError(f"Not enough stock for {product['name']}{where}: have {have:g}, need {qty:g}.")
        lines.append((product, qty, price))
        raw["_qty"] = qty

    logistics_cost = float(data.get("logistics_cost") or 0)
    logistics_type = data.get("logistics_type") or "none"
    if logistics_cost < 0:
        raise BusinessError("Logistics cost cannot be negative.")
    if logistics_cost > 0 and logistics_type == "none":
        logistics_type = "in_house"
    biz = store.get("businesses", bid)
    tax_on = bool(biz["sales_tax_enabled"]) and otype != "rfq_quote" and data.get("apply_tax") is not False
    line_tax = []
    for product, q, p_ in lines:
        rate = product["tax_rate"] if product.get("tax_rate") is not None else biz["default_tax_rate"]
        line_tax.append((float(rate), round(q * p_ * float(rate) / 100, 2)) if tax_on else (0.0, 0.0))
    subtotal = round(sum(q * p for _, q, p in lines), 2)
    tax_total = round(sum(t for _, t in line_tax), 2)
    grand_total = round(subtotal + tax_total + logistics_cost, 2)
    method = data.get("payment_method") or "cash"
    paid = float(data.get("amount_paid") if data.get("amount_paid") is not None else
                 (0 if method == "credit" else grand_total))
    if paid < 0 or paid > grand_total + 0.01:
        raise BusinessError("Amount paid must be between 0 and the grand total.")
    due_days = int(data.get("due_days") if data.get("due_days") is not None else (party.get("credit_days") or 30))
    due = (data.get("due_date") or (date.today() + timedelta(days=due_days)).isoformat()) if paid < grand_total else None

    if otype == "sale_invoice":
        check_credit(store, user, bid, party, round(grand_total - paid, 2), bool(data.get("override_credit")))

    prefix = {"sale_invoice": "INV", "purchase_order": "PO", "rfq_quote": "RFQ"}[otype]
    order_number = data.get("order_number") or next_sequence(store, bid, prefix, "order_number")
    batch = data.get("batch_serial_number") or next_sequence(store, bid, "BATCH", "batch_serial_number")

    later = otype == "purchase_order" and bool(data.get("receive_later"))
    order_row = dict(
        business_id=bid, order_number=order_number, order_type=otype, party_id=party["id"],
        partner_name=partner_name, partner_location=data.get("partner_location"),
        batch_serial_number=batch, total_weight=float(data.get("total_weight") or 0),
        logistics_type=logistics_type, logistics_cost=logistics_cost, subtotal=subtotal,
        tax_total=tax_total, grand_total=grand_total, amount_paid=paid if otype != "rfq_quote" else 0,
        payment_method=method, due_date=due, eta_date=data.get("eta_date"),
        status="pending" if otype == "rfq_quote" else ("ordered" if later else "confirmed"), created_by=user["id"],
        pay_link="1" if (data.get("payment_link") and otype == "sale_invoice" and (biz.get("pay_link") or "").strip()) else "",
        received_date=None if (later or otype != "purchase_order") else date.today().isoformat())
    if created_at:
        order_row["created_at"] = created_at
    order = store.insert("orders", order_row)

    out_items = []
    buy_wh_id = data.get("warehouse_id") if otype == "purchase_order" and data.get("warehouse_id") else None
    for (product, qty, price), (t_rate, t_amt), raw in zip(lines, line_tax, items_in):
        source_batch = batch if otype == "purchase_order" and not later else None
        unit_cost = product["cost_price"] if otype == "sale_invoice" else price
        is_service = product["product_type"] == "service"
        if is_service:
            source_batch = None   # services never touch stock
        elif otype == "sale_invoice":
            need, used = qty, []
            for b, have in batch_balances(store, bid, product["id"], sale_wh["id"]):
                take = min(need, have)
                if take > 0:
                    add_movement(store, bid, product, -take, "sale_out", b, order["id"],
                                 f"Sold to {partner_name}", user["id"], created_at, sale_wh["id"])
                    used.append(b)
                    need = round(need - take, 2)
                if need <= 0:
                    break
            if need > 0:  # stock that has no batch (e.g. opening balance)
                add_movement(store, bid, product, -need, "sale_out", None, order["id"],
                             f"Sold to {partner_name}", user["id"], created_at, sale_wh["id"])
            source_batch = ", ".join(used) or None
        elif otype == "purchase_order" and not later:
            old_val = product["current_stock"] * product["cost_price"]
            add_movement(store, bid, product, qty, "purchase_in", batch, order["id"],
                         f"Bought from {partner_name}", user["id"], created_at, buy_wh_id)
            set_batch_expiry(store, bid, product["id"], batch, raw.get("expiry_date"))
            new_cost = round((old_val + qty * price) / max(product["current_stock"], 0.01), 2)
            store.update("products", product["id"], dict(
                cost_price=new_cost, last_order_date=created_at or now_iso(), last_order_rate=price,
                last_order_qty=qty, last_supplier_name=partner_name))
        item = store.insert("order_items", dict(
            business_id=bid, order_id=order["id"], product_id=product["id"], product_name=product["name"],
            quantity=qty, unit_price=price, unit_cost=unit_cost, line_total=round(qty * price, 2),
            tax_rate=t_rate, tax_amount=t_amt, source_batch=source_batch,
            received_qty=qty if (otype == "purchase_order" and not later) else 0,
            cyl_out=float(raw.get("cyl_out") or 0), cyl_back=float(raw.get("cyl_back") or 0), cyl_size=float(raw.get("cyl_size") or 0),
            kg_gross=float(raw.get("kg_gross") or 0), kg_tare=float(raw.get("kg_tare") or 0), kg_back=float(raw.get("kg_back") or 0)))
        out_items.append(item)

    if otype != "rfq_quote" and paid > 0:
        store.insert("payments", dict(
            business_id=bid, order_id=order["id"], direction="in" if otype == "sale_invoice" else "out",
            amount=paid, method=method, note="Paid at deal time"))
    trail(store, user, "create", "order", order["id"], f"{order_number} {partner_name} {grand_total}")
    return {**order, "items": out_items}


def order_with_items(store: Store, bid: str, order_id: str) -> dict | None:
    order = store.get("orders", order_id)
    if not order or order["business_id"] != bid:
        return None
    party = store.get("parties", order["party_id"]) if order.get("party_id") else None
    return {**order, "items": store.select("order_items", {"order_id": order_id}),
            "party": {k: party.get(k) for k in ("name", "ntn", "strn", "address", "location")} if party else None}


@atomic
def add_payment(store: Store, user: dict, order_id: str, amount: float, method: str, note: str = "") -> dict:
    bid = user["business_id"]
    order = store.get("orders", order_id)
    if not order or order["business_id"] != bid:
        raise BusinessError("Order not found.")
    if order["order_type"] == "rfq_quote":
        raise BusinessError("Quotes have no payments.")
    if order["status"] == "frozen":
        raise BusinessError("This order is frozen by a Co-CEO. Ask them to review it before recording payments.")
    balance = round(order["grand_total"] - order["amount_paid"], 2)
    if amount <= 0 or amount > balance + 0.01:
        raise BusinessError(f"Payment must be between 0 and the open balance ({balance:g}).")
    store.insert("payments", dict(business_id=bid, order_id=order_id, method=method, amount=amount,
                                  direction="in" if order["order_type"] == "sale_invoice" else "out", note=note))
    paid = round(order["amount_paid"] + amount, 2)
    store.update("orders", order_id, dict(amount_paid=paid, due_date=None if paid >= order["grand_total"] else order["due_date"]))
    trail(store, user, "payment", "order", order_id, f"{amount:g} via {method}")
    return store.get("orders", order_id)


# ---------------------------------------------------------------------- finance
def finance_summary(store: Store, bid: str) -> dict:
    """Everything the Finance screen may show to a Finance Manager. No expenses, no profit."""
    orders = store.select("orders", {"business_id": bid})
    receivable = sum(o["grand_total"] - o["amount_paid"] for o in orders if o["order_type"] == "sale_invoice")
    payable = sum(o["grand_total"] - o["amount_paid"] for o in orders if o["order_type"] == "purchase_order")
    balances: dict[str, float] = defaultdict(float)
    for p in store.select("payments", {"business_id": bid}):
        balances[p["method"]] += p["amount"] if p["direction"] == "in" else -p["amount"]
    today = date.today().isoformat()
    overdue = [o for o in orders if o["order_type"] == "sale_invoice" and o["grand_total"] > o["amount_paid"]
               and o.get("due_date") and o["due_date"] < today]
    return dict(
        money_in_receivable=round(receivable, 2), money_out_payable=round(payable, 2),
        balances={k: round(balances.get(k, 0.0), 2) for k in ("cash", "bank_transfer", "cheque")},
        overdue_count=len(overdue),
        open_invoices=[o for o in orders if o["order_type"] != "rfq_quote" and o["grand_total"] > o["amount_paid"]],
    )


def net_profit(store: Store, bid: str, month: str | None = None) -> dict:
    """Revenue - cost of goods - logistics - fixed expenses. Vault only."""
    orders = {o["id"]: o for o in store.select("orders", {"business_id": bid})}
    items = store.select("order_items", {"business_id": bid})
    revenue = cogs = logistics = 0.0
    for o in orders.values():
        if month and not o["created_at"].startswith(month):
            continue
        if o.get("status") == "opening":   # opening balances are not sales
            continue
        if o["order_type"] == "sale_invoice":
            revenue += o["subtotal"]
            logistics += o["logistics_cost"] if o["logistics_type"] == "outsourced" else 0
        elif o["order_type"] == "purchase_order":
            logistics += o["logistics_cost"] if o["logistics_type"] == "outsourced" else 0
    for it in items:
        o = orders.get(it["order_id"])
        if o and o["order_type"] == "sale_invoice" and (not month or o["created_at"].startswith(month)):
            cogs += it["quantity"] * it["unit_cost"]
    expenses = sum(e["amount"] for e in store.select("fixed_expenses", {"business_id": bid})
                   if not month or e["billing_month"].startswith(month))
    return dict(revenue=round(revenue, 2), cost_of_goods=round(cogs, 2), logistics=round(logistics, 2),
                fixed_expenses=round(expenses, 2),
                net_profit=round(revenue - cogs - logistics - expenses, 2))


def trace_batch(store: Store, bid: str, batch: str) -> dict:
    """Which supplier a batch came from and which customers received it."""
    moves = [m for m in store.select("stock_movements", {"business_id": bid, "batch_serial_number": batch})]
    products = {p["id"]: p for p in store.select("products", {"business_id": bid})}
    orders = {o["id"]: o for o in store.select("orders", {"business_id": bid})}
    bought_from, sold_to = set(), []
    for m in moves:
        o = orders.get(m["order_id"])
        if not o:
            continue
        if m["movement_type"] == "purchase_in":
            bought_from.add(o["partner_name"])
        elif m["movement_type"] == "sale_out":
            sold_to.append(dict(customer=o["partner_name"], invoice=o["order_number"],
                                product=products[m["product_id"]]["name"], quantity=-m["quantity"]))
    remaining = round(sum(m["quantity"] for m in moves), 2)
    return dict(batch=batch, bought_from=sorted(bought_from), sold_to=sold_to, remaining=remaining,
                movements=[dict(type=m["movement_type"], quantity=m["quantity"], at=m["created_at"],
                                product=products[m["product_id"]]["name"]) for m in moves])


def tax_position(store: Store, bid: str, month: str | None = None) -> dict:
    """Sales tax collected (output) minus sales tax paid to suppliers (input). Vault only."""
    out_tax = in_tax = 0.0
    for o in store.select("orders", {"business_id": bid}):
        if month and not o["created_at"].startswith(month):
            continue
        if o["order_type"] == "sale_invoice":
            out_tax += o["tax_total"]
        elif o["order_type"] == "purchase_order":
            in_tax += o["tax_total"]
    return dict(output_tax=round(out_tax, 2), input_tax=round(in_tax, 2), payable=round(out_tax - in_tax, 2))


# --------------------------------------------------------- bill of materials (optional)
def get_bom(store: Store, bid: str, finished_id: str) -> list[dict]:
    rows = store.select("bom_items", {"business_id": bid, "finished_product_id": finished_id})
    for r in rows:
        raw = store.get("products", r["raw_product_id"])
        r["raw_name"], r["unit"] = (raw["name"], raw["unit"]) if raw else ("?", "")
    return rows


def set_bom(store: Store, user: dict, finished_id: str, lines: list[dict]) -> list[dict]:
    bid = user["business_id"]
    fin = store.get("products", finished_id)
    if not fin or fin["business_id"] != bid or fin["product_type"] != "finished_good":
        raise BusinessError("Pick a finished good to define a recipe for.")
    seen = set()
    for ln in lines:
        raw = store.get("products", ln["raw_product_id"])
        if not raw or raw["business_id"] != bid or raw["product_type"] != "raw_material":
            raise BusinessError("Every recipe line must be one of your raw materials.")
        if ln["raw_product_id"] in seen:
            raise BusinessError(f"{raw['name']} appears twice in the recipe.")
        seen.add(ln["raw_product_id"])
        if ln["qty_per_unit"] <= 0:
            raise BusinessError("Quantity per unit must be above zero.")
    for old in store.select("bom_items", {"business_id": bid, "finished_product_id": finished_id}):
        store.delete("bom_items", old["id"])
    for ln in lines:
        store.insert("bom_items", dict(business_id=bid, finished_product_id=finished_id,
                                       raw_product_id=ln["raw_product_id"], qty_per_unit=ln["qty_per_unit"],
                                       allowance_pct=ln.get("allowance_pct", 2)))
    trail(store, user, "set_bom", "product", finished_id, f"{len(lines)} lines")
    return get_bom(store, bid, finished_id)


def run_production(store: Store, user: dict, finished_id: str, quantity: float,
                   actual: dict[str, float] | None = None, created_at: str | None = None) -> dict:
    """Consume raw materials (FIFO) per the recipe, create the finished batch, update unit cost."""
    import json
    bid = user["business_id"]
    fin = store.get("products", finished_id)
    if not fin or fin["business_id"] != bid or fin["product_type"] != "finished_good":
        raise BusinessError("Pick a finished good to produce.")
    if quantity <= 0:
        raise BusinessError("Quantity must be above zero.")
    bom = get_bom(store, bid, finished_id)
    if not bom:
        raise BusinessError("No recipe defined for this product yet. Add one first.")
    actual = actual or {}
    plan, cost = [], 0.0
    for ln in bom:
        raw = store.get("products", ln["raw_product_id"])
        expected = round(ln["qty_per_unit"] * quantity, 4)
        used = float(actual.get(ln["raw_product_id"], expected))
        if used < 0:
            raise BusinessError("Used quantity cannot be negative.")
        if used > raw["current_stock"] + 1e-9:
            raise BusinessError(f"Not enough {raw['name']}: need {used:g}, have {raw['current_stock']:g} {raw['unit']}.")
        plan.append((raw, expected, used))
        cost += used * raw["cost_price"]
    run = store.insert("production_runs", dict(business_id=bid, finished_product_id=finished_id, quantity=quantity,
                                               created_by=user["id"], **({"created_at": created_at} if created_at else {})))
    runs_today = len(store.select("production_runs", {"business_id": bid}))
    batch = f"BATCH-PROD-{date.today():%Y%m%d}-{runs_today:02d}"
    detail = []
    for raw, expected, used in plan:
        left = used
        for b, rem in batch_balances(store, bid, raw["id"]):
            if left <= 1e-9:
                break
            take = min(rem, left)
            mv = add_movement(store, bid, raw, -take, "production_use", b, None, f"Run {run['id'][:8]} for {batch}",
                              user["id"], created_at)
            store.update("stock_movements", mv["id"], {"run_id": run["id"]})
            left -= take
        if left > 1e-9:  # stock exists but without a batch tag
            mv = add_movement(store, bid, raw, -left, "production_use", None, None, f"Run {run['id'][:8]} for {batch}",
                              user["id"], created_at)
            store.update("stock_movements", mv["id"], {"run_id": run["id"]})
        detail.append(dict(raw_id=raw["id"], name=raw["name"], expected=expected, used=used))
    unit_cost = round(cost / quantity, 2)
    old_val = fin["current_stock"] * fin["cost_price"]
    mv = add_movement(store, bid, fin, quantity, "production_output", batch, None, f"Production run {run['id'][:8]}",
                      user["id"], created_at)
    store.update("stock_movements", mv["id"], {"run_id": run["id"]})
    new_cost = round((old_val + cost) / fin["current_stock"], 2) if fin["current_stock"] else unit_cost
    store.update("products", finished_id, {"cost_price": new_cost})
    store.update("production_runs", run["id"], {"batch_serial_number": batch, "details": json.dumps(detail)})
    trail(store, user, "production_run", "product", finished_id, f"{quantity:g} -> {batch}, material cost {cost:.2f}")
    return dict(run_id=run["id"], batch=batch, quantity=quantity, material_cost=round(cost, 2),
                unit_cost=unit_cost, lines=detail)


# ------------------------------------------------- credit notes and return notes
DEFAULT_TEXT = {
    "credit_note": dict(
        reason="Price adjustment / discount agreed with the customer.",
        body=("This credit note reduces the amount you owe us on the invoice above.\n"
              "Reason: [write the reason here]\n"
              "Agreed with: [name]   Date agreed: [date]\n"
              "The credit will be set off against your open balance; any excess will be refunded or carried forward.")),
    "return_note": dict(
        reason="Goods returned by the customer.",
        body=("We confirm receipt of the goods listed above, returned against the invoice shown.\n"
              "Reason for return: [damaged / wrong item / excess quantity / other]\n"
              "Condition of goods: [good / damaged]\n"
              "Accepted goods are added back to our stock and credited to your account.")),
}


def create_note(store: Store, user: dict, order_id: str, note_type: str) -> dict:
    """Start an EMPTY note: every line at quantity 0 and prefilled, editable wording."""
    import json
    bid = user["business_id"]
    order = order_with_items(store, bid, order_id)
    if not order or order["order_type"] != "sale_invoice":
        raise BusinessError("Credit and return notes can only be made against a sale invoice.")
    if note_type not in DEFAULT_TEXT:
        raise BusinessError("Unknown note type.")
    count = len(store.select("credit_notes", {"business_id": bid})) + 1
    prefix = "CN" if note_type == "credit_note" else "RN"
    lines = [dict(item_id=it["id"], product_id=it["product_id"], product_name=it["product_name"],
                  sold_qty=it["quantity"], unit_price=it["unit_price"], tax_rate=it["tax_rate"],
                  source_batch=it.get("source_batch"), quantity=0) for it in order["items"]]
    note = store.insert("credit_notes", dict(
        business_id=bid, note_number=f"{prefix}-{count:05d}", note_type=note_type, order_id=order_id,
        reason=DEFAULT_TEXT[note_type]["reason"], body=DEFAULT_TEXT[note_type]["body"],
        items=json.dumps(lines), restock=note_type == "return_note", created_by=user["id"]))
    trail(store, user, "create", "credit_note", note["id"], f"{note['note_number']} for {order['order_number']}")
    return note_view(store, note)


def note_view(store: Store, note: dict) -> dict:
    import json
    order = order_with_items(store, note["business_id"], note["order_id"]) or {}
    return {**note, "items": json.loads(note["items"] or "[]"),
            "order_number": order.get("order_number"), "partner_name": order.get("partner_name"),
            "party": order.get("party"), "order_total": order.get("grand_total"),
            "order_paid": order.get("amount_paid")}


def _already_noted(store: Store, bid: str, order_id: str, item_id: str, skip: str) -> float:
    import json
    done = 0.0
    for n in store.select("credit_notes", {"business_id": bid, "order_id": order_id, "status": "issued"}):
        if n["id"] == skip:
            continue
        for ln in json.loads(n["items"] or "[]"):
            if ln["item_id"] == item_id:
                done += float(ln["quantity"])
    return done


def edit_note(store: Store, user: dict, note_id: str, patch: dict) -> dict:
    """Edit wording and quantities while the note is still a draft."""
    import json
    bid = user["business_id"]
    note = store.get("credit_notes", note_id)
    if not note or note["business_id"] != bid:
        raise BusinessError("Note not found.")
    if note["status"] != "draft":
        raise BusinessError("This note was already issued and can no longer be edited.")
    upd: dict = {}
    for k in ("reason", "body"):
        if patch.get(k) is not None:
            upd[k] = patch[k]
    if patch.get("restock") is not None:
        upd["restock"] = patch["restock"]
    lines = json.loads(note["items"] or "[]")
    if patch.get("quantities") is not None:
        qmap = patch["quantities"]
        for ln in lines:
            if ln["item_id"] in qmap:
                q = float(qmap[ln["item_id"]])
                room = ln["sold_qty"] - _already_noted(store, bid, note["order_id"], ln["item_id"], note_id)
                if q < 0 or q > room + 1e-9:
                    raise BusinessError(f"{ln['product_name']}: you can credit at most {room:g} (the rest was already credited).")
                ln["quantity"] = q
        upd["items"] = json.dumps(lines)
    sub = round(sum(ln["quantity"] * ln["unit_price"] for ln in lines), 2)
    tax = round(sum(ln["quantity"] * ln["unit_price"] * ln["tax_rate"] / 100 for ln in lines), 2)
    upd.update(subtotal=sub, tax_total=tax, total=round(sub + tax, 2))
    return note_view(store, store.update("credit_notes", note_id, upd))


def issue_note(store: Store, user: dict, note_id: str) -> dict:
    """Lock the note, put returned goods back into stock, and set the credit off against the open balance."""
    import json
    bid = user["business_id"]
    note = store.get("credit_notes", note_id)
    if not note or note["business_id"] != bid:
        raise BusinessError("Note not found.")
    if note["status"] != "draft":
        raise BusinessError("This note was already issued.")
    lines = [ln for ln in json.loads(note["items"] or "[]") if ln["quantity"] > 0]
    if not lines:
        raise BusinessError("Enter a quantity on at least one line before issuing.")
    if note["restock"]:
        for ln in lines:
            product = store.get("products", ln["product_id"])
            if product:
                add_movement(store, bid, product, ln["quantity"], "adjustment",
                             ln.get("source_batch") or f"RETURN-{note['note_number']}", note["order_id"],
                             f"Returned via {note['note_number']}", user["id"])
    order = store.get("orders", note["order_id"])
    balance = round(order["grand_total"] - order["amount_paid"], 2)
    applied = min(note["total"], max(balance, 0))
    if applied > 0.009:
        add_payment(store, user, note["order_id"], applied, "credit_note", f"Set off by {note['note_number']}")
    store.update("credit_notes", note_id, dict(status="issued"))
    trail(store, user, "issue", "credit_note", note_id, f"{note['note_number']} total {note['total']:g}, set off {applied:g}")
    out = note_view(store, store.get("credit_notes", note_id))
    out["set_off"], out["to_refund"] = applied, round(max(note["total"] - applied, 0), 2)
    return out
