"""Shared Claude access for every agent: one client, a hard spending cap, usage records.

Every call goes through call(). It refuses to run once CLAUDE_BUDGET_USD has been spent
(estimated from list prices and the token counts the API returns), so a demo can't
quietly drain the account. Spend is stored in the database, so restarts don't reset it.
"""
import json
import logging
import threading

from . import config, db

log = logging.getLogger("ai")

# List prices, USD per million tokens: (input, output, cache read). Haiku is cheaper
# for prompts up to 100K tokens; above that it costs (0.50, 2.50).
PRICES = {
    "claude-opus-5-5": (4.00, 20.00, 0.20),
    "claude-sonnet-5-5": (2.00, 10.00, 0.10),
    "claude-haiku-5-5": (0.10, 0.50, 0.01),
}
WEB_SEARCH_USD = 0.01  # $10 per 1,000 searches

_client = None
_lock = threading.Lock()


class AIUnavailable(Exception):
    pass


class BudgetExceeded(AIUnavailable):
    pass


class AIRefused(Exception):
    pass


def spent_usd() -> float:
    row = db.query_one("SELECT COALESCE(SUM(cost_micro_usd),0) AS c FROM ai_usage")
    return row["c"] / 1_000_000


def status() -> dict:
    return {"enabled": config.ai_available(), "spent_usd": round(spent_usd(), 4),
            "budget_usd": config.CLAUDE_BUDGET_USD,
            "models": {"supervisor": config.CLAUDE_MODEL_SUPERVISOR, "search": config.CLAUDE_MODEL_SEARCH,
                       "extract": config.CLAUDE_MODEL_EXTRACT, "comparer": config.CLAUDE_MODEL_COMPARER}}


def available() -> bool:
    return config.ai_available() and spent_usd() < config.CLAUDE_BUDGET_USD


def _cost(model: str, usage) -> tuple[float, int]:
    inp, out, cache_read = PRICES.get(model, PRICES["claude-opus-5-5"])
    u_in = getattr(usage, "input_tokens", 0) or 0
    u_out = getattr(usage, "output_tokens", 0) or 0
    u_cr = getattr(usage, "cache_read_input_tokens", 0) or 0
    u_cw = getattr(usage, "cache_creation_input_tokens", 0) or 0
    if model == "claude-haiku-5-5" and u_in + u_cr + u_cw > 100_000:
        inp, out = 0.50, 2.50
    stu = getattr(usage, "server_tool_use", None)
    searches = (getattr(stu, "web_search_requests", 0) or 0) if stu else 0
    usd = (u_in * inp + u_cw * inp * 1.25 + u_cr * cache_read + u_out * out) / 1_000_000 + searches * WEB_SEARCH_USD
    return usd, searches


def _record(agent: str, model: str, usage) -> None:
    usd, searches = _cost(model, usage)
    with db.tx() as c:
        c.execute("INSERT INTO ai_usage (agent, model, input_tokens, output_tokens, web_searches, cost_micro_usd, "
                  "created_at) VALUES (?,?,?,?,?,?,?)",
                  (agent, model, getattr(usage, "input_tokens", 0) or 0, getattr(usage, "output_tokens", 0) or 0,
                   searches, int(usd * 1_000_000), db.now()))


def client():
    global _client
    with _lock:
        if _client is None:
            import anthropic  # optional dependency
            _client = anthropic.Anthropic()
        return _client


def call(agent: str, model: str, *, max_pauses: int = 4, **kwargs):
    """messages.create with the budget check, pause_turn resumption and usage records.
    Returns (final_response, all_content_blocks)."""
    if not config.ai_available():
        raise AIUnavailable("Claude is not set up (install `anthropic` and sign in or set ANTHROPIC_API_KEY)")
    if spent_usd() >= config.CLAUDE_BUDGET_USD:
        raise BudgetExceeded(f"the Claude spending cap of ${config.CLAUDE_BUDGET_USD:.2f} is reached")
    messages = list(kwargs.pop("messages"))
    blocks = []
    for _ in range(max_pauses + 1):
        response = client().messages.create(model=model, messages=messages, **kwargs)
        _record(agent, model, response.usage)
        blocks.extend(response.content)
        if response.stop_reason == "pause_turn":  # long server-tool turn: send it back to continue
            messages.append({"role": "assistant", "content": response.content})
            continue
        break
    if response.stop_reason == "refusal":
        raise AIRefused(f"{agent}: the model declined the request")
    return response, blocks


def final_text(response) -> str:
    return "".join(b.text for b in response.content if getattr(b, "type", "") == "text")


def json_output(response) -> dict:
    """Text of a structured-output response, parsed. Raises ValueError if cut off or invalid."""
    if response.stop_reason == "max_tokens":
        raise ValueError("response was cut off (max_tokens)")
    return json.loads(final_text(response))
