"""The world: a Streamable-HTTP MCP client, and the three-layer result unwrapper.

Every world call answers in the factory form::

    {"ok": true, "error": null, "grade": null,
     "data": {"status": "ok", "replayed": false, "tool": ..., "response": ...}}

A business refusal is still ``ok: true`` with ``data.status == "error"`` and a
response of ``{"error": <code>}``.  An outage is that with
``service_unavailable``; it is a retryable :class:`ToolError` rather than data.
"""

from __future__ import annotations

import itertools
import json
import threading
import urllib.error
import urllib.request
from typing import Any, Callable, Dict, Optional, Tuple


class WorldError(Exception):
    """The world door could not be used (bad URL, protocol fault, HTTP 4xx)."""


class ToolError(Exception):
    """A retryable outage or transport failure from the world."""

    def __init__(self, status: int = 503, code: Any = None, message: Optional[str] = None):
        self.status = int(status)
        self.code = code
        self.message = message or str(code or self.status)
        super().__init__("%s (%s)" % (self.message, self.status))


_REFUSED = "refused"
_OUTAGE_CODES = {"service_unavailable", "unavailable", "temporarily_unavailable"}


def _error_code(error: Any) -> Any:
    if isinstance(error, dict):
        if error.get("code") is not None:
            return error.get("code")
        if error.get("error") is not None:
            return _error_code(error.get("error"))
        return error.get("message")
    return error


def _error_status(error: Any, fallback: Any = None) -> Any:
    if isinstance(error, dict):
        if error.get("status") is not None:
            return error.get("status")
        if "error" in error:
            return _error_status(error.get("error"), fallback)
    return fallback


def _raise_if_outage(code: Any, status: Any = None) -> None:
    if status is not None:
        try:
            if int(status) == 503:
                raise ToolError(503, code)
        except (TypeError, ValueError):
            pass
    if isinstance(code, str) and code in _OUTAGE_CODES:
        raise ToolError(503, code)


def unwrap(value: Any) -> Any:
    """Return the inner result, flattening any number of world layers.

    * a call record (``data.status``/``data.response``) is unwrapped;
    * a business refusal comes back as ``{"refused": True, "error": <code>}``;
    * an outage raises :class:`ToolError` with status 503;
    * lists and ordinary result dictionaries are returned untouched.
    """

    if isinstance(value, dict) and value.get(_REFUSED) is True:
        return value

    if not isinstance(value, dict):
        return value

    # A bare error object such as {"error": "service_unavailable", "status": 503}.
    if "ok" not in value and "data" not in value and "error" in value:
        code = _error_code(value.get("error"))
        status = _error_status(value.get("error"), value.get("status"))
        _raise_if_outage(code, status)
        return {"refused": True, "error": code, "response": value}

    if value.get("ok") is False:
        code = _error_code(value.get("error"))
        status = _error_status(value.get("error"), value.get("status"))
        _raise_if_outage(code, status)
        return {"refused": True, "error": code, "response": value}

    if value.get("ok") is True:
        data = value.get("data")
        if isinstance(data, dict) and "response" in data and "status" in data:
            status = data.get("status")
            response = data.get("response")
            if status == "error":
                code = _error_code(response)
                inner_status = _error_status(response)
                _raise_if_outage(code, inner_status)
                return {"refused": True, "error": code, "response": response}
            return unwrap(response)
        if "data" in value:
            return unwrap(data)
        return {}

    return value


# ---------------------------------------------------------------------------
# MCP transport


class _SessionLost(Exception):
    pass


_SESSIONS: Dict[Tuple[str, str], str] = {}
_SESSION_LOCK = threading.RLock()
_IDS = itertools.count(1)
_PROTOCOL = "2025-06-18"


def _next_id() -> int:
    return next(_IDS)


def _post(url: str, token: str, message: dict, session: Optional[str] = None,
          timeout: float = 20.0) -> Tuple[int, Any, bytes]:
    data = json.dumps(message).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "Authorization": "Bearer " + token,
        "MCP-Protocol-Version": _PROTOCOL,
    }
    if session:
        headers["Mcp-Session-Id"] = session
    request = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        response = urllib.request.urlopen(request, timeout=timeout)
        return response.getcode(), response.headers, response.read()
    except urllib.error.HTTPError as exc:
        raw = b""
        try:
            raw = exc.read()
        except Exception:
            pass
        if exc.code in (408, 429, 500, 502, 503, 504):
            raise ToolError(exc.code, "http_%s" % exc.code) from exc
        if exc.code in (400, 404, 410) and session:
            raise _SessionLost() from exc
        raise WorldError("world answered HTTP %s" % exc.code) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        # Network reachability is an outage: retry the same call/key.
        raise ToolError(503, "transport_unavailable", str(exc)) from exc


