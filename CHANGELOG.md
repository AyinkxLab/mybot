# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and this project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added
- CI now runs on Windows and Ubuntu across Python 3.10 and 3.12, with Ruff,
  mypy and a coverage floor, plus weekly Dependabot updates.
- `SECURITY.md` (threat model and hardening checklist) and this changelog.
- `pyproject.toml`, `requirements-dev.txt` and pre-commit hooks.

### Changed
- Test configuration now lives in `pyproject.toml`; the repository root is on
  `sys.path` for any pytest invocation.

### Fixed
- The real-browser test skips when Chromium is unavailable instead of failing.
