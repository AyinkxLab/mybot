import base64
import difflib
import json
import mimetypes
import random
import re
import shlex
import subprocess
import threading
import time
from pathlib import Path

from rich.console import Group
from rich.syntax import Syntax
from rich.text import Text
from textual import work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.message import Message
from textual.screen import ModalScreen
from textual.theme import Theme
from textual.widgets import Button, Input, Markdown, OptionList, Select, Static, TextArea
from textual.widgets.option_list import Option

from agent import Agent
from auth import (
    PROVIDERS,
    is_configured,
    list_models,
    load_auth,
    model_label,
    provider_label,
    save_auth,
)
from config import (
    AUTO_COMPACT_TOKENS,
    LLM_MODEL_FAST,
    MAX_SESSION_COST,
    MAX_SESSIONS,
    PRICING,
    REQUIRE_APPROVAL,
    SYSTEM_PROMPT,
    WORKSPACE,
    price_for,
)
from memory import load_history, load_sessions, save_history, save_sessions
from tools import (
    TOOL_SPECS,
    allow_for_session,
    begin_snapshot,
    clear_session_approvals,
    discard_snapshot,
    end_snapshot,
    get_todos,
    list_triggers,
    read_file,
    read_snapshot_files,
    restore_snapshot,
    run_shell,
    set_approval_handler,
    snapshot_text,
    todo_write,
)
import plugin_manager as plugin_mgr
from plugin_loader import (
    commands as plugin_commands,
    emit as emit_plugin_event,
    load_errors as plugin_load_errors,
    load_plugins,
    loaded as plugins_loaded,
    reload as reload_plugins,
    run_command as run_plugin_command,
)
from triggers import evaluate as evaluate_triggers, load_triggers


def _short(text: str, limit: int = 120) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _reasoning_summary(text: str):
    content = text.strip()
    match = re.match(r"^\*\*([^*\n]+)\*\*(?:\r?\n\r?\n|$)", content)
    if not match:
        return None, content
    return match.group(1).strip(), content[match.end():].strip()


CONTEXT_WINDOWS = {
    "deepseek-flash": 1_000_000,
    "deepseek-v4-pro": 1_000_000,
}
DEFAULT_CONTEXT = 128_000

WORK_FRAMES = ["▱▱▱▱", "▰▱▱▱", "▰▰▱▱", "▰▰▰▱", "▰▰▰▰", "▰▰▰▱", "▰▰▱▱", "▰▱▱▱"]

MODES = {
    "build": "",
    "plan": (
        "\n\nMODE: plan. Investigate and produce a plan with todo_write, but do NOT modify "
        "files, run mutating shell commands, push, or create scheduled tasks. Wait for the "
        "user to switch to build mode before making any changes."
    ),
}

COMMANDS = [
    ("connect a provider", "connect"),
    ("switch model", "models"),
    ("change theme", "theme"),
    ("change agent mode", "mode"),
    ("toggle thinking blocks", "thinking"),
    ("toggle tool details", "details"),
    ("compact session", "compact"),
    ("export conversation", "export"),
    ("switch session", "sessions"),
    ("system status", "status"),
    ("show the tour", "tour"),
    ("undo last turn", "undo"),
    ("redo last turn", "redo"),
    ("new session", "new"),
    ("clear history", "reset"),
    ("help", "help"),
    ("copy last reply", "copy"),
    ("rename session", "rename"),
    ("delete session", "delete"),
    ("pin session", "pin"),
    ("stash prompt", "stash"),
    ("restore stashed prompt", "stash_pop"),
    ("toggle timestamps", "timestamps"),
    ("toggle sidebar", "sidebar"),
    ("view diff of last turn", "diff"),
    ("show keybindings", "which_key"),
    ("quit", "quit"),
]

COMMAND_LIST = [
    ("/connect", "set provider, key and model"),
    ("/models", "switch the model"),
    ("/theme", "change theme"),
    ("/mode", "switch agent mode (build / plan)"),
    ("/thinking", "expand/collapse reasoning"),
    ("/details", "expand/collapse tool output"),
    ("/compact", "summarize the session"),
    ("/export", "save the conversation as Markdown"),
    ("/sessions", "switch between sessions"),
    ("/status", "show system status"),
    ("/triggers", "manage background triggers"),
    ("/voice", "record and transcribe (optional)"),
    ("/install", "install a plugin (name, path, or URL)"),
    ("/plugins", "list installed + available plugins"),
    ("/access", "toggle always-allow (skip approval prompts)"),
    ("/enable", "enable a disabled plugin"),
    ("/disable", "disable a plugin"),
    ("/tour", "what mybot can do"),
    ("/new", "start a new session"),
    ("/reset", "clear conversation history"),
    ("/undo", "remove the last turn"),
    ("/redo", "restore an undone turn"),
    ("/help", "show help"),
    ("/exit", "quit"),
]

HELP = """[b]commands[/]
  /connect     set provider, key and model
  /models      switch the model
  /theme       change theme (alias /themes)
  /mode        switch agent mode (build / plan)
  /thinking    expand/collapse reasoning blocks
  /details     expand/collapse tool output
  /compact     summarize the session (alias /summarize)
  /export      write the conversation to a Markdown file
  /sessions    switch between sessions (aliases /resume /continue)
  /status      show system status
  /triggers    list background triggers
  /voice       record + transcribe (needs optional deps)
  /undo        remove the last turn (alias ctrl+x u)
  /redo        restore an undone turn (alias ctrl+x r)
  /new         new session (alias /clear)
  /reset       clear conversation history
  /help        show this
  /install     install a plugin (name, path, or URL)
  /plugins     list installed + available plugins
  /access      toggle always-allow (skip approval prompts)
  /tour        show what mybot can do
  /exit        quit

[b]prefixes[/]
  !cmd         run a shell command
  @file        attach file contents to your message
  @image.png   attach an image (or drag a file in) for vision models

[b]keys[/]
  enter   send           ctrl+j  newline in the prompt
  up/down recall previous prompts      ctrl+l  clear the prompt
  ctrl+a/e line start/end  ctrl+u/k delete line  ctrl+w delete word  ctrl+z/y undo/redo
  tab     agent mode     ctrl+p  command palette    ctrl+o  toggle sidebar
  ctrl+x  leader (n l u r t m c x q)                 ctrl+t  theme
  ctrl+up/down, pgup/pgdn scroll    ctrl+home/end top/bottom
  f1      help           ctrl+n  new session        esc     cancel run
  ctrl+c / ctrl+q quit   (mouse wheel scrolls; select with the mouse to copy)

The model plans multi-step work with a todo list shown in the sidebar."""

KEYS_TEXT = """[b]keys (which-key)[/]
  enter send · ctrl+j newline · up/down history · ctrl+l clear
  tab / shift+tab    cycle agent (build/plan)
  ctrl+p             command palette (type to search)
  ctrl+x             leader: n new · l sessions · 1-9 quick-switch · u undo · r redo
                     y copy · m models · t theme · c compact · x export · p pin
                     b sidebar · s status · h help · q quit
  f2 / shift+f2      cycle model
  ctrl+o             toggle sidebar       ctrl+t  theme
  f1                 help                 esc     interrupt the run
  ctrl+d / ctrl+c    quit
  pgup/pgdn, ctrl+up/down, ctrl+home/end    scroll"""

TOUR = """## Welcome to mybot

Here's what it can do:

- **Talk** — any model: `/connect`, `/models` (DeepSeek, OpenAI, local Ollama…)
- **Remember** — stores facts and sessions survive restarts: `/sessions`
- **Undo** — `/undo` reverts the last turn *and the files it wrote*, `/redo` restores
- **Offline** — falls back to local Ollama when your provider is down
- **Budget** — `MAX_SESSION_COST` blocks spending past a cap
- **Automate** — background triggers on a schedule or when a file changes: `/triggers`
- **See** — attach an image (`@diagram.png`, or drag one in) for vision models
- **Hear** — `/voice` records and transcribes locally
- **Act** — drive your PC: screenshot → think → click/type
- **Explore** — type `/` for the command list, `ctrl+p` for the palette, `tab` for modes

Try: *"Summarize this project and suggest one improvement."*
Type `/help` for all commands anytime."""

BANNER = [
    "███╗   ███╗██╗   ██╗██████╗  ██████╗ ████████╗",
    "████╗ ████║╚██╗ ██╔╝██╔══██╗██╔═══██╗╚══██╔══╝",
    "██╔████╔██║ ╚████╔╝ ██████╔╝██║   ██║   ██║   ",
    "██║╚██╔╝██║  ╚██╔╝  ██╔══██╗██║   ██║   ██║   ",
    "██║ ╚═╝ ██║   ██║   ██████╔╝╚██████╔╝   ██║   ",
    "╚═╝     ╚═╝   ╚═╝   ╚═════╝  ╚═════╝    ╚═╝   ",
]
ACCENT = "#5c9cf5"
ACCENT_SOFT = "#5c9cf5"
TEXT_COLOR = "#eeeeee"
MUTED = "#808080"
VERSION = "mybot 0.1.0"
HOME_PLACEHOLDERS = [
    "Fix a TODO in the codebase",
    "What is the tech stack of this project?",
    "Fix broken tests",
]
NO_MODELS_TIP = "Run {highlight}/connect{/highlight} to add an AI provider and start coding"
TIPS = [
    "Run {highlight}/tour{/highlight} to see everything mybot can do",
    "Type {highlight}/{/highlight} to see available commands",
    "Type {highlight}@{/highlight} followed by a filename to attach files",
    "Start a message with {highlight}!{/highlight} to run shell commands (e.g., {highlight}!ls -la{/highlight})",
    "Use {highlight}/undo{/highlight} to revert the last turn",
    "Use {highlight}/redo{/highlight} to restore an undone turn",
    "Use {highlight}/models{/highlight} to switch between available AI models",
    "Use {highlight}/themes{/highlight} to switch themes",
    "Use {highlight}/new{/highlight} to start a fresh session",
    "Use {highlight}/sessions{/highlight} to list and continue sessions",
    "Run {highlight}/compact{/highlight} to summarize long sessions",
    "Use {highlight}/export{/highlight} to save the conversation as Markdown",
    "Run {highlight}/connect{/highlight} to add an AI provider",
    "Press {highlight}tab{/highlight} to switch between Build and Plan agents",
    "Set {highlight}REQUIRE_APPROVAL=true{/highlight} to gate risky commands",
    "Use {highlight}/thinking{/highlight} to expand or collapse reasoning",
    "Press {highlight}esc{/highlight} to stop the AI mid-response",
]


