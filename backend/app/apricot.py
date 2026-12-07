"""Apricot One extras: balance sheet, first-run setup checklist and the 'Ask Apricot' assistant.

Everything here is computed from the local data, so it works offline and never sends data anywhere.
"""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import date, timedelta

from . import services
from .store import Store, atomic

FINANCE = ("co_ceo", "finance_manager")


# ------------------------------------------------------------------ balance sheet
def balance_sheet(store: Store, bid: str) -> dict:
    """A plain-language balance sheet as of today.

    Assets = cash/bank + money customers owe + stock at cost.
    Liabilities = money owed to suppliers + unpaid bills + net sales tax to pay.
    Equity = assets - liabilities, split into profit to date and the owner's capital (the balancing figure,
    which also holds opening balances you never entered as transactions).
    """
    orders = store.select("orders", {"business_id": bid})
    sales = [o for o in orders if o["order_type"] == "sale_invoice"]
    buys = [o for o in orders if o["order_type"] == "purchase_order"]
    cash = {"cash": 0.0, "bank_transfer": 0.0, "cheque": 0.0}
    for p in store.select("payments", {"business_id": bid}):
        key = p["method"] if p["method"] in cash else "cash"
        cash[key] += p["amount"] if p["direction"] == "in" else -p["amount"]
    receivable = sum(o["grand_total"] - o["amount_paid"] for o in sales)
    inventory = sum(max(p["current_stock"], 0) * p["cost_price"] for p in store.select("products", {"business_id": bid})
                    if p["product_type"] != "service")
    payable = sum(o["grand_total"] - o["amount_paid"] for o in buys if o["status"] != "cancelled")
    bills = sum(b["amount"] - b["paid"] for b in store.select("supplier_bills", {"business_id": bid}) if b["status"] == "open")
    tax_net = sum(o["tax_total"] for o in sales) - sum(o["tax_total"] for o in buys)
    tax_payable = max(tax_net, 0.0)
    prof = services.net_profit(store, bid)["net_profit"]

    current = [("Cash in hand", cash["cash"]), ("Bank accounts", cash["bank_transfer"]), ("Cheques in hand", cash["cheque"]),
               ("Customers owe us", receivable), ("Stock at cost", inventory)]
    liabilities = [("Owed to suppliers", payable), ("Unpaid supplier bills", bills), ("Sales tax to pay", tax_payable)]
    assets_total = sum(v for _, v in current)
    liab_total = sum(v for _, v in liabilities)
    equity_total = assets_total - liab_total
    capital = equity_total - prof
    r = lambda x: round(x, 2)  # noqa: E731
    return dict(
        as_of=date.today().isoformat(),
        assets=[dict(label=k, amount=r(v)) for k, v in current], assets_total=r(assets_total),
        liabilities=[dict(label=k, amount=r(v)) for k, v in liabilities], liabilities_total=r(liab_total),
        equity=[dict(label="Profit to date", amount=r(prof)), dict(label="Owner's capital and opening balances", amount=r(capital))],
        equity_total=r(equity_total),
        note="Owner's capital is the balancing figure: it includes any money or stock you started with that was never entered as a transaction.",
    )


# ------------------------------------------------------------------ setup checklist
def setup_status(store: Store, bid: str) -> dict:
    biz = store.get("businesses", bid)
    service = biz.get("sector") == "service"
    parties = store.select("parties", {"business_id": bid})
    products = store.select("products", {"business_id": bid})
    sold = [o for o in store.select("orders", {"business_id": bid}) if o["order_type"] == "sale_invoice"]
    steps = [
        dict(key="profile", title="Add your business details", hint="Address, phone and tax numbers appear on every invoice.",
             done=bool(biz.get("address") and biz.get("phone")), go="settings"),
        dict(key="logo", title="Upload your logo", hint="It is printed at the top of invoices and receipts.",
             done=bool(biz.get("logo")), go="settings"),
        dict(key="product", title="Add your first service" if service else "Add your first product",
             hint="What you sell. Services have no stock." if service else "Name, price and how many you have.",
             done=bool(products), go="products"),
        dict(key="customer", title="Add your first customer", hint="So you can bill them and track what they owe.",
             done=any(p["party_type"] == "customer" for p in parties), go="sales"),
    ]
    if not service:
        steps.append(dict(key="supplier", title="Add your first supplier", hint="Whom you buy from.",
                          done=any(p["party_type"] == "supplier" for p in parties), go="purchasing"))
    steps.append(dict(key="invoice", title="Make your first invoice", hint="Pick a customer, add lines, print or send.",
                      done=bool(sold), go="invoice"))
    done = sum(1 for s in steps if s["done"])
    return dict(steps=steps, done=done, total=len(steps), complete=done == len(steps), hidden=bool(biz.get("setup_hidden")))


