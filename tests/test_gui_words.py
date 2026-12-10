"""The desktop app's own wording: progress lines, errors, the reveal prompt."""

from __future__ import annotations

import pytest

from humble_bundle_keys.auth import AuthError, NoBrowserError
from humble_bundle_keys.gui import words


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        (
            "Reading the redesigned library pages...",
            "Reading your library. Large libraries take a few minutes.",
        ),
        ("Found 1 library entries with a key", "Found 1 key. Reading their details..."),
        (
            "Library path succeeded — 412 keys (390 revealed)",
            "Read 412 keys from your library.",
        ),
        (
            "--browser-claim (Next.js site): month May 2025, up to 100 item(s), "
            "--claim-delay-s=3.0.",
            "Revealing May 2025. Leave the browser window open; it closes by itself "
            "when it's done.",
        ),
        ("May 2025 has 8 games.", "May 2025 has 8 games."),
        ("Found 8 item(s) for May 2025", "May 2025 has 8 games."),
        (
            "Next.js claim complete: 8 item(s), 8 key(s) present, 3 newly revealed.",
            "Done: 3 keys newly revealed. 8 of 8 games now have a key.",
        ),
        ("Aborted by user.", "Cancelled. Nothing was revealed."),
        ("Using browser: chrome", "Using Google Chrome."),
        ("Using browser: Playwright's Chromium", "Using the app's own Chromium."),
        ("Something the app has no words for", "Something the app has no words for"),
    ],
)
def test_friendly_rewrites_cli_lines(line, expected):
    assert words.friendly(line) == expected


@pytest.mark.parametrize(
    "line",
    [
        "This MUTATES STATE on Humble's side — revealing a key consumes its claim slot.",
        "Library path failed and --scraper=library: no library search box",
        "Saved session to /tmp/state.json",
        "Note: Forcing --no-headless for this run.",
    ],
)
def test_friendly_drops_cli_only_lines(line):
    assert words.friendly(line) is None


def test_errors_say_what_to_do():
    assert "Install one" in words.error_text(NoBrowserError("nope"))
    timeout = AuthError("Timed out waiting for login. Re-run and finish...")
    assert words.error_text(timeout).startswith("Sign-in timed out.")
    assert "internet" in words.error_text(AuthError("Downloading Chromium failed: 404"))
    closed = AuthError("The browser window was closed before the login finished.")
    assert words.error_text(closed).startswith("The sign-in window was closed")
    assert "emails" not in words.SIGN_IN_HANDOFF
    assert "2FA code if Humble asks for one" in words.SIGN_IN_HANDOFF

    class LibraryUnavailable(RuntimeError):
        pass

    text = words.error_text(LibraryUnavailable("no library search box"))
    assert "Humble may have changed them" in text
    assert "no library search box" in text


def test_unknown_errors_point_at_the_log(tmp_path):
    log = tmp_path / "run.log"
    text = words.error_text(ValueError("bad"), log)
    assert text == f"Something went wrong: bad. The full details are in {log}."


def test_reveal_prompt_names_the_month_and_count():
    title, body, button = words.reveal_confirm("May 2025", 3)
    assert title == "Reveal May 2025?"
    assert "the 3 unrevealed keys in May 2025" in body
    assert "counts that game as claimed" in body
    assert button == "Reveal 3 keys"

    _, body, button = words.reveal_confirm("May 2025", None)
    assert "every unrevealed key in May 2025" in body
    assert button == "Reveal keys"


def test_page_inlines_every_font():
    from humble_bundle_keys.gui.page import FACES, month_slug, page_html

    html = page_html()
    assert html.count("data:font/woff2") == len(FACES)
    assert "/*FONTS*/" not in html
    assert month_slug(" May 2025 ") == "may-2025"
    assert month_slug("/may-2025/") == "may-2025"


@pytest.mark.parametrize(
    ("statuses", "expected"),
    [
        (["revealed"] * 6 + ["unrevealed"] * 4 + ["expired"] * 2,
         "6 revealed, 4 unrevealed, 2 expired."),
        (["expired", "revealed", "expired"], "1 revealed, 2 expired."),
        (["unrevealed"], "1 unrevealed."),
        ([], "No keys."),
    ],
)
def test_key_split_matches_the_status_chips(statuses, expected):
    assert words.key_split(statuses) == expected


def test_rosetta_notice_names_the_arm64_download():
    text = words.rosetta_notice("0.8.5")
    assert "humble-bundle-keys-0.8.5-macos-arm64.dmg" in text
    assert words.RELEASES_URL in text
    assert "Rosetta" in text


def test_under_rosetta_is_false_off_macos(monkeypatch):
    from humble_bundle_keys.gui import machine

    monkeypatch.setattr(machine.sys, "platform", "linux")
    assert machine.under_rosetta() is False


class _FakeLibc:
    """sysctlbyname that reports ``translated``, or fails when it is None."""

    def __init__(self, translated):
        outer = self

        def sysctlbyname(name, value_ptr, size_ptr, new, new_len):
            if outer.translated is None:
                return -1  # Intel Mac: the name doesn't exist
            value_ptr._obj.value = outer.translated  # the c_int behind byref()
            return 0

        self.translated = translated
        self.sysctlbyname = sysctlbyname


@pytest.mark.parametrize(("translated", "expected"), [(1, True), (0, False), (None, False)])
def test_under_rosetta_reads_proc_translated(monkeypatch, translated, expected):
    # Compared against a fake libc, not a `sysctl` subprocess: a child process
    # can run natively while the test runs translated, or the other way round.
    from humble_bundle_keys.gui import machine

    monkeypatch.setattr(machine.sys, "platform", "darwin")
    monkeypatch.setattr(machine.ctypes, "CDLL", lambda name: _FakeLibc(translated))
    assert machine.under_rosetta() is expected
