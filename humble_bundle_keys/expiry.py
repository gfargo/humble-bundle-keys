"""Reveal deadlines: read them, and find keys that are about to be lost.

Humble gives recent Humble Choice games a date by which the key must be
revealed (roughly 6 to 12 months after the month). After it the entry shows
"Key expired" and the key can no longer be revealed. Older keys have no date.

Deadlines arrive in whatever form the scraper saw them:

- ``2026-05-04T17:00:00.000Z`` from the redesigned library,
- ``Must be redeemed by January 6, 2027`` from the old API and keys page,
- ``Expired`` from the old API.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from humble_bundle_keys.models import GameKey

REVEALED = "revealed"
UNREVEALED = "unrevealed"
EXPIRED = "expired"
# Never revealed, and Humble's page for it says "page not found": Humble has
# withdrawn the entry, though the library list may still show it. Set by a
# reveal that found it gone; the next export, which re-reads the list, clears
# it (and a later reveal marks it again if it's still gone).
UNAVAILABLE = "unavailable"
# No key exists: Humble delivers the game straight to a linked store account
# ("Redeem on Epic Games", issue #43). Not revealable, but its redeem-by date
# still matters, so it stays in the expiry warnings.
KEYLESS = "keyless"

_MONTHS = {
    name: number
    for number, name in enumerate(
        [
            "january", "february", "march", "april", "may", "june",
            "july", "august", "september", "october", "november", "december",
        ],
        start=1,
    )
}
_MONTH_DAY_YEAR = re.compile(
    r"\b(" + "|".join(_MONTHS) + r")\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b",
    re.IGNORECASE,
)
_ISO = re.compile(r"\d{4}-\d{2}-\d{2}(?:[T ][\d:.]+)?(?:Z|[+-]\d{2}:?\d{2})?")


def parse_deadline(text: str) -> datetime | None:
    """Return the deadline as an aware UTC datetime, or None if there isn't one.

    A date without a time counts until the end of that day (UTC), so a key is
    never reported as expired before Humble would say so.
    """
    text = (text or "").strip()
    if not text:
        return None
    match = _ISO.search(text)
    if match:
        raw = match.group(0).replace("Z", "+00:00")
        try:
            value = datetime.fromisoformat(raw)
        except ValueError:
            value = None
        if value is not None:
            if "T" not in raw and " " not in raw:
                value = value.replace(hour=23, minute=59, second=59)
            if value.tzinfo is None:
                value = value.replace(tzinfo=timezone.utc)
            return value.astimezone(timezone.utc)
    match = _MONTH_DAY_YEAR.search(text)
    if match:
        month = _MONTHS[match.group(1).lower()]
        try:
            return datetime(
                int(match.group(3)), month, int(match.group(2)), 23, 59, 59,
                tzinfo=timezone.utc,
            )
        except ValueError:
            return None
    return None


def key_status(row: GameKey, now: datetime | None = None) -> str:
    """'revealed', 'expired' (never revealed, past its deadline), 'unavailable'
    (see UNAVAILABLE), 'keyless' (see KEYLESS) or 'unrevealed'.

    A revealed key stays 'revealed' after its deadline: the key is in the CSV.
    """
    if row.key:
        return REVEALED
    if row.key_status == EXPIRED or "expired" in (row.redemption_deadline or "").lower():
        return EXPIRED
    if row.key_status == UNAVAILABLE:
        return UNAVAILABLE
    deadline = parse_deadline(row.redemption_deadline)
    if deadline is not None and deadline <= (now or datetime.now(timezone.utc)):
        return EXPIRED
    if row.key_status == KEYLESS:
        return KEYLESS
    return UNREVEALED


@dataclass
class ExpiringKey:
    row: GameKey
    deadline: datetime

    def days_left(self, now: datetime) -> int:
        return max(0, (self.deadline - now).days)


def expiring_soon(
    rows: Iterable[GameKey], within_days: int, now: datetime | None = None
) -> list[ExpiringKey]:
    """Unrevealed and keyless entries whose deadline falls within ``within_days``,
    soonest first. A keyless one can't be revealed, but it can still be lost."""
    now = now or datetime.now(timezone.utc)
    horizon = now + timedelta(days=within_days)
    found = []
    for row in rows:
        if key_status(row, now) not in (UNREVEALED, KEYLESS):
            continue
        deadline = parse_deadline(row.redemption_deadline)
        if deadline is not None and now < deadline <= horizon:
            found.append(ExpiringKey(row, deadline))
    return sorted(found, key=lambda item: item.deadline)
