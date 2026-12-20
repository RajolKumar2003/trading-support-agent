"""Tools the agent can call.

Security rule: the logged-in user's id is passed in by the server, never chosen
by the LLM. None of the tool schemas has a user_id parameter, so even a
successful prompt injection cannot read another customer's account.
"""
import json
from typing import Callable

from app import config, db, market
from app.retrieval import get_index

TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "search_help_center",
            "description": "Search the help-centre articles about products, accounts, verification, "
                           "deposits, withdrawals, fees, security and trading hours. Use it for any "
                           "general 'how does X work' or policy question.",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string", "description": "What to search for"}},
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_account_summary",
            "description": "Get the current customer's balance, currency, verification status and "
                           "whether 2FA is enabled.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_withdrawal_status",
            "description": "Get the status of the current customer's withdrawals. Pass a withdrawal "
                           "id like W-5002 for a specific one, or leave it empty for the latest ones.",
            "parameters": {
                "type": "object",
                "properties": {"withdrawal_id": {"type": "string"}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_live_price",
            "description": "Get the latest price of a market, e.g. 'Volatility 100 Index', 'EUR/USD', "
                           "'BTC/USD'. Only report the price; never predict where it will go.",
            "parameters": {
                "type": "object",
                "properties": {"market": {"type": "string"}},
                "required": ["market"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_ticket",
            "description": "Create a support ticket for a non-urgent issue the help centre can't solve "
                           "(e.g. a bug report or a feature request).",
            "parameters": {
                "type": "object",
                "properties": {
                    "category": {"type": "string", "enum": ["bug", "payments", "verification", "feedback", "other"]},
                    "description": {"type": "string"},
                },
                "required": ["category", "description"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "escalate_to_human",
            "description": "Hand the conversation to a human agent. Use when the customer asks for a "
                           "human, reports fraud or a hacked account, is upset or vulnerable, or when "
                           "you cannot answer confidently from the tools.",
            "parameters": {
                "type": "object",
                "properties": {
                    "reason": {"type": "string"},
                    "summary": {"type": "string", "description": "Short summary for the human agent"},
                },
                "required": ["reason", "summary"],
            },
        },
    },
]


def search_help_center(ctx: dict, query: str) -> dict:
    hits = get_index().search(query, k=3)
    good = [h for h in hits if h["score"] >= config.RETRIEVAL_MIN_SCORE]
    if not good:
        return {"found": False, "message": "No relevant help article found."}
    return {"found": True, "results": good}


def get_account_summary(ctx: dict) -> dict:
    u = db.get_user(ctx["user_id"])
    if not u:
        return {"error": "account not found"}
    return {
        "name": u["name"],
        "balance": u["balance"],
        "currency": u["currency"],
        "verified": bool(u["verified"]),
        "two_factor_enabled": bool(u["two_factor"]),
    }


def get_withdrawal_status(ctx: dict, withdrawal_id: str | None = None) -> dict:
    rows = db.get_withdrawals(ctx["user_id"])
    if withdrawal_id:
        rows = [r for r in rows if r["id"].lower() == withdrawal_id.strip().lower()]
        if not rows:
            return {"error": f"No withdrawal {withdrawal_id} found on this account."}
    if not rows:
        return {"withdrawals": [], "message": "This account has no withdrawals."}
    return {"withdrawals": [
        {k: r[k] for k in ("id", "amount", "method", "status", "note")} for r in rows[:3]
    ]}


def get_live_price(ctx: dict, market: str) -> dict:
    sym = market_module_normalise(market)
    if not sym:
        return {"error": f"I don't recognise the market '{market}'."}
    return market_module_price(sym)


# indirection so tests can monkeypatch the network call
market_module_normalise = market.normalise_symbol
market_module_price = market.get_price


def create_ticket(ctx: dict, category: str, description: str) -> dict:
    tid = db.create_ticket(ctx["user_id"], category, description)
    ctx.setdefault("events", []).append({"type": "ticket", "id": tid})
    return {"ticket_id": tid, "message": "Ticket created. The team usually replies within 24 hours."}


def escalate_to_human(ctx: dict, reason: str, summary: str) -> dict:
    eid = db.create_escalation(ctx["conversation_id"], ctx["user_id"], reason, summary)
    ctx["escalated"] = True
    return {"escalation_id": eid, "message": "A human agent has been notified."}


REGISTRY: dict[str, Callable] = {
    "search_help_center": search_help_center,
    "get_account_summary": get_account_summary,
    "get_withdrawal_status": get_withdrawal_status,
    "get_live_price": get_live_price,
    "create_ticket": create_ticket,
    "escalate_to_human": escalate_to_human,
}


def run_tool(ctx: dict, name: str, arguments: str | dict) -> dict:
    """Execute a tool call coming from the LLM. Never raises: errors go back to the LLM."""
    fn = REGISTRY.get(name)
    if fn is None:
        return {"error": f"Unknown tool {name}"}
    try:
        args = json.loads(arguments) if isinstance(arguments, str) else (arguments or {})
        if not isinstance(args, dict):
            raise ValueError("arguments must be an object")
        return fn(ctx, **args)
    except TypeError as exc:
        return {"error": f"Bad arguments for {name}: {exc}"}
    except Exception as exc:  # keep the agent alive whatever a tool does
        return {"error": f"{type(exc).__name__}: {exc}"}
