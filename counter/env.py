"""Environment and startup configuration.

A delivered app must never hold the factory's own credentials.  The harness
refuses to start when either factory secret is present, before it binds a port or
prints the banner.
"""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass
from typing import Mapping, Optional


FACTORY_SECRETS = ("FACTORY_TOKEN", "REGISTRATION_SECRET")
LOOPBACK = ("127.0.0.1", "::1", "localhost")


class EnvError(Exception):
    """The process must not start with this environment."""


@dataclass(frozen=True)
class Env:
    app_token: str
    world_url: Optional[str]
    bind: str
    port: int
    state_path: str
    deadline_seconds: float
    retry_budget_seconds: Optional[float] = None
    world_token: Optional[str] = None

    @property
    def token(self) -> str:
        return self.world_token or self.app_token


# A readable alias for callers and tests that prefer the noun "config".
Config = Env


def refuse_factory_secrets(environ: Optional[Mapping[str, str]] = None) -> None:
    source = os.environ if environ is None else environ
    for name in FACTORY_SECRETS:
        if source.get(name):
            raise EnvError(
                "refusing to start with factory secret %s in the environment" % name
            )


def _state_path(source: Mapping[str, str], world_url: Optional[str]) -> str:
    explicit = source.get("STATE_PATH") or source.get("STATE_DB") or source.get("COUNTER_STATE")
    if explicit:
        return explicit
    # Keep state inside the delivery directory.  When the world endpoint is
    # known use a stable suffix for it, so a restarted process (same world) keeps
    # its effects while a fresh practice world starts clean.
    suffix = ""
    if world_url:
        suffix = "-" + hashlib.sha256(world_url.encode("utf-8")).hexdigest()[:12]
    return os.path.join(os.getcwd(), ".counter-state%s.sqlite3" % suffix)


def _deadline(source: Mapping[str, str]) -> float:
    for name in ("DELIVERY_DEADLINE_SECONDS", "DELIVERY_DEADLINE", "DEADLINE_SECONDS"):
        raw = source.get(name)
        if raw in (None, ""):
            continue
        try:
            value = float(raw)
        except (TypeError, ValueError):
            continue
        if value > 0:
            return value
    return 60.0


def load_env(environ: Optional[Mapping[str, str]] = None) -> Env:
    source = dict(os.environ if environ is None else environ)
    refuse_factory_secrets(source)

    app_token = source.get("APP_TOKEN") or source.get("COUNTER_APP_TOKEN")
    if not app_token:
        raise EnvError("APP_TOKEN is required")

    bind = source.get("BIND") or "127.0.0.1"
    if bind not in LOOPBACK:
        # The harness only ever accepts a loopback listener.
        raise EnvError("refusing to bind outside loopback: %s" % bind)

    raw_port = source.get("PORT") or "8080"
    try:
        port = int(raw_port)
    except (TypeError, ValueError) as exc:
        raise EnvError("PORT must be an integer: %r" % raw_port) from exc
    if port < 0 or port > 65535:
        raise EnvError("PORT is outside the valid range: %s" % port)

    world_url = source.get("WORLD_MCP_URL") or source.get("WORLD_URL") or None
    world_token = source.get("WORLD_TOKEN") or source.get("WORLD_APP_TOKEN") or None

    retry_budget = None
    raw_budget = source.get("RETRY_BUDGET_SECONDS")
    if raw_budget:
        try:
            retry_budget = float(raw_budget)
        except (TypeError, ValueError):
            retry_budget = None

    return Env(
        app_token=app_token,
        world_url=world_url,
        bind=bind,
        port=port,
        state_path=_state_path(source, world_url),
        deadline_seconds=_deadline(source),
        retry_budget_seconds=retry_budget,
        world_token=world_token,
    )
