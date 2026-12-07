"""The Business Coach's server side: answers about the business's own customers, remembers what people ask,
and keeps answers the owner has taught it. Everything stays in this business's own data."""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from datetime import date, timedelta

from . import services
from .store import Store

SALES_ROLES = ("co_ceo", "finance_manager", "sales_staff")
_MONEY = lambda n, cur: f"{cur} {n:,.0f}"  # noqa: E731
_STOP = set("the a an of for and or is are was what whats who whom how much many me my our to do does did have has with from about tell show give list all any customer customers client clients party number phone mobile contact address location city owe owes owed balance pending outstanding due last latest recent invoice invoices order orders bill bills history total sales sold buy bought buys paid payment credit limit email ntn details detail info information profile when where which his her their its please can you i we".split())
_WORD = re.compile(r"[a-z0-9]+")


def _norm(s: str) -> str:
    return " ".join(_WORD.findall((s or "").lower()))


def _tokens(s: str) -> list[str]:
    return [t for t in _WORD.findall((s or "").lower()) if len(t) >= 3 and t not in _STOP]


def _age(o: dict) -> int:
    d = (o.get("due_date") or o["created_at"])[:10]
    try:
        return max((date.today() - date.fromisoformat(d)).days, 0)
    except ValueError:
        return 0


class _Index:
    """Customers by name token, built once per question so lookups stay quick with thousands of customers."""
    def __init__(self, parties: list[dict]):
        self.parties = parties
        self.by_tok: dict[str, list[dict]] = defaultdict(list)
        for p in parties:
            for t in set(_tokens(p["name"])):
                self.by_tok[t].append(p)

    def find(self, q: str) -> list[dict]:
        nq = " " + _norm(q) + " "
        digits = re.findall(r"\d[\d\-\s]{5,}\d", q)
        if digits:
            ds = {re.sub(r"\D", "", d) for d in digits}
            hit = [p for p in self.parties if p.get("phone") and re.sub(r"\D", "", p["phone"]) in ds]
            if hit:
                return hit[:5]
        full = [p for p in self.parties if len(_norm(p["name"])) >= 3 and f" {_norm(p['name'])} " in nq]
        if full:
            best = max(len(_norm(p["name"])) for p in full)
            return [p for p in full if len(_norm(p["name"])) == best][:5]
        score: Counter = Counter()
        qt = set(_tokens(q))
        for t in qt:
            for p in self.by_tok.get(t, []):
                score[p["id"]] += 1
        if not score:
            return []
        top = max(score.values())
        byid = {p["id"]: p for p in self.parties}
        return [byid[i] for i, s in score.most_common(6) if s == top]


def _stats(orders: list[dict], name_to_id: dict[str, str]) -> dict[str, dict]:
    st: dict[str, dict] = defaultdict(lambda: dict(n=0, total=0.0, paid=0.0, owes=0.0, overdue=0.0, oldest=0, last=None, last_total=0.0, last_no=""))
    today = date.today().isoformat()
    for o in orders:
        if o["order_type"] != "sale_invoice" or o.get("status") == "cancelled":
            continue
        pid = o.get("party_id") or name_to_id.get((o["partner_name"] or "").lower())
        if not pid:
            continue
        s = st[pid]; due = o["grand_total"] - o["amount_paid"]
        if o.get("status") != "opening":
            s["n"] += 1; s["total"] += o["grand_total"]
            d = o["created_at"][:10]
            if s["last"] is None or d >= s["last"]:
                s["last"], s["last_total"], s["last_no"] = d, o["grand_total"], o["order_number"]
        s["paid"] += o["amount_paid"]
        if due > 0.009:
            s["owes"] += due; s["oldest"] = max(s["oldest"], _age(o))
            if o.get("due_date") and o["due_date"][:10] < today:
                s["overdue"] += due
    return st


