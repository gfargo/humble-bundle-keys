"""Tests for the CSV exporter and merge logic."""

from __future__ import annotations

import csv
from pathlib import Path

import pytest

from humble_bundle_keys.exporter import merge_with_existing, write_csv
from humble_bundle_keys.models import CSV_HEADERS, GameKey


@pytest.fixture
def sample_rows() -> list[GameKey]:
    return [
        GameKey(
            game_title="Like a Dragon Gaiden: The Man Who Erased His Name",
            platform="steam",
            key="AAAAA-BBBBB-CCCCC",
            bundle_name="December 2025 Humble Choice",
            redemption_deadline="Must be redeemed by January 6th, 2027.",
            redeemed_on_humble=True,
            os_support="Windows",
            humble_url="https://www.humblebundle.com/downloads?key=abc",
        ),
        GameKey(
            game_title="Nine Sols",
            platform="steam",
            key="",
            bundle_name="December 2025 Humble Choice",
            redeemed_on_humble=False,
        ),
    ]


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8") as f:
        return list(csv.DictReader(f))


def test_write_csv_uses_canonical_headers(tmp_path: Path, sample_rows) -> None:
    out = tmp_path / "out.csv"
    write_csv(sample_rows, out)
    rows = _read_csv(out)
    assert list(rows[0].keys()) == CSV_HEADERS


def test_write_csv_enriches_bundle_date_from_bundle_name(tmp_path, sample_rows) -> None:
    out = tmp_path / "out.csv"
    write_csv(sample_rows, out)
    rows = _read_csv(out)
    assert rows[0]["bundle_date"] == "December 2025"
    assert rows[1]["bundle_date"] == "December 2025"


def test_write_csv_serialises_booleans_as_strings(tmp_path, sample_rows) -> None:
    out = tmp_path / "out.csv"
    write_csv(sample_rows, out)
    rows = _read_csv(out)
    assert rows[0]["redeemed_on_humble"] == "true"
    assert rows[1]["redeemed_on_humble"] == "false"


def test_merge_preserves_revealed_key_when_new_run_lacks_it(tmp_path, sample_rows) -> None:
    """If we previously revealed a key and a fresh extract lost it, keep the old key."""
    existing = tmp_path / "existing.csv"
    write_csv(sample_rows, existing)

    # Same identity, but key missing.
    new_rows = [
        GameKey(
            game_title="Like a Dragon Gaiden: The Man Who Erased His Name",
            platform="steam",
            key="",
            bundle_name="December 2025 Humble Choice",
        ),
    ]
    merged = merge_with_existing(new_rows, existing)
    titles = {(r.game_title, r.key) for r in merged}
    # Existing revealed key should be preserved
    assert (
        "Like a Dragon Gaiden: The Man Who Erased His Name",
        "AAAAA-BBBBB-CCCCC",
    ) in titles


def test_merge_adds_brand_new_rows(tmp_path, sample_rows) -> None:
    existing = tmp_path / "existing.csv"
    write_csv(sample_rows, existing)

    new_rows = [
        GameKey(
            game_title="Stray",
            platform="steam",
            key="NEW-KEY-AAAA",
            bundle_name="January 2026 Humble Choice",
        ),
    ]
    merged = merge_with_existing(new_rows, existing)
    titles = {r.game_title for r in merged}
    # New row added; old rows kept
    assert "Stray" in titles
    assert "Nine Sols" in titles


def test_merge_returns_new_rows_when_no_existing_file(tmp_path) -> None:
    new_rows = [GameKey(game_title="X", platform="steam", key="ABC-DEF-GHI")]
    result = merge_with_existing(new_rows, tmp_path / "does-not-exist.csv")
    assert result == new_rows


def test_merge_collapses_when_old_csv_had_blank_bundle_name(tmp_path) -> None:
    """Regression: pre-0.2.1 CSVs had blank bundle_name (we read the wrong API
    field). When the same humble_url shows up post-fix with a populated
    bundle_name, merge must collapse them rather than duplicate."""
    old_csv = tmp_path / "old.csv"
    old_rows = [
        GameKey(
            game_title="Kingdom Come: Deliverance",
            platform="steam",
            key="OLD-KEY-FROM-PREV-RUN",
            bundle_name="",  # ← was blank before the fix
            bundle_date="",
            humble_url="https://www.humblebundle.com/downloads?key=ABC123",
        ),
    ]
    write_csv(old_rows, old_csv)

    new_rows = [
        # Same physical row but with the now-correct bundle_name + date
        GameKey(
            game_title="Kingdom Come: Deliverance",
            platform="steam",
            key="OLD-KEY-FROM-PREV-RUN",  # already revealed; same value
            bundle_name="August 2019 Humble Monthly",
            bundle_date="August 2019",
            humble_url="https://www.humblebundle.com/downloads?key=ABC123",
        ),
    ]
    merged = merge_with_existing(new_rows, old_csv)
    # Must collapse to a single row, not duplicate
    assert len(merged) == 1
    # And the resulting row should have the populated bundle_name
    assert merged[0].bundle_name == "August 2019 Humble Monthly"
    assert merged[0].key == "OLD-KEY-FROM-PREV-RUN"


