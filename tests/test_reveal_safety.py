"""0.12.1: export's second try, and reveals that end early without losing keys."""

from __future__ import annotations

import pytest

from humble_bundle_keys import flows, nextjs_choice
from humble_bundle_keys.expiry import KEYLESS, UNAVAILABLE
from humble_bundle_keys.exporter import read_csv
from humble_bundle_keys.models import ExtractStats, GameKey
from humble_bundle_keys.nextjs_choice import (
    CONTENT_URL,
    GONE,
    SIGNED_OUT,
    WINDOW_CLOSED,
    ItemState,
    LibraryUnavailable,
    MonthItem,
)

MONTH = "May 2025 Humble Choice"
CLOSED = "Target page, context or browser has been closed"


def _row(name: str, key: str = "", status: str = "") -> GameKey:
    return GameKey(name, "steam", key, MONTH, humble_url=CONTENT_URL + name, key_status=status)


def _item(name: str) -> MonthItem:
    return MonthItem(name, name, MONTH, CONTENT_URL + name)


def _state(key: str) -> ItemState:
    return ItemState("", MONTH, "steam", key, "", "")


class Page:
    def __init__(self, body: str = "", url: str = CONTENT_URL + "x", status=None) -> None:
        self.body, self.url = body, url
        if status is not None:
            self.context = Context(status)

    def inner_text(self, selector: str, timeout: int = 0) -> str:
        return self.body

    def query_selector_all(self, selector: str) -> list:
        return []

    def content(self) -> str:
        return ""

    def close(self) -> None:
        pass


class Context:
    """Answers the login service with an HTTP status, and closes like a browser."""

    def __init__(self, status: int = 200) -> None:
        self.request = self
        self.status = status
        self.closed = 0

    def get(self, url: str, **kwargs) -> Context:
        return self

    def json(self) -> dict:
        return {"active": True, "authenticator_assurance_level": "aal2"}

    def new_page(self) -> Page:
        return Page()

    def close(self) -> None:
        self.closed += 1


# -- signed out is not withdrawn -------------------------------------------------


def test_the_login_page_is_signed_out_not_gone():
    page = Page("Log in", url="https://www.humblebundle.com/login?goto=%2Fhome")
    assert nextjs_choice.failure_reason(page) == SIGNED_OUT


@pytest.mark.parametrize(("status", "reason"), [(401, SIGNED_OUT), (200, GONE), (500, GONE)])
def test_page_not_found_asks_whether_we_are_still_signed_in(monkeypatch, status, reason):
    monkeypatch.delenv("HUMBLE_SESSION_COOKIE", raising=False)
    page = Page("The page you requested cannot be found", status=status)
    assert nextjs_choice.failure_reason(page) == reason


def test_reveal_all_stops_when_signed_out_and_marks_nothing(monkeypatch):
    calls: list[str] = []

    def signed_out(context, url):
        calls.append(url)
        return None, SIGNED_OUT

    monkeypatch.setattr(nextjs_choice, "reveal_one_detailed", signed_out)
    marked: list[GameKey] = []
    result = flows.reveal_many(
        object(), [_row("a"), _row("b"), _row("c")],
        on_unavailable=marked.append, sleep=lambda s: None,
    )
    assert result.signed_out and len(calls) == 1 and marked == []


# -- month reveals ----------------------------------------------------------------


@pytest.fixture
def month(monkeypatch):
    """Three games; ``month[name]`` is a key, a failure reason or an exception."""
    answers: dict[str, object] = {}
    tried: list[str] = []
    monkeypatch.setattr(
        nextjs_choice, "list_month_items", lambda *a, **k: [_item(n) for n in answers]
    )

    def reveal_item(page, url):
        name = url.removeprefix(CONTENT_URL)
        tried.append(name)
        page.name = name
        if isinstance(answers[name], Exception):
            raise answers[name]
        return str(answers[name]).startswith("KEY")

    monkeypatch.setattr(nextjs_choice, "reveal_item", reveal_item)
    monkeypatch.setattr(
        nextjs_choice, "read_item_state", lambda page, url: _state(answers[page.name])
    )
    monkeypatch.setattr(nextjs_choice, "failure_reason", lambda page: answers[page.name])
    return answers, tried


def test_known_keyless_games_do_not_use_up_the_count(month):
    answers, tried = month
    answers.update(epic=KEYLESS, a="KEY-A", b="KEY-B")
    rows, revealed = nextjs_choice.claim_month(
        Context(), "may-2025", max_claims=2, delay_s=0, skip={CONTENT_URL + "epic"}
    )
    assert revealed == 2 and tried == ["a", "b"]
    assert [r.game_title for r in rows] == ["a", "b"]  # the table keeps its own epic row


@pytest.mark.parametrize(
    ("ending", "reason"), [(RuntimeError(CLOSED), WINDOW_CLOSED), (SIGNED_OUT, SIGNED_OUT)]
)
def test_a_month_that_ends_early_returns_the_keys_it_revealed(month, ending, reason):
    answers, tried = month
    answers.update(a="KEY-A", b=ending, c="KEY-C")
    failures: list[tuple[str, str]] = []
    rows, revealed = nextjs_choice.claim_month(
        Context(), "may-2025", delay_s=0, failures=failures
    )
    assert revealed == 1 and rows[0].key == "KEY-A" and tried == ["a", "b"]
    assert failures == [("b", reason)]
    assert all(r.key_status == "" for r in rows[1:])


# -- the library's second and third try --------------------------------------------


