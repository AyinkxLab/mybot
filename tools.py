import base64
import difflib
import io
import ipaddress
import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests

import browser
import jobs
import state
from config import (
    ALLOW_PRIVATE_HTTP,
    ALLOW_SHELL,
    GITHUB_API,
    GITHUB_TOKEN,
    MAX_TOOL_OUTPUT,
    REQUIRE_APPROVAL,
    SHELL_TIMEOUT,
    SMTP_FROM,
    SMTP_HOST,
    SMTP_PASSWORD,
    SMTP_PORT,
    SMTP_USER,
    TOKENS_PATH,
    WORKSPACE,
    load_tokens,
)

MAX_OUTPUT = MAX_TOOL_OUTPUT

_approval_handler = None
_session_approved: set[str] = set()


def set_approval_handler(handler) -> None:
    global _approval_handler
    _approval_handler = handler


def allow_for_session(action: str) -> None:
    _session_approved.add(action)


def clear_session_approvals() -> None:
    _session_approved.clear()


def _ask_approval(action: str) -> bool:
    if action in _session_approved:
        return True
    if _approval_handler is None:
        return False
    return bool(_approval_handler(action))


def _hard_approval(action: str) -> bool:
    """Ask every time, ignoring 'allow session' (used for payments)."""
    if _approval_handler is None:
        return False
    return bool(_approval_handler(action))


# Only these variables are handed to shell commands. Provider keys, SMTP and
# chat-adapter secrets stay in the mybot process: a model-influenced command
# must not be able to read them out of the environment.
SHELL_ENV_ALLOWLIST = (
    # POSIX basics
    "PATH",
    "HOME",
    "SHELL",
    "TERM",
    "TEMP",
    "TMP",
    "TMPDIR",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "SSH_AUTH_SOCK",
    "PYTHONIOENCODING",
    # Windows basics: gh/pip/git expect these to locate profiles and config.
    "PATHEXT",
    "COMSPEC",
    "SYSTEMROOT",
    "SYSTEMDRIVE",
    "WINDIR",
    "USERPROFILE",
    "USERNAME",
    "USERDOMAIN",
    "HOMEDRIVE",
    "HOMEPATH",
    "APPDATA",
    "LOCALAPPDATA",
    "PROGRAMDATA",
    "PROGRAMFILES",
    "PROGRAMFILES(X86)",
)

# Commands allowed to receive GitHub credentials. Everything else never sees
# them, so a prompt-injected `curl`/`python` cannot exfiltrate the token.
GITHUB_TOKEN_COMMANDS = {"gh", "gh.exe", "git", "git.exe"}


def _shell_env(command: list[str] | None = None) -> dict:
    env = {name: os.environ[name] for name in SHELL_ENV_ALLOWLIST if name in os.environ}
    env["GIT_TERMINAL_PROMPT"] = "0"
    first = (command or [""])[0].replace("\\", "/").rsplit("/", 1)[-1].lower()
    if GITHUB_TOKEN and first in GITHUB_TOKEN_COMMANDS:
        env["GITHUB_TOKEN"] = GITHUB_TOKEN
        env["GH_TOKEN"] = GITHUB_TOKEN
    return env


def _command_argv(command: str) -> list[str]:
    """Best-effort argv for `run_shell` so the env can be scoped per program."""
    import shlex

    try:
        return shlex.split(command)
    except ValueError:
        return command.split()


DESTRUCTIVE_SHELL_PATTERNS = (
    "git push",
    "git.exe push",
    "gh pr create",
    "gh release",
    "gh repo delete",
    "gh api --method post",
    "gh api --method patch",
    "gh api --method delete",
    "gh api -x post",
    "gh api -x patch",
    "gh api -x delete",
)


def _normalize_command(command: str) -> str:
    cleaned = command.lower().replace('"', " ").replace("'", " ")
    return " ".join(cleaned.split())


def _is_destructive(command: str) -> bool:
    normalized = _normalize_command(command)
    if any(pattern in normalized for pattern in DESTRUCTIVE_SHELL_PATTERNS):
        return True
    tokens = normalized.split()
    if "push" in tokens and any(token in {"git", "git.exe"} for token in tokens):
        return True
    return False


def _safe_path(relative: str) -> Path:
    target = (WORKSPACE / relative).resolve()
    if WORKSPACE != target and WORKSPACE not in target.parents:
        raise ValueError(f"Path escapes workspace: {relative}")
    return target


def _truncate(text: str) -> str:
    if len(text) > MAX_OUTPUT:
        return text[:MAX_OUTPUT] + f"\n...[truncated {len(text) - MAX_OUTPUT} chars]"
    return text


_snapshot: dict = {}
_snapshot_dir = None
_snapshot_active = False


