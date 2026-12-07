"""CrewAI digital workers.

Design rule: numbers and decisions come from plain code (accurate, free,
testable). CrewAI + an LLM is used for language work - RFQ emails, the
executive digest wording and plain-English explanations. If no LLM is
configured, or CrewAI/the model fails, every worker falls back to a template
so the app never breaks.

Online : CREW_LLM_MODEL=anthropic/claude-sonnet-4-5  (+ ANTHROPIC_API_KEY)
Offline: CREW_LLM_MODEL=ollama/llama3.1              (Ollama running locally)
"""
from __future__ import annotations

import logging
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

from . import config, policy
from .store import Store

log = logging.getLogger("agents")


# ------------------------------------------------------------------ LLM helper
def llm_enabled() -> bool:
    return bool(config.CREW_LLM_MODEL)


def _base_url() -> str:
    if config.CREW_LLM_BASE_URL:
        return config.CREW_LLM_BASE_URL
    return "http://localhost:11434" if config.CREW_LLM_MODEL.startswith("ollama/") else ""


def _run_crew(role: str, goal: str, backstory: str, task: str, expected: str) -> str | None:
    """The only place CrewAI is called. Returns None on any problem. (Tests replace this function.)"""
    try:
        from crewai import LLM, Agent, Crew, Task

        kwargs = {"model": config.CREW_LLM_MODEL, "temperature": 0.2}
        if _base_url():
            kwargs["base_url"] = _base_url()
        agent = Agent(role=role, goal=goal, backstory=backstory, llm=LLM(**kwargs),
                      allow_delegation=False, verbose=False)
        crew = Crew(agents=[agent], tasks=[Task(description=task, expected_output=expected, agent=agent)],
                    verbose=False)
        return str(crew.kickoff()).strip() or None
    except Exception as exc:  # noqa: BLE001 - never let an LLM problem break the app
        log.warning("CrewAI call failed, using template instead: %s", exc)
        return None


class AgentContext:
    """Everything an agent run needs: the store, the business and its boundaries."""

    def __init__(self, store: Store, bid: str):
        self.store, self.bid = store, bid
        self.policy = policy.get_policy(store, bid)
        if not self.policy["agents_enabled"]:
            raise policy.PolicyViolation("Agents are paused by a Co-CEO.")
        biz = store.get("businesses", bid)
        self.business = biz
        names = [biz["business_name"]] + [p["name"] for p in store.select("parties", {"business_id": bid})]
        self.names = sorted({n for n in names if n and len(n) > 2}, key=len, reverse=True)
        self.llm_calls = 0
        self.llm_note = ""


def crew_text(ctx: AgentContext, role: str, goal: str, backstory: str, task: str, expected: str) -> str | None:
    """One boundary-checked LLM call. None means 'use the template instead'."""
    allowed, reason = policy.llm_status(ctx.store, ctx.bid, ctx.policy, config.CREW_LLM_MODEL, _base_url())
    if not allowed:
        ctx.llm_note = reason
        return None
    redact = ctx.policy["redact_names"] and not policy.is_local_model(config.CREW_LLM_MODEL, _base_url())
    tokens = {n: f"[ENTITY_{i + 1}]" for i, n in enumerate(ctx.names)} if redact else {}

    def mask(text: str) -> str:
        for real, tok in tokens.items():
            text = text.replace(real, tok)
        return text

    out = _run_crew(role, goal, mask(backstory), mask(task), expected)
    policy.log_action(ctx.store, ctx.bid, role, "llm_call",
                      f"model={config.CREW_LLM_MODEL} redacted={bool(tokens)} ok={out is not None}")
    ctx.llm_calls += 1
    if out is None:
        return None
    for real, tok in tokens.items():
        out = out.replace(tok, real)
    return out


# ------------------------------------------------------ procurement & bidding worker
def _suppliers_for(store: Store, bid: str, product: dict, orders: list[dict], items: list[dict]) -> list[dict]:
    """Suppliers who sold or quoted this product before. Only if there are none, a few others by area."""
    order_by_id = {o["id"]: o for o in orders}
    relevant = {order_by_id[i["order_id"]]["partner_name"] for i in items
                if i["product_id"] == product["id"]
                and order_by_id.get(i["order_id"], {}).get("order_type") in ("purchase_order", "rfq_quote")}
    suppliers = store.select("parties", {"business_id": bid, "party_type": "supplier"})
    picked = [s for s in suppliers if s["name"] in relevant]
    if not picked:
        picked = sorted(suppliers, key=lambda s: (s.get("location") or "zzz", s["name"]))[:3]
    return sorted(picked, key=lambda s: (s.get("location") or "zzz", s["name"]))[:5]


