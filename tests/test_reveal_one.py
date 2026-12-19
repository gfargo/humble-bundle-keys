"""Revealing one key from the desktop app's table."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from humble_bundle_keys import flows, nextjs_choice
from humble_bundle_keys.gui import words
from humble_bundle_keys.gui.rows import row_json
from humble_bundle_keys.models import GameKey
from humble_bundle_keys.nextjs_choice import CONTENT_URL, ItemState


def _patch_reveal(monkeypatch, fake):
    """Stand in for Humble: ``fake(context, url)`` returns an ItemState or None."""
    def detailed(context, url):
        state = fake(context, url)
        return state, "" if state else nextjs_choice.NO_BUTTON
    monkeypatch.setattr(nextjs_choice, "reveal_one_detailed", detailed)


NOW = datetime(2026, 12, 8, tzinfo=timezone.utc)
URL = CONTENT_URL + "abc123"


def _row(key: str = "", url: str = URL, deadline: str = "") -> GameKey:
    return GameKey(
        "A Hat in Time", "steam", key, "August 2018 Humble Monthly",
        redemption_deadline=deadline, humble_url=url,
    )


def _state(key: str) -> ItemState:
    return ItemState("A Hat in Time", "August 2018 Humble Monthly", "steam", key, "", "")


class FakePage:
    closed = False

    def close(self) -> None:
        self.closed = True


class FakeContext:
    def __init__(self) -> None:
        self.pages: list[FakePage] = []

    def new_page(self) -> FakePage:
        page = FakePage()
        self.pages.append(page)
        return page


def test_only_unrevealed_library_rows_are_revealable():
    assert row_json(_row(), NOW)["revealable"] is True
    assert row_json(_row(key="AAAAA-BBBBB-CCCCC"), NOW)["revealable"] is False
    assert row_json(_row(deadline="Expired"), NOW)["revealable"] is False
    # Rows from the old order API link to a whole order, not to one entry.
    old = _row(url="https://www.humblebundle.com/downloads?key=xyz")
    assert row_json(old, NOW)["revealable"] is False
    assert row_json(_row(url=CONTENT_URL), NOW)["revealable"] is False


def test_reveal_one_clicks_then_reads_the_key(monkeypatch):
    states = iter([_state(""), _state("AAAAA-BBBBB-CCCCC")])
    clicked = []
    monkeypatch.setattr(nextjs_choice, "read_item_state", lambda page, url: next(states))
    monkeypatch.setattr(nextjs_choice, "reveal_item", lambda page, url: clicked.append(url) or True)
    context = FakeContext()

    state = nextjs_choice.reveal_one(context, URL)

    assert state is not None and state.key == "AAAAA-BBBBB-CCCCC"
    assert clicked == [URL]
    assert context.pages[0].closed


def test_reveal_one_does_not_click_a_key_already_revealed(monkeypatch):
    monkeypatch.setattr(nextjs_choice, "read_item_state", lambda page, url: _state("KEY-1"))
    monkeypatch.setattr(
        nextjs_choice, "reveal_item", lambda page, url: pytest.fail("clicked a revealed key")
    )
    assert nextjs_choice.reveal_one(FakeContext(), URL).key == "KEY-1"


def test_reveal_one_returns_none_when_nothing_was_revealed(monkeypatch):
    monkeypatch.setattr(nextjs_choice, "read_item_state", lambda page, url: _state(""))
    monkeypatch.setattr(nextjs_choice, "reveal_item", lambda page, url: False)
    context = FakeContext()
    assert nextjs_choice.reveal_one(context, URL) is None
    assert context.pages[0].closed


def test_flow_returns_the_row_with_its_key(monkeypatch):
    _patch_reveal(monkeypatch, lambda context, url: _state("KEY-2"))
    reports: list[str] = []

    row = flows.reveal_one(object(), _row(), report=reports.append)

    assert row is not None and row.key == "KEY-2" and row.redeemed_on_humble
    assert row_json(row, NOW)["status"] == "revealed"
    assert row.humble_url == URL  # same identity, so the CSV merge replaces the old row


def test_flow_refuses_rows_without_their_own_page(monkeypatch):
    _patch_reveal(monkeypatch, lambda context, url: pytest.fail("opened Humble"))
    reports: list[str] = []
    old = _row(url="https://www.humblebundle.com/downloads?key=xyz")
    assert flows.reveal_one(object(), old, report=reports.append) is None
    assert "Export your keys again" in reports[-1]


def test_flow_reports_a_failed_reveal(monkeypatch):
    _patch_reveal(monkeypatch, lambda context, url: None)
    reports: list[str] = []
    assert flows.reveal_one(object(), _row(), report=reports.append) is None
    assert "Couldn't reveal A Hat in Time" in reports[-1]


def test_confirm_names_the_game_and_where_it_came_from():
    title, body, button = words.reveal_key_confirm("A Hat in Time", "August 2018 Humble Monthly")
    assert title == "Reveal A Hat in Time?"
    assert "A Hat in Time from August 2018 Humble Monthly" in body
    assert "claimed" in body and button == "Reveal key"


@pytest.fixture
def api(monkeypatch, tmp_path):
    pytest.importorskip("webview")
    from humble_bundle_keys.gui import app

    monkeypatch.setattr(app, "SETTINGS_PATH", tmp_path / "gui.json")
    a = app.Api()
    a._csv_path = tmp_path / "keys.csv"
    return a


def test_app_asks_before_revealing_and_saves_the_key(api, monkeypatch, tmp_path):
    from humble_bundle_keys.gui import app

    other = GameKey("Other", "steam", "OLD-KEY", "Some Bundle", humble_url=CONTENT_URL + "z")
    api._rows = [_row(), other]
    prompt = api.reveal_key_prompt(URL)
    assert prompt["ok"] and prompt["button"] == "Reveal key"
    assert api.reveal_key(URL)["cancelled"] is True  # not confirmed: nothing opens

    class Closable:
        def close(self) -> None:
            pass

    class FakePlaywright:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(app, "sync_playwright", FakePlaywright)
    monkeypatch.setattr(app, "get_authenticated_context", lambda p, o: (Closable(), Closable()))
    _patch_reveal(monkeypatch, lambda context, url: _state("NEW-KEY"))

    r = api.reveal_key(URL, confirmed=True)

    assert r["ok"] and r["revealed"] == 1 and r["key"] == "NEW-KEY"
    saved = (tmp_path / "keys.csv").read_text()
    assert "NEW-KEY" in saved and "OLD-KEY" in saved
    assert [row["status"] for row in r["rows"]] == ["revealed", "revealed"]
    assert api.reveal_key_prompt(URL)["ok"] is False  # already revealed


def test_app_rejects_a_row_it_does_not_have(api):
    api._rows = []
    assert api.reveal_key_prompt(URL)["ok"] is False
    assert api.reveal_key(URL, confirmed=True)["ok"] is False


def test_title_opens_only_a_loaded_rows_humble_page(api, monkeypatch):
    from humble_bundle_keys.gui import app

    opened: list[str] = []
    monkeypatch.setattr(app.webbrowser, "open", opened.append)
    old = _row(url="https://www.humblebundle.com/downloads?key=xyz")
    elsewhere = _row(url="https://example.com/phish")
    api._rows = [_row(), old, elsewhere]

    assert api.open_humble(URL)["ok"]
    assert api.open_humble(old.humble_url)["ok"]  # an order page is still Humble's
    assert api.open_humble("https://www.humblebundle.com/home/library")["ok"] is False
    assert api.open_humble(elsewhere.humble_url)["ok"] is False
    assert opened == [URL, old.humble_url]


class TextPage:
    def __init__(self, h1: str, body: str) -> None:
        self.texts = {"h1": h1, "body": body}

    def inner_text(self, selector: str, timeout: int = 0) -> str:
        return self.texts[selector]


def test_a_missing_button_says_what_the_page_showed():
    gone = TextPage("Oops", "The page you requested cannot be found")
    assert "page not found" in nextjs_choice.page_summary(gone, [])
    other = TextPage("Little Nightmares", "Redeem on Steam")
    summary = nextjs_choice.page_summary(other, ["Redeem", "Copy"])
    assert "Little Nightmares" in summary and "Redeem, Copy" in summary


def test_copies_of_one_game_are_numbered_by_url():
    from humble_bundle_keys.gui.rows import table_json

    second = _row(url=CONTENT_URL + "bbb")
    first = _row(url=CONTENT_URL + "aaa", key="AAAAA-BBBBB-CCCCC")
    other = GameKey("A Hat in Time", "steam", "", "Other", humble_url=CONTENT_URL + "c")
    out = table_json([second, first, other], NOW)
    assert [r.get("copy") for r in out] == ["copy 2 of 2", "copy 1 of 2", None]


def test_the_reveal_dialog_names_the_copy(api):
    api._rows = [_row(url=CONTENT_URL + "b"), _row(url=CONTENT_URL + "a")]
    prompt = api.reveal_key_prompt(CONTENT_URL + "b")
    assert prompt["title"] == "Reveal A Hat in Time (copy 2 of 2)?"
    assert "A Hat in Time (copy 2 of 2) from August 2018" in prompt["body"]
    api._rows = [_row()]
    assert api.reveal_key_prompt(URL)["title"] == "Reveal A Hat in Time?"