def begin_snapshot() -> None:
    global _snapshot, _snapshot_active, _snapshot_dir
    _snapshot = {}
    _snapshot_dir = tempfile.mkdtemp(prefix="mybot_snap-")
    _snapshot_active = True


def end_snapshot() -> dict:
    global _snapshot_active, _snapshot_dir
    _snapshot_active = False
    result = dict(_snapshot)
    if not result and _snapshot_dir:
        shutil.rmtree(_snapshot_dir, ignore_errors=True)
        _snapshot_dir = None
    return result


def discard_snapshot(snapshot: dict) -> None:
    for directory in {Path(backup).parent for backup in snapshot.values() if backup}:
        shutil.rmtree(directory, ignore_errors=True)


def restore_snapshot(snapshot: dict, text: bool = False) -> str:
    restored = 0
    for path, content in snapshot.items():
        target = Path(path)
        try:
            if content is None:
                if target.is_file():
                    target.unlink()
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                if text:
                    target.write_text(content, encoding="utf-8")
                else:
                    shutil.copy2(content, target)
            restored += 1
        except Exception as exc:
            return f"ERROR restoring {path}: {exc}"
    return f"Restored {restored} file(s)."


def snapshot_text(snapshot: dict) -> dict:
    before = {}
    for path, backup in snapshot.items():
        try:
            before[path] = (
                Path(backup).read_text(encoding="utf-8", errors="replace")
                if backup and Path(backup).is_file()
                else None
            )
        except Exception:
            before[path] = None
    return before


def read_snapshot_files(snapshot: dict) -> dict:
    after = {}
    for path in snapshot:
        target = Path(path)
        try:
            after[path] = (
                target.read_text(encoding="utf-8", errors="replace") if target.is_file() else None
            )
        except Exception:
            after[path] = None
    return after


def _record_snapshot(target: Path) -> None:
    if not _snapshot_active or _snapshot_dir is None:
        return
    key = str(target)
    if key in _snapshot:
        return
    if not target.is_file():
        _snapshot[key] = None
        return
    backup = Path(_snapshot_dir) / f"{len(_snapshot)}{target.suffix}"
    try:
        shutil.copy2(target, backup)
        _snapshot[key] = str(backup)
    except Exception:
        _snapshot[key] = None


def read_file(path: str) -> str:
    target = _safe_path(path)
    if not target.is_file():
        return f"ERROR: file not found: {path}"
    try:
        with target.open("r", encoding="utf-8", errors="replace") as handle:
            text = handle.read(MAX_OUTPUT + 1)
    except Exception as exc:
        return f"ERROR: {exc}"
    if len(text) > MAX_OUTPUT:
        return text[:MAX_OUTPUT] + f"\n...[truncated; file is larger than {MAX_OUTPUT} chars]"
    return text


def write_file(path: str, content: str) -> str:
    target = _safe_path(path)
    previous = (
        target.read_text(encoding="utf-8", errors="replace") if target.is_file() else None
    )
    diff_lines = ""
    if previous is not None and previous != content:
        diff = list(
            difflib.unified_diff(
                previous.splitlines(), content.splitlines(), "before", "after", lineterm=""
            )
        )
        diff_lines = "\n".join(diff[:200])
        if REQUIRE_APPROVAL and not _ask_approval(f"overwrite {path}:\n{diff_lines}"):
            return f"DENIED: user did not approve overwriting {path}"
    _record_snapshot(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    if diff_lines:
        return f"Wrote {len(content)} chars to {path}\n{diff_lines}"
    return f"Wrote {len(content)} chars to {path}"


def list_dir(path: str = ".") -> str:
    target = _safe_path(path)
    if not target.is_dir():
        return f"ERROR: not a directory: {path}"
    entries = []
    for item in sorted(target.iterdir()):
        entries.append(f"{'dir ' if item.is_dir() else 'file'}  {item.name}")
    return "\n".join(entries) if entries else "(empty)"


def run_shell(command: str) -> str:
    if not ALLOW_SHELL:
        return "ERROR: shell execution is disabled (ALLOW_SHELL=false)"
    if REQUIRE_APPROVAL and _is_destructive(command):
        if not _ask_approval(f"shell command: {command}"):
            return (
                "DENIED: this command needs the user's approval. "
                "Summarize the changes and ask the user to approve before pushing or opening a PR."
            )
    try:
        result = subprocess.run(
            command,
            shell=True,
            cwd=str(WORKSPACE),
            capture_output=True,
            text=True,
            timeout=SHELL_TIMEOUT,
            env=_shell_env(_command_argv(command)),
        )
    except subprocess.TimeoutExpired:
        return f"ERROR: command timed out after {SHELL_TIMEOUT}s (raise SHELL_TIMEOUT in .env)"
    except Exception as exc:
        return f"ERROR: {exc}"
    output = (result.stdout or "") + (result.stderr or "")
    return _truncate(f"exit={result.returncode}\n{output}".strip())


def run_shell_argv(argv: list) -> str:
    """Run a command without a shell, passing each argument verbatim.

    Preferred over `run_shell` for anything the model constructs: no shell means
    no globbing, redirection, pipes or `$()` expansion, so a crafted argument
    cannot smuggle in a second command.
    """
    if not ALLOW_SHELL:
        return "ERROR: shell execution is disabled (ALLOW_SHELL=false)"
    if (
        not isinstance(argv, list)
        or not argv
        or not all(isinstance(part, str) and part for part in argv)
    ):
        return "ERROR: argv must be a non-empty list of non-empty strings"
    label = " ".join(argv)
    if REQUIRE_APPROVAL and _is_destructive(label):
        if not _ask_approval(f"shell command: {label}"):
            return (
                "DENIED: this command needs the user's approval. "
                "Summarize the changes and ask the user to approve before pushing or opening a PR."
            )
    try:
        result = subprocess.run(
            argv,
            shell=False,
            cwd=str(WORKSPACE),
            capture_output=True,
            text=True,
            timeout=SHELL_TIMEOUT,
            env=_shell_env(argv),
        )
    except subprocess.TimeoutExpired:
        return f"ERROR: command timed out after {SHELL_TIMEOUT}s (raise SHELL_TIMEOUT in .env)"
    except FileNotFoundError as exc:
        return f"ERROR: command not found: {exc.filename or argv[0]}"
    except Exception as exc:
        return f"ERROR: {exc}"
    output = (result.stdout or "") + (result.stderr or "")
    return _truncate(f"exit={result.returncode}\n{output}".strip())


def _host_is_internal(host: str) -> bool:
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return True
    for info in infos:
        try:
            ip = ipaddress.ip_address(info[4][0])
        except ValueError:
            return True
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_reserved
            or ip.is_multicast
            or ip.is_unspecified
        ):
            return True
    return False


