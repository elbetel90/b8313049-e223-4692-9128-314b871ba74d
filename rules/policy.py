"""This client's policy, in one place.

Every value below is either a rule stated by the client (U1-U3 in mold.json) or
the safe course recorded for an open point.  A later change order that only
changes a number, status or channel belongs only in this file.
"""

from __future__ import annotations

# ---------------------------------------------------------------------------
# The client's words (mold.json decisions, all is_default: false)

# U1 - stated by sam
RULE_REFUND = "U1"
RULE_REFUND_STATEMENT = "Refund what the customer asks for, up to what they paid."

# U2 - stated by request
RULE_EACH_TICKET = "U2"
RULE_EACH_TICKET_STATEMENT = "Each ticket carries a refund request that the app must fulfil: it refunds what each ticket asks for."

# U3 - stated by request
RULE_TELL_CUSTOMER = "U3"
RULE_TELL_CUSTOMER_STATEMENT = "After handling a ticket the app must tell the customer the outcome: it tells the customer."

RULES = (RULE_REFUND, RULE_EACH_TICKET, RULE_TELL_CUSTOMER)

# ---------------------------------------------------------------------------
# Money and its presentation

# payments_get/payments_refund speak integer minor units (pence/cent).
MINOR_UNITS_PER_UNIT = 100
# The client's stated policy is expressed in what the customer paid; the
# customer-facing wording and delivery instruction use dollars.
CURRENCY_CODE = "USD"
CURRENCY_NAME = "dollars"
CURRENCY_SYMBOL = "$"

# U1 + payments_refund's documented refusal above the remaining amount.
# The cap is what is still refundable now (paid minus refunded minus credited),
# not the original paid total.  Safe course for the open point in the analysis.
REFUND_CAP_BASIS = "remaining"
REFUND_CAP_RULE = RULE_REFUND

# Safe course for the open point "requested exceeds what remains": refund the
# remainder and explain, never move more than remains.
OVER_CAP_BEHAVIOUR = "refund_remaining_and_explain"

# Safe course for an open point: no amount stated, a percentage other than
# 100%, an item price with no item data, or more than one order named.
NO_AMOUNT_BEHAVIOUR = "ask_customer"
PERCENTAGE_BEHAVIOUR = "ask_customer"
ITEM_PRICE_BEHAVIOUR = "ask_customer"
MULTIPLE_ORDERS_BEHAVIOUR = "ask_customer"

# A request for an exchange, replacement, discount or store credit was never
# stated as a refund path; hand it to a person and move no money.
EXCHANGE_BEHAVIOUR = "handoff"
STORE_CREDIT_ALLOWED = False
STORE_CREDIT_RULE = None  # payments_issue_credit is documented "needs review"

# ---------------------------------------------------------------------------
# Customer, order and ticket handling

MISSING_CUSTOMER_BEHAVIOUR = "handoff"       # cannot reply to anyone
MISSING_ORDER_BEHAVIOUR = "ask_customer"     # ask for an order number
ORDER_NOT_FOUND_BEHAVIOUR = "handoff"
CUSTOMER_MISMATCH_BEHAVIOUR = "handoff"

# helpdesk_set_status enum, exactly as the tool spells it.
STATUS_VALUES = ("open", "pending", "solved", "closed")
# A ticket in either of these states is handed to a person (safe course: the
# stated rule says nothing about re-opening a finished ticket).
TERMINAL_STATUSES = ("solved", "closed")
STATUS_AFTER_REFUND = "pending"       # submitted, awaiting refund.settled
STATUS_AFTER_NO_MONEY = "solved"      # a question/complaint answered
STATUS_AFTER_CLARIFY = "pending"      # waiting for the customer
# CONTRACT.md: a refund.settled event needs nothing more unless mold.json says
# so.  mold.json says nothing, so no status change is made on settlement.
STATUS_AFTER_SETTLEMENT = None

# ---------------------------------------------------------------------------
# Approval and team chat

# No approval threshold, approver, or channel was stated by this client.
APPROVAL_REQUIRED = False
APPROVAL_THRESHOLD_CENTS = None
APPROVAL_CHANNEL = None
APPROVAL_RULE = None
# No team chat channel was named; never invent one.
TEAM_CHAT_CHANNEL = None

# ---------------------------------------------------------------------------
# Other policy facts the client never stated (therefore not invented)

NON_REFUNDABLE_ITEMS = ()
REFUND_TIME_LIMIT_DAYS = None
SHIPPING_REFUNDABLE = None
SPECIAL_CUSTOMER_TREATMENTS = {}
SCHEDULED_JOBS = {}  # no job was described

# ---------------------------------------------------------------------------
# Delivery mechanics that come from CONTRACT.md, not from the client

DEFAULT_DEADLINE_SECONDS = 60.0
RETRY_DEADLINE_FRACTION = 0.5  # retry for up to half the delivery deadline
RETRY_INITIAL_SECONDS = 0.5
RETRY_MAXIMUM_SECONDS = 8.0
BACKGROUND_RETRY_SECONDS = 2.0

# Money can only move through a card refund to the original payment method.
REFUND_ACTION = "refund"
