"""Finance helpers: bank matching, cash forecast, supplier bills, payment reminders, budgets."""
from __future__ import annotations

import csv
import io
from datetime import date, datetime, timedelta
from urllib.parse import quote

from . import commerce, services
from .services import BusinessError
from .store import Store

BANK_METHODS = ("bank_transfer", "cheque")


def _today() -> date:
    return date.today()


def _d(v: str | None) -> date | None:
    try:
        return date.fromisoformat(str(v)[:10]) if v else None
    except ValueError:
        return None


# ================================================================ 1. bank reconciliation
def _signed(p: dict) -> float:
    return round(p["amount"] if p["direction"] == "in" else -p["amount"], 2)


def parse_statement_csv(text: str) -> list[dict]:
    """Accepts columns date, description, amount  -or-  date, description, debit, credit (any order, any case)."""
    text = text.strip().lstrip("﻿")
    if not text:
        raise BusinessError("The file is empty.")
    rows = list(csv.reader(io.StringIO(text)))
    head = [h.strip().lower() for h in rows[0]]
    idx = {h: i for i, h in enumerate(head)}

    def pick(*names):
        for n in names:
            for h, i in idx.items():
                if n in h:
                    return i
        return None
    i_date, i_desc = pick("date"), pick("descr", "narrat", "detail", "particular", "memo")
    i_amt, i_dr, i_cr = pick("amount"), pick("debit", "withdraw", "paid out"), pick("credit", "deposit", "paid in")
    if i_date is None or (i_amt is None and i_dr is None and i_cr is None):
        raise BusinessError("Could not find the columns. The file needs: date, description and amount (or debit and credit).")

    def num(v):
        v = (v or "").replace(",", "").replace("(", "-").replace(")", "").strip()
        return float(v) if v not in ("", "-") else 0.0
    out = []
    for r in rows[1:]:
        if not any(c.strip() for c in r):
            continue
        try:
            day = _parse_day(r[i_date])
            amt = num(r[i_amt]) if i_amt is not None else num(r[i_cr] if i_cr is not None and i_cr < len(r) else "") - num(r[i_dr] if i_dr is not None and i_dr < len(r) else "")
        except (ValueError, IndexError):
            raise BusinessError(f"Could not read the line: {','.join(r)[:80]}")
        out.append(dict(date=day, description=(r[i_desc] if i_desc is not None and i_desc < len(r) else "")[:200], amount=amt))
    return out


def _parse_day(v: str) -> str:
    v = v.strip()
    for f in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%d/%m/%y", "%d-%b-%Y", "%d %b %Y"):
        try:
            return datetime.strptime(v, f).date().isoformat()
        except ValueError:
            continue
    raise ValueError(v)


def bank_import(store: Store, user: dict, rows: list[dict]) -> dict:
    bid = user["business_id"]
    have = {(b["day"][:10], round(b["amount"], 2), (b.get("description") or "")) for b in store.select("bank_lines", {"business_id": bid})}
    added = skipped = 0
    for r in rows:
        try:
            day, amt = str(r["date"])[:10], round(float(r["amount"]), 2)
        except (KeyError, TypeError, ValueError):
            raise BusinessError("Each bank line needs a date and an amount.") from None
        if _d(day) is None or amt == 0:
            continue
        key = (day, amt, (r.get("description") or "")[:200])
        if key in have:
            skipped += 1
            continue
        store.insert("bank_lines", dict(business_id=bid, day=day, description=key[2], amount=amt))
        have.add(key)
        added += 1
    matched = bank_auto_match(store, bid)
    services.trail(store, user, "import", "bank_statement", "", f"{added} lines, {matched} matched")
    return dict(added=added, duplicates_skipped=skipped, auto_matched=matched)


def bank_auto_match(store: Store, bid: str) -> int:
    lines = [b for b in store.select("bank_lines", {"business_id": bid}) if b["status"] == "unmatched"]
    used = {b["payment_id"] for b in store.select("bank_lines", {"business_id": bid}) if b.get("payment_id")}
    pays = [p for p in store.select("payments", {"business_id": bid}) if p["method"] in BANK_METHODS and p["id"] not in used]
    n = 0
    for b in sorted(lines, key=lambda x: x["day"]):
        best, gap = None, 99
        for p in pays:
            if p["id"] in used or abs(_signed(p) - b["amount"]) > 0.009:
                continue
            g = abs((_d(p["created_at"]) - _d(b["day"])).days)
            if g <= 7 and g < gap:
                best, gap = p, g
        if best:
            store.update("bank_lines", b["id"], dict(status="matched", payment_id=best["id"]))
            used.add(best["id"])
            n += 1
    return n