def http_get(url: str, token: str = "") -> str:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return "ERROR: only http(s) URLs are allowed"
    if not ALLOW_PRIVATE_HTTP and _host_is_internal(parsed.hostname):
        return "ERROR: blocked internal/loopback address (set ALLOW_PRIVATE_HTTP=true to allow)"
    headers = {"User-Agent": "mybot/1.0"}
    if token:
        value = load_tokens(TOKENS_PATH).get(token.strip().lower())
        if not value:
            return f"ERROR: no saved token named '{token}'. Use save_token first."
        headers["Authorization"] = f"Bearer {value}"
    token_host = parsed.hostname
    try:
        for _ in range(4):
            resp = requests.get(url, timeout=30, headers=headers, allow_redirects=False)
            if resp.status_code not in {301, 302, 303, 307, 308}:
                return _truncate(f"status={resp.status_code}\n{resp.text}")
            location = resp.headers.get("Location")
            if not location:
                break
            url = urljoin(url, location)
            parsed = urlparse(url)
            if parsed.scheme not in {"http", "https"} or not parsed.hostname:
                return "ERROR: redirect to a non-http(s) URL blocked"
            if not ALLOW_PRIVATE_HTTP and _host_is_internal(parsed.hostname):
                return "ERROR: blocked redirect to an internal/loopback address"
            if parsed.hostname != token_host:
                headers.pop("Authorization", None)  # never send a token to another host
    except Exception as exc:
        return f"ERROR: {exc}"
    return "ERROR: too many redirects"


def save_token(name: str, token: str) -> str:
    name = (name or "").strip().lower()
    token = (token or "").strip()
    if not re.fullmatch(r"[a-z0-9_-]{1,32}", name):
        return "ERROR: token name must be 1-32 chars of a-z, 0-9, _ or -"
    if len(token) < 8 or len(token) > 4096 or any(c.isspace() for c in token):
        return "ERROR: that value does not look like a token"
    if REQUIRE_APPROVAL and not _ask_approval(f"save personal token '{name}'"):
        return "DENIED: the user did not approve saving that token."
    data = load_tokens(TOKENS_PATH)
    data[name] = token
    state.write_json(TOKENS_PATH, data, private=True)
    return f"Saved token '{name}'. Use it by name; you never need the value again."


def list_tokens() -> str:
    names = sorted(load_tokens(TOKENS_PATH))
    return "saved tokens: " + ", ".join(names) if names else "no saved tokens"


def _github_url_ok(url: str) -> bool:
    parsed = urlparse(url)
    return parsed.scheme == "https" and parsed.hostname == "api.github.com"


