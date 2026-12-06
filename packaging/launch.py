"""Entry point of the packaged desktop app (PyInstaller runs this).

``--self-test`` starts a headless browser the way the app would, loads a
page, and exits 0 on success. CI runs it on every build to prove the bundled
Playwright driver works; it needs no window and no Humble account.
"""

import sys


def self_test() -> int:
    from playwright.sync_api import sync_playwright

    from humble_bundle_keys import auth

    with sync_playwright() as p:
        browser = auth.launch_browser(p, headless=True)
        page = browser.new_page()
        page.set_content("<title>ok</title>")
        title = page.title()
        browser.close()
    print(f"self-test: browser={auth._working_channel or 'chromium'} title={title}")
    return 0 if title == "ok" else 1


if __name__ == "__main__":
    if "--self-test" in sys.argv[1:]:
        sys.exit(self_test())
    from humble_bundle_keys.gui import run

    sys.exit(run())
