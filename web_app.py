"""Local web chat for mybot. Run: python web_app.py"""

import argparse
import base64
import html
import json
import os
import secrets
import socket
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import tools
from agent import Agent
from config import WORKSPACE, current_llm_display

TOKEN = os.getenv("MYBOT_WEB_TOKEN") or secrets.token_urlsafe(24)
AUTH_USER = os.getenv("WEB_AUTH_USER", "")
AUTH_PASSWORD = os.getenv("WEB_AUTH_PASSWORD", "")
MAX_SESSIONS = 20

# The run token is exchanged once for an HttpOnly session cookie, so it does not
# have to be replayed in every URL (where it would leak via history and logs).
SESSION_COOKIE = "mybot_session"
SESSION_TOKEN = secrets.token_urlsafe(32)
CSRF_TOKEN = secrets.token_urlsafe(32)

CSP = (
    "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
    "script-src 'self' 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; "
    "base-uri 'none'; form-action 'self'"
)
SECURITY_HEADERS = (
    ("Cache-Control", "no-store"),
    ("Referrer-Policy", "no-referrer"),
    ("X-Content-Type-Options", "nosniff"),
    ("X-Frame-Options", "DENY"),
    ("Content-Security-Policy", CSP),
    ("Cross-Origin-Opener-Policy", "same-origin"),
)

_RATE_LOCK = threading.Lock()
_RATE_WINDOWS: dict[str, list[float]] = {}

LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