def _quote_comparison(product: dict, orders: list[dict], items: list[dict]) -> dict | None:
    """Compare supplier quotes (rfq_quote orders) with the last purchase rate."""
    by_id = {o["id"]: o for o in orders}
    quotes = []
    for i in items:
        o = by_id.get(i["order_id"])
        if o and o["order_type"] == "rfq_quote" and i["product_id"] == product["id"]:
            if not product["last_order_date"] or o["created_at"] >= product["last_order_date"]:
                quotes.append((o["partner_name"], i["unit_price"]))
    if not quotes:
        return None
    best = min(quotes, key=lambda q: q[1])
    last = product["last_order_rate"]
    return dict(quotes=quotes, best_supplier=best[0], best_rate=best[1], last_rate=last,
                change_pct=round((best[1] - last) / last * 100, 1) if last else None)


def _rfq_template(business: dict, product: dict, supplier: dict, qty: float) -> str:
    last = f" Our last rate was {product['last_order_rate']:g}." if product["last_order_rate"] else ""
    return (f"Subject: Request for Quotation - {product['name']}\n\n"
            f"Dear {supplier['name']},\n\n"
            f"{business['business_name']} would like a quotation for {qty:g} {product['unit']} of "
            f"{product['name']}{' (' + product['brand_company'] + ')' if product['brand_company'] else ''}.{last} "
            f"Please send your best rate, quality grade, delivery time and payment terms.\n\n"
            f"Kind regards,\n{business['business_name']} Procurement")


def procurement_worker(ctx: AgentContext) -> dict:
    store, bid, business = ctx.store, ctx.bid, ctx.business
    orders = store.select("orders", {"business_id": bid})
    items = store.select("order_items", {"business_id": bid})
    today = date.today().isoformat()
    results, used_llm = [], False
    for p in store.select("products", {"business_id": bid}):
        if p["current_stock"] > p["moq_threshold"]:
            continue
        qty = max(p["moq_threshold"] * 2 - p["current_stock"], p["last_order_qty"] or 0, 1)
        suppliers = _suppliers_for(store, bid, p, orders, items)
        rfqs = []
        for s in suppliers:
            policy.guard(ctx.policy, "draft_rfq")
            text = crew_text(
                ctx, "Procurement Officer", "Write short, polite, professional RFQ emails that get fast replies",
                f"You work for {business['business_name']}, a {business['business_role']}. Plain English only.",
                f"Write an RFQ email to {s['name']} ({s.get('location') or 'area unknown'}) asking for {qty:g} "
                f"{p['unit']} of {p['name']}. Our last purchase rate was {p['last_order_rate']}. "
                f"Ask for rate, quality grade, delivery time and payment terms. Max 120 words.",
                "A complete email with a subject line.")
            used_llm = used_llm or text is not None
            rfqs.append(dict(supplier=s["name"], location=s.get("location"),
                             email=text or _rfq_template(business, p, s, qty)))
        comparison = _quote_comparison(p, orders, items)
        if comparison:
            reco = (f"Best quote: {comparison['best_supplier']} at {comparison['best_rate']:g}"
                    + (f" ({comparison['change_pct']:+.1f}% vs last rate {comparison['last_rate']:g})."
                       if comparison["last_rate"] else "."))
        else:
            reco = "No quotes received yet. Send the RFQs below, then record each reply as an RFQ/Quote."
        body = f"{p['name']} is at {p['current_stock']:g} {p['unit']} (minimum {p['moq_threshold']:g}). " \
               f"Suggested order: {qty:g} {p['unit']}.\n{reco}\n\n" + \
               "\n\n----\n\n".join(f"To: {r['supplier']}" + (f" ({r['location']})" if r['location'] else "") +
                                   f"\n{r['email']}" for r in rfqs)
        log_row = store.select("ai_agent_logs", {"business_id": bid, "dedupe_key": f"rfq:{p['id']}:{today}"})
        if not log_row:
            policy.guard(ctx.policy, "write_alert")
            policy.log_action(store, bid, "Procurement_Agent", "write_alert", f"Reorder {p['name']}")
            store.insert("ai_agent_logs", dict(
                business_id=bid, agent_name="Procurement_Agent", department="Procurement",
                severity="warning" if p["current_stock"] > 0 else "critical",
                title=f"Reorder needed: {p['name']}", action_taken_or_finding=body, dedupe_key=f"rfq:{p['id']}:{today}"))
        results.append(dict(product=p["name"], stock=p["current_stock"], suggested_qty=qty,
                            recommendation=reco, rfqs=rfqs))
    return dict(low_stock_products=len(results), items=results, llm_used=used_llm)


