"""Shared configuration exports used by Vandal Manager cogs."""
from __future__ import annotations

import os


def _guild_id() -> int:
    raw = os.getenv("MAIN_GUILD_ID") or os.getenv("GUILD_ID") or "0"
    try:
        return int(raw)
    except (TypeError, ValueError):
        return 0


# Guild-scoped commands are registered to the configured main server.
GUILD = _guild_id()