def bank_view(store: Store, bid: str) -> dict:
    lines = store.select("bank_lines", {"business_id": bid}, order_by="day", desc=True, limit=500)
    pays = {p["id"]: p for p in store.select("payments", {"business_id": bid})}
    orders = {o["id"]: o for o in store.select("orders", {"business_id": bid})}
    bills = {b["id"]: b for b in store.select("supplier_bills", {"business_id": bid})}
    used = set()

    def label(p):
        if p.get("order_id") and p["order_id"] in orders:
            o = orders[p["order_id"]]
            return f"{o['order_number']} {o['partner_name']}"
        if p.get("bill_id") and p["bill_id"] in bills:
            b = bills[p["bill_id"]]
            return f"Bill {b['bill_number'] or ''} {b['party_name']}".strip()
        return p.get("note") or "Payment"
    for b in lines:
        p = pays.get(b.get("payment_id") or "")
        b["match"] = dict(id=p["id"], label=label(p), amount=_signed(p), date=p["created_at"][:10]) if p else None
        if p:
            used.add(p["id"])
    unrec = [dict(id=p["id"], date=p["created_at"][:10], label=label(p), method=p["method"], amount=_signed(p))
             for p in pays.values() if p["method"] in BANK_METHODS and p["id"] not in used]
    unrec.sort(key=lambda r: r["date"], reverse=True)
    book = round(sum(_signed(p) for p in pays.values() if p["method"] in BANK_METHODS), 2)
    stmt = round(sum(b["amount"] for b in store.select("bank_lines", {"business_id": bid}) if b["status"] != "ignored"), 2)
    return dict(lines=lines, unreconciled_payments=unrec, book_balance=book, statement_balance=stmt,
                difference=round(stmt - book, 2),
                unmatched_lines=sum(1 for b in lines if b["status"] == "unmatched"),
                matched_lines=sum(1 for b in lines if b["status"] == "matched"))


def bank_set(store: Store, user: dict, line_id: str, action: str, payment_id: str | None = None) -> dict:
    b = store.get("bank_lines", line_id)
    if not b or b["business_id"] != user["business_id"]:
        raise BusinessError("Bank line not found.")
    if action == "match":
        p = store.get("payments", payment_id or "")
        if not p or p["business_id"] != user["business_id"] or p["method"] not in BANK_METHODS:
            raise BusinessError("Choose a bank or cheque payment to match.")
        if any(x.get("payment_id") == p["id"] and x["id"] != line_id for x in store.select("bank_lines", {"business_id": user["business_id"]})):
            raise BusinessError("That payment is already matched to another bank line.")
        if abs(_signed(p) - b["amount"]) > 0.009:
            raise BusinessError(f"Amounts differ: bank {b['amount']:,.2f}, payment {_signed(p):,.2f}.")
        upd = dict(status="matched", payment_id=p["id"])
    elif action == "unmatch":
        upd = dict(status="unmatched", payment_id=None)
    elif action == "ignore":
        upd = dict(status="ignored", payment_id=None)
    else:
        raise BusinessError("Unknown action.")
    services.trail(store, user, action, "bank_line", line_id, f"{b['amount']:,.2f}")
    return store.update("bank_lines", line_id, upd)


