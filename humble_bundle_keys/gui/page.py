"""The window's page: index.html with the fonts inlined, and month parsing.

No pywebview import, so it's testable and usable from the self-test.
"""

from __future__ import annotations

import base64
from pathlib import Path

PAGE = Path(__file__).with_name("index.html")
FONTS = Path(__file__).with_name("fonts")
# The website's faces (SIL Open Font License; see fonts/README.md).
FACES = [
    ("Barlow", 400, "barlow-400.woff2"),
    ("Barlow", 500, "barlow-500.woff2"),
    ("Barlow", 600, "barlow-600.woff2"),
    ("Barlow Condensed", 700, "barlow-condensed-700.woff2"),
]


def page_html() -> str:
    """index.html with the fonts inlined: the window loads it as a string, so
    relative URLs would not resolve, and the app must not need the network."""
    faces = []
    for family, weight, name in FACES:
        try:
            data = base64.b64encode((FONTS / name).read_bytes()).decode("ascii")
        except OSError:
            continue  # the system face takes over
        faces.append(
            f"@font-face{{font-family:'{family}';font-weight:{weight};font-style:normal;"
            f"src:url(data:font/woff2;base64,{data}) format('woff2');}}"
        )
    return PAGE.read_text(encoding="utf-8").replace("/*FONTS*/", "\n".join(faces), 1)


def month_slug(text: str) -> str:
    """'May 2025', 'may-2025' or '/may-2025/' -> 'may-2025'."""
    return "-".join((text or "").strip().strip("/").lower().split())