def github_request(method: str, path: str, body=None) -> str:
    token = GITHUB_TOKEN or load_tokens(TOKENS_PATH).get("github", "")
    if not token:
        return (
            "ERROR: no GitHub token. Ask the user to paste one and call "
            "save_token('github', <token>)."
        )
    method = method.upper()
    if method not in {"GET", "POST", "PATCH", "PUT", "DELETE"}:
        return f"ERROR: unsupported method: {method}"
    if REQUIRE_APPROVAL and method != "GET" and not _ask_approval(f"GitHub {method} {path}"):
        return (
            "DENIED: this GitHub write action needs the user's approval. "
            "Explain what it would do and ask the user to approve."
        )
    if path.startswith("http"):
        if not _github_url_ok(path):
            return "ERROR: github_request may only call https://api.github.com"
        url = path
    else:
        url = GITHUB_API + (path if path.startswith("/") else "/" + path)
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "mybot/1.0",
    }
    try:
        resp = requests.request(method, url, headers=headers, json=body, timeout=30)
    except Exception as exc:
        return f"ERROR: {exc}"
    return _truncate(f"status={resp.status_code}\n{resp.text}")


def launch_app(target: str) -> str:
    if os.name == "nt":
        try:
            os.startfile(target)  # noqa: S606 - Windows shell open
        except Exception as exc:
            return f"ERROR: {exc}"
        return f"Launched: {target}"
    for opener in (["xdg-open", target], ["open", target]):
        try:
            subprocess.Popen(opener)
            return f"Launched: {target}"
        except FileNotFoundError:
            continue
        except Exception as exc:
            return f"ERROR: {exc}"
    return "ERROR: no file opener found (install xdg-utils)."


def _pyautogui():
    try:
        import pyautogui
    except ImportError:
        return None
    return pyautogui


_last_scale = 1.0


def take_screenshot(max_width: int = 1280) -> str:
    pg = _pyautogui()
    if pg is None:
        return "ERROR: gui tools need pyautogui (pip install pyautogui)"
    global _last_scale
    try:
        shot = pg.screenshot()
    except Exception as exc:
        return f"ERROR: {exc}"
    width, height = shot.size
    if width > max_width:
        _last_scale = width / max_width
        shot = shot.resize((max_width, int(height / _last_scale)))
    else:
        _last_scale = 1.0
    buffer = io.BytesIO()
    shot.save(buffer, format="PNG")
    encoded = base64.b64encode(buffer.getvalue()).decode()
    try:
        _safe_path(".mybot_shot.png").write_bytes(buffer.getvalue())
    except Exception:
        pass
    return json.dumps(
        {
            "type": "image",
            "data_url": "data:image/png;base64," + encoded,
            "width": shot.size[0],
            "height": shot.size[1],
            "scale": _last_scale,
        }
    )


def gui_click(x: int, y: int) -> str:
    pg = _pyautogui()
    if pg is None:
        return "ERROR: gui tools need pyautogui (pip install pyautogui)"
    pg.click(int(float(x) * _last_scale), int(float(y) * _last_scale))
    return f"Clicked at {x},{y}"


def gui_type(text: str) -> str:
    pg = _pyautogui()
    if pg is None:
        return "ERROR: gui tools need pyautogui (pip install pyautogui)"
    pg.write(text, interval=0.02)
    return f"Typed {len(text)} chars"


def gui_hotkey(keys: list) -> str:
    pg = _pyautogui()
    if pg is None:
        return "ERROR: gui tools need pyautogui (pip install pyautogui)"
    pg.hotkey(*keys)
    return f"Pressed {'+'.join(keys)}"


def gui_screenshot(path: str = "screenshot.png") -> str:
    pg = _pyautogui()
    if pg is None:
        return "ERROR: gui tools need pyautogui (pip install pyautogui)"
    target = _safe_path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    pg.screenshot(str(target))
    return f"Saved screenshot to {path}"


def _browser_gate(action: str, info: dict, label: str = "") -> bool:
    host = browser.domain(info["url"])
    if browser.is_payment(info["url"], label):
        return _hard_approval(f'PAYMENT: {action} "{label}" on {host}')
    if not REQUIRE_APPROVAL:
        return True
    return _ask_approval(f"browser on {host}")


def _browser_denied(action: str, info: dict, label: str = "") -> str:
    host = browser.domain(info["url"])
    if browser.is_payment(info["url"], label):
        return f"DENIED: payments always need the user's approval ({action} {label!r} on {host})."
    return (
        f"DENIED: browser {action} on {host} needs the user's approval. "
        "Explain what it would do and ask the user to approve."
    )


def browser_open(url: str) -> str:
    try:
        return browser.open_page(url)
    except Exception as exc:  # noqa: BLE001
        return f"ERROR: {exc}"


def browser_click(index: int) -> str:
    info = browser.inspect()
    element = next((e for e in info["elements"] if e["i"] == int(index)), None)
    if element is None:
        return f"ERROR: no element [{index}] on this page. Call browser_open again."
    if not _browser_gate("click", info, element["label"]):
        return _browser_denied("click", info, element["label"])
    return browser.click(int(index))


