"""Mask personal data locally, before a message is sent to any other service.

Patterns catch structured identifiers. Free-form names and addresses are difficult for
patterns, so Bedrock Guardrails masks those as a second layer (see app/clients.py).
"""

import re


def _luhn(digits):
    total = 0
    for index, digit in enumerate(reversed(digits)):
        value = int(digit) * (2 if index % 2 else 1)
        total += value - 9 if value > 9 else value
    return total % 10 == 0


def _card(match):
    digits = re.sub(r"\D", "", match.group())
    return "[CARD]" if _luhn(digits) else "[NUMBER]"


NAME = r"[A-Z][a-z'’-]+(?:\s+[A-Z][a-z'’-]+){0,2}"
RULES = [
    ("email", re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), "[EMAIL]"),
    ("iban", re.compile(r"\b[A-Z]{2}\d{2}(?:\s?[A-Z0-9]{4}){2,7}(?:\s?[A-Z0-9]{1,3})?\b"), "[IBAN]"),
    ("card", re.compile(r"(?<!\d)\d(?:[ -]?\d){12,18}(?!\d)"), _card),
    ("secret", re.compile(r"(?i)\b(pin|cvv|cvc|passcode|password)\b(?:(?:\s+(?:is|was|number|code|to))*\s+(?=\S*\d)|\s*[:=]\s*)\S*[^\s.,;!?]"), r"\1 [SECRET]"),
    ("sort_code", re.compile(r"\b\d{2}-\d{2}-\d{2}\b"), "[NUMBER]"),
    ("date", re.compile(r"\b(?:\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}|\d{4}-\d{2}-\d{2})\b"), "[DATE]"),
    ("phone", re.compile(r"(?<!\w)(?:\+\d{1,3}[\s-]?)?(?:\(?\d{2,5}\)?[\s-]?)\d{3,4}[\s-]?\d{3,4}(?!\w)"), "[PHONE]"),
    ("long_number", re.compile(r"\b\d{6,}[VvXx]?\b"), "[NUMBER]"),
    ("name", re.compile(rf"(?i:\b(my name is|my name's|this is|i am|i'm|regards,?|sincerely,?|thanks,))(\s+){NAME}"), r"\1\2[NAME]"),
]


def mask(text):
    """Return (masked text, {type: count}). Counts are safe to log, values are not."""
    found = {}
    for kind, pattern, replacement in RULES:
        text, count = pattern.subn(replacement, text)
        if count:
            found[kind] = count
    return text, found


def contains_pii(text):
    return bool(mask(text)[1])