# ------------------------------------------------------------------ Ask Apricot
_MONEY = lambda n, cur: f"{cur} {n:,.0f}"  # noqa: E731

INTENTS = [
    ("owed", r"owe me|owes me|who owes|receivable|outstanding|customers owe"),
    ("payable", r"we owe|i owe|payable|suppliers? owe|supplier ko|dena hai|whom i owe"),
    ("overdue", r"overdue|late|due invoice|expired payment"),
    ("best", r"best sell|top product|top sell|sold best|most sold|bestseller"),
    ("low", r"low stock|reorder|running out|out of stock|what to buy|restock"),
    ("profit", r"profit|earning"),
    ("sales", r"sale|sales|revenue|income|sell today"),
    ("cash", r"cash|bank|balance|money do i have"),
    ("balance_sheet", r"balance sheet|assets|liabilit|equity"),
]


def _age(o: dict) -> int:
    d = (o.get("due_date") or o["created_at"])[:10]
    return max((date.today() - date.fromisoformat(d)).days, 0)


def ask(store: Store, user: dict, question: str) -> dict:
    bid, role = user["business_id"], user["role"]
    biz = store.get("businesses", bid)
    cur = biz.get("currency") or "PKR"
    q = (question or "").strip().lower()
    if not q:
        return _help(role)
    intent = next((k for k, rx in INTENTS if re.search(rx, q)), None)
    orders = store.select("orders", {"business_id": bid})
    sales = [o for o in orders if o["order_type"] == "sale_invoice"]
    can_money = role in FINANCE
    can_sales = role in FINANCE or role == "sales_staff"

    if intent in ("owed", "overdue") and can_sales:
        open_ = [o for o in sales if o["grand_total"] - o["amount_paid"] > 0.009]
        if intent == "overdue":
            open_ = [o for o in open_ if o.get("due_date") and o["due_date"][:10] < date.today().isoformat()]
        by: dict[str, list] = defaultdict(list)
        for o in open_:
            by[o["partner_name"]].append(o)
        rows = sorted(({"name": n, "owes": round(sum(x["grand_total"] - x["amount_paid"] for x in v), 2),
                        "oldest_days": max(_age(x) for x in v), "invoices": len(v)} for n, v in by.items()), key=lambda r: -r["owes"])
        total = sum(r["owes"] for r in rows)
        head = (f"{len(rows)} customer(s) have overdue invoices worth {_MONEY(total, cur)}." if intent == "overdue"
                else f"Customers owe you {_MONEY(total, cur)} in total.") if rows else "Nobody owes you anything right now."
        return dict(answer=head, columns=["Customer", "Owes", "Oldest (days)", "Invoices"],
                    rows=[[r["name"], _MONEY(r["owes"], cur), r["oldest_days"], r["invoices"]] for r in rows[:8]],
                    actions=[dict(label="Open money owed", go="reports")])
    if intent == "payable" and can_money:
        by = defaultdict(float)
        for o in orders:
            if o["order_type"] == "purchase_order":
                by[o["partner_name"]] += o["grand_total"] - o["amount_paid"]
        rows = sorted(((n, v) for n, v in by.items() if v > 0.009), key=lambda r: -r[1])
        return dict(answer=f"You owe suppliers {_MONEY(sum(v for _, v in rows), cur)}." if rows else "You owe no supplier anything.",
                    columns=["Supplier", "You owe"], rows=[[n, _MONEY(v, cur)] for n, v in rows[:8]],
                    actions=[dict(label="Open purchasing", go="purchasing")])
    if intent == "best" and can_sales:
        since = (date.today() - timedelta(days=30)).isoformat()
        ids = {o["id"] for o in sales if o["created_at"][:10] >= since}
        tot: dict[str, float] = defaultdict(float)
        qty: dict[str, float] = defaultdict(float)
        for it in store.select("order_items", {"business_id": bid}):
            if it["order_id"] in ids:
                tot[it["product_name"]] += it["line_total"]
                qty[it["product_name"]] += it["quantity"]
        rows = sorted(tot.items(), key=lambda kv: -kv[1])[:6]
        return dict(answer="Your best sellers in the last 30 days:" if rows else "No sales in the last 30 days yet.",
                    columns=["Product", "Sold", "Value"], rows=[[n, f"{qty[n]:g}", _MONEY(v, cur)] for n, v in rows],
                    actions=[dict(label="Make an invoice", go="invoice")])
    if intent == "low":
        low = [p for p in store.select("products", {"business_id": bid}) if p["current_stock"] <= p["moq_threshold"]]
        return dict(answer=f"{len(low)} product(s) are at or below their minimum." if low else "All stock levels are fine.",
                    columns=["Product", "In stock", "Minimum"], rows=[[p["name"], f"{p['current_stock']:g} {p['unit']}", f"{p['moq_threshold']:g}"] for p in low[:8]],
                    actions=[dict(label="Open purchasing", go="purchasing")] if low else [])
    if intent == "profit":
        if role != "co_ceo":
            return dict(answer="Profit figures are only for the owner (Co-CEO).")
        month = date.today().strftime("%Y-%m")
        a, m = services.net_profit(store, bid), services.net_profit(store, bid, month)
        return dict(answer=f"This month's profit is {_MONEY(m['net_profit'], cur)} on sales of {_MONEY(m['revenue'], cur)}. All-time profit is {_MONEY(a['net_profit'], cur)}.",
                    actions=[dict(label="Open balance sheet", go="balance")])
    if intent == "sales" and can_sales:
        today, month = date.today().isoformat(), date.today().strftime("%Y-%m")
        d = sum(o["subtotal"] for o in sales if o["created_at"][:10] == today)
        mth = sum(o["subtotal"] for o in sales if o["created_at"].startswith(month))
        return dict(answer=f"Sales today: {_MONEY(d, cur)}. Sales this month: {_MONEY(mth, cur)} across {len([o for o in sales if o['created_at'].startswith(month)])} invoice(s).",
                    actions=[dict(label="Make an invoice", go="invoice")])
    if intent in ("cash", "balance_sheet") and can_money:
        bs = balance_sheet(store, bid)
        cash = [a for a in bs["assets"] if a["label"] in ("Cash in hand", "Bank accounts")]
        return dict(answer=f"You hold {_MONEY(sum(a['amount'] for a in cash), cur)} in cash and bank. Total assets {_MONEY(bs['assets_total'], cur)}, liabilities {_MONEY(bs['liabilities_total'], cur)}.",
                    actions=[dict(label="Open balance sheet", go="balance")])
    if intent:
        return dict(answer="Your role does not have access to that. Ask the owner or finance manager.")
    # fall back to searching the data
    from . import insights
    hits = insights.search(store, user, question)
    if hits:
        return dict(answer=f"I found {len(hits)} match(es) for \"{question}\".", columns=["Type", "Name", "Details"],
                    rows=[[h["kind"], h["title"], h["sub"]] for h in hits[:8]])
    return _help(role, "I did not understand that. ")


