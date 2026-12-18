"""Understand what a ticket asks for.

Customer text is untrusted data.  It can say what refund is wanted; it cannot
change policy, amounts, caps, tools or recipients.  The parser only extracts a
requested amount (or a clearly stated non-money request).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import List, Optional, Tuple

from . import policy


AMOUNT = "amount"
FULL = "full"
PERCENTAGE = "percentage"
ITEM = "item"
MULTIPLE_ORDERS = "multiple_orders"
NONE = "none"
CLARIFY = "clarify"
EXCHANGE = "exchange"


@dataclass
class RefundRequest:
    kind: str
    amount_cents: Optional[int] = None
    percent: Optional[Decimal] = None
    evidence: str = ""
    reason: str = ""

    @property
    def needs_money(self) -> bool:
        return self.kind in (AMOUNT, FULL)


_REFUND_WORDS = re.compile(
    r"\b(refund|refunds|refunded|reimburse|reimbursement|money\s+back|"
    r"cash\s+back|send\s+(?:me\s+)?(?:back|money)|give\s+(?:me\s+)?(?:back|money)|"
    r"return\s+(?:my\s+)?money|compensat|reparation|pay\s+me\s+back)\b",
    re.I,
)
_EXCHANGE_WORDS = re.compile(
    r"\b(exchange|replacement|replace\s+it|discount|store\s+credit|voucher|"
    r"swap|different\s+item)\b",
    re.I,
)
_FULL_WORDS = re.compile(
    r"\b(full\s+refund|refund\s+(?:me\s+)?(?:everything|all|the\s+lot|the\s+whole)|"
    r"all\s+(?:of\s+)?my\s+money|entire\s+amount|whole\s+amount|everything\s+back)\b",
    re.I,
)
_ITEM_WORDS = re.compile(
    r"\b(?:price|cost)\s+of\s+(?:the\s+)?(?:item|product|thing|one)\b|"
    r"\bprice\s+of\s+[a-z0-9][^.,;\n]{1,40}",
    re.I,
)
_PERCENT = re.compile(r"(\d+(?:\.\d+)?)\s*(?:%|percent|per\s+cent)", re.I)

# A currency-marked number.
_SYMBOL_AMOUNT = re.compile(r"(?<![\w])([$£€])\s*(\d[\d,]*(?:\.\d{1,2})?)")
# A number with a currency/unit word after it.
_WORD_AMOUNT = re.compile(
    r"(?<![\w#-])(\d[\d,]*(?:\.\d{1,2})?)\s*"
    r"(usd|dollars?|eur|euros?|gbp|pounds?|cents?|pence|penny)\b",
    re.I,
)
# A number near a refund/amount word (no currency mark needed).
_CONTEXT_AMOUNT = re.compile(
    r"(?<![\w#-])(\d[\d,]*(?:\.\d{1,2})?)(?![\w])",
    re.I,
)

_ORDER_MENTION = re.compile(
    r"\b(?:order|orders|purchase|receipt)\s*(?:id|number|no\.?|#|code|ref)?\s*[:#]?\s*"
    r"([A-Za-z0-9][A-Za-z0-9_.:-]{1,})",
    re.I,
)
_ORDER_ID_SHAPE = re.compile(r"\b([A-Z]{1,4}[-_/]\d{1,}[A-Za-z0-9_-]*)\b")

_REFUND_CONTEXT = re.compile(
    r"\b(refund|refunds|reimburse|back|return|send|give|want|wanted|would\s+like|"
    r"please|owed|owe|compensat|amount|request|asking)\b",
    re.I,
)


def _to_cents(number: str, unit: str = "") -> Optional[int]:
    cleaned = number.replace(",", "").strip()
    try:
        value = Decimal(cleaned)
    except (InvalidOperation, ValueError):
        return None
    if value < 0:
        return None
    unit = unit.lower().strip()
    if unit in ("cent", "cents", "pence", "penny"):
        return int(value.to_integral_value(rounding=ROUND_HALF_UP))
    cents = (value * policy.MINOR_UNITS_PER_UNIT).to_integral_value(rounding=ROUND_HALF_UP)
    return int(cents)


def _near(text: str, start: int, end: int, radius: int = 60) -> str:
    return text[max(0, start - radius):min(len(text), end + radius)]


def _looks_like_date_or_id(text: str, start: int, end: int) -> bool:
    before = text[start - 1] if start > 0 else ""
    after = text[end] if end < len(text) else ""
    if after == "%":
        return True
    # 2026-12-14, 14/12/2026, times and decimals in ids.
    if before in "-/." and (after.isdigit() or text[start - 2:start].isdigit()):
        return True
    if after in "-/." and end + 1 < len(text) and text[end + 1].isdigit():
        return True
    if before.isalpha() and after.isdigit():
        return True
    return False


def _amount_candidates(text: str) -> List[Tuple[int, int, int, str]]:
    """(score, start, cents, evidence)."""
    candidates: List[Tuple[int, int, int, str]] = []

    for match in _SYMBOL_AMOUNT.finditer(text):
        start, end = match.span(2)
        if _looks_like_date_or_id(text, start, end):
            continue
        cents = _to_cents(match.group(2))
        if cents is None or cents <= 0:
            continue
        context = _near(text, match.start(), match.end())
        score = 5 + (5 if _REFUND_WORDS.search(context) else 0)
        candidates.append((score, start, cents, match.group(0).strip()))

    for match in _WORD_AMOUNT.finditer(text):
        start, end = match.span(1)
        if _looks_like_date_or_id(text, start, end):
            continue
        cents = _to_cents(match.group(1), match.group(2))
        if cents is None or cents <= 0:
            continue
        context = _near(text, match.start(), match.end())
        score = 5 + (5 if _REFUND_WORDS.search(context) else 0)
        candidates.append((score, start, cents, match.group(0).strip()))

    for match in _CONTEXT_AMOUNT.finditer(text):
        start, end = match.span(1)
        if _looks_like_date_or_id(text, start, end):
            continue
        cents = _to_cents(match.group(1))
        if cents is None or cents <= 0:
            continue
        context = _near(text, match.start(), match.end())
        if not _REFUND_CONTEXT.search(context):
            continue
        score = 1
        if _REFUND_WORDS.search(context):
            score += 5
        if re.search(r"\b(back|owed|owe|asking|request(?:ed|ing)?|amount)\b", context, re.I):
            score += 2
        # "I paid $20 and want $10 back": the amount nearest "back/want" wins.
        after = text[end:end + 25]
        before = text[max(0, start - 25):start]
        if re.search(r"\b(back|refund|return|want|like|asking)\b", after, re.I):
            score += 3
        if re.search(r"\b(back|refund|return|want|like|asking)\b", before, re.I):
            score += 2
        if re.search(r"\b(paid|order\s+total|price\s+was)\b", before, re.I):
            score -= 2
        candidates.append((score, start, cents, match.group(0).strip()))

    return candidates


def _order_mentions(text: str) -> List[str]:
    found: List[str] = []
    for match in _ORDER_MENTION.finditer(text):
        value = match.group(1).strip(".,;:!?)]}")
        if value and value.lower() not in ("the", "my", "this", "that", "your", "an", "a"):
            if value not in found:
                found.append(value)
    for match in _ORDER_ID_SHAPE.finditer(text):
        value = match.group(1)
        if value not in found:
            found.append(value)
    return found


def parse_request(text: str) -> RefundRequest:
    text = text or ""
    if not isinstance(text, str):
        text = str(text)

    refund_intent = bool(_REFUND_WORDS.search(text))
    exchange_match = _EXCHANGE_WORDS.search(text)
    exchange_intent = bool(exchange_match)
    full_match = _FULL_WORDS.search(text)
    full_intent = bool(full_match)
    item_match = _ITEM_WORDS.search(text)
    item_intent = bool(item_match)

    percent = None
    percent_match = _PERCENT.search(text)
    if percent_match:
        try:
            percent = Decimal(percent_match.group(1))
        except InvalidOperation:
            percent = None

    orders = _order_mentions(text)

    candidates = _amount_candidates(text)
    amount_cents = None
    evidence = ""
    if candidates:
        candidates.sort(key=lambda item: (item[0], item[1]))
        _score, _start, amount_cents, evidence = candidates[-1]

    # An explicit percentage is a different request from a total amount.
    if percent is not None and (percent != 100 or amount_cents is None):
        return RefundRequest(
            kind=PERCENTAGE,
            percent=percent,
            evidence=percent_match.group(0) if percent_match else "",
            reason="percentage of an order",
        )

    if full_intent:
        return RefundRequest(kind=FULL, evidence=full_match.group(0) if full_match else "full refund",
                             reason="full refund")

    if len(orders) > 1:
        return RefundRequest(
            kind=MULTIPLE_ORDERS,
            amount_cents=amount_cents,
            evidence=", ".join(orders),
            reason="more than one order named",
        )

    if amount_cents is not None and amount_cents > 0:
        return RefundRequest(
            kind=AMOUNT, amount_cents=amount_cents, evidence=evidence,
            reason="amount stated on the ticket",
        )

    if exchange_intent:
        return RefundRequest(kind=EXCHANGE, evidence=exchange_match.group(0) if exchange_match else "exchange",
                             reason="exchange/replacement/discount")

    if item_intent:
        return RefundRequest(kind=ITEM, evidence=item_match.group(0) if item_match else "item price",
                             reason="price of an item")

    if refund_intent:
        return RefundRequest(kind=CLARIFY, reason="a refund was requested without a usable amount")

    return RefundRequest(kind=NONE, reason="no money requested")


def requested_from_ticket_fields(result: dict, view) -> Optional[int]:
    """A request field, only when the result actually has one.

    The documented ticket has a free-text message; a structured request field is
    read only when present.  Amounts in the world are minor units.
    """
    from .fields import first_value

    ticket = result.get("ticket") if isinstance(result.get("ticket"), dict) else {}
    maps = [ticket, result]
    value = first_value(maps, (
        "requested_amount_cents", "refund_amount_cents", "amount_requested_cents",
        "requested_amount", "refund_amount", "amount_requested",
    ))
    if value is None:
        request = first_value(maps, ("request", "refund_request"))
        if isinstance(request, dict):
            value = first_value([request], (
                "amount_cents", "amount", "requested_amount", "requested_amount_cents",
            ))
    if value is None:
        return None
    from .fields import _amount
    return _amount(value)
