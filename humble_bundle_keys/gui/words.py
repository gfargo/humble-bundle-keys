"""The words the desktop app shows, kept apart from the window so they're testable.

The flows report progress in the CLI's voice (flag names, "API path",
"Next.js"). The app shows the same events in plain words: :func:`friendly`
rewrites those lines, and :func:`error_text` turns an exception into what
happened and what to do next. The CLI's own output does not change.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Iterable
from pathlib import Path

from humble_bundle_keys.auth import AuthError, NoBrowserError
from humble_bundle_keys.expiry import EXPIRED, KEYLESS, REVEALED, UNAVAILABLE, UNREVEALED

SIGN_IN_HANDOFF = (
    "A browser window will open: sign in to Humble there, including your 2FA "
    "code if Humble asks for one. It closes by itself when you're done. You have "
    "5 minutes."
)

PAGES_CHANGED = (
    "Humble's pages didn't look the way the app expects, so Humble may have "
    "changed them. Try again in a few minutes. If it keeps happening, check for "
    "an app update."
)

# Steps in a long run. Each pattern matches a plain-text line (markup already
# stripped); its value is the replacement, a function of the match, or None
# to leave the line out of the activity log.
_Rewrite = str | Callable[[re.Match[str]], str] | None

_REWRITES: list[tuple[re.Pattern[str], _Rewrite]] = [
    # Library scan (export).
    (
        re.compile(r"^Reading the redesigned library pages\.\.\.$"),
        "Reading your library. Large libraries take a few minutes.",
    ),
    (re.compile(r"^Resetting saved library filters"), None),
    (
        re.compile(r"^Found (\d+) library entries with a key$"),
        lambda m: f"Found {_n(m[1], 'key')}. Reading their details...",
    ),
    (
        re.compile(r"^Library path succeeded — (\d+) keys \((\d+) revealed\)$"),
        # The scan can't tell unrevealed from expired, so the split comes
        # after saving, from key_split (counted like the status chips).
        lambda m: f"Read {_n(m[1], 'key')} from your library.",
    ),
    (
        re.compile(r"^Library path failed and --scraper=library: (.*)$"),
        None,  # error_text() says it once, when the error reaches the window
    ),
    # Revealing one Choice month.
    (
        re.compile(r"^--browser-claim \(Next\.js site\): month (.+?), up to .*$"),
        lambda m: (
            f"Revealing {m[1]}. Leave the browser window open; it closes by itself when it's done."
        ),
    ),
    (re.compile(r"^This MUTATES STATE on Humble's side"), None),
    (re.compile(r"^Note: Forcing --no-headless"), None),
    (
        re.compile(r"^Paging through the library search for (.+)$"),
        lambda m: f"Looking up the games in {m[1]}...",
    ),
    (
        re.compile(r"^Found (\d+) item\(s\) for (.+)$"),
        lambda m: f"{m[2]} has {_n(m[1], 'game')}.",
    ),
    (
        re.compile(r"^(.+): expired before it was revealed$"),
        lambda m: f"{m[1]}: expired before it was revealed. Skipped.",
    ),
    (
        re.compile(
            r"^Next\.js claim complete: (\d+) item\(s\), (\d+) key\(s\) present, "
            r"(\d+) newly revealed\.$"
        ),
        lambda m: f"Done: {_n(m[3], 'key')} newly revealed. {m[2]} of {m[1]} games now have a key.",
    ),
    (re.compile(r"^Aborted by user\.$"), "Cancelled. Nothing was revealed."),
    # Browser choice.
    (
        re.compile(r"^Using browser: (.+)$"),
        lambda m: f"Using {_browser(m[1])}.",
    ),
    (re.compile(r"^Saved session to "), None),
    (
        re.compile(r"^Saved session is no longer valid; re-running login\.$"),
        "Your Humble sign-in has expired. " + SIGN_IN_HANDOFF,
    ),
]

NO_BROWSER_TITLE = "Download a browser for the app?"
NO_BROWSER_BODY = (
    "The app signs in to Humble through Google Chrome or Microsoft Edge, and "
    "neither is installed on this computer.\n\n"
    "Download Chromium for the app to use instead? It's about 150 MB and only "
    "downloads once."
)

BUSY = "Wait for the current task to finish, then try again."
NOT_A_CSV = "Only a CSV file opens here. Drop a .csv file on the window, or click Open a CSV…"

RELEASES_URL = "https://github.com/gfargo/humble-bundle-keys/releases/latest"

# The About panel and the footer. Links open in the reader's own browser.
ABOUT_PURPOSE = (
    "Humble Bundle Keys reads your Humble Bundle library and saves every game key "
    "to one CSV, so you can see what you own, which keys you haven't revealed yet, "
    "and which ones are about to expire. It only reads your library, and it asks "
    "before it reveals anything."
)
ABOUT_LICENSE = "Free and open source under the MIT License."
AUTHOR_HANDLE = "gfargo"
SPONSOR_PITCH = (
    "If the app saved you a key or some time, I'd really appreciate the help. "
    "Humble changes its pages every so often, and sponsors cover the hours it "
    "takes to keep up."
)
HIRE_PITCH = (
    "I'm @gfargo. I love building open source tools like this one, and I help "
    "businesses of every size with their software projects. If you have one in "
    "mind, I'd love to hear about it."
)

# Named links the page may open. The page passes a name, never a URL.
LINKS = {
    "author": "https://github.com/gfargo",
    "sponsor": "https://github.com/sponsors/gfargo",
    "hire": "https://griffen.codes/consulting",
    "repo": "https://github.com/gfargo/humble-bundle-keys",
    "docs": "https://github.com/gfargo/humble-bundle-keys/wiki/Desktop-App",
    "releases": RELEASES_URL,
}
ISSUES_NEW_URL = "https://github.com/gfargo/humble-bundle-keys/issues/new"


def update_text(result: dict) -> tuple[str, str]:
    """(level, message) for the Activity log after an update check."""
    if result.get("error"):
        return "warning", f"Couldn't check for updates. {result['error']}"
    latest = result.get("latest", "")
    if result.get("building"):
        return "info", (
            f"Version {latest} is out, but the download for this computer is still "
            "being built. Check again in a few minutes."
        )
    if not result.get("available"):
        return "info", f"You're up to date: {latest} is the latest version."
    if result.get("file"):
        how = f"Download {result['file']} from the release page."
    elif result.get("pip"):
        how = f"Update with: {result['pip']}"
    else:
        how = "Download it from the release page."
    return "success", f"Version {latest} is available. {how}"


def problem_report_body(version: str, system: str, machine: str, frozen: bool) -> str:
    """The text a new GitHub issue starts with. No log contents, no paths."""
    build = "standalone app" if frozen else "pip install"
    return (
        "**What happened?**\n\n\n"
        "**What did you expect?**\n\n\n"
        "**Steps to reproduce**\n\n1. \n\n"
        "---\n"
        f"- App version: {version} ({build})\n"
        f"- System: {system} ({machine})\n\n"
        "The app writes a debug log for each session to "
        "`~/.humble-bundle-keys/runs/` (Help > Open Log Folder). Attaching it helps. "
        "It lists your game titles and the Humble pages the app opened, so read it "
        "before you attach it."
    )


def rosetta_notice(version: str) -> str:
    """The warning for the Intel app running on an Apple silicon Mac."""
    return (
        "This is the Intel version of the app, and this Mac has Apple silicon. "
        "It runs through Rosetta, and so does the Chrome it opens, which makes "
        "the sign-in window very slow and can make reading your library time out. "
        f"Download humble-bundle-keys-{version}-macos-arm64.dmg from {RELEASES_URL} "
        "and use it in place of this app. Your sign-in and CSV files are kept."
    )


def key_split(statuses: Iterable[str]) -> str:
    """'6 revealed, 4 unrevealed, 2 expired.' for the given key_status values.

    Counted the same way as the table's status chips. Zero counts are left
    out, except that an empty list says so.
    """
    counts = Counter(statuses)
    parts = [
        f"{counts[status]} {status}"
        for status in (REVEALED, UNREVEALED, EXPIRED, UNAVAILABLE, KEYLESS)
        if counts[status]
    ]
    return (", ".join(parts) + ".") if parts else "No keys."


def _n(count: str | int, noun: str) -> str:
    n = int(count)
    return f"{n} {noun}" if n == 1 else f"{n} {noun}s"


def _browser(channel: str) -> str:
    return {
        "chrome": "Google Chrome",
        "msedge": "Microsoft Edge",
        "Playwright's Chromium": "the app's own Chromium",
    }.get(channel, channel)


def friendly(text: str) -> str | None:
    """A progress line in the app's words, or None to leave it out."""
    for pattern, rewrite in _REWRITES:
        m = pattern.search(text)
        if m:
            if rewrite is None:
                return None
            return rewrite if isinstance(rewrite, str) else rewrite(m)
    return text


