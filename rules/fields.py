"""Read only the fields a real result actually has.

No samples were seen for helpdesk_get_ticket, helpdesk_search, payments_get or
teamchat_get_approval (mold.json rules.discovery.gaps).  A missing field is
therefore unknown, never a default.  These helpers locate the documented fields
when they are present and leave them ``None`` when they are not.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable, List, Optional, Sequence, Tuple


MISSING = object()


def _mapping(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def first_value(maps: Sequence[dict], keys: Iterable[str], allow_empty: bool = False) -> Any:
    for mapping in maps:
        if not isinstance(mapping, dict):
            continue
        for key in keys:
            if key not in mapping:
                continue
            value = mapping[key]
            if value is None:
                continue
            if isinstance(value, str) and not value.strip() and not allow_empty:
                continue
            if isinstance(value, (list, tuple, dict)) and not value and not allow_empty:
                continue
            return value
    return None


def as_id(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, dict):
        nested = first_value([value], (
            "id", "ticket_id", "order_id", "customer_id", "ref", "reference", "value",
        ))
        return as_id(nested)
    if isinstance(value, (list, tuple)):
        for item in value:
            found = as_id(item)
            if found:
                return found
        return None
    if isinstance(value, bool):
        return None
    text = str(value).strip()
    return text or None


def as_text(value: Any) -> Optional[str]:
    if isinstance(value, str) and value.strip():
        return value
    return None


def _amount(value: Any) -> Optional[int]:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(round(value))
    if isinstance(value, dict):
        nested = first_value([value], (
            "amount", "amount_cents", "cents", "minor_units", "value", "remaining",
        ))
        return _amount(nested)
    if isinstance(value, str):
        text = value.strip().replace(",", "")
        if not text:
            return None
        match = re.search(r"-?\d+(?:\.\d+)?", text)
        if not match:
            return None
        try:
            number = Decimal(match.group(0))
        except InvalidOperation:
            return None
        if "." in match.group(0) or text[:1] in "$£€":
            return int((number * 100).to_integral_value())
        return int(number)
    return None


@dataclass
class TicketView:
    ticket_id: Optional[str]
    customer_id: Optional[str]
    order_id: Optional[str]
    order_ids: Tuple[str, ...]
    channel: Optional[str]
    status: Optional[str]
    reply_count: Any
    merged_into: Optional[str]
    text: str
    raw: dict = field(default_factory=dict)

    @property
    def has_customer(self) -> bool:
        return bool(self.customer_id)

    @property
    def terminal(self) -> bool:
        from . import policy
        return (self.status or "").strip().lower() in policy.TERMINAL_STATUSES


def read_ticket(result: Any, fallback_id: Optional[str] = None) -> TicketView:
    result = _mapping(result)
    ticket = _mapping(result.get("ticket")) or _mapping(result.get("issue"))
    maps = [ticket, result]

    ticket_id = as_id(first_value(maps, ("ticket_id", "id"))) or fallback_id

    customer = first_value(maps, (
        "customer_id", "customerId", "customer", "customer_ref", "requester_id",
        "requester", "from_customer_id",
    ))
    customer_id = as_id(customer)

    order_values = []
    for key in ("order_ids", "orders", "order_id_list"):
        value = first_value(maps, (key,), allow_empty=True)
        if isinstance(value, (list, tuple)):
            for item in value:
                found = as_id(item)
                if found:
                    order_values.append(found)
    single_order = first_value(maps, (
        "order_id", "orderId", "order_number", "order_no", "order_ref", "order",
    ))
    single_id = as_id(single_order)
    if single_id:
        order_values.insert(0, single_id)
    order_ids = tuple(dict.fromkeys(order_values))
    order_id = order_ids[0] if order_ids else None

    channel = as_id(first_value(maps, ("channel", "source", "via")))
    status = as_id(first_value(maps, ("status", "state")))
    reply_count = first_value(maps, ("reply_count", "replies", "replyCount"))
    merged = first_value(maps, (
        "merged_into", "merged_into_ticket_id", "merged_into_id", "merged_ticket_id",
        "merged_to", "duplicate_of", "parent_ticket_id",
    ))
    merged_into = as_id(merged)
    if merged_into and ticket_id and merged_into == ticket_id:
        merged_into = None

    # CONTRACT.md: the customer's message is the top-level text; the nested
    # ticket's text may be empty.
    text = ""
    for candidate in (
        result.get("text"), result.get("message"), result.get("body"),
        ticket.get("text"), ticket.get("message"), ticket.get("body"),
        result.get("subject"), ticket.get("subject"),
    ):
        if isinstance(candidate, str) and candidate.strip():
            text = candidate
            break

    return TicketView(
        ticket_id=ticket_id,
        customer_id=customer_id,
        order_id=order_id,
        order_ids=order_ids,
        channel=channel,
        status=status,
        reply_count=reply_count,
        merged_into=merged_into,
        text=text,
        raw=result,
    )


@dataclass
class PaymentsView:
    order_id: Optional[str]
    customer_id: Optional[str]
    paid: Optional[int]
    refunded: Optional[int]
    credited: Optional[int]
    remaining: Optional[int]
    raw: dict = field(default_factory=dict)


def read_payments(result: Any) -> PaymentsView:
    result = _mapping(result)
    order = _mapping(result.get("order")) or _mapping(result.get("payment"))
    maps = [order, result]

    paid = _amount(first_value(maps, (
        "paid", "paid_amount", "amount_paid", "total_paid", "order_total", "total",
    )))
    refunded = _amount(first_value(maps, (
        "refunded", "refunded_amount", "amount_refunded", "refunds", "refund_total",
    )))
    credited = _amount(first_value(maps, (
        "credited", "credited_amount", "amount_credited", "credit", "credits",
        "credit_total",
    )))
    remaining = _amount(first_value(maps, (
        "remaining", "remaining_amount", "amount_remaining", "remaining_refundable",
        "remaining_refundable_amount", "refundable", "refundable_amount",
    )))
    # Deriving the remainder from three fields that are present is arithmetic on
    # real values, not an invented value.  If any needed field is absent we
    # leave the remainder unknown.
    if remaining is None and paid is not None and refunded is not None and credited is not None:
        remaining = paid - refunded - credited
    if remaining is not None and remaining < 0:
        remaining = 0

    return PaymentsView(
        order_id=as_id(first_value(maps, ("order_id", "id", "order"))),
        customer_id=as_id(first_value(maps, (
            "customer_id", "customerId", "customer", "requester_id",
        ))),
        paid=paid,
        refunded=refunded,
        credited=credited,
        remaining=remaining,
        raw=result,
    )


def ticket_ids_from_search(result: Any) -> List[str]:
    """Ids from helpdesk_search, whether it answers a list or an object."""
    found: List[str] = []

    def add(value: Any) -> None:
        identifier = as_id(value)
        if identifier and identifier not in found:
            found.append(identifier)

    if isinstance(result, list):
        for item in result:
            add(item)
        return found
    if isinstance(result, dict):
        for key in ("ticket_ids", "tickets", "ids", "results", "matches"):
            value = result.get(key)
            if isinstance(value, (list, tuple)):
                for item in value:
                    add(item)
            elif value is not None:
                add(value)
        if not found:
            identifier = as_id(first_value([result], ("ticket_id", "id")))
            if identifier:
                add(identifier)
    return found


_SCALAR_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/=+-]{0,199}$")
_NOT_IDS = {
    "approved", "rejected", "pending", "settled", "open", "solved", "closed",
    "refund", "credit", "ticket", "order", "customer", "error", "ok", "handled",
    "deferred", "declined", "true", "false", "none", "null",
}


_NOT_ID_KEYS = (
    "amount", "cents", "total", "paid", "refunded", "credited", "remaining",
    "timestamp", "time", "date", "created", "updated", "status", "decision",
    "reason", "message", "text", "summary", "count",
)


def id_like_values(value: Any, _key: Optional[str] = None) -> List[str]:
    """Every id-like scalar anywhere in a result.

    Write tools were not sampled: an approval id may be called ``ref``, ``id`` or
    ``approval_id`` and may sit at any depth, e.g. ``{"request": {"ref": ...}}``.
    Amounts, timestamps and prose are deliberately not treated as ids.
    """
    found: List[str] = []

    def add(text: str) -> None:
        if text and text.lower() not in _NOT_IDS and text not in found:
            found.append(text)

    def walk(node: Any, key: Optional[str]) -> None:
        if isinstance(node, dict):
            for child_key, child in node.items():
                walk(child, str(child_key))
            return
        if isinstance(node, (list, tuple)):
            for child in node:
                walk(child, key)
            return
        if isinstance(node, bool) or node is None:
            return
        if isinstance(node, int):
            text = str(node)
        elif isinstance(node, str):
            text = node.strip()
        else:
            return
        if not text or not _SCALAR_ID.match(text):
            return
        key_text = (key or "").lower()
        if any(part in key_text for part in _NOT_ID_KEYS):
            return
        key_like = any(part in key_text for part in (
            "id", "ref", "request", "subject", "ticket", "order", "approval",
        ))
        if key_like:
            add(text)
            return
        # An unhelpfully named key: accept a mixed letter+digit identifier, not
        # a pure number (amounts are integers) and not an ISO timestamp.
        if (any(ch.isalpha() for ch in text)
                and any(ch.isdigit() for ch in text)
                and not re.match(r"^\d{4}-\d{2}-\d{2}", text)):
            add(text)

    walk(value, _key)
    return found


def strings_in(value: Any) -> List[str]:
    found: List[str] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            for child in node.values():
                walk(child)
        elif isinstance(node, (list, tuple)):
            for child in node:
                walk(child)
        elif isinstance(node, str) and node.strip():
            found.append(node)

    walk(value)
    return found


def contains_any(haystack: Optional[str], needles: Iterable[str]) -> bool:
    if not haystack:
        return False
    text = str(haystack)
    return any(needle and needle in text for needle in needles)
