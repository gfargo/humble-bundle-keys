"""CSV export for Humble key extractions."""

from __future__ import annotations

import csv
import logging
import re
from collections.abc import Iterable
from pathlib import Path

from humble_bundle_keys.expiry import key_status
from humble_bundle_keys.models import CSV_HEADERS, GameKey

log = logging.getLogger(__name__)

# A bundle name like "December 2025 Humble Choice" — pull the date out.
_DATE_RE = re.compile(
    r"\b(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{4})\b",
    re.IGNORECASE,
)


def _enrich(rows: Iterable[GameKey]) -> list[GameKey]:
    """Best-effort enrichment.

    Extracts bundle_date from bundle_name when missing, and (re)computes
    key_status, so a key whose deadline passed since the last run turns
    'expired' and one revealed since turns 'revealed'.
    """
    out = []
    for row in rows:
        row.key_status = key_status(row)
        if not row.bundle_date and row.bundle_name:
            m = _DATE_RE.search(row.bundle_name)
            if m:
                month = m.group(1).capitalize()
                year = m.group(2)
                row.bundle_date = f"{month} {year}"
        out.append(row)
    return out


def write_csv(rows: Iterable[GameKey], output_path: Path) -> int:
    """Write rows to ``output_path``. Returns count written."""
    rows = _enrich(rows)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_HEADERS)
        writer.writeheader()
        n = 0
        for row in rows:
            writer.writerow(row.to_row())
            n += 1
    log.info("Wrote %d rows to %s", n, output_path)
    return n


def _identity(gk: GameKey) -> tuple[str, str, str]:
    """Stable identity for a row across runs.

    Uses ``humble_url`` (which carries the order's gamekey URL parameter and
    is the most stable cross-run identifier) plus ``game_title`` and
    ``platform``. We deliberately do NOT include ``bundle_name`` because
    earlier versions of this tool extracted it from the wrong API field —
    so the same physical row could appear with different bundle_names
    across versions.

    Falls back to ``(game_title, bundle_name, platform)`` only when
    humble_url is empty (e.g. very old CSVs from a now-fixed bug).
    """
    if gk.humble_url:
        return ("url:" + gk.humble_url, gk.game_title.lower(), gk.platform.lower())
    return ("nameonly", gk.game_title.lower(), (gk.bundle_name + "|" + gk.platform).lower())


_LIBRARY_URL_PREFIX = "https://www.humblebundle.com/home/library/"


def _is_library_row(gk: GameKey) -> bool:
    """Rows from the redesigned (November 2026) library pages."""
    return gk.humble_url.startswith(_LIBRARY_URL_PREFIX)


def _same_entry_elsewhere(
    new: GameKey,
    existing: dict[tuple[str, str, str], GameKey],
    by_key: dict[str, tuple[str, str, str]],
    by_name: dict[tuple[str, str, str], list[tuple[str, str, str]]],
) -> tuple[str, str, str] | None:
    """Find the existing row for ``new`` when the URL-based identity differs.

    Humble's redesign changed every link (``/downloads?key=...`` became
    ``/home/library/content/<id>``), so a CSV written before it would
    otherwise get every key a second time. A key string is unique, so a
    matching key on the same title is the same entry (keyless platforms put
    a shared sentence in the key field, which is never used to match).
    Without a key we pair an old-site row with a library row on title +
    platform + bundle, and only when exactly one old row fits (two copies of
    a game stay two rows).
    """
    if new.key and new.key in by_key:
        key_id = by_key[new.key]
        if existing[key_id].game_title.lower() == new.game_title.lower():
            return key_id
    if not _is_library_row(new):
        return None
    name = (new.game_title.lower(), new.platform.lower(), new.bundle_name.lower())
    candidates = [
        key_id for key_id in by_name.get(name, [])
        if not _is_library_row(existing[key_id])
        and not (new.key and existing[key_id].key)  # both keyed: keys already differ
    ]
    return candidates[0] if len(candidates) == 1 else None