def _decode_body(raw: bytes, headers: Any) -> Any:
    text = raw.decode("utf-8", "replace").strip()
    if not text:
        return None
    content_type = ""
    try:
        content_type = headers.get("Content-Type", "") or ""
    except Exception:
        pass
    looks_sse = "text/event-stream" in content_type.lower() or text.startswith("event:") or "\ndata:" in text
    if looks_sse:
        events = []
        for block in text.replace("\r\n", "\n").split("\n\n"):
            lines = []
            for line in block.split("\n"):
                if line.startswith("data:"):
                    lines.append(line[5:].lstrip())
            if lines:
                payload = "\n".join(lines)
                try:
                    events.append(json.loads(payload))
                except ValueError:
                    continue
        if not events:
            raise WorldError("empty event stream")
        return events[-1]
    try:
        return json.loads(text)
    except ValueError as exc:
        raise WorldError("world did not answer JSON") from exc


def _session_for(url: str, token: str, force: bool = False) -> Optional[str]:
    key = (url, token)
    with _SESSION_LOCK:
        if force:
            _SESSIONS.pop(key, None)
        if key in _SESSIONS:
            return _SESSIONS[key]

        message = {
            "jsonrpc": "2.0",
            "id": _next_id(),
            "method": "initialize",
            "params": {
                "protocolVersion": _PROTOCOL,
                "capabilities": {},
                "clientInfo": {"name": "counter", "version": "1.0"},
            },
        }
        status, headers, raw = _post(url, token, message)
        body = _decode_body(raw, headers)
        session = None
        try:
            session = headers.get("Mcp-Session-Id")
        except Exception:
            session = None
        if not session and isinstance(body, dict):
            result = body.get("result") or {}
            session = result.get("sessionId") or result.get("session_id")
        # Some practice doors answer initialize with a normal result and no
        # session.  That is usable; calls simply carry no session header.
        _SESSIONS[key] = session or ""
        try:
            _post(url, token, {"jsonrpc": "2.0", "method": "notifications/initialized"},
                  session=session or None)
        except (WorldError, _SessionLost):
            # A notification failure is not enough to abandon a usable session.
            pass
        return _SESSIONS[key] or None


def _result_value(result: Any) -> Any:
    if not isinstance(result, dict):
        return unwrap(result)

    content = result.get("content")
    if isinstance(content, list):
        for item in content:
            if not isinstance(item, dict):
                continue
            text = item.get("text")
            if text is None and isinstance(item.get("resource"), dict):
                text = item["resource"].get("text")
            if text is None:
                continue
            if not isinstance(text, str):
                return unwrap(text)
            try:
                return unwrap(json.loads(text))
            except ValueError:
                return text

    if "structuredContent" in result:
        return unwrap(result["structuredContent"])
    if "tool" in result and "response" in result:
        return unwrap(result)
    return unwrap(result)


def mcp_transport(url: str, token: str, name: str, args: Optional[dict] = None) -> Any:
    """Call one MCP tool over Streamable HTTP and return its unwrapped result."""

    arguments = args or {}
    for attempt in (0, 1):
        try:
            session = _session_for(url, token, force=attempt > 0)
        except _SessionLost:
            if attempt:
                raise WorldError("world kept losing the MCP session")
            continue

        message = {
            "jsonrpc": "2.0",
            "id": _next_id(),
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        }
        try:
            status, headers, raw = _post(url, token, message, session=session)
        except _SessionLost:
            if attempt:
                raise WorldError("world kept losing the MCP session")
            continue

        body = _decode_body(raw, headers)
        if isinstance(body, dict) and body.get("error"):
            error = body["error"]
            code = error.get("code") if isinstance(error, dict) else error
            message_text = error.get("message") if isinstance(error, dict) else str(error)
            if code in (503, -32000) or "unavailable" in str(message_text).lower():
                raise ToolError(503, code, message_text)
            raise WorldError("world JSON-RPC error: %s" % message_text)
        if not isinstance(body, dict) or "result" not in body:
            raise WorldError("world answered without a JSON-RPC result")
        return _result_value(body.get("result"))

    raise WorldError("world could not complete the call")


class WorldClient:
    """A small client around the transport, with the URL policy in one place."""

    def __init__(self, url: str, token: str,
                 transport: Optional[Callable[[str, str, str, dict], Any]] = None,
                 timeout: float = 20.0):
        if not url or not str(url).lower().startswith("https://"):
            raise WorldError("WORLD_MCP_URL must be https")
        self.url = url
        self.token = token
        self._transport = transport or mcp_transport
        self.timeout = timeout

    def call(self, name: str, args: Optional[dict] = None) -> Any:
        return self._transport(self.url, self.token, name, args or {})