# ---------------------------------------------------------- executive summary worker
def digest_data(store: Store, bid: str) -> dict:
    today = date.today().isoformat()
    week_ago = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()
    orders = store.select("orders", {"business_id": bid})
    products = {p["id"]: p for p in store.select("products", {"business_id": bid})}
    spend = sum(o["grand_total"] for o in orders if o["order_type"] == "purchase_order" and o["created_at"][:10] == today)
    sales = sum(o["grand_total"] for o in orders if o["order_type"] == "sale_invoice" and o["created_at"][:10] == today)
    used: dict[str, float] = defaultdict(float)
    for m in store.select("stock_movements", {"business_id": bid}):
        p = products.get(m["product_id"])
        if p and p["product_type"] == "raw_material" and m["quantity"] < 0 and m["created_at"] >= week_ago:
            used[p["name"]] += -m["quantity"]
    top = sorted(used.items(), key=lambda kv: -kv[1])[:3]
    low = [p["name"] for p in products.values() if p["current_stock"] <= p["moq_threshold"]]
    open_alerts = [l for l in store.select("ai_agent_logs", {"business_id": bid, "status": "open"})
                   if l["agent_name"] != "Executive_Summary_Bot"]
    return dict(date=today, procurement_spend_today=round(spend, 2), sales_today=round(sales, 2),
                top_consumed_raw_materials_7d=[dict(name=n, quantity=round(q, 2)) for n, q in top],
                stock_value=round(sum(p["current_stock"] * p["cost_price"] for p in products.values()), 2),
                products_total=len(products), low_stock=low, open_alerts=len(open_alerts),
                critical_alerts=sum(1 for l in open_alerts if l["severity"] == "critical"))


def executive_digest_worker(ctx: AgentContext) -> dict:
    store, bid, business = ctx.store, ctx.bid, ctx.business
    policy.guard(ctx.policy, "write_digest")
    d = digest_data(store, bid)
    top_txt = ", ".join("{} {:g}".format(x["name"], x["quantity"]) for x in d["top_consumed_raw_materials_7d"]) or "none"
    top_txt_paren = ", ".join("{} ({:g})".format(x["name"], x["quantity"]) for x in d["top_consumed_raw_materials_7d"]) or "no usage recorded"
    low_txt = ", ".join(d["low_stock"]) or "none"
    facts = (f"Date {d['date']}. Sales today {d['sales_today']:,.2f}. Procurement spend today {d['procurement_spend_today']:,.2f}. "
             f"Top raw materials used (7 days): {top_txt}. "
             f"Low stock: {low_txt}. Stock value {d['stock_value']:,.2f}. "
             f"Open alerts {d['open_alerts']} ({d['critical_alerts']} critical).")
    text = crew_text(
        ctx, "Executive Assistant to the CEO", "Give the CEO a clear 5-line daily briefing",
        "You are precise, never invent numbers, and write plain English.",
        f"Write the daily executive briefing for {business['business_name']} using ONLY these facts: {facts}",
        "Five short lines: results, spending, materials, risks, one recommended action.")
    narrative = text or (
        f"Daily briefing for {business['business_name']} - {d['date']}\n"
        f"1. Sales today: {d['sales_today']:,.2f}.\n2. Procurement spend today: {d['procurement_spend_today']:,.2f}.\n"
        f"3. Most used raw materials (7 days): {top_txt_paren}.\n"
        f"4. Stock: {d['products_total']} products worth {d['stock_value']:,.2f}; "
        f"{len(d['low_stock'])} at or below minimum ({low_txt}).\n"
        f"5. Open alerts: {d['open_alerts']} ({d['critical_alerts']} critical) - review them in the CEO Vault.")
    policy.log_action(store, bid, "Executive_Summary_Bot", "write_digest", d["date"])
    key = f"digest:{d['date']}"
    existing = store.select("ai_agent_logs", {"business_id": bid, "dedupe_key": key})
    if existing:
        store.update("ai_agent_logs", existing[0]["id"], {"action_taken_or_finding": narrative})
    else:
        store.insert("ai_agent_logs", dict(
            business_id=bid, agent_name="Executive_Summary_Bot", department="Executive", severity="info",
            title=f"Daily executive digest {d['date']}", action_taken_or_finding=narrative, dedupe_key=key))
    return dict(data=d, narrative=narrative, llm_used=text is not None, llm_note=ctx.llm_note)


def run_operations(store: Store, bid: str) -> dict:
    ctx = AgentContext(store, bid)  # raises PolicyViolation if agents are paused
    return dict(procurement=procurement_worker(ctx), digest=executive_digest_worker(ctx),
                llm_calls=ctx.llm_calls, llm_note=ctx.llm_note)


def explain_finding(store: Store, bid: str, log_id: str) -> dict:
    """On-demand plain-English explanation + next steps for one alert."""
    row = store.get("ai_agent_logs", log_id)
    if not row or row["business_id"] != bid:
        return dict(explanation="Alert not found.", llm_used=False)
    ctx = AgentContext(store, bid)
    policy.guard(ctx.policy, "explain_finding")
    text = crew_text(
        ctx, "Internal Auditor", "Explain audit findings to a busy business owner in simple English",
        "You never invent facts and always finish with exactly three concrete next steps.",
        f"Explain this audit finding and give three next steps.\nTitle: {row['title']}\nDetail: {row['action_taken_or_finding']}",
        "Two short sentences of explanation followed by three numbered next steps.")
    return dict(explanation=text or f"{row['action_taken_or_finding']}\n\nNext steps: 1) Verify the source document. "
                                     "2) Ask the responsible person for an explanation. 3) Resolve the alert once checked.",
                llm_used=text is not None, llm_note=ctx.llm_note)
