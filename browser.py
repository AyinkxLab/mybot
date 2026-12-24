"""Real browser control for the agent, backed by Playwright.

All Playwright calls run on one dedicated thread: the sync API cannot be shared
between threads, and tools are called from TUI/web worker threads.
"""

import atexit
import importlib.util
import os
import queue
import shutil
import threading
from pathlib import Path
from urllib.parse import urlparse

PROFILE_DIR_ENV = "MYBOT_BROWSER_DIR"
DEFAULT_PROFILE_DIR = str(Path(__file__).resolve().parent / ".mybot_browser")
PAYMENT_WORDS = (
    "pay now",
    "place order",
    "buy now",
    "complete purchase",
    "confirm payment",
    "submit payment",
    "complete order",
    "submit order",
    "confirm order",
)
PAYMENT_PATHS = ("checkout", "payment", "billing")

_JS_ELEMENTS = """
() => {
  const out = [];
  const nodes = document.querySelectorAll(
    'a,button,input,textarea,select,[role="button"],[role="link"],[contenteditable="true"]'
  );
  let i = 0;
  for (const e of nodes) {
    const r = e.getBoundingClientRect();
    const s = getComputedStyle(e);
    if (r.width < 2 || r.height < 2 || s.display === 'none' || s.visibility === 'hidden') continue;
    if (e.disabled) continue;
    const raw = e.getAttribute('aria-label') || e.getAttribute('placeholder') ||
      e.getAttribute('title') || e.innerText || e.value || e.name || e.type || '';
    e.setAttribute('data-mybot-idx', String(i));
    out.push({
      i: i,
      tag: e.tagName.toLowerCase(),
      type: e.type || '',
      label: raw.replace(/\\s+/g, ' ').trim().slice(0, 80)
    });
    i += 1;
    if (i >= 120) break;
  }
  return out;
}
"""

_queue: queue.Queue = queue.Queue()
_thread = None


def _serve():
    from playwright.sync_api import sync_playwright

    pw = sync_playwright().start()
    state = {"ctx": None, "page": None}
    while True:
        fn, box, done = _queue.get()
        try:
            box["result"] = fn(pw, state)
        except Exception as exc:  # noqa: BLE001 - error is returned to the agent
            box["error"] = exc
        finally:
            done.set()


def _playwright_installed() -> bool:
    """True when the optional Playwright package can be imported."""
    return importlib.util.find_spec("playwright") is not None


def _call(fn, timeout=120):
    global _thread
    if not _playwright_installed():
        raise RuntimeError(
            "browser tools need the optional playwright package: "
            "pip install playwright && python -m playwright install chromium"
        )
    if _thread is None or not _thread.is_alive():
        _thread = threading.Thread(target=_serve, daemon=True, name="mybot-browser")
        _thread.start()
    box, done = {}, threading.Event()
    _queue.put((fn, box, done))
    if not done.wait(timeout):
        raise TimeoutError("browser did not respond in time")
    if "error" in box:
        raise box["error"]
    return box["result"]


def _profile_dir() -> str:
    return os.getenv(PROFILE_DIR_ENV, DEFAULT_PROFILE_DIR)


def _headless() -> bool:
    return os.getenv("BROWSER_HEADLESS", "").strip().lower() in {"1", "true", "yes"}


def _command_exe(command: str) -> str:
    command = command.strip()
    if command.startswith('"'):
        end = command.find('"', 1)
        return command[1:end] if end > 0 else ""
    return command.split(" ")[0]


def default_browser() -> dict:
    """Launch kwargs for the browser Windows is set to use, if Playwright can drive it."""
    if os.name != "nt":
        for name in ("google-chrome", "chromium", "chromium-browser", "brave-browser"):
            exe = shutil.which(name)
            if exe:
                return {"executable_path": exe}
        return {}
    try:
        import winreg
    except ImportError:
        return {}
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice",
        ) as key:
            prog = winreg.QueryValueEx(key, "ProgId")[0]
        with winreg.OpenKey(
            winreg.HKEY_CLASSES_ROOT, rf"{prog}\shell\open\command"
        ) as key:
            command = winreg.QueryValueEx(key, "")[0]
    except OSError:
        return {}
    exe = _command_exe(command)
    if not exe or not Path(exe).exists():
        return {}
    name = Path(exe).name.lower()
    if "firefox" in name or "iexplore" in name:
        return {}  # Playwright only drives its own Firefox build.
    if name == "chrome.exe":
        return {"channel": "chrome"}
    if name == "msedge.exe":
        return {"channel": "msedge"}
    if any(brand in name for brand in ("brave", "vivaldi", "opera", "chromium", "yandex")):
        return {"executable_path": exe}
    return {}


