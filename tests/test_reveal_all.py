"""Revealing every unrevealed key from the desktop app (Reveal all)."""

from __future__ import annotations

import pytest

from humble_bundle_keys import flows, nextjs_choice
from humble_bundle_keys.exporter import read_csv
from humble_bundle_keys.gui import words
from humble_bundle_keys.models import GameKey
from humble_bundle_keys.nextjs_choice import CONTENT_URL, ItemState


def _patch_reveal(monkeypatch, fake):
    """Stand in for Humble: ``fake(context, url)`` returns an ItemState or None."""
    def detailed(context, url):
        state = fake(context, url)
        return state, "" if state else nextjs_choice.NO_BUTTON
    monkeypatch.setattr(nextjs_choice, "reveal_one_detailed", detailed)



def _row(title: str, key: str = "", deadline: str = "", url: str | None = None) -> GameKey:
    return GameKey(
        title, "steam", key, "May 2025 Humble Choice",
        redemption_deadline=deadline,
        humble_url=CONTENT_URL + title.lower().replace(" ", "-") if url is None else url,
    )


def _state(title: str, key: str) -> ItemState:
    return ItemState(title, "May 2025 Humble Choice", "steam", key, "", "")


def _fake_reveal(keys: dict[str, object]):
    """nextjs_choice.reveal_one that answers from {url suffix: key, None or exception}."""
    def reveal(context, url):
        answer = keys[url.removeprefix(CONTENT_URL)]
        if isinstance(answer, Exception):
            raise answer
        return None if answer is None else _state(url, answer)
    return reveal


# -- flows.reveal_many ---------------------------------------------------------


def test_reveal_many_saves_each_key_and_skips_failures(monkeypatch):
    _patch_reveal(monkeypatch, _fake_reveal({"a": "KEY-A", "b": None, "c": "KEY-C"}))
    saved: list[tuple[str, str]] = []
    pauses: list[float] = []

    result = flows.reveal_many(
        object(), [_row("A"), _row("B"), _row("C")],
        on_revealed=lambda old, new: saved.append((old.game_title, new.key)),
        delay_s=3.0, sleep=pauses.append,
    )

    assert saved == [("A", "KEY-A"), ("C", "KEY-C")]
    assert [r.key for r in result.revealed] == ["KEY-A", "KEY-C"]
    assert result.failed == 1 and not result.stopped and not result.gave_up
    assert pauses == [3.0, 3.0]  # between keys, not before the first


def test_reveal_many_stops_when_asked(monkeypatch):
    _patch_reveal(monkeypatch, _fake_reveal({"a": "KEY-A", "b": "KEY-B"}))
    asked = iter([False, True])
    reports: list[str] = []

    result = flows.reveal_many(
        object(), [_row("A"), _row("B")], report=reports.append,
        should_stop=lambda: next(asked), sleep=lambda s: None,
    )

    assert [r.key for r in result.revealed] == ["KEY-A"] and result.stopped
    assert any("Stopped after 1 of 2" in line for line in reports)


def test_reveal_many_gives_up_after_errors_in_a_row(monkeypatch):
    boom = RuntimeError("Timeout 60000ms exceeded while loading the page")
    answers = {"a": boom, "b": "KEY-B", "c": boom, "d": boom, "e": boom, "f": "KEY-F"}
    _patch_reveal(monkeypatch, _fake_reveal(answers))
    rows = [_row(t) for t in "ABCDEF"]

    result = flows.reveal_many(object(), rows, sleep=lambda s: None)

    # One error, then a key (the count starts again), then three in a row.
    assert [r.key for r in result.revealed] == ["KEY-B"]
    assert result.gave_up and result.failed == 4


# -- words ---------------------------------------------------------------------


def test_confirm_says_how_many_and_how_long():
    title, body, button = words.reveal_all_confirm(40)
    assert title == "Reveal all 40 unrevealed keys?" and button == "Reveal 40 keys"
    assert "claimed" in body and "expire soonest" in body
    assert "about 10 minutes" in body and "Stop" in body