def error_text(exc: BaseException, log_file: Path | None = None) -> str:
    """What went wrong, and what to do about it."""
    detail = str(exc).strip()
    if type(exc).__name__ == "TargetClosedError" or (
        "Target page, context or browser has been closed" in detail
    ):
        return (
            "The browser window closed before the app was done with it. Leave the "
            "window open until it closes by itself, then try again. Anything already "
            "revealed is saved in your CSV."
        )
    if isinstance(exc, NoBrowserError):
        return (
            "The app needs Google Chrome or Microsoft Edge to sign in to Humble, "
            "and neither is installed. Install one, or try again and accept the "
            "Chromium download."
        )
    if isinstance(exc, AuthError):
        if detail.startswith("Timed out waiting for login"):
            return (
                "Sign-in timed out. The browser waited 5 minutes for you to finish "
                "signing in to Humble. Click Sign in to try again."
            )
        if detail.startswith("The browser window was closed before the login finished"):
            return (
                "The sign-in window was closed before you finished signing in. "
                "Click Sign in to try again, and leave the window open until it "
                "closes by itself."
            )
        if detail.startswith("Downloading Chromium failed"):
            return (
                "Couldn't download Chromium. Check your internet connection and try "
                "again, or install Google Chrome or Microsoft Edge instead."
            )
        return f"Couldn't sign in to Humble. {detail}"
    if type(exc).__name__ == "LibraryUnavailable":
        return f"Couldn't read your library. {PAGES_CHANGED} (Details: {detail})"
    where = f" The full details are in {log_file}." if log_file else ""
    return f"Something went wrong: {detail or type(exc).__name__}.{where}"


