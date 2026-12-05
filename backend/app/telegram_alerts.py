"""Telegram control center rules: per-category switches, rate limits and redaction.

Pure logic only (no network). The worker asks `allow_alert` before sending and
passes every outgoing alert through `redact` so keys and tokens never leave the laptop.
"""
from __future__ import annotations

import json
import re
import time
from typing import Any

CATEGORIES: dict[str, dict[str, Any]] = {
    "SIGNAL":        {"label": "New signals",            "default": True,  "min_interval": 60},
    "SCANNER_ERROR": {"label": "Scanner failures",       "default": True,  "min_interval": 900},
    "AI_QUOTA":      {"label": "AI quota / key alerts",  "default": True,  "min_interval": 3600},
    "LIFECYCLE":     {"label": "Startup / shutdown",     "default": False, "min_interval": 0},
    "REPORT":        {"label": "Scheduled reports",      "default": True,  "min_interval": 300},
}

_SECRET_PATTERNS = [
    re.compile(r"sk-[A-Za-z0-9_\-]{8,}"),            # OpenAI-style keys
    re.compile(r"AIza[0-9A-Za-z_\-]{20,}"),          # Google API keys
    re.compile(r"\b\d{6,12}:[A-Za-z0-9_\-]{30,}\b"),  # Telegram bot tokens
    re.compile(r"(?i)(api[_-]?key|secret|token)\s*[=:]\s*\S+"),
]


def redact(text: str) -> str:
    """Remove anything that looks like a credential before it is sent to Telegram."""
    out = str(text)
    for pattern in _SECRET_PATTERNS:
        out = pattern.sub("[redacted]", out)
    return out


def parse_settings(raw: str | None) -> dict[str, bool]:
    """Per-category on/off flags; unknown categories are ignored, missing ones use defaults."""
    try:
        data = json.loads(raw or "{}")
    except (TypeError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    return {
        key: (bool(data[key]) if key in data and isinstance(data[key], bool) else spec["default"])
        for key, spec in CATEGORIES.items()
    }


def dump_settings(flags: dict[str, bool]) -> str:
    return json.dumps({k: bool(flags.get(k, CATEGORIES[k]["default"])) for k in CATEGORIES}, sort_keys=True)


class AlertLimiter:
    """In-memory per-category rate limiter. Resets on process restart, which is acceptable for alerts."""

    def __init__(self, clock=time.monotonic) -> None:
        self._clock = clock
        self._last: dict[str, float] = {}

    def allow(self, category: str, flags: dict[str, bool]) -> bool:
        if category not in CATEGORIES or not flags.get(category, False):
            return False
        now = self._clock()
        interval = CATEGORIES[category]["min_interval"]
        last = self._last.get(category)
        if last is not None and now - last < interval:
            return False
        self._last[category] = now
        return True


def scanner_error_message(symbol: str, error_kind: str) -> str:
    return redact(
        f"QUANTNEX · SCANNER FAILURE · {symbol}\n"
        f"Reason: {error_kind}. The scanner will retry on the next cycle.\n"
        "No order is placed."
    )


def quota_message(provider: str, error_kind: str) -> str:
    return redact(
        f"QUANTNEX · AI ALERT · {provider}\n"
        f"Status: {error_kind}. Check the provider's billing page; keys are never sent here."
    )
