"""The desktop app window and its Python API.

The page is ``index.html`` next to this file; it calls the
methods of :class:`Api` through ``window.pywebview.api``. pywebview runs each
call on its own thread, so Playwright's sync API is safe to use inside them.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import webview
from playwright.sync_api import sync_playwright

from humble_bundle_keys import __version__, auth, flows
from humble_bundle_keys.auth import (
    DEFAULT_STATE_DIR,
    DEFAULT_STATE_PATH,
    AuthError,
    AuthOptions,
    NoBrowserError,
    get_authenticated_context,
)
from humble_bundle_keys.exporter import drop_repeats, read_csv
from humble_bundle_keys.gui.rows import row_json
from humble_bundle_keys.models import GameKey

log = logging.getLogger(__name__)

PAGE = Path(__file__).with_name("index.html")
LOG_DIR = DEFAULT_STATE_DIR / "runs"
LOG_RETENTION = 20
SETTINGS_PATH = DEFAULT_STATE_DIR / "gui.json"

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
        text = flows.plain(message).strip()
        if not text:
            return
        if level == "info" and message.lstrip().startswith(("[red]", "[yellow]")):
            level = "warning" if message.lstrip().startswith("[yellow]") else "error"
        self._js(f"window.hbk && window.hbk.log({json.dumps(text)}, {json.dumps(level)})")

    def confirm(self, message: str) -> bool:
        if self._window is None:
            return False
        return bool(self._window.create_confirmation_dialog("Change things on Humble?", message))

    def _offer_chromium(self) -> bool:
        """No Chrome or Edge here: offer Playwright's Chromium, and fetch it if asked."""
        if self._window is None or not self._window.create_confirmation_dialog(
            "No browser found",
            "The app drives Google Chrome or Microsoft Edge, and neither is installed. "
            "Download Chromium for the app instead (about 150 MB, once)?",
        ):
            return False
        self.report("[cyan]Downloading Chromium (about 150 MB)...[/]")
        auth.install_chromium()
        self.report("[green]Chromium downloaded.[/] Trying again.")
        return True

    def _run(self, work) -> dict[str, Any]:
        """Run ``work()`` unless another action is running; turn errors into data."""
        if not self._busy.acquire(blocking=False):
            return {"ok": False, "error": "Another action is still running."}
        try:
            try:
                return {"ok": True, **(work() or {})}
            except NoBrowserError:
                if not self._offer_chromium():
                    raise
                return {"ok": True, **(work() or {})}
        except AuthError as e:
            self.report(f"[red]Sign-in failed:[/] {e}")
            return {"ok": False, "error": str(e)}
        except Exception as e:  # surfaced in the page, logged in full
            log.exception("GUI action failed")
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}
        finally:
            self._busy.release()

    def _table(self) -> dict[str, Any]:
        now = datetime.now(timezone.utc)
        return {
            "rows": [row_json(row, now) for row in self._rows],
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
                datetime.fromtimestamp(state.stat().st_mtime).strftime("%Y-%m-%d")
                if signed_in
                else ""
            ),
            "csv_path": str(self._csv_path) if self._csv_path else "",
        }
        return out

    def load_last(self) -> dict[str, Any]:
        """Show the last CSV this app wrote, if it is still there."""
        if not self._csv_path:
            return {"ok": True, "rows": [], "csv_path": ""}
        return self._run(lambda: self._open(self._csv_path))

    def sign_in(self) -> dict[str, Any]:
        def work():
            self.report("[cyan]Checking your Humble session...[/]")
            self.report(
                "If a browser window opens, sign in there (2FA included). "
                "It closes by itself when you're done."
            )
            with sync_playwright() as p:
                browser, context = get_authenticated_context(
                    p, AuthOptions(storage_state_path=DEFAULT_STATE_PATH, headless=True)
                )
                context.close()
                browser.close()
            self.report("[green]Signed in.[/] Your session is saved for next time.")
            return self.status()

        return self._run(work)

    def sign_out(self) -> dict[str, Any]:
        if DEFAULT_STATE_PATH.exists():
            DEFAULT_STATE_PATH.unlink()
            self.report("Removed the saved session.")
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
            self.report(f"[cyan]Exporting your library to[/] {target}")
            with sync_playwright() as p:
                result = flows.collect(p, opts, report=self.report, confirm=self.confirm)
            return self._save(result.rows, target)

        return self._run(work)

    def open_csv(self) -> dict[str, Any]:
        paths = self._dialog(webview.FileDialog.OPEN)
        if not paths:
            return {"ok": False, "cancelled": True}
        return self._run(lambda: self._open(Path(paths[0])))

    def reveal_month(self, slug: str) -> dict[str, Any]:
        """Reveal the unrevealed keys of one Choice month (asks first)."""
        from humble_bundle_keys.nextjs_choice import slug_to_display

        slug = (slug or "").strip().strip("/").lower()
        if slug_to_display(slug) is None:
            return {"ok": False, "error": f"{slug!r} is not a month like 'may-2025'."}

        def work():
            opts = flows.RunOptions(
                storage_state=DEFAULT_STATE_PATH,
                # Humble's WAF rejects reveal POSTs from a headless browser.
                headless=False,
                membership_only=slug,
                claim_delay_s=3.0,
            )
            with sync_playwright() as p:
                browser, context = get_authenticated_context(
                    p, flows.auth_options(opts, headless=False)
                )
                try:
                    rows, revealed = flows.claim_month(
                        context, opts, report=self.report, confirm=self.confirm
                    )
                finally:
                    context.close()
                    browser.close()
            if not rows:
                return {"revealed": 0, **self._table()}
            target = self._csv_path or self._ask_save_path()
            merged = self._rows + rows
            if target is None:
                # Keep the keys on screen even if the user won't save them.
                self._rows = drop_repeats(merged)
                self.report("[yellow]Not saved.[/] Export or reveal again to save a CSV.")
                return {"revealed": revealed, **self._table()}
            return {"revealed": revealed, **self._save(merged, target)}

        return self._run(work)

    # -- helpers ----------------------------------------------------------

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
            path = path.with_suffix(".csv")
        return path

    def _save(self, rows: list[GameKey], target: Path) -> dict[str, Any]:
        existed = target.exists()
        # Merge, so a key saved in an earlier export is never lost.
        self._rows, n = flows.export(rows, target, merge=True)
        self._remember(target)
        merged_note = " (merged with the keys already in that file)" if existed else ""
        self.report(f"[green]Saved {n} keys to[/] {target}{merged_note}")
        return self._table()

    def _open(self, path: Path) -> dict[str, Any]:
        self._rows = read_csv(path)
        self._remember(path)
        self.report(f"Opened {path} ({len(self._rows)} rows).")
        return self._table()

    def _remember(self, path: Path) -> None:
        self._csv_path = path
        self._settings["last_csv"] = str(path)
        self._save_settings()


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
    window = webview.create_window(
        "Humble Bundle Keys",
        html=PAGE.read_text(encoding="utf-8"),
        js_api=api,
        width=1100,
        height=780,
        min_size=(760, 520),
        background_color="#dfdedb",
    )
    api._window = window
    if log_file:
        log.debug("GUI run log: %s", log_file)
    webview.start(debug=debug)
    return 0
