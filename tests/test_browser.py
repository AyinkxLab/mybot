import importlib.util

import pytest

import browser
import tools

HAS_PLAYWRIGHT = importlib.util.find_spec("playwright") is not None


def test_domain_and_payment_detection():
    assert browser.domain("https://shop.example.com/cart") == "shop.example.com"
    assert browser.is_payment("https://shop.example.com/x", "Place order")
    assert browser.is_payment("https://shop.example.com/checkout", "Continue")
    assert not browser.is_payment("https://shop.example.com/x", "Read more")


def test_payment_gate_ignores_session_approval(monkeypatch):
    calls = []
    tools.clear_session_approvals()
    tools.set_approval_handler(lambda action: calls.append(action) or True)
    monkeypatch.setattr(tools, "REQUIRE_APPROVAL", True)
    info = {
        "url": "https://shop.example.com/checkout",
        "title": "Checkout",
        "elements": [{"i": 0, "tag": "button", "type": "", "label": "Place order"}],
        "text": "",
    }
    monkeypatch.setattr(browser, "inspect", lambda: info)
    monkeypatch.setattr(browser, "click", lambda index: "clicked")
    tools.allow_for_session("browser on shop.example.com")

    assert tools.browser_click(0) == "clicked"
    assert calls and calls[-1].startswith("PAYMENT:")
    tools.clear_session_approvals()


def test_normal_site_asks_once_per_session(monkeypatch):
    calls = []
    tools.clear_session_approvals()
    tools.set_approval_handler(lambda action: calls.append(action) or True)
    monkeypatch.setattr(tools, "REQUIRE_APPROVAL", True)
    info = {
        "url": "https://example.com/",
        "title": "Example",
        "elements": [{"i": 0, "tag": "a", "type": "", "label": "More"}],
        "text": "",
    }
    monkeypatch.setattr(browser, "inspect", lambda: info)
    monkeypatch.setattr(browser, "click", lambda index: "clicked")

    assert tools.browser_click(0) == "clicked"
    assert calls == ["browser on example.com"]

    tools.allow_for_session("browser on example.com")
    assert tools.browser_click(0) == "clicked"
    assert calls == ["browser on example.com"]
    tools.clear_session_approvals()


@pytest.mark.skipif(not HAS_PLAYWRIGHT, reason="optional playwright dependency not installed")
def test_real_browser_fill_and_click(tmp_path, monkeypatch):
    page = tmp_path / "page.html"
    page.write_text(
        "<input id=i placeholder=Name>"
        "<button onclick=\"document.getElementById('o').textContent="
        "'clicked '+document.getElementById('i').value\">Go</button>"
        "<div id=o>no</div>",
        encoding="utf-8",
    )
    monkeypatch.setenv("MYBOT_BROWSER_DIR", str(tmp_path / "profile"))
    monkeypatch.setenv("BROWSER_HEADLESS", "1")
    browser.close()
    try:
        listing = browser.open_page(page.as_uri())
    except (RuntimeError, TimeoutError) as exc:
        pytest.skip(f"no browser available: {exc}")
    try:
        assert "Go" in listing
        info = browser.inspect()
        button = next(e for e in info["elements"] if e["label"] == "Go")
        field = next(e for e in info["elements"] if e["tag"] == "input")
        browser.fill(field["i"], "Ada")
        browser.click(button["i"])
        assert "clicked Ada" in browser.snapshot()
    finally:
        browser.close()


def test_call_reports_missing_playwright_without_starting_a_thread(monkeypatch):
    monkeypatch.setattr(browser, "_thread", None)
    monkeypatch.setattr(browser, "_playwright_installed", lambda: False)
    try:
        browser.open_page("https://example.com")
        raise AssertionError("missing playwright must raise")
    except RuntimeError as exc:
        assert "playwright" in str(exc)
    assert browser._thread is None


def test_shutdown_is_a_noop_when_no_worker_started(monkeypatch):
    monkeypatch.setattr(browser, "_thread", None)
    browser._shutdown()
    assert browser._thread is None