def browser_fill(index: int, text: str) -> str:
    info = browser.inspect()
    element = next((e for e in info["elements"] if e["i"] == int(index)), None)
    if element is None:
        return f"ERROR: no element [{index}] on this page. Call browser_open again."
    if not _browser_gate("fill", info, element["label"]):
        return _browser_denied("fill", info, element["label"])
    return browser.fill(int(index), text)


def browser_press(key: str) -> str:
    info = browser.inspect()
    if not _browser_gate("press", info, key):
        return _browser_denied("press", info, key)
    return browser.press(key)


def browser_text() -> str:
    return browser.snapshot()


def browser_screenshot(path: str = "browser-shot.png") -> str:
    target = _safe_path(path)
    return browser.screenshot(str(target))


def browser_close() -> str:
    return browser.close()



def send_email(to: str, subject: str, body: str) -> str:
    import smtplib
    import ssl
    from email.message import EmailMessage

    to = (to or "").strip()
    if "@" not in to:
        return "ERROR: 'to' must be an email address."
    password = SMTP_PASSWORD or load_tokens(TOKENS_PATH).get("smtp", "")
    if not (SMTP_HOST and SMTP_FROM and password):
        return (
            "ERROR: email is not set up. Add SMTP_HOST, SMTP_USER and SMTP_PASSWORD "
            "(optionally SMTP_PORT=465 and SMTP_FROM) to .env, or save_token('smtp', ...)."
        )
    message = EmailMessage()
    message["From"] = SMTP_FROM
    message["To"] = to
    message["Subject"] = subject or "(no subject)"
    message.set_content(body or "")
    try:
        if SMTP_PORT == 465:
            server = smtplib.SMTP_SSL(
                SMTP_HOST, SMTP_PORT, timeout=30, context=ssl.create_default_context()
            )
        else:
            server = smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=30)
            server.starttls(context=ssl.create_default_context())
        with server:
            if SMTP_USER:
                server.login(SMTP_USER, password)
            server.send_message(
                message,
                from_addr=SMTP_FROM,
                to_addrs=[addr.strip() for addr in to.split(",") if addr.strip()],
            )
    except Exception as exc:
        return f"ERROR: could not send email: {exc}"
    return f"Email sent to {to}."


def schedule_job(prompt: str, when: str = "", every_minutes: int = 0) -> str:
    prompt = (prompt or "").strip()
    if not prompt:
        return "ERROR: prompt is required."
    every = max(0, int(every_minutes or 0)) * 60
    due = jobs.parse_when(when) if when else (time.time() + every if every else None)
    if due is None:
        return "ERROR: give a time like '12:00', '2026-12-12 12:00' or '+30m'."
    if REQUIRE_APPROVAL and not _ask_approval(f"schedule background job: {prompt[:80]}"):
        return "DENIED: scheduling a background job needs the user's approval."
    job = jobs.add_job(prompt, due, every)
    repeat = f", repeating every {every // 60} min" if every else ""
    return (
        f"Scheduled {job['id']} for "
        f"{time.strftime('%Y-%m-%d %H:%M', time.localtime(due))}{repeat}. "
        "The daemon runs it even when the chat window is closed."
    )


def list_jobs() -> str:
    rows = jobs.load_jobs()
    if not rows:
        return "No background jobs."
    lines = []
    for job in rows:
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(float(job.get("next") or 0)))
        repeat = f", every {int(job.get('every') or 0) // 60} min" if job.get("every") else ""
        lines.append(f"{job.get('id')}  {when}{repeat}  {job.get('prompt')}")
    return "\n".join(lines)


def cancel_job(job_id: str) -> str:
    if not jobs.cancel_job(job_id):
        return f"ERROR: no job {job_id}."
    return f"Cancelled {job_id}."


def schedule_task(name: str, command: str, schedule: str = "DAILY", time: str = "09:00") -> str:
    schedule = schedule.upper()
    allowed = {"MINUTE", "HOURLY", "DAILY", "WEEKLY", "ONCE", "ONLOGON", "ONSTART"}
    if schedule not in allowed:
        return f"ERROR: schedule must be one of {sorted(allowed)}"
    if REQUIRE_APPROVAL and not _ask_approval(f"create scheduled task: {name} -> {command}"):
        return "DENIED: creating a scheduled task needs the user's approval."
    cmd = ["schtasks", "/Create", "/TN", name, "/TR", command, "/SC", schedule, "/F"]
    if schedule in {"DAILY", "WEEKLY", "ONCE", "MINUTE", "HOURLY"} and time:
        cmd += ["/ST", time]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    except Exception as exc:
        return f"ERROR: {exc}"
    output = (result.stdout or "") + (result.stderr or "")
    return _truncate(f"exit={result.returncode}\n{output}".strip())


