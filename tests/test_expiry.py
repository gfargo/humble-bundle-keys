"""Tests for reveal deadlines: parsing, key_status, the expiring list and report."""

from __future__ import annotations

import csv
from datetime import datetime, timezone
from pathlib import Path

import pytest

from humble_bundle_keys.expiry import (
    EXPIRED,
    REVEALED,
    UNREVEALED,
    expiring_soon,
    key_status,
    parse_deadline,
)
from humble_bundle_keys.exporter import merge_with_existing, write_csv
from humble_bundle_keys.models import GameKey

NOW = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)


def _key(title="Game", key="", deadline="", status="", url=""):
    return GameKey(
        game_title=title,
        platform="steam",
        key=key,
        bundle_name="November 2025 Humble Choice",
        redemption_deadline=deadline,
        humble_url=url or f"https://www.humblebundle.com/home/library/content/{title}",
        key_status=status,
    )


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2026-05-04T17:00:00.000Z", datetime(2026, 5, 4, 17, 0, tzinfo=timezone.utc)),
        ("2026-05-04T17:00:00+02:00", datetime(2026, 5, 4, 15, 0, tzinfo=timezone.utc)),
        ("2026-05-04", datetime(2026, 5, 4, 23, 59, 59, tzinfo=timezone.utc)),
        ("Must be redeemed by January 6th, 2027.",
         datetime(2027, 1, 6, 23, 59, 59, tzinfo=timezone.utc)),
        ("January 6, 2027 by 10:00 AM PST",
         datetime(2027, 1, 6, 23, 59, 59, tzinfo=timezone.utc)),
        ("must be redeemed by march 3 2027", datetime(2027, 3, 3, 23, 59, 59, tzinfo=timezone.utc)),
    ],
)
def test_parse_deadline_formats(text, expected):
    assert parse_deadline(text) == expected


@pytest.mark.parametrize("text", ["", "   ", "Expired", "soon", "February 30, 2027"])
def test_parse_deadline_without_a_date(text):
    assert parse_deadline(text) is None


def test_key_status():
    assert key_status(_key(key="AAAAA-BBBBB-CCCCC", deadline="2026-01-01T00:00:00Z"), NOW) \
        == REVEALED
    assert key_status(_key(deadline="2026-12-01T00:00:00Z"), NOW) == EXPIRED
    assert key_status(_key(deadline="2027-01-01T00:00:00Z"), NOW) == UNREVEALED
    assert key_status(_key(), NOW) == UNREVEALED
    assert key_status(_key(deadline="Expired"), NOW) == EXPIRED
    # Humble said so, even without a date we can read.
    assert key_status(_key(status=EXPIRED), NOW) == EXPIRED
    # A key revealed since the last run is no longer expired/unrevealed.
    assert key_status(_key(key="AAAAA-BBBBB-CCCCC", status=UNREVEALED), NOW) == REVEALED


def test_expiring_soon_window_and_order():
    rows = [
        _key("Later", deadline="2026-12-30T00:00:00Z"),
        _key("Sooner", deadline="2026-12-06T00:00:00Z"),
        _key("Outside", deadline="2027-02-01T00:00:00Z"),
        _key("Gone", deadline="2026-12-01T00:00:00Z"),
        _key("Revealed", key="AAAAA-BBBBB-CCCCC", deadline="2026-12-07T00:00:00Z"),
        _key("No deadline"),
    ]
    soon = expiring_soon(rows, 30, NOW)
    assert [item.row.game_title for item in soon] == ["Sooner", "Later"]
    assert soon[0].days_left(NOW) == 0
    assert soon[1].days_left(NOW) == 24


