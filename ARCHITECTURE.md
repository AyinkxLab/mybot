# Architecture

mybot is a single-process Python agent with several front ends (terminal UI,
local web chat, background daemon, Chat adapters) that share one tool layer.

```
        tui.py ─┐
     web_app.py ─┼──> agent.py ──> tools.py ──> config.py / auth.py
      daemon.py ─┤         │            │
 adapters/*.py ──┘         │            ├──> browser.py   (Playwright, one worker thread)
                           │            ├──> jobs.py      (scheduled prompts)
                           │            └──> triggers.py  (file/interval events)
                           └──> memory.py (notes, history, sessions)
```

## Module map

| Module | Responsibility | Notes |
|--------|----------------|-------|
| `agent.py` | Provider client, streaming, tool loop, fallback, budget | One `Agent` per conversation; `messages` is the state |
| `tools.py` | All built-in tools + dispatch specs | Grows by appending a function, a spec and a `_DISPATCH` entry |
| `config.py` | Env/`.env` parsing, provider resolution, constants | Import-time; reload requires a process restart |
| `auth.py` | `/connect` flow, credential storage | Uses `state.write_json(..., private=True)` |
| `state.py` | Atomic JSON writes, file locks, read-modify-write | Shared by all stores |
| `jobs.py` / `daemon.py` | Scheduled jobs vs. the runner loop | Writes are lock-protected |
| `triggers.py` | File/interval triggers | Same persistence rules as jobs |
| `browser.py` | Persistent Chrome profile, inspection, click/fill | All calls serialized through one worker thread |
| `plugin_loader.py` | In-process plugin discovery under `plugins/` | Plugins run with full privileges |
| `tui.py` | Textual app, screens and widgets | Largest module; see the split plan below |
| `web_app.py` | Stdlib HTTP server, SSE streaming, approvals | Cookie + CSRF auth, per-session gates |

## Invariants

1. **Tool output is untrusted.** Every tool returns a truncated string; the agent
   never executes tool output.
2. **Files stay in `BOT_WORKSPACE`.** `_safe_path` resolves symlinks before the
   containment check.
3. **State is written atomically.** Never call `Path.write_text` on a JSON store;
   use `state.write_json` / `state.update_json`.
4. **Secrets stay in-process.** Shell children get the allowlisted environment
   only (`GITHUB_TOKEN` is the documented exception).
5. **Approvals are per action class.** Mutating shell/GitHub actions and every
   payment click require a human; payments cannot be remembered for a session.

## Planned split (mechanical, no behaviour change)

`tools.py` (≈1.4k lines) and `tui.py` (≈2.6k lines) are the two maintenance
hot spots. Suggested sequence, one PR each, with the CI gate already in place:

1. `mybot/tools/` package — `files.py`, `shell.py`, `web.py`, `github.py`,
   `desktop.py`, `browser.py`, `jobs.py`, `tokens.py`, `memory.py`, `uploads.py`.
   Keep `tools.py` as a thin facade that re-exports names so existing
   `import tools` callers (TUI, web, tests) do not change.
2. `mybot/ui/` package — move `Session`, the views (`MessageView`, `ToolView`,
   `ThinkingView`, `Sidebar`) and the modal screens out of `tui.py`; leave
   `MybotApp` plus `main()` behind.
3. Extract shared helpers (`_safe_path`, `_truncate`, approval plumbing) into
   `mybot/runtime.py` and inject them instead of importing module globals; this
   removes the monkeypatching that the tests currently need.

Each step should keep the public names stable for one release before removing
the facade.