def drop_repeats(rows: Iterable[GameKey]) -> list[GameKey]:
    """One row per entry within a run; a later row (fresher state) wins.

    The library scan and --browser-claim both return a claimed month's rows.
    """
    by_id: dict[tuple[str, str, str], GameKey] = {}
    for row in rows:
        by_id[_identity(row)] = row
    return list(by_id.values())


def read_csv(path: Path) -> list[GameKey]:
    """Read a CSV this tool wrote (any version) back into rows."""
    rows = []
    with path.open("r", encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            rows.append(
                GameKey(
                    game_title=r.get("game_title", ""),
                    platform=r.get("platform", ""),
                    key=r.get("key", ""),
                    bundle_name=r.get("bundle_name", ""),
                    bundle_date=r.get("bundle_date", ""),
                    redemption_deadline=r.get("redemption_deadline", ""),
                    redeemed_on_humble=(r.get("redeemed_on_humble") or "false").lower() == "true",
                    os_support=r.get("os_support", ""),
                    humble_url=r.get("humble_url", ""),
                    # Absent in CSVs written before 0.7; _enrich recomputes it.
                    key_status=r.get("key_status") or "",
                )
            )
    return rows


def merge_with_existing(
    new_rows: Iterable[GameKey],
    existing_path: Path,
) -> list[GameKey]:
    """If ``existing_path`` exists, merge so that revealed keys aren't lost.

    Identity is derived via :func:`_identity` (humble_url + title + platform).
    New rows override only when they carry strictly more information (key
    now revealed, deadline now populated, etc.).
    """
    new_rows = list(new_rows)
    if not existing_path.exists():
        return new_rows

    existing: dict[tuple[str, str, str], GameKey] = {}
    for gk in read_csv(existing_path):
        existing[_identity(gk)] = gk

    by_key = {
        gk.key: key_id
        for key_id, gk in existing.items()
        if gk.key and not any(ch.isspace() for ch in gk.key)
    }
    by_name: dict[tuple[str, str, str], list[tuple[str, str, str]]] = {}
    for key_id, gk in existing.items():
        name = (gk.game_title.lower(), gk.platform.lower(), gk.bundle_name.lower())
        by_name.setdefault(name, []).append(key_id)

    merged_by_id: dict[tuple[str, str, str], GameKey] = dict(existing)
    claimed: set[tuple[str, str, str]] = set()
    for new in new_rows:
        key_id = _identity(new)
        if key_id not in merged_by_id:
            other = _same_entry_elsewhere(new, existing, by_key, by_name)
            if other is not None and other not in claimed:
                key_id = other
        claimed.add(key_id)
        prev = merged_by_id.get(key_id)
        if prev is None:
            merged_by_id[key_id] = new
            continue
        # Prefer the row with a non-empty key.
        if new.key and not prev.key:
            merged_by_id[key_id] = new
        elif prev.key and not new.key:
            # Keep prev but pull through any newly-discovered metadata.
            prev.redemption_deadline = new.redemption_deadline or prev.redemption_deadline
            prev.os_support = new.os_support or prev.os_support
            prev.humble_url = new.humble_url or prev.humble_url
            # Newer extractor reads bundle_name from the right field; if old
            # row had blank bundle_name and new has a real one, take it.
            if not prev.bundle_name and new.bundle_name:
                prev.bundle_name = new.bundle_name
            if not prev.bundle_date and new.bundle_date:
                prev.bundle_date = new.bundle_date
            merged_by_id[key_id] = prev
        else:
            # Keep details the newer source doesn't provide (the redesigned
            # library has no OS list, for one).
            new.os_support = new.os_support or prev.os_support
            new.bundle_date = new.bundle_date or prev.bundle_date
            new.redemption_deadline = new.redemption_deadline or prev.redemption_deadline
            new.redeemed_on_humble = new.redeemed_on_humble or prev.redeemed_on_humble
            merged_by_id[key_id] = new

    return list(merged_by_id.values())
