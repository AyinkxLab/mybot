import os
import sys

import pytest

import tools


def test_shell_env_never_exports_provider_or_adapter_secrets(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "sk-model-secret")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-openai-secret")
    monkeypatch.setenv("SMTP_PASSWORD", "smtp-secret")
    monkeypatch.setenv("TELEGRAM_TOKEN", "telegram-secret")
    monkeypatch.setattr(tools, "GITHUB_TOKEN", "ghp_intentional")

    env = tools._shell_env()

    for secret_name in ("LLM_API_KEY", "OPENAI_API_KEY", "SMTP_PASSWORD", "TELEGRAM_TOKEN"):
        assert secret_name not in env, f"{secret_name} leaked into the shell environment"
    assert env["GIT_TERMINAL_PROMPT"] == "0"
    if "PATH" in os.environ:
        assert env["PATH"] == os.environ["PATH"]

    # GitHub credentials are scoped to the programs that need them.
    assert "GITHUB_TOKEN" not in env and "GH_TOKEN" not in env
    for program in ("gh", "git", "C:\\Program Files\\Git\\bin\\git.exe"):
        scoped = tools._shell_env([program])
        if program.lower().endswith(("gh", "git", "git.exe")):
            assert scoped["GITHUB_TOKEN"] == "ghp_intentional"


def test_shell_env_keeps_windows_profile_variables(monkeypatch):
    for name in ("APPDATA", "LOCALAPPDATA", "USERNAME", "SYSTEMDRIVE", "USERPROFILE"):
        monkeypatch.setenv(name, f"value-{name.lower()}")
    env = tools._shell_env(["git"])
    for name in ("APPDATA", "LOCALAPPDATA", "USERNAME", "SYSTEMDRIVE", "USERPROFILE"):
        assert env[name] == f"value-{name.lower()}"


def test_run_shell_argv_rejects_bad_shapes():
    assert tools.run_shell_argv("git status").startswith("ERROR")
    assert tools.run_shell_argv([]).startswith("ERROR")
    assert tools.run_shell_argv(["", "x"]).startswith("ERROR")
    assert tools.run_shell_argv(["ok", 3]).startswith("ERROR")


@pytest.mark.skipif(not tools.ALLOW_SHELL, reason="shell disabled in this environment")
def test_run_shell_argv_does_not_expand_shell_syntax():
    result = tools.run_shell_argv([sys.executable, "-c", "print('$HOME && whoami')"])
    assert "exit=0" in result
    # A shell would expand $HOME and run whoami; argv mode passes it verbatim.
    assert "$HOME && whoami" in result


@pytest.mark.skipif(not tools.ALLOW_SHELL, reason="shell disabled in this environment")
def test_run_shell_argv_hides_provider_keys(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "sk-model-secret")
    result = tools.run_shell_argv(
        [sys.executable, "-c", "import os; print(os.getenv('LLM_API_KEY'))"]
    )
    assert "exit=0" in result
    assert "sk-model-secret" not in result
    assert "None" in result


@pytest.mark.skipif(not tools.ALLOW_SHELL, reason="shell disabled in this environment")
def test_run_shell_argv_prompts_before_push(monkeypatch):
    monkeypatch.setattr(tools, "REQUIRE_APPROVAL", True)
    seen = []
    tools.set_approval_handler(lambda action: seen.append(action) or False)
    try:
        result = tools.run_shell_argv(["git", "push"])
    finally:
        tools.set_approval_handler(None)
    assert result.startswith("DENIED")
    assert seen and "git push" in seen[0]