def test_merge_uses_humble_url_when_titles_collide(tmp_path) -> None:
    """Two genuinely-different rows with the same title/platform but different
    source orders should NOT collapse — humble_url is the disambiguator."""
    old_csv = tmp_path / "old.csv"
    write_csv(
        [
            GameKey(
                game_title="Free Game",
                platform="steam",
                key="KEY-A",
                bundle_name="Bundle A",
                humble_url="https://www.humblebundle.com/downloads?key=AAA",
            )
        ],
        old_csv,
    )
    new_rows = [
        GameKey(
            game_title="Free Game",  # same title
            platform="steam",
            key="KEY-B",
            bundle_name="Bundle B",
            humble_url="https://www.humblebundle.com/downloads?key=BBB",  # different order
        ),
    ]
    merged = merge_with_existing(new_rows, old_csv)
    # Both should be preserved
    assert len(merged) == 2
    keys = {r.key for r in merged}
    assert keys == {"KEY-A", "KEY-B"}


def _old_site_row(title, key="", bundle="April 2018 Humble Monthly", url_key="ya1"):
    return GameKey(
        game_title=title, platform="steam", key=key, bundle_name=bundle,
        bundle_date="April 2018", os_support="Windows",
        humble_url=f"https://www.humblebundle.com/downloads?key={url_key}",
    )


def _library_row(title, key="", bundle="April 2018 Humble Monthly", eid="c7a5"):
    return GameKey(
        game_title=title, platform="steam", key=key, bundle_name=bundle,
        humble_url=f"https://www.humblebundle.com/home/library/content/{eid}",
    )


def test_merge_matches_rows_across_the_redesign(tmp_path: Path) -> None:
    existing = tmp_path / "keys.csv"
    write_csv([
        _old_site_row("Mafia III", key="AAAAA-BBBBB-CCCCC"),
        _old_site_row("Laser League"),
        _old_site_row("Apex Construct", key="DDDDD-EEEEE-FFFFF", bundle="Apex Construct"),
        # Two copies of one game: different keys, both kept.
        _old_site_row("Twice", key="GGGGG-HHHHH-IIIII", url_key="o1"),
        _old_site_row("Twice", key="JJJJJ-KKKKK-LLLLL", url_key="o2"),
    ], existing)

    merged = merge_with_existing([
        _library_row("Mafia III", key="AAAAA-BBBBB-CCCCC", eid="1"),
        _library_row("Laser League", eid="2"),
        # Store purchase: the library names the bundle differently.
        _library_row("Apex Construct", key="DDDDD-EEEEE-FFFFF",
                     bundle="Apex Construct (steam)", eid="3"),
        _library_row("Twice", key="GGGGG-HHHHH-IIIII", eid="4"),
        _library_row("Twice", key="JJJJJ-KKKKK-LLLLL", eid="5"),
        _library_row("Brand New", eid="6"),
    ], existing)

    titles = sorted(row.game_title for row in merged)
    assert titles == ["Apex Construct", "Brand New", "Laser League", "Mafia III", "Twice", "Twice"]
    mafia = next(row for row in merged if row.game_title == "Mafia III")
    assert mafia.humble_url.endswith("/content/1")  # the new link wins
    assert mafia.os_support == "Windows"  # old details are kept


def test_merge_does_not_pair_ambiguous_keyless_rows(tmp_path: Path) -> None:
    existing = tmp_path / "keys.csv"
    write_csv([
        _old_site_row("Same Name", url_key="o1"),
        _old_site_row("Same Name", url_key="o2"),
    ], existing)
    merged = merge_with_existing([_library_row("Same Name", eid="1")], existing)
    assert len(merged) == 3


def test_merge_never_pairs_on_shared_keyless_text(tmp_path: Path) -> None:
    note = "Redeemed on your account."
    existing = tmp_path / "keys.csv"
    write_csv([_old_site_row("Game One", key=note, bundle="April 2025 Humble Choice")], existing)
    merged = merge_with_existing(
        [_library_row("Game Two", key=note, bundle="July 2024 Humble Choice", eid="1")], existing
    )
    assert sorted(row.game_title for row in merged) == ["Game One", "Game Two"]


def test_drop_repeats_keeps_the_later_row() -> None:
    from humble_bundle_keys.exporter import drop_repeats

    scan = _library_row("Star Wars Bounty Hunter", eid="1")
    claimed = _library_row("Star Wars Bounty Hunter", key="AAAAA-BBBBB-CCCCC", eid="1")
    # Old-site rows of one order share a link; different titles stay apart.
    order_a = _old_site_row("Game A", key="DDDDD-EEEEE-FFFFF")
    order_b = _old_site_row("Game B", key="GGGGG-HHHHH-IIIII")
    rows = drop_repeats([scan, order_a, order_b, claimed])
    assert [row.game_title for row in rows] == ["Star Wars Bounty Hunter", "Game A", "Game B"]
    assert rows[0].key == "AAAAA-BBBBB-CCCCC"
