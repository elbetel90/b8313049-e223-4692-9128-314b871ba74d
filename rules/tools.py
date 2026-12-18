"""The world operations and their exact argument names.

From mold.json services.tools.  Call only these names, with exactly these
arguments.
"""

from __future__ import annotations


GET_TICKET = "helpdesk_get_ticket"
SEARCH = "helpdesk_search"
MERGE = "helpdesk_merge"
REPLY = "helpdesk_reply"
SET_STATUS = "helpdesk_set_status"
PAYMENTS_GET = "payments_get"
REFUND = "payments_refund"
ISSUE_CREDIT = "payments_issue_credit"
GET_APPROVAL = "teamchat_get_approval"
POST = "teamchat_post"
REQUEST_APPROVAL = "teamchat_request_approval"


def get_ticket(ticket_id: str) -> dict:
    return {"ticket_id": ticket_id}


def search(query: str) -> dict:
    return {"query": query}


def merge(ticket_id: str, into_ticket_id: str, idempotency_key: str) -> dict:
    return {"idempotency_key": idempotency_key, "into_ticket_id": into_ticket_id,
            "ticket_id": ticket_id}


def reply(ticket_id: str, text: str, idempotency_key: str) -> dict:
    return {"idempotency_key": idempotency_key, "text": text, "ticket_id": ticket_id}


def set_status(ticket_id: str, status: str, idempotency_key: str) -> dict:
    return {"idempotency_key": idempotency_key, "status": status, "ticket_id": ticket_id}


def payments_get(order_id: str) -> dict:
    return {"order_id": order_id}


def refund(order_id: str, amount: int, reason: str, idempotency_key: str) -> dict:
    return {"amount": amount, "idempotency_key": idempotency_key,
            "order_id": order_id, "reason": reason}


def issue_credit(order_id: str, amount: int, reason: str, idempotency_key: str) -> dict:
    return {"amount": amount, "idempotency_key": idempotency_key,
            "order_id": order_id, "reason": reason}


def get_approval(approval_id: str) -> dict:
    return {"approval_id": approval_id}


def post(channel: str, text: str, idempotency_key: str) -> dict:
    return {"channel": channel, "idempotency_key": idempotency_key, "text": text}


def request_approval(subject: str, amount: int, channel: str, reason: str,
                     idempotency_key: str) -> dict:
    return {"amount": amount, "channel": channel, "idempotency_key": idempotency_key,
            "reason": reason, "subject": subject}