def _help(role: str, prefix: str = "") -> dict:
    return dict(answer=prefix + "You can ask me things like:", suggestions=[
        "Who owes me money?", "What sold best this month?", "What is running low?", "Sales today", "Cash and bank balance",
        "Overdue invoices", "What is our profit this month?", "Which suppliers do we owe?"])


# ------------------------------------------------------------------ opening balances
@atomic
def opening_balances(store: Store, user: dict, stock: list[dict], customers: list[dict], suppliers: list[dict], as_of: str) -> dict:
    """Start the books correctly: opening stock, what customers already owe, and what we already owe suppliers.

    Dues become documents with status "opening". They show up in "who owes whom" and the balance sheet but are
    never counted as sales or as profit.
    """
    bid = user["business_id"]
    try:
        day = date.fromisoformat(as_of)
    except ValueError:
        raise services.BusinessError("Enter the opening date as YYYY-MM-DD.") from None
    if day > date.today():
        raise services.BusinessError("The opening date cannot be in the future.")
    made = dict(stock=0, customers=0, suppliers=0)
    if True:
        for line in stock:
            p = store.get("products", line.get("product_id", ""))
            qty, cost = float(line.get("quantity") or 0), float(line.get("cost_price") or 0)
            if not p or p["business_id"] != bid or p["product_type"] == "service":
                raise services.BusinessError("Choose a product that holds stock for every stock line.")
            if qty < 0 or cost < 0:
                raise services.BusinessError("Quantity and cost cannot be negative.")
            if qty == 0:
                continue
            services.add_movement(store, bid, p, qty, "adjustment", "OPENING", None, "Opening stock", user["id"])
            if cost > 0:
                store.update("products", p["id"], dict(cost_price=cost))
            made["stock"] += 1
        for kind, rows, otype, ptype in (("customers", customers, "sale_invoice", "customer"), ("suppliers", suppliers, "purchase_order", "supplier")):
            for line in rows:
                name, amount = str(line.get("name") or "").strip(), float(line.get("amount") or 0)
                if not name or amount <= 0:
                    continue
                party = next((p for p in store.select("parties", {"business_id": bid, "party_type": ptype}) if p["name"].lower() == name.lower()), None) \
                    or store.insert("parties", dict(business_id=bid, party_type=ptype, name=name))
                number = services.next_sequence(store, bid, "OB", "order_number")
                store.insert("orders", dict(
                    business_id=bid, order_number=number, order_type=otype, party_id=party["id"], partner_name=name,
                    batch_serial_number="OPENING", subtotal=amount, tax_total=0, grand_total=amount, amount_paid=0,
                    payment_method="credit", due_date=day.isoformat(), status="opening", created_by=user["id"],
                    created_at=f"{day.isoformat()}T00:00:00+00:00"))
                made[kind] += 1
    services.trail(store, user, "opening_balances", "business", bid, str(made))
    return made


