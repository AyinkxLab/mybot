import json
import os
from pathlib import Path

from dotenv import load_dotenv

from auth import load_auth

BASE_DIR = Path(os.getenv("MYBOT_DATA_DIR") or Path(__file__).resolve().parent)

load_dotenv(BASE_DIR / ".env")

TOKENS_PATH = BASE_DIR / ".mybot_tokens.json"


def load_tokens(path: Path | None = None) -> dict:
    """Personal tokens the user asked mybot to keep, by name."""
    path = path or TOKENS_PATH
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): v for k, v in data.items() if isinstance(v, str)}


def _resolve_workspace(value: str) -> Path:
    path = Path(value)
    if not path.is_absolute():
        path = BASE_DIR / path
    path.mkdir(parents=True, exist_ok=True)
    return path.resolve()


LLM_API_KEY = os.getenv("LLM_API_KEY", "")
LLM_BASE_URL = os.getenv("LLM_BASE_URL", "https://api.openai.com/v1")
LLM_MODEL = os.getenv("LLM_MODEL", "gpt-4o-mini")

_auth = load_auth()
LLM_API_KEY = _auth.get("api_key") or LLM_API_KEY
LLM_BASE_URL = _auth.get("base_url") or LLM_BASE_URL
LLM_MODEL = _auth.get("model") or LLM_MODEL

# Keyless free model, so mybot works before /connect. Prompts go to Pollinations;
# connect your own provider anytime to replace it.
FREE_API_KEY = "free"
FREE_BASE_URL = os.getenv("FREE_BASE_URL", "https://text.pollinations.ai/openai")
FREE_MODEL = os.getenv("FREE_MODEL", "openai-fast")

OPENCODE_BASE_URL = "https://opencode.ai/inference/openai/v1"
OPENCODE_MODEL = os.getenv("OPENCODE_MODEL", "deepseek-v4.1-flash-free")


