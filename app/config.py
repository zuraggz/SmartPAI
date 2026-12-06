"""Settings, read from environment variables (and an optional .env file).

Defaults are safe: TBC_MODE=mock, so nothing ever talks to a real bank.
"""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv() -> None:
    env_file = ROOT / ".env"
    if not env_file.exists():
        return
    values: dict[str, str] = {}
    for raw in env_file.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.split(" #", 1)[0].strip().strip('"').strip("'")
        key = key.strip()
        # A later line in .env wins over an earlier one, but an empty line never
        # wipes out a value given earlier (e.g. a blank copied from .env.example).
        if value or key not in values:
            values[key] = value
    for key, value in values.items():
        os.environ.setdefault(key, value)   # real environment variables still win


_load_dotenv()


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


# --- payment modes (CLAUDE.md 10.2 / 10.4) ---------------------------------
TBC_MODE = env("TBC_MODE", "mock").lower() or "mock"          # mock | sandbox | production
USER_PAYMENT_MODE = env("USER_PAYMENT_MODE", "wallet").lower() or "wallet"  # wallet | card
if TBC_MODE not in {"mock", "sandbox", "production"}:
    raise SystemExit(f"TBC_MODE must be mock, sandbox or production, not {TBC_MODE!r}")
if USER_PAYMENT_MODE not in {"wallet", "card"}:
    raise SystemExit(f"USER_PAYMENT_MODE must be wallet or card, not {USER_PAYMENT_MODE!r}")

TBC_API_KEY = env("TBC_API_KEY")
TBC_ECOM_CLIENT_ID = env("TBC_ECOM_CLIENT_ID")
TBC_ECOM_CLIENT_SECRET = env("TBC_ECOM_CLIENT_SECRET")
TBC_BIS_CLIENT_ID = env("TBC_BIS_CLIENT_ID")
TBC_BIS_CLIENT_SECRET = env("TBC_BIS_CLIENT_SECRET")
TBC_BIS_DEBIT_ACCOUNT = env("TBC_BIS_DEBIT_ACCOUNT", "GE29TB7777777777777777")
# Real-web items get a simulated checkout (no real order). In mock/sandbox mode the app still pays a
# stand-in for that shop with a TBC BIS transfer, so a demo shows a real bank API call after Buy.
# The BIS sandbox only accepts its own test accounts, hence TBC's second sandbox account by default.
# Never used in production: that would send real company money to the stand-in account.
SIM_SHOP_PAYOUT = env("SIM_SHOP_PAYOUT", "bis").lower()            # bis | off
SIM_SHOP_PAYOUT_IBAN = env("SIM_SHOP_PAYOUT_IBAN", "GE29TB9999999999999999")
SHOP_CARD_VAULT_REF = env("SHOP_CARD_VAULT_REF", "mock-vault/company-card")

HOST = env("HOST", "127.0.0.1")
PORT = int(env("PORT", "8000"))
PUBLIC_BASE_URL = env("PUBLIC_BASE_URL", f"http://{HOST}:{PORT}")
DB_PATH = Path(env("DB_PATH", str(ROOT / "data" / "demo.sqlite3")))

# --- AI (optional). Without credentials the built-in parser is used. -------
AI_ENABLED = env("AI_ENABLED", "auto").lower()   # auto | on | off
# Low-cost setup: Sonnet searches the web, Haiku does the cheap structured work.
CLAUDE_MODEL_SUPERVISOR = env("CLAUDE_MODEL_SUPERVISOR", "claude-haiku-5-5")  # reads the user's request
CLAUDE_MODEL_SEARCH = env("CLAUDE_MODEL_SEARCH", "claude-sonnet-5-5")          # web search + page reading
CLAUDE_MODEL_EXTRACT = env("CLAUDE_MODEL_EXTRACT", "claude-haiku-5-5")         # research notes -> JSON
CLAUDE_MODEL_COMPARER = env("CLAUDE_MODEL_COMPARER", "claude-haiku-5-5")       # pros, cons, comparisons
CLAUDE_BUDGET_USD = float(env("CLAUDE_BUDGET_USD", "2.00"))   # hard cap on estimated Claude spend

# --- where Search looks: demo (fake shops, free) | live (real web, uses Claude credit)
SEARCH_MODE = env("SEARCH_MODE", "demo").lower() or "demo"
if SEARCH_MODE not in {"demo", "live"}:
    raise SystemExit(f"SEARCH_MODE must be demo or live, not {SEARCH_MODE!r}")
SEARCH_MAX_WEB_SEARCHES = int(env("SEARCH_MAX_WEB_SEARCHES", "5"))   # per live search
SEARCH_MAX_FETCHES = int(env("SEARCH_MAX_FETCHES", "4"))             # pages read per live search
LIVE_WATCH_INTERVAL_SECONDS = int(env("LIVE_WATCH_INTERVAL_SECONDS", "86400"))   # once a day
LIVE_MAX_SEARCHES_PER_REQUEST = int(env("LIVE_MAX_SEARCHES_PER_REQUEST", "3"))

# --- shopping rules (CLAUDE.md section 14) ---------------------------------
MIN_CANDIDATES = 3
MAX_CANDIDATES = 10
TOP_N = 3
PRICE_MARGIN_PERCENT = 10          # price_cap = budget * 1.10
DEFAULT_CURRENCY = "GEL"
USD_TO_GEL_DEMO_RATE = float(env("USD_TO_GEL_DEMO_RATE", "2.70"))  # demo only
# how often an unmatched search is checked again: once a day (CLAUDE.md section 14). The demo
# panel's "+1 დღე" button shows what the next check would find without waiting.
WATCH_INTERVAL_SECONDS = int(env("WATCH_INTERVAL_SECONDS", "86400"))
WATCH_DEFAULT_DAYS = 7
OFFER_TTL_MINUTES = int(env("OFFER_TTL_MINUTES", "30"))
HOLD_TIMEOUT_MINUTES = 15
BIOMETRIC_CONFIRM_ABOVE_MINOR = 50000   # ask for Face ID / PIN above 500 GEL
DEFAULT_WEIGHTS = {"preference_match": 40, "price": 25, "seller_trust": 20, "delivery": 15}
DEMO_STARTING_WALLET_MINOR = 20000  # 200.00 GEL, seeded for new demo users

# --- daily research (ყოველდღიური ძიება) ------------------------------------
DAILY_RESEARCH_DEFAULT_TIME = env("DAILY_RESEARCH_DEFAULT_TIME", "10:00")   # HH:MM, Tbilisi time
DAILY_RESEARCH_TZ_OFFSET_HOURS = 4          # Georgia is UTC+4 all year (no daylight saving)
DAILY_RESEARCH_MAX_ACTIVE = int(env("DAILY_RESEARCH_MAX_ACTIVE", "5"))       # per user
DAILY_RESEARCH_DAYS = int(env("DAILY_RESEARCH_DAYS", "30"))                  # then it stops by itself


def ai_available() -> bool:
    if AI_ENABLED == "off":
        return False
    try:
        import anthropic  # noqa: F401
    except ImportError:
        return False
    if AI_ENABLED == "on":
        return True
    # auto: only when some credential is configured
    appdata = os.environ.get("APPDATA")
    return bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")
                or os.environ.get("ANTHROPIC_PROFILE")
                or (Path.home() / ".config" / "anthropic").exists()                  # ant sign-in, macOS/Linux
                or (appdata and (Path(appdata) / "Anthropic" / "credentials").exists()))  # ant sign-in, Windows
