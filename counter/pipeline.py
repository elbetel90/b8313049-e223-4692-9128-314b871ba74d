"""Wire one delivery end to end."""

from __future__ import annotations

import sys
import threading
import time
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from counter import kinds
from counter.env import Env
from counter.retry import Outage, call_with_retry
from counter.store import Store
from counter.world import ToolError, WorldClient, WorldError

from rules import events, jobs, outcome, policy, ticket as ticket_rules
from rules.fields import as_id, first_value


def _log(message: str) -> None:
    try:
        print(message, file=sys.stderr, flush=True)
    except Exception:
        pass


def _deadline_seconds(delivery: Dict[str, Any], config: Env) -> float:
    for key in ("deadline_seconds", "deadline", "timeout_seconds", "timeout"):
        raw = delivery.get(key)
        if raw is None:
            continue
        if isinstance(raw, (int, float)) and not isinstance(raw, bool) and raw > 0:
            return float(raw)
        if isinstance(raw, str):
            try:
                value = float(raw)
            except ValueError:
                value = None
            if value is not None and value > 0:
                return value
            # An ISO deadline is relative to the delivery's virtual clock.
            try:
                deadline = datetime.fromisoformat(raw.replace("Z", "+00:00"))
                now = delivery.get("virtual_now")
                if now:
                    current = datetime.fromisoformat(str(now).replace("Z", "+00:00"))
                    seconds = (deadline - current).total_seconds()
                    if seconds > 0:
                        return seconds
            except (TypeError, ValueError):
                pass
    return float(config.deadline_seconds or policy.DEFAULT_DEADLINE_SECONDS)


class TicketRunner:
    def __init__(self, app: "App"):
        self.app = app
        self._guard = threading.RLock()
        self._active = set()

    def _state_key(self, ticket_id: str) -> str:
        return "ticket:%s:outcome" % ticket_id

    def _load(self, ticket_id: str) -> Optional[outcome.Outcome]:
        saved = self.app.store.get_state(self._state_key(ticket_id))
        if not isinstance(saved, dict) or not saved.get("status"):
            return None
        return outcome.Outcome(
            status=saved.get("status", outcome.HANDLED),
            summary=saved.get("summary", ""),
            ticket_id=saved.get("ticket_id") or ticket_id,
            action=saved.get("action", ""),
            amount_cents=saved.get("amount_cents"),
            rules=tuple(saved.get("rules") or ()),
        )

    def _save(self, ticket_id: str, result: outcome.Outcome) -> None:
        if result.status != outcome.HANDLED:
            return
        record = {
            "status": result.status,
            "summary": result.summary,
            "ticket_id": result.ticket_id or ticket_id,
            "action": result.action,
            "amount_cents": result.amount_cents,
            "rules": list(result.rules),
        }
        self.app.store.put_state(self._state_key(ticket_id), record)
        if result.ticket_id and result.ticket_id != ticket_id:
            self.app.store.put_state(self._state_key(result.ticket_id), record)

    def _budget(self, deadline: float) -> float:
        if self.app.config.retry_budget_seconds is not None:
            return max(0.05, float(self.app.config.retry_budget_seconds))
        return max(0.05, deadline * 0.5)

    def _background_budget(self) -> float:
        if self.app.config.retry_budget_seconds is not None:
            return max(0.05, float(self.app.config.retry_budget_seconds))
        return max(5.0, float(self.app.config.deadline_seconds or 60.0) * 0.5)

    def run(self, ticket_id: str, deadline: float,
            order_hint: Optional[str] = None) -> outcome.Outcome:
        if order_hint:
            self.app.store.put_state("ticket:%s:order_hint" % ticket_id, order_hint)
        with self._guard:
            saved = self._load(ticket_id)
            if saved is not None:
                return saved
            if ticket_id in self._active:
                return outcome.deferred_outcome(
                    ticket_id, "this ticket is already being handled"
                )
            self._active.add(ticket_id)

        try:
            result = ticket_rules.process_ticket(
                self.app, ticket_id, self._budget(deadline), order_hint=order_hint,
            )
        except Outage as exc:
            with self._guard:
                self._active.discard(ticket_id)
            self.app.store.put_state("ticket:%s:phase" % ticket_id, "deferred")
            self._start_background(ticket_id)
            return outcome.deferred_outcome(ticket_id, str(exc))
        except WorldError as exc:
            with self._guard:
                self._active.discard(ticket_id)
            result = outcome.handoff_outcome(
                ticket_id, "the world refused a call (%s), so no money moved" % exc,
            )
        except Exception as exc:  # keep the delivery answerable
            with self._guard:
                self._active.discard(ticket_id)
            _log("ticket %s failed: %r" % (ticket_id, exc))
            result = outcome.handoff_outcome(
                ticket_id, "the app could not complete the ticket safely; a person must continue",
            )

        with self._guard:
            self._active.discard(ticket_id)
            self._save(ticket_id, result)
        return result

    def _start_background(self, ticket_id: str) -> None:
        thread = threading.Thread(
            target=self._background, args=(ticket_id,),
            name="ticket-%s" % ticket_id, daemon=True,
        )
        thread.start()

    def _background(self, ticket_id: str) -> None:
        with self._guard:
            if ticket_id in self._active:
                return
            self._active.add(ticket_id)
        delay = max(0.2, policy.BACKGROUND_RETRY_SECONDS)
        while True:
            try:
                result = ticket_rules.process_ticket(
                    self.app, ticket_id, self._background_budget(),
                )
            except Outage as exc:
                _log("ticket %s still deferred: %s" % (ticket_id, exc))
                time.sleep(delay)
                delay = min(delay * 2.0, 30.0)
                continue
            except Exception as exc:
                _log("ticket %s background retry failed: %r" % (ticket_id, exc))
                time.sleep(delay)
                delay = min(delay * 2.0, 30.0)
                continue
            with self._guard:
                self._active.discard(ticket_id)
                self._save(ticket_id, result)
                if result.status == outcome.DEFERRED:
                    self.app.store.put_state("ticket:%s:phase" % ticket_id, "deferred")
                else:
                    self.app.store.put_state("ticket:%s:phase" % ticket_id, "done")
            return


