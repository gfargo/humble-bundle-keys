"""Keys Humble withdrew (page not found), keys out of stock, and interrupted loads.

From a tester's Windows run on 0.10.6: Streets of Rage 4 and three June 2026
Choice games were still in the library list, with deadlines months away, but
their pages said "page not found". Each Reveal tried again and failed the
same way. Marvel's Guardians of the Galaxy opened Humble's "Unable to Redeem:
temporarily out of stock" dialog. One page load failed with net::ERR_ABORTED
and worked on the next click.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from humble_bundle_keys import flows, nextjs_choice
from humble_bundle_keys.expiry import UNAVAILABLE, expiring_soon, key_status
from humble_bundle_keys.exporter import read_csv
from humble_bundle_keys.gui import words
from humble_bundle_keys.gui.rows import row_json
from humble_bundle_keys.models import GameKey
from humble_bundle_keys.nextjs_choice import (
    CONTENT_URL,
    GONE,
    NO_BUTTON,
    OUT_OF_STOCK,
    ItemState,
    MonthItem,
)

NOW = datetime(2026, 12, 19, tzinfo=timezone.utc)
NOT_FOUND = (
    "The page you requested cannot be found. This could be because the page has moved, "
    "no longer exists, or you typed in the wrong URL."
)
OUT_OF_STOCK_DIALOG = (
    "Unable to Redeem\nThis is temporarily out of stock. We will email you when it is "
    "available again.\nContact Support\nClose"
)


def _row(title: str = "Streets of Rage 4", key: str = "", status: str = "") -> GameKey:
    return GameKey(
        title, "steam", key, "December 2025 Humble Choice",
        redemption_deadline="2027-01-06T17:00:00.000Z",
        humble_url=CONTENT_URL + title.lower().replace(" ", "-"),
        key_status=status,
    )


class FakePage:
    def __init__(self, body: str = "", url: str = CONTENT_URL + "x") -> None:
        self.body = body
        self.url = url
        self.loads: list[str] = []
        self.fail_with: list[Exception] = []
        self.closed = False

    def inner_text(self, selector: str, timeout: int = 0) -> str:
        return self.body if selector == "body" else ""

    def goto(self, url: str, **kwargs) -> None:
        self.loads.append(url)
        if self.fail_with:
            raise self.fail_with.pop(0)

    def wait_for_timeout(self, ms: int) -> None:
        pass

    def query_selector_all(self, selector: str) -> list:
        return []

    def close(self) -> None:
        self.closed = True


# -- telling the failures apart ------------------------------------------------


def test_humbles_out_of_stock_dialog_is_out_of_stock():
    assert nextjs_choice.failure_reason(FakePage(OUT_OF_STOCK_DIALOG)) == OUT_OF_STOCK


def test_page_not_found_is_gone():
    assert nextjs_choice.failure_reason(FakePage(NOT_FOUND)) == GONE


def test_a_redirect_off_the_library_entry_is_gone():
    store = FakePage("Streets of Rage 4\nAdd to Cart", url="https://www.humblebundle.com/store/x")
    assert nextjs_choice.failure_reason(store) == GONE


def test_anything_else_is_only_a_missing_button():
    # An unfamiliar entry page must not mark the key withdrawn: if Humble
    # renamed its button, every key would look gone.
    page = FakePage("Streets of Rage 4\nRedeem on Steam\nAdd to Cart")
    assert nextjs_choice.failure_reason(page) == NO_BUTTON


def test_an_aborted_load_is_tried_once_more():
    page = FakePage()
    page.fail_with = [RuntimeError("net::ERR_ABORTED at https://www.humblebundle.com/...")]
    nextjs_choice._goto(page, CONTENT_URL + "nine-sols")
    assert page.loads == [CONTENT_URL + "nine-sols"] * 2


def test_other_load_errors_are_not_retried():
    page = FakePage()
    page.fail_with = [RuntimeError("Target page, context or browser has been closed")]
    with pytest.raises(RuntimeError):
        nextjs_choice._goto(page, CONTENT_URL + "x")
    assert len(page.loads) == 1


def test_a_page_not_found_stops_looking_for_a_button_at_once():
    page = FakePage(NOT_FOUND)
    assert nextjs_choice.reveal_item(page, CONTENT_URL + "x") is False
    assert len(page.loads) == 1  # no ten-second hunt for a button


def test_reveal_one_detailed_says_why(monkeypatch):
    page = FakePage(NOT_FOUND)

    class Context:
        def new_page(self):
            return page

    monkeypatch.setattr(nextjs_choice, "read_item_state", lambda page, url: None)
    state, reason = nextjs_choice.reveal_one_detailed(Context(), CONTENT_URL + "x")
    assert state is None and reason == GONE and page.closed


# -- the Unavailable status ----------------------------------------------------


def test_an_unavailable_key_is_neither_offered_nor_expiring():
    gone = _row(status=UNAVAILABLE)
    assert key_status(gone, NOW) == UNAVAILABLE
    info = row_json(gone, NOW)
    assert info["status"] == UNAVAILABLE and not info["revealable"] and info["month"] is None
    assert expiring_soon([gone], 30, NOW) == []
    # A key revealed later (Humble restored it) is just revealed.
    assert key_status(_row(key="AAAAA-BBBBB-CCCCC", status=UNAVAILABLE), NOW) == "revealed"


def test_counts_include_unavailable():
    assert words.key_split(["revealed", "unavailable", "unavailable"]) == (
        "1 revealed, 2 unavailable."
    )


def test_a_fresh_export_clears_the_mark(tmp_path):
    csv = tmp_path / "keys.csv"
    flows.export([_row(status=UNAVAILABLE)], csv)
    assert read_csv(csv)[0].key_status == UNAVAILABLE
    # The next export lists the entry again with no status: it's rechecked.
    rows, _ = flows.export([_row()], csv, merge=True)
    assert key_status(rows[0], NOW) == "unrevealed"


# -- flows -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("reason", "says"),
    [
        (GONE, "isn't in your Humble library any more"),
        (OUT_OF_STOCK, "out of keys for Streets of Rage 4"),
        (NO_BUTTON, "no reveal button"),
    ],
)
def test_the_activity_line_says_what_happened(monkeypatch, reason, says):
    monkeypatch.setattr(nextjs_choice, "reveal_one_detailed", lambda c, u: (None, reason))
    reports: list[str] = []
    assert flows.reveal_one_result(object(), _row(), report=reports.append) == (None, reason)
    assert says in reports[-1]


def test_reveal_many_marks_gone_keys_and_lists_out_of_stock(monkeypatch):
    answers = {
        "streets-of-rage-4": (None, GONE),
        "guardians": (None, OUT_OF_STOCK),
        "tunic": (ItemState("Tunic", "", "steam", "KEY-T", "", ""), ""),
    }
    monkeypatch.setattr(
        nextjs_choice, "reveal_one_detailed",
        lambda c, url: answers[url.removeprefix(CONTENT_URL)],
    )
    gone: list[str] = []

    result = flows.reveal_many(
        object(), [_row(), _row("Guardians"), _row("Tunic")],
        on_unavailable=lambda row: gone.append(row.game_title), sleep=lambda s: None,
    )

    assert gone == ["Streets of Rage 4"]
    assert [r.game_title for r in result.out_of_stock] == ["Guardians"]
    assert len(result.revealed) == 1 and result.failed == 2 and not result.gave_up
    line = words.reveal_all_summary(
        1, 2, 3, unavailable=1, out_of_stock=["Guardians"]
    )
    assert "1 key is no longer on Humble" in line
    assert "out of stock for Guardians" in line and "other key" not in line


def test_a_month_reveal_marks_withdrawn_games(monkeypatch):
    item = MonthItem("e1", "Octopath Traveler 2", "June 2026 Humble Choice", CONTENT_URL + "e1")
    monkeypatch.setattr(nextjs_choice, "list_month_items", lambda *a, **k: [item])
    monkeypatch.setattr(nextjs_choice, "reveal_item", lambda page, url: False)
    monkeypatch.setattr(nextjs_choice, "failure_reason", lambda page: GONE)

    class Context:
        def new_page(self):
            return FakePage()

    rows, revealed = nextjs_choice.claim_month(Context(), "june-2026", delay_s=0)
    assert revealed == 0 and rows[0].key_status == UNAVAILABLE


# -- the app ---------------------------------------------------------------------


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


def test_a_gone_key_is_marked_saved_and_not_offered_again(api, monkeypatch, tmp_path):
    monkeypatch.setattr(nextjs_choice, "reveal_one_detailed", lambda c, u: (None, GONE))
    row = _row()
    api._rows = [row, _row("Tunic")]

    r = api.reveal_key(row.humble_url, confirmed=True)

    assert r["ok"] and r["revealed"] == 0 and r["reason"] == GONE
    assert r["rows"][0]["status"] == UNAVAILABLE
    assert read_csv(tmp_path / "keys.csv")[0].key_status == UNAVAILABLE
    assert api.reveal_key_prompt(row.humble_url)["ok"] is False
    assert api.reveal_all_prompt()["count"] == 1  # only Tunic


def test_an_out_of_stock_key_stays_unrevealed(api, monkeypatch):
    monkeypatch.setattr(nextjs_choice, "reveal_one_detailed", lambda c, u: (None, OUT_OF_STOCK))
    row = _row("Guardians")
    api._rows = [row]

    r = api.reveal_key(row.humble_url, confirmed=True)

    assert r["reason"] == OUT_OF_STOCK and r["rows"][0]["status"] == "unrevealed"
    assert api.reveal_key_prompt(row.humble_url)["ok"]  # worth trying later


# -- naming what a month reveal couldn't do (0.11.2) ----------------------------


def test_a_month_reveal_collects_each_failure_with_its_reason(monkeypatch):
    items = [
        MonthItem("e1", "Streets of Rage 4", "December 2025 Humble Choice", CONTENT_URL + "e1"),
        MonthItem("e2", "Guardians", "December 2025 Humble Choice", CONTENT_URL + "e2"),
    ]
    reasons = {CONTENT_URL + "e1": GONE, CONTENT_URL + "e2": OUT_OF_STOCK}
    pages: list[FakePage] = []

    class Context:
        def new_page(self):
            pages.append(FakePage())
            return pages[-1]

    monkeypatch.setattr(nextjs_choice, "list_month_items", lambda *a, **k: items)

    def reveal_item(page, url):
        page.last = url
        return False

    monkeypatch.setattr(nextjs_choice, "reveal_item", reveal_item)
    monkeypatch.setattr(nextjs_choice, "failure_reason", lambda page: reasons[page.last])
    failures: list[tuple[str, str]] = []

    nextjs_choice.claim_month(Context(), "december-2025", delay_s=0, failures=failures)

    assert failures == [("Streets of Rage 4", GONE), ("Guardians", OUT_OF_STOCK)]


def test_the_flow_names_the_games_it_could_not_reveal(monkeypatch):
    def fake_claim_month(context, slug, **kwargs):
        kwargs["failures"].extend([
            ("Streets of Rage 4", GONE),
            ("Guardians", OUT_OF_STOCK),
            ("Outer Worlds 2", NO_BUTTON),
        ])
        return [], 0

    monkeypatch.setattr(nextjs_choice, "claim_month", fake_claim_month)
    reports: list[str] = []
    failures: list[tuple[str, str]] = []
    opts = flows.RunOptions(membership_only="december-2025", yes=True)

    flows.claim_month(object(), opts, report=reports.append, failures=failures)

    line = flows.plain(reports[-1])
    assert line.startswith("Not revealed in December 2025:")
    assert "Streets of Rage 4 (no longer on Humble, now marked Unavailable)" in line
    assert "Guardians (out of stock at Humble, try again later)" in line
    assert "Outer Worlds 2 (no reveal button found" in line
    assert len(failures) == 3


def test_a_month_with_no_failures_adds_no_line(monkeypatch):
    monkeypatch.setattr(nextjs_choice, "claim_month", lambda context, slug, **k: ([], 0))
    reports: list[str] = []
    flows.claim_month(object(), flows.RunOptions(membership_only="may-2025", yes=True),
                      report=reports.append)
    assert not any("Not revealed" in line for line in reports)


def test_the_app_returns_the_names_and_keeps_the_unavailable_mark(api, monkeypatch, tmp_path):
    old = _row()  # Unrevealed in the table, as the export left it
    gone = _row(status=UNAVAILABLE)  # what the month reveal found

    def fake_claim_month(context, slug, **kwargs):
        kwargs["failures"].append(("Streets of Rage 4", GONE))
        return [gone], 0

    monkeypatch.setattr(nextjs_choice, "claim_month", fake_claim_month)
    api._rows = [old]

    r = api.reveal_month("december-2025", confirmed=True)

    assert r["ok"] and r["unavailable"] == ["Streets of Rage 4"]
    assert r["out_of_stock"] == [] and r["not_revealed"] == []
    # The month's fresh row replaces the table's old one, in the app and the file.
    assert [row["status"] for row in r["rows"]] == [UNAVAILABLE]
    assert read_csv(tmp_path / "keys.csv")[0].key_status == UNAVAILABLE


# -- from the tester's run log (0.11.3) -----------------------------------------


class TargetClosedError(Exception):
    """Stands in for playwright's TargetClosedError (matched by name)."""