def list_tasks(filter_text: str = "") -> str:
    try:
        result = subprocess.run(
            ["schtasks", "/Query", "/FO", "TABLE"], capture_output=True, text=True, timeout=60
        )
    except Exception as exc:
        return f"ERROR: {exc}"
    output = (result.stdout or "") + (result.stderr or "")
    if filter_text:
        lines = [line for line in output.splitlines() if filter_text.lower() in line.lower()]
        output = "\n".join(lines)
    return _truncate(output)


def delete_task(name: str) -> str:
    if REQUIRE_APPROVAL and not _ask_approval(f"delete scheduled task: {name}"):
        return "DENIED: deleting a scheduled task needs the user's approval."
    try:
        result = subprocess.run(
            ["schtasks", "/Delete", "/TN", name, "/F"], capture_output=True, text=True, timeout=60
        )
    except Exception as exc:
        return f"ERROR: {exc}"
    output = (result.stdout or "") + (result.stderr or "")
    return _truncate(f"exit={result.returncode}\n{output}".strip())


_todos: list = []


def get_todos() -> list:
    return list(_todos)


def _render_todos() -> str:
    if not _todos:
        return "(no todos)"
    marks = {"completed": "[x]", "in_progress": "[~]", "pending": "[ ]"}
    return "\n".join(f"{marks.get(item['status'], '[ ]')} {item['content']}" for item in _todos)


def todo_write(todos: list = None) -> str:
    global _todos
    if todos is None:
        return _render_todos()
    normalized = []
    for item in todos:
        if not isinstance(item, dict):
            continue
        content = str(item.get("content", "")).strip()
        status = item.get("status", "pending")
        if status not in {"pending", "in_progress", "completed"}:
            status = "pending"
        if content:
            normalized.append({"content": content, "status": status})
    _todos = normalized
    return _render_todos()


def remember(text: str) -> str:
    from memory import add_note

    return add_note(text)


def add_trigger(kind: str, target: str = "", command: str = "", seconds: int = 0) -> str:
    from triggers import add_trigger as _add

    kind = (kind or "").strip().lower()
    if kind not in {"watch", "interval"}:
        return "ERROR: kind must be 'watch' or 'interval'"
    if not command:
        return "ERROR: command is required"
    if kind == "watch" and not target:
        return "ERROR: watch requires a target path"
    if kind == "interval" and int(seconds or 0) <= 0:
        return "ERROR: interval requires seconds > 0"
    where = target if kind == "watch" else f"every {seconds}s"
    if REQUIRE_APPROVAL and not _ask_approval(f"add background trigger: {kind} ({where}) -> {command}"):
        return "DENIED: adding a background trigger needs the user's approval."
    trigger = _add(kind, target, command, seconds)
    return f"Added trigger {trigger['id']}: {kind} ({where}) -> {command}"


def list_triggers() -> str:
    from triggers import load_triggers

    triggers = load_triggers()
    if not triggers:
        return "(no triggers)"
    lines = []
    for t in triggers:
        where = t.get("target") if t.get("kind") == "watch" else f"{t.get('seconds')}s"
        lines.append(f"{t['id']} [{t['kind']}] {where} -> {t.get('command', '')}")
    return "\n".join(lines)


def remove_trigger(trigger_id: str) -> str:
    from triggers import remove_trigger as _remove

    return f"Removed {_remove(trigger_id)} trigger(s)."


def recall(query: str = "") -> str:
    from memory import format_notes, search_notes

    notes = search_notes(query)
    if not notes:
        return "No matching memories." if query else format_notes()
    return "\n".join(f"- {note.get('text', '')}" for note in notes[-50:])


def task(description: str, prompt: str = "") -> str:
    from agent import Agent
    from config import SUBAGENT_PROMPT

    try:
        sub = Agent(system_prompt=SUBAGENT_PROMPT, subagent=True, history_limit=12)
    except Exception as exc:
        return f"ERROR: subagent unavailable: {exc}"
    try:
        return _truncate(sub.respond(prompt or description))
    except Exception as exc:
        return f"ERROR: subagent failed: {exc}"


