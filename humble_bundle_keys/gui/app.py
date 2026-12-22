"""The desktop app window and its Python API.

The page is ``index.html`` next to this file; it calls the
methods of :class:`Api` through ``window.pywebview.api``. pywebview runs each
call on its own thread, so Playwright's sync API is safe to use inside them.
"""

from __future__ import annotations

import json
import logging
import platform
import subprocess
import sys
import threading
import time
import urllib.parse
import webbrowser
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import webview
from playwright.sync_api import sync_playwright

from humble_bundle_keys import __version__, auth, flows, nextjs_choice
from humble_bundle_keys.auth import (
    DEFAULT_STATE_DIR,
    DEFAULT_STATE_PATH,
    AuthError,
    AuthOptions,
    NoBrowserError,
    get_authenticated_context,
)
from humble_bundle_keys.expiry import KEYLESS, UNAVAILABLE, key_status, parse_deadline
from humble_bundle_keys.exporter import drop_repeats, merge_with_existing, read_csv
from humble_bundle_keys.gui import updates, words
from humble_bundle_keys.gui.machine import under_rosetta
from humble_bundle_keys.gui.menus import app_menus
from humble_bundle_keys.gui.page import month_slug, page_html
from humble_bundle_keys.gui.rows import choice_slug, copy_labels, row_json, table_json
from humble_bundle_keys.models import GameKey

log = logging.getLogger(__name__)

LOG_DIR = DEFAULT_STATE_DIR / "runs"
LOG_RETENTION = 20
SETTINGS_PATH = DEFAULT_STATE_DIR / "gui.json"
# Rows link to pages on Humble's own site; the title opens nothing else.
HUMBLE_ORIGIN = "https://www.humblebundle.com/"
GONE = "That key isn't in the table any more. Open your CSV again."


class _ToWindow(logging.Handler):
    """Forward the package's INFO log lines to the page's activity log."""

    def __init__(self, api: Api) -> None:
        super().__init__(logging.INFO)
        self.api = api

    def emit(self, record: logging.LogRecord) -> None:
        if record.name.startswith("humble_bundle_keys"):
            try:
                self.api.report(record.getMessage(), level=record.levelname.lower())
            except Exception:
                pass


