"""LLM clients.

OpenAIChat talks to any OpenAI-compatible chat-completions endpoint with tool
calling (Groq, Gemini, OpenAI, Ollama, ...). Only `httpx` is used, so it's easy
to see exactly what goes over the wire.

OfflineRouter has the same `chat()` interface but no model: it picks tools with
keyword rules and writes answers from templates. It lets the whole system run
(and be tested) without an API key, and it is the baseline the real LLM is
compared against in the evals.
"""
import json
import re
import time
import uuid

import httpx

from app import config


class LLMError(RuntimeError):
    pass


MAX_RETRIES = 8


def _retry_delay(resp: httpx.Response, attempt: int) -> float:
    """Seconds to wait before retrying: the provider's Retry-After if given, else 2, 4, 8... capped at 60."""
    header = resp.headers.get("retry-after")
    try:
        if header is not None:
            return min(float(header) + 0.5, 60.0)
    except ValueError:
        pass
    return min(2.0 ** (attempt + 1), 60.0)


class OpenAIChat:
    name = "llm"

    def __init__(self, base_url: str, api_key: str, model: str, timeout: float = 30.0):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.client = httpx.Client(timeout=timeout)

    def chat(self, messages: list[dict], tools: list[dict] | None = None) -> dict:
        payload = {"model": self.model, "messages": messages, "temperature": 0.1}
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        headers = {"Authorization": f"Bearer {self.api_key}"}
        # Free tiers rate-limit (requests and tokens per minute). On 429 / 5xx, wait as long
        # as the provider's Retry-After header says (or back off exponentially) and retry.
        for attempt in range(MAX_RETRIES):
            resp = self.client.post(f"{self.base_url}/chat/completions", json=payload, headers=headers)
            if resp.status_code == 429 or resp.status_code >= 500:
                time.sleep(_retry_delay(resp, attempt))
                continue
            if resp.status_code != 200:
                raise LLMError(f"{resp.status_code}: {resp.text[:300]}")
            return resp.json()["choices"][0]["message"]
        raise LLMError("LLM provider kept failing (rate limit or server error)")


# ---------------------------------------------------------------------------

class OfflineRouter:
    """Keyword-based stand-in for an LLM. Same input/output shape as OpenAIChat."""

    name = "offline"

    def chat(self, messages: list[dict], tools: list[dict] | None = None) -> dict:
        last = messages[-1]
        if last["role"] == "tool":
            return {"role": "assistant", "content": self._compose(messages)}
        user_text = last["content"]
        calls = self._plan(user_text)
        if not calls:
            return {"role": "assistant", "content": self._compose(messages)}
        return {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {"id": f"call_{uuid.uuid4().hex[:8]}", "type": "function",
                 "function": {"name": n, "arguments": json.dumps(a)}}
                for n, a in calls
            ],
        }

    # -- step 1: choose tools --
    def _plan(self, text: str) -> list[tuple[str, dict]]:
        t = text.lower()
        wid = re.search(r"\bw-?\d{4}\b", t)
        if re.search(r"\b(withdraw(al)?s?|payout|cash ?out)\b", t) and re.search(
            r"\b(status|where|when|pending|still|stuck|delayed|arrived|received|my)\b", t
        ):
            return [("get_withdrawal_status", {"withdrawal_id": wid.group().upper() if wid else None} if wid else {})]
        if re.search(r"\b(my )?(balance|how much (money )?(do i have|is in))\b", t) or \
           re.search(r"\b(am i|is my account) verified\b", t) or "my account status" in t:
            return [("get_account_summary", {})]
        if re.search(r"\b(price|quote|trading at|current(ly)? at|rate of)\b", t):
            return [("get_live_price", {"market": text})]
        if re.search(r"\b(bug|crash(es|ed)?|error|broken|not loading|feature request)\b", t):
            return [("create_ticket", {"category": "bug", "description": text[:500]})]
        return [("search_help_center", {"query": text})]

    # -- step 2: write an answer from tool output --
    def _compose(self, messages: list[dict]) -> str:
        results = []
        for m in reversed(messages):
            if m["role"] == "tool":
                results.append((m.get("name"), json.loads(m["content"])))
            elif m["role"] == "assistant" and m.get("tool_calls"):
                continue
            else:
                break
        if not results:
            return "Could you tell me a bit more about what you need help with?"
        name, data = results[0]
        if "error" in data:
            return f"Sorry, I couldn't complete that: {data['error']}"
        if name == "search_help_center":
            if not data.get("found"):
                return "__ESCALATE__"
            # No model to summarise, so return the best one or two matching sections.
            hits = data["results"][:2]
            body = "\n\n".join(h["text"] for h in hits)
            return f"{body}\n\n(Source: {'; '.join(h['title'] for h in hits)})"
        if name == "get_account_summary":
            v = "verified" if data["verified"] else "not verified yet (you need to verify before withdrawing)"
            return (f"Your balance is {data['balance']:.2f} {data['currency']}. Your account is {v}. "
                    f"Two-factor authentication is {'on' if data['two_factor_enabled'] else 'off'}.")
        if name == "get_withdrawal_status":
            ws = data.get("withdrawals", [])
            if not ws:
                return "I can't see any withdrawals on your account."
            lines = [f"- {w['id']}: {w['amount']} via {w['method']}, status **{w['status']}**"
                     + (f" ({w['note']})" if w.get("note") else "") for w in ws]
            return "Here are your latest withdrawals:\n" + "\n".join(lines)
        if name == "get_live_price":
            return f"{data['name']} is at {data['price']} right now (source: {data['source']})."
        if name == "create_ticket":
            return f"I've created ticket #{data['ticket_id']} for the team. {data['message']}"
        if name == "escalate_to_human":
            return "I've passed this to a human agent who will reply here shortly."
        return json.dumps(data)


def get_llm():
    if config.llm_enabled():
        return OpenAIChat(config.LLM_BASE_URL, config.LLM_API_KEY, config.LLM_MODEL)
    return OfflineRouter()