def _mix(a: str, b: str, t: float) -> str:
    av = [int(a[i : i + 2], 16) for i in (1, 3, 5)]
    bv = [int(b[i : i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(av, bv))


def _logo() -> Text:
    text = Text(justify="center")
    width = max(len(line) for line in BANNER)
    for line in BANNER:
        for i, ch in enumerate(line):
            style = f"bold {_mix(ACCENT_SOFT, TEXT_COLOR, i / max(1, width - 1))}"
            text.append(ch, style=style)
        text.append("\n")
    return text


IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}


def _image_data_url(path: str) -> str:
    target = Path(path)
    if not target.is_absolute():
        target = WORKSPACE / target
    data = target.read_bytes()
    mime = mimetypes.guess_type(str(target))[0] or "image/png"
    return f"data:{mime};base64," + base64.b64encode(data).decode()


def _placeholder_text() -> str:
    return f'Ask anything… "{random.choice(HOME_PLACEHOLDERS)}"'


def _parse_tip(tip: str):
    parts = []
    index = 0
    for match in re.finditer(r"\{highlight\}(.*?)\{/highlight\}", tip):
        if match.start() > index:
            parts.append((tip[index : match.start()], False))
        parts.append((match.group(1), True))
        index = match.end()
    if index < len(tip):
        parts.append((tip[index:], False))
    return parts


def _hint_text() -> Text:
    text = Text(justify="right")
    text.append("tab", style=TEXT_COLOR)
    text.append(" agents      ", style=MUTED)
    text.append("ctrl+p", style=TEXT_COLOR)
    text.append(" commands", style=MUTED)
    return text


def _tip_text(connected: bool = True) -> Text:
    tip = NO_MODELS_TIP if not connected else random.choice(TIPS)
    text = Text(justify="center")
    text.append("● Tip  ", style=WARNING_COLOR)
    for part, highlight in _parse_tip(tip):
        text.append(part, style=TEXT_COLOR if highlight else MUTED)
    return text


def _fmt_tokens(count: int) -> str:
    if count >= 1_000_000:
        return f"{count / 1_000_000:.1f}M"
    if count >= 1_000:
        return f"{count / 1_000:.1f}K"
    return str(count)


def _fmt_elapsed(seconds: float) -> str:
    total = int(seconds)
    if total < 60:
        return f"{seconds:.1f}s"
    minutes, secs = divmod(total, 60)
    if minutes < 60:
        return f"{minutes}m {secs}s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes}m"


def _context_bar(percent: float, width: int = 12) -> tuple:
    ratio = max(0.0, min(100.0, percent)) / 100
    filled = int(round(width * ratio))
    return "█" * filled, "░" * (width - filled)


def _path_text(path: str) -> Text:
    """opencode-style path: parent in muted, final segment in bright text."""
    text = Text()
    p = Path(path)
    name = p.name
    if not name:
        text.append(path, style=TEXT_COLOR)
        return text
    parent = str(p.parent)
    if not parent.endswith(("\\", "/")):
        parent += "\\"
    text.append(parent, style=MUTED)
    text.append(name, style=TEXT_COLOR)
    return text


class PromptArea(TextArea):
    class Submitted(Message):
        def __init__(self, area: "PromptArea", value: str) -> None:
            super().__init__()
            self.area = area
            self.value = value

    def __init__(self, placeholder: str = "", id: str | None = None) -> None:
        super().__init__(
            theme="css",
            soft_wrap=True,
            compact=True,
            placeholder=placeholder,
            show_line_numbers=False,
            highlight_cursor_line=False,
            id=id,
        )

    async def _on_key(self, event) -> None:
        if getattr(self.app, "_cmdmenu_visible", False) and self.id == getattr(
            self.app, "_cmdmenu_input_id", None
        ):
            if self.app._cmdmenu_handle(event.key):
                event.prevent_default()
                event.stop()
                return
        if event.key in ("up", "down") and "\n" not in self.text:
            if self.app._history_move(self, event.key):
                event.prevent_default()
                event.stop()
                return
        if event.key == "enter":
            event.prevent_default()
            event.stop()
            self.post_message(self.Submitted(self, self.text))
            return
        if event.key in ("ctrl+j", "shift+enter"):
            event.prevent_default()
            event.stop()
            self.insert("\n")
            return
        await super()._on_key(event)


class Session:
    def __init__(self, agent=None, title: str = "new session") -> None:
        self.agent = agent
        self.title = title
        self.records: list = []
        self.tokens_in = 0
        self.tokens_out = 0
        self.context_tokens = 0
        self.pinned = False


class MessageView(Vertical):
    def __init__(self, role: str, text: str = "") -> None:
        super().__init__(classes=f"msg {role}")
        self._text = text
        self.role_name = role
        self._ready = False

    def compose(self) -> ComposeResult:
        yield Static(self.role_name, classes="role")
        yield Markdown(self._text, classes="body")

    def on_mount(self) -> None:
        self._ready = True
        self.query_one(Markdown).update(self._text or "")

    def set_text(self, text: str) -> None:
        self._text = text
        if self._ready:
            self.query_one(Markdown).update(text or "")

    def append(self, chunk: str) -> None:
        self._text += chunk
        if self._ready:
            self.query_one(Markdown).update(self._text)


def _tool_label(name: str, args: str):
    try:
        data = json.loads(args) if args else {}
    except (json.JSONDecodeError, TypeError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    if name == "run_shell":
        return "$", data.get("command", "")
    if name == "read_file":
        return "→", f'Read {data.get("path", "")}'
    if name == "write_file":
        return "←", f'Write {data.get("path", "")}'
    if name == "list_dir":
        return "✱", f'List {data.get("path", ".")}'
    if name == "http_get":
        return "%", f'WebFetch {data.get("url", "")}'
    if name == "github_request":
        return "✱", f'{data.get("method", "GET")} {data.get("path", "")}'
    if name == "launch_app":
        return "⚙", f'Launch {data.get("target", "")}'
    if name == "schedule_task":
        return "⚙", f'Schedule {data.get("name", "")}'
    if name == "todo_write":
        return "☑", "Update todos"
    return "⚙", f"{name} {_short(args, 60)}"


class ToolView(Static):
    def __init__(self, name: str, args: str, detailed: bool = False) -> None:
        super().__init__(classes="tool")
        self.tool_name = name
        self.tool_args = args
        self._icon, self._label = _tool_label(name, args)
        self._result = ""
        self._expanded = detailed
        self._refresh_content()

    def _failed(self) -> bool:
        return self._result.startswith("ERROR") or self._result.startswith("DENIED")

    def _lexer(self) -> str:
        if self.tool_name == "write_file":
            return "diff"
        try:
            data = json.loads(self.tool_args) if self.tool_args else {}
        except (json.JSONDecodeError, TypeError):
            data = {}
        path = ""
        if isinstance(data, dict):
            path = data.get("path") or data.get("filePath") or ""
        ext = Path(path).suffix.lstrip(".")
        return ext or "text"

    def _limit(self) -> int:
        if self._expanded:
            return 3000
        if self.tool_name in ("read_file", "write_file"):
            return 200
        if self.tool_name == "run_shell":
            return 20
        return 6

    def _refresh_content(self) -> None:
        failed = self._failed()
        header = Text()
        header.append(f"{self._icon} ", style=ERROR_COLOR if failed else MUTED_COLOR)
        header.append(self._label, style=ERROR_COLOR if failed else TEXT_COLOR)
        result = (self._result or "").strip()
        if not result:
            self.update(header)
            return
        lines = result.splitlines()
        limit = self._limit()
        shown = "\n".join(lines[:limit])
        if len(lines) > limit:
            shown += f"\n… {len(lines) - limit} more lines · click to expand"
        lexer = self._lexer()
        try:
            body = Syntax(
                shown,
                lexer,
                line_numbers=lexer not in ("text", "diff"),
                theme="monokai",
                word_wrap=False,
                background_color="default",
                padding=(0, 2),
            )
            self.update(Group(header, body))
        except Exception:
            fallback = header.copy()
            fallback.append("\n" + _short(shown, 3000))
            self.update(fallback)

    def set_result(self, result: str) -> None:
        self._result = result
        self._refresh_content()

    def set_detailed(self, detailed: bool) -> None:
        self._expanded = detailed
        self._refresh_content()

    def on_click(self) -> None:
        self._expanded = not self._expanded
        self._refresh_content()


WARNING_COLOR = "#f5a742"
MUTED_COLOR = "#808080"
ERROR_COLOR = "#e06c75"
SUCCESS_COLOR = "#7fd88f"


class ThinkingView(Static):
    FRAMES = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"

    def __init__(self, expanded: bool = False) -> None:
        super().__init__(classes="thinking")
        self._text = ""
        self._start = time.monotonic()
        self._elapsed = 0.0
        self._done = False
        self._expanded = expanded
        self._i = 0
        self._timer = None
        self._refresh_content()

    def on_mount(self) -> None:
        self._timer = self.set_interval(0.2, self._tick)

    def on_unmount(self) -> None:
        if self._timer is not None:
            self._timer.stop()

    def _tick(self) -> None:
        if not self._done:
            self._i += 1
            self._refresh_content()

    def _refresh_content(self) -> None:
        title, body = _reasoning_summary(self._text)
        text = Text()
        if not self._done:
            frame = self.FRAMES[self._i % len(self.FRAMES)]
            head = f"{frame} Thinking" + (f": {title}" if title else "")
        else:
            mark = "- " if self._expanded else "+ "
            head = (
                f"{mark}Thought"
                + (f": {title}" if title else "")
                + f" · {_fmt_elapsed(self._elapsed)}"
            )
        text.append(head + "\n", style=f"bold {WARNING_COLOR}")
        if self._expanded and body:
            text.append(body + "\n", style=MUTED_COLOR)
        self.update(text)

    def append(self, chunk: str) -> None:
        self._text += chunk
        self._refresh_content()

    def finish(self) -> float:
        self._elapsed = time.monotonic() - self._start
        self._done = True
        if self._timer is not None:
            self._timer.stop()
        self._refresh_content()
        return self._elapsed

    def replay(self, text: str, elapsed: float, expanded: bool = False) -> None:
        self._text = text
        self._elapsed = elapsed
        self._done = True
        self._expanded = expanded
        self._refresh_content()

    def set_expanded(self, expanded: bool) -> None:
        self._expanded = expanded
        self._refresh_content()

    def on_click(self) -> None:
        if self._done:
            self._expanded = not self._expanded
            self._refresh_content()


class Spinner(Static):
    FRAMES = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"

    def on_mount(self) -> None:
        self._i = 0
        self.set_interval(0.1, self._tick)

    def _tick(self) -> None:
        self._i = (self._i + 1) % len(self.FRAMES)
        self.update(f"[#6b7280]{self.FRAMES[self._i]} thinking…[/]")


class Sidebar(Vertical):
    def compose(self) -> ComposeResult:
        hint = Text()
        hint.append("/", style="bold " + TEXT_COLOR)
        hint.append("~   commands", style=MUTED)
        yield Static(hint, id="side-hint")
        yield Static("", id="side-title")
        yield Static("", id="side-context")
        yield Static("", id="side-tools")
        yield Static("", id="side-info")
        yield Static("", id="side-todo")
        yield Static("", id="side-version")

    def set_title(self, text: str) -> None:
        self.query_one("#side-title", Static).update(text or "new session")

    def set_version(self, text: str) -> None:
        name, _, version = text.partition(" ")
        line = Text()
        line.append("● ", style=SUCCESS_COLOR)
        line.append(name, style=f"bold {TEXT_COLOR}")
        if version:
            line.append(" " + version, style=MUTED)
        self.query_one("#side-version", Static).update(line)

    def set_context(self, tokens: int, percent: float, cost: float) -> None:
        filled, empty = _context_bar(percent, width=18)
        color = SUCCESS_COLOR if percent < 50 else (WARNING_COLOR if percent < 80 else ERROR_COLOR)
        text = Text()
        text.append("Context\n", style=f"bold {TEXT_COLOR}")
        text.append(filled, style=color)
        text.append(empty, style="#3c3c3c")
        text.append("\n")
        text.append(f"{tokens:,} tokens\n", style=MUTED)
        text.append(f"{percent:.0f}% used\n", style=MUTED)
        text.append(f"${cost:.2f} spent\n", style=MUTED)
        self.query_one("#side-context", Static).update(text)

    def set_tools(self, count: int) -> None:
        text = Text()
        text.append("Tools\n", style=f"bold {TEXT_COLOR}")
        text.append(f"{count} enabled\n", style="#9ca3af")
        self.query_one("#side-tools", Static).update(text)

    def set_info(self, sessions: int, triggers: int) -> None:
        text = Text()
        text.append("Workspace\n", style=f"bold {TEXT_COLOR}")
        text.append_text(_path_text(str(WORKSPACE)))
        text.append("\n")
        text.append(f"{sessions} sessions · {triggers} triggers\n", style="#9ca3af")
        self.query_one("#side-info", Static).update(text)

    def set_todos(self, todos: list) -> None:
        widget = self.query_one("#side-todo", Static)
        if not todos:
            widget.display = False
            return
        widget.display = True
        text = Text()
        text.append("todo\n", style=f"bold {TEXT_COLOR}")
        for item in todos:
            status = item["status"]
            if status == "completed":
                text.append("✔ ", style="green")
                text.append(item["content"] + "\n", style="dim strike")
            elif status == "in_progress":
                text.append("◐ ", style="yellow")
                text.append(item["content"] + "\n", style="bold white")
            else:
                text.append("○ ", style="grey50")
                text.append(item["content"] + "\n", style="grey70")
        widget.update(text)


class Chooser(ModalScreen):
    BINDINGS = [Binding("escape", "cancel", "cancel")]

    def __init__(self, title: str, options: list) -> None:
        super().__init__()
        self.title = title
        self.options = list(options)
        self._shown: list = []

    def compose(self) -> ComposeResult:
        with Vertical(id="palette"):
            with Horizontal(id="palette-head"):
                yield Static(self.title, id="palette-title")
                yield Static("esc", id="palette-esc")
            yield Input(placeholder="Search", id="palette-filter")
            yield OptionList(id="palette-list")

    def on_mount(self) -> None:
        self._refresh_list("")
        self.query_one("#palette-filter", Input).focus()

    def _refresh_list(self, query: str) -> None:
        option_list = self.query_one("#palette-list", OptionList)
        option_list.clear_options()
        needle = (query or "").strip().lower()
        self._shown = [
            (label, value)
            for label, value in self.options
            if not needle or needle in str(label).lower()
        ]
        for index, (label, _) in enumerate(self._shown):
            option_list.add_option(Option(str(label), id=str(index)))
        if self._shown:
            option_list.highlighted = 0

    def _move(self, step: int) -> None:
        option_list = self.query_one("#palette-list", OptionList)
        if not self._shown:
            return
        current = option_list.highlighted or 0
        option_list.highlighted = (current + step) % len(self._shown)

    def _pick(self) -> None:
        option_list = self.query_one("#palette-list", OptionList)
        index = option_list.highlighted
        if index is not None and 0 <= index < len(self._shown):
            self.dismiss(self._shown[index][1])

    def on_input_changed(self, event: Input.Changed) -> None:
        self._refresh_list(event.value)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self._pick()

    def on_key(self, event) -> None:
        if event.key in ("up", "down"):
            self._move(-1 if event.key == "up" else 1)
            event.stop()

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        event.stop()
        index = int(event.option.id)
        if 0 <= index < len(self._shown):
            self.dismiss(self._shown[index][1])

    def action_cancel(self) -> None:
        self.dismiss(None)


class PromptScreen(ModalScreen):
    BINDINGS = [Binding("escape", "cancel", "cancel")]

    def __init__(self, title: str, value: str = "", placeholder: str = "") -> None:
        super().__init__()
        self.title = title
        self.value = value
        self.placeholder = placeholder

    def compose(self) -> ComposeResult:
        with Vertical(id="palette"):
            with Horizontal(id="palette-head"):
                yield Static(self.title, id="palette-title")
                yield Static("esc", id="palette-esc")
            yield Input(value=self.value, placeholder=self.placeholder, id="prompt-input")

    def on_mount(self) -> None:
        self.query_one("#prompt-input", Input).focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self.dismiss(event.value.strip())

    def action_cancel(self) -> None:
        self.dismiss(None)


class DiffScreen(ModalScreen):
    BINDINGS = [Binding("escape", "cancel", "cancel"), Binding("q", "cancel", "cancel")]

    def __init__(self, title: str, files: list) -> None:
        super().__init__()
        self.title = title
        self.files = files

    def compose(self) -> ComposeResult:
        with Vertical(id="palette"):
            with Horizontal(id="palette-head"):
                yield Static(self.title, id="palette-title")
                yield Static("esc", id="palette-esc")
            with VerticalScroll(id="diff-body"):
                for path, diff in self.files:
                    yield Static(Text(path, style=f"bold {TEXT_COLOR}"), classes="diff-path")
                    try:
                        yield Static(
                            Syntax(
                                diff,
                                "diff",
                                theme="monokai",
                                word_wrap=False,
                                background_color="default",
                                padding=(0, 1),
                            )
                        )
                    except Exception:
                        yield Static(diff)

    def action_cancel(self) -> None:
        self.dismiss(None)


class ApprovalScreen(ModalScreen):
    BINDINGS = [Binding("escape", "deny", "deny")]

    def __init__(self, action: str) -> None:
        super().__init__()
        self.action = action

    def compose(self) -> ComposeResult:
        with Vertical(id="approval"):
            yield Static("approval needed", id="approval-title")
            with VerticalScroll(id="approval-body"):
                yield Static(Text(self.action))
            with Horizontal(id="approval-buttons"):
                yield Button("Deny", variant="error", id="deny")
                yield Button("Allow session", id="allow_session")
                yield Button("Allow", variant="success", id="allow")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id)

    def action_deny(self) -> None:
        self.dismiss(False)


class ConnectScreen(ModalScreen):
    BINDINGS = [Binding("escape", "cancel", "cancel")]

    def compose(self) -> ComposeResult:
        with Vertical(id="connect"):
            yield Static("connect provider", id="connect-title")
            yield Static("provider", classes="field-label")
            yield Select(
                [(provider_label(name), name) for name in PROVIDERS],
                value="deepseek",
                allow_blank=False,
                id="provider",
            )
            yield Static("API key", classes="field-label")
            yield Input(password=True, placeholder="sk-...", id="key")
            yield Static("base URL", classes="field-label")
            yield Input(value=PROVIDERS["deepseek"]["base_url"], id="base_url")
            yield Static("model", classes="field-label")
            with Horizontal(id="model-row"):
                yield Select(
                    [(model_label(m), m) for m in PROVIDERS["deepseek"]["models"]],
                    value=PROVIDERS["deepseek"]["models"][0],
                    allow_blank=False,
                    id="model",
                )
                yield Button("Fetch", id="fetch")
            with Horizontal(id="connect-buttons"):
                yield Button("Cancel", id="cancel")
                yield Button("Save", variant="success", id="save")

    def on_select_changed(self, event: Select.Changed) -> None:
        if event.select.id != "provider":
            return
        preset = PROVIDERS.get(event.value, {})
        self.query_one("#base_url", Input).value = preset.get("base_url", "")
        models = preset.get("models", [])
        select = self.query_one("#model", Select)
        select.set_options([(model_label(m), m) for m in models])
        if models:
            select.value = models[0]

    def on_button_pressed(self, event: Button.Pressed) -> None:
        button = event.button.id
        if button == "cancel":
            self.dismiss(False)
        elif button == "fetch":
            key = self.query_one("#key", Input).value.strip()
            url = self.query_one("#base_url", Input).value.strip()
            if not key or not url:
                return
            models = list_models(url, key)
            if models:
                select = self.query_one("#model", Select)
                select.set_options([(model_label(m), m) for m in models])
                select.value = models[0]
        elif button == "save":
            key = self.query_one("#key", Input).value.strip()
            provider = self.query_one("#provider", Select).value
            base_url = self.query_one("#base_url", Input).value.strip()
            model = self.query_one("#model", Select).value
            if not key or model == Select.BLANK:
                return
            save_auth(
                {"provider": provider, "base_url": base_url, "api_key": key, "model": model}
            )
            self.dismiss(True)

    def action_cancel(self) -> None:
        self.dismiss(False)


class MybotApp(App):
    CSS = """
    Screen { background: $background; color: $foreground; }
    #main { height: 1fr; }
    #chat { width: 1fr; padding: 1 1; }
    #sidebar { width: 42; background: $surface; padding: 1 2; border-right: solid $primary 15%; }
    Sidebar Static { height: auto; margin: 0 0 1 0; }
    #side-title { text-style: bold; color: $foreground; }
    #side-hint { height: 1; color: $text-muted; margin: 0 0 1 0; }
    #side-context, #side-tools, #side-info, #side-todo { border-top: solid $primary 20%; padding-top: 1; }
    #side-version { color: $text-muted; border-top: solid $primary 20%; padding-top: 1; dock: bottom; margin: 0; }
    .meta { color: $text-muted; padding: 0 0 0 3; height: auto; margin: 0 0 1 0; }
    #bottom { dock: bottom; height: auto; }
    #cmdmenu, #home-cmdmenu { height: auto; max-height: 9; border: none; background: $panel; padding: 0 1; }
    #statusbar { height: 2; background: $panel; padding: 0 1; border-top: solid $primary 20%; }
    #status-left { width: 1fr; }
    #status-right { width: auto; text-align: right; color: $text-muted; }
    .msg { margin: 0 0 1 0; padding: 0 0 0 1; height: auto; }
    .msg.you { border-left: thick $secondary; background: $surface; padding: 0 1; }
    .msg.mybot { border-left: none; padding: 0 0 0 1; }
    .role { height: 1; text-style: bold; color: #808080; }
    .msg.you .role { display: none; }
    .msg.mybot .role { color: #808080; }
    Markdown { color: #eeeeee; link-color: #fab283; link-style: underline; }
    MarkdownH1, MarkdownH2, MarkdownH3, MarkdownH4, MarkdownH5, MarkdownH6 { color: #9d7cd8; text-style: bold; }
    MarkdownBlockQuote { color: #e5c07b; }
    MarkdownBullet { color: #fab283; }
    MarkdownBlock > .em { color: #e5c07b; text-style: italic; }
    MarkdownBlock > .strong { color: #f5a742; text-style: bold; }
    MarkdownBlock > .code_inline { color: #7fd88f; background: #1e1e1e; }
    MarkdownFence { background: #141414; color: #eeeeee; }
    MarkdownTableContent > .markdown-table--header { color: #fab283; text-style: bold; }
    .tool { padding: 0 0 0 3; height: auto; }
    .thinking { margin: 0 0 1 0; padding: 0 0 0 3; height: auto; }
    #prompt { height: auto; max-height: 10; border: round $secondary 50%; background: $panel; padding: 0 2; }
    #prompt:focus { border: round $primary; }
    ApprovalScreen { align: center middle; background: $background 60%; }
    #approval { width: 90%; max-width: 72; height: auto; max-height: 80%; border: round $primary 60%; background: $surface; padding: 1 2; }
    #approval-title { text-style: bold; color: $foreground; }
    #approval-body { height: auto; max-height: 18; margin: 1 0; }
    #approval-buttons { height: auto; align: right middle; }
    ConnectScreen { align: center middle; background: $background 60%; }
    #connect { width: 90%; max-width: 76; height: auto; border: round $primary 60%; background: $surface; padding: 1 2; }
    #connect-title { text-style: bold; color: $foreground; }
    .field-label { color: $text-muted; margin: 1 0 0 0; }
    #model-row { height: auto; }
    #model-row Select { width: 1fr; }
    #connect-buttons { height: auto; align: right middle; margin: 1 0 0 0; }
    #home { height: 1fr; align: center middle; }
    #logo { width: 90%; max-width: 75; text-align: center; height: auto; }
    #home-tagline { width: 90%; max-width: 75; text-align: center; color: $text-muted; margin: 0 0 1 0; height: auto; }
    #home-prompt { width: 90%; max-width: 75; height: auto; border: round $secondary 50%; background: $panel; padding: 0 2; }
    #home-input { width: 100%; height: auto; max-height: 10; border: none; background: $panel; color: $foreground; padding: 1 0; }
    #home-input:focus { border: none; }
    #home-input .text-area--placeholder, #prompt .text-area--placeholder { color: $text-muted; }
    #home-agent { width: 100%; height: 1; margin: 1 0 0 0; }
    #home-hints { width: 100%; height: 1; color: $text-muted; }
    #home-tip { width: 90%; max-width: 75; text-align: center; color: $text-muted; margin: 2 0 0 0; height: auto; }
    #home-footer { dock: bottom; height: 1; padding: 0 2; }
    #home-dir { width: 1fr; color: $text-muted; }
    #home-version { width: auto; color: $text-muted; }
    Chooser { align: center middle; background: $background 60%; }
    DiffScreen { align: center middle; background: $background 60%; }
    #diff-body { height: auto; max-height: 80%; }
    .diff-path { margin: 1 0 0 0; }
    #palette { width: 90%; max-width: 60; height: auto; max-height: 80%; border: round $primary 60%; background: $surface; padding: 1 2; }
    #palette-title { width: 1fr; text-style: bold; color: $foreground; }
    #palette-esc { width: auto; color: $text-muted; }
    #palette-head { height: 1; margin: 0 0 1 0; }
    #palette-filter { background: $surface; border: none; padding: 0; }
    #palette-filter:focus { border: none; }
    OptionList { background: $surface; border: none; }
    OptionList > .option-list--option-highlighted { background: $primary; color: #0a0a0a; text-style: bold; }
    #home-compact-logo { display: none; }
    Screen.narrow #sidebar { display: none; }
    Screen.narrow #chat { padding: 1 0 1 1; }
    Screen.compact-status #status-right { display: none; }
    Screen.short #home-tagline, Screen.short #home-tip { display: none; }
    Screen.tiny #logo { display: none; }
    Screen.tiny #home-compact-logo { display: block; width: 100%; height: auto; text-align: center; text-style: bold; color: $primary; margin: 0 0 1 0; }
    Screen.tiny #home-tagline, Screen.tiny #home-tip { display: none; }
    """

    BINDINGS = [
        Binding("ctrl+c", "quit", "quit"),
        Binding("ctrl+q", "quit", "quit", show=False),
        Binding("ctrl+d", "quit", "quit", show=False),
        Binding("f2", "model_next", "model", show=False),
        Binding("shift+f2", "model_prev", "model", show=False),
        Binding("ctrl+alt+k", "which_key", "keys", show=False),
        Binding("tab", "mode", "mode"),
        Binding("shift+tab", "mode_reverse", "mode", show=False),
        Binding("f1", "show_help", "help", show=False),
        Binding("ctrl+p", "palette", "palette"),
        Binding("ctrl+x", "leader", "leader", show=False),
        Binding("ctrl+t", "theme", "theme"),
        Binding("ctrl+o", "toggle_todos", "sidebar"),
        Binding("ctrl+n", "new", "new"),
        Binding("escape", "cancel", "cancel", show=False),
        Binding("ctrl+r", "reset", "reset", show=False),
        Binding("ctrl+l", "clear_input", "clear", show=False),
        Binding("ctrl+up", "scroll_up", "scroll", show=False),
        Binding("ctrl+down", "scroll_down", "scroll", show=False),
        Binding("pageup", "scroll_up", "scroll", show=False),
        Binding("pagedown", "scroll_down", "scroll", show=False),
        Binding("ctrl+home", "scroll_top", "top", show=False),
        Binding("ctrl+end", "scroll_bottom", "bottom", show=False),
    ]

    def __init__(self) -> None:
        super().__init__()
        self.agent = None
        self.busy = False
        self.mode = "build"
        self._prev_mode = "build"
        self.view = "home"
        self.title = "new session"
        self.tokens_in = 0
        self.tokens_out = 0
        self.context_tokens = 0
        self.show_thinking = False
        self.show_details = False
        self._last_tool = None
        self._last_tool_record = None
        self._assistant_view = None
        self._thinking = None
        self._thinking_views = []
        self._tool_views = []
        self._spinner = None
        self._working = False
        self._work_i = 0
        self._work_timer = None
        self._leader = False
        self._cmdmenu_visible = False
        self._cmdmenu_matches = []
        self._cmdmenu_menu_id = None
        self._cmdmenu_input_id = None
        self._cancel = threading.Event()
        self._history = load_history()
        self._hist_index = len(self._history)
        self.sessions = [Session()]
        self.index = 0
        self._undo_stack = []
        self._redo_stack = []
        self._auto_compacted = False
        self._stash = ""
        self._models_cache = None
        self.show_timestamps = True
        self._quit_armed = False

    def _session(self) -> Session:
        return self.sessions[self.index]

    def _record(self, record: dict) -> None:
        self.sessions[self.index].records.append(record)

    def compose(self) -> ComposeResult:
        with Horizontal(id="main"):
            yield VerticalScroll(id="chat")
            yield Sidebar(id="sidebar")
        with Vertical(id="home"):
            yield Static("◆ mybot", id="home-compact-logo")
            yield Static(_logo(), id="logo")
            yield Static("your AI copilot for the terminal", id="home-tagline")
            with Vertical(id="home-prompt"):
                yield OptionList(id="home-cmdmenu")
                yield PromptArea(placeholder=_placeholder_text(), id="home-input")
                yield Static("", id="home-agent")
                yield Static(_hint_text(), id="home-hints")
            yield Static(_tip_text(is_configured()), id="home-tip")
        with Vertical(id="bottom"):
            yield OptionList(id="cmdmenu")
            yield PromptArea(placeholder="Ask mybot anything...", id="prompt")
            with Horizontal(id="statusbar"):
                yield Static("", id="status-left")
                yield Static("", id="status-right")
        with Horizontal(id="home-footer"):
            yield Static("", id="home-dir")
            yield Static(VERSION, id="home-version")

    def on_mount(self) -> None:
        self._register_themes()
        self.theme = "opencode"
        set_approval_handler(self._approve)
        load_plugins()
        emit_plugin_event("startup")
        self._restore_sessions()
        sidebar = self.query_one(Sidebar)
        sidebar.set_title(self.title)
        sidebar.set_tools(len(TOOL_SPECS))
        sidebar.set_todos(get_todos())
        sidebar.set_version(VERSION)
        self._refresh_status()
        self._rebuild_chat()
        self._set_view("chat" if self._session().records else "home")
        self._refresh_home_meta()
        self._rotate_placeholder()
        self.query_one("#cmdmenu").display = False
        self.query_one("#home-cmdmenu").display = False
        self.set_interval(2.0, self._check_triggers)
        self.call_after_refresh(self._apply_responsive)
        if not is_configured():
            self._connect()

    def on_resize(self, event) -> None:
        self._apply_responsive()

    def _apply_responsive(self) -> None:
        width, height = self.size.width, self.size.height
        base = self.screen_stack[0]
        base.set_class(width < 88, "narrow")
        base.set_class(width < 74, "compact-status")
        base.set_class(width < 56 or height < 16, "tiny")
        base.set_class(height < 22, "short")

    def _check_triggers(self) -> None:
        try:
            fired = evaluate_triggers()
        except Exception:
            return
        for trigger in fired:
            self._run_trigger(trigger)

    @work(thread=True)
    def _run_trigger(self, trigger: dict) -> None:
        result = run_shell(trigger.get("command", ""))
        self.call_from_thread(
            self._note,
            f"▶ trigger {trigger.get('id')}: {trigger.get('command', '')}\n{result[:300]}",
        )

    def _new_session(self) -> "Session":
        agent = None
        if is_configured():
            try:
                agent = Agent(system_prompt=self._system_prompt())
            except Exception:
                agent = None
        return Session(agent)

    def _restore_sessions(self) -> None:
        sessions = []
        for data in load_sessions():
            agent = None
            if is_configured():
                try:
                    agent = Agent(system_prompt=self._system_prompt())
                    if isinstance(data.get("messages"), list):
                        agent.messages = data["messages"]
                except Exception:
                    agent = None
            session = Session(agent, data.get("title", "session"))
            session.records = data.get("records", [])
            session.tokens_in = data.get("tokens_in", 0)
            session.tokens_out = data.get("tokens_out", 0)
            session.context_tokens = data.get("context_tokens", 0)
            session.pinned = data.get("pinned", False)
            sessions.append(session)
        # Always start fresh; previous sessions stay available via /sessions.
        if not sessions or sessions[-1].records:
            sessions.append(self._new_session())
        while len(sessions) > max(1, MAX_SESSIONS):
            drop = next(
                (i for i, s in enumerate(sessions[:-1]) if not getattr(s, "pinned", False)), 0
            )
            del sessions[drop]
        self.sessions = sessions
        self.index = len(sessions) - 1
        self._load_current_session()

    def _load_current_session(self) -> None:
        session = self._session()
        self.agent = session.agent
        self.title = session.title
        self.tokens_in = session.tokens_in
        self.tokens_out = session.tokens_out
        self.context_tokens = session.context_tokens

    def _serialize_sessions(self) -> list:
        out = []
        for session in self.sessions:
            out.append(
                {
                    "title": session.title,
                    "records": session.records,
                    "tokens_in": session.tokens_in,
                    "tokens_out": session.tokens_out,
                    "context_tokens": session.context_tokens,
                    "messages": session.agent.messages if session.agent else None,
                    "pinned": session.pinned,
                }
            )
        return out

    def _persist(self) -> None:
        try:
            save_sessions(self._serialize_sessions())
        except Exception:
            pass

    def on_unmount(self) -> None:
        self._persist()

    def _rotate_placeholder(self) -> None:
        try:
            self.query_one("#home-input", PromptArea).placeholder = _placeholder_text()
        except Exception:
            pass

    def _register_themes(self) -> None:
        self.register_theme(
            Theme(
                "opencode",
                primary="#fab283",
                secondary="#5c9cf5",
                accent="#9d7cd8",
                foreground="#eeeeee",
                background="#0a0a0a",
                surface="#141414",
                panel="#1e1e1e",
                success="#7fd88f",
                warning="#f5a742",
                error="#e06c75",
                dark=True,
            )
        )
        self.register_theme(
            Theme(
                "catppuccin",
                primary="#cba6f7",
                secondary="#89b4fa",
                accent="#94e2d5",
                background="#1e1e2e",
                surface="#313244",
                panel="#181825",
                success="#a6e3a1",
                warning="#f9e2af",
                error="#f38ba8",
                dark=True,
            )
        )
        self.register_theme(
            Theme(
                "one-dark",
                primary="#61afef",
                secondary="#c678dd",
                accent="#56b6c2",
                background="#282c34",
                surface="#3a3f4b",
                panel="#21252b",
                success="#98c379",
                warning="#e5c07b",
                error="#e06c75",
                dark=True,
            )
        )
        self.register_theme(
            Theme(
                "matrix",
                primary="#00ff41",
                secondary="#00cc33",
                accent="#33ff77",
                background="#0a0f0a",
                surface="#0f1a0f",
                panel="#0a0f0a",
                success="#00ff41",
                warning="#aaff00",
                error="#ff3333",
                dark=True,
            )
        )
        self.register_theme(
            Theme(
                "mybot",
                primary="#c4b5fd",
                secondary="#818cf8",
                accent="#22d3ee",
                background="#0b0b12",
                surface="#16161f",
                panel="#16161f",
                success="#22c55e",
                warning="#eab308",
                error="#ef4444",
                dark=True,
            )
        )
        self.register_theme(
            Theme(
                "dracula",
                primary="#bd93f9",
                secondary="#ff79c6",
                accent="#8be9fd",
                background="#282a36",
                surface="#343746",
                panel="#21222c",
                success="#50fa7b",
                warning="#f1fa8c",
                error="#ff5555",
                dark=True,
            )
        )
        self.register_theme(
            Theme(
                "tokyo-night",
                primary="#7aa2f7",
                secondary="#bb9af7",
                accent="#7dcfff",
                background="#1a1b26",
                surface="#24283b",
                panel="#16161e",
                success="#9ece6a",
                warning="#e0af68",
                error="#f7768e",
                dark=True,
            )
        )
        self.register_theme(
            Theme(
                "gruvbox",
                primary="#fabd2f",
                secondary="#b8bb26",
                accent="#83a598",
                background="#282828",
                surface="#3c3836",
                panel="#1d2021",
                success="#b8bb26",
                warning="#fabd2f",
                error="#fb4934",
                dark=True,
            )
        )
        self.register_theme(
            Theme(
                "nord",
                primary="#88c0d0",
                secondary="#81a1c1",
                accent="#8fbcbb",
                background="#2e3440",
                surface="#3b4252",
                panel="#2e3440",
                success="#a3be8c",
                warning="#ebcb8b",
                error="#bf616a",
                dark=True,
            )
        )

    def _system_prompt(self) -> str:
        return SYSTEM_PROMPT + MODES.get(self.mode, "")

    def _mode_reminder(self) -> str:
        if self.mode == "plan":
            return (
                "\n\n<system-reminder>Plan mode is active. Do not edit files, run write-shaped "
                "commands, change config, or commit. Investigate and produce a plan; tell the user "
                "to switch to build mode before making any changes.</system-reminder>"
            )
        if self._prev_mode == "plan":
            return (
                "\n\n<system-reminder>Build mode is active. You may now make changes, run commands, "
                "and commit as needed.</system-reminder>"
            )
        return ""

    def _refresh_status(self) -> None:
        model = model_label(self.agent.model) if self.agent else "not connected"

        left = Text()
        if self._working:
            left.append(WORK_FRAMES[self._work_i % len(WORK_FRAMES)] + " ", style=ACCENT_SOFT)
            left.append("working", style=TEXT_COLOR)
            left.append("  │  ", style=MUTED)
        left.append("◆ ", style=ACCENT_SOFT)
        left.append(self.mode.capitalize(), style=f"bold {TEXT_COLOR}")
        left.append("  │  ", style=MUTED)
        left.append(model, style=MUTED)
        self.query_one("#status-left", Static).update(left)

        cost = self._cost()
        percent = self._context_percent()

        right = Text()
        if self.context_tokens:
            tone = SUCCESS_COLOR if percent < 50 else (WARNING_COLOR if percent < 80 else ERROR_COLOR)
            right.append(f"{_fmt_tokens(self.context_tokens)} ({percent:.0f}%)", style=tone)
            right.append("  │  ", style=MUTED)
        over = MAX_SESSION_COST and cost >= MAX_SESSION_COST * 0.8
        approx = "~" if self.agent and self.agent.model not in PRICING else ""
        right.append(f"{approx}${cost:.2f}", style=WARNING_COLOR if over else MUTED)
        right.append("  │  ", style=MUTED)
        right.append("ctrl+p", style=TEXT_COLOR)
        right.append(" commands", style=MUTED)
        self.query_one("#status-right", Static).update(right)

        sidebar = self.query_one(Sidebar)
        sidebar.set_info(len(self.sessions), len(load_triggers()))
        sidebar.set_context(self.context_tokens, self._context_percent(), cost)

    def _context_percent(self) -> float:
        model = self.agent.model if self.agent else ""
        window = CONTEXT_WINDOWS.get(model, DEFAULT_CONTEXT)
        if not window:
            return 0.0
        return min(100.0, self.context_tokens / window * 100)

    def _cost(self):
        model = self.agent.model if self.agent else ""
        price = price_for(model)
        return self.tokens_in / 1e6 * price[0] + self.tokens_out / 1e6 * price[1]

    def _set_view(self, view: str) -> None:
        self.view = view
        chat = view == "chat"
        self.query_one("#main").display = chat
        self.query_one("#bottom").display = chat
        self.query_one("#home").display = not chat
        self.query_one("#home-footer").display = not chat
        if chat:
            self.query_one("#prompt", PromptArea).focus()
        else:
            self.query_one("#home-input", PromptArea).focus()

    def _refresh_home_meta(self) -> None:
        meta = Text()
        if self.agent is not None:
            provider = load_auth().get("provider", "")
            meta.append(self.mode.capitalize(), style=f"bold {ACCENT_SOFT}")
            meta.append(" auto ", style=MUTED)
            meta.append("· ", style=MUTED)
            meta.append(model_label(self.agent.model), style=TEXT_COLOR)
            if provider:
                meta.append(" " + provider_label(provider), style=MUTED)
            else:
                meta.append("  · /connect for your key", style=MUTED)
        else:
            meta.append("not connected", style=WARNING_COLOR)
            meta.append("   Run ", style=MUTED)
            meta.append("/connect", style=TEXT_COLOR)
            meta.append(" to add an AI provider", style=MUTED)
        self.query_one("#home-agent", Static).update(meta)
        self.query_one("#home-dir", Static).update(_path_text(str(WORKSPACE)))

    def _scroll_end(self) -> None:
        try:
            self.query_one("#chat", VerticalScroll).scroll_end(animate=False)
        except Exception:
            pass

    def _note(self, text: str) -> None:
        if self.view == "home":
            self._set_view("chat")
        widget = MessageView("mybot", text)
        if self.busy and self._assistant_view is not None:
            self._add_block(widget)
        else:
            self.query_one("#chat", VerticalScroll).mount(widget)
            self._scroll_end()

    def on_prompt_area_submitted(self, event: PromptArea.Submitted) -> None:
        text = event.value.strip()
        event.area.load_text("")
        if not text or self.busy:
            return
        if not self._history or self._history[-1] != text:
            self._history.append(text)
            save_history(self._history)
        self._hist_index = len(self._history)
        self._rotate_placeholder()
        if text.startswith("/"):
            self._command(text)
            return
        cost = self._cost()
        if MAX_SESSION_COST and cost >= MAX_SESSION_COST:
            self._note(
                f"Session budget reached (${cost:.4f} of ${MAX_SESSION_COST:.2f}). "
                "Start /new or raise MAX_SESSION_COST."
            )
            return
        if self.view == "home":
            self._set_view("chat")
        if self.title == "new session":
            self.title = text[:40]
            self._session().title = self.title
            self.query_one(Sidebar).set_title(self.title)
        self._push_undo()
        self._record({"role": "you", "text": text})
        emit_plugin_event("user_message", text=text)
        chat = self.query_one("#chat", VerticalScroll)
        chat.mount(MessageView("you", text))
        if text.startswith("!"):
            self.busy = True
            self._refresh_status()
            self._run_bash(text[1:].strip())
            return
        assistant = MessageView("mybot", "")
        chat.mount(assistant)
        self._assistant_view = assistant
        self._scroll_end()
        self.busy = True
        self._cancel.clear()
        self._thinking = None
        self._start_spinner()
        self._start_working()
        self._refresh_status()
        model_override = None
        if LLM_MODEL_FAST and len(text) < 60 and "\n" not in text and "`" not in text:
            model_override = LLM_MODEL_FAST
        enriched, images = self._expand_refs(text)
        reminder = self._mode_reminder()
        if reminder:
            enriched = enriched + reminder
        self._prev_mode = self.mode
        self._run_agent(enriched, model_override, images)

    def _history_move(self, area, key: str) -> bool:
        if not self._history:
            return False
        if key == "up":
            if self._hist_index <= 0:
                return True
            self._hist_index -= 1
        else:
            if self._hist_index >= len(self._history):
                return True
            self._hist_index += 1
        text = (
            self._history[self._hist_index]
            if self._hist_index < len(self._history)
            else ""
        )
        area.load_text(text)
        return True

    def _expand_refs(self, text: str):
        blocks = []
        images = []
        try:
            tokens = shlex.split(text, posix=False)
        except ValueError:
            tokens = text.split()
        for token in tokens:
            raw = token.strip("\"'")
            if raw.startswith("@") and len(raw) > 1:
                ref = raw[1:]
            elif Path(raw).suffix.lower() in IMAGE_EXTS:
                ref = raw
            else:
                continue
            if Path(ref).suffix.lower() in IMAGE_EXTS:
                try:
                    images.append(_image_data_url(ref))
                except Exception:
                    pass
            else:
                content = read_file(ref)
                if not content.startswith("ERROR"):
                    blocks.append(f"--- {ref} ---\n{content}")
        enriched = text + "\n\n" + "\n\n".join(blocks) if blocks else text
        return enriched, images

    def _start_spinner(self) -> None:
        self._stop_spinner()
        self._spinner = Spinner()
        self.query_one("#chat", VerticalScroll).mount(self._spinner)
        self._scroll_end()

    def _stop_spinner(self) -> None:
        if self._spinner is not None:
            try:
                self._spinner.remove()
            except Exception:
                pass
            self._spinner = None

    def _start_working(self) -> None:
        self._working = True
        self._work_i = 0
        if self._work_timer is None:
            self._work_timer = self.set_interval(0.15, self._tick_working)
        self._refresh_status()

    def _tick_working(self) -> None:
        if not self._working:
            return
        self._work_i += 1
        self._refresh_status()

    def _stop_working(self) -> None:
        self._working = False
        if self._work_timer is not None:
            self._work_timer.stop()
            self._work_timer = None
        self._refresh_status()

    MENU_FOR_INPUT = {"prompt": "cmdmenu", "home-input": "home-cmdmenu"}

    def on_text_area_changed(self, event: TextArea.Changed) -> None:
        menu_id = self.MENU_FOR_INPUT.get(event.text_area.id)
        if menu_id is None:
            return
        self._update_cmdmenu(event.text_area.text, event.text_area.id, menu_id)

    def _update_cmdmenu(self, text: str, input_id: str, menu_id: str) -> None:
        menu = self.query_one(f"#{menu_id}", OptionList)
        if text.startswith("/") and "\n" not in text and " " not in text:
            query = text[1:].lower()
            entries = COMMAND_LIST + [
                (name, entry.get("description", ""))
                for name, entry in plugin_commands().items()
            ]
            matches = [(name, desc) for name, desc in entries if query in name[1:].lower()]
        else:
            matches = []
        if not matches:
            self._hide_cmdmenu()
            return
        self._cmdmenu_matches = [name for name, _ in matches]
        menu.clear_options()
        for name, desc in matches:
            label = Text()
            label.append(name, style=TEXT_COLOR)
            label.append(f"  {desc}", style=MUTED)
            menu.add_option(Option(label, id=name))
        menu.highlighted = 0
        menu.display = True
        self._cmdmenu_visible = True
        self._cmdmenu_menu_id = menu_id
        self._cmdmenu_input_id = input_id

    def _hide_cmdmenu(self) -> None:
        if self._cmdmenu_visible and self._cmdmenu_menu_id:
            try:
                self.query_one(f"#{self._cmdmenu_menu_id}", OptionList).display = False
            except Exception:
                pass
        self._cmdmenu_visible = False

    def _cmdmenu_handle(self, key: str) -> bool:
        menu = self.query_one(f"#{self._cmdmenu_menu_id}", OptionList)
        if key == "escape":
            self._hide_cmdmenu()
            return True
        if key in ("up", "down"):
            count = menu.option_count
            if count:
                index = menu.highlighted or 0
                index = (index + (1 if key == "down" else -1)) % count
                menu.highlighted = index
            return True
        if key in ("enter", "tab"):
            index = menu.highlighted
            if index is not None and index < len(self._cmdmenu_matches):
                name = self._cmdmenu_matches[index]
                self._cmdmenu_visible = False
                if self._cmdmenu_input_id:
                    self.query_one(f"#{self._cmdmenu_input_id}", PromptArea).load_text("")
                self._hide_cmdmenu()
                self._command(name)
            return True
        return False

    def _command(self, text: str) -> None:
        command = text.split()[0].lower()
        args = text.split(" ", 1)[1].strip() if " " in text else ""
        if command == "/install":
            self._install_plugin(args)
            return
        if command == "/plugins":
            self._plugins_command(args)
            return
        if command in ("/enable", "/disable"):
            self._toggle_plugin(command, args)
            return
        mapping = {
            "/connect": "connect",
            "/models": "models",
            "/theme": "theme",
            "/themes": "theme",
            "/mode": "mode",
            "/thinking": "thinking",
            "/details": "details",
            "/compact": "compact",
            "/summarize": "compact",
            "/export": "export",
            "/status": "status",
            "/triggers": "triggers",
            "/voice": "voice",
            "/plugins": "plugins",
            "/access": "access",
            "/tour": "tour",
            "/reset": "reset",
            "/help": "help",
            "/new": "new",
            "/clear": "new",
            "/sessions": "sessions",
            "/resume": "sessions",
            "/continue": "sessions",
            "/undo": "undo",
            "/redo": "redo",
            "/exit": "quit",
            "/quit": "quit",
        }
        action = mapping.get(command)
        if action is not None:
            self._run_command(action)
        elif command in plugin_commands():
            result = run_plugin_command(command, text)
            self._note(result or f"{command} done")
        else:
            self._note(f"Unknown command: {command}")

    def _run_command(self, action: str) -> None:
        if action == "connect":
            self._connect()
        elif action == "models":
            self._choose_model()
        elif action == "theme":
            self._choose_theme()
        elif action == "mode":
            self._choose_mode()
        elif action == "new":
            self.action_new()
        elif action == "reset":
            self.action_reset()
        elif action == "thinking":
            self._toggle_thinking()
        elif action == "details":
            self._toggle_details()
        elif action == "compact":
            self._compact()
        elif action == "export":
            self._export()
        elif action == "status":
            self._status()
        elif action == "triggers":
            self._note("**Background triggers**\n\n" + list_triggers())
        elif action == "voice":
            self._voice()
        elif action == "access":
            self._toggle_access()
        elif action == "tour":
            self._note(TOUR)
        elif action == "sessions":
            self._sessions_command()
        elif action == "undo":
            self.action_undo()
        elif action == "redo":
            self.action_redo()
        elif action == "help":
            self._note(HELP)
        elif action == "copy":
            self._copy_last_message()
        elif action == "sidebar":
            self.action_toggle_todos()
        elif action == "pin":
            self._pin_session()
        elif action == "rename":
            self._rename_session()
        elif action == "delete":
            self._delete_session()
        elif action == "stash":
            self._stash_prompt()
        elif action == "stash_pop":
            self._pop_stash()
        elif action == "timestamps":
            self._toggle_timestamps()
        elif action == "diff":
            self._show_diff()
        elif action == "which_key":
            self.action_which_key()
        elif action == "quit":
            self.exit()

    def _connect(self) -> None:
        def done(saved) -> None:
            if not saved:
                return
            try:
                self.agent = Agent(system_prompt=self._system_prompt())
            except Exception as exc:
                self._note(f"error: {exc}")
                return
            self._refresh_status()
            self._refresh_home_meta()
            self._note(f"Connected: {self.agent.model}")

        self.push_screen(ConnectScreen(), done)

    def _choose_model(self) -> None:
        auth = load_auth()
        if not auth.get("api_key"):
            self._note("Connect first with /connect.")
            return
        models = list_models(auth.get("base_url", ""), auth["api_key"])
        if not models:
            models = PROVIDERS.get(auth.get("provider", ""), {}).get("models", [])
        if not models:
            self._note("No models found.")
            return

        def done(choice) -> None:
            if not choice:
                return
            auth["model"] = choice
            save_auth(auth)
            try:
                self.agent = Agent(system_prompt=self._system_prompt())
            except Exception as exc:
                self._note(f"error: {exc}")
                return
            self._refresh_status()
            self._refresh_home_meta()
            self._note(f"Model set to {choice}")

        options = [(f"{model_label(m)}  ·  {m}", m) for m in models]
        self.push_screen(Chooser("select model", options), done)

    def _choose_theme(self) -> None:
        names = sorted({*self.available_themes.keys()})

        def done(choice) -> None:
            if choice:
                self.theme = choice
                self._note(f"Theme: {choice}")

        self.push_screen(Chooser("select theme", [(n, n) for n in names]), done)

    def _choose_mode(self) -> None:
        def done(choice) -> None:
            if not choice:
                return
            self.mode = choice
            if self.agent is not None:
                self.agent.messages[0]["content"] = self._system_prompt()
            self._refresh_status()
            self._refresh_home_meta()
            self._note(f"Agent mode: {choice}")

        self.push_screen(
            Chooser("select agent mode", [(m, m) for m in MODES]), done
        )

    def _add_block(self, widget) -> None:
        chat = self.query_one("#chat", VerticalScroll)
        if self._assistant_view is None:
            chat.mount(widget)
        else:
            if self._assistant_view._text:
                self._assistant_view = MessageView("mybot", "")
                chat.mount(self._assistant_view)
            chat.mount(widget, before=self._assistant_view)
        self._scroll_end()

    def _append_delta(self, chunk: str) -> None:
        view = self._assistant_view
        if view is None:
            view = MessageView("mybot", "")
            self.query_one("#chat", VerticalScroll).mount(view)
            self._assistant_view = view
        view.append(chunk)
        self._scroll_end()

    def _set_assistant_error(self, text: str) -> None:
        view = self._assistant_view
        if view is None:
            view = MessageView("mybot", "")
            self.query_one("#chat", VerticalScroll).mount(view)
            self._assistant_view = view
        view.set_text(text)
        self._scroll_end()

    @work(thread=True)
    def _run_agent(self, text: str, model: str = None, images: list = None) -> None:
        if self.agent is None:
            self.call_from_thread(
                self._set_assistant_error, "Not connected - type /connect first."
            )
            self.call_from_thread(self._finish)
            return
        start = time.monotonic()
        try:
            for event in self.agent.respond_stream(text, model, images):
                if self._cancel.is_set():
                    if self._assistant_view is not None:
                        self.call_from_thread(self._assistant_view.append, "\n\n_[cancelled]_")
                    break
                kind = event["type"]
                if kind == "notice":
                    self.call_from_thread(self._note, event["text"])
                elif kind == "reasoning":
                    self.call_from_thread(self._stop_spinner)
                    self.call_from_thread(self._add_reasoning, event["text"])
                elif kind == "delta":
                    self.call_from_thread(self._stop_spinner)
                    self.call_from_thread(self._append_delta, event["text"])
                elif kind == "tool":
                    self.call_from_thread(self._stop_spinner)
                    self.call_from_thread(self._add_tool, event["name"], event["args"])
                elif kind == "tool_result":
                    self.call_from_thread(self._tool_result, event["result"])
                    if event["name"] == "todo_write":
                        self.call_from_thread(self._refresh_todos)
                elif kind == "usage":
                    self.call_from_thread(
                        self._add_usage, event.get("input", 0), event.get("output", 0)
                    )
                elif kind == "final":
                    self.call_from_thread(
                        self._finalize, event["text"], time.monotonic() - start
                    )
        except Exception as exc:
            self.call_from_thread(self._set_assistant_error, f"error: {exc}")
        finally:
            self.call_from_thread(self._finish)

    def _finalize(self, text: str, elapsed: float) -> None:
        view = self._assistant_view
        if view is not None and text:
            view.set_text(text)
        final_text = view._text if view is not None else text
        if view is not None and not view._text:
            try:
                view.remove()
            except Exception:
                pass
            self._assistant_view = None
        self._record({"role": "mybot", "text": final_text})
        emit_plugin_event("assistant_message", text=final_text)
        meta = Text()
        meta.append("▪ ", style=ACCENT_SOFT)
        meta.append(self.mode.capitalize(), style=ACCENT_SOFT)
        meta.append(" · ", style="#4b5563")
        meta.append(model_label(self.agent.model) if self.agent else "", style="#9ca3af")
        if self.show_timestamps:
            meta.append(f" · {_fmt_elapsed(elapsed)}", style="#6b7280")
        self.query_one("#chat", VerticalScroll).mount(Static(meta, classes="meta"))
        self._record({"kind": "meta", "text": meta.plain})
        self._assistant_view = None
        self._scroll_end()

    def _add_usage(self, tokens_in: int, tokens_out: int) -> None:
        self.tokens_in += tokens_in
        self.tokens_out += tokens_out
        self.context_tokens = tokens_in
        if AUTO_COMPACT_TOKENS and self.context_tokens < AUTO_COMPACT_TOKENS * 0.5:
            self._auto_compacted = False
        self._refresh_status()

    def _add_reasoning(self, chunk: str) -> None:
        if self._thinking is None:
            self._thinking = ThinkingView(expanded=self.show_thinking)
            self._thinking_views.append(self._thinking)
            self._add_block(self._thinking)
        self._thinking.append(chunk)
        self._scroll_end()

    def _finish_thinking(self) -> None:
        if self._thinking is not None:
            elapsed = self._thinking.finish()
            self._record(
                {"kind": "thinking", "text": self._thinking._text, "elapsed": elapsed}
            )
            self._thinking = None

    def _add_tool(self, name: str, args: str) -> None:
        self._finish_thinking()
        view = ToolView(name, args, detailed=self.show_details)
        record = {"kind": "tool", "name": name, "args": args, "result": ""}
        self._record(record)
        self._last_tool = view
        self._last_tool_record = record
        self._tool_views.append(view)
        self._add_block(view)
        self._scroll_end()

    def _tool_result(self, result: str) -> None:
        if self._last_tool is not None:
            self._last_tool.set_result(result)
        if self._last_tool_record is not None:
            self._last_tool_record["result"] = result
        self._scroll_end()

    @work(thread=True)
    def _run_bash(self, command: str) -> None:
        try:
            view = ToolView("bash", command)
            self.call_from_thread(self._mount_tool, view)
            result = run_shell(command)
            self.call_from_thread(view.set_result, result)
            self.call_from_thread(self._set_last_tool_result, result)
            self.call_from_thread(self._bash_context, command, result)
        finally:
            self.call_from_thread(self._finish)

    def _set_last_tool_result(self, result: str) -> None:
        if self._last_tool_record is not None:
            self._last_tool_record["result"] = result

    def _mount_tool(self, view: ToolView) -> None:
        self._finish_thinking()
        record = {"kind": "tool", "name": view.tool_name, "args": view.tool_args, "result": ""}
        self._record(record)
        self._last_tool = view
        self._last_tool_record = record
        self._tool_views.append(view)
        self._add_block(view)
        self._scroll_end()

    def _bash_context(self, command: str, result: str) -> None:
        if self.agent is not None:
            self.agent.messages.append(
                {"role": "user", "content": f"(shell) {command}\n{result}"}
            )
        self._scroll_end()

    def _refresh_todos(self) -> None:
        self.query_one(Sidebar).set_todos(get_todos())

    def _finish(self) -> None:
        self._stop_spinner()
        self._stop_working()
        self._finish_thinking()
        self.busy = False
        self._quit_armed = False
        self._refresh_status()
        self._scroll_end()
        self.query_one("#prompt", PromptArea).focus()
        self._attach_snapshot()
        self._persist()
        self._maybe_auto_compact()

    def _maybe_auto_compact(self) -> None:
        if (
            AUTO_COMPACT_TOKENS
            and not self._auto_compacted
            and self.agent is not None
            and self.context_tokens >= AUTO_COMPACT_TOKENS
        ):
            self._auto_compacted = True
            self._note(
                f"Context {_fmt_tokens(self.context_tokens)} · auto-compacting to save tokens"
            )
            self._compact()

    def _approve(self, action: str) -> bool:
        event = threading.Event()
        result = {"ok": False}

        def ask() -> None:
            def done(choice) -> None:
                if choice == "allow_session":
                    allow_for_session(action)
                    result["ok"] = True
                else:
                    result["ok"] = choice == "allow"
                event.set()

            self.push_screen(ApprovalScreen(action), done)

        self.call_from_thread(ask)
        event.wait()
        return result["ok"]

    def _toggle_thinking(self) -> None:
        self.show_thinking = not self.show_thinking
        for view in self._thinking_views:
            view.set_expanded(self.show_thinking)
        self._note(f"Thinking: {'expanded' if self.show_thinking else 'collapsed'}")

    def _toggle_details(self) -> None:
        self.show_details = not self.show_details
        for view in self._tool_views:
            view.set_detailed(self.show_details)
        self._note(f"Tool details: {'expanded' if self.show_details else 'compact'}")

    @work(thread=True)
    def _compact(self) -> None:
        if self.agent is None:
            self.call_from_thread(self._note, "Connect first with /connect.")
            return
        try:
            summary = self.agent.compact()
        except Exception as exc:
            self.call_from_thread(self._note, f"compact error: {exc}")
            return
        self.call_from_thread(self._note, f"Compacted into a summary.\n\n{summary}")

    def _export(self) -> None:
        parts = []
        for child in self.query_one("#chat", VerticalScroll).children:
            if isinstance(child, MessageView):
                parts.append(f"## {child.role_name}\n\n{child._text}\n")
            elif isinstance(child, ToolView):
                parts.append(f"> tool `{child.tool_name}`: {child.tool_args}\n")
        try:
            out = WORKSPACE / f"mybot-export-{int(time.time())}.md"
            out.write_text("\n".join(parts), encoding="utf-8")
        except Exception as exc:
            self._note(f"export error: {exc}")
            return
        self._note(f"Exported conversation to {out}")

    def _status(self) -> None:
        provider = load_auth().get("provider", "")
        cost = self._cost()
        model = self.agent.model if self.agent else "not connected"
        lines = [
            "**System status**",
            "",
            f"- model: `{model}`",
            f"- provider: `{provider or '-'}`",
            f"- mode: `{self.mode}`",
            f"- workspace: `{WORKSPACE}`",
            f"- tools: {len(TOOL_SPECS)}",
            f"- sessions: {len(self.sessions)} · triggers: {len(load_triggers())}",
            f"- context: {self.context_tokens:,} tokens ({self._context_percent():.0f}%)",
            f"- cost: ${cost:.4f}",
        ]
        if MAX_SESSION_COST:
            lines.append(f"- budget: ${MAX_SESSION_COST:.2f}")
        if LLM_MODEL_FAST:
            lines.append(f"- fast model: `{LLM_MODEL_FAST}`")
        self._note("\n".join(lines))

    @work(thread=True)
    def _voice(self) -> None:
        try:
            import voice as voice_mod
        except Exception:
            self.call_from_thread(self._note, "Voice module unavailable.")
            return
        if not voice_mod.available():
            missing = ", ".join(voice_mod.missing())
            self.call_from_thread(
                self._note,
                "Voice is optional. Install: pip install faster-whisper sounddevice numpy"
                + (f"  (missing: {missing})" if missing else ""),
            )
            return
        self.call_from_thread(self._note, "Recording 5s…")
        try:
            text = voice_mod.record_and_transcribe(5)
        except Exception as exc:
            self.call_from_thread(self._note, f"voice error: {exc}")
            return
        self.call_from_thread(self._set_prompt_text, text)

    def _set_prompt_text(self, text: str) -> None:
        if self.view == "home":
            self._set_view("chat")
        try:
            area = self.query_one("#prompt", PromptArea)
            area.load_text(text)
            area.focus()
        except Exception:
            pass

    def _install_plugin(self, source: str) -> None:
        if not source:
            self._note("Usage: `/install <name|path|url>`  (see `/plugins`)")
            return
        result = plugin_mgr.install(source)
        if not result.startswith("ERROR"):
            reload_plugins()
        self._note(result)

    def _toggle_plugin(self, command: str, name: str) -> None:
        if not name:
            self._note(f"Usage: `{command} <name>`")
            return
        result = plugin_mgr.enable(name) if command == "/enable" else plugin_mgr.disable(name)
        if not result.startswith("ERROR"):
            reload_plugins()
        self._note(result)

    def _plugins_command(self, query: str = "") -> None:
        enabled, disabled = plugin_mgr.installed()
        lines = ["**Plugins**", ""]
        lines.append("enabled: " + (", ".join(f"`{n}`" for n in enabled) or "none"))
        if disabled:
            lines.append("disabled: " + ", ".join(f"`{n}`" for n in disabled))
        available = plugin_mgr.search(query)
        header = "**Available**" + (f" matching '{query}'" if query else "")
        lines += ["", header]
        if available:
            for entry in available:
                lines.append(f"- `{entry.get('name')}` — {entry.get('description', '')}")
        else:
            lines.append("_none_")
        errors = plugin_load_errors()
        if errors:
            lines += ["", "Load errors:"] + [f"- {item}" for item in errors]
        lines += ["", "Install: `/install <name|path|url>`  ·  toggle: `/enable` `/disable`"]
        self._note("\n".join(lines))

    def _toggle_access(self) -> None:
        import config as _config
        import tools as _tools

        new = not _config.REQUIRE_APPROVAL
        _config.REQUIRE_APPROVAL = new
        _tools.REQUIRE_APPROVAL = new
        try:
            _config.set_env_var("REQUIRE_APPROVAL", "true" if new else "false")
        except Exception:
            pass
        state = "ask before risky actions" if new else "ALWAYS allow (no prompts)"
        self._note(f"Approval mode: **{state}**.\nSaved to .env so it sticks after restart.")

    def action_leader(self) -> None:
        self._leader = True
        self._note(
            "leader: n new · l sessions · 1-9 quick-switch · u undo · r redo · y copy · "
            "m models · t theme · c compact · x export · p pin · b sidebar · s status · q quit"
        )

    def on_key(self, event) -> None:
        if not getattr(self, "_leader", False):
            return
        self._leader = False
        event.stop()
        if event.key in "123456789":
            index = int(event.key) - 1
            if 0 <= index < len(self.sessions):
                self._select_session(index)
            return
        action = {
            "n": "new",
            "q": "quit",
            "t": "theme",
            "m": "models",
            "c": "compact",
            "x": "export",
            "l": "sessions",
            "u": "undo",
            "r": "redo",
            "y": "copy",
            "b": "sidebar",
            "h": "help",
            "s": "status",
            "p": "pin",
        }.get(event.key)
        if action:
            self._run_command(action)

    def _clear_undo(self) -> None:
        for entry in self._undo_stack:
            discard_snapshot(entry.get("files") or {})
        self._undo_stack = []
        self._redo_stack = []

    def _push_undo(self) -> None:
        self._undo_stack.append(
            {
                "msgs": len(self.agent.messages) if self.agent else 0,
                "recs": len(self._session().records),
                "files": {},
                "files_after": {},
            }
        )
        if len(self._undo_stack) > 20:
            discard_snapshot(self._undo_stack.pop(0).get("files") or {})
        self._redo_stack.clear()
        begin_snapshot()

    def _attach_snapshot(self) -> None:
        snapshot = end_snapshot()
        if self._undo_stack and snapshot:
            entry = self._undo_stack[-1]
            entry["files"] = snapshot
            entry["files_after"] = read_snapshot_files(snapshot)

    def action_undo(self) -> None:
        if self.busy:
            self._note("Busy.")
            return
        if self.agent is None or not self._undo_stack:
            self._note("Nothing to undo.")
            return
        entry = self._undo_stack.pop()
        msg_len, rec_len = entry["msgs"], entry["recs"]
        removed_msgs = self.agent.messages[msg_len:]
        removed_recs = self._session().records[rec_len:]
        del self.agent.messages[msg_len:]
        del self._session().records[rec_len:]
        files = entry.get("files") or {}
        note = "Undid last turn."
        if files:
            restore_snapshot(files)
            discard_snapshot(files)
            note = f"Undid last turn and reverted {len(files)} file(s)."
        self._redo_stack.append(
            {
                "msgs": msg_len,
                "recs": rec_len,
                "removed_msgs": removed_msgs,
                "removed_recs": removed_recs,
                "files_after": entry.get("files_after") or {},
            }
        )
        self._rebuild_chat()
        self._refresh_status()
        self._note(note)
        self._persist()

    def action_redo(self) -> None:
        if self.busy:
            self._note("Busy.")
            return
        if self.agent is None or not self._redo_stack:
            self._note("Nothing to redo.")
            return
        entry = self._redo_stack.pop()
        msg_len, rec_len = entry["msgs"], entry["recs"]
        self.agent.messages[msg_len:msg_len] = entry["removed_msgs"]
        self._session().records[rec_len:rec_len] = entry["removed_recs"]
        files_after = entry.get("files_after") or {}
        if files_after:
            restore_snapshot(files_after, text=True)
        self._undo_stack.append({"msgs": msg_len, "recs": rec_len, "files": {}, "files_after": {}})
        self._rebuild_chat()
        self._refresh_status()
        self._note("Redid last turn.")
        self._persist()

    def _rebuild_chat(self) -> None:
        chat = self.query_one("#chat", VerticalScroll)
        chat.remove_children()
        self._thinking_views = []
        self._tool_views = []
        self._thinking = None
        for record in self._session().records:
            if "role" in record:
                chat.mount(MessageView(record["role"], record["text"]))
            elif record["kind"] == "thinking":
                view = ThinkingView(expanded=self.show_thinking)
                view.replay(
                    record["text"], record.get("elapsed", 0.0), expanded=self.show_thinking
                )
                self._thinking_views.append(view)
                chat.mount(view)
            elif record["kind"] == "tool":
                view = ToolView(record["name"], record["args"], detailed=self.show_details)
                view.set_result(record["result"])
                self._tool_views.append(view)
                chat.mount(view)
            elif record["kind"] == "meta":
                chat.mount(Static(record["text"], classes="meta"))
        self._scroll_end()

    def _sessions_command(self) -> None:
        options = [
            (
                f"{'★ ' if getattr(session, 'pinned', False) else ''}{i + 1}. {session.title}"
                + ("   (current)" if i == self.index else ""),
                str(i),
            )
            for i, session in enumerate(self.sessions)
        ]

        def done(choice) -> None:
            if choice is not None:
                self._select_session(int(choice))

        self.push_screen(Chooser("sessions", options), done)

    def _rename_session(self) -> None:
        session = self._session()

        def done(value) -> None:
            if value:
                session.title = value
                self.title = value
                self.query_one(Sidebar).set_title(value)
                self._persist()
                self._note("Session renamed.")

        self.push_screen(PromptScreen("rename session", session.title), done)

    def _delete_session(self) -> None:
        if len(self.sessions) <= 1:
            self._note("Can't delete the only session.")
            return
        del self.sessions[self.index]
        self.index = min(self.index, len(self.sessions) - 1)
        self._clear_undo()
        self._select_session(self.index)
        self._note("Session deleted.")

    def _pin_session(self) -> None:
        session = self._session()
        session.pinned = not getattr(session, "pinned", False)
        self._persist()
        self._note("Session pinned." if session.pinned else "Session unpinned.")
        self._sessions_command()

    def _copy_last_message(self) -> None:
        text = ""
        for record in reversed(self._session().records):
            if record.get("role") in ("mybot", "assistant"):
                text = record.get("text", "")
                break
        if not text:
            self._note("Nothing to copy.")
            return
        try:
            subprocess.run("clip", input=text, text=True, shell=True, check=False)
            self._note("Copied the last reply to the clipboard.")
        except Exception as exc:
            self._note(f"Copy failed: {exc}")

    def _cycle_model(self, step: int) -> None:
        auth = load_auth()
        if not auth.get("api_key"):
            self._note("Connect first with /connect.")
            return
        if not self._models_cache:
            self._models_cache = list_models(auth.get("base_url", ""), auth["api_key"]) or list(
                PROVIDERS.get(auth.get("provider", ""), {}).get("models", [])
            )
        models = self._models_cache
        if not models:
            self._note("No models found.")
            return
        current = auth.get("model") or (self.agent.model if self.agent else "")
        index = models.index(current) if current in models else -1
        new = models[(index + step) % len(models)]
        auth["model"] = new
        save_auth(auth)
        try:
            self.agent = Agent(system_prompt=self._system_prompt())
        except Exception as exc:
            self._note(f"error: {exc}")
            return
        self._refresh_status()
        self._refresh_home_meta()
        self._note(f"Model: {model_label(new)}")

    def action_model_next(self) -> None:
        self._cycle_model(1)

    def action_model_prev(self) -> None:
        self._cycle_model(-1)

    def _stash_prompt(self) -> None:
        try:
            area = self.query_one("#prompt" if self.view == "chat" else "#home-input", PromptArea)
        except Exception:
            return
        if not area.text.strip():
            self._note("Nothing to stash.")
            return
        self._stash = area.text
        area.load_text("")
        self._note("Prompt stashed (restore with /stash-pop).")

    def _pop_stash(self) -> None:
        if not self._stash:
            self._note("No stashed prompt.")
            return
        try:
            area = self.query_one("#prompt" if self.view == "chat" else "#home-input", PromptArea)
            area.load_text(self._stash)
        except Exception:
            return
        self._note("Stashed prompt restored.")

    def _toggle_timestamps(self) -> None:
        self.show_timestamps = not self.show_timestamps
        self._note(f"Timestamps: {'on' if self.show_timestamps else 'off'} (new replies)")

    def _show_diff(self) -> None:
        if not self._undo_stack:
            self._note("No changes to show yet (the diff viewer shows the last turn's file edits).")
            return
        entry = self._undo_stack[-1]
        before = snapshot_text(entry.get("files") or {})
        after = entry.get("files_after") or {}
        files = []
        for path, old in before.items():
            new = after.get(path)
            if old == new:
                continue
            diff = difflib.unified_diff(
                (old or "").splitlines(), (new or "").splitlines(), "before", "after", lineterm=""
            )
            files.append((path, "\n".join(diff) or "(no textual change)"))
        if not files:
            self._note("No file changes in the last turn.")
            return
        self.push_screen(DiffScreen(f"diff · {len(files)} file(s)", files))

    def action_which_key(self) -> None:
        self._note(KEYS_TEXT)

    def _select_session(self, index: int) -> None:
        current = self._session()
        current.tokens_in = self.tokens_in
        current.tokens_out = self.tokens_out
        current.context_tokens = self.context_tokens
        self._clear_undo()
        self._auto_compacted = False
        self.index = index
        session = self._session()
        self.agent = session.agent
        self.title = session.title
        self.tokens_in = session.tokens_in
        self.tokens_out = session.tokens_out
        self.context_tokens = session.context_tokens
        self.query_one(Sidebar).set_title(self.title)
        self._rebuild_chat()
        self._set_view("chat" if session.records else "home")
        self._refresh_status()
        self._persist()

    def action_show_help(self) -> None:
        self._note(HELP)

    def action_clear_input(self) -> None:
        try:
            focused = self.focused
            if isinstance(focused, PromptArea):
                focused.load_text("")
                return
        except Exception:
            pass
        for selector in ("#prompt", "#home-input"):
            try:
                self.query_one(selector, PromptArea).load_text("")
            except Exception:
                pass

    def action_scroll_up(self) -> None:
        try:
            self.query_one("#chat", VerticalScroll).scroll_up(animate=False)
        except Exception:
            pass

    def action_scroll_down(self) -> None:
        try:
            self.query_one("#chat", VerticalScroll).scroll_down(animate=False)
        except Exception:
            pass

    def action_scroll_top(self) -> None:
        try:
            self.query_one("#chat", VerticalScroll).scroll_home(animate=False)
        except Exception:
            pass

    def action_scroll_bottom(self) -> None:
        self._scroll_end()

    def action_reset(self) -> None:
        if self.agent is not None:
            self.agent.reset()
        self._note("History cleared.")

    def action_new(self) -> None:
        if self.busy:
            self._note("Busy.")
            return
        agent = None
        if is_configured():
            try:
                agent = Agent(system_prompt=self._system_prompt())
            except Exception as exc:
                self._note(f"error: {exc}")
        self.sessions.append(Session(agent))
        while len(self.sessions) > max(1, MAX_SESSIONS):
            drop = next(
                (i for i, s in enumerate(self.sessions[:-1]) if not getattr(s, "pinned", False)), 0
            )
            del self.sessions[drop]
        self._clear_undo()
        self._auto_compacted = False
        clear_session_approvals()
        self._select_session(len(self.sessions) - 1)
        todo_write([])
        self.query_one(Sidebar).set_todos([])
        self._refresh_home_meta()
        self._rotate_placeholder()

    def action_toggle_todos(self) -> None:
        sidebar = self.query_one(Sidebar)
        sidebar.display = not sidebar.display

    def action_theme(self) -> None:
        self._choose_theme()

    def _cycle_mode(self, step: int) -> None:
        modes = list(MODES)
        if not modes:
            return
        index = modes.index(self.mode) if self.mode in modes else 0
        self.mode = modes[(index + step) % len(modes)]
        if self.agent is not None:
            self.agent.messages[0]["content"] = self._system_prompt()
        self._refresh_status()
        self._note(f"Agent mode: {self.mode}")

    def action_mode(self) -> None:
        self._cycle_mode(1)

    def action_mode_reverse(self) -> None:
        self._cycle_mode(-1)

    def action_palette(self) -> None:
        def done(choice) -> None:
            if choice:
                self._run_command(choice)

        self.push_screen(Chooser("commands", COMMANDS), done)

    def action_cancel(self) -> None:
        if self.busy:
            self._cancel.set()
            self._note("Interrupted.")

    def action_quit(self) -> None:
        if self.busy and not self._quit_armed:
            self._quit_armed = True
            self._cancel.set()
            self._note("Cancelling. Press ctrl+c again to quit.")
            return
        self._persist()
        self.exit()


def main() -> None:
    MybotApp().run()


if __name__ == "__main__":
    main()
