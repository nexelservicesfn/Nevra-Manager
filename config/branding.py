from __future__ import annotations
import os


def _parse_color(val: str | None) -> int:
    if not val:
        return 0xFAF9F6
    s = val.strip()
    if s.startswith("#"):
        s = s[1:]
    if s.startswith("0x"):
        s = s[2:]
    try:
        return int(s, 16)
    except Exception:
        try:
            return int(val)
        except Exception:
            return 0xFAF9F6


BRAND_NAME = os.getenv("BRAND_NAME", "Nevra 3X")
EMBED_COLOR = _parse_color(os.getenv("EMBED_COLOR", None))
FOOTER_TEXT = os.getenv("FOOTER_TEXT", "Nevra 3X")
