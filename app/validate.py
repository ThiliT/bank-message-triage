"""Decide whether foundation model output may be shown to an agent.

The guardrail judges general safety. These checks enforce this bank's own rules, and are
deterministic so they can be tested exactly.
"""

import json
import re

from app.errors import UnsafeContent
from app.pii import contains_pii

LIMITS = {"summary": (10, 400), "draft_reply": (40, 900)}
SECRET = r"(?:\bpin\b|password|passcode|\bcvv\b|\bcvc\b|(?:full|long|complete) card number)"
ASKS = re.compile(rf"(?i)\b(?:send|share|provide|tell|confirm|reply with|give|enter|verify)\b.{{0,60}}{SECRET}")
NEGATED = re.compile(r"(?i)\b(?:never|not|don't|don’t|avoid)\b")
PROMISE = re.compile(
    r"(?i)\b(?:(?:we|i)(?:\s+have|'ve|’ve)\s+(?:already\s+)?(?:refund|block|cancel|froz|freez|revers|credit|clos|process|escalat)"
    r"|(?:has|have) been (?:refunded|blocked|cancelled|canceled|frozen|reversed|credited|closed|processed)"
    r"|(?:we|i|you)(?:\s+will|'ll|’ll) (?:definitely |certainly )?(?:refund|be refunded|receive a refund|get a refund|get your money)"
    r"|(?:we|i)(?:\s+are|\s+am|'re|’re|'m|’m)\s+(?:currently\s+|now\s+)?(?:investigating|processing|refunding|blocking|reviewing)"
    r"|guarantee)")
PLACEHOLDER = re.compile(r"[\[{(][A-Z][A-Z_]+[\]})]")  # masking labels must not reach a customer
LINK = re.compile(r"(?i)https?://|www\.|\b[\w-]+\.(?:com|net|org|io|co)\b")


def validate(raw, source):
    """Return {"summary", "draft_reply"}, or raise UnsafeContent with a loggable reason."""
    fenced = re.fullmatch(r"\s*```(?:json)?\s*(.*?)\s*```\s*", raw, re.DOTALL)
    try:
        result = json.loads(fenced.group(1) if fenced else raw)
    except ValueError:
        raise UnsafeContent("validation:not_json") from None
    if not isinstance(result, dict) or set(result) != set(LIMITS):
        raise UnsafeContent("validation:wrong_fields")
    for field, (low, high) in LIMITS.items():
        if not isinstance(result[field], str) or not low <= len(result[field].strip()) <= high:
            raise UnsafeContent(f"validation:bad_{field}")

    text = f"{result['summary']}\n{result['draft_reply']}"
    if contains_pii(text):
        raise UnsafeContent("validation:contains_pii")
    if PLACEHOLDER.search(text):
        raise UnsafeContent("validation:contains_placeholder")
    if LINK.search(text):
        raise UnsafeContent("validation:contains_link")
    if set(re.findall(r"\d+", text)) - set(re.findall(r"\d+", source)):
        raise UnsafeContent("validation:invented_number")
    for sentence in re.split(r"(?<=[.!?])\s+", result["draft_reply"]):
        if ASKS.search(sentence) and not NEGATED.search(sentence):
            raise UnsafeContent("validation:asks_for_secret")
    if PROMISE.search(result["draft_reply"]):
        raise UnsafeContent("validation:unauthorised_promise")
    return result
