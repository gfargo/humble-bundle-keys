"""Store names as Humble writes them, mapped to the CSV's ``platform`` values."""

from __future__ import annotations

# Matched case-insensitively (callers lower-case the name first).
PLATFORMS = {
    "steam": "steam",
    "gog": "gog",
    "origin": "origin",
    "ea origin": "origin",
    "ea app": "origin",
    "uplay": "uplay",
    "ubisoft connect": "uplay",
    "epic games store": "epic",
    "epic": "epic",
    "battle.net": "battlenet",
    "battlenet": "battlenet",
    "rockstar": "rockstar",
    "xbox": "xbox",
    "ms store": "microsoft",
    "microsoft": "microsoft",
    "drm-free": "drmfree",
}
