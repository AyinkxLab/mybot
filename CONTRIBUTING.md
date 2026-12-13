# Contributing to mybot

Thanks for helping. Bug reports, docs fixes and small PRs are all welcome.

## Set up

```powershell
git clone https://github.com/AyinkxLab/mybot.git
cd mybot
.\install.cmd
python -m pytest -q
```

No API key is needed to run the tests or the app — the free model is built in.

## Before you open a PR

- Keep the change focused. One fix or feature per PR.
- Add or update a test when you change behaviour (`tests/`).
- Run `python -m pytest -q` and `python -m py_compile <changed files>`.
- Match the style of the file you are editing: plain functions, no new frameworks.
- Describe what changed and how you tested it.

## Good first issues

Look for the `good first issue` label. Good starting points:

- Improve docs or error messages.
- Add a provider to `auth.PROVIDERS` and a label to `MODEL_LABELS`.
- Add a small test for a tool in `tools.py`.
- Fix a UI detail in `tui.py` or `web_app.py`.

## Reporting a bug

Open an issue with your OS, Python version, what you ran, what happened, and the full error. Redact API keys and tokens.

## Security

Do not open a public issue for a security problem. Email the maintainer instead.
