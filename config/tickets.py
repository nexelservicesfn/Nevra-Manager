from __future__ import annotations

import json
import os
from typing import Any, Dict


def _env_int(name: str, default: int) -> int:
    v = os.getenv(name)
    if not v:
        return default
    try:
        return int(v)
    except Exception:
        return default


def _env_json(name: str, default: Dict[str, Any]) -> Dict[str, Any]:
    v = os.getenv(name)
    if not v:
        return default
    try:
        parsed = json.loads(v)
        if isinstance(parsed, dict):
            return parsed
    except Exception:
        pass
    return default


TICKET_PANEL_CHANNEL_ID = os.getenv("TICKET_PANEL_CHANNEL_ID")

INACTIVITY_HOURS = _env_int("INACTIVITY_HOURS", 24)

DEFAULT_SERVERS: Dict[str, Any] = {
    "EU": {"label": "EU", "emoji": "🇪🇺"},
}

SERVERS = _env_json("TICKET_SERVERS", DEFAULT_SERVERS)

DEFAULT_TICKET_TYPES: Dict[str, Any] = {
    "general": {
        "label": "📄 Ticket General",
        "description": "General questions or requests.",
    },
    "base": {
        "label": "🏠 Ticket Base",
        "description": "Base or area related issues.",
    },
    "zorp": {
        "label": "🌀 Ticket Zorp",
        "description": "Report a Zorp or decayed-base issue.",
    },
    "player_report": {
        "label": "🚨 Player Report",
        "description": "Report a player issue or rule violation.",
    },
    "shop": {
        "label": "💎 Ticket Shop",
        "description": "Store or purchase questions.",
    },
    "bug": {
        "label": "🐛 Ticket Bug",
        "description": "Bug or glitch reports.",
    },
}

# Keep deprecated ticket types out of the panel, including when TICKET_TYPES
# is supplied through the environment.
_REMOVED_TICKET_TYPES = {"clan", "raid", "bounty_raid", "bounty-raid", "purchase", "partnership", "stock_supplier"}

TICKET_TYPES = {
    key: value
    for key, value in _env_json("TICKET_TYPES", DEFAULT_TICKET_TYPES).items()
    if str(key).casefold() not in _REMOVED_TICKET_TYPES
}
