"""Agent boundaries. Every agent and audit bot works inside this policy.

HARD LIMITS (built into the code, no setting can lift them). Agents can NEVER:
  - delete or edit orders, payments, products, prices, stock or expenses
  - move money or record payments
  - send emails or messages (they only DRAFT text for a human to send)
  - create or change users, PINs, passwords, or this policy
  - read PINs/passwords, or send contact details / CNIC / NTN to an AI model

SETTINGS a Co-CEO controls (CEO Vault > Agent boundaries):
  - agents_enabled      kill switch: pauses every bot and worker
  - llm_mode            off | local_only (default, e.g. Ollama on this PC) | allow_cloud
  - redact_names        replace business/party names with tokens before text reaches a cloud model
  - auto_freeze_orders  default OFF. When ON, bots may freeze (reversibly) an order behind a CRITICAL finding
  - max_llm_calls_per_day   spending cap
"""
from __future__ import annotations

from datetime import datetime, timezone

from .store import Store

# The complete list of things an agent is ever allowed to do.
ALLOWED_AGENT_ACTIONS = {
    "write_alert",       # add a finding to ai_agent_logs
    "draft_rfq",         # write (not send) an RFQ email draft
    "write_digest",      # write the daily executive digest
    "explain_finding",   # explain an alert on request
    "flag_expense",      # mark a utility bill as flagged
    "freeze_order",      # reversible; only when the CEO enabled auto_freeze_orders
}

HARD_LIMITS = [
    "Cannot delete or edit orders, payments, products, prices, stock or expenses",
    "Cannot move money or record payments",
    "Cannot send emails or messages: drafts only, a human sends",
    "Cannot create or change users, PINs, passwords or these settings",
    "Never sends phone numbers, emails, CNIC or NTN to an AI model",
    "Every agent action is written to the activity log",
]

LLM_MODES = ("off", "local_only", "allow_cloud")


class PolicyViolation(Exception):
    """An agent tried something outside its boundaries."""


def get_policy(store: Store, bid: str) -> dict:
    rows = store.select("agent_policies", {"business_id": bid}, limit=1)
    return rows[0] if rows else store.insert("agent_policies", dict(business_id=bid))


def is_local_model(model: str, base_url: str = "") -> bool:
    return model.startswith("ollama/") or "localhost" in base_url or "127.0.0.1" in base_url


def llm_status(store: Store, bid: str, policy: dict, model: str, base_url: str = "") -> tuple[bool, str]:
    """Is an LLM call allowed right now? Returns (allowed, reason)."""
    if not policy["agents_enabled"]:
        return False, "Agents are paused."
    if not model:
        return False, "No AI model configured (rules-only mode)."
    if policy["llm_mode"] == "off":
        return False, "AI models are switched off in Agent boundaries."
    if policy["llm_mode"] == "local_only" and not is_local_model(model, base_url):
        return False, "Cloud AI models are blocked (local-only mode). A Co-CEO can allow them."
    if llm_calls_today(store, bid) >= policy["max_llm_calls_per_day"]:
        return False, "Daily AI call limit reached."
    return True, "ok"


def llm_calls_today(store: Store, bid: str) -> int:
    today = datetime.now(timezone.utc).date().isoformat()
    return sum(1 for r in store.select("audit_trail", {"business_id": bid, "action": "agent:llm_call"})
               if r["created_at"][:10] == today)


def guard(policy: dict, action: str) -> None:
    """Call before every agent side effect. Raises PolicyViolation if not allowed."""
    if not policy["agents_enabled"]:
        raise PolicyViolation("Agents are paused by a Co-CEO.")
    if action not in ALLOWED_AGENT_ACTIONS:
        raise PolicyViolation(f"'{action}' is not something agents may do.")
    if action == "freeze_order" and not policy["auto_freeze_orders"]:
        raise PolicyViolation("Auto-freeze is switched off: agents may only recommend.")


def log_action(store: Store, bid: str, agent: str, action: str, detail: str = "") -> None:
    store.insert("audit_trail", dict(business_id=bid, user_id=None, action=f"agent:{action}",
                                     entity="agent", entity_id=agent, detail=detail[:500]))