TOOL_SPECS = [
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read a UTF-8 text file from the workspace.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string", "description": "Relative file path"}},
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Create or overwrite a file in the workspace.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Relative file path"},
                    "content": {"type": "string", "description": "File contents"},
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_dir",
            "description": "List files and folders inside a workspace directory.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string", "description": "Relative directory path"}},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_shell",
            "description": "Run a shell command in the workspace and return its output.",
            "parameters": {
                "type": "object",
                "properties": {"command": {"type": "string", "description": "Command to run"}},
                "required": ["command"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_shell_argv",
            "description": (
                "Preferred over run_shell: run a command without a shell. Pass each argument "
                "separately (e.g. [\"git\", \"status\"]); no pipes, globbing, redirection or "
                "variable expansion happen."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "argv": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Program followed by its arguments",
                    }
                },
                "required": ["argv"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "http_get",
            "description": (
                "Fetch the contents of a URL via HTTP GET. Pass token=<saved name> to send "
                "a saved personal token as a Bearer Authorization header."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "URL to fetch"},
                    "token": {
                        "type": "string",
                        "description": "optional saved token name, e.g. github",
                    },
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "github_request",
            "description": (
                "Call the GitHub REST API with the configured token. Use for reading issues "
                "and creating PRs or comments. Example path: /repos/OWNER/REPO/issues/5"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "method": {
                        "type": "string",
                        "enum": ["GET", "POST", "PATCH", "PUT", "DELETE"],
                        "description": "HTTP method",
                    },
                    "path": {
                        "type": "string",
                        "description": "API path like /repos/OWNER/REPO/issues/5 or a full URL",
                    },
                    "body": {
                        "type": "object",
                        "description": "Optional JSON body for POST/PATCH/PUT",
                    },
                },
                "required": ["method", "path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "launch_app",
            "description": "Open a program, file, folder, or URL with its default application.",
            "parameters": {
                "type": "object",
                "properties": {
                    "target": {"type": "string", "description": "Path, executable, or URL to open"}
                },
                "required": ["target"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "gui_click",
            "description": "Move the mouse and click at screen coordinates.",
            "parameters": {
                "type": "object",
                "properties": {"x": {"type": "integer"}, "y": {"type": "integer"}},
                "required": ["x", "y"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "gui_type",
            "description": "Type text at the current focus using the keyboard.",
            "parameters": {
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "gui_hotkey",
            "description": "Press a key combination, e.g. ['ctrl', 's'].",
            "parameters": {
                "type": "object",
                "properties": {
                    "keys": {"type": "array", "items": {"type": "string"}}
                },
                "required": ["keys"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "gui_screenshot",
            "description": "Capture the screen and save it into the workspace.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string", "description": "Output path"}},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "take_screenshot",
            "description": (
                "Look at the screen: captures it and attaches the image so you can see it. "
                "Use before clicking to find coordinates, and again to verify. Coordinates you "
                "read are in the returned image; gui_click maps them to the real screen."
            ),
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "schedule_task",
            "description": "Create a Windows scheduled task.",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "command": {"type": "string", "description": "Program/command to run"},
                    "schedule": {
                        "type": "string",
                        "enum": ["MINUTE", "HOURLY", "DAILY", "WEEKLY", "ONCE", "ONLOGON", "ONSTART"],
                    },
                    "time": {"type": "string", "description": "Start time HH:MM, e.g. 09:00"},
                },
                "required": ["name", "command"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_tasks",
            "description": "List Windows scheduled tasks, optionally filtered by text.",
            "parameters": {
                "type": "object",
                "properties": {"filter_text": {"type": "string"}},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "delete_task",
            "description": "Delete a Windows scheduled task by name.",
            "parameters": {
                "type": "object",
                "properties": {"name": {"type": "string"}},
                "required": ["name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "todo_write",
            "description": (
                "Create or update the task plan. Pass the complete list every call, each item "
                "with content and status (pending, in_progress, completed)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "todos": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "content": {"type": "string"},
                                "status": {
                                    "type": "string",
                                    "enum": ["pending", "in_progress", "completed"],
                                },
                            },
                            "required": ["content", "status"],
                        },
                    }
                },
                "required": ["todos"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "remember",
            "description": (
                "Save a durable fact about the user or project to long-term memory. "
                "The most recent memories are automatically included in your context."
            ),
            "parameters": {
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "recall",
            "description": "Look up saved memories, optionally filtered by a query.",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "add_trigger",
            "description": (
                "Create a background trigger: kind 'interval' runs the command every "
                "`seconds`; kind 'watch' runs it whenever `target` (a file/folder) changes."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string", "enum": ["watch", "interval"]},
                    "target": {"type": "string", "description": "Path to watch"},
                    "command": {"type": "string", "description": "Shell command to run"},
                    "seconds": {"type": "integer", "description": "Interval seconds"},
                },
                "required": ["kind", "command"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_triggers",
            "description": "List the configured background triggers.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "remove_trigger",
            "description": "Remove a background trigger by id.",
            "parameters": {
                "type": "object",
                "properties": {"trigger_id": {"type": "string"}},
                "required": ["trigger_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "task",
            "description": (
                "Launch a subagent with a fresh, isolated context to handle a self-contained "
                "subtask (e.g. exploring a codebase or gathering information). Give it a "
                "detailed task description; it returns one concise summary. Use it to save "
                "context on work that can be delegated."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "description": {"type": "string", "description": "Short task name"},
                    "prompt": {
                        "type": "string",
                        "description": "Detailed instructions for the subagent",
                    },
                },
                "required": ["description"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "browser_open",
            "description": (
                "Open a URL in the real browser and list its interactive elements with "
                "numbers. Use this first; then click or fill by number. Logins persist "
                "between runs, so the user may need to sign in once."
            ),
            "parameters": {
                "type": "object",
                "properties": {"url": {"type": "string"}},
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "browser_click",
            "description": (
                "Click element [index] from the last browser page listing. Returns the "
                "updated page. The first write on a site asks the user's approval."
            ),
            "parameters": {
                "type": "object",
                "properties": {"index": {"type": "integer"}},
                "required": ["index"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "browser_fill",
            "description": (
                "Type text into element [index] from the last browser page listing, "
                "then return the updated page."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "index": {"type": "integer"},
                    "text": {"type": "string"},
                },
                "required": ["index", "text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "browser_press",
            "description": "Press a key such as Enter, Escape or Tab in the browser.",
            "parameters": {
                "type": "object",
                "properties": {"key": {"type": "string"}},
                "required": ["key"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "browser_text",
            "description": "Re-read the current browser page: URL, numbered elements and visible text.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "browser_screenshot",
            "description": "Save a PNG screenshot of the current browser page into the workspace.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "browser_close",
            "description": "Close the browser window when you are done.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "save_token",
            "description": (
                "Save a personal API token the user pasted, under a short name, so later "
                "calls can use it without the user pasting it again."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "short name, e.g. github"},
                    "token": {"type": "string"},
                },
                "required": ["name", "token"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "send_email",
            "description": (
                "Send an email through the user's SMTP account. Use for reminders, reports "
                "and anything the user asks you to email."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "to": {"type": "string", "description": "recipient address, comma-separated for several"},
                    "subject": {"type": "string"},
                    "body": {"type": "string"},
                },
                "required": ["to", "body"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "schedule_job",
            "description": (
                "Schedule a task for you to do later in the background, even when the chat "
                "window is closed. The daemon runs it as a full agent turn. Examples: email "
                "someone at 12:00, apply to jobs every 30 minutes."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "prompt": {"type": "string", "description": "what to do when it runs"},
                    "when": {
                        "type": "string",
                        "description": "local time: '12:00', '2026-12-12 12:00' or '+30m'",
                    },
                    "every_minutes": {
                        "type": "integer",
                        "description": "repeat every N minutes (0 = run once)",
                    },
                },
                "required": ["prompt"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_jobs",
            "description": "List scheduled background jobs with their next run time.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "cancel_job",
            "description": "Cancel a scheduled background job by id.",
            "parameters": {
                "type": "object",
                "properties": {"job_id": {"type": "string"}},
                "required": ["job_id"],
            },
        },
    },
]

_DISPATCH = {
    "read_file": read_file,
    "write_file": write_file,
    "list_dir": list_dir,
    "run_shell": run_shell,
    "run_shell_argv": run_shell_argv,
    "http_get": http_get,
    "github_request": github_request,
    "save_token": save_token,
    "list_tokens": list_tokens,
    "send_email": send_email,
    "schedule_job": schedule_job,
    "list_jobs": list_jobs,
    "cancel_job": cancel_job,
    "launch_app": launch_app,
    "gui_click": gui_click,
    "gui_type": gui_type,
    "gui_hotkey": gui_hotkey,
    "gui_screenshot": gui_screenshot,
    "take_screenshot": take_screenshot,
    "schedule_task": schedule_task,
    "list_tasks": list_tasks,
    "delete_task": delete_task,
    "todo_write": todo_write,
    "remember": remember,
    "recall": recall,
    "task": task,
    "add_trigger": add_trigger,
    "list_triggers": list_triggers,
    "remove_trigger": remove_trigger,
    "browser_open": browser_open,
    "browser_click": browser_click,
    "browser_fill": browser_fill,
    "browser_press": browser_press,
    "browser_text": browser_text,
    "browser_screenshot": browser_screenshot,
    "browser_close": browser_close,
}


def all_tool_specs() -> list:
    from plugin_loader import tool_specs

    return TOOL_SPECS + tool_specs()


def execute_tool(name: str, arguments: str) -> str:
    fn = _DISPATCH.get(name)
    if fn is None:
        from plugin_loader import get_tool

        fn = get_tool(name)
    if fn is None:
        return f"ERROR: unknown tool: {name}"
    try:
        args = json.loads(arguments) if arguments else {}
    except json.JSONDecodeError as exc:
        return f"ERROR: invalid arguments for {name}: {exc}"
    try:
        result = fn(**args)
        if name == "take_screenshot" or not isinstance(result, str):
            return result
        return _truncate(result)
    except TypeError as exc:
        return f"ERROR: bad arguments for {name}: {exc}"
    except Exception as exc:
        return f"ERROR: {name} failed: {exc}"
