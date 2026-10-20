"""Structured events: allowlisted fields, no input values or exception messages."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
from logging.config import dictConfig

LOGGER = logging.getLogger("rpg.hub")


class JsonFormatter(logging.Formatter):
    def format(self, record):
        event = getattr(record, "event", None) if record.name == "rpg.hub" else None
        event = event if event in ("http_request", "mcp_tool", "service_client_registered") else "library_event"
        message = {"http_request":"HTTP request completed","mcp_tool":"MCP invocation completed","service_client_registered":"Service client registered"}.get(event,"Library event")
        fields = {"timestamp": datetime.fromtimestamp(record.created, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
                  "level": record.levelname, "service": "rpg-hub", "event": event, "message": message}
        if record.name == "rpg.hub":
            for key in ("request_id", "method", "route", "status", "duration_ms", "tool",
                        "client", "via", "client_created", "secret_rotated", "all_campaigns", "global_membership", "campaign_count"):
                if hasattr(record, key):
                    fields[key] = getattr(record, key)
        return json.dumps(fields, ensure_ascii=False)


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