def cant_save(target: Path) -> str:
    return (
        f"Couldn't write to {target}. It may be open in another program, like "
        "Excel: close it there. Nothing is lost; the keys are kept in this window."
    )


def reveal_confirm(display: str, count: int | None) -> tuple[str, str, str]:
    """Title, body and confirm-button label for revealing one Choice month."""
    what = (
        f"the {_n(count, 'unrevealed key')} in {display}"
        if count
        else f"every unrevealed key in {display}"
    )
    body = (
        f"This reveals {what} on Humble. Once a key is shown, Humble counts that "
        "game as claimed.\n\n"
        "A browser window opens and works through the keys one at a time. Leave "
        "it open until it closes by itself. The keys are then added to your CSV."
    )
    button = f"Reveal {_n(count, 'key')}" if count else "Reveal keys"
    return f"Reveal {display}?", body, button


def reveal_key_confirm(title: str, bundle: str, copy: str = "") -> tuple[str, str, str]:
    """Title, body and confirm-button label for revealing one key.

    ``copy`` ("copy 2 of 2") names which entry, when the bundle lists the
    game more than once.
    """
    source = f" from {bundle}" if bundle else ""
    which = f" ({copy})" if copy else ""
    body = (
        f"This reveals the key for {title}{which}{source} on Humble. Once a key is shown, "
        "Humble counts that game as claimed.\n\n"
        "A browser window opens for a few seconds and closes by itself. The key is "
        "then added to your CSV."
    )
    return f"Reveal {title}{which}?", body, "Reveal key"


# Each key takes a page load, the click and a wait for the key, plus the
# pause between keys: about 15 seconds.
SECONDS_PER_KEY = 15


