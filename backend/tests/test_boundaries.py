"""Agent boundaries: what agents may and may not do."""
import pytest

from app import agents, config, policy
from tests.test_api import H, client, onboard, unlock  # noqa: F401  (fixtures/helpers)


def vault(client, token):
    return H(token, unlock(client, token).json()["vault_token"])


def order_status(client, token, order_id):
    return client.get(f"/api/orders/{order_id}", headers=H(token)).json()["status"]


def test_default_policy_is_recommend_only(client):
    token = onboard(client, "demo")["token"]
    vh = vault(client, token)
    p = client.get("/api/agent-policy", headers=vh).json()
    assert p["policy"]["agents_enabled"] is True
    assert p["policy"]["auto_freeze_orders"] is False
    assert p["policy"]["llm_mode"] == "local_only"
    assert p["policy"]["redact_names"] is True
    assert "Cannot move money or record payments" in p["hard_limits"]
    out = client.post("/api/crew/run-audits", headers=H(token)).json()
    assert out["total_new"] >= 1
    alerts = client.get("/api/alerts", headers=vh).json()
    below = next(a for a in alerts if a["title"].startswith("Sold below cost"))
    assert order_status(client, token, below["related_order_id"]) == "confirmed"   # nothing was frozen


def test_internal_review_never_freezes_orders(client):
    """Since 3.7 the internal review only writes findings, even when auto-freeze is switched on."""
    token = onboard(client, "demo")["token"]
    vh = vault(client, token)
    client.put("/api/agent-policy", headers=vh, json=dict(auto_freeze_orders=True))
    client.post("/api/crew/run-audits", headers=H(token))
    alerts = client.get("/api/alerts", headers=vh).json()
    below = next(a for a in alerts if a["title"].startswith("Sold below cost"))
    assert order_status(client, token, below["related_order_id"]) == "confirmed"
    assert not any(r["action"] == "agent:freeze_order" for r in client.get("/api/agent-activity", headers=vh).json())


def test_kill_switch_pauses_every_agent(client):
    token = onboard(client, "demo")["token"]
    vh = vault(client, token)
    client.post("/api/crew/run-audits", headers=H(token))
    alert = client.get("/api/alerts", headers=vh).json()[0]
    client.put("/api/agent-policy", headers=vh, json=dict(agents_enabled=False))
    r = client.post("/api/crew/run-operations", headers=H(token))
    assert r.status_code == 409 and "paused" in r.json()["detail"]
    r = client.post(f"/api/alerts/{alert['id']}/explain", headers=vh)
    assert r.status_code == 409 and "paused" in r.json()["detail"]
    assert client.post("/api/alerts/does-not-exist/explain", headers=vh).status_code == 404
    # the internal review is not an agent: it keeps running while agents are paused
    assert client.post("/api/crew/run-audits", headers=H(token)).status_code == 200
    client.put("/api/agent-policy", headers=vh, json=dict(agents_enabled=True))


def test_only_unlocked_ceo_can_change_boundaries(client):
    data = onboard(client, "demo")
    token = data["token"]
    assert client.put("/api/agent-policy", headers=H(token), json=dict(auto_freeze_orders=True)).status_code == 423
    staff = next(u for u in data["demo"]["demo_users"] if u["role"] == "finance_manager")
    st = client.post("/api/auth/login", json=dict(email=staff["email"], password="demo1234")).json()["token"]
    assert client.put("/api/agent-policy", headers=H(st), json=dict(auto_freeze_orders=True)).status_code == 403
    vh = vault(client, token)
    client.put("/api/agent-policy", headers=vh, json=dict(max_llm_calls_per_day=7))
    log = client.get("/api/agent-activity", headers=vh).json()
    assert any(r["action"] == "policy_change" and "max_llm_calls_per_day" in r["detail"] for r in log)
    assert client.put("/api/agent-policy", headers=vh, json=dict(llm_mode="skynet")).status_code == 422