def test_a_closed_window_ends_reveal_all_at_once_with_the_right_advice(monkeypatch):
    # The log: both month reveals died ~9 s in with "Target page, context or
    # browser has been closed". In Reveal all that used to cost three
    # exceptions and then advice to check the sign-in.
    calls: list[str] = []

    def closed(context, url):
        calls.append(url)
        raise TargetClosedError("Target page, context or browser has been closed")

    monkeypatch.setattr(nextjs_choice, "reveal_one_detailed", closed)
    reports: list[str] = []

    result = flows.reveal_many(
        object(), [_row("A"), _row("B"), _row("C")], report=reports.append,
        sleep=lambda s: None,
    )

    assert len(calls) == 1 and result.window_closed and not result.gave_up
    assert "browser window was closed" in flows.plain(reports[-1])
    assert "signed in" not in reports[-1]


def test_the_app_explains_a_closed_window():
    text = words.error_text(TargetClosedError("Target page, context or browser has been closed"))
    assert text.startswith("The browser window closed before the app was done")
    assert "Leave the window open" in text


class StorePage(FakePage):
    """Streets of Rage 4 at 16:38 in the log: the store page, at the library address."""

    def __init__(self, html: str) -> None:
        super().__init__(
            "Read more about Streets of Rage 4\\nSystem Requirements\\n-10% OFF\\nAdd to Cart"
        )
        self.html = html

    def content(self) -> str:
        return self.html


def _flight(obj: str) -> str:
    import json as _json
    return f'<script>self.__next_f.push([1,{_json.dumps("0:" + obj)}])</script>'


def test_a_store_page_with_no_entitlement_is_gone():
    assert nextjs_choice.failure_reason(StorePage(_flight('{"product":{"name":"SoR4"}}'))) == GONE


def test_a_store_widget_on_a_real_entry_is_not_gone():
    # An entry that still has its entitlement isn't withdrawn, whatever else
    # the page shows; nor is one whose data can't be read.
    owned = StorePage(_flight('{"entitlements":{"keys":[]}}'))
    assert nextjs_choice.failure_reason(owned) == NO_BUTTON
    assert nextjs_choice.failure_reason(StorePage("<html></html>")) == NO_BUTTON