def _row(p: dict, s: dict | None, cur: str) -> list:
    s = s or {}
    return [p["name"], p.get("phone") or "-", p.get("location") or "-", _MONEY(s.get("owes", 0), cur)]


_CACHE: dict[str, tuple] = {}
_CACHE_LOCK = __import__("threading").Lock()


def _fresh(store: Store, bid: str, slot: str, build):
    """Keep what we computed for this business until something is written (or a few seconds pass), so a busy
    bot does not re-read thousands of invoices for every question."""
    import time
    key = f"{bid}:{slot}"; w = getattr(store, "writes", 0); now = time.time()
    hit = _CACHE.get(key)
    if hit and hit[0] == w and now - hit[1] < (30 if w else 2):
        return hit[2]
    val = build()
    with _CACHE_LOCK:
        if len(_CACHE) > 64:
            _CACHE.clear()
        _CACHE[key] = (w, now, val)
    return val


def answer(store: Store, user: dict, question: str, route: str = "") -> dict:
    bid, role = user["business_id"], user["role"]
    q = (question or "").strip()
    if not q:
        return dict(kind="none")
    low = q.lower()
    biz = store.get("businesses", bid); cur = biz.get("currency") or "PKR"

    # 1. answers the owner taught this coach come first
    t = match_taught(store, bid, q)
    if t:
        return dict(kind="taught", answer=t["answer"], taught_id=t["id"], route=t.get("route") or None)

    # 2. questions about customers
    parties, idx = _fresh(store, bid, "parties", lambda: (lambda ps: (ps, _Index(ps)))([p for p in store.select("parties", {"business_id": bid}) if not p.get("archived")]))
    customers = _fresh(store, bid, "customers", lambda: [p for p in parties if p["party_type"] == "customer"])
    mentions_cust = re.search(r"\b(customers?|clients?|party|parties|buyers?)\b", low)
    found = idx.find(q) if not re.search(r"\b(how many|top|best|biggest|inactive|dormant|without|missing|list)\b", low) or _tokens(q) else []
    # a question made only of generic words ("who owes me") names nobody
    if found and not any(t in _norm(p["name"]) for p in found for t in _tokens(q)) and not re.search(r"\d{6,}", q):
        found = []
    listy = re.search(r"\b(how many|top|best|biggest|largest|inactive|dormant|haven.?t (bought|ordered)|not (bought|ordered)|without|missing|over (the |their )?(credit )?limit|exceed)\b", low)
    if listy and not found and not mentions_cust and re.search(r"\b(top|best|biggest|largest)\b", low) and not re.search(r"\b(how many|inactive|dormant|without|missing|limit|exceed)\b", low):
        listy = None      # "what sold best" is about products, not customers
    if not (found or mentions_cust or listy):
        return dict(kind="none")
    if role not in SALES_ROLES:
        return dict(kind="denied", answer="Customer details are for the owner, finance manager and sales staff. Ask one of them.")
    orders = _fresh(store, bid, "orders", lambda: store.select("orders", {"business_id": bid}))
    st = _fresh(store, bid, "stats", lambda: _stats(orders, {p["name"].lower(): p["id"] for p in customers}))

    if found and not (listy and len(found) > 1):
        if len(found) > 1:
            return dict(kind="customer", answer="I found more than one match. Which one do you mean?", columns=["Name", "Phone", "Location", "Owes"],
                        rows=[_row(p, st.get(p["id"]), cur) for p in found[:6]], suggestions=[f"Tell me about {p['name']}" for p in found[:4]])
        p = found[0]; s = st.get(p["id"], {})
        is_c = p["party_type"] == "customer"
        who = p["name"]
        acts = [dict(label="Open customers", go="sales")] if is_c else [dict(label="Open purchasing", go="purchasing")]
        if re.search(r"\b(phone|mobile|number|contact|call|whatsapp)\b", low) and not re.search(r"\b(owe|balance|pending|invoice|order)\b", low):
            return dict(kind="customer", answer=f"{who}: phone {p.get('phone') or 'not saved'}" + (f", email {p['email']}" if p.get("email") else "") + ".", actions=acts)
        if re.search(r"\b(address|location|city|where|live|located)\b", low):
            return dict(kind="customer", answer=f"{who}: {p.get('address') or p.get('location') or 'no address saved'}.", actions=acts)
        if re.search(r"\b(ntn|strn|tax number)\b", low):
            return dict(kind="customer", answer=f"{who}: NTN {p.get('ntn') or 'not saved'}, STRN {p.get('strn') or 'not saved'}.", actions=acts)
        if re.search(r"\b(credit limit|limit)\b", low):
            lim = p.get("credit_limit") or 0
            over = lim and s.get("owes", 0) > lim
            return dict(kind="customer", answer=f"{who}: credit limit {_MONEY(lim, cur) if lim else 'not set'}, credit days {p.get('credit_days') or 0}. They owe {_MONEY(s.get('owes', 0), cur)}" + (" which is OVER the limit." if over else "."), actions=acts)
        if re.search(r"\b(last|latest|recent)\b.*\b(invoice|order|bill|sale|purchase)\b|\b(invoice|order)s?\b", low) and s.get("last"):
            mine = sorted((o for o in orders if o["order_type"] == "sale_invoice" and (o.get("party_id") == p["id"] or (o["partner_name"] or "").lower() == p["name"].lower()) and o.get("status") != "opening"), key=lambda o: o["created_at"], reverse=True)[:5]
            return dict(kind="customer", answer=f"{who} has {s['n']} invoice(s). Latest ones:", columns=["Invoice", "Date", "Total", "Unpaid"],
                        rows=[[o["order_number"], o["created_at"][:10], _MONEY(o["grand_total"], cur), _MONEY(o["grand_total"] - o["amount_paid"], cur)] for o in mine], actions=acts + [dict(label="All documents", go="orders")])
        if re.search(r"\b(buy|bought|buys|items?|products?|purchase[sd]?|usually|favou?rite)\b", low) and is_c:
            mine = sorted((o for o in orders if o["order_type"] == "sale_invoice" and o.get("status") != "opening" and (o.get("party_id") == p["id"] or (o["partner_name"] or "").lower() == p["name"].lower())), key=lambda o: o["created_at"], reverse=True)[:80]
            tot: dict[str, float] = defaultdict(float); qty: dict[str, float] = defaultdict(float)
            for o in mine:       # the latest 80 invoices are plenty to see what a customer buys
                for it in store.select("order_items", {"order_id": o["id"]}):
                    tot[it["product_name"]] += it["line_total"]; qty[it["product_name"]] += it["quantity"]
            rows = sorted(tot.items(), key=lambda kv: -kv[1])[:6]
            return dict(kind="customer", answer=f"What {who} buys most:" if rows else f"{who} has not bought anything yet.", columns=["Item", "Qty", "Value"],
                        rows=[[n, f"{qty[n]:g}", _MONEY(v, cur)] for n, v in rows], actions=acts)
        # default: the whole picture
        lines = [f"{who} ({'customer' if is_c else 'supplier'})"]
        if p.get("phone"): lines.append(f"Phone: {p['phone']}")
        if p.get("location") or p.get("address"): lines.append(f"Location: {p.get('address') or p.get('location')}")
        if is_c:
            lines.append(f"Invoices: {s.get('n', 0)}, total sales {_MONEY(s.get('total', 0), cur)}")
            lines.append(f"Owes now: {_MONEY(s.get('owes', 0), cur)}" + (f" (overdue {_MONEY(s['overdue'], cur)}, oldest {s['oldest']} days)" if s.get("overdue") else ""))
            if s.get("last"): lines.append(f"Last invoice: {s['last_no']} on {s['last']} for {_MONEY(s['last_total'], cur)}")
            if p.get("credit_limit"): lines.append(f"Credit limit: {_MONEY(p['credit_limit'], cur)}" + (" (exceeded)" if s.get("owes", 0) > p["credit_limit"] else ""))
        return dict(kind="customer", answer="\n".join(lines), actions=acts)

    # lists across all customers
    if re.search(r"\bhow many\b", low):
        return dict(kind="customer", answer=f"You have {len(customers)} customer(s) and {len(parties) - len(customers)} supplier(s) saved.", actions=[dict(label="Open customers", go="sales")])
    if re.search(r"\b(inactive|dormant|haven.?t (bought|ordered)|not (bought|ordered)|stopped)\b", low):
        days = int(m.group(1)) if (m := re.search(r"(\d{2,3})\s*days?", low)) else 60
        cut = (date.today() - timedelta(days=days)).isoformat()
        rows = [(p, st.get(p["id"], {})) for p in customers]
        rows = [(p, s) for p, s in rows if s.get("last") and s["last"] < cut]
        rows.sort(key=lambda x: x[1]["last"])
        return dict(kind="customer", answer=f"{len(rows)} customer(s) have not bought for {days}+ days." if rows else f"Every customer has bought in the last {days} days.",
                    columns=["Customer", "Phone", "Last invoice", "Owes"], rows=[[p["name"], p.get("phone") or "-", s["last"], _MONEY(s["owes"], cur)] for p, s in rows[:10]],
                    actions=[dict(label="Open follow-ups", go="home")])
    if re.search(r"\b(over (the |their )?(credit )?limit|exceed|above (the |their )?(credit )?limit)\b", low):
        rows = [(p, st.get(p["id"], {})) for p in customers if (p.get("credit_limit") or 0) > 0]
        rows = sorted(((p, s) for p, s in rows if s.get("owes", 0) > p["credit_limit"]), key=lambda x: -x[1]["owes"])
        return dict(kind="customer", answer=f"{len(rows)} customer(s) are over their credit limit." if rows else "Nobody is over their credit limit.",
                    columns=["Customer", "Owes", "Limit"], rows=[[p["name"], _MONEY(s["owes"], cur), _MONEY(p["credit_limit"], cur)] for p, s in rows[:10]], actions=[dict(label="Who owes whom", go="reports")])
    if re.search(r"\b(without|missing|no)\b.*\b(phone|mobile|number)\b", low):
        rows = [p for p in customers if not (p.get("phone") or "").strip()]
        return dict(kind="customer", answer=f"{len(rows)} customer(s) have no phone number saved.", columns=["Customer", "Location"], rows=[[p["name"], p.get("location") or "-"] for p in rows[:10]], actions=[dict(label="Open customers", go="sales")])
    if re.search(r"\b(top|best|biggest|largest|most valuable)\b", low):
        top = sorted(((p, st.get(p["id"], {})) for p in customers), key=lambda x: -x[1].get("total", 0))[:8]
        top = [(p, s) for p, s in top if s.get("total")]
        return dict(kind="customer", answer="Your biggest customers by total sales:" if top else "No sales to customers yet.", columns=["Customer", "Sales", "Invoices", "Owes"],
                    rows=[[p["name"], _MONEY(s["total"], cur), s["n"], _MONEY(s["owes"], cur)] for p, s in top], actions=[dict(label="Profit report", go="profit")])
    if mentions_cust and (m := re.search(r"\b(?:in|from|at|of)\s+([a-z][a-z ]{2,30})$", low.strip(" ?."))):
        loc = m.group(1).strip()
        rows = [p for p in customers if loc in (p.get("location") or "").lower() or loc in (p.get("address") or "").lower()]
        if rows:
            return dict(kind="customer", answer=f"{len(rows)} customer(s) in {loc.title()}:", columns=["Customer", "Phone", "Location", "Owes"], rows=[_row(p, st.get(p["id"]), cur) for p in rows[:10]], actions=[dict(label="Open customers", go="sales")])
    return dict(kind="none")