def _launch(pw):
    common = dict(
        user_data_dir=_profile_dir(),
        headless=_headless(),
        viewport={"width": 1280, "height": 800},
        args=["--disable-blink-features=AutomationControlled"],
    )
    last = None
    override = os.getenv("BROWSER_CHANNEL", "").strip()
    attempts = [{"channel": override}] if override else []
    picked = default_browser()
    if picked:
        attempts.append(picked)
    attempts += [{"channel": "chrome"}, {"channel": "msedge"}, {}]
    for attempt in attempts:
        try:
            return pw.chromium.launch_persistent_context(**attempt, **common)
        except Exception as exc:  # noqa: BLE001 - try the next installed browser
            last = exc
    raise RuntimeError(
        "no usable browser: install Edge/Chrome or run `playwright install chromium` "
        f"({last})"
    )


def _page(pw, state):
    ctx = state.get("ctx")
    if ctx is not None:
        try:
            ctx.pages  # raises once the browser window is gone
        except Exception:  # noqa: BLE001
            ctx = None
            state["ctx"] = None
    if ctx is None:
        ctx = _launch(pw)
        state["ctx"] = ctx
    page = state.get("page")
    if page is None or page.is_closed():
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        state["page"] = page
    return page


def _collect(page) -> dict:
    elements = page.evaluate(_JS_ELEMENTS) or []
    try:
        text = page.inner_text("body")
    except Exception:  # noqa: BLE001
        text = ""
    return {
        "url": page.url,
        "title": page.title(),
        "elements": elements,
        "text": text[:4000],
    }


def _format(page_info: dict) -> str:
    lines = [f"URL: {page_info['url']}", f"Title: {page_info['title']}", "", "Elements:"]
    if page_info["elements"]:
        for e in page_info["elements"]:
            kind = e["tag"] + (f"[{e['type']}]" if e["type"] else "")
            lines.append(f"  [{e['i']}] {kind} {e['label']!r}")
    else:
        lines.append("  (none found)")
    lines += ["", "Text:", page_info["text"]]
    return "\n".join(lines)


def _check_url(url: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https", "file"}:
        raise ValueError("only http, https and file URLs are supported")


def domain(url: str) -> str:
    return urlparse(url).hostname or "local"


def is_payment(url: str, label: str = "") -> bool:
    text = (label or "").lower()
    if any(word in text for word in PAYMENT_WORDS):
        return True
    path = urlparse(url).path.lower()
    return any(f"/{word}" in path for word in PAYMENT_PATHS)


def open_page(url: str) -> str:
    _check_url(url)

    def run(pw, state):
        page = _page(pw, state)
        page.goto(url, wait_until="domcontentloaded", timeout=30000)
        page.wait_for_timeout(400)
        return _format(_collect(page))

    return _call(run)


def inspect() -> dict:
    def run(pw, state):
        page = _page(pw, state)
        return _collect(page)

    return _call(run)


def snapshot() -> str:
    return _format(inspect())


def _after_action(page) -> str:
    try:
        page.wait_for_load_state("domcontentloaded", timeout=5000)
    except Exception:  # noqa: BLE001
        pass
    page.wait_for_timeout(400)
    return _format(_collect(page))


def click(index: int) -> str:
    def run(pw, state):
        page = _page(pw, state)
        page.locator(f'[data-mybot-idx="{int(index)}"]').first.click(timeout=10000)
        return _after_action(page)

    return _call(run)


def fill(index: int, text: str) -> str:
    def run(pw, state):
        page = _page(pw, state)
        page.locator(f'[data-mybot-idx="{int(index)}"]').first.fill(text, timeout=10000)
        return _after_action(page)

    return _call(run)


def press(key: str) -> str:
    key = (key or "").strip()
    if not key or len(key) > 20:
        raise ValueError("press needs a key name such as Enter or Escape")

    def run(pw, state):
        page = _page(pw, state)
        page.keyboard.press(key)
        return _after_action(page)

    return _call(run)


def text() -> str:
    return _format(inspect())


def screenshot(path: str) -> str:
    target = Path(path).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)

    def run(pw, state):
        page = _page(pw, state)
        page.screenshot(path=str(target))
        return f"Saved screenshot to {path}"

    return _call(run)


def close() -> str:
    def run(pw, state):
        ctx = state.get("ctx")
        if ctx is not None:
            ctx.close()
        state["ctx"] = None
        state["page"] = None
        return "Browser closed."

    return _call(run, timeout=30)


def _shutdown():
    # Never start the worker just to close a browser that was never opened;
    # without Playwright that used to spawn a thread that always crashed.
    if _thread is None:
        return
    try:
        close()
    except Exception:  # noqa: BLE001
        pass


atexit.register(_shutdown)
