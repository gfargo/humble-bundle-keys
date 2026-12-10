"""The flows the CLI and GUI share: confirm callbacks, progress, browser launch."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from playwright.sync_api import Error as PlaywrightError

from humble_bundle_keys import auth, flows
from humble_bundle_keys.models import GameKey


class Recorder:
    def __init__(self, answer: bool) -> None:
        self.answer = answer
        self.asked: list[str] = []
        self.reports: list[str] = []

    def confirm(self, message: str) -> bool:
        self.asked.append(message)
        return self.answer

    def report(self, message: str) -> None:
        self.reports.append(message)


@pytest.fixture
def fake_claim(monkeypatch):
    calls = []

    def claim_month(context, slug, **kwargs):
        calls.append((slug, kwargs))
        return [GameKey("Game", "steam", "AAAAA-BBBBB-CCCCC", "May 2025 Humble Choice")], 1

    monkeypatch.setattr("humble_bundle_keys.nextjs_choice.claim_month", claim_month)
    return calls


def test_claim_month_asks_before_revealing_and_stops_on_no(fake_claim):
    rec = Recorder(answer=False)
    opts = flows.RunOptions(membership_only="may-2025")
    rows, revealed = flows.claim_month(object(), opts, rec.report, rec.confirm)
    assert (rows, revealed) == ([], 0)
    assert len(rec.asked) == 1 and "May 2025" in rec.asked[0]
    assert fake_claim == []
    assert any("Aborted by user" in m for m in rec.reports)


def test_claim_month_goes_ahead_on_yes(fake_claim):
    rec = Recorder(answer=True)
    opts = flows.RunOptions(membership_only="may-2025", claim_delay_s=0)
    rows, revealed = flows.claim_month(object(), opts, rec.report, rec.confirm)
    assert revealed == 1 and rows[0].key
    assert fake_claim[0][0] == "may-2025"


@pytest.mark.parametrize(
    "opts",
    [
        flows.RunOptions(membership_only="may-2025", yes=True),
        flows.RunOptions(membership_only="may-2025", dry_run=True),
        flows.RunOptions(membership_only="may-2025", reveal_keys=False),
    ],
)
def test_claim_month_does_not_ask_when_nothing_changes_or_yes(fake_claim, opts):
    rec = Recorder(answer=False)
    flows.claim_month(object(), opts, rec.report, rec.confirm)
    assert rec.asked == []
    assert len(fake_claim) == 1


def test_claim_month_defaults_to_refusing(fake_claim):
    # Without a confirm callback nothing state-changing happens.
    rows, _ = flows.claim_month(object(), flows.RunOptions(membership_only="may-2025"))
    assert rows == [] and fake_claim == []


def test_claim_choice_stops_on_no(monkeypatch):
    monkeypatch.setattr("humble_bundle_keys.choice.looks_like_choice_order", lambda o: True)
    monkeypatch.setattr("humble_bundle_keys.choice.unclaimed_choice_tpks", lambda o: [1, 2])

    def boom(*a, **k):  # pragma: no cover - must not be reached
        raise AssertionError("claimed after the user said no")

    monkeypatch.setattr(flows, "ChoiceClaimer", boom)
    rec = Recorder(answer=False)
    got = flows.claim_choice(object(), [{}], flows.RunOptions(), rec.report, rec.confirm)
    assert got == ([], 0)
    assert "2 Choice game(s)" in rec.asked[0]


def test_terminal_confirm(monkeypatch):
    from humble_bundle_keys.cli import _terminal_confirm

    monkeypatch.setattr("builtins.input", lambda prompt: " YES ")
    assert _terminal_confirm("anything") is True
    monkeypatch.setattr("builtins.input", lambda prompt: "y")
    assert _terminal_confirm("anything") is False

    def eof(prompt):
        raise EOFError

    monkeypatch.setattr("builtins.input", eof)
    assert _terminal_confirm("anything") is False


def test_effective_headless():
    rec = Recorder(answer=True)
    assert flows.effective_headless(flows.RunOptions(), rec.report) is False
    assert "Forcing" in rec.reports[0]
    read_only = flows.RunOptions(dry_run=True, reveal_keys=False)
    assert flows.effective_headless(read_only) is True


def test_plain_strips_markup():
    assert flows.plain("[green]Saved[/] 3 keys") == "Saved 3 keys"


class FakeChromium:
    def __init__(self, installed):
        self.installed = installed
        self.tried = []

    def launch(self, headless, channel=None):
        name = channel or "chromium"
        self.tried.append(name)
        if name not in self.installed:
            raise PlaywrightError(f"Chromium distribution '{name}' is not found\nmore")
        return f"browser:{name}"


class FakePlaywright:
    def __init__(self, installed):
        self.chromium = FakeChromium(installed)


@pytest.fixture(autouse=False)
def fresh_channel(monkeypatch):
    monkeypatch.setattr(auth, "_working_channel", None)
    monkeypatch.delenv(auth.BROWSER_ENV_VAR, raising=False)


def test_launch_prefers_installed_chrome(fresh_channel):
    pw = FakePlaywright({"chrome", "chromium"})
    assert auth.launch_browser(pw, headless=True) == "browser:chrome"


def test_launch_falls_back_to_edge_then_chromium(fresh_channel):
    pw = FakePlaywright({"msedge"})
    assert auth.launch_browser(pw, headless=True) == "browser:msedge"
    pw = FakePlaywright({"chromium"})
    auth._working_channel = None
    assert auth.launch_browser(pw, headless=True) == "browser:chromium"
    assert pw.chromium.tried == ["chrome", "msedge", "chromium"]
    # The channel that worked is reused without retrying the others.
    assert auth.launch_browser(pw, headless=True) == "browser:chromium"
    assert pw.chromium.tried == ["chrome", "msedge", "chromium", "chromium"]


def test_launch_env_var_forces_a_browser(fresh_channel, monkeypatch):
    monkeypatch.setenv(auth.BROWSER_ENV_VAR, "chromium")
    pw = FakePlaywright({"chrome", "chromium"})
    assert auth.launch_browser(pw, headless=True) == "browser:chromium"


def test_launch_reports_every_failure(fresh_channel):
    with pytest.raises(auth.AuthError) as exc:
        auth.launch_browser(FakePlaywright(set()), headless=True)
    message = str(exc.value)
    assert "Install Google Chrome or Microsoft Edge" in message
    assert "chrome:" in message and "msedge:" in message and "more" not in message


def test_gui_rows():
    from humble_bundle_keys.gui.rows import choice_slug, row_json

    now = datetime(2026, 12, 5, tzinfo=timezone.utc)
    assert choice_slug("May 2025 Humble Choice") == "may-2025"
    assert choice_slug("November 2019 Humble Monthly") == "november-2019"
    assert choice_slug("Humble Devolver Bundle") is None

    soon = row_json(
        GameKey("Soon", "steam", "", "May 2025 Humble Choice",
                redemption_deadline="2026-12-20T00:00:00Z"),
        now,
    )
    assert soon["status"] == "unrevealed" and soon["days_left"] == 15
    assert soon["month"] == "may-2025" and soon["deadline"] == "2026-12-20"

    kept = row_json(GameKey("Kept", "steam", "AAAAA", "May 2025 Humble Choice"), now)
    assert kept["status"] == "revealed" and kept["month"] is None
    assert "key" not in kept  # keys stay in the CSV, not the page


def test_no_browser_is_an_auth_error(fresh_channel):
    with pytest.raises(auth.NoBrowserError):
        auth.launch_browser(FakePlaywright(set()), headless=True)
    assert issubclass(auth.NoBrowserError, auth.AuthError)


def test_install_chromium_runs_the_bundled_driver(monkeypatch):
    calls = []

    class Done:
        def __init__(self, code, err=""):
            self.returncode, self.stdout, self.stderr = code, "", err

    monkeypatch.setattr(auth.subprocess, "run", lambda cmd, **kw: calls.append(cmd) or Done(0))
    auth.install_chromium()
    assert calls[0][-2:] == ["install", "chromium"]

    monkeypatch.setattr(auth.subprocess, "run", lambda cmd, **kw: Done(1, "boom\nno network"))
    with pytest.raises(auth.AuthError, match="no network"):
        auth.install_chromium()


def test_default_browsers_path_is_playwrights():
    assert auth.default_browsers_path().name == "ms-playwright"