def test_a_crashed_library_page_is_loaded_once_more(monkeypatch):
    tries: list[int] = []

    def load(page, bodies, trigger):
        tries.append(1)
        if len(tries) == 1:
            raise LibraryUnavailable("Oops, something went wrong!")
        return "box"

    monkeypatch.setattr(nextjs_choice, "_load_library", load)

    class Loading(Page):
        def add_init_script(self, script): ...
        def on(self, event, handler): ...
        def wait_for_timeout(self, ms): ...

    assert nextjs_choice._open_library(Loading(), [], None, "a") == "box" and len(tries) == 2


def test_humbles_error_page_is_recognised():
    with pytest.raises(LibraryUnavailable, match="Oops"):
        nextjs_choice._raise_if_crashed(Page("Oops, something went wrong!"))
    nextjs_choice._raise_if_crashed(Page("Library"))


@pytest.fixture
def browsers(monkeypatch):
    opened: list[bool] = []

    def authenticated(playwright, options):
        opened.append(options.headless)
        return Context(), Context()

    monkeypatch.setattr(flows, "get_authenticated_context", authenticated)
    return opened


EXPORT = dict(scraper="library", headless=True, dry_run=True, reveal_keys=False, cache=False)


def test_export_tries_a_visible_window_when_the_hidden_one_cannot_read(monkeypatch, browsers):
    def scrape(context):
        if browsers[-1]:
            raise LibraryUnavailable("Oops")
        return [_row("a")], ExtractStats(total_rows=1)

    monkeypatch.setattr(nextjs_choice, "scrape_library", scrape)
    reports: list[str] = []
    result = flows.collect(object(), flows.RunOptions(**EXPORT), report=reports.append)
    assert browsers == [True, False] and len(result.rows) == 1
    assert any("visible browser window" in line for line in reports)


def test_scheduled_runs_never_open_a_window(monkeypatch, browsers):
    def scrape(context):
        raise LibraryUnavailable("Oops")

    monkeypatch.setattr(nextjs_choice, "scrape_library", scrape)
    with pytest.raises(LibraryUnavailable):
        flows.collect(object(), flows.RunOptions(**EXPORT, no_interactive=True))
    assert browsers == [True]


# -- a CSV that can't be written -----------------------------------------------------


@pytest.fixture
def api(monkeypatch, tmp_path):
    pytest.importorskip("webview")
    from humble_bundle_keys.gui import app

    class FakePlaywright:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(app, "SETTINGS_PATH", tmp_path / "gui.json")
    monkeypatch.setattr(app, "sync_playwright", FakePlaywright)
    monkeypatch.setattr(app, "get_authenticated_context", lambda p, o: (Context(), Context()))
    many = flows.reveal_many
    monkeypatch.setattr(
        flows, "reveal_many", lambda *a, **k: many(*a, **{**k, "sleep": lambda s: None})
    )
    monkeypatch.setattr(
        nextjs_choice, "reveal_one_detailed",
        lambda c, url: (_state("KEY-" + url.removeprefix(CONTENT_URL)), ""),
    )
    a = app.Api()
    a._csv_path = tmp_path / "keys.csv"
    a._rows = [_row("a"), _row("b"), _row("c")]
    return a


def _lock(monkeypatch, path, times: int):
    """Excel on Windows: the first ``times`` writes to ``path`` are refused."""
    real = flows.write_csv
    left = [times]

    def write_csv(rows, output):
        if output == path and left[0]:
            left[0] -= 1
            raise PermissionError("[WinError 5] Access is denied")
        return real(rows, output)

    monkeypatch.setattr(flows, "write_csv", write_csv)


def test_a_locked_csv_does_not_stop_reveal_all_or_lose_a_key(api, monkeypatch, tmp_path):
    csv = tmp_path / "keys.csv"
    _lock(monkeypatch, csv, times=2)  # closed again before the third key
    r = api.reveal_all(confirmed=True, count=3)
    assert r["ok"] and r["revealed"] == 3
    assert {row.key for row in read_csv(csv)} == {"KEY-a", "KEY-b", "KEY-c"}


def test_a_csv_locked_to_the_end_can_be_saved_elsewhere_with_its_old_keys(
    api, monkeypatch, tmp_path
):
    csv, other = tmp_path / "keys.csv", tmp_path / "other.csv"
    flows.export([_row("old", key="KEY-old")], csv)
    _lock(monkeypatch, csv, times=99)
    monkeypatch.setattr(api, "_ask_save_path", lambda: other)
    api.reveal_all(confirmed=True, count=3)
    assert {row.key for row in read_csv(other)} == {"KEY-a", "KEY-b", "KEY-c", "KEY-old"}


def test_declining_to_save_elsewhere_keeps_the_keys_on_screen(api, monkeypatch, tmp_path):
    _lock(monkeypatch, tmp_path / "keys.csv", times=99)
    monkeypatch.setattr(api, "_ask_save_path", lambda: None)
    r = api.reveal_all(confirmed=True, count=3)
    assert r["ok"] and [row.key for row in api._rows] == ["KEY-a", "KEY-b", "KEY-c"]


def test_the_month_reveal_leaves_out_games_known_to_have_no_key(api, monkeypatch):
    seen = {}

    def claim_month(context, opts, **kwargs):
        seen.update(kwargs, cap=opts.max_claims)
        return [], 0

    monkeypatch.setattr(flows, "claim_month", claim_month)
    api._rows += [_row("epic", status=KEYLESS), _row("gone", status=UNAVAILABLE)]
    api.reveal_month("may-2025", confirmed=True)
    assert seen["skip"] == {CONTENT_URL + "epic", CONTENT_URL + "gone"} and seen["cap"] == 3
