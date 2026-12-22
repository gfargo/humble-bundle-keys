"""Finding the library's search box (issue #42).

A Windows 11 install (Finnish account) signed in, loaded /home/library, saw
the "Search by name" box, and then timed out typing into it: by then no
element had that placeholder. The app now asks for the page in English,
looks for the box again if it changes, and says what the page showed if it
can't find one.
"""

from __future__ import annotations

import pytest

from humble_bundle_keys import auth, nextjs_choice
from humble_bundle_keys.nextjs_choice import LibraryUnavailable


class Box:
    def __init__(self, page: FakePage, selector: str) -> None:
        self.page, self.selector = page, selector

    def count(self) -> int:
        return 1 if self.selector in self.page.present else 0

    def is_visible(self) -> bool:
        return self.selector in self.page.present

    def fill(self, text: str, timeout: int = 0) -> None:
        if self.page.vanish_on_fill:
            self.page.vanish_on_fill -= 1
            raise TimeoutError(
                f'Timeout {timeout}ms exceeded.\nwaiting for locator("{self.selector}")'
            )
        self.page.typed.append((self.selector, text))

    @property
    def first(self) -> Box:
        return self


class FakePage:
    url = "https://www.humblebundle.com/home/library"

    def __init__(self, present: set[str], vanish_on_fill: int = 0) -> None:
        self.present = present
        self.vanish_on_fill = vanish_on_fill
        self.typed: list[tuple[str, str]] = []
        self.waited = 0

    def locator(self, selector: str) -> Box:
        return Box(self, selector)

    def wait_for_timeout(self, ms: int) -> None:
        self.waited += ms

    def wait_for_load_state(self, *a, **k) -> None:
        pass

    def add_init_script(self, script: str) -> None:
        pass

    def on(self, event, handler) -> None:
        pass

    def goto(self, url: str, **kwargs) -> None:
        pass

    def evaluate(self, script: str, *args):
        return ["text:Hae nimellä", "search:-"]

    def inner_text(self, selector: str, timeout: int = 0) -> str:
        return "Kirjasto" if selector == "h1" else ""


ENGLISH = 'input[placeholder="Search by name"]'


def test_the_english_box_is_used_when_it_is_there():
    page = FakePage({ENGLISH, 'main input[type="search"]'})
    assert nextjs_choice._find_search_box(page, timeout_ms=0).selector == ENGLISH


def test_another_search_input_is_used_when_the_english_one_is_missing():
    page = FakePage({'main input[type="search"]'})
    box = nextjs_choice._find_search_box(page, timeout_ms=0)
    assert box.selector == 'main input[type="search"]'


def test_no_box_says_what_the_page_showed_instead():
    page = FakePage(set())
    with pytest.raises(LibraryUnavailable) as caught:
        nextjs_choice._find_search_box(page, timeout_ms=3_000)
    assert "Inputs on the page: text:Hae nimellä, search:-." in str(caught.value)
    assert page.waited == 3_000  # it kept looking for the whole timeout


def test_a_box_that_vanishes_before_typing_is_found_again(monkeypatch):
    # The #42 failure: visible, then gone when the app typed into it.
    monkeypatch.setattr(nextjs_choice, "_wait_for_body", lambda *a, **k: True)
    page = FakePage({ENGLISH}, vanish_on_fill=1)
    nextjs_choice._open_library(page, [], lambda r: None, "May 2025")
    assert page.typed == [(ENGLISH, "May 2025")]


def test_a_box_that_keeps_failing_is_a_library_error_not_a_timeout(monkeypatch):
    monkeypatch.setattr(nextjs_choice, "_wait_for_body", lambda *a, **k: True)
    page = FakePage({ENGLISH}, vanish_on_fill=4)  # two loads, two tries each
    with pytest.raises(LibraryUnavailable) as caught:
        nextjs_choice._open_library(page, [], lambda r: None, "May 2025")
    assert "stopped responding" in str(caught.value) and "Hae nimellä" in str(caught.value)


def test_a_box_that_disappears_for_good_is_a_library_error(monkeypatch):
    monkeypatch.setattr(nextjs_choice, "_wait_for_body", lambda *a, **k: True)
    monkeypatch.setattr(nextjs_choice, "page_summary", lambda page, buttons: "")

    def vanish(self, text, timeout=0):
        self.page.present = set()
        raise TimeoutError("Timeout 15000ms exceeded.")

    monkeypatch.setattr(Box, "fill", vanish)
    with pytest.raises(LibraryUnavailable) as caught:
        nextjs_choice._open_library(FakePage({ENGLISH}), [], lambda r: None, "May 2025")
    assert "no library search box" in str(caught.value)


def test_every_browser_context_asks_for_english():
    import inspect

    source = inspect.getsource(auth)
    assert auth.CONTEXT_OPTIONS == {"locale": "en-US"}
    calls = source.count("browser.new_context(")
    assert calls == source.count("**CONTEXT_OPTIONS)") and calls >= 4
