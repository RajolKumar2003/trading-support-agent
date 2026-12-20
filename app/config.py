"""Settings loaded from environment variables (or a .env file in the project root)."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv() -> None:
    """Tiny .env loader so we don't need an extra dependency."""
    env_file = ROOT / ".env"
    if not env_file.exists():
        return
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip())


_load_dotenv()

LLM_BASE_URL = os.getenv("LLM_BASE_URL", "https://api.groq.com/openai/v1").rstrip("/")
LLM_MODEL = os.getenv("LLM_MODEL", "llama-3.3-70b-versatile")
LLM_API_KEY = os.getenv("LLM_API_KEY", "")
DB_PATH = os.getenv("DB_PATH", str(ROOT / "data" / "support.db"))
LIVE_MARKET_FEED = os.getenv("LIVE_MARKET_FEED", "1") == "1"

KNOWLEDGE_DIR = ROOT / "app" / "knowledge"

# Agent behaviour
MAX_AGENT_STEPS = 5            # max LLM <-> tool round trips per user message
HISTORY_TURNS = 8              # how many previous messages the agent sees
RETRIEVAL_MIN_SCORE = 0.12     # below this, a help-doc match is treated as "not found"


def llm_enabled() -> bool:
    return bool(LLM_API_KEY)