def test_guard_rejects_everything_outside_the_whitelist():
    pol = dict(agents_enabled=True, auto_freeze_orders=False)
    for ok in ("write_alert", "draft_rfq", "write_digest", "explain_finding", "flag_expense"):
        policy.guard(pol, ok)
    for bad in ("send_email", "delete_order", "record_payment", "edit_stock", "change_price", "change_policy"):
        with pytest.raises(policy.PolicyViolation):
            policy.guard(pol, bad)
    with pytest.raises(policy.PolicyViolation):
        policy.guard(pol, "freeze_order")                       # off by default
    policy.guard({**pol, "auto_freeze_orders": True}, "freeze_order")
    with pytest.raises(policy.PolicyViolation):
        policy.guard({**pol, "agents_enabled": False}, "write_alert")


class FakeCrew:
    """Stands in for CrewAI: records every prompt and echoes it back."""
    def __init__(self):
        self.tasks = []

    def __call__(self, role, goal, backstory, task, expected):
        self.tasks.append(backstory + " | " + task)
        return "DRAFT: " + task


def test_cloud_model_blocked_in_local_only_mode(client, monkeypatch):
    fake = FakeCrew()
    monkeypatch.setattr(agents, "_run_crew", fake)
    monkeypatch.setattr(config, "CREW_LLM_MODEL", "anthropic/claude-sonnet-4-5")
    token = onboard(client, "demo")["token"]
    out = client.post("/api/crew/run-operations", headers=H(token)).json()
    assert fake.tasks == []                                     # nothing left the machine
    assert out["digest"]["llm_used"] is False and "local-only" in out["llm_note"]
    assert "Request for Quotation" in out["procurement"]["items"][0]["rfqs"][0]["email"]   # template used


def test_cloud_model_gets_redacted_prompts_when_allowed(client, monkeypatch):
    fake = FakeCrew()
    monkeypatch.setattr(agents, "_run_crew", fake)
    monkeypatch.setattr(config, "CREW_LLM_MODEL", "anthropic/claude-sonnet-4-5")
    token = onboard(client, "demo")["token"]
    vh = vault(client, token)
    client.put("/api/agent-policy", headers=vh, json=dict(llm_mode="allow_cloud"))
    out = client.post("/api/crew/run-operations", headers=H(token)).json()
    assert fake.tasks, "cloud model should have been used"
    sent = " ".join(fake.tasks)
    for secret in ("Demo Textiles", "Karachi Dyes Co", "Gulshan Colors", "Al-Noor"):
        assert secret not in sent                               # names never reached the model
    assert "[ENTITY_" in sent
    email = out["procurement"]["items"][0]["rfqs"][0]["email"]
    assert "[ENTITY_" not in email and ("Karachi Dyes Co" in email or "Gulshan Colors" in email)  # restored for the human
    # no contact details in prompts either
    assert "@" not in sent and "demo.local" not in sent


def test_local_model_allowed_without_redaction_and_budget_is_enforced(client, monkeypatch):
    fake = FakeCrew()
    monkeypatch.setattr(agents, "_run_crew", fake)
    monkeypatch.setattr(config, "CREW_LLM_MODEL", "ollama/llama3.1")
    token = onboard(client, "demo")["token"]
    vh = vault(client, token)
    client.put("/api/agent-policy", headers=vh, json=dict(max_llm_calls_per_day=2))
    out = client.post("/api/crew/run-operations", headers=H(token)).json()
    assert out["llm_calls"] == 2 and len(fake.tasks) == 2        # stopped at the daily cap
    assert "Demo Textiles" in " ".join(fake.tasks)               # local model: no redaction needed
    assert "limit" in out["llm_note"].lower()
    p = client.get("/api/agent-policy", headers=vh).json()
    assert p["llm"]["calls_today"] == 2 and p["llm"]["allowed_now"] is False
    client.put("/api/agent-policy", headers=vh, json=dict(llm_mode="off", max_llm_calls_per_day=50))
    assert client.get("/api/agent-policy", headers=vh).json()["llm"]["allowed_now"] is False


def test_agent_actions_are_logged(client):
    token = onboard(client, "demo")["token"]
    vh = vault(client, token)
    client.post("/api/crew/run-audits", headers=H(token))
    client.post("/api/crew/run-operations", headers=H(token))
    actions = {r["action"] for r in client.get("/api/agent-activity", headers=vh).json()}
    assert {"agent:write_alert", "agent:write_digest"} <= actions