def test_confirm_mentions_keys_it_cannot_reach():
    _, body, _ = words.reveal_all_confirm(1, stuck=2)
    assert "2 other unrevealed keys can't be revealed" in body
    assert "Export your keys again" in body
    assert "can't be revealed" not in words.reveal_all_confirm(1)[1]


def test_nothing_to_reveal_says_what_to_do():
    assert "Export my keys" in words.reveal_all_nothing()
    assert "1 key is unrevealed" in words.reveal_all_nothing(stuck=1)


# -- the app -------------------------------------------------------------------


@pytest.fixture
def api(monkeypatch, tmp_path):
    pytest.importorskip("webview")
    from humble_bundle_keys.gui import app

    monkeypatch.setattr(app, "SETTINGS_PATH", tmp_path / "gui.json")
    a = app.Api()
    a._csv_path = tmp_path / "keys.csv"
    return a


def _fake_browser(monkeypatch):
    from humble_bundle_keys.gui import app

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
    monkeypatch.setattr(flows, "reveal_many", _no_pause(flows.reveal_many))


def _no_pause(reveal_many):
    def wrapped(*args, **kwargs):
        return reveal_many(*args, **{**kwargs, "sleep": lambda s: None})
    return wrapped


def test_prompt_counts_only_keys_it_can_reveal(api):
    old_row = _row("Old", url="https://www.humblebundle.com/downloads?key=xyz")
    api._rows = [_row("A"), _row("B", key="DONE"), _row("C", deadline="Expired"), old_row]
    prompt = api.reveal_all_prompt()
    assert prompt["ok"] and prompt["count"] == 1
    assert "1 other unrevealed key" in prompt["body"]

    api._rows = [_row("B", key="DONE")]
    assert api.reveal_all_prompt()["ok"] is False


def test_nothing_happens_until_confirmed(api, monkeypatch):
    _patch_reveal(monkeypatch, lambda context, url: pytest.fail("opened Humble"))
    api._rows = [_row("A")]
    assert api.reveal_all()["cancelled"] is True


def test_reveal_all_saves_as_it_goes_soonest_first_and_caps_at_the_count(
    api, monkeypatch, tmp_path
):
    _fake_browser(monkeypatch)
    csv = tmp_path / "keys.csv"
    order: list[str] = []
    seen_on_disk: list[set[str]] = []

    def reveal(context, url):
        name = url.removeprefix(CONTENT_URL)
        # What the CSV held when this key started: the earlier keys are saved.
        seen_on_disk.append({r.key for r in read_csv(csv)} if csv.exists() else set())
        order.append(name)
        return _state(name, f"KEY-{name.upper()}")

    _patch_reveal(monkeypatch, reveal)
    api._rows = [
        _row("Late", deadline="2027-06-01"),
        _row("Soon", deadline="2027-01-05"),
        _row("Never"),  # no deadline: last
        _row("Kept", key="OLD-KEY"),
    ]

    r = api.reveal_all(confirmed=True, count=2)

    assert r["ok"] and r["revealed"] == 2 and r["failed"] == 0 and not r["stopped"]
    assert order == ["soon", "late"]  # soonest deadline first; "never" over the cap
    assert "KEY-SOON" in seen_on_disk[1]  # saved before the second key started
    keys = {row.game_title: row.key for row in read_csv(csv)}
    assert keys["Soon"] == "KEY-SOON" and keys["Late"] == "KEY-LATE"
    assert keys["Kept"] == "OLD-KEY" and keys["Never"] == ""


def test_stop_ends_the_run_and_keeps_what_was_revealed(api, monkeypatch, tmp_path):
    _fake_browser(monkeypatch)

    def reveal(context, url):
        api.stop_reveal()  # the reader clicks Stop while the first key is revealing
        return _state(url, "KEY-1")

    _patch_reveal(monkeypatch, reveal)
    api._rows = [_row("A"), _row("B")]

    r = api.reveal_all(confirmed=True, count=2)

    assert r["stopped"] and r["revealed"] == 1
    assert [row.key for row in read_csv(tmp_path / "keys.csv")].count("KEY-1") == 1
    assert api.reveal_all_prompt()["count"] == 1  # B is still waiting
