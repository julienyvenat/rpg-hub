"""Structured events: allowlisted fields, no input values or exception messages.

Every line carries the context of the current action (`request_id`, `session_id`, `user_id`) and goes through a
secret-pattern filter before being written; outgoing httpx calls carry the action's `X-Request-ID`
(rpg-platform `docs/conventions-inter-services.md`, « Contexte d'une action et propagation »).
The final lines are also kept in a ring of 5 000 that the health collector reads (« Point de santé enrichi », lot 1).
"""
from __future__ import annotations

from collections import deque
from datetime import datetime, timezone
from contextvars import ContextVar
import json
import logging
from logging.config import dictConfig
import re
import threading
import time
from uuid import uuid4

LOGGER = logging.getLogger("rpg.hub")
# One mutable dict per action: values bound in a worker thread or a child task stay visible to the request log.
CONTEXT: ContextVar[dict | None] = ContextVar("hub_log_context", default=None)
CONTEXT_FIELDS = ("request_id", "session_id", "user_id")

_SECRET = re.compile(
    r"(?P<pair>(?i:password|passwd|secret|token|api[_-]?key)\\?\"?\s*[=:]\s*\\?\"?)[^\s\"\\&,;}]+"
    r"|(?i:bearer)\s+[\w.~+/=-]+"
    r"|eyJ[\w-]{4,}\.[\w-]{4,}\.[\w-]*"
    r"|sk-(?:ant-|or-)?[\w-]{8,}"
    r"|AIza[\w-]{20,}"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)"
    r"|(?P<scheme>://)[^/\s:@\"]+:[^/\s@\"]+@"
    r"|(?P<sig>[?&](?i:sig|signature|x-amz-signature)=)[^&\s\"]+", re.S)
# Words without which no pattern can match: most lines skip the regular expression.
_TRIGGERS = ("passw", "secret", "token", "api_key", "api-key", "apikey", "bearer", "eyj", "sk-", "aiza", "private key", "://", "sig=", "signature=")


def redact(text: str) -> str:
    """Safety net: replace known secret shapes (keys, tokens, passwords, signed URLs) by `[redacted]`."""
    lowered = text.lower()
    if not any(word in lowered for word in _TRIGGERS):
        return text
    def mask(match):
        prefix = match.group("pair") or match.group("scheme") or match.group("sig") or ""
        return prefix + "[redacted]" + ("@" if match.group("scheme") else "")
    return _SECRET.sub(mask, text)


def begin(request_id: str):
    """Open the context of one action (HTTP request, MCP tool); returns the reset token."""
    return CONTEXT.set({"request_id": request_id})


def bind(**fields) -> None:
    """Add `session_id` / `user_id` to the current action, if any."""
    context = CONTEXT.get()
    if context is not None:
        context.update({key: str(value) for key, value in fields.items() if key in CONTEXT_FIELDS and value})


def current_request_id() -> str | None:
    return (CONTEXT.get() or {}).get("request_id")


def utc_iso(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


# Démarrage du processus (dernier redémarrage), rendu par /healthz.
STARTED_AT = utc_iso(time.time())


class LogRing:
    """Last log lines of the process, as written (already filtered), each with an increasing `seq`."""

    def __init__(self, size: int = 5000):
        self.instance = str(uuid4())
        self._lines: deque = deque(maxlen=size)
        self._seq = 0
        self._lock = threading.Lock()

    def append(self, line: str) -> None:
        with self._lock:
            self._seq += 1
            self._lines.append((self._seq, line))

    def read(self, after: int, limit: int) -> str:
        """JSON body of a page, built by splicing the stored lines: nothing is decoded nor re-encoded."""
        with self._lock:
            oldest = self._lines[0][0] if self._lines else self._seq + 1
            picked = [item for item in self._lines if item[0] > after][:limit]
        lines = ",".join('{"seq":%d,%s' % (seq, line[1:]) for seq, line in picked)
        return '{"instance":%s,"next":%d,"lost":%d,"lines":[%s]}' % (
            json.dumps(self.instance), picked[-1][0] if picked else after, max(0, oldest - after - 1), lines)


RING = LogRing()


class JsonFormatter(logging.Formatter):
    def format(self, record):
        event = getattr(record, "event", None) if record.name == "rpg.hub" else None
        event = event if event in ("http_request", "mcp_tool", "service_client_registered") else "library_event"
        message = {"http_request":"HTTP request completed","mcp_tool":"MCP invocation completed","service_client_registered":"Service client registered"}.get(event,"Library event")
        fields = {"timestamp": utc_iso(record.created),
                  "level": record.levelname, "service": "rpg-hub", "event": event, "message": message}
        fields.update(CONTEXT.get() or {})
        if record.name == "rpg.hub":
            for key in ("request_id", "method", "route", "status", "duration_ms", "tool",
                        "client", "via", "client_created", "secret_rotated", "all_campaigns", "global_membership", "campaign_count"):
                if hasattr(record, key):
                    fields[key] = getattr(record, key)
        line = redact(json.dumps(fields, ensure_ascii=False))
        # Anneau de la page santé : une fois par événement (plusieurs gestionnaires possibles), sans les accès à /healthz.
        if not getattr(record, "rpg_ring", False):
            record.rpg_ring = True
            if not getattr(record, "health_probe", False):
                RING.append(line)
        return line


# Set `request.extensions[NO_REQUEST_ID] = True` (or `extensions=` on the call) for a third-party provider.
NO_REQUEST_ID = "rpg_no_request_id"


def propagate_request_id() -> None:
    """Every httpx call (REST clients, and httpx2 used by the MCP client of the SDK) made during an action carries
    its `X-Request-ID`, unless the caller already set one."""
    import importlib

    classes = []
    for name in ("httpx", "httpx2"):
        try:
            module = importlib.import_module(name)
        except ImportError:
            continue
        classes += [module.Client, module.AsyncClient]
    for cls in classes:
        send = cls.send
        if getattr(send, "_rpg_hub_request_id", False):
            continue

        def wrapper(self, request, *args, _send=send, **kwargs):
            ident = current_request_id()
            if ident and "x-request-id" not in request.headers and not request.extensions.get(NO_REQUEST_ID):
                request.headers["X-Request-ID"] = ident
            return _send(self, request, *args, **kwargs)
        wrapper._rpg_hub_request_id = True
        cls.send = wrapper


LOG_CONFIG = {
    "version": 1, "disable_existing_loggers": False,
    "formatters": {"json": {"()": JsonFormatter}},
    "handlers": {"stderr": {"class": "logging.StreamHandler", "stream": "ext://sys.stderr", "formatter": "json"}},
    "root": {"level": "INFO", "handlers": ["stderr"]},
    "loggers": {name: {"handlers": [], "propagate": True, "level": "INFO"}
                for name in ("rpg.hub", "uvicorn", "uvicorn.error", "uvicorn.access", "mcp", "httpx")},
}


def configure_logging():
    dictConfig(LOG_CONFIG)
    propagate_request_id()