def _about(seconds: int) -> str:
    minutes = round(seconds / 60)
    if minutes < 2:
        return "about a minute"
    if minutes < 90:
        return f"about {minutes} minutes"
    hours = minutes / 60
    return f"about {hours:.0f} hours" if hours >= 2 else "about an hour and a half"


def reveal_all_confirm(count: int, stuck: int = 0, keyless: int = 0) -> tuple[str, str, str]:
    """Title, body and confirm-button label for revealing every unrevealed key.

    ``stuck`` counts unrevealed rows the app can't reveal (old CSV rows that
    don't link to their own library page).
    """
    body = (
        f"This reveals {_n(count, 'unrevealed key')} on Humble, from every bundle and "
        "Choice month in the table. Once a key is shown, Humble counts that game "
        "as claimed.\n\n"
        "A browser window opens and works through the keys one at a time, starting "
        f"with the ones that expire soonest. That takes {_about(count * SECONDS_PER_KEY)}. "
        "Leave the window open until it closes by itself. Each key is saved to "
        "your CSV as soon as it's revealed, and you can click Stop at any time."
    )
    if stuck:
        body += (
            f"\n\n{_n(stuck, 'other unrevealed key')} can't be revealed from here because "
            f"{'its row doesn' if stuck == 1 else 'their rows don'}'t link to "
            f"{'its' if stuck == 1 else 'their'} library page. Export your keys again "
            "to include them."
        )
    if keyless:
        body += (
            f"\n\n{_n(keyless, 'game')} in the table {'has' if keyless == 1 else 'have'} no "
            "key at all: Humble delivers "
            f"{'it' if keyless == 1 else 'them'} to a linked store account (\"Redeem on "
            "Epic Games\"). Reveal all leaves those out. Redeem them on humblebundle.com."
        )
    return f"Reveal all {_n(count, 'unrevealed key')}?", body, f"Reveal {_n(count, 'key')}"


def reveal_all_nothing(stuck: int = 0) -> str:
    """Why Reveal all has nothing to do."""
    if stuck:
        return (
            f"{_n(stuck, 'key')} {'is' if stuck == 1 else 'are'} unrevealed, but "
            f"{'its row doesn' if stuck == 1 else 'their rows don'}'t link to "
            f"{'its' if stuck == 1 else 'their'} library page. Click Export my keys, then "
            "try again."
        )
    return (
        "There are no unrevealed keys in the table. Click Export my keys to read "
        "your library first, or open your CSV."
    )


def reveal_all_summary(
    revealed: int,
    failed: int,
    total: int,
    unavailable: int = 0,
    out_of_stock: list[str] | None = None,
    keyless: list[str] | None = None,
) -> str:
    """How a Reveal all run ended, for the Activity log (Rich markup).

    ``failed`` counts every key not revealed, including the ``unavailable``
    ones (gone from Humble) and the ``out_of_stock`` titles.
    """
    out_of_stock = out_of_stock or []
    keyless = keyless or []
    if not revealed and not failed and not keyless:
        return "No keys were revealed."
    color = "green" if revealed else "yellow"
    line = f"[{color}]Revealed {revealed} of {_n(total, 'key')}.[/]"
    if unavailable:
        line += (
            f" {_n(unavailable, 'key')} {'is' if unavailable == 1 else 'are'} no longer "
            "on Humble (page not found) and now show as Unavailable."
        )
    if out_of_stock:
        line += (
            f" Humble is out of stock for {', '.join(out_of_stock)}: try "
            f"{'it' if len(out_of_stock) == 1 else 'them'} again later."
        )
    if keyless:
        line += (
            f" {', '.join(keyless)} {'has' if len(keyless) == 1 else 'have'} no key: "
            "Humble delivers them to a linked store account. Redeem them on humblebundle.com."
        )
    other = failed - unavailable - len(out_of_stock)
    if other:
        line += (
            f" {_n(other, 'other key')} couldn't be revealed: see the lines above for "
            "each one. You can reveal those on humblebundle.com instead."
        )
    return line
