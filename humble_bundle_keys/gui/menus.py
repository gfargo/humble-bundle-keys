"""The desktop app's menu bar.

pywebview builds native menus from this on macOS, Windows and Linux. On macOS,
items in the "__app__" menu go into the application menu, under About; the
standard Edit and View menus stay, so copy and paste keep working.

Every item runs a named command in the page (hbk.command in index.html), so a
menu item and the matching button do exactly the same thing.
"""

from __future__ import annotations

import sys
from collections.abc import Callable

from webview.menu import Menu, MenuAction, MenuSeparator

# (menu title, [(item title, command) or None for a separator])
MENUS: list[tuple[str, list[tuple[str, str] | None]]] = [
    (
        "File",
        [
            ("Open a CSV…", "open"),
            ("Export My Keys…", "export"),
            None,
            ("Reveal All Unrevealed Keys…", "reveal-all"),
        ],
    ),
    (
        "Help",
        [
            ("Humble Bundle Keys Help", "docs"),
            ("Report a Problem…", "report"),
            ("Open Log Folder", "logs"),
            None,
            ("Sponsor on GitHub…", "sponsor"),
            ("Work with Me…", "hire"),
            None,
            ("About Humble Bundle Keys", "about"),
        ],
    ),
]
APP_MENU = [("Check for Updates…", "updates")]


def _items(entries, run: Callable[[str], None]):
    out = []
    for entry in entries:
        if entry is None:
            out.append(MenuSeparator())
        else:
            title, command = entry
            out.append(MenuAction(title, lambda command=command: run(command)))
    return out


def app_menus(run: Callable[[str], None], platform: str | None = None) -> list[Menu]:
    """The menu bar, with ``run(command)`` called for each item."""
    platform = platform or sys.platform
    menus = []
    if platform == "darwin":
        menus.append(Menu("__app__", _items(APP_MENU, run)))
        help_items = MENUS[1][1]
    else:
        # No application menu off macOS: Check for Updates goes in Help.
        help_items = MENUS[1][1][:-1] + [APP_MENU[0], MENUS[1][1][-1]]
    menus.append(Menu("File", _items(MENUS[0][1], run)))
    menus.append(Menu("Help", _items(help_items, run)))
    return menus