# ------------------------------------------------------------------ learning: what people ask, and what the owner taught
def _key(q: str) -> str:
    return " ".join(sorted(set(_tokens(q))))[:160] or _norm(q)[:160]


def log_question(store: Store, user: dict, question: str, route: str, answered: bool) -> None:
    w = getattr(store, "writes", 0)
    try:
        _log_question(store, user, question, route, answered)
    finally:
        if hasattr(store, "writes"):
            store.writes = w          # keeping a question log is not a change to the business's data, so caches stay valid


def _log_question(store: Store, user: dict, question: str, route: str, answered: bool) -> None:
    bid = user["business_id"]; q = (question or "").strip()[:300]
    if len(q) < 3:
        return
    k = _key(q)
    mine = store.select("coach_questions", {"business_id": bid, "qkey": k})
    if mine:
        r = mine[0]
        store.update("coach_questions", r["id"], dict(count=(r.get("count") or 1) + 1, answered=bool(answered) or bool(r.get("answered")), route=route or r.get("route") or "", last_asked=_now()))
    else:
        store.insert("coach_questions", dict(business_id=bid, user_id=user["id"], question=q, qkey=k, route=(route or "")[:40], answered=bool(answered), count=1, last_asked=_now()))
    # keep the log small: forget the oldest once there are too many distinct questions
    rows = store.select("coach_questions", {"business_id": bid})
    if len(rows) > 600:
        for r in sorted(rows, key=lambda r: r.get("last_asked") or "")[: len(rows) - 500]:
            store.delete("coach_questions", r["id"])