class Api:
    """Methods the page can call. Every public method returns JSON-able data."""

    def __init__(self) -> None:
        self._window: webview.Window | None = None
        self._rows: list[GameKey] = []
        self._csv_path: Path | None = None
        self._busy = threading.Lock()
        # Set by stop_reveal; reveal_all checks it before each key.
        self._stop = threading.Event()
        self._last_update: dict[str, Any] | None = None
        self.log_file: Path | None = None
        self._settings = self._load_settings()
        last = self._settings.get("last_csv")
        if last and Path(last).exists():
            self._csv_path = Path(last)

    # -- plumbing ---------------------------------------------------------

    def _load_settings(self) -> dict[str, Any]:
        try:
            return json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def _save_settings(self) -> None:
        try:
            SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
            SETTINGS_PATH.write_text(json.dumps(self._settings), encoding="utf-8")
        except Exception as e:
            log.debug("Could not save GUI settings: %s", e)

    def _js(self, code: str) -> None:
        if self._window is not None:
            self._window.evaluate_js(code)

    def report(self, message: str, level: str = "info") -> None:
        """Progress callback for the flows; also used by the log handler."""
        text = words.friendly(flows.plain(message).strip())
        if not text:
            return
        if level == "info" and message.lstrip().startswith(("[red]", "[yellow]")):
            level = "warning" if message.lstrip().startswith("[yellow]") else "error"
        if level == "info" and message.lstrip().startswith("[green]"):
            level = "success"
        self._js(f"window.hbk && window.hbk.log({json.dumps(text)}, {json.dumps(level)})")

    def confirm(self, message: str) -> bool:
        if self._window is None:
            return False
        # The app asks before it starts (see reveal_prompt), so the flows only
        # get here for something the app didn't ask about. Say no unless agreed.
        return bool(self._window.create_confirmation_dialog("Change your Humble account?", message))

    def _offer_chromium(self) -> bool:
        """No Chrome or Edge here: offer Playwright's Chromium, and fetch it if asked."""
        if self._window is None or not self._window.create_confirmation_dialog(
            words.NO_BROWSER_TITLE, words.NO_BROWSER_BODY
        ):
            return False
        self.report("Downloading Chromium (about 150 MB). This can take a few minutes...")
        auth.install_chromium()
        self.report("[green]Chromium is ready.[/] Carrying on.")
        return True

    def _run(self, work) -> dict[str, Any]:
        """Run ``work()`` unless another action is running; turn errors into data."""
        if not self._busy.acquire(blocking=False):
            return {"ok": False, "error": words.BUSY}
        try:
            try:
                return {"ok": True, **(work() or {})}
            except NoBrowserError:
                if not self._offer_chromium():
                    raise
                return {"ok": True, **(work() or {})}
        except AuthError as e:
            log.debug("Sign-in failed", exc_info=True)
            return {"ok": False, "error": words.error_text(e, self.log_file)}
        except Exception as e:  # surfaced in the page, logged in full
            log.exception("GUI action failed")
            return {"ok": False, "error": words.error_text(e, self.log_file)}
        finally:
            self._busy.release()

    def _table(self) -> dict[str, Any]:
        now = datetime.now(timezone.utc)
        return {
            "rows": table_json(self._rows, now),
            "csv_path": str(self._csv_path) if self._csv_path else "",
        }

    # -- API --------------------------------------------------------------

    def status(self) -> dict[str, Any]:
        state = DEFAULT_STATE_PATH
        signed_in = state.exists() and state.stat().st_size > 0
        out = {
            "version": __version__,
            "signed_in": signed_in,
            "session_saved": (
                _short_date(datetime.fromtimestamp(state.stat().st_mtime)) if signed_in else ""
            ),
            "csv_path": str(self._csv_path) if self._csv_path else "",
        }
        return out

    def startup_notices(self) -> list[str]:
        """Warnings to show once in the Activity log when the window opens."""
        notices = []
        if under_rosetta():
            log.debug("Running under Rosetta (Intel build on Apple silicon).")
            notices.append(words.rosetta_notice(__version__))
        return notices

    # -- about, links, updates ---------------------------------------------

    def about(self) -> dict[str, Any]:
        """What the About panel shows."""
        return {
            "version": __version__,
            "purpose": words.ABOUT_PURPOSE,
            "license": words.ABOUT_LICENSE,
            "author": words.AUTHOR_HANDLE,
            "sponsor_pitch": words.SPONSOR_PITCH,
            "hire_pitch": words.HIRE_PITCH,
            "auto_update_check": self._auto_update_check(),
        }

    def open_link(self, name: str) -> dict[str, Any]:
        """Open one of the app's named links (words.LINKS) in the reader's browser."""
        url = words.LINKS.get(name)
        if url is None:
            return {"ok": False, "error": f"Unknown link: {name}"}
        webbrowser.open(url)
        return {"ok": True}

    def open_humble(self, url: str) -> dict[str, Any]:
        """Open a loaded row's page on humblebundle.com in the reader's browser.

        Only a URL that one of the table's rows carries, and only on Humble's
        own site, so the page can't send the browser anywhere else.
        """
        if not any(r.humble_url == url for r in self._rows):
            return {"ok": False, "error": GONE}
        if not url.startswith(HUMBLE_ORIGIN):
            return {"ok": False, "error": "That key has no page on humblebundle.com."}
        webbrowser.open(url)
        return {"ok": True}

    def open_release(self) -> dict[str, Any]:
        """Open the release page from the last update check (always on this repo)."""
        url = (self._last_update or {}).get("url") or words.RELEASES_URL
        if not url.startswith(updates.REPO_URL + "/"):
            url = words.RELEASES_URL
        webbrowser.open(url)
        return {"ok": True}

    def check_updates(self, manual: bool = True) -> dict[str, Any]:
        """Ask GitHub for the latest release.

        On launch (manual=False) this runs at most once a day and only if the
        reader hasn't turned it off; it stays quiet unless there's a newer
        version. From the menu or the About panel it always runs and reports.
        """
        if not manual:
            if not self._auto_update_check():
                return {"ok": True, "skipped": True}
            last = float(self._settings.get("update_checked_at") or 0)
            if time.time() - last < updates.CHECK_EVERY_SECONDS:
                return {"ok": True, "skipped": True}
        result = updates.check(
            __version__, frozen=_frozen(), apple_silicon=under_rosetta()
        )
        if not result.get("error") and not result.get("building"):
            # A release whose download isn't built yet is asked about again
            # at the next launch, not a day later.
            self._settings["update_checked_at"] = time.time()
            self._save_settings()
        self._last_update = result
        level, text = words.update_text(result)
        log.debug("Update check: %s", result)
        if manual or result.get("available"):
            self._js(
                f"window.hbk && window.hbk.log({json.dumps(text)}, {json.dumps(level)})"
            )
        return {"ok": True, **result, "level": level, "message": text}

    def set_auto_update_check(self, on: bool) -> dict[str, Any]:
        self._settings["auto_update_check"] = bool(on)
        self._save_settings()
        return {"ok": True, "auto_update_check": bool(on)}

    def report_problem(self) -> dict[str, Any]:
        """Open a new GitHub issue with the version and system filled in."""
        body = words.problem_report_body(
            __version__, platform.platform(terse=True), platform.machine(), _frozen()
        )
        query = urllib.parse.urlencode({"body": body})
        webbrowser.open(f"{words.ISSUES_NEW_URL}?{query}")
        return {"ok": True}

    def open_log_folder(self) -> dict[str, Any]:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        _reveal(LOG_DIR)
        return {"ok": True}

    def _page_command(self, name: str) -> None:
        """Run a menu command in the page (see hbk.command in index.html).

        Menu clicks arrive on the UI thread, and evaluate_js waits on that
        thread on macOS, so hand the call to a worker.
        """
        threading.Thread(
            target=self._js,
            args=(f"window.hbk && window.hbk.command({json.dumps(name)})",),
            daemon=True,
        ).start()

    def _auto_update_check(self) -> bool:
        return bool(self._settings.get("auto_update_check", True))

    def load_last(self) -> dict[str, Any]:
        """Show the last CSV this app wrote, if it is still there."""
        if not self._csv_path:
            return {"ok": True, "rows": [], "csv_path": ""}
        return self._run(lambda: self._open(self._csv_path))

    def sign_in(self) -> dict[str, Any]:
        def work():
            self.report("Checking your Humble sign-in...")
            self.report("If you're not signed in yet: " + words.SIGN_IN_HANDOFF)
            with sync_playwright() as p:
                browser, context = get_authenticated_context(
                    p, AuthOptions(storage_state_path=DEFAULT_STATE_PATH, headless=True)
                )
                context.close()
                browser.close()
            self.report(
                "[green]Signed in.[/] You'll stay signed in on this computer until you sign out."
            )
            return self.status()

        return self._run(work)

    def sign_out(self) -> dict[str, Any]:
        if DEFAULT_STATE_PATH.exists():
            DEFAULT_STATE_PATH.unlink()
            self.report("Signed out. Your Humble sign-in was removed from this computer.")
        return {"ok": True, **self.status()}

    def export_keys(self) -> dict[str, Any]:
        """Read every key in the library and save it as a CSV."""
        target = self._ask_save_path()
        if target is None:
            return {"ok": False, "cancelled": True}

        def work():
            opts = flows.RunOptions(
                scraper="library",
                storage_state=DEFAULT_STATE_PATH,
                headless=True,
                dry_run=True,
                reveal_keys=False,
            )
            self.report(
                f"Exporting your keys to {target}. This only reads your library: "
                "nothing is revealed or claimed."
            )
            with sync_playwright() as p:
                result = flows.collect(p, opts, report=self.report, confirm=self.confirm)
            return self._save(result.rows, target)

        return self._run(work)

    def open_csv(self) -> dict[str, Any]:
        paths = self._dialog(webview.FileDialog.OPEN)
        if not paths:
            return {"ok": False, "cancelled": True}
        return self._run(lambda: self._open(Path(paths[0])))

    def open_dropped(self, path: str) -> dict[str, Any]:
        """Open a CSV dropped on the window (the path comes from _on_drop)."""
        p = Path(path)
        if p.suffix.lower() != ".csv" or not p.is_file():
            return {"ok": False, "error": words.NOT_A_CSV}
        return self._run(lambda: self._open(p))

    def _on_drop(self, event: dict[str, Any]) -> None:
        """A file was dropped on the window: open the first CSV.

        pywebview gives a dropped file's full path only to a handler on the
        Python side, as ``pywebviewFullPath``. The page runs the open, so it
        shows the busy state as the Open button does.
        """
        files = ((event or {}).get("dataTransfer") or {}).get("files") or []
        paths = [f.get("pywebviewFullPath") for f in files if isinstance(f, dict)]
        csvs = [p for p in paths if p and p.lower().endswith(".csv")]
        if not csvs:
            self.report(words.NOT_A_CSV, "warning")
            return
        self._js(f"window.hbk && window.hbk.openDropped({json.dumps(csvs[0])})")

    def _watch_drops(self) -> None:
        try:
            from webview.dom import DOMEventHandler

            self._window.dom.document.events.drop += DOMEventHandler(
                self._on_drop, prevent_default=True
            )
        except Exception:  # an older pywebview: the page still blocks the drop
            log.debug("Couldn't listen for dropped files", exc_info=True)

    def reveal_prompt(self, slug: str) -> dict[str, Any]:
        """What the page asks before revealing a month: title, body, button."""
        from humble_bundle_keys.nextjs_choice import slug_to_display

        slug = month_slug(slug)
        display = slug_to_display(slug)
        if display is None:
            return {"ok": False, "error": _not_a_month(slug)}
        count = self._unrevealed_in(slug)
        title, body, button = words.reveal_confirm(display, count or None)
        return {"ok": True, "slug": slug, "title": title, "body": body, "button": button}

    def reveal_month(self, slug: str, confirmed: bool = False) -> dict[str, Any]:
        """Reveal the unrevealed keys of one Choice month, once the page has asked."""
        from humble_bundle_keys.nextjs_choice import slug_to_display

        slug = month_slug(slug)
        if slug_to_display(slug) is None:
            return {"ok": False, "error": _not_a_month(slug)}
        if not confirmed:
            return {"ok": False, "cancelled": True}
        count = self._unrevealed_in(slug)
        now = datetime.now(timezone.utc)
        # Known to have no key to reveal: they'd use up the count asked about.
        skip = {
            r.humble_url for r in self._rows if key_status(r, now) in (UNAVAILABLE, KEYLESS)
        }

        def work():
            opts = flows.RunOptions(
                storage_state=DEFAULT_STATE_PATH,
                # Humble's WAF rejects reveal POSTs from a headless browser.
                headless=False,
                membership_only=slug,
                claim_delay_s=3.0,
                # The page asked about this many keys; never reveal more,
                # even when Humble lists keys the loaded CSV doesn't have.
                max_claims=count or flows.RunOptions.max_claims,
                yes=True,  # the page asked, with the month and the count
            )
            with sync_playwright() as p:
                browser, context = get_authenticated_context(
                    p, flows.auth_options(opts, headless=False)
                )
                failed: list[tuple[str, str]] = []
                try:
                    rows, revealed = flows.claim_month(
                        context, opts, report=self.report, confirm=self.confirm,
                        failures=failed,
                        skip=skip,
                    )
                finally:
                    _close(context, browser)
            # Which games weren't revealed, by reason, for the status line.
            names = {
                key: [title for title, reason in failed if reason == wanted]
                for key, wanted in (
                    ("unavailable", nextjs_choice.GONE),
                    ("out_of_stock", nextjs_choice.OUT_OF_STOCK),
                    ("not_revealed", nextjs_choice.NO_BUTTON),
                    ("keyless", nextjs_choice.KEYLESS),
                    ("signed_out", nextjs_choice.SIGNED_OUT),
                    ("window_closed", nextjs_choice.WINDOW_CLOSED),
                )
            }
            if not rows:
                return {"revealed": 0, **names, **self._table()}
            target = self._csv_path or self._ask_save_path()
            merged = self._rows + rows
            if target is None:
                # Keep the keys on screen even if the user won't save them.
                self._rows = drop_repeats(merged)
                self.report(
                    "[yellow]The revealed keys are shown here but not saved,[/] because no "
                    "file was chosen. Click Export my keys to save them."
                )
                return {"revealed": revealed, **names, **self._table()}
            return {"revealed": revealed, **names, **self._save(merged, target)}

        return self._run(work)

    def reveal_key_prompt(self, url: str) -> dict[str, Any]:
        """What the page asks before revealing one key: title, body, button."""
        row = self._revealable(url)
        if isinstance(row, str):
            return {"ok": False, "error": row}
        copy = copy_labels(self._rows).get(self._rows.index(row), "")
        title, body, button = words.reveal_key_confirm(row.game_title, row.bundle_name, copy)
        return {"ok": True, "url": url, "title": title, "body": body, "button": button}

    def reveal_key(self, url: str, confirmed: bool = False) -> dict[str, Any]:
        """Reveal one unrevealed key, once the page has asked, and save it."""
        row = self._revealable(url)
        if isinstance(row, str):
            return {"ok": False, "error": row}
        if not confirmed:
            return {"ok": False, "cancelled": True}

        def work():
            opts = flows.RunOptions(storage_state=DEFAULT_STATE_PATH, headless=False)
            with sync_playwright() as p:
                # Humble's WAF rejects reveals from a headless browser.
                browser, context = get_authenticated_context(
                    p, flows.auth_options(opts, headless=False)
                )
                try:
                    revealed, reason = flows.reveal_one_result(context, row, report=self.report)
                finally:
                    _close(context, browser)
            if revealed is None:
                if reason == nextjs_choice.GONE:
                    self._mark(row, UNAVAILABLE, self._csv_path)
                elif reason == nextjs_choice.KEYLESS:
                    self._mark(row, KEYLESS, self._csv_path)
                out = {"revealed": 0, "title": row.game_title, "reason": reason}
                return {**out, **self._table()}
            self.report(f"[green]Revealed {row.game_title}.[/]")
            rows = [revealed if r is row else r for r in self._rows]
            out = {"revealed": 1, "title": row.game_title, "key": revealed.key}
            target = self._csv_path or self._ask_save_path()
            if target is None:
                self._rows = rows
                self.report(
                    "[yellow]The key is shown here but not saved,[/] because no file was "
                    "chosen. Click Export my keys to save it."
                )
                return {**out, **self._table()}
            return {**out, **self._save(rows, target)}

        return self._run(work)

    def reveal_all_prompt(self) -> dict[str, Any]:
        """What the page asks before revealing every unrevealed key."""
        targets, stuck = self._reveal_all_targets()
        if not targets:
            return {"ok": False, "error": words.reveal_all_nothing(stuck)}
        now = datetime.now(timezone.utc)
        keyless = sum(1 for r in self._rows if key_status(r, now) == KEYLESS)
        title, body, button = words.reveal_all_confirm(len(targets), stuck, keyless)
        return {
            "ok": True, "count": len(targets), "title": title, "body": body, "button": button,
        }

    def reveal_all(self, confirmed: bool = False, count: int = 0) -> dict[str, Any]:
        """Reveal every unrevealed key in the table, once the page has asked.

        ``count`` is the number the page asked about: never reveal more, even
        if the table changed in between. Each key is saved to the CSV as soon
        as it's revealed, so stopping (or a crash) loses nothing.
        """
        if not confirmed:
            return {"ok": False, "cancelled": True}

        def work():
            targets, _ = self._reveal_all_targets()
            if count:
                targets = targets[:count]
            if not targets:
                return {"revealed": 0, "failed": 0, "stopped": False, **self._table()}
            target = self._csv_path or self._ask_save_path()
            if target is None:
                self.report(
                    "[yellow]Nothing was revealed:[/] choose a file to save the keys in first."
                )
                return {"ok": False, "cancelled": True}
            self._stop.clear()

            def keep(old: GameKey, new: GameKey) -> None:
                # By URL: each save returns new row objects, and copies of
                # one game each have their own library page.
                rows = [new if r.humble_url == old.humble_url else r for r in self._rows]
                # Merge into the file after every key; see the docstring.
                self._save_quietly(rows, target)

            def gone(row: GameKey) -> None:
                self._mark(row, UNAVAILABLE, target)

            def no_key(row: GameKey) -> None:
                self._mark(row, KEYLESS, target)

            self.report(
                f"Revealing {len(targets)} keys, one at a time. Each one is saved to "
                f"{target} as soon as it's revealed. Click Stop to end after the current key."
            )
            opts = flows.RunOptions(storage_state=DEFAULT_STATE_PATH, headless=False)
            with sync_playwright() as p:
                # Humble's WAF rejects reveals from a headless browser.
                browser, context = get_authenticated_context(
                    p, flows.auth_options(opts, headless=False)
                )
                try:
                    result = flows.reveal_many(
                        context,
                        targets,
                        report=self.report,
                        on_revealed=keep,
                        on_unavailable=gone,
                        on_keyless=no_key,
                        should_stop=self._stop.is_set,
                        delay_s=3.0,
                    )
                finally:
                    _close(context, browser)
            self.report(
                words.reveal_all_summary(
                    len(result.revealed), result.failed, len(targets),
                    unavailable=len(result.unavailable),
                    out_of_stock=[r.game_title for r in result.out_of_stock],
                    keyless=[r.game_title for r in result.keyless],
                )
            )
            out = {
                "revealed": len(result.revealed),
                "failed": result.failed,
                "stopped": result.stopped,
                "gave_up": result.gave_up,
                "window_closed": result.window_closed,
                "signed_out": result.signed_out,
                "unavailable": len(result.unavailable),
                "out_of_stock": len(result.out_of_stock),
                "keyless": len(result.keyless),
            }
            if result.revealed or result.unavailable or result.keyless:
                return {**out, **self._save(self._rows, target)}
            return {**out, **self._table()}

        return self._run(work)

    def stop_reveal(self) -> dict[str, Any]:
        """Ask a running Reveal all to stop after the key it's on."""
        self._stop.set()
        self.report("Stopping after the current key...")
        return {"ok": True}

    def _reveal_all_targets(self) -> tuple[list[GameKey], int]:
        """(rows Reveal all would reveal, unrevealed rows it can't reach)."""
        now = datetime.now(timezone.utc)
        targets, stuck = [], 0
        for row in self._rows:
            info = row_json(row, now)
            if info["revealable"]:
                targets.append(row)
            elif info["status"] == "unrevealed":
                stuck += 1
        # The keys that run out first go first, in case the run is stopped.
        targets.sort(key=lambda r: (parse_deadline(r.redemption_deadline) is None,
                                    parse_deadline(r.redemption_deadline) or now))
        return targets, stuck

    def _mark(self, row: GameKey, status: str, target: Path | None) -> None:
        """Give ``row`` the status a reveal found (UNAVAILABLE or KEYLESS) and
        save it, quietly.

        Either way its Reveal link goes and Reveal all skips it. An
        Unavailable key leaves Expiring soon and the next export rechecks it;
        a keyless one stays in Expiring soon and keeps its mark.
        """
        rows = [
            replace(r, key_status=status) if r.humble_url == row.humble_url else r
            for r in self._rows
        ]
        if target is None:
            self._rows = rows
            return
        self._save_quietly(rows, target)

    def _save_quietly(self, rows: list[GameKey], target: Path) -> None:
        """Save in the middle of a run. If the file can't be written (Excel
        locks an open CSV on Windows), keep the rows here and carry on: the
        next save, or the one at the end, has them all."""
        self._rows = drop_repeats(rows)
        try:
            self._rows, _ = flows.export(rows, target, merge=True)
        except OSError as e:
            log.debug("Couldn't save to %s: %s", target, e)
            self.report(f"[yellow]{words.cant_save(target)}[/]")
            return
        self._remember(target)

    def _revealable(self, url: str) -> GameKey | str:
        """The loaded row at ``url`` if it can be revealed, else why not."""
        now = datetime.now(timezone.utc)
        row = next((r for r in self._rows if r.humble_url == url), None)
        if row is None:
            return GONE
        if not row_json(row, now)["revealable"]:
            return f"{row.game_title} can't be revealed from here."
        return row

    # -- helpers ----------------------------------------------------------

    def _unrevealed_in(self, slug: str) -> int:
        """Unrevealed keys of one Choice month in the loaded table."""
        now = datetime.now(timezone.utc)
        return sum(
            1
            for row in self._rows
            if choice_slug(row.bundle_name) == slug and row_json(row, now)["status"] == "unrevealed"
        )

    def _dialog(self, kind, **kwargs):
        if self._window is None:
            return None
        return self._window.create_file_dialog(
            kind, file_types=("CSV files (*.csv)", "All files (*.*)"), **kwargs
        )

    def _ask_save_path(self) -> Path | None:
        directory = str(self._csv_path.parent) if self._csv_path else str(Path.home())
        name = self._csv_path.name if self._csv_path else "humble-bundle-keys.csv"
        chosen = self._dialog(webview.FileDialog.SAVE, directory=directory, save_filename=name)
        if not chosen:
            return None
        path = Path(chosen if isinstance(chosen, str) else chosen[0])
        if path.suffix.lower() != ".csv":
            # Add the extension rather than replace one: "keys-12.10.2026"
            # must not become "keys-12.10.csv", a file nobody was asked about.
            path = path.with_name(path.name + ".csv")
        return path

    def _save(self, rows: list[GameKey], target: Path) -> dict[str, Any]:
        while True:
            existed = target.exists()
            try:
                # Merge, so a key saved in an earlier export is never lost.
                self._rows, n = flows.export(rows, target, merge=True)
                break
            except OSError as e:
                log.debug("Couldn't save to %s: %s", target, e)
                self._rows = rows = _merged_if_readable(rows, target)
                self.report(f"[red]{words.cant_save(target)}[/]")
                other = self._ask_save_path()
                if other is None:
                    self.report(
                        "[yellow]Your keys are shown here but not saved.[/] Close the file "
                        "in the other program, then click Export my keys."
                    )
                    return self._table()
                target = other
        self._remember(target)
        kept = " Keys already in that file were kept." if existed else ""
        self.report(f"[green]Saved {n} keys to {target}.[/]{kept} {self._split()}")
        return self._table()

    def _split(self) -> str:
        """The loaded keys by status, counted like the table's chips."""
        now = datetime.now(timezone.utc)
        return words.key_split(key_status(row, now) for row in self._rows)

    def _open(self, path: Path) -> dict[str, Any]:
        self._rows = read_csv(path)
        self._remember(path)
        self.report(f"Opened {path}: {len(self._rows)} keys. {self._split()}")
        return self._table()

    def _remember(self, path: Path) -> None:
        self._csv_path = path
        self._settings["last_csv"] = str(path)
        self._save_settings()


