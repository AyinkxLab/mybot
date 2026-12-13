# Security policy

## Supported versions

| Version | Supported |
|---------|-----------|
| 0.1.x   | ✅        |

## Reporting a vulnerability

Please do **not** open a public issue. Use GitHub's private vulnerability
reporting (Security → Report a vulnerability) or email the maintainers listed
in the repository profile. We aim to acknowledge within 72 hours.

## Threat model

mybot is a **local, single-user agent**. It intentionally gives a language model
access to your machine, so the trust boundary is the model's output:

- **Shell.** `run_shell` executes with the workspace as the working directory.
  Commands that mutate remote state (for example `git push`) require approval.
  Treat the shell as equivalent to a local terminal: run mybot in a VM or
  container when the model works on untrusted input.
- **Files.** Tools are confined to `BOT_WORKSPACE`; traversal outside it is
  rejected. Turn snapshots allow `/undo`.
- **Browser.** The persistent Chrome profile can hold real sessions. Payment
  and checkout actions always require a fresh human approval and cannot be
  remembered for the session.
- **Web UI.** Binding is loopback by default. Non-loopback binds require
  `WEB_AUTH_USER`/`WEB_AUTH_PASSWORD` (or `MYBOT_ALLOW_LAN=1`). The run token is
  exchanged for an HttpOnly, SameSite=Strict cookie; API calls require that
  cookie plus a CSRF header, responses carry no-store/no-referrer/nosniff/DENY
  and a restrictive CSP, and requests are rate-limited per client.
- **Plugins.** Files under `plugins/` execute in-process with full privileges.
  Only install plugins you trust; treat them like any other local script.
- **Providers.** Prompts and tool output are sent to the configured model
  provider. Use a local provider (Ollama) for sensitive work.

## Hardening checklist

```env
REQUIRE_APPROVAL=true
ALLOW_SHELL=true          # set false for read-only deployments
ALLOW_PRIVATE_HTTP=false
MAX_SESSION_COST=1        # 0 disables the cap
MAX_TOOL_ROUNDS=40
WEB_AUTH_USER=...
WEB_AUTH_PASSWORD=...
```

Run mybot in a VM or container for untrusted tasks, and keep `.mybot_config.json`
and `.mybot_tokens.json` readable only by your user.
