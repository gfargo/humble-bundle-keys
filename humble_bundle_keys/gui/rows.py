"""What the GUI's table shows for each row. No pywebview import, so it's testable."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from humble_bundle_keys.expiry import UNREVEALED, key_status, parse_deadline
from humble_bundle_keys.models import GameKey
from humble_bundle_keys.nextjs_choice import is_content_url

_CHOICE_MONTH = re.compile(
    r"\b(January|February|March|April|May|June|July|August|September|October|"
    r"November|December)\s+(\d{4})\s+Humble\s+(?:Choice|Monthly)",
    re.IGNORECASE,
)


def choice_slug(bundle_name: str) -> str | None:
    """'May 2025 Humble Choice' -> 'may-2025'."""
    m = _CHOICE_MONTH.search(bundle_name or "")
    return f"{m.group(1).lower()}-{m.group(2)}" if m else None


def row_json(row: GameKey, now: datetime) -> dict[str, Any]:
    status = key_status(row, now)
    deadline = parse_deadline(row.redemption_deadline)
    days_left = None
    if deadline is not None and status == UNREVEALED and deadline > now:
        days_left = (deadline - now).days
    return {
        "title": row.game_title,
        "platform": row.platform,
        "bundle": row.bundle_name,
        "status": status,
        "deadline": deadline.date().isoformat() if deadline else "",
        "days_left": days_left,
        "url": row.humble_url,
        "month": choice_slug(row.bundle_name) if status == UNREVEALED else None,
        # One key can be revealed by itself only from its own library page.
        "revealable": status == UNREVEALED and is_content_url(row.humble_url),
    }
