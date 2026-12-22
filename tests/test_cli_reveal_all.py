"""--reveal-all on the command line, and the app's live progress (0.13.0)."""

from __future__ import annotations

import json

import pytest

from humble_bundle_keys import auth, cli, flows, nextjs_choice
from humble_bundle_keys.exporter import read_csv
from humble_bundle_keys.models import ExtractStats, GameKey
from humble_bundle_keys.nextjs_choice import CONTENT_URL, GONE, SIGNED_OUT, ItemState


def _row(name: str, key: str = "", deadline: str = "") -> GameKey:
    return GameKey(
        name, "steam", key, "May 2025 Humble Choice",
        redemption_deadline=deadline, humble_url=CONTENT_URL + name,
    )


class Closable:
    def close(self) -> None:
        pass


class FakePlaywright:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.fixture
def run(monkeypatch, tmp_path):
    """run(*flags) -> exit code. ``run.tried`` lists the games opened, in order;
    ``run.answers`` overrides what a game's reveal gives."""
    library = [
        _row("late", deadline="2099-06-01"), _row("soon", deadline="2099-01-01"),
        _row("never"), _row("have", key="KEY-have"),
    ]

    def reveal(context, url):
        name = url.removeprefix(CONTENT_URL)
        go.tried.append(name)
        answer = go.answers.get(name, "KEY-" + name)
        if isinstance(answer, BaseException):
            raise answer
        if answer in (GONE, SIGNED_OUT):
            return None, answer
        return ItemState("", "", "steam", answer, "", ""), ""

    def go(*flags: str) -> int:
        return cli.main(
            ["--reveal-all", "-o", str(go.csv), "--no-log-file", "--claim-delay-s", "0", *flags]
        )

    go.tried, go.answers, go.csv = [], {}, tmp_path / "keys.csv"
    monkeypatch.setattr(cli, "sync_playwright", FakePlaywright)
    monkeypatch.setattr(
        flows, "collect",
        lambda p, opts, **k: flows.RunResult(rows=list(library), stats=ExtractStats()),
    )
    monkeypatch.setattr(
        auth, "get_authenticated_context",
        lambda p, o: (go.__dict__.setdefault("headless", o.headless), (Closable(), Closable()))[1],
    )
    monkeypatch.setattr(nextjs_choice, "reveal_one_detailed", reveal)
    return go


def _keys(path) -> dict[str, str]:
    return {r.game_title: r.key for r in read_csv(path) if r.key}


def test_it_reveals_everything_soonest_first_in_a_visible_window(run):
    assert run("--yes") == 0
    assert run.tried == ["soon", "late", "never"] and run.headless is False
    assert _keys(run.csv) == {n: "KEY-" + n for n in ("soon", "late", "never", "have")}


def test_it_asks_first(run, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda prompt: "no")
    assert run() == 0 and run.tried == []


def test_a_dry_run_reveals_nothing(run):
    assert run("--dry-run") == 0 and run.tried == []


def test_max_claims_caps_the_run(run):
    assert run("--yes", "--max-claims", "1") == 0 and run.tried == ["soon"]


def test_ctrl_c_keeps_what_was_revealed(run):
    run.answers["late"] = KeyboardInterrupt()
    assert run("--yes") == 130
    assert _keys(run.csv) == {"soon": "KEY-soon", "have": "KEY-have"}


def test_signed_out_ends_the_run_with_a_failing_exit_code(run):
    run.answers["late"] = SIGNED_OUT
    assert run("--yes") == 1 and run.tried == ["soon", "late"]
    assert {r.key_status for r in read_csv(run.csv)} == {"revealed", "unrevealed"}


def test_it_never_overwrites_keys_already_in_the_file(run):
    flows.export([_row("old", key="KEY-old")], run.csv)
    run("--yes")  # no --merge given
    assert _keys(run.csv)["old"] == "KEY-old"


def test_a_file_it_cannot_write_stops_it_before_revealing(run, monkeypatch):
    def locked(rows, path):
        raise PermissionError("Access is denied")

    monkeypatch.setattr(flows, "write_csv", locked)
    assert run("--yes") == 1 and run.tried == []


def test_a_file_locked_part_way_ends_up_next_to_it(run, monkeypatch):
    real, writes = flows.write_csv, []

    def write(rows, path):
        writes.append(path)
        if path == run.csv and len(writes) > 1:
            raise PermissionError("Access is denied")
        return real(rows, path)

    monkeypatch.setattr(flows, "write_csv", write)
    assert run("--yes") == 0
    assert len(_keys(run.csv.with_name("keys-revealed.csv"))) == 4


@pytest.mark.parametrize(
    "other",
    [["--browser-claim"], ["--claim-choice"], ["--membership-only", "may-2025"], ["--no-reveal"]],
)
def test_it_refuses_flags_that_contradict_it(run, other):
    with pytest.raises(SystemExit) as stopped:
        run(*other)
    assert stopped.value.code == 2 and run.tried == []


def test_the_app_shows_each_key_as_it_lands(monkeypatch, tmp_path):
    pytest.importorskip("webview")
    from humble_bundle_keys.gui import app

    monkeypatch.setattr(app, "SETTINGS_PATH", tmp_path / "gui.json")
    monkeypatch.setattr(app, "sync_playwright", FakePlaywright)
    monkeypatch.setattr(app, "get_authenticated_context", lambda p, o: (Closable(), Closable()))
    many = flows.reveal_many
    monkeypatch.setattr(
        flows, "reveal_many", lambda *a, **k: many(*a, **{**k, "sleep": lambda s: None})
    )
    monkeypatch.setattr(
        nextjs_choice, "reveal_one_detailed",
        lambda c, url: (ItemState("", "", "steam", "SECRET-KEY-1", "", ""), "")
        if url.endswith("a") else (None, GONE),
    )
    api = app.Api()
    api._csv_path = tmp_path / "keys.csv"
    api._rows = [_row("a"), _row("b")]
    sent: list[str] = []
    monkeypatch.setattr(api, "_js", sent.append)

    api.reveal_all(confirmed=True, count=2)

    progress = [s.split("hbk.")[-1] for s in sent if "progress" in s]
    assert progress == ["progress(1, 2)", "progress(2, 2)"]
    tables = [json.loads(s.split("hbk.rows(")[1][:-1]) for s in sent if "hbk.rows(" in s]
    assert [[r["status"] for r in t["rows"]] for t in tables] == [
        ["revealed", "unrevealed"], ["revealed", "unavailable"],
    ]
    assert not any("SECRET-KEY-1" in s for s in sent)  # the table never carries keys
