# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and this project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Security
- Shell commands no longer inherit provider, SMTP or chat-adapter secrets. The
  child environment is an explicit allowlist (including the Windows profile
  variables gh/git/pip need), GitHub credentials are scoped to `gh`/`git`
  invocations, and the new `run_shell_argv` tool runs without a shell at all.
- The web UI exchanges its run token for an HttpOnly, SameSite=Strict session
  cookie, requires a CSRF header on API calls, sends security headers
  (no-store/no-referrer/nosniff/frame-DENY/CSP), rate-limits requests, tracks
  approvals per session, and refuses unauthenticated non-loopback binds.

### Added
- `doctor.py` / `mybot doctor`: Python, package, credential-permission,
  workspace, port and provider diagnostics with no network calls and no secrets
  printed. Credential permissions are checked with mode bits on POSIX and
  `icacls` ACLs on Windows (failing closed when unknown).
- `ARCHITECTURE.md` documenting the module map, tool invariants and a staged
  plan for splitting `tools.py`/`tui.py`.
- CI now runs on Windows and Ubuntu across Python 3.10 and 3.12, with Ruff,
  mypy and a coverage floor, plus weekly Dependabot updates.
- `SECURITY.md` (threat model and hardening checklist), `pyproject.toml`,
  `requirements-dev.txt` and pre-commit hooks.

### Changed
- Test configuration now lives in `pyproject.toml`; the repository root is on
  `sys.path` for any pytest invocation.
- JSON state (credentials, saved tokens, jobs, triggers, memory, sessions) is
  written atomically and read-modify-write cycles are locked, so a crash or a
  daemon/UI race can no longer truncate jobs or credentials. Credential and
  token files are written owner-only.
- `mybot-doctor` console script is installed alongside `mybot`.

### Fixed
- The real-browser test skips when Chromium is unavailable instead of failing.
