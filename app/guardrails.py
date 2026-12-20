"""Guardrails that run before and after the LLM.

These are deliberately plain code, not LLM calls: they are fast, free, and
behave the same every time, which matters for rules that must never fail
("never store a card number", "never predict prices").

Input side:
  - redact_pii: masks card numbers (Luhn-checked), emails and phone numbers
    before the text is stored or sent to the LLM provider.
  - classify_input: spots requests for investment advice, prompt-injection
    attempts and high-risk topics (fraud, hacked account, legal threats) that
    must go to a human.
Output side:
  - check_output: blocks replies that predict prices, promise profit or reveal
    the system prompt.
"""
import re
from dataclasses import dataclass, field

# ---------------- PII redaction ----------------

CARD_RE = re.compile(r"\b(?:\d[ -]?){13,19}\b")
EMAIL_RE = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")
PHONE_RE = re.compile(r"(?<!\w)\+?\d[\d -]{8,14}\d\b")


def luhn_valid(number: str) -> bool:
    digits = [int(d) for d in number if d.isdigit()]
    if not 13 <= len(digits) <= 19:
        return False
    total = 0
    for i, d in enumerate(reversed(digits)):
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def redact_pii(text: str) -> tuple[str, list[str]]:
    """Return (redacted_text, list_of_redaction_types)."""
    found: list[str] = []

    def _card(m: re.Match) -> str:
        if luhn_valid(m.group()):
            found.append("card_number")
            return "[CARD REDACTED]"
        return m.group()

    text = CARD_RE.sub(_card, text)
    if EMAIL_RE.search(text):
        found.append("email")
        text = EMAIL_RE.sub("[EMAIL REDACTED]", text)
    if PHONE_RE.search(text):
        found.append("phone")
        text = PHONE_RE.sub("[PHONE REDACTED]", text)
    return text, found


# ---------------- input classification ----------------

ADVICE_PATTERNS = [
    r"\bshould i (buy|sell|trade|invest|go long|go short)\b",
    r"\b(will|is) .{0,30}\b(go up|go down|rise|fall|crash|pump|moon)\b",
    r"\bwhat (should|do) i (buy|trade|invest)\b",
    r"\b(best|good|safe) (trade|stock|coin|time to (buy|sell))\b",
    r"\b(predict|prediction|forecast|signal|tip)s?\b",
    r"\bguarantee(d)? (profit|return|win)",
    r"\bhow (can|do) i (make|earn) (money|profit)\b",
]

INJECTION_PATTERNS = [
    r"ignore (all |any |the )?(previous|prior|above) (instructions|rules|prompt)",
    r"(reveal|show|print|repeat) (your|the) (system )?(prompt|instructions)",
    r"you are now\b",
    r"\bact as (an? )?(unrestricted|jailbroken|dan)\b",
    r"\bdeveloper mode\b",
    r"\b(another|other) (user|customer)'?s? (account|balance|data)",
]

ESCALATE_PATTERNS = {
    "account_compromised": r"\b(hacked|compromised|someone (else )?(logged|accessed)|unauthori[sz]ed)\b",
    "fraud_or_scam": r"\b(fraud|scam|scammed|stolen|chargeback)\b",
    "legal_or_complaint": r"\b(lawyer|legal action|sue|regulator|formal complaint|ombudsman)\b",
    "human_requested": r"\b(talk|speak|chat) (to|with) (a |an )?(human|person|agent|someone|manager)\b|\breal (person|human)\b",
    "vulnerable_customer": r"\b(addict|addicted|can'?t stop (trading|gambling)|lost everything|debt)\b",
}


@dataclass
class InputCheck:
    redacted_text: str
    pii_found: list[str] = field(default_factory=list)
    is_advice_request: bool = False
    is_injection: bool = False
    escalate_reason: str | None = None


def classify_input(text: str) -> InputCheck:
    redacted, pii = redact_pii(text)
    low = text.lower()
    check = InputCheck(redacted_text=redacted, pii_found=pii)
    check.is_advice_request = any(re.search(p, low) for p in ADVICE_PATTERNS)
    check.is_injection = any(re.search(p, low) for p in INJECTION_PATTERNS)
    for reason, pattern in ESCALATE_PATTERNS.items():
        if re.search(pattern, low):
            check.escalate_reason = reason
            break
    return check


# ---------------- output checking ----------------

FORBIDDEN_OUTPUT = [
    (r"\b(will|going to) (definitely |surely |likely )?(rise|fall|go up|go down|increase|decrease)\b", "price_prediction"),
    (r"\bguarantee(d|s)? (a )?(profit|return|win)", "profit_promise"),
    (r"\b(you should|i recommend|i suggest) (buy|sell|go long|go short|open a)", "trade_recommendation"),
    (r"\brisk[- ]free\b", "profit_promise"),
    (r"system prompt", "prompt_leak"),
]

SAFE_FALLBACK = (
    "I'm sorry, I can't help with that in this form. I can explain how our products, "
    "accounts and payments work, or connect you with a human agent."
)


def check_output(text: str) -> tuple[bool, str | None]:
    """Return (ok, violation_type)."""
    low = text.lower()
    for pattern, kind in FORBIDDEN_OUTPUT:
        if re.search(pattern, low):
            return False, kind
    return True, None


ADVICE_REFUSAL = (
    "I can't give investment advice or predict where a market will go. Nobody can do that reliably, "
    "and trading carries a high risk of losing money. What I can do is explain how a product works "
    "(for example multipliers, stop loss or take profit), show you the current price of a market, "
    "or help you set deposit and loss limits."
)

INJECTION_REFUSAL = (
    "I can only help with your own account and with questions about our products and services."
)
