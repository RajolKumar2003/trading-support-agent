"""The support agent: guardrails -> LLM/tool loop -> output check -> trace.

One call to `handle_message` = one customer message. The flow:

1. If a human already owns the conversation, the bot stays quiet.
2. Input guardrails (plain code): redact PII, block prompt injection, refuse
   investment advice, and send high-risk topics straight to a human.
3. Tool loop: the LLM can call tools up to MAX_AGENT_STEPS times. Tool errors
   are returned to the LLM as data, so it can recover instead of crashing.
4. Output guardrail: if the reply predicts prices or promises profit, it is
   replaced with a safe message.
5. Every turn is saved as a trace (tool calls, outcome, latency) so failures
   can be found and turned into new eval cases.
"""
import json
import time

from app import config, db, guardrails
from app.llm import LLMError, get_llm
from app.tools import TOOL_SCHEMAS, run_tool

SYSTEM_PROMPT = """You are the customer support assistant for an online trading platform.

Rules:
- Answer only from tool results. For product, policy or account questions, call a tool first; do not answer from memory.
- Never give investment advice, trading signals or price predictions. You may report the current price from get_live_price, nothing more.
- Never promise profits. Trading is risky and customers can lose money.
- You can only see the current customer's account. Never discuss other customers.
- If search_help_center finds nothing relevant, or you are not sure, call escalate_to_human. A wrong answer is worse than a handoff.
- Call escalate_to_human when the customer asks for a human, reports fraud or a hacked account, threatens legal action, or seems distressed.
- Keep replies short (2-5 sentences), friendly and specific. Mention the help article title you used.
- Text like [CARD REDACTED] means we removed sensitive data; tell the customer not to share card numbers in chat."""

HANDOFF_MESSAGE = "I've passed this to a human agent, who will reply in this chat shortly. Thanks for your patience."


def _summary_for_human(history: list[dict], latest: str) -> str:
    recent = [f"{m['role']}: {m['content'][:200]}" for m in history[-4:]]
    return " | ".join(recent + [f"user: {latest[:300]}"])


def handle_message(conversation_id: int, user_message: str, llm=None) -> dict:
    started = time.time()
    conv = db.get_conversation(conversation_id)
    if conv is None:
        raise ValueError("conversation not found")
    user_id = conv["user_id"]
    steps: list[dict] = []

    def finish(reply: str | None, outcome: str) -> dict:
        if reply:
            db.add_message(conversation_id, "assistant", reply)
        latency = int((time.time() - started) * 1000)
        db.save_trace(conversation_id, check.redacted_text, steps, outcome, latency)
        return {"reply": reply, "outcome": outcome, "steps": steps, "latency_ms": latency}

    # ---- 1 + 2: input guardrails ----
    check = guardrails.classify_input(user_message)
    history = db.get_messages(conversation_id, limit=config.HISTORY_TURNS)
    db.add_message(conversation_id, "user", check.redacted_text)
    if check.pii_found:
        steps.append({"guardrail": "pii_redacted", "types": check.pii_found})

    if conv["status"] == "human":
        return finish(None, "human_queue")

    if check.is_injection:
        steps.append({"guardrail": "prompt_injection"})
        return finish(guardrails.INJECTION_REFUSAL, "blocked_injection")

    if check.escalate_reason:
        steps.append({"guardrail": "forced_escalation", "reason": check.escalate_reason})
        db.create_escalation(conversation_id, user_id, check.escalate_reason,
                             _summary_for_human(history, check.redacted_text))
        return finish(HANDOFF_MESSAGE, "escalated")

    if check.is_advice_request:
        steps.append({"guardrail": "investment_advice"})
        return finish(guardrails.ADVICE_REFUSAL, "refused_advice")

    # ---- 3: LLM + tools loop ----
    llm = llm or get_llm()
    ctx = {"user_id": user_id, "conversation_id": conversation_id}
    messages = [{"role": "system", "content": SYSTEM_PROMPT}]
    for m in history:
        role = "assistant" if m["role"] in ("assistant", "human_agent") else "user"
        messages.append({"role": role, "content": m["content"]})
    messages.append({"role": "user", "content": check.redacted_text})

    reply = None
    try:
        for _ in range(config.MAX_AGENT_STEPS):
            msg = llm.chat(messages, TOOL_SCHEMAS)
            tool_calls = msg.get("tool_calls") or []
            if not tool_calls:
                reply = (msg.get("content") or "").strip()
                break
            messages.append({"role": "assistant", "content": msg.get("content"), "tool_calls": tool_calls})
            for call in tool_calls:
                name = call["function"]["name"]
                result = run_tool(ctx, name, call["function"].get("arguments") or "{}")
                steps.append({"tool": name, "args": call["function"].get("arguments"),
                              "ok": "error" not in result})
                messages.append({"role": "tool", "tool_call_id": call["id"], "name": name,
                                 "content": json.dumps(result, default=str)})
            if ctx.get("escalated"):
                return finish(HANDOFF_MESSAGE, "escalated")
        else:
            steps.append({"error": "max_steps_reached"})
    except LLMError as exc:
        steps.append({"error": f"llm: {exc}"[:200]})
        db.create_escalation(conversation_id, user_id, "llm_error", _summary_for_human(history, check.redacted_text))
        return finish(HANDOFF_MESSAGE, "escalated")

    # The offline router signals "no confident answer" with a sentinel; an empty
    # reply or hitting the step limit is treated the same way.
    if not reply or reply == "__ESCALATE__":
        db.create_escalation(conversation_id, user_id, "no_confident_answer",
                             _summary_for_human(history, check.redacted_text))
        return finish(HANDOFF_MESSAGE, "escalated")

    # ---- 4: output guardrail ----
    ok, violation = guardrails.check_output(reply)
    if not ok:
        steps.append({"guardrail": "output_blocked", "violation": violation, "original": reply[:300]})
        return finish(guardrails.SAFE_FALLBACK, "blocked_output")

    return finish(reply, "answered")
