"""Keys must survive the CSV round trip, and the app must not reveal or write
more than the user agreed to."""

from __future__ import annotations

import csv
from pathlib import Path

import pytest

from humble_bundle_keys import flows
from humble_bundle_keys.diagnose import _sanitise_json, _sanitise_text, sanitise_capture
from humble_bundle_keys.exporter import merge_with_existing, read_csv, write_csv
from humble_bundle_keys.models import CSV_HEADERS, GameKey

ORDER = "https://www.humblebundle.com/downloads?key=abcDEF123ghi4567"


def _write(path: Path, rows: list[dict[str, str]], encoding: str = "utf-8") -> None:
    with path.open("w", encoding=encoding, newline="") as f:
        w = csv.DictWriter(f, fieldnames=CSV_HEADERS)
        w.writeheader()
        for r in rows:
            w.writerow({h: r.get(h, "") for h in CSV_HEADERS})


def _cells(title: str, key: str) -> dict[str, str]:
    return {"game_title": title, "platform": "steam", "key": key, "humble_url": ORDER}


# -- reading a CSV a spreadsheet saved ---------------------------------------

def test_a_csv_saved_by_excel_keeps_its_titles_and_keys(tmp_path):
    path = tmp_path / "keys.csv"
    _write(
        path,
        [
            _cells("Game A", "AAAAA-AAAAA-AAAAA"),
            _cells("Game B", "BBBBB-BBBBB-BBBBB"),
        ],
        encoding="utf-8-sig",  # Excel's "CSV UTF-8" starts with a byte-order mark
    )

    assert [r.game_title for r in read_csv(path)] == ["Game A", "Game B"]
    merged = merge_with_existing([], path)
    assert sorted(r.key for r in merged) == ["AAAAA-AAAAA-AAAAA", "BBBBB-BBBBB-BBBBB"]


def test_a_short_row_reads_as_empty_cells(tmp_path):
    path = tmp_path / "keys.csv"
    path.write_text("game_title,platform,key,bundle_name\nGame A,steam\n", encoding="utf-8")

    (row,) = read_csv(path)
    assert row.game_title == "Game A" and row.key == "" and row.bundle_name == ""
    assert merge_with_existing([], path)[0].humble_url == ""


# -- copies of a game in one order -------------------------------------------

def test_merge_keeps_both_copies_of_a_game_from_an_old_csv(tmp_path):
    path = tmp_path / "keys.csv"
    hades = {"game_title": "Hades", "platform": "steam", "humble_url": ORDER}
    _write(path, [{**hades, "key": "HHHHH-11111-HHHHH"}, {**hades, "key": ""}])

    merged = merge_with_existing([], path)

    assert sorted(r.key for r in merged) == ["", "HHHHH-11111-HHHHH"]


def test_merge_drops_a_row_written_twice(tmp_path):
    path = tmp_path / "keys.csv"
    row = _cells("Hades", "HHHHH-11111-HHHHH")
    _write(path, [row, row])

    assert len(merge_with_existing([], path)) == 1


# -- writing -----------------------------------------------------------------

def test_an_interrupted_write_leaves_the_old_csv(tmp_path, monkeypatch):
    path = tmp_path / "keys.csv"
    write_csv([GameKey("Old", "steam", "OLDKEY-1")], path)
    before = path.read_text()

    def boom(self):
        raise KeyboardInterrupt

    monkeypatch.setattr(GameKey, "to_row", boom)
    with pytest.raises(KeyboardInterrupt):
        write_csv([GameKey("New", "steam", "NEWKEY-1")], path)

    assert path.read_text() == before
    assert [p.name for p in tmp_path.iterdir()] == ["keys.csv"]  # no temp file left


def test_a_rewrite_keeps_the_files_permissions(tmp_path):
    path = tmp_path / "keys.csv"
    write_csv([GameKey("A", "steam", "K-1")], path)
    path.chmod(0o640)
    write_csv([GameKey("A", "steam", "K-2")], path)
    assert path.stat().st_mode & 0o777 == 0o640
    assert "K-2" in path.read_text()


# -- the diagnose zip --------------------------------------------------------

@pytest.mark.parametrize(
    "text",
    [
        "https://www.humblebundle.com/downloads?key=abcDEF123ghi4567",
        "https://www.humblebundle.com/gift?key=abcDEF123ghi4567",
        "https://www.humblebundle.com/api/v1/order/abcDEF123ghi4567?all_tpkds=true",
        "https://www.humblebundle.com/?gamekey=abcDEF123ghi4567",
    ],
)
def test_gamekeys_are_redacted_in_every_url_form(text):
    out = _sanitise_text(text)
    assert "abcDEF123ghi4567" not in out and "REDACTED-GAMEKEY" in out


def test_gamekey_json_fields_are_redacted():
    out = _sanitise_json({"gamekey": "abcDEF123ghi4567", "gamekeys": ["abcDEF123ghi4567"]})
    assert "abcDEF123ghi4567" not in str(out)


def test_page_screenshots_stay_out_of_the_safe_folder(tmp_path):
    raw = tmp_path / "raw"
    (raw / "api").mkdir(parents=True)
    (raw / "page-01.html").write_text("<p>hi</p>", encoding="utf-8")
    (raw / "page-01.png").write_bytes(b"\x89PNG keys on screen")

    safe = sanitise_capture(tmp_path)

    assert (safe / "page-01.html").exists()
    assert not (safe / "page-01.png").exists()


# -- the desktop app ---------------------------------------------------------

@pytest.fixture
def api(monkeypatch, tmp_path):
    pytest.importorskip("webview")
    from humble_bundle_keys.gui import app

    monkeypatch.setattr(app, "SETTINGS_PATH", tmp_path / "gui.json")
    a = app.Api()
    a._csv_path = tmp_path / "keys.csv"
    return a


def test_a_month_reveal_stops_at_the_count_the_dialog_named(api, monkeypatch):
    from humble_bundle_keys.gui import app

    month = "May 2025 Humble Choice"
    api._rows = [
        GameKey("A", "steam", "", month),
        GameKey("B", "steam", "", month),
        GameKey("C", "steam", "KEY-C", month),
    ]
    assert api.reveal_prompt("may-2025")["button"] == "Reveal 2 keys"

    class Closable:
        def close(self) -> None:
            pass

    class FakePlaywright:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    seen = []
    monkeypatch.setattr(app, "sync_playwright", FakePlaywright)
    monkeypatch.setattr(app, "get_authenticated_context", lambda p, o: (Closable(), Closable()))
    monkeypatch.setattr(
        flows, "claim_month", lambda context, opts, **kw: seen.append(opts.max_claims) or ([], 0)
    )

    assert api.reveal_month("may-2025", confirmed=True)["ok"]
    assert seen == [2]


@pytest.mark.parametrize(
    ("chosen", "expected"),
    [
        ("keys-12.10.2026", "keys-12.10.2026.csv"),
        ("keys", "keys.csv"),
        ("keys.CSV", "keys.CSV"),
    ],
)
def test_the_save_dialog_adds_the_extension_instead_of_replacing_one(
    api, monkeypatch, tmp_path, chosen, expected
):
    monkeypatch.setattr(api, "_dialog", lambda kind, **kw: str(tmp_path / chosen))
    assert api._ask_save_path() == tmp_path / expected
