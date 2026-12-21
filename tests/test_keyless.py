"""Entries with no key: "Redeem on Epic Games" (issue #43).

From a Reveal all run on 0.11.x:

    Revealing Pegasus Expedition (January 2025 Humble Choice)...
    The page showed heading 'Pegasus Expedition' and these buttons: Open menu,
    Search, items in cart, view bag 0, Logout, Redeem on Epic Games, English,
    Ad Choices.

Humble delivers these straight to a linked Epic account. The tool never
redeems them (that means signing in to Epic); it marks them keyless, stops
offering Reveal, and keeps warning before their redeem-by date.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

import pytest

from humble_bundle_keys import flows, nextjs_choice
from humble_bundle_keys.expiry import KEYLESS, expiring_soon, key_status
from humble_bundle_keys.exporter import read_csv
from humble_bundle_keys.gui import words
from humble_bundle_keys.gui.rows import row_json
from humble_bundle_keys.models import GameKey
from humble_bundle_keys.nextjs_choice import (
    CONTENT_URL,
    GONE,
    NO_BUTTON,
    REVEAL_LABEL,
    ItemState,
    MonthItem,
)

NOW = datetime(2026, 12, 20, tzinfo=timezone.utc)
EPIC_PAGE_BUTTONS = [
    "Open menu", "Search", "items in cart", "view bag 0", "Logout",
    "Redeem on Epic Games", "English", "Ad Choices",
]


def _row(title="Pegasus Expedition", key="", status="", platform="epic",
         deadline="2027-01-31T17:00:00.000Z") -> GameKey:
    return GameKey(
        title, platform, key, "January 2025 Humble Choice",
        redemption_deadline=deadline,
        humble_url=CONTENT_URL + title.lower().replace(" ", "-"),
        key_status=status,
    )


class Button:
    def __init__(self, text: str) -> None:
        self.text = text

    def inner_text(self) -> str:
        return self.text

    def scroll_into_view_if_needed(self) -> None:
        raise AssertionError(f"clicked {self.text!r}")

    click = scroll_into_view_if_needed


class EpicPage:
    url = CONTENT_URL + "pegasus"

    def __init__(self, buttons=EPIC_PAGE_BUTTONS) -> None:
        self.buttons = [Button(t) for t in buttons]
        self.waited = 0

    def goto(self, url, **kwargs) -> None:
        pass

    def wait_for_timeout(self, ms: int) -> None:
        self.waited += ms

    def query_selector_all(self, selector: str):
        return self.buttons

    def inner_text(self, selector: str, timeout: int = 0) -> str:
        return "Pegasus Expedition\nRedeem on Epic Games" if selector == "body" else ""

    def content(self) -> str:
        return ""

    def close(self) -> None:
        pass


# -- recognising it -------------------------------------------------------------


def test_redeem_on_epic_is_never_taken_for_a_reveal_button():
    assert not REVEAL_LABEL.search("Redeem on Epic Games")


def test_the_page_is_keyless_and_names_its_store():
    page = EpicPage()
    assert nextjs_choice.keyless_store(page) == "Epic Games"
    assert nextjs_choice.failure_reason(page) == KEYLESS


def test_reveal_item_gives_up_at_once_without_clicking():
    page = EpicPage()
    assert nextjs_choice.reveal_item(page, page.url) is False
    assert page.waited == 2_000  # the page's first settle only; no 10 s hunt


def test_a_page_without_a_redeem_button_is_not_keyless():
    page = EpicPage(["Open menu", "Logout", "Link Account", "English"])
    assert nextjs_choice.failure_reason(page) == NO_BUTTON  # The Outer Worlds 2, for now


# -- the status -------------------------------------------------------------------


def test_keyless_is_not_revealable_but_still_warns_before_its_deadline():
    row = _row(status=KEYLESS)
    assert key_status(row, NOW) == KEYLESS
    info = row_json(row, NOW)
    assert not info["revealable"] and info["month"] is None
    assert info["days_left"] == 42
    assert [e.row for e in expiring_soon([row], 60, NOW)] == [row]


def test_a_passed_deadline_is_still_expired_and_a_key_still_wins():
    assert key_status(_row(status=KEYLESS, deadline="2026-12-01"), NOW) == "expired"
    assert key_status(_row(status=KEYLESS, key="AAAAA-BBBBB-CCCCC"), NOW) == "revealed"


def test_an_epic_game_with_a_key_is_untouched():
    # Fort Solis (January 2025 Choice) came as a real Epic key.
    fort_solis = _row("Fort Solis")
    assert key_status(fort_solis, NOW) == "unrevealed"
    assert row_json(fort_solis, NOW)["revealable"]


def test_a_fresh_export_keeps_the_mark(tmp_path):
    csv = tmp_path / "keys.csv"
    flows.export([_row(status=KEYLESS)], csv)
    rows, _ = flows.export([_row()], csv, merge=True)  # the export can't see it
    assert key_status(rows[0], NOW) == KEYLESS


def test_counts_include_keyless():
    assert words.key_split(["revealed", "keyless"]) == "1 revealed, 1 keyless."


# -- flows -------------------------------------------------------------------------


def test_reveal_all_skips_keyless_without_calling_it_a_failure(monkeypatch):
    answers = {
        "pegasus-expedition": (None, KEYLESS),
        "the-lamplighters-league": (None, KEYLESS),
        "tunic": (ItemState("Tunic", "", "steam", "KEY-T", "", ""), ""),
    }
    monkeypatch.setattr(
        nextjs_choice, "reveal_one_detailed",
        lambda c, url: answers[url.removeprefix(CONTENT_URL)],
    )
    marked: list[str] = []

    result = flows.reveal_many(
        object(), [_row(), _row("The Lamplighters League"), _row("Tunic", platform="steam")],
        on_keyless=lambda row: marked.append(row.game_title), sleep=lambda s: None,
    )

    assert marked == ["Pegasus Expedition", "The Lamplighters League"]
    assert result.failed == 0 and len(result.revealed) == 1 and not result.gave_up
    line = words.reveal_all_summary(
        1, 0, 3, keyless=["Pegasus Expedition", "The Lamplighters League"]
    )
    assert "Pegasus Expedition, The Lamplighters League have no key" in line
    assert "couldn't be revealed" not in line


def test_the_activity_line_says_there_is_no_key(monkeypatch):
    monkeypatch.setattr(nextjs_choice, "reveal_one_detailed", lambda c, u: (None, KEYLESS))
    reports: list[str] = []
    flows.reveal_one_result(object(), _row(), report=reports.append)
    assert "Pegasus Expedition has no key to reveal" in flows.plain(reports[-1])


def test_a_month_reveal_marks_and_names_keyless_games(monkeypatch):
    item = MonthItem("e1", "Pegasus Expedition", "January 2025 Humble Choice", CONTENT_URL + "e1")
    monkeypatch.setattr(nextjs_choice, "list_month_items", lambda *a, **k: [item])
    monkeypatch.setattr(nextjs_choice, "reveal_item", lambda page, url: False)
    monkeypatch.setattr(nextjs_choice, "failure_reason", lambda page: KEYLESS)
    monkeypatch.setattr(nextjs_choice, "keyless_store", lambda page: "Epic Games")

    class Context:
        def new_page(self):
            return EpicPage()

    failures: list[tuple[str, str]] = []
    rows, _ = nextjs_choice.claim_month(Context(), "january-2025", delay_s=0, failures=failures)
    assert rows[0].key_status == KEYLESS and failures == [("Pegasus Expedition", KEYLESS)]
    line = flows.not_revealed_summary("January 2025", failures)
    assert "Pegasus Expedition (no key: redeemed on a linked store account" in line
    assert GONE not in line


def test_the_export_logs_an_epic_entrys_shape_without_its_key(caplog):
    entry = {
        "id": "e1", "title": "Pegasus Expedition", "subTitle": "January 2025 Humble Choice",
        "entitlements": {"keys": [{
            "type": "epic", "machineName": "pegasusexpedition_choice_epic_keyless",
            "redemptionData": {"keyFormatted": "ABCDE-FGHIJ-KLMNO", "code": "1A2B3-C4D5E"},
        }]},
    }
    with caplog.at_level(logging.DEBUG, logger="humble_bundle_keys.nextjs_choice"):
        nextjs_choice.keyed_items([{"results": [entry]}])
    logged = caplog.text
    assert "pegasusexpedition_choice_epic_keyless" in logged
    assert "ABCDE" not in logged and "1A2B3" not in logged


# -- the app ------------------------------------------------------------------------


@pytest.fixture
def api(monkeypatch, tmp_path):
    pytest.importorskip("webview")
    from humble_bundle_keys.gui import app

    class Closable:
        def close(self) -> None:
            pass

    class FakePlaywright:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(app, "SETTINGS_PATH", tmp_path / "gui.json")
    monkeypatch.setattr(app, "sync_playwright", FakePlaywright)
    monkeypatch.setattr(app, "get_authenticated_context", lambda p, o: (Closable(), Closable()))
    a = app.Api()
    a._csv_path = tmp_path / "keys.csv"
    return a


def test_the_app_marks_a_keyless_game_and_stops_offering_it(api, monkeypatch, tmp_path):
    monkeypatch.setattr(nextjs_choice, "reveal_one_detailed", lambda c, u: (None, KEYLESS))
    row = _row()
    api._rows = [row, _row("Tunic", platform="steam")]

    r = api.reveal_key(row.humble_url, confirmed=True)

    assert r["reason"] == KEYLESS and r["rows"][0]["status"] == KEYLESS
    assert read_csv(tmp_path / "keys.csv")[0].key_status == KEYLESS
    assert api.reveal_key_prompt(row.humble_url)["ok"] is False
    prompt = api.reveal_all_prompt()
    assert prompt["count"] == 1 and "1 game in the table has no key" in prompt["body"]