# ================================================================ 2. cash flow forecast
def cash_forecast(store: Store, bid: str, days: int = 90, with_overheads: bool = False, today: date | None = None) -> dict:
    today = today or _today()
    weeks = max(1, (days + 6) // 7)
    end = today + timedelta(days=weeks * 7)
    pays = store.select("payments", {"business_id": bid})
    opening = round(sum(_signed(p) for p in pays), 2)
    events: list[tuple[date, float, str]] = []
    at_risk = 0.0
    for o in store.select("orders", {"business_id": bid}):
        bal = round(o["grand_total"] - o["amount_paid"], 2)
        if bal <= 0.009 or o["order_type"] not in ("sale_invoice", "purchase_order"):
            continue
        due = _d(o.get("due_date")) or today + timedelta(days=30)
        if o["order_type"] == "sale_invoice":
            if (today - due).days > 30:
                at_risk += bal
                continue
            events.append((max(due, today + timedelta(days=7)) if due < today else due, bal, f"Collect {o['partner_name']} {o['order_number']}"))
        else:
            events.append((max(due, today + timedelta(days=1)), -bal, f"Pay {o['partner_name']} {o['order_number']}"))
    for b in store.select("supplier_bills", {"business_id": bid}):
        bal = round(b["amount"] - b["paid"], 2)
        if b["status"] == "open" and bal > 0.009:
            due = _d(b.get("due_date")) or today + timedelta(days=30)
            events.append((max(due, today + timedelta(days=1)), -bal, f"Bill {b['party_name']} {b.get('bill_number') or ''}".strip()))
    if with_overheads:
        exp = store.select("fixed_expenses", {"business_id": bid})
        m3 = {(today.replace(day=1) - timedelta(days=30 * k)).strftime("%Y-%m") for k in range(1, 4)}
        tot = sum(e["amount"] for e in exp if e["billing_month"][:7] in m3 and e["category"].lower() != "payroll")
        monthly = tot / 3
        payroll = sum(h["monthly_salary"] for h in store.select("hr_employees", {"business_id": bid}) if h.get("active"))
        y, m = today.year, today.month
        while True:
            m += 1
            if m == 13:
                y, m = y + 1, 1
            first = date(y, m, 1)
            if first > end:
                break
            if monthly > 0:
                events.append((first, -round(monthly, 2), "Usual monthly bills (average of last 3 months)"))
            if payroll > 0:
                events.append((first, -round(payroll, 2), "Salaries"))
    rows, running = [], opening
    low = dict(closing=opening, week_start=today.isoformat())
    short = None
    for w in range(weeks):
        a, z = today + timedelta(days=7 * w), today + timedelta(days=7 * w + 7)
        ev = [e for e in events if a <= e[0] < z] if w else [e for e in events if e[0] < z]
        inflow = round(sum(e[1] for e in ev if e[1] > 0), 2)
        outflow = round(-sum(e[1] for e in ev if e[1] < 0), 2)
        running = round(running + inflow - outflow, 2)
        rows.append(dict(week_start=a.isoformat(), inflow=inflow, outflow=outflow, closing=running,
                         items=[dict(text=t, amount=v, date=d.isoformat()) for d, v, t in sorted(ev, key=lambda e: e[0])][:12]))
        if running < low["closing"]:
            low = dict(closing=running, week_start=a.isoformat())
        if running < 0 and short is None:
            short = a.isoformat()
    return dict(opening=opening, weeks=rows, lowest=low, shortfall_from=short, at_risk=round(at_risk, 2),
                includes_overheads=with_overheads, as_of=today.isoformat(),
                total_in=round(sum(r["inflow"] for r in rows), 2), total_out=round(sum(r["outflow"] for r in rows), 2))


# ================================================================ 3. supplier bills
def bills_list(store: Store, bid: str, status: str = "open") -> list[dict]:
    out, today = [], _today()
    for b in store.select("supplier_bills", {"business_id": bid}, order_by="due_date"):
        b["balance"] = round(b["amount"] - b["paid"], 2)
        due = _d(b.get("due_date"))
        b["days_to_due"] = (due - today).days if due else None
        if status == "open" and b["status"] != "open":
            continue
        if status == "paid" and b["status"] != "paid":
            continue
        out.append(b)
    return out


def bill_create(store: Store, user: dict, *, party_name: str, bill_number: str | None, amount: float,
                bill_date: str | None, due_date: str | None, note: str | None) -> dict:
    bid = user["business_id"]
    name = party_name.strip()
    if not name:
        raise BusinessError("Supplier name is required.")
    if amount <= 0:
        raise BusinessError("Bill amount must be above zero.")
    party = next((p for p in store.select("parties", {"business_id": bid, "party_type": "supplier"}) if p["name"].lower() == name.lower()), None)
    if not party:
        party = store.insert("parties", dict(business_id=bid, party_type="supplier", name=name))
    bd = bill_date or _today().isoformat()
    due = due_date or (_d(bd) + timedelta(days=party.get("credit_days") or 30)).isoformat()
    row = store.insert("supplier_bills", dict(business_id=bid, party_id=party["id"], party_name=name, bill_number=bill_number,
                                              bill_date=bd, due_date=due, amount=amount, note=(note or "")[:300]))
    services.trail(store, user, "create", "supplier_bill", row["id"], f"{name} {amount:,.2f}")
    return row


def bill_pay(store: Store, user: dict, bill_id: str, amount: float, method: str) -> dict:
    bid = user["business_id"]
    b = store.get("supplier_bills", bill_id)
    if not b or b["business_id"] != bid:
        raise BusinessError("Bill not found.")
    bal = round(b["amount"] - b["paid"], 2)
    if amount <= 0 or amount > bal + 0.01:
        raise BusinessError(f"Payment must be between 0 and the open balance ({bal:g}).")
    store.insert("payments", dict(business_id=bid, bill_id=bill_id, direction="out", amount=amount, method=method,
                                  note=f"Bill {b.get('bill_number') or ''} {b['party_name']}".strip()))
    paid = round(b["paid"] + amount, 2)
    services.trail(store, user, "payment", "supplier_bill", bill_id, f"{amount:g} via {method}")
    return store.update("supplier_bills", bill_id, dict(paid=paid, status="paid" if paid >= b["amount"] - 0.009 else "open"))


def pay_this_week(store: Store, bid: str, days: int = 7) -> dict:
    """Everything we owe that falls due within `days` (or is already late): supplier bills and unpaid purchase orders."""
    today = _today()
    items = []
    for b in bills_list(store, bid, "open"):
        due = _d(b.get("due_date"))
        if due and (due - today).days <= days:
            items.append(dict(kind="bill", id=b["id"], party=b["party_name"], ref=b.get("bill_number") or "Bill", due_date=b["due_date"],
                              balance=b["balance"], late_days=max((today - due).days, 0)))
    for o in store.select("orders", {"business_id": bid, "order_type": "purchase_order"}):
        bal = round(o["grand_total"] - o["amount_paid"], 2)
        due = _d(o.get("due_date"))
        if bal > 0.009 and due and (due - today).days <= days:
            items.append(dict(kind="purchase_order", id=o["id"], party=o["partner_name"], ref=o["order_number"], due_date=o["due_date"],
                              balance=bal, late_days=max((today - due).days, 0)))
    items.sort(key=lambda r: r["due_date"])
    return dict(items=items, total=round(sum(i["balance"] for i in items), 2), late=sum(1 for i in items if i["late_days"] > 0))


def bills_check_due(store: Store, bid: str) -> int:
    """Notify finance once per bill when it is due within 3 days or late."""
    n = 0
    today = _today()
    for b in bills_list(store, bid, "open"):
        due = _d(b.get("due_date"))
        if due is None or (due - today).days > 3:
            continue
        tag = "late" if due < today else "soon"
        if b.get("last_notified") == tag:
            continue
        services.notify(store, bid, f"Bill {'overdue' if tag == 'late' else 'due soon'}: {b['party_name']}",
                        f"{b['balance']:,.2f} due {b['due_date']}.", roles=("finance_manager",), kind="alert", entity="bill", entity_id=b["id"])
        store.update("supplier_bills", b["id"], dict(last_notified=tag))
        n += 1
    return n


# ================================================================ 5. payment reminders
def _reminder_text(biz: dict, name: str, level: str, total: float, invoices: list[dict]) -> str:
    lines = "\n".join(f"- {i['order_number']}: {i['balance']:,.2f} (due {i['due_date']})" for i in invoices[:8])
    me = biz.get("business_name") or ""
    tail = f"\nRegards,\n{me}" + (f"\n{biz['phone']}" if biz.get("phone") else "")
    if level == "gentle":
        return (f"Assalam o Alaikum {name},\nA friendly reminder that these invoices are now past their due date:\n{lines}\n"
                f"Total: {total:,.2f}. Please let us know when we can expect payment. Thank you!{tail}")
    if level == "firm":
        return (f"Dear {name},\nOur records show these invoices are overdue:\n{lines}\nTotal overdue: {total:,.2f}. "
                f"Kindly arrange payment this week or tell us the date you will pay.{tail}")
    return (f"Dear {name},\nFINAL REMINDER: the following invoices are seriously overdue:\n{lines}\nTotal overdue: {total:,.2f}. "
            f"Please settle immediately. Further orders may be held until the account is cleared.{tail}")


def reminders(store: Store, bid: str) -> dict:
    biz = store.get("businesses", bid)
    today = _today()
    log = {}
    for r in store.select("reminder_log", {"business_id": bid}, order_by="created_at"):
        log[r["party_id"]] = r
    rows = []
    for r in commerce.aging(store, bid, "receivable")["rows"]:
        late = [i for i in r["invoices"] if i["days_late"] > 0]
        if not late:
            continue
        worst = max(i["days_late"] for i in late)
        level = "gentle" if worst <= 7 else "firm" if worst <= 30 else "final"
        total = round(sum(i["balance"] for i in late), 2)
        text = _reminder_text(biz, r["party"], level, total, late)
        phone = "".join(c for c in (r.get("phone") or "") if c.isdigit())
        if phone.startswith("0"):
            phone = "92" + phone[1:]
        last = log.get(r["party_id"])
        recent = bool(last) and (today - _d(last["created_at"])).days < 3
        party = store.get("parties", r["party_id"]) if r["party_id"] else {}
        rows.append(dict(party_id=r["party_id"], party=r["party"], phone=r.get("phone"), email=(party or {}).get("email"),
                         overdue=total, oldest_days=worst, level=level, invoices=late, message=text,
                         whatsapp_link=f"https://wa.me/{phone}?text={quote(text)}" if phone else None,
                         last_reminded=last["created_at"][:10] if last else None, reminded_recently=recent))
    rows.sort(key=lambda r: (-r["oldest_days"]))
    return dict(rows=rows, total_overdue=round(sum(r["overdue"] for r in rows), 2))


def reminder_log(store: Store, user: dict, party_id: str, channel: str) -> dict:
    bid = user["business_id"]
    row = next((r for r in reminders(store, bid)["rows"] if r["party_id"] == party_id), None)
    if not row:
        raise BusinessError("This customer has nothing overdue.")
    services.trail(store, user, "reminder", "party", party_id, f"{channel} {row['level']}")
    return store.insert("reminder_log", dict(business_id=bid, party_id=party_id, party_name=row["party"], channel=channel,
                                             level=row["level"], amount=row["overdue"], created_by=user["id"]))


# ================================================================ 7. budgets (vault)
def budget_status(store: Store, bid: str, month: str | None = None) -> dict:
    month = month or _today().strftime("%Y-%m")
    spent: dict[str, float] = {}
    for e in store.select("fixed_expenses", {"business_id": bid}):
        if e["billing_month"][:7] == month:
            k = e["category"].strip().lower()
            spent[k] = spent.get(k, 0) + e["amount"]
    out, seen = [], set()
    for b in store.select("budgets", {"business_id": bid}, order_by="category"):
        s = round(spent.get(b["category"].lower(), 0), 2)
        seen.add(b["category"].lower())
        pct = round(100 * s / b["monthly_limit"]) if b["monthly_limit"] > 0 else 0
        out.append(dict(id=b["id"], category=b["category"], limit=b["monthly_limit"], spent=s, pct=pct,
                        left=round(b["monthly_limit"] - s, 2), state="over" if pct >= 100 else "warn" if pct >= 80 else "ok"))
    unbudgeted = [dict(category=k.title(), spent=round(v, 2)) for k, v in spent.items() if k not in seen]
    return dict(month=month, budgets=out, unbudgeted=unbudgeted,
                total_limit=round(sum(b["limit"] for b in out), 2), total_spent=round(sum(b["spent"] for b in out), 2))


def budget_set(store: Store, user: dict, category: str, limit: float) -> dict:
    bid = user["business_id"]
    cat = category.strip().title()
    if not cat:
        raise BusinessError("Category is required.")
    if limit < 0:
        raise BusinessError("Limit cannot be negative.")
    ex = next((b for b in store.select("budgets", {"business_id": bid}) if b["category"].lower() == cat.lower()), None)
    services.trail(store, user, "set", "budget", cat, f"{limit:,.2f}")
    if ex:
        if limit == 0:
            store.update("budgets", ex["id"], dict(monthly_limit=0))
        return store.update("budgets", ex["id"], dict(monthly_limit=limit, last_alert=None))
    return store.insert("budgets", dict(business_id=bid, category=cat, monthly_limit=limit))


def budget_check(store: Store, bid: str, category: str, month: str) -> None:
    """After an expense is uploaded: tell the CEO once when a budget reaches 80% and once when it is passed."""
    for b in budget_status(store, bid, month[:7])["budgets"]:
        if b["category"].lower() != category.lower() or b["limit"] <= 0 or b["state"] == "ok":
            continue
        row = store.get("budgets", b["id"])
        tag = f"{month[:7]}:{b['state']}"
        if row.get("last_alert") == tag:
            continue
        services.notify(store, bid, f"Budget {'passed' if b['state'] == 'over' else 'almost used'}: {b['category']}",
                        f"{b['spent']:,.2f} of {b['limit']:,.2f} ({b['pct']}%) for {month[:7]}.", kind="alert")
        store.update("budgets", b["id"], dict(last_alert=tag))