class App:
    def __init__(self, config: Env, world: Any = None, store: Store = None):
        self.config = config
        self.store = store or self._make_store(config)
        self.world = world
        self.world_error: Optional[str] = None
        if self.world is None and config.world_url:
            try:
                self.world = WorldClient(config.world_url, config.token)
            except WorldError as exc:
                self.world_error = str(exc)
        self.runner = TicketRunner(self)

    @staticmethod
    def _make_store(config: Env) -> Store:
        try:
            return Store(config.state_path)
        except Exception as exc:
            _log("could not open state at %s (%r); using memory" % (config.state_path, exc))
            return Store()

    def call(self, name: str, arguments: dict, budget: Optional[float] = None) -> Any:
        if self.world is None:
            raise WorldError(self.world_error or "WORLD_MCP_URL is not configured")
        if budget is None:
            budget = self.config.retry_budget_seconds
            if budget is None:
                budget = max(0.05, self.config.deadline_seconds * 0.5)
        return call_with_retry(
            self.world, name, arguments, budget,
            initial_delay=policy.RETRY_INITIAL_SECONDS,
            maximum_delay=policy.RETRY_MAXIMUM_SECONDS,
        )

    # -- deliveries ------------------------------------------------------
    def handle_delivery(self, delivery: Any) -> Dict[str, Any]:
        if not isinstance(delivery, dict):
            return {"request_id": None, "status": outcome.REJECTED,
                    "summary": "delivery body must be an object"}
        request_id = delivery.get("request_id")
        kind = delivery.get("kind")
        payload = delivery.get("payload")
        if not isinstance(payload, dict):
            payload = {}

        category = kinds.classify(kind)
        if category == kinds.TICKET:
            ticket_id = self._ticket_id(payload)
            if not ticket_id:
                # The harness's health/smoke delivery carries no ticket.  It is
                # declined without touching the world.
                return {"request_id": request_id, "status": outcome.HANDLED,
                        "summary": "decline"}
            order_hint = as_id(first_value([payload], ("order_id", "order")))
            deadline = _deadline_seconds(delivery, self.config)
            result = self.runner.run(ticket_id, deadline, order_hint=order_hint)
        elif category == kinds.EVENT:
            budget = max(0.05, _deadline_seconds(delivery, self.config) * 0.5)
            if self.config.retry_budget_seconds is not None:
                budget = max(0.05, float(self.config.retry_budget_seconds))
            try:
                result = events.handle(self, payload, budget=budget)
            except Outage as exc:
                self._start_event_background(payload)
                result = outcome.deferred_outcome(None, str(exc))
            except WorldError as exc:
                result = outcome.note_outcome(
                    "event acknowledged, but the world refused a call: %s" % exc
                )
            except Exception as exc:
                _log("webhook failed: %r" % (exc,))
                result = outcome.note_outcome(
                    "event acknowledged with an internal error; nothing unsafe was done"
                )
        elif category == kinds.SCHEDULE:
            result = jobs.handle(kind, payload, self, budget=None)
        else:
            return {"request_id": request_id, "status": outcome.REJECTED,
                    "summary": "unknown kind: %s" % (kind,)}

        return result.as_delivery(request_id)

    def _ticket_id(self, payload: Dict[str, Any]) -> Optional[str]:
        value = first_value([payload], ("ticket_id", "id", "ticket"))
        identifier = as_id(value)
        if not identifier or len(identifier) > 200:
            return None
        return identifier

    def _start_event_background(self, payload: Dict[str, Any]) -> None:
        def worker() -> None:
            delay = max(0.2, policy.BACKGROUND_RETRY_SECONDS)
            while True:
                try:
                    events.handle(self, payload, budget=max(5.0, self.config.deadline_seconds * 0.5))
                    return
                except Outage as exc:
                    _log("webhook still deferred: %s" % exc)
                except Exception as exc:
                    _log("webhook background retry failed: %r" % (exc,))
                time.sleep(delay)
                delay = min(delay * 2.0, 30.0)

        threading.Thread(target=worker, name="webhook", daemon=True).start()

    # Small aliases used by tests and by future embedders.
    handle = handle_delivery


# The pipeline is the app for this delivery.
Pipeline = App
