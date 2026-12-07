"""Background bots that email the CEO. Plain rules, no AI service.

Every 6 hours the health bot checks the system and emails only when something is wrong (and not the same
problem twice in one day). Once a day, after 18:00, the finance bot emails the day's figures.
What was already sent is remembered in bots_state.json so a restart never repeats a mail.
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from . import agents, health, licensing, mailer


def _file():
    return licensing.data_dir() / "bots_state.json"


def _load() -> dict:
    try:
        return json.loads(_file().read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save(s: dict) -> None:
    try:
        _file().write_text(json.dumps(s), encoding="utf-8")
    except Exception:
        pass


def health_mail(store, now: datetime | None = None) -> str:
    """Email the CEO if the health bot found something new today. Returns what happened."""
    f = health.findings(store)
    if not f:
        return "ok"
    text = "\n".join(t if t.startswith("   ") else f"- {'PROBLEM' if s == 'bad' else 'Warning'}: {t}" for s, t in f)
    sig = hashlib.sha1(text.encode()).hexdigest()[:12] + (now or datetime.now()).strftime("%Y%m%d")
    st = _load()
    if st.get("health") == sig:
        return "already sent"
    ok, msg = mailer.send_report("Health check needs attention",
                                 "Your Apricot One system health bot found:\n\n" + text +
                                 "\n\nOpen the app to look into it. You get this at most once a day per problem.")
    if ok:
        st["health"] = sig
        _save(st)
    return "sent" if ok else f"not sent: {msg}"


def finance_text(store) -> str | None:
    lines = []
    for b in store.select("businesses", None):
        d = agents.digest_data(store, b["id"])
        top = ", ".join(f"{x['name']} {x['quantity']:g}" for x in d["top_consumed_raw_materials_7d"]) or "none"
        lines.append(
            f"{b['business_name']} - {d['date']}\n"
            f"  Sales today: {d['sales_today']:,.2f}\n  Purchases today: {d['procurement_spend_today']:,.2f}\n"
            f"  Stock: {d['products_total']} products worth {d['stock_value']:,.2f}\n"
            f"  Low stock: {', '.join(d['low_stock']) or 'none'}\n"
            f"  Most used materials (7 days): {top}\n"
            f"  Open alerts: {d['open_alerts']} ({d['critical_alerts']} critical)")
    return "\n\n".join(lines) or None


def finance_mail(store, now: datetime | None = None, force: bool = False) -> str:
    now = now or datetime.now()
    today = now.date().isoformat()
    st = _load()
    if not force and (now.hour < 18 or st.get("finance") == today):
        return "not due"
    text = finance_text(store)
    if not text:
        return "nothing to report"
    ok, msg = mailer.send_report(f"Apricot One daily finance report {today}", "Today's figures:\n\n" + text)
    if ok:
        st["finance"] = today
        _save(st)
    return "sent" if ok else f"not sent: {msg}"


def weekly_text(store, now: datetime | None = None) -> str | None:
    """The CEO's week in plain words: sales, purchases, money in/out, who owes, best customers and items, stock, waiting orders."""
    now = now or datetime.now(timezone.utc)
    cut1, cut2 = (now - timedelta(days=7)).isoformat(), (now - timedelta(days=14)).isoformat()
    today = now.date().isoformat()
    blocks = []
    for b in store.select("businesses", None):
        bid = b["id"]
        cur = b.get("currency") or "PKR"
        orders = [o for o in store.select("orders", {"business_id": bid}) if o["status"] != "cancelled"]
        wk = lambda t, a, z=None, orders=orders: [o for o in orders if o["order_type"] == t and o["created_at"] >= a and (z is None or o["created_at"] < z)]  # noqa: E731
        sales, prev = wk("sale_invoice", cut1), wk("sale_invoice", cut2, cut1)
        buys = wk("purchase_order", cut1)
        s_tot, p_tot = sum(o["grand_total"] for o in sales), sum(o["grand_total"] for o in prev)
        change = f"{(s_tot - p_tot) / p_tot * 100:+.0f}% on the week before" if p_tot else "no sales the week before"
        pays = [p for p in store.select("payments", {"business_id": bid}) if p["created_at"] >= cut1]
        m_in, m_out = sum(p["amount"] for p in pays if p["direction"] == "in"), sum(p["amount"] for p in pays if p["direction"] == "out")
        owed = [o for o in orders if o["order_type"] == "sale_invoice" and o["grand_total"] - o["amount_paid"] > 0.005]
        late = [o for o in owed if o.get("due_date") and str(o["due_date"])[:10] < today]
        by_cust: dict[str, float] = defaultdict(float)
        for o in sales:
            by_cust[o["partner_name"] or "Walk-in"] += o["grand_total"]
        ids = {o["id"] for o in sales}
        by_item: dict[str, float] = defaultdict(float)
        for it in store.select("order_items", {"business_id": bid}):
            if it["order_id"] in ids:
                by_item[it["product_name"]] += it["line_total"]
        products = [p for p in store.select("products", {"business_id": bid}) if p["product_type"] != "service" and not p.get("archived")]
        low = [p["name"] for p in products if p["current_stock"] <= p["moq_threshold"]]
        waiting = len(store.select("order_requests", {"business_id": bid, "status": "new"}))
        top = lambda d: ", ".join(f"{k} ({v:,.0f})" for k, v in sorted(d.items(), key=lambda kv: -kv[1])[:3]) or "none"  # noqa: E731
        blocks.append(
            f"{b['business_name']}\n"
            f"  Sales: {cur} {s_tot:,.0f} from {len(sales)} invoice(s) - {change}\n"
            f"  Purchases: {cur} {sum(o['grand_total'] for o in buys):,.0f} from {len(buys)} order(s)\n"
            f"  Money received: {cur} {m_in:,.0f}   Money paid out: {cur} {m_out:,.0f}\n"
            f"  Customers owe you: {cur} {sum(o['grand_total'] - o['amount_paid'] for o in owed):,.0f} across {len(owed)} invoice(s); "
            f"{len(late)} overdue ({cur} {sum(o['grand_total'] - o['amount_paid'] for o in late):,.0f})\n"
            f"  Best customers: {top(by_cust)}\n"
            f"  Best sellers: {top(by_item)}\n"
            f"  Low stock: {len(low)} item(s){': ' + ', '.join(low[:8]) if low else ''}\n"
            f"  Customer orders waiting for you: {waiting}")
    return "\n\n".join(blocks) or None


def weekly_mail(store, now: datetime | None = None, force: bool = False) -> str:
    """One summary a week, from Monday 08:00 (or the first time the app is open after that in the same week)."""
    local = now or datetime.now()
    wk = f"{local.isocalendar()[0]}-W{local.isocalendar()[1]:02d}"
    st = _load()
    if not force and (st.get("weekly") == wk or local.weekday() == 0 and local.hour < 8):
        return "not due"
    text = weekly_text(store)
    if not text:
        return "nothing to report"
    ok, msg = mailer.send_report(f"Apricot One weekly summary ({wk})", "Your week at a glance (the last 7 days):\n\n" + text +
                                 "\n\nOpen Apricot One for the details behind each number.")
    if ok:
        st["weekly"] = wk
        _save(st)
    return "sent" if ok else f"not sent: {msg}"


def start_background(store_getter, every_hours: float = 6) -> None:
    def loop():
        time.sleep(120)
        while True:
            try:
                s = store_getter()
                health_mail(s)
                finance_mail(s)
                weekly_mail(s)
            except Exception:
                pass
            time.sleep(every_hours * 3600)
    threading.Thread(target=loop, daemon=True, name="ceo-bots").start()