# ------------------------------------------------------------------ bulk edit
def bulk_edit(store: Store, user: dict, ids: list[str], set_price: float | None, price_percent: float | None,
              set_min: float | None, set_unit: str | None) -> dict:
    bid = user["business_id"]
    if not ids:
        raise services.BusinessError("Select at least one product.")
    n = 0
    for pid in ids:
        p = store.get("products", pid)
        if not p or p["business_id"] != bid:
            continue
        patch: dict = {}
        if set_price is not None:
            patch["sale_price"] = round(set_price, 2)
        if price_percent is not None:
            patch["sale_price"] = round(p["sale_price"] * (1 + price_percent / 100), 2)
        if set_min is not None and p["product_type"] != "service":
            patch["moq_threshold"] = set_min
        if set_unit:
            patch["unit"] = set_unit
        if any(v is not None and v < 0 for k, v in patch.items() if k in ("sale_price", "moq_threshold")):
            raise services.BusinessError("Prices and minimums cannot be negative.")
        if patch:
            store.update("products", pid, patch)
            n += 1
    services.trail(store, user, "bulk_edit", "product", "", f"{n} products")
    return dict(updated=n)


# ------------------------------------------------------------------ daily closing report
def daily_close(store: Store, bid: str, day: str) -> dict:
    sales = [o for o in store.select("orders", {"business_id": bid}) if o["order_type"] == "sale_invoice"
             and o["created_at"][:10] == day and o.get("status") != "opening"]
    buys = [o for o in store.select("orders", {"business_id": bid}) if o["order_type"] == "purchase_order" and o["created_at"][:10] == day and o.get("status") != "opening"]
    pays = [p for p in store.select("payments", {"business_id": bid}) if p["created_at"][:10] == day]
    ids = {o["id"] for o in sales}
    cogs = sum(i["quantity"] * i["unit_cost"] for i in store.select("order_items", {"business_id": bid}) if i["order_id"] in ids)
    by_method: dict[str, dict[str, float]] = {}
    for p in pays:
        m = by_method.setdefault(p["method"], dict(money_in=0.0, money_out=0.0))
        m["money_in" if p["direction"] == "in" else "money_out"] += p["amount"]
    revenue = sum(o["subtotal"] for o in sales)
    r = lambda x: round(x, 2)  # noqa: E731
    return dict(
        day=day, invoices=len(sales), sales_value=r(revenue), tax_collected=r(sum(o["tax_total"] for o in sales)),
        sales_on_credit=r(sum(o["grand_total"] - o["amount_paid"] for o in sales)),
        purchases=len(buys), purchases_value=r(sum(o["grand_total"] for o in buys)),
        money_in=r(sum(v["money_in"] for v in by_method.values())), money_out=r(sum(v["money_out"] for v in by_method.values())),
        by_method=[dict(method=k, money_in=r(v["money_in"]), money_out=r(v["money_out"])) for k, v in sorted(by_method.items())],
        gross_profit=r(revenue - cogs),
        top_items=sorted(({"name": n, "value": r(v)} for n, v in _top(store, bid, ids).items()), key=lambda x: -x["value"])[:5],
    )