def _lan_ip() -> str:
    """Best-effort LAN address so a phone can reach the web UI."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("8.8.8.8", 80))
            return sock.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def _basic_ok(header: str) -> bool:
    """Optional HTTP Basic gate for public hosting; disabled when unset."""
    if not (AUTH_USER and AUTH_PASSWORD):
        return True
    if not header.startswith("Basic "):
        return False
    try:
        user, _, password = base64.b64decode(header[6:]).decode("utf-8").partition(":")
    except (ValueError, UnicodeDecodeError):
        return False
    return secrets.compare_digest(user, AUTH_USER) and secrets.compare_digest(password, AUTH_PASSWORD)
APPROVAL_TIMEOUT = 300  # seconds


def _security_headers(handler) -> None:
    for name, value in SECURITY_HEADERS:
        handler.send_header(name, value)


def _rate_limited(client: str, limit: int, window: float = 60.0) -> bool:
    """Sliding-window limiter; returns True when the caller should get a 429."""
    now = time.monotonic()
    with _RATE_LOCK:
        recent = [stamp for stamp in _RATE_WINDOWS.get(client, []) if now - stamp < window]
        if len(recent) >= limit:
            _RATE_WINDOWS[client] = recent
            return True
        recent.append(now)
        _RATE_WINDOWS[client] = recent
    return False


def _cookie_session(header: str) -> str:
    for part in (header or "").split(";"):
        name, _, value = part.strip().partition("=")
        if name == SESSION_COOKIE:
            return value
    return ""


def _lan_bind_allowed(host: str) -> bool:
    """Non-loopback listeners must be authenticated or explicitly allowed."""
    if host in LOOPBACK_HOSTS:
        return True
    if AUTH_USER and AUTH_PASSWORD:
        return True
    return os.getenv("MYBOT_ALLOW_LAN") == "1"


class Gate:
    """One pending approval, answered by the browser."""

    def __init__(self, session_id, write):
        self.session_id = session_id
        self.write = write
        self.action = ""
        self.event = threading.Event()
        self.allow = False
        self.remember = False


_sessions = {}
_turn_lock = threading.Lock()
_gates: dict[str, "Gate"] = {}
_gate_lock = threading.Lock()
_current = threading.local()


def _approve(action):
    session_id = getattr(_current, "session", None)
    with _gate_lock:
        gate = _gates.get(session_id) if session_id else None
        if gate is None and len(_gates) == 1:
            gate = next(iter(_gates.values()))
    if gate is None:
        return False
    gate.action = action
    gate.event.clear()
    gate.allow = False
    gate.write({"type": "approval", "action": action})
    if not gate.event.wait(APPROVAL_TIMEOUT):
        return False
    if gate.allow and gate.remember:
        tools.allow_for_session(action)
    return gate.allow


def _agent_for(session_id):
    agent = _sessions.get(session_id)
    if agent is None:
        if len(_sessions) >= MAX_SESSIONS:
            _sessions.pop(next(iter(_sessions)))
        agent = Agent()
        _sessions[session_id] = agent
    return agent


PAGE = """<!doctype html>
<html><head><meta charset="utf-8"><title>mybot</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
:root{--bg:#0a0a0a;--panel:#141414;--line:#262626;--text:#eee;--muted:#888;--accent:#fab283;--blue:#5c9cf5}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);font:15px/1.55 ui-sans-serif,system-ui,sans-serif;display:flex;flex-direction:column;height:100vh}
header{display:flex;align-items:center;gap:12px;padding:12px 18px;border-bottom:1px solid var(--line)}
.logo{font-weight:700;letter-spacing:3px;background:linear-gradient(90deg,var(--blue),var(--text));-webkit-background-clip:text;background-clip:text;color:transparent}
header small{color:var(--muted)}
header .grow{flex:1}
button{font:inherit;color:inherit;background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:6px 12px;cursor:pointer}
button:hover{border-color:var(--blue)}
#chat{flex:1;overflow-y:auto;padding:20px;display:flex;flex-direction:column;gap:14px}
.msg{max-width:760px;white-space:pre-wrap;word-wrap:break-word}
.you{align-self:flex-end;background:#1b2333;border:1px solid #2b3b55;border-radius:12px 12px 2px 12px;padding:9px 13px}
.bot{align-self:flex-start}
.tool{align-self:flex-start;color:var(--muted);font:12px/1.4 ui-monospace,Consolas,monospace;border-left:2px solid var(--line);padding-left:9px;max-width:760px}
.tool.err{border-color:#c05050;color:#e09090}
.tool.res{opacity:.75}
.note{align-self:center;color:var(--accent);font-size:13px}
#approval{display:none;gap:10px;align-items:center;padding:10px 18px;border-top:1px solid var(--line);background:#191410}
#approval.show{display:flex}
#approval code{color:var(--accent);font-size:12px;flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
form{display:flex;gap:10px;padding:14px 18px;border-top:1px solid var(--line);background:var(--bg)}
#input{flex:1;background:var(--panel);border:1px solid var(--line);border-radius:10px;color:var(--text);padding:11px 14px;font:inherit;resize:none;max-height:160px}
#input:focus{outline:none;border-color:var(--accent)}
#send{background:var(--accent);color:#1a1208;border:none;font-weight:600}
#send:disabled{opacity:.4;cursor:default}
</style></head><body>
<header><span class="logo">MYBOT</span><small id="model"></small><span class="grow"></span>
<small id="ws"></small><button id="new">New chat</button></header>
<div id="chat"></div>
<div id="approval"><span>Approval needed</span><code id="action"></code>
<button data-allow="1" data-remember="1">Allow session</button>
<button data-allow="1">Allow</button><button data-allow="0">Deny</button></div>
<form id="form"><textarea id="input" rows="1" placeholder="Ask mybot anything…"></textarea>
<button id="send">Send</button></form>
<script>
const CSRF = "__CSRF__";
const chat = document.getElementById("chat");
const input = document.getElementById("input");
const sendBtn = document.getElementById("send");
const approval = document.getElementById("approval");
let sid = localStorage.getItem("mybot-sid");
if (!sid) { sid = crypto.randomUUID(); localStorage.setItem("mybot-sid", sid); }
let busy = false, botEl = null, buf = "";

function add(cls, text) {
  const el = document.createElement("div");
  el.className = cls;
  el.textContent = text;
  chat.appendChild(el);
  chat.scrollTop = chat.scrollHeight;
  return el;
}
function setBusy(on) {
  busy = on; sendBtn.disabled = on; input.disabled = on;
  if (!on) input.focus();
}
function toolText(e) {
  let args = e.args || "";
  try { args = JSON.stringify(JSON.parse(args)); } catch {}
  return "⚙ " + e.name + " " + args.slice(0, 160);
}
function handle(e) {
  if (e.type === "delta") {
    buf += e.text;
    if (!botEl) botEl = add("msg bot", "");
    botEl.textContent = buf;
    chat.scrollTop = chat.scrollHeight;
  } else if (e.type === "tool") add("tool", toolText(e));
  else if (e.type === "tool_result") add("tool res", "↳ " + String(e.result).slice(0, 300));
  else if (e.type === "notice") add("note", e.text);
  else if (e.type === "approval") {
    document.getElementById("action").textContent = e.action;
    approval.classList.add("show");
  } else if (e.type === "error") add("tool err", "Error: " + e.text);
}
async function send(text) {
  if (busy || !text.trim()) return;
  setBusy(true); buf = ""; botEl = null;
  add("msg you", text);
  try {
    const r = await fetch("/api/chat", {
      method: "POST", credentials: "same-origin", headers: {"Content-Type": "application/json", "X-Mybot-CSRF": CSRF},
      body: JSON.stringify({session: sid, message: text})
    });
    if (!r.ok || !r.body) {
      let msg = "HTTP " + r.status;
      try { msg = (await r.json()).error || msg; } catch {}
      handle({type: "error", text: msg});
      return;
    }
    const reader = r.body.getReader(), dec = new TextDecoder();
    let rest = "";
    while (true) {
      const {value, done} = await reader.read();
      if (done) break;
      rest += dec.decode(value, {stream: true});
      const parts = rest.split("\\n\\n");
      rest = parts.pop();
      for (const part of parts) {
        const line = part.split("\\n").find(l => l.startsWith("data: "));
        if (line) handle(JSON.parse(line.slice(6)));
      }
    }
  } catch (err) {
    handle({type: "error", text: String(err)});
  } finally {
    setBusy(false);
  }
}
document.getElementById("form").addEventListener("submit", ev => {
  ev.preventDefault();
  const text = input.value;
  input.value = ""; input.style.height = "auto";
  send(text);
});
input.addEventListener("keydown", ev => {
  if (ev.key === "Enter" && !ev.shiftKey) { ev.preventDefault(); document.getElementById("form").requestSubmit(); }
});
input.addEventListener("input", () => {
  input.style.height = "auto"; input.style.height = Math.min(input.scrollHeight, 160) + "px";
});
approval.addEventListener("click", async ev => {
  const btn = ev.target.closest("button");
  if (!btn) return;
  approval.classList.remove("show");
  await fetch("/api/approve", {
    method: "POST", credentials: "same-origin", headers: {"Content-Type": "application/json", "X-Mybot-CSRF": CSRF},
    body: JSON.stringify({session: sid, allow: btn.dataset.allow === "1", remember: btn.dataset.remember === "1"})
  });
});
document.getElementById("new").addEventListener("click", () => {
  sid = crypto.randomUUID(); localStorage.setItem("mybot-sid", sid);
  chat.innerHTML = ""; buf = ""; botEl = null;
});
document.getElementById("model").textContent = "__MODEL__";
document.getElementById("ws").textContent = "__WORKSPACE__";
input.focus();
</script></body></html>
"""


def _page():
    return (
        PAGE.replace('"__MODEL__"', json.dumps(" \u00b7 ".join(current_llm_display())))
        .replace("__WORKSPACE__", html.escape(WORKSPACE.name))
        .replace("__CSRF__", CSRF_TOKEN)
        .encode("utf-8")
    )


class Handler(BaseHTTPRequestHandler):
    server_version = "mybot-web"

    def log_message(self, fmt, *args):
        pass

    def _authorized(self, query):
        return secrets.compare_digest(query.get("t", [""])[0], TOKEN)

    def _json(self, code, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        _security_headers(self)
        self.end_headers()
        self.wfile.write(body)

    def _session_ok(self) -> bool:
        cookie = _cookie_session(self.headers.get("Cookie", ""))
        return bool(cookie) and secrets.compare_digest(cookie, SESSION_TOKEN)

    def _csrf_ok(self) -> bool:
        supplied = self.headers.get("X-Mybot-CSRF", "")
        return bool(supplied) and secrets.compare_digest(supplied, CSRF_TOKEN)

    def _body(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
            return json.loads(self.rfile.read(length) or b"{}")
        except (ValueError, json.JSONDecodeError):
            return None

    def _auth_ok(self) -> bool:
        if _basic_ok(self.headers.get("Authorization", "")):
            return True
        self.send_response(401)
        self.send_header("WWW-Authenticate", 'Basic realm="mybot"')
        self.send_header("Content-Length", "0")
        _security_headers(self)
        self.end_headers()
        return False

    def do_GET(self):
        if not self._auth_ok():
            return
        if _rate_limited(self.client_address[0], limit=120):
            return self._json(429, {"error": "too many requests"})
        url = urlparse(self.path)
        if url.path != "/":
            return self._json(404, {"error": "not found"})
        has_token = self._authorized(parse_qs(url.query))
        if not has_token and not self._session_ok():
            return self._json(403, {"error": "bad token"})
        body = _page()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        if has_token:
            self.send_header(
                "Set-Cookie",
                f"{SESSION_COOKIE}={SESSION_TOKEN}; Path=/; HttpOnly; SameSite=Strict",
            )
        _security_headers(self)
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if not self._auth_ok():
            return
        if _rate_limited(self.client_address[0], limit=60):
            return self._json(429, {"error": "too many requests"})
        url = urlparse(self.path)
        if not self._session_ok() or not self._csrf_ok():
            return self._json(403, {"error": "missing or invalid session"})
        data = self._body()
        if not isinstance(data, dict):
            return self._json(400, {"error": "bad json"})
        session_id = str(data.get("session", ""))[:64]
        if not session_id:
            return self._json(400, {"error": "missing session"})

        if url.path == "/api/approve":
            with _gate_lock:
                gate = _gates.get(session_id)
            if gate is not None and gate.session_id == session_id:
                gate.allow = bool(data.get("allow"))
                gate.remember = bool(data.get("remember"))
                gate.event.set()
            return self._json(200, {"ok": True})

        if url.path != "/api/chat":
            return self._json(404, {"error": "not found"})
        text = str(data.get("message", "")).strip()
        if not text:
            return self._json(400, {"error": "empty message"})
        if not _turn_lock.acquire(blocking=False):
            return self._json(409, {"error": "another turn is still running"})

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        _security_headers(self)
        self.end_headers()

        def write(event):
            self.wfile.write(b"data: " + json.dumps(event).encode("utf-8") + b"\n\n")
            self.wfile.flush()

        gate = Gate(session_id, write)
        with _gate_lock:
            _gates[session_id] = gate
        _current.session = session_id
        try:
            write({"type": "start", "model": _agent_for(session_id).model})
            for event in _agent_for(session_id).respond_stream(text):
                write(event)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as exc:
            try:
                write({"type": "error", "text": f"{type(exc).__name__}: {exc}"})
            except OSError:
                pass
        finally:
            _current.session = None
            with _gate_lock:
                if _gates.get(session_id) is gate:
                    del _gates[session_id]
            _turn_lock.release()


def main():
    parser = argparse.ArgumentParser(description="mybot local web chat")
    parser.add_argument("--port", type=int, default=8800)
    parser.add_argument(
        "--host", default="127.0.0.1", help="use 0.0.0.0 to allow phones on your network"
    )
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    if not _lan_bind_allowed(args.host):
        raise SystemExit(
            f"Refusing to listen on {args.host} without authentication. "
            "Set WEB_AUTH_USER and WEB_AUTH_PASSWORD, or MYBOT_ALLOW_LAN=1 to override."
        )
    if args.host not in LOOPBACK_HOSTS:
        print("Warning: the web UI can run shell commands. Use it only on a trusted network.")

    tools.set_approval_handler(_approve)
    try:
        server = ThreadingHTTPServer((args.host, args.port), Handler)
    except OSError as exc:
        raise SystemExit(f"Port {args.port} is busy ({exc}). Try --port 8801.")
    server.daemon_threads = True
    shown = args.host if args.host not in ("0.0.0.0", "::") else _lan_ip()
    url = f"http://{shown}:{args.port}/?t={TOKEN}"
    print(f"mybot web: {url}")
    print("Press Ctrl+C to stop.")
    if not args.no_browser:
        threading.Timer(0.5, webbrowser.open, args=(url,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")


if __name__ == "__main__":
    main()