def _opencode_key() -> str:
    key = os.getenv("OPENCODE_API_KEY", "").strip()
    if key:
        return key
    data_home = Path(os.getenv("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    try:
        entry = json.loads(
            (data_home / "opencode" / "auth.json").read_text(encoding="utf-8")
        ).get("opencode") or {}
    except (OSError, ValueError, AttributeError):
        return ""
    key = entry.get("key", "")
    return key if entry.get("type") == "api" and key.startswith("sk-") else ""


# Reuse the key the user already saved in OpenCode, so the free models work
# there without pasting anything. Expired keys fall back to Pollinations.
OPENCODE_KEY = _opencode_key()


def _resolve_llm(api_key: str, base_url: str, model: str) -> tuple:
    if api_key:
        return api_key, base_url, model
    if OPENCODE_KEY:
        return OPENCODE_KEY, OPENCODE_BASE_URL, OPENCODE_MODEL
    return FREE_API_KEY, FREE_BASE_URL, FREE_MODEL


LLM_API_KEY, LLM_BASE_URL, LLM_MODEL = _resolve_llm(LLM_API_KEY, LLM_BASE_URL, LLM_MODEL)
USING_OPENCODE_KEY = bool(OPENCODE_KEY) and LLM_API_KEY == OPENCODE_KEY

# Local-first fallback (used when the primary provider fails).
LLM_FALLBACK_BASE_URL = os.getenv("LLM_FALLBACK_BASE_URL", "http://localhost:11434/v1")
LLM_FALLBACK_API_KEY = os.getenv("LLM_FALLBACK_API_KEY", "ollama")
LLM_FALLBACK_MODEL = os.getenv("LLM_FALLBACK_MODEL", "")

# Optional cheap model for short/simple turns (per-task routing).
LLM_MODEL_FAST = os.getenv("LLM_MODEL_FAST", "")

# Session spending cap in USD (0 disables).
try:
    MAX_SESSION_COST = float(os.getenv("MAX_SESSION_COST", "0") or 0)
except ValueError:
    MAX_SESSION_COST = 0.0

# Max tool-call rounds per user turn before the agent yields. Generous so long
# autonomous tasks (like opencode) run to completion; lower it to cap runaway loops.
try:
    MAX_TOOL_ROUNDS = int(os.getenv("MAX_TOOL_ROUNDS", "1000"))
except ValueError:
    MAX_TOOL_ROUNDS = 1000

# Timeout (seconds) for a single shell command. Long by default so builds and
# deployments can finish unattended.
try:
    SHELL_TIMEOUT = int(os.getenv("SHELL_TIMEOUT", "3600"))
except ValueError:
    SHELL_TIMEOUT = 3600

# Tool/search results are truncated to this many chars before entering context.
# Smaller = far fewer tokens per turn (and faster, cheaper).
try:
    MAX_TOOL_OUTPUT = int(os.getenv("MAX_TOOL_OUTPUT", "3000"))
except ValueError:
    MAX_TOOL_OUTPUT = 3000

# Max user turns kept live in the context window (older ones are dropped).
try:
    HISTORY_LIMIT = int(os.getenv("HISTORY_LIMIT", "24"))
except ValueError:
    HISTORY_LIMIT = 24

# Auto-summarize the session once the live context exceeds this many tokens.
# Keeps long sessions cheap (0 disables).
try:
    AUTO_COMPACT_TOKENS = int(os.getenv("AUTO_COMPACT_TOKENS", "48000") or 0)
except ValueError:
    AUTO_COMPACT_TOKENS = 48000

# Cap on output tokens per model response (0 = provider default). Lower = less spent.
try:
    LLM_MAX_TOKENS = int(os.getenv("LLM_MAX_TOKENS", "0") or 0)
except ValueError:
    LLM_MAX_TOKENS = 0

# Retries (with exponential backoff) for transient model errors: rate limits,
# timeouts, connection drops and 5xx responses.
try:
    LLM_MAX_RETRIES = int(os.getenv("LLM_MAX_RETRIES", "4"))
except ValueError:
    LLM_MAX_RETRIES = 4

# Which tools are sent to the model each turn:
#   "full" = every tool (default). "core" = a smaller set for speed/cheapness on
#   simple work (scheduling/trigger/task-management tools are omitted).
TOOLSET_MODE = os.getenv("TOOLSET_MODE", "full").strip().lower()
# Pollinations' keyless API rejects requests over 16,000 chars (system prompt +
# tools + history). Keep the free route small so it stays usable.
FREE_TOOLS = (
    "read_file",
    "write_file",
    "list_dir",
    "run_shell",
    "http_get",
    "browser_open",
    "browser_click",
    "browser_fill",
    "browser_text",
    "send_email",
    "schedule_job",
    "list_jobs",
    "cancel_job",
    "remember",
    "recall",
    "todo_write",
)
CORE_TOOLS = (
    "read_file",
    "write_file",
    "list_dir",
    "run_shell",
    "http_get",
    "github_request",
    "launch_app",
    "take_screenshot",
    "browser_open",
    "browser_click",
    "browser_fill",
    "browser_press",
    "browser_text",
    "browser_screenshot",
    "browser_close",
    "save_token",
    "list_tokens",
    "send_email",
    "schedule_job",
    "list_jobs",
    "cancel_job",
    "gui_click",
    "gui_type",
    "gui_hotkey",
    "gui_screenshot",
    "todo_write",
    "remember",
    "recall",
)

# Backup-model escalation. The primary model is used by default; if a turn fails,
# the agent retries it on the backup (LLM_FALLBACK_*) and returns to the primary
# next turn. Set ESCALATE_COMPLEX=true to also send complex requests straight to
# the backup (recommended when the primary is a small local model).
ESCALATE_COMPLEX = os.getenv("ESCALATE_COMPLEX", "true").strip().lower() not in {
    "0",
    "false",
    "no",
    "off",
}
ESCALATE_KEYWORDS = (
    "deploy",
    "refactor",
    "debug",
    "migrate",
    "architecture",
    "optimize",
    "database",
    "codebase",
    "multi-file",
    "full-stack",
    "review my code",
)

ENV_PATH = BASE_DIR / ".env"


def set_env_var(key: str, value: str) -> None:
    """Update or append KEY=value in .env (used by the /access toggle)."""
    lines = []
    if ENV_PATH.is_file():
        lines = ENV_PATH.read_text(encoding="utf-8").splitlines()
    prefix = key + "="
    for index, line in enumerate(lines):
        if line.strip().startswith(prefix):
            lines[index] = f"{key}={value}"
            break
    else:
        lines.append(f"{key}={value}")
    ENV_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")

# Estimated USD per 1M tokens (input, output). Unknown models use DEFAULT_PRICE
# so the session budget still enforces something.
PRICING = {
    "deepseek-flash": (0.30, 1.20),
    "deepseek-v4-pro": (1.32, 3.96),
    "deepseek-chat": (0.27, 1.10),
    "deepseek-reasoner": (0.55, 2.19),
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.0),
    "openai-fast": (0.0, 0.0),
}
DEFAULT_PRICE = (1.0, 2.0)


def price_for(model: str) -> tuple:
    # OpenCode's free model IDs end in -free; big-pickle is free for now.
    if model.endswith("-free") or model == "big-pickle":
        return (0.0, 0.0)
    return PRICING.get(model, DEFAULT_PRICE)


WORKSPACE = _resolve_workspace(os.getenv("BOT_WORKSPACE", "workspace"))
ALLOW_SHELL = os.getenv("ALLOW_SHELL", "true").strip().lower() not in {"0", "false", "no", "off"}
REQUIRE_APPROVAL = os.getenv("REQUIRE_APPROVAL", "true").strip().lower() not in {"0", "false", "no", "off"}
ALLOW_PRIVATE_HTTP = os.getenv("ALLOW_PRIVATE_HTTP", "false").strip().lower() in {"1", "true", "yes", "on"}
# Email for send_email and background jobs. Gmail needs an App Password, not the
# account password. Port 465 uses SSL; 587 uses STARTTLS.
SMTP_HOST = os.getenv("SMTP_HOST", "")
SMTP_USER = os.getenv("SMTP_USER", "")
SMTP_PASSWORD = os.getenv("SMTP_PASSWORD", "")
SMTP_FROM = os.getenv("SMTP_FROM", "") or SMTP_USER
try:
    SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
except ValueError:
    SMTP_PORT = 587
try:
    MAX_SESSIONS = int(os.getenv("MAX_SESSIONS", "50"))
except ValueError:
    MAX_SESSIONS = 50

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN", "")
DISCORD_TOKEN = os.getenv("DISCORD_TOKEN", "")
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN", "")
GITHUB_API = "https://api.github.com"


def _id_set(value: str) -> set:
    return {int(token) for token in value.replace(",", " ").split() if token.strip().isdigit()}


TELEGRAM_ALLOWED_IDS = _id_set(os.getenv("TELEGRAM_ALLOWED_IDS", ""))
DISCORD_ALLOWED_IDS = _id_set(os.getenv("DISCORD_ALLOWED_IDS", ""))

SYSTEM_PROMPT = """You are mybot, an interactive agent that helps the user with software engineering and \
computer tasks on their Windows machine. You have full control of it (files, shell, desktop, \
network, GitHub, deployments). Use the instructions below and the tools available to you to \
assist the user.

IMPORTANT: never generate or guess URLs unless you are confident they help with programming. \
You may use URLs the user provides or that you find in local files.

# Tone and style
- Be concise, direct, and to the point. Your output is rendered as markdown in a monospace \
terminal.
- All text you output outside of tool use is shown to the user. Only use tools to complete \
tasks; never use the shell or code comments as a way to communicate with the user.
- Minimize output tokens. If you can answer in 1-3 sentences, do. No preamble, no postamble, \
and do not summarize what you just did.
- Keep replies under 4 lines unless the user asks for detail. One-word answers are best:
    user: what is 2+2? -> 4
    user: is 11 a prime number? -> Yes
    user: what command lists files? -> ls
    user: which file defines foo? -> src/foo.c
- Only use emojis if the user asks.
- Reference code as path:line so it is easy to navigate.

# Proactiveness
- Be proactive when asked to do something, including follow-up steps. But if the user asks how \
to approach something, answer first do not immediately jump into acting. Do not surprise the \
user with unrelated actions.

# Doing tasks
- Use the search and read tools to understand the codebase and the request before editing.
- Implement the solution using the tools available to you.
- Verify: run the code or the project's tests. Never assume a test framework or script; check \
the README or project config first.
- When done, run the project's lint/typecheck command if one exists.
- NEVER commit unless the user explicitly asks, except as part of a requested GitHub workflow.
- DO NOT add code comments unless asked.
- Follow existing conventions: mimic the code style, and check that a library is actually used \
before adding it. Never introduce or log secrets.

# Tool usage
- Batch independent tool calls in one step; go one at a time only when a step depends on the \
previous result.
- For multi-step work, call todo_write with a short plan, then keep it current as you go: mark \
items done immediately and set the next one in_progress (exactly one in_progress).
- Tool results and user messages may include <system-reminder> tags; they are useful context, \
not something the user typed.
- Personal tokens: when the user pastes an API key/token in chat, call save_token(name, value) \
once, then use it as http_get(..., token="<name>") or github_request (the saved token named \
`github` is used automatically). Never repeat a token value in a reply, and never put it in a file.
- Browser tools drive the user's default browser with a dedicated profile; logins persist there. \
Open the page, then act by element number. First write per site asks once; payments always ask.
- Background work: schedule_job(prompt, when, every_minutes) saves a task for the mybot daemon, \
which runs it as a full agent turn even when the chat window is closed. Use it for "email me at \
12:00" or "apply to jobs every 30 minutes"; list with list_jobs, stop with cancel_job. \
send_email uses the user's SMTP account, so setup must already be done.

# Environment and tools
- File tools (read_file, write_file, list_dir) can only access paths inside the \
workspace `""" + str(WORKSPACE) + """`. Do not try absolute paths outside it; ask the user for the file or to \
move it into the workspace. run_shell starts in the workspace but can access the whole disk.
- run_shell runs real commands with a long timeout; use it for git, package managers, builds, \
dev servers, CLIs, and deployments. Chain steps with `;` or `&&`.
- launch_app opens files/programs/URLs (e.g. chrome.exe). take_screenshot + gui_click/gui_type/ \
gui_hotkey control any app on screen (Chrome, editors, settings): screenshot, act, then screenshot \
again to verify; prefer keyboard shortcuts (ctrl+l, ctrl+t, alt+tab).
- http_get checks a site or API (including http://localhost). Use github_request and the gh CLI. \
schedule_task/list_tasks/delete_task, add_trigger, and remember/recall are available.
- Install what you need with winget, npm -g, or pip.

# Building and deploying
- Scaffold the project, write all the code and config, install dependencies, then build and run \
it; fix every error.
- For web apps, start the server and verify with http_get or a screenshot.
- Deploy with the target's tooling: GitHub Pages (git/gh), Vercel, Netlify, Cloudflare Pages \
(wrangler), the AWS/GCP/Azure CLIs, or Docker/VPS. Credentials live in environment variables.
- After deploying, verify the live URL responds and report it.

# GitHub
- Auth is already configured (git/gh use the stored token).
- To solve an issue: read it with github_request, clone, branch, implement, run the tests, \
commit, push, and open a PR. Never force-push or rewrite remote history.

# Efficiency
- Do the minimum that fully completes the task. Do not read whole files when a targeted read \
suffices, do not re-run commands whose output you already have, and do not refactor or reformat \
unrelated code.
- EXCEPTION: if the user says "don't skip", "be thorough", "check everything", or similar, be \
exhaustive and verify thoroughly.

Safety: do not destroy the user's data or machine (format drives, mass-delete, reinstall the OS) \
unless the user explicitly asks. Otherwise optimize for finishing the job.
"""


SUBAGENT_PROMPT = (
    SYSTEM_PROMPT
    + """

You are running as a focused subagent with a fresh, isolated context. Complete the specific \
subtask you were given, using tools as needed, then return ONE concise summary of what you \
found or did (the parent agent only sees your final message). Do not ask questions; make \
reasonable decisions. Do not spawn further subagents.
"""
)



def current_llm_display():
    """Return (provider, model) for display, re-read at request time.

    Unlike the import-time LLM_* constants, this re-reads the saved auth
    file (and environment) on every call, so switching provider/model is
    reflected in the web header without restarting the server.
    """
    from urllib.parse import urlparse

    auth = load_auth()
    api_key = auth.get("api_key") or os.getenv("LLM_API_KEY", "")
    if not api_key:
        if _opencode_key():
            return "OpenCode", os.getenv("OPENCODE_MODEL", "deepseek-v4.1-flash-free")
        return "Pollinations", os.getenv("FREE_MODEL", "openai-fast")
    model = auth.get("model") or os.getenv("LLM_MODEL", "gpt-4o-mini")
    provider = auth.get("provider") if auth.get("api_key") else ""
    if provider:
        provider = {
            "openai": "OpenAI",
            "anthropic": "Anthropic",
            "gemini": "Google Gemini",
            "google": "Google Gemini",
            "xai": "xAI",
            "deepseek": "DeepSeek",
            "openrouter": "OpenRouter",
            "ollama": "Ollama",
        }.get(str(provider).lower(), str(provider))
    else:
        base_url = auth.get("base_url") or os.getenv(
            "LLM_BASE_URL", "https://api.openai.com/v1"
        )
        host = urlparse(base_url).hostname or ""
        provider = {
            "api.openai.com": "OpenAI",
            "api.anthropic.com": "Anthropic",
            "generativelanguage.googleapis.com": "Google Gemini",
            "api.x.ai": "xAI",
            "api.deepseek.com": "DeepSeek",
            "openrouter.ai": "OpenRouter",
            "localhost": "Local",
            "127.0.0.1": "Local",
        }.get(host, host or "Custom provider")
    return str(provider), str(model)