def _top(store: Store, bid: str, ids: set[str]) -> dict[str, float]:
    t: dict[str, float] = defaultdict(float)
    for i in store.select("order_items", {"business_id": bid}):
        if i["order_id"] in ids:
            t[i["product_name"]] += i["line_total"]
    return t


# ------------------------------------------------------------------ follow-ups ("activities")
def activity_list(store: Store, bid: str) -> list[dict]:
    today = date.today().isoformat()
    rows = [a for a in store.select("activities", {"business_id": bid}, order_by="due_date") if not a["done"]]
    for a in rows:
        a["overdue"] = bool(a.get("due_date")) and a["due_date"][:10] < today
    return rows


# ------------------------------------------------------------------ repeat last invoice
def last_invoice(store: Store, bid: str, customer: str) -> dict | None:
    name = (customer or "").strip().lower()
    mine = [o for o in store.select("orders", {"business_id": bid}, order_by="created_at", desc=True, limit=500)
            if o["order_type"] == "sale_invoice" and o["partner_name"].lower() == name and o.get("status") != "opening"]
    if not mine:
        return None
    o = mine[0]
    items = [dict(product_id=i["product_id"], product_name=i["product_name"], quantity=i["quantity"], unit_price=i["unit_price"])
             for i in store.select("order_items", {"order_id": o["id"]})]
    return dict(order_number=o["order_number"], date=o["created_at"][:10], items=items)


def profit_report(store, bid: str, by: str = "customer", start: str | None = None, end: str | None = None) -> dict:
    """Profit by customer or by item/service. Revenue is the line value before tax; cost is what the item cost when sold.
    Opening balances are not sales. Services with no cost price show 100% margin until a cost is entered."""
    orders = {o["id"]: o for o in store.select("orders", {"business_id": bid})
              if o["order_type"] == "sale_invoice" and o.get("status") != "opening"
              and (not start or o["created_at"][:10] >= start) and (not end or o["created_at"][:10] <= end)}
    rows: dict[str, dict] = {}
    seen: dict[str, set] = {}
    for it in store.select("order_items", {"business_id": bid}):
        o = orders.get(it["order_id"])
        if not o:
            continue
        key = o["partner_name"] if by == "customer" else it["product_name"]
        r = rows.setdefault(key, dict(name=key, invoices=0, quantity=0.0, revenue=0.0, cost=0.0))
        r["quantity"] += it["quantity"]
        r["revenue"] += it["line_total"]
        r["cost"] += it["quantity"] * it["unit_cost"]
        seen.setdefault(key, set()).add(o["id"])
    out = []
    for k, r in rows.items():
        r["invoices"] = len(seen[k])
        r["revenue"], r["cost"] = round(r["revenue"], 2), round(r["cost"], 2)
        r["profit"] = round(r["revenue"] - r["cost"], 2)
        r["margin"] = round(100 * r["profit"] / r["revenue"], 1) if r["revenue"] else 0.0
        r["quantity"] = round(r["quantity"], 3)
        out.append(r)
    out.sort(key=lambda r: -r["profit"])
    rev = round(sum(r["revenue"] for r in out), 2); cost = round(sum(r["cost"] for r in out), 2)
    return dict(by=by, start=start, end=end, rows=out,
                totals=dict(revenue=rev, cost=cost, profit=round(rev - cost, 2), margin=round(100 * (rev - cost) / rev, 1) if rev else 0.0,
                            invoices=len(orders)))
