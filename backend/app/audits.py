"""Rule-based audit bots.

Every rule here is plain Python on purpose: instant, free, repeatable and
explainable to an auditor. The LLM agents (agents.py) are only used where
language is the job (RFQ emails, summaries, explaining findings).

Each bot returns a list of findings. `run_all_audits` writes them to
`ai_agent_logs`, skipping any finding that was already raised (dedupe_key).
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

from . import config, policy
from .store import Store

Finding = dict


def _finding(agent: str, dept: str, severity: str, title: str, detail: str, key: str,
             order_id: str | None = None) -> Finding:
    return dict(agent_name=agent, department=dept, severity=severity, title=title,
                action_taken_or_finding=detail, dedupe_key=key, related_order_id=order_id)


def _next_month(ym: str) -> str:
    y, m = int(ym[:4]), int(ym[5:7])
    return f"{y + (m == 12)}-{(m % 12) + 1:02d}"


def _pct(new: float, old: float) -> float:
    return (new - old) / old * 100 if old else 0.0


# ------------------------------------------------------------------ procurement
def procurement_audit(store: Store, bid: str) -> list[Finding]:
    """Purchase price more than X% above the previous purchase price of the same product."""
    out: list[Finding] = []
    orders = sorted(store.select("orders", {"business_id": bid, "order_type": "purchase_order"}),
                    key=lambda o: o["created_at"])
    items_by_order = defaultdict(list)
    for it in store.select("order_items", {"business_id": bid}):
        items_by_order[it["order_id"]].append(it)
    last_price: dict[str, float] = {}
    for o in orders:
        for it in items_by_order[o["id"]]:
            prev = last_price.get(it["product_id"])
            if prev and _pct(it["unit_price"], prev) > config.PROCUREMENT_PRICE_SPIKE_PCT:
                out.append(_finding(
                    "Procurement_Audit_Bot", "Procurement", "critical" if _pct(it["unit_price"], prev) > 25 else "warning",
                    f"Price spike on {it['product_name']} ({o['order_number']})",
                    f"{o['partner_name']} charged {it['unit_price']:g} per unit, "
                    f"{_pct(it['unit_price'], prev):.1f}% above the previous rate of {prev:g}. "
                    f"Limit is {config.PROCUREMENT_PRICE_SPIKE_PCT:g}%. Compare with other suppliers before paying.",
                    f"proc:{it['id']}", o["id"]))
            last_price[it["product_id"]] = it["unit_price"]
    return out


# -------------------------------------------------------------------- warehouse
def warehouse_audit(store: Store, bid: str) -> list[Finding]:
    """Ledger vs shelf mismatch, negative stock and abnormal wastage."""
    out: list[Finding] = []
    since = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
    moves_by_product = defaultdict(list)
    for m in store.select("stock_movements", {"business_id": bid}):
        moves_by_product[m["product_id"]].append(m)
    month = date.today().strftime("%Y-%m")
    for p in store.select("products", {"business_id": bid}):
        moves = moves_by_product[p["id"]]
        ledger = round(sum(m["quantity"] for m in moves), 2)
        if moves and abs(ledger - p["current_stock"]) > 0.01:
            missing = round(ledger - p["current_stock"], 2)
            out.append(_finding(
                "Warehouse_Audit_Bot", "Warehouse", "critical",
                f"Stock mismatch: {p['name']}",
                f"Movement ledger says {ledger:g} {p['unit']} but the system stock shows {p['current_stock']:g}. "
                f"Difference: {missing:+g}. Check for unrecorded issues, theft or a manual edit.",
                f"stock:{p['id']}:{ledger}:{p['current_stock']}"))
        if p["current_stock"] < 0:
            out.append(_finding("Warehouse_Audit_Bot", "Warehouse", "critical", f"Negative stock: {p['name']}",
                                f"Stock is {p['current_stock']:g} {p['unit']}. Something was issued that never arrived.",
                                f"neg:{p['id']}:{month}"))
        if p["product_type"] == "raw_material":
            recent = [m for m in moves if m["created_at"] >= since]
            used = -sum(m["quantity"] for m in recent if m["movement_type"] == "production_use")
            wasted = -sum(m["quantity"] for m in recent if m["movement_type"] == "wastage")
            total = used + wasted
            if wasted > 0 and total > 0 and wasted / total * 100 > config.WASTAGE_LIMIT_PCT:
                out.append(_finding(
                    "Warehouse_Audit_Bot", "Production", "warning", f"High wastage: {p['name']}",
                    f"{wasted:g} {p['unit']} wasted out of {total:g} consumed in 30 days "
                    f"({wasted / total * 100:.1f}%). Limit is {config.WASTAGE_LIMIT_PCT:g}%.",
                    f"waste:{p['id']}:{month}"))
    return out


# ------------------------------------------------------------------------ sales
def sales_audit(store: Store, bid: str) -> list[Finding]:
    """Sales below cost, and credit customers who are overdue."""
    out: list[Finding] = []
    orders = {o["id"]: o for o in store.select("orders", {"business_id": bid})}
    for it in store.select("order_items", {"business_id": bid}):
        o = orders.get(it["order_id"])
        if o and o["order_type"] == "sale_invoice" and it["unit_cost"] > 0 and it["unit_price"] < it["unit_cost"]:
            loss = (it["unit_cost"] - it["unit_price"]) * it["quantity"]
            out.append(_finding(
                "Sales_Margin_Audit_Bot", "Sales", "critical",
                f"Sold below cost: {it['product_name']} ({o['order_number']})",
                f"Sold to {o['partner_name']} at {it['unit_price']:g} but cost is {it['unit_cost']:g}. "
                f"Loss on this line: {loss:,.2f}. Consider freezing and re-pricing.",
                f"below:{it['id']}", o["id"]))
    today = date.today()
    for o in orders.values():
        balance = round(o["grand_total"] - o["amount_paid"], 2)
        if o["order_type"] == "sale_invoice" and balance > 0 and o.get("due_date"):
            days = (today - date.fromisoformat(o["due_date"][:10])).days
            if days > 0:
                out.append(_finding(
                    "Sales_Margin_Audit_Bot", "Sales", "critical" if days > 30 else "warning",
                    f"Overdue payment: {o['partner_name']} ({o['order_number']})",
                    f"{balance:,.2f} is {days} day(s) overdue. Send a reminder before delivering more goods on credit.",
                    f"overdue:{o['id']}:{'30' if days > 30 else '0'}", o["id"]))
    return out


# ------------------------------------------------------------- logistics, finance
def logistics_finance_audit(store: Store, bid: str) -> list[Finding]:
    out: list[Finding] = []
    # 1. outsourced logistics: cost per unit vs the average of earlier outsourced deals
    qty_by_order = defaultdict(float)
    for it in store.select("order_items", {"business_id": bid}):
        qty_by_order[it["order_id"]] += it["quantity"]
    outs = sorted([o for o in store.select("orders", {"business_id": bid})
                   if o["logistics_type"] == "outsourced" and o["logistics_cost"] > 0 and qty_by_order[o["id"]] > 0],
                  key=lambda o: o["created_at"])
    history: list[float] = []
    for o in outs:
        per_unit = o["logistics_cost"] / qty_by_order[o["id"]]
        if len(history) >= 2:
            avg = sum(history) / len(history)
            if _pct(per_unit, avg) > config.LOGISTICS_SPIKE_PCT:
                out.append(_finding(
                    "Logistics_Finance_Audit_Bot", "Logistics", "warning",
                    f"Logistics cost spike ({o['order_number']})",
                    f"Outsourced freight was {per_unit:.2f} per unit versus a historical average of {avg:.2f} "
                    f"({_pct(per_unit, avg):.1f}% higher, limit {config.LOGISTICS_SPIKE_PCT:g}%). "
                    f"Ask the transporter to justify or get a competing quote.", f"logi:{o['id']}", o["id"]))
        history.append(per_unit)
    # 2. utilities: Electricity / Fuel month-over-month
    by_cat = defaultdict(dict)
    expenses = store.select("fixed_expenses", {"business_id": bid})
    for e in expenses:
        by_cat[e["category"].strip().title()][e["billing_month"][:7]] = e
    for cat in ("Electricity", "Fuel"):
        months = sorted(by_cat.get(cat, {}))
        for prev_m, cur_m in zip(months, months[1:]):
            if _next_month(prev_m) != cur_m:  # only compare consecutive calendar months
                continue
            prev, cur = by_cat[cat][prev_m], by_cat[cat][cur_m]
            if _pct(cur["amount"], prev["amount"]) > config.UTILITY_SPIKE_PCT:
                f = _finding(
                    "Logistics_Finance_Audit_Bot", "Finance", "warning",
                    f"{cat} bill spike in {cur_m}",
                    f"{cat} rose from {prev['amount']:,.2f} to {cur['amount']:,.2f} "
                    f"({_pct(cur['amount'], prev['amount']):.1f}% up, limit {config.UTILITY_SPIKE_PCT:g}%)."
                    + (f" Units consumed went from {prev['units_consumed']:g} to {cur['units_consumed']:g}."
                       if cur["units_consumed"] else "")
                    + " Check meter readings, leaks or unauthorised usage.", f"util:{cat}:{cur_m}")
                f["_flag_expense_id"] = None if cur["is_flagged_by_ai"] else cur["id"]
                out.append(f)
    return out


# ------------------------------------------------- software errors & data quality
def system_audit(store: Store, bid: str) -> list[Finding]:
    """Watches the app itself: repeated crashes and bad data entry."""
    out: list[Finding] = []
    since = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat()
    groups: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for e in store.select("app_errors", {"business_id": bid, "status": "open"}):
        if e["created_at"] >= since:
            groups[(e["source"], e["message"][:120])].append(e)
    today = date.today().isoformat()
    for (source, msg), errs in groups.items():
        if len(errs) >= config.ERROR_WARN_COUNT:
            sev = "critical" if len(errs) >= config.ERROR_CRITICAL_COUNT else "warning"
            out.append(_finding(
                "Software_Error_Monitor", "System", sev, f"Repeated {source} error ({len(errs)}x in 24h)",
                f"'{msg}' happened {len(errs)} times. Latest context: {errs[-1].get('context') or 'n/a'}.",
                f"err:{source}:{msg}:{today}"))
    orders = store.select("orders", {"business_id": bid})
    seen: dict[str, str] = {}
    for o in orders:
        if o["order_number"] in seen:
            out.append(_finding("Software_Error_Monitor", "System", "warning",
                                f"Duplicate order number {o['order_number']}",
                                "Two orders share one number. Invoices must be unique.", f"dup:{o['order_number']}"))
        seen[o["order_number"]] = o["id"]
    items_by_order = defaultdict(list)
    for it in store.select("order_items", {"business_id": bid}):
        items_by_order[it["order_id"]].append(it)
        if it["quantity"] <= 0 or it["unit_price"] <= 0:
            out.append(_finding("Software_Error_Monitor", "System", "warning", "Zero or negative line",
                                f"{it['product_name']} has quantity {it['quantity']:g} and price {it['unit_price']:g}.",
                                f"badline:{it['id']}", it["order_id"]))
    for o in orders:
        expected = round(sum(i["line_total"] + i["tax_amount"] for i in items_by_order[o["id"]]) + o["logistics_cost"], 2)
        if items_by_order[o["id"]] and abs(expected - o["grand_total"]) > 0.05:
            out.append(_finding("Software_Error_Monitor", "System", "critical",
                                f"Total mismatch on {o['order_number']}",
                                f"Lines + tax + logistics = {expected:,.2f} but the order total is {o['grand_total']:,.2f}.",
                                f"total:{o['id']}", o["id"]))
    return out


BOTS = {
    "procurement": procurement_audit,
    "warehouse": warehouse_audit,
    "sales": sales_audit,
    "logistics_finance": logistics_finance_audit,
    "system": system_audit,
    "production": lambda store, bid: production_audit(store, bid),
}


def write_findings(store: Store, bid: str, findings: list[Finding], pol: dict | None = None) -> list[dict]:
    """Insert only findings not already on record (resolved ones stay resolved). Guarded by policy."""
    known = {l["dedupe_key"] for l in store.select("ai_agent_logs", {"business_id": bid}) if l.get("dedupe_key")}
    created = []
    for f in findings:
        flag_id = f.get("_flag_expense_id")
        row = {k: v for k, v in f.items() if not k.startswith("_")}
        if flag_id:
            if pol is not None:
                policy.guard(pol, "flag_expense")
            store.update("fixed_expenses", flag_id, {"is_flagged_by_ai": True})
        if row["dedupe_key"] in known:
            continue
        known.add(row["dedupe_key"])
        if pol is not None:
            policy.guard(pol, "write_alert")
        created.append(store.insert("ai_agent_logs", {**row, "business_id": bid}))
    if pol is not None and created:
        policy.log_action(store, bid, "Audit_Bots", "write_alert", f"{len(created)} new finding(s)")
    return created


def auto_freeze(store: Store, bid: str, pol: dict, created: list[dict]) -> list[str]:
    """Only if a Co-CEO switched it on: freeze (reversibly) the order behind a CRITICAL finding."""
    frozen = []
    if not pol["auto_freeze_orders"]:
        return frozen
    for log in created:
        oid = log.get("related_order_id")
        if log["severity"] != "critical" or not oid:
            continue
        order = store.get("orders", oid)
        if not order or order["status"] not in ("pending", "confirmed"):
            continue
        policy.guard(pol, "freeze_order")
        store.update("orders", oid, {"status": "frozen"})
        store.update("ai_agent_logs", log["id"], {"status": "frozen"})
        policy.log_action(store, bid, log["agent_name"], "freeze_order", f"{order['order_number']}: {log['title']}")
        frozen.append(order["order_number"])
    return frozen


def production_audit(store: Store, bid: str) -> list[Finding]:
    """Materials used beyond the recipe allowance (waste, theft or a wrong recipe)."""
    import json
    out: list[Finding] = []
    for run in store.select("production_runs", {"business_id": bid}):
        try:
            lines = json.loads(run.get("details") or "[]")
        except ValueError:
            continue
        fin = store.get("products", run["finished_product_id"])
        bom = {b["raw_product_id"]: b for b in store.select("bom_items", {"business_id": bid, "finished_product_id": run["finished_product_id"]})}
        for ln in lines:
            allow = bom.get(ln["raw_id"], {}).get("allowance_pct", 2)
            if ln["expected"] > 0 and ln["used"] > ln["expected"] * (1 + allow / 100):
                over = (ln["used"] / ln["expected"] - 1) * 100
                out.append(_finding("production_bot", "warehouse", "critical" if over > 3 * allow + 5 else "warning",
                    f"Extra {ln['name']} used in {run['batch_serial_number']}",
                    f"Recipe says {ln['expected']:g} for {run['quantity']:g} x {fin['name'] if fin else '?'}, "
                    f"but {ln['used']:g} was used ({over:.1f}% over, allowance {allow:g}%).",
                    f"prod-over:{run['id']}:{ln['raw_id']}"))
    return out


def run_all_audits(store: Store, bid: str, only: list[str] | None = None) -> dict:
    """Internal review. Always on: it is not an agent a user can pause, configure or see, and it only ever
    RECOMMENDS (it writes findings; it never freezes, edits or deletes anything)."""
    summary, created_total = {}, []
    for name, fn in BOTS.items():
        if only and name not in only:
            continue
        found = fn(store, bid)
        created = write_findings(store, bid, found, None)
        summary[name] = dict(found=len(found), new=len(created))
        created_total.extend(created)
    return dict(bots=summary, new_findings=created_total, total_new=len(created_total))


def run_for_everyone(store: Store) -> None:
    """Background pass over every business on this installation."""
    for b in store.select("businesses"):
        try:
            run_all_audits(store, b["id"])
        except Exception:  # noqa: BLE001 - never let a review crash the app
            pass


def start_background(store_getter, every_minutes: int = 20) -> None:
    import threading
    import time

    def loop():
        time.sleep(30)
        while True:
            run_for_everyone(store_getter())
            time.sleep(every_minutes * 60)
    threading.Thread(target=loop, daemon=True, name="review").start()