def _close(context, browser) -> None:
    """Close both, whatever state they're in: the reader may have closed the
    window, and that must not lose the keys a reveal just returned."""
    for thing in (context, browser):
        try:
            thing.close()
        except Exception as e:
            log.debug("Closing the browser: %s", e)


def _not_a_month(slug: str) -> str:
    return f'"{slug}" isn\'t a month. Type a month and year, like May 2025.'


def _merged_if_readable(rows: list[GameKey], target: Path) -> list[GameKey]:
    """``rows`` with what ``target`` already holds, so saving somewhere else
    instead doesn't leave its keys behind."""
    try:
        return merge_with_existing(drop_repeats(rows), target)
    except OSError:
        return drop_repeats(rows)


def _short_date(when: datetime) -> str:
    return f"{when:%b} {when.day}, {when.year}"


def _frozen() -> bool:
    """True in the standalone app (PyInstaller), False in a pip install."""
    return bool(getattr(sys, "frozen", False))


def _reveal(folder: Path) -> None:
    """Show a folder in Finder, Explorer or the Linux file manager."""
    if sys.platform == "darwin":
        subprocess.Popen(["open", str(folder)])
    elif sys.platform == "win32":
        subprocess.Popen(["explorer", str(folder)])
    else:
        subprocess.Popen(["xdg-open", str(folder)])


def _setup_logging(api: Api) -> Path | None:
    root = logging.getLogger()
    root.setLevel(logging.DEBUG)
    root.addHandler(_ToWindow(api))
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        path = LOG_DIR / f"run-{time.strftime('%Y%m%d-%H%M%S')}.log"
        handler = logging.FileHandler(path, encoding="utf-8")
        handler.setLevel(logging.DEBUG)
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s", "%H:%M:%S")
        )
        root.addHandler(handler)
        logs = sorted(LOG_DIR.glob("run-*.log"), key=lambda p: p.stat().st_mtime, reverse=True)
        for stale in logs[LOG_RETENTION:]:
            stale.unlink(missing_ok=True)
        return path
    except Exception:
        return None


def run(debug: bool = False) -> int:
    api = Api()
    log_file = _setup_logging(api)
    api.log_file = log_file
    window = webview.create_window(
        "Humble Bundle Keys",
        html=page_html(),
        js_api=api,
        width=1100,
        height=780,
        min_size=(760, 520),
        background_color="#dfdedb",
    )
    api._window = window
    window.events.loaded += api._watch_drops
    if log_file:
        log.debug("GUI run log: %s", log_file)
    webview.start(debug=debug, menu=app_menus(api._page_command))
    return 0
