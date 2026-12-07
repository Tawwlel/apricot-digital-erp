"""Central settings. Everything is read from environment variables (or a .env file)."""
import os
import secrets

try:  # optional dependency, .env support
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # pragma: no cover
    pass


def _f(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


# --- Storage ---------------------------------------------------------------
# If both Supabase variables are set the app uses Supabase, otherwise a local
# SQLite file (zero setup, ideal for today's testing).
SUPABASE_URL = os.environ.get("SUPABASE_URL", "").strip()
SUPABASE_SERVICE_KEY = os.environ.get("SUPABASE_SERVICE_KEY", "").strip()
SQLITE_PATH = os.environ.get("SQLITE_PATH", "supplychain.db")

# --- Security --------------------------------------------------------------
# The launcher writes a random secret per install; without one, each run gets a fresh random secret.
JWT_SECRET = os.environ.get("JWT_SECRET", "").strip() or secrets.token_urlsafe(48)
ACCESS_TOKEN_HOURS = _f("ACCESS_TOKEN_HOURS", 12)
VAULT_TOKEN_MINUTES = _f("VAULT_TOKEN_MINUTES", 15)
CORS_ORIGINS = [o.strip() for o in os.environ.get("CORS_ORIGINS", "*").split(",") if o.strip()]

# --- Agents / LLM ----------------------------------------------------------
# Online example : CREW_LLM_MODEL=anthropic/claude-sonnet-4-5 + ANTHROPIC_API_KEY
# Offline example: CREW_LLM_MODEL=ollama/llama3.1  (Ollama must be running)
# Leave empty to run agents in rule-only mode (still fully functional).
CREW_LLM_MODEL = os.environ.get("CREW_LLM_MODEL", "").strip()
CREW_LLM_BASE_URL = os.environ.get("CREW_LLM_BASE_URL", "").strip()

# --- Audit thresholds (from the product spec) --------------------------------
PROCUREMENT_PRICE_SPIKE_PCT = _f("PROCUREMENT_PRICE_SPIKE_PCT", 10)
LOGISTICS_SPIKE_PCT = _f("LOGISTICS_SPIKE_PCT", 15)
UTILITY_SPIKE_PCT = _f("UTILITY_SPIKE_PCT", 20)
WASTAGE_LIMIT_PCT = _f("WASTAGE_LIMIT_PCT", 5)
ERROR_WARN_COUNT = int(_f("ERROR_WARN_COUNT", 5))
ERROR_CRITICAL_COUNT = int(_f("ERROR_CRITICAL_COUNT", 20))
