"""What the GUI's table shows for each row. No pywebview import, so it's testable."""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable
from datetime import datetime
from typing import Any

from humble_bundle_keys.expiry import KEYLESS, UNREVEALED, key_status, parse_deadline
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
    # A keyless game can't be revealed, but it can still pass its redeem-by
    # date, so Expiring soon keeps it (with a Redeem on Humble link instead).
    if deadline is not None and status in (UNREVEALED, KEYLESS) and deadline > now:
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


def copy_labels(rows: list[GameKey]) -> dict[int, str]:
    """{index: "copy 1 of 2"} for rows that share a title, store and bundle.

    Humble sometimes lists one game twice in one bundle (a second copy, or a
    gift). Each is its own entry with its own key. Copies are numbered in
    order of their library URL, so the numbers stay the same each time the
    CSV is opened.
    """
    groups: dict[tuple[str, str, str], list[int]] = defaultdict(list)
    for i, row in enumerate(rows):
        groups[(row.game_title.casefold(), row.platform, row.bundle_name)].append(i)
    labels: dict[int, str] = {}
    for members in groups.values():
        if len(members) < 2:
            continue
        members.sort(key=lambda i: rows[i].humble_url)
        for n, i in enumerate(members, 1):
            labels[i] = f"copy {n} of {len(members)}"
    return labels


def table_json(rows: Iterable[GameKey], now: datetime) -> list[dict[str, Any]]:
    """row_json for every row, with "copy" set on copies of the same game."""
    rows = list(rows)
    out = [row_json(row, now) for row in rows]
    for i, label in copy_labels(rows).items():
        out[i]["copy"] = label
    return out
