"""Dropped files, the retired old-site flags, and a library that can't be read."""

from __future__ import annotations

import pytest

from humble_bundle_keys import cli, flows
from humble_bundle_keys.nextjs_choice import LibraryUnavailable

# -- the old keys page is gone -----------------------------------------------


def test_scraper_dom_explains_itself_before_any_browser(capsys, monkeypatch):
    def no_browser(*args, **kwargs):  # pragma: no cover - must not be reached
        raise AssertionError("started a browser for --scraper dom")

    monkeypatch.setattr(cli, "sync_playwright", no_browser)
    with pytest.raises(SystemExit) as exc:
        cli.main(["--scraper", "dom"])
    assert exc.value.code == 2
    assert "--scraper library" in capsys.readouterr().err


def test_old_page_flags_are_out_of_the_help():
    text = cli._build_parser().format_help()
    for flag in ("--expand-bundles", "--max-pages", "--debug-dir", "dom"):
        assert flag not in text


class _Playwright:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_old_page_flags_still_parse_and_say_they_do_nothing(capsys, monkeypatch, tmp_path):
    monkeypatch.setattr(cli, "sync_playwright", _Playwright)
    monkeypatch.setattr(
        flows, "collect", lambda p, opts, **kw: flows.RunResult(rows=[], stats=flows.ExtractStats())
    )
    code = cli.main(
        ["--expand-bundles", "--max-pages", "2", "-o", str(tmp_path / "k.csv"), "--no-log-file"]
    )
    out = capsys.readouterr().out
    assert code == 0
    assert "--expand-bundles drove Humble's old keys page" in out
    assert "--max-pages drove Humble's old keys page" in out


def test_an_unreadable_library_ends_with_advice_not_a_traceback(capsys, monkeypatch, tmp_path):
    def collect(p, opts, **kw):
        raise LibraryUnavailable("the search request never came back")

    monkeypatch.setattr(cli, "sync_playwright", _Playwright)
    monkeypatch.setattr(flows, "collect", collect)
    code = cli.main(["-o", str(tmp_path / "k.csv"), "--no-log-file"])
    out = capsys.readouterr().out
    assert code == 1
    assert "Couldn't read your library" in out and "diagnose" in out
    assert not (tmp_path / "k.csv").exists()


# -- a file dropped on the desktop app ---------------------------------------


@pytest.fixture
def api(monkeypatch, tmp_path):
    pytest.importorskip("webview")
    from humble_bundle_keys.gui import app

    monkeypatch.setattr(app, "SETTINGS_PATH", tmp_path / "gui.json")
    return app.Api()


def _drop(*paths):
    files = [{"name": p.split("/")[-1], "pywebviewFullPath": p} for p in paths]
    return {"dataTransfer": {"files": files}}


def test_a_dropped_csv_is_handed_to_the_page_to_open(api, monkeypatch):
    sent, logged = [], []
    monkeypatch.setattr(api, "_js", sent.append)
    monkeypatch.setattr(api, "report", lambda m, level="info": logged.append(m))

    api._on_drop(_drop("/Users/you/notes.txt", "/Users/you/keys.CSV"))

    assert sent == ['window.hbk && window.hbk.openDropped("/Users/you/keys.CSV")']
    assert not logged


def test_dropping_something_else_says_only_a_csv_opens(api, monkeypatch):
    logged = []
    monkeypatch.setattr(api, "_js", lambda code: pytest.fail("asked the page to open it"))
    monkeypatch.setattr(api, "report", lambda m, level="info": logged.append((m, level)))

    api._on_drop(_drop("/Users/you/photo.png"))
    api._on_drop({})  # a drop with no files at all

    assert [level for _, level in logged] == ["warning", "warning"]
    assert "Only a CSV file opens here" in logged[0][0]


def test_open_dropped_reads_the_csv_and_refuses_anything_else(api, tmp_path):
    csv_path = tmp_path / "keys.csv"
    csv_path.write_text("game_title,platform,key\nCeleste,steam,AAAAA-BBBBB-CCCCC\n")

    r = api.open_dropped(str(csv_path))
    assert r["ok"] and [row["title"] for row in r["rows"]] == ["Celeste"]

    assert api.open_dropped(str(tmp_path / "missing.csv"))["ok"] is False
    assert api.open_dropped(str(tmp_path))["ok"] is False  # a folder
    other = tmp_path / "keys.txt"
    other.write_text("x")
    assert api.open_dropped(str(other))["ok"] is False
