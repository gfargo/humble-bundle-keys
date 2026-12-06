"""Entry point of the packaged desktop app (PyInstaller runs this).

``--install-browser`` downloads Playwright's Chromium, for machines with no
Chrome or Edge (the window offers the same download when it needs one).

``--self-test`` checks the two things a build can break, without a Humble
account: the bundled Playwright driver starts a headless browser and loads a
page, and the window toolkit's libraries load. On Linux, where Qt WebEngine is
bundled (and trimmed), it renders a page offscreen. CI runs it on every build.
"""

import os
import sys

# The Linux window is Qt WebEngine, which only ever shows the app's own bundled
# page. Chromium's sandbox needs unprivileged user namespaces, which Ubuntu
# 24.04+ blocks for unconfined apps, so the page would not render there.
if sys.platform.startswith("linux"):
    os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")

# A frozen Playwright looks for its Chromium inside the app bundle, where there
# is none. Point it at the usual per-user location instead, so the Chromium the
# app downloads (when there is no Chrome or Edge) outlives app updates.
if getattr(sys, "frozen", False) and "PLAYWRIGHT_BROWSERS_PATH" not in os.environ:
    from humble_bundle_keys.auth import default_browsers_path

    os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(default_browsers_path())


def browser_test() -> str:
    from playwright.sync_api import sync_playwright

    from humble_bundle_keys import auth

    with sync_playwright() as p:
        browser = auth.launch_browser(p, headless=True)
        page = browser.new_page()
        page.set_content("<title>ok</title>")
        title = page.title()
        browser.close()
    if title != "ok":
        raise RuntimeError(f"page title was {title!r}")
    return auth._working_channel or "chromium"


def toolkit_test() -> str:
    if sys.platform == "darwin":
        import webview.platforms.cocoa  # noqa: F401

        return "cocoa"
    if sys.platform == "win32":
        import webview.platforms.winforms  # noqa: F401

        return "winforms"
    return _qt_render_test()


def _qt_render_test() -> str:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtCore import QTimer
    from PyQt6.QtWebEngineWidgets import QWebEngineView
    from PyQt6.QtWidgets import QApplication

    app = QApplication(sys.argv[:1])
    view = QWebEngineView()
    result = {}

    def done(ok: bool) -> None:
        view.page().runJavaScript("document.title", lambda t: (result.update(title=t), app.quit()))

    view.loadFinished.connect(done)
    QTimer.singleShot(30_000, app.quit)
    view.setHtml("<title>ok</title>")
    app.exec()
    if result.get("title") != "ok":
        raise RuntimeError(f"Qt WebEngine did not render the page: {result}")
    return "qt"


def page_test() -> int:
    """The window's page builds with every font inlined (a build can drop data files)."""
    from humble_bundle_keys.gui.app import _FACES, page_html

    fonts = page_html().count("data:font/woff2")
    if fonts != len(_FACES):
        raise RuntimeError(f"Only {fonts} of {len(_FACES)} fonts were bundled")
    return fonts


def self_test() -> int:
    channel = browser_test()
    toolkit = toolkit_test()
    fonts = page_test()
    print(f"self-test: browser={channel} toolkit={toolkit} fonts={fonts} ok")
    return 0


if __name__ == "__main__":
    if "--install-browser" in sys.argv[1:]:
        from humble_bundle_keys.auth import install_chromium

        install_chromium()
        print("Chromium installed.")
        sys.exit(0)
    if "--self-test" in sys.argv[1:]:
        sys.exit(self_test())
    from humble_bundle_keys.gui import run

    sys.exit(run())
