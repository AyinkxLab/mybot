# mybot

![mybot](docs/assets/hero.png)

**A free, open-source AI assistant for your Windows PC that actually does the work.**

No API key needed to start. mybot runs in your terminal or browser, drives real tools —
files, shell, Chrome, GitHub, email — and keeps working in the background after you close it.

![Python](https://img.shields.io/badge/python-3.10%2B-blue)
![Platform](https://img.shields.io/badge/platform-Windows-lightgrey)
![Tests](https://github.com/AyinkxLab/mybot/actions/workflows/ci.yml/badge.svg)
![License](https://img.shields.io/badge/license-MIT-green)
![Free](https://img.shields.io/badge/free%20model-no%20key%20needed-purple)

> opencode is a coding agent. mybot is a personal assistant with a whole PC to work with.

## What it can do

- **Use your real Chrome** — opens pages, reads them, clicks and types, with your logins
  kept in its own profile. New site? One approval. Payment button? Always approved by you.
- **Run your PC** — read/write files, run real commands, control any app by screenshot.
- **Work while you sleep** — schedule agent jobs ("email me at 12:00", "apply to issues every
  30 minutes") and a background daemon runs them with the UI closed.
- **Connect any model, start free** — a keyless model is built in; one command adds DeepSeek,
  OpenAI, OpenRouter, Groq, Ollama, OpenCode or llm7's 92 free models.
- **Remember and undo** — persistent sessions, saved personal tokens, and `/undo` that
  restores the files a turn changed.
- **Two interfaces** — a polished terminal UI and a local web chat, both with streaming,
  diffs and approvals. Docker deployment included.

![mybot terminal UI](docs/assets/screenshot.png)

![mybot demo](docs/assets/demo.gif)

## Why mybot

- **Local-first** — auto-falls back to local Ollama if your provider is down, routes simple
  turns to a cheap model, and blocks past a spend cap (`MAX_SESSION_COST`).
- **Background triggers** — fire on a schedule or when a file changes.
- **Sees and hears** — attach images for vision models; `/voice` transcribes locally.
- **Drives your desktop** — screenshot → think → click/type, like a computer-use agent.
- **opencode-style TUI** — home screen, sidebar with context/cost, thinking blocks, slash menu,
  command palette, themes.

## Requirements

- Python 3.10+ (tested on 3.13)
- No API key needed: a free model is built in. Add your own provider for more models.

## Setup

### Windows

```powershell
git clone https://github.com/AyinkxLab/mybot.git
cd mybot
.\install.cmd
```

`install.cmd` installs the Python dependencies, adds the repo folder to your user `PATH`, and
adds a `mybot` shortcut to your PowerShell profile. Open a new terminal, then:

```powershell
mybot
```

### Linux and macOS

Install Python 3.10 or newer, then run these commands from a terminal:

```bash
git clone https://github.com/AyinkxLab/mybot.git
cd mybot
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python tui.py
```

For browser control, run `python -m playwright install chromium` in the activated
environment before using the browser tools. On Linux, if Playwright reports
missing system libraries, use `python -m playwright install --with-deps chromium`
on a supported distribution. When returning in a new terminal, enter the
checkout and activate `.venv` again before running `python tui.py`.

Or run `chmod +x install.sh && ./install.sh` to do all of the above automatically; it also links `mybot` into `~/.local/bin`. On Kali, install `python3-venv` first if the venv step fails.

On first launch mybot works immediately with a free, keyless model (prompts are sent to
Pollinations). If you already use OpenCode on this machine, mybot reuses the key OpenCode
saved and runs OpenCode's free models (DeepSeek V4.1 Flash and friends) with no setup;
an expired OpenCode key simply falls back to Pollinations. Run `/connect` when you want
your own provider: it asks for the provider (default `deepseek`), your API key, and then
lists the models the provider actually offers for your key so you can pick one. Credentials
are saved to `.mybot_config.json` (gitignored).
The `opencode` provider exposes every free model OpenCode offers (DeepSeek V4.1 Flash,
Big Pickle, Nemotron, MiMo and more); it needs a free key from https://opencode.ai/console.
The `llm7` provider offers 92 free models (GLM, Gemini, Qwen, DeepSeek, Claude, GPT)
with a key from https://dash.llm7.io.
You can also set `LLM_API_KEY`, `LLM_BASE_URL`, and `LLM_MODEL` in a `.env` file instead —
see `.env.example`. Override the free default with `FREE_BASE_URL` / `FREE_MODEL`, or set
`OPENCODE_API_KEY` / `OPENCODE_MODEL` to pick an OpenCode key and model explicitly.

## Use it from your phone

Run the web UI on your computer and open it from the phone on the same Wi-Fi:

```bash
python web_app.py --host 0.0.0.0 --port 8800
```

The printed URL uses your computer's LAN address. Keep the `?t=` token private — it is the
password. The token is exchanged for an HttpOnly session cookie on first load, and every API
call also requires that cookie plus the per-page CSRF token.

Binding to `0.0.0.0` now requires authentication: set `WEB_AUTH_USER`/`WEB_AUTH_PASSWORD`
(or `MYBOT_ALLOW_LAN=1` if you deliberately trust the network), otherwise `web_app.py` refuses
to start.

Windows-only tools (desktop control, Task Scheduler, app launching) are unavailable on Linux. Files, shell, the agent, browser control, background jobs and the web UI all work.

## Troubleshooting

Run the built-in diagnostics before filing a bug:

```bash
mybot doctor      # or: python doctor.py
```

It checks the Python version, required and optional packages, credential-file
permissions, workspace writability, provider configuration and whether the web
port is free — without printing any secret values or making network calls.

## Running it

- **Full-screen TUI (default):** type `mybot` from any directory. The repo folder is added to
  your `PATH`; `mybot.cmd` (cmd/PowerShell), the extensionless `mybot` (Git Bash), and a
  PowerShell profile function all launch it. You can also run `python tui.py`.
- **Plain CLI:** `python main.py` (or `mybot-cli`).
- **Desktop app:** `mybot-gui.cmd` (or the desktop shortcut) opens a tkinter chat window.
- **Web browser:** `mybot-web` (or `python web_app.py`) starts a local chat server and opens
  http://127.0.0.1:8800. It only listens on localhost, and the printed URL carries a one-run
  token. `--port 8801` changes the port; `--no-browser` skips the tab.

  ![mybot web chat view](docs/assets/web-chat.png)

  Gated actions pause on an in-browser approval prompt before anything runs:

  ![mybot web approval prompt](docs/assets/web-approval.png)
- **Background daemon:** `mybot-daemon` runs scheduled jobs with no window open. The installer
  adds it to Windows startup, so it is already running after a reboot.

### Background jobs and email

Ask in chat for something to happen later and mybot saves a job for the daemon:

- "Email me a summary at 12:00" → runs at noon even if no chat window is open.
- "Apply to these jobs every 30 minutes" → repeats until you cancel it.

The daemon checks every 20 seconds and runs each job as a full agent turn, so it can use the
browser, files and tools. Say "list my jobs" or "cancel job j..." in chat to manage them
(tools `list_jobs`, `cancel_job`). Logs go to `.mybot_daemon.log`.

For `send_email`, add your mail account to `.env`:

```
SMTP_HOST=smtp.gmail.com
SMTP_PORT=587
SMTP_USER=you@gmail.com
SMTP_PASSWORD=your-16-char-app-password
```

Gmail requires an **App Password** (Google Account → Security → 2-Step Verification → App
passwords), not your normal password. Outlook: `smtp-mail.outlook.com`, port 587. Port 465
uses SSL automatically. Instead of `SMTP_PASSWORD` you can save the password once in chat
(`save_token('smtp', ...)`), though `.env` is simpler.

Jobs run while the window is closed, but only after you have approved creating them. Payments
still never happen unattended.

### TUI

Opens on an opencode-style home screen: a centered logo, a centered prompt box, the active
agent mode + model line, key hints, and a version tag. The first message switches to the chat
view:
- scrollable chat with per-role colored borders and streaming markdown
- inline tool-call rows and a per-message meta line (`▪ Build · model · 2.3s`)
- a right sidebar showing the session title, **Context** (tokens, % used, $ spent),
  **Tools**, and a live **todo** list the model keeps updated
- a bottom status line (mode · model · provider, workspace, context, cost, `ctrl+p commands`)
- an approval modal for gated actions

Keys:
`tab` agent mode · `ctrl+p` command palette · `ctrl+x` leader (`n` new, `l` sessions, `u` undo,
`r` redo, `t` theme, `m` models, `c` compact, `x` export, `q` quit) · `ctrl+t` theme ·
`ctrl+o` toggle sidebar · `ctrl+n` new session · `esc` cancel run · `ctrl+c` quit

Commands: `/connect`, `/models`, `/theme` (`/themes`), `/mode`, `/thinking`, `/details`,
`/compact` (`/summarize`), `/export`, `/sessions` (`/resume`, `/continue`), `/undo`, `/redo`,
`/new` (`/clear`), `/reset`, `/exit` (`/help` in the TUI).

Sessions persist to disk and survive restarts; `/sessions` switches between them. `/undo`
removes the last turn **and reverts files it wrote**; `/redo` restores both. Overwriting an
existing file shows a diff and asks for approval when `REQUIRE_APPROVAL=true`.

Prefixes: `!command` runs a shell command; `@path` attaches a file's contents to your message.

For models that stream reasoning (e.g. `deepseek-reasoner`), a **Thinking** block is shown and
can be toggled with `/thinking`. `/details` expands tool args/results. A spinner shows while
waiting for the first token.

Agent modes: **build** (default, full access) and **plan** (read-only; the model plans but does
not modify files or run mutating commands).

Themes (default **opencode**): `opencode`, `mybot`, `catppuccin`, `one-dark`, `matrix`,
`dracula`, `tokyo-night`, `gruvbox`, `nord`, plus Textual's built-ins. Switch with `/theme`.

The TUI is built with [Textual](https://textual.textualize.io/) (`textual` + `rich` in
`requirements.txt`). The model uses a `todo_write` tool to plan multi-step work; those items
appear in the sidebar as they change.

> This is an opencode-*style* interface, not a pixel-perfect clone of opencode's Go/Bubble Tea UI.

## Configuration (`.env`)

See `.env.example` for the full list. Highlights:

| Variable | Purpose |
|----------|---------|
| `BOT_WORKSPACE` | Root the file/shell tools may use. Default `workspace/`. |
| `REQUIRE_APPROVAL` | When `true`, pushes / PRs / GitHub writes / scheduled tasks pause for approval. |
| `ALLOW_SHELL` | Set `false` to disable shell execution entirely. |
| `GITHUB_TOKEN` | Fine-grained PAT (Contents + Issues + Pull requests) for issue solving. |
| `ALLOW_PRIVATE_HTTP` | Allow `http_get` to reach localhost/private IPs (SSRF risk). |
| `LLM_FALLBACK_*` | Local-first fallback (defaults to Ollama) used if the primary provider fails. |
| `LLM_MODEL_FAST` | Optional cheap model for short/simple turns. |
| `MAX_SESSION_COST` | Session spending cap in USD (0 = off); turns are blocked past it. |
| `TELEGRAM_ALLOWED_IDS` / `DISCORD_ALLOWED_IDS` | User IDs allowed to use the chat adapters. |

### Full-machine access

To give the bot more reach, set `BOT_WORKSPACE=C:\` and `REQUIRE_APPROVAL=false`.
This is a powerful and risky configuration and is entirely at your own discretion.

## Tools

`read_file`, `write_file`, `list_dir`, `run_shell`, `http_get`, `github_request`,
`launch_app`, `gui_click`, `gui_type`, `gui_hotkey`, `gui_screenshot`, `take_screenshot`,
`browser_open`, `browser_click`, `browser_fill`, `browser_press`, `browser_text`,
`browser_screenshot`, `browser_close`, `save_token`, `list_tokens`,
`schedule_task`, `list_tasks`, `delete_task`, `todo_write`, `remember`, `recall`,
`add_trigger`, `list_triggers`, `remove_trigger`.

## Computer use

The bot can operate your desktop. `take_screenshot` captures the screen and attaches it so the
vision model can *see* it; it then uses `gui_click` / `gui_type` / `gui_hotkey` to act.
Coordinates are read off the screenshot and mapped back to the real screen. Example:
"open Settings and turn off notifications". Needs `pyautogui`; use with care.

## Browser control

The bot can drive a real browser: open a site, read it, click and fill forms. Every page
is returned as a numbered list of links, buttons and fields, so you can say "click 4" or
let the model pick the number. Example: "go to my GitHub issues and open the newest one".

- Uses the browser Windows is set as your default (Chrome, Edge, Brave, Vivaldi, Opera); if
  none is found, installs Edge/Chrome or `playwright install chromium`. Override with
  `BROWSER_CHANNEL=msedge` (or `chrome`).
- Logs in to a dedicated profile in `.mybot_browser/`, so it keeps sessions but does not
  touch your normal browser window.
- The window is visible by default; set `BROWSER_HEADLESS=1` to hide it.
- The first click or fill on a site asks for approval; approving once covers that site for
  the session.
- **Payments always ask**, even after a site is approved, and even in "allow session" mode.

## Personal tokens

Paste a key in chat and say what it is for ("here is my Stripe key, use it for the API").
The bot saves it under a short name in `.mybot_tokens.json` (gitignored), then reuses it by
name: `http_get(..., token="stripe")`. Values are never shown again or written into replies.
Saving asks for approval the first time. The token named `github` is used automatically by
`github_request`. It lives in your user profile, which Windows restricts to your account.

## Plugins

Drop a `.py` file in `plugins/`. It may define `register(api)` to add:

```python
def register(api):
    api.register_tool("now", lambda: "2026-01-01",
                      "Current date", {"type": "object", "properties": {}, "required": []})
    api.register_command("hello", lambda text: "hi from my plugin", "greet")
    api.on("startup", lambda: api.log("loaded"))
    api.on("user_message", lambda text: None)      # also: assistant_message, turn_end
```

- **Tools** become available to the model automatically.
- **Commands** show up in the `/` menu and run with `/name args`.
- **Hooks** fire on events: `startup`, `user_message`, `assistant_message`, `turn_end`.
- `/plugins` lists installed and available plugins. See `plugins/example.py`.

### Installing plugins

A small **registry** ships with a few ready plugins (`web-search`, `clipboard`, `weather`,
`generators`). Install **by name**, from a local file, or from a raw `.py` URL.

In the TUI:
```
/plugins                      # installed + available
/install web-search           # by name
/install https://raw.githubusercontent.com/<user>/<repo>/main/myplugin.py
/enable <name>  /disable <name>
```

From a terminal (the `mybot-plugin` launcher is on your PATH):
```
mybot-plugin available
mybot-plugin search weather
mybot-plugin install web-search
mybot-plugin install .\myplugin.py
mybot-plugin list
```

The installer refuses files without a top-level `register(api)`, downloads/copies them into
`plugins/`, and activates them immediately. Add your own registry entries to
`plugin_registry.json`, or point `MYBOT_PLUGIN_REGISTRY_URL` at a remote JSON registry.

Plugins run with **full app privileges** — only install ones you trust.

## Triggers (background automation)

While `mybot` is running, a small daemon checks background triggers every 2s and runs their
command when they fire:

```
when ./src changes  -> run tests       (watch)
every 300 seconds   -> check the queue  (interval)
```

The model can create them with `add_trigger`; list them with `/triggers`. For automation when
`mybot` is *not* running, use `schedule_task` (Windows Task Scheduler) or a `.cmd` that runs
`mybot`.

## Images & voice

Reference an image (e.g. `@diagram.png`, or drag a file into the terminal) and it's attached to
your message as an `image_url` part for vision models (DeepSeek V4.1 Flash, GPT-4o, etc.).

`/voice` records 5 seconds and transcribes **locally** with Whisper, then fills the prompt.
Enable it (optional) with:
```
pip install faster-whisper sounddevice numpy
```

## Chat adapters

```powershell
python adapters\telegram_bot.py   # set TELEGRAM_TOKEN and TELEGRAM_ALLOWED_IDS
python adapters\discord_bot.py    # set DISCORD_TOKEN and DISCORD_ALLOWED_IDS
```
Discord requires the privileged **Message Content Intent** in the developer portal.
Always set the allowlists — otherwise anyone who finds the bot can run commands on
your machine.

## Safety notes

- The LLM still applies its own safety behavior; this project does not (and cannot)
  remove that.
- `run_shell` executes real commands. Keep `REQUIRE_APPROVAL=true` and a sandboxed
  `BOT_WORKSPACE` unless you fully accept the risk.
- The destructive-command gate is a best-effort blocklist, not a hard sandbox.
- Use a narrowly scoped GitHub token. Never a classic `repo`-scope token.

## Contributing

Issues and pull requests are welcome. Start with a [good first issue](https://github.com/AyinkxLab/mybot/labels/good%20first%20issue) or read [CONTRIBUTING.md](CONTRIBUTING.md) for setup, tests and the PR checklist.

Near-term roadmap: better Linux support, web UI polish, more provider presets, and deeper browser recipes.

## Contributors

Thanks to [@hub-mayank](https://github.com/hub-mayank) for the Linux and macOS setup docs.

## License

MIT — see [LICENSE](LICENSE).

### Host it yourself (Docker)

Run mybot on any server instead of your PC:

```bash
docker compose up -d --build
```

Put these in `.env` next to `docker-compose.yml`:

```
MYBOT_WEB_TOKEN=<long random string>
WEB_AUTH_USER=mybot
WEB_AUTH_PASSWORD=<strong password>
LLM_API_KEY=<your key>        # optional; free model works without it
```

Then open `http://<server>:8800/?t=<MYBOT_WEB_TOKEN>` and log in with the
username/password above. Sessions, saved tokens, jobs and browser logins live
in the `mybot-data` volume, so they survive restarts and upgrades.