def test_write_csv_fills_key_status(tmp_path: Path):
    out = tmp_path / "keys.csv"
    write_csv([
        _key("A", key="AAAAA-BBBBB-CCCCC"),
        _key("B", deadline="2001-01-01T00:00:00Z"),
        _key("C", deadline="2999-01-01T00:00:00Z"),
    ], out)
    with out.open(encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert [r["key_status"] for r in rows] == [REVEALED, EXPIRED, UNREVEALED]
    assert list(rows[0])[-1] == "key_status"


def test_merge_reads_csvs_without_key_status(tmp_path: Path):
    old = tmp_path / "old.csv"
    old_headers = [
        "game_title", "platform", "key", "bundle_name", "bundle_date",
        "redemption_deadline", "redeemed_on_humble", "os_support", "humble_url",
    ]
    with old.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=old_headers)
        writer.writeheader()
        writer.writerow({
            "game_title": "Kept", "platform": "steam", "key": "AAAAA-BBBBB-CCCCC",
            "bundle_name": "May 2025 Humble Choice", "bundle_date": "May 2025",
            "redemption_deadline": "", "redeemed_on_humble": "true", "os_support": "",
            "humble_url": "u1",
        })
        writer.writerow({
            "game_title": "Lapsed", "platform": "steam", "key": "",
            "bundle_name": "May 2025 Humble Choice", "bundle_date": "May 2025",
            "redemption_deadline": "2001-01-01T00:00:00Z", "redeemed_on_humble": "false",
            "os_support": "", "humble_url": "u2",
        })

    merged = merge_with_existing([], old)
    out = tmp_path / "new.csv"
    write_csv(merged, out)
    with out.open(encoding="utf-8") as f:
        rows = {r["game_title"]: r for r in csv.DictReader(f)}
    assert rows["Kept"]["key_status"] == REVEALED
    assert rows["Lapsed"]["key_status"] == EXPIRED


def test_expiry_report(capsys):
    from humble_bundle_keys.cli import _print_expiry_report

    rows = [
        _key("Soon Game", deadline="2026-12-20T00:00:00Z"),
        _key("Lost Game", deadline="2026-01-01T00:00:00Z"),
        _key("Kept Game", key="AAAAA-BBBBB-CCCCC"),
    ]
    _print_expiry_report(rows, 30, now=NOW)
    out = capsys.readouterr().out
    assert "Soon Game" in out and "2026-12-20" in out
    assert "Lost Game" not in out
    assert "1 key(s) passed their deadline" in out

    _print_expiry_report(rows, 0, now=NOW)
    assert capsys.readouterr().out == ""


def test_library_rows_mark_expired_unrevealed_keys():
    from humble_bundle_keys.nextjs_choice import _action_bodies, _row, keyed_items

    from .test_nextjs_choice import _action_response, _entry

    bodies = _action_bodies(_action_response([
        _entry("a", "Revealed", "May 2025 Humble Choice", key="AAAAA-BBBBB-CCCCC"),
        _entry("b", "Lapsed", "November 2025 Humble Choice", expired=True),
        _entry("c", "Store game", None),
    ]))
    rows = {row.game_title: row for row in map(_row, keyed_items(bodies))}
    assert set(rows) == {"Revealed", "Lapsed", "Store game"}
    assert rows["Lapsed"].key_status == EXPIRED
    assert rows["Revealed"].key_status == ""  # the exporter fills it in


@pytest.mark.parametrize("slug", ["may2025", "smarch-2025", "2025-05", "may-25"])
def test_bad_month_slug_is_rejected_before_login(slug, capsys, monkeypatch):
    from humble_bundle_keys import cli

    def no_browser(*args, **kwargs):  # pragma: no cover - must not be reached
        raise AssertionError("started a browser for a bad slug")

    monkeypatch.setattr(cli, "sync_playwright", no_browser)
    with pytest.raises(SystemExit) as exc:
        cli.main(["--browser-claim", "--membership-only", slug])
    assert exc.value.code == 2
    assert "is not a month like 'may-2025'" in capsys.readouterr().err


@pytest.mark.parametrize("slug", ["may-2025", "/december-2019/", "April-2018"])
def test_good_month_slug_passes_the_early_check(slug):
    from humble_bundle_keys.nextjs_choice import slug_to_display

    assert slug_to_display(slug.strip("/")) is not None


def test_dom_scraper_spots_the_redirect():
    from humble_bundle_keys.scraper import _redirected_to_library

    assert _redirected_to_library("https://www.humblebundle.com/home/library")
    assert not _redirected_to_library("https://www.humblebundle.com/home/keys?page=2")
    assert not _redirected_to_library("https://auth.humblebundle.com/login?flow=x")