def _now() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def match_taught(store: Store, bid: str, question: str) -> dict | None:
    qt = set(_tokens(question))
    if not qt:
        return None
    best, score = None, 0.0
    for t in store.select("coach_taught", {"business_id": bid}):
        tt = set(_tokens(t["question"]))
        if not tt:
            continue
        s = len(qt & tt) / max(len(tt), 1) * (1 if len(qt & tt) >= min(2, len(tt)) else 0)
        if s > score:
            best, score = t, s
    return best if score >= 0.6 else None


def summary(store: Store, bid: str) -> dict:
    qs = store.select("coach_questions", {"business_id": bid})
    pick = lambda r: dict(id=r["id"], question=r["question"], count=r.get("count") or 1, route=r.get("route") or "", answered=bool(r.get("answered")), last=(r.get("last_asked") or "")[:16])  # noqa: E731
    unanswered = sorted((r for r in qs if not r.get("answered")), key=lambda r: (-(r.get("count") or 1), r.get("last_asked") or ""))[:20]
    top = sorted(qs, key=lambda r: -(r.get("count") or 1))[:8]
    taught = sorted(store.select("coach_taught", {"business_id": bid}), key=lambda r: r.get("created_at") or "", reverse=True)
    return dict(unanswered=[pick(r) for r in unanswered], top=[pick(r) for r in top], total=sum((r.get("count") or 1) for r in qs),
                taught=[dict(id=t["id"], question=t["question"], answer=t["answer"], route=t.get("route") or "") for t in taught[:100]])


def teach(store: Store, user: dict, question: str, ans: str, route: str = "", from_id: str = "") -> dict:
    bid = user["business_id"]
    question, ans = (question or "").strip(), (ans or "").strip()
    if len(question) < 3 or len(ans) < 3:
        raise services.BusinessError("Write both the question and the answer.")
    if len(store.select("coach_taught", {"business_id": bid})) >= 200:
        raise services.BusinessError("The coach already holds 200 taught answers. Remove some first.")
    row = store.insert("coach_taught", dict(business_id=bid, question=question[:300], answer=ans[:1500], route=(route or "")[:40], created_by=user["id"]))
    if from_id:
        r = store.get("coach_questions", from_id)
        if r and r["business_id"] == bid:
            store.update("coach_questions", from_id, dict(answered=True))
    services.trail(store, user, "teach", "coach", row["id"], question[:80])
    return row
