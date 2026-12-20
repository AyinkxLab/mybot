import json

import pytest

import agent as agent_module
import auth
import config
import tools
import triggers
from agent import Agent


def test_safe_path_stays_in_workspace(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "WORKSPACE", tmp_path)
    assert tools._safe_path("a.txt") == tmp_path / "a.txt"
    with pytest.raises(ValueError):
        tools._safe_path("../escape.txt")
    with pytest.raises(ValueError):
        tools._safe_path(str(tmp_path.parent / "escape.txt"))


def test_snapshot_round_trip(tmp_path):
    target = tmp_path / "f.txt"
    target.write_text("old", encoding="utf-8")
    tools.begin_snapshot()
    tools._record_snapshot(target)
    snapshot = tools.end_snapshot()
    assert tools.snapshot_text(snapshot) == {str(target): "old"}

    target.write_text("new", encoding="utf-8")
    assert tools.read_snapshot_files(snapshot) == {str(target): "new"}
    tools.restore_snapshot(snapshot)
    assert target.read_text(encoding="utf-8") == "old"
    tools.discard_snapshot(snapshot)

    missing = tmp_path / "missing.txt"
    tools.begin_snapshot()
    tools._record_snapshot(missing)
    snapshot = tools.end_snapshot()
    missing.write_text("created", encoding="utf-8")
    tools.restore_snapshot(snapshot)
    assert not missing.exists()
    tools.discard_snapshot(snapshot)


def test_github_url_gate():
    assert tools._github_url_ok("https://api.github.com/user")
    assert not tools._github_url_ok("https://api.github.com.evil.com/user")
    assert not tools._github_url_ok("http://api.github.com/user")
    assert not tools._github_url_ok("https://evil.com/api.github.com")


def test_trigger_interval_fires_only_when_due(tmp_path, monkeypatch):
    monkeypatch.setattr(triggers, "TRIGGERS_PATH", tmp_path / "triggers.json")
    triggers.add_trigger("interval", command="echo hi", seconds=60)
    assert triggers.evaluate(now=1000.0)
    assert not triggers.evaluate(now=1030.0)
    assert triggers.evaluate(now=1061.0)


def test_add_trigger_requires_approval(tmp_path, monkeypatch):
    monkeypatch.setattr(triggers, "TRIGGERS_PATH", tmp_path / "triggers.json")
    monkeypatch.setattr(tools, "REQUIRE_APPROVAL", True)
    monkeypatch.setattr(tools, "_ask_approval", lambda action: False)
    result = tools.add_trigger("interval", command="echo hi", seconds=5)
    assert result.startswith("DENIED")
    assert triggers.load_triggers() == []


def test_execute_tool_truncates_output(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "WORKSPACE", tmp_path)
    monkeypatch.setattr(tools, "MAX_OUTPUT", 20)
    for index in range(50):
        (tmp_path / f"file{index}.txt").write_text("", encoding="utf-8")
    assert "truncated" in tools.execute_tool("list_dir", "{}")


def test_repair_history_drops_half_finished_turn():
    agent = object.__new__(Agent)
    agent.messages = [
        {"role": "system", "content": "s"},
        {"role": "user", "content": "hi"},
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {"id": "a", "type": "function", "function": {"name": "x", "arguments": "{}"}},
                {"id": "b", "type": "function", "function": {"name": "y", "arguments": "{}"}},
            ],
        },
        {"role": "tool", "tool_call_id": "a", "content": "ok"},
    ]
    agent._repair_history()
    assert [message["role"] for message in agent.messages] == ["system", "user"]

    agent.messages = [
        {"role": "system", "content": "s"},
        {"role": "tool", "tool_call_id": "a", "content": "orphan"},
    ]
    agent._repair_history()
    assert [message["role"] for message in agent.messages] == ["system"]


def test_repair_history_keeps_complete_turn():
    agent = object.__new__(Agent)
    agent.messages = [
        {"role": "system", "content": "s"},
        {"role": "user", "content": "hi"},
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {"id": "a", "type": "function", "function": {"name": "x", "arguments": "{}"}}
            ],
        },
        {"role": "tool", "tool_call_id": "a", "content": "ok"},
    ]
    agent._repair_history()
    assert len(agent.messages) == 4


def test_budget_stops_before_a_request(monkeypatch):
    monkeypatch.setattr(agent_module, "MAX_SESSION_COST", 1.0)
    agent = object.__new__(Agent)
    agent.messages = [{"role": "system", "content": "s"}]
    agent.cost = 2.0
    with pytest.raises(RuntimeError, match="budget"):
        next(agent.respond_stream("hi"))


def test_dead_saved_key_falls_back_to_free_model(monkeypatch):
    calls = []

    def fake_run(self, client, model):
        calls.append(model)
        if len(calls) == 1:
            raise RuntimeError("AuthenticationError")
        yield {"type": "final", "text": "ok"}

    monkeypatch.setattr(Agent, "_run_turn", fake_run)
    monkeypatch.setattr(Agent, "_fallback", lambda self: (None, None))
    monkeypatch.setattr(agent_module, "MAX_SESSION_COST", 0)

    bot = object.__new__(Agent)
    bot.messages = [{"role": "system", "content": "s"}]
    bot.client = object()
    bot.model = "deepseek-flash"
    bot.cost = 0.0

    events = list(bot.respond_stream("hi"))
    assert calls == ["deepseek-flash", config.FREE_MODEL]
    assert any(event["type"] == "notice" for event in events)
    assert events[-1] == {"type": "final", "text": "ok"}


def test_unknown_model_still_has_a_price():
    assert config.price_for("some-new-model") == config.DEFAULT_PRICE
    assert config.price_for("gpt-4o") == config.PRICING["gpt-4o"]
    assert config.price_for(config.FREE_MODEL) == (0.0, 0.0)
    assert config.price_for("deepseek-v4.1-flash-free") == (0.0, 0.0)
    assert config.price_for("big-pickle") == (0.0, 0.0)


def test_opencode_free_models_are_listed():
    models = auth.PROVIDERS["opencode"]["models"]
    assert "deepseek-v4.1-flash-free" in models
    assert "big-pickle" in models
    assert all(config.price_for(m) == (0.0, 0.0) for m in models)


def test_llm7_provider_is_listed():
    provider = auth.PROVIDERS["llm7"]
    assert provider["base_url"] == "https://api.llm7.io/v1"
    assert "glm-5.3-flash" in provider["models"]
    assert auth.provider_label("llm7") == "llm7.io"


def test_free_model_used_only_without_a_key(monkeypatch):
    monkeypatch.setattr(config, "OPENCODE_KEY", "")
    assert config._resolve_llm("", "https://api.openai.com/v1", "gpt-4o") == (
        config.FREE_API_KEY,
        config.FREE_BASE_URL,
        config.FREE_MODEL,
    )
    assert config._resolve_llm("sk-test", "u", "m") == ("sk-test", "u", "m")
    assert config.LLM_BASE_URL  # module-level defaults resolve without a key


def test_opencode_key_is_read_from_opencode_auth(monkeypatch, tmp_path):
    auth_dir = tmp_path / "opencode"
    auth_dir.mkdir()
    auth_file = auth_dir / "auth.json"
    auth_file.write_text(json.dumps({"opencode": {"type": "api", "key": "sk-abc"}}))
    monkeypatch.delenv("OPENCODE_API_KEY", raising=False)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    assert config._opencode_key() == "sk-abc"

    auth_file.write_text(json.dumps({"opencode": {"type": "api", "key": "https://nope"}}))
    assert config._opencode_key() == ""
    monkeypatch.setenv("OPENCODE_API_KEY", "sk-env")
    assert config._opencode_key() == "sk-env"


def test_session_approval_skips_prompt(monkeypatch):
    tools.clear_session_approvals()
    calls = []

    def deny(action):
        calls.append(action)
        return False

    monkeypatch.setattr(tools, "_approval_handler", deny)
    assert not tools._ask_approval("run_shell: rm x")
    tools.allow_for_session("run_shell: rm x")
    assert tools._ask_approval("run_shell: rm x")
    assert calls == ["run_shell: rm x"]
    tools.clear_session_approvals()
    assert not tools._ask_approval("run_shell: rm x")

def test_command_exe_reads_quoted_path():
    import browser

    assert (
        browser._command_exe('"C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe" -- "%1"')
        == "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe"
    )
    assert browser._command_exe("firefox.exe %1") == "firefox.exe"


def test_saved_tokens_round_trip_and_use(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "TOKENS_PATH", tmp_path / "tokens.json")
    monkeypatch.setattr(tools, "REQUIRE_APPROVAL", False)

    assert tools.list_tokens() == "no saved tokens"
    assert "demo" in tools.save_token("Demo", "abcdef123456")
    assert tools.list_tokens() == "saved tokens: demo"
    assert tools.load_tokens(tools.TOKENS_PATH) == {"demo": "abcdef123456"}

    seen = {}

    class Resp:
        status_code = 200
        text = "ok"
        headers = {}

    def fake_get(url, **kwargs):
        seen["headers"] = kwargs["headers"]
        return Resp()

    monkeypatch.setattr(tools, "_host_is_internal", lambda host: False)
    monkeypatch.setattr(tools.requests, "get", fake_get)
    assert "status=200" in tools.http_get("https://example.com/x", token="demo")
    assert seen["headers"]["Authorization"] == "Bearer abcdef123456"
    assert "no saved token" in tools.http_get("https://example.com/x", token="missing")


def test_saving_a_token_needs_approval(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "TOKENS_PATH", tmp_path / "tokens.json")
    monkeypatch.setattr(tools, "REQUIRE_APPROVAL", True)
    monkeypatch.setattr(tools, "_approval_handler", lambda action: False)
    assert tools.save_token("demo", "abcdef123456").startswith("DENIED")
    assert tools.list_tokens() == "no saved tokens"


class _FakeResponse:
    def __init__(self, status_code=200, text="", headers=None):
        self.status_code = status_code
        self.text = text
        self.headers = headers or {}


def _install_fake_get(monkeypatch, responses):
    calls = []
    queue = None if callable(responses) else list(responses)

    def fake_get(url, **kwargs):
        calls.append(
            {
                "url": url,
                "headers": dict(kwargs.get("headers") or {}),
                "allow_redirects": kwargs.get("allow_redirects"),
            }
        )
        return responses(url) if queue is None else queue.pop(0)

    monkeypatch.setattr(tools.requests, "get", fake_get)
    return calls


def test_http_get_follows_redirect_on_allowed_host(monkeypatch):
    monkeypatch.setattr(tools, "ALLOW_PRIVATE_HTTP", False)
    monkeypatch.setattr(tools, "_host_is_internal", lambda host: False)
    calls = _install_fake_get(
        monkeypatch,
        [
            _FakeResponse(302, "", {"Location": "/final"}),
            _FakeResponse(200, "landing"),
        ],
    )
    result = tools.http_get("https://example.com/start")
    assert "status=200" in result
    assert "landing" in result
    assert [call["url"] for call in calls] == [
        "https://example.com/start",
        "https://example.com/final",
    ]
    assert all(call["allow_redirects"] is False for call in calls)


def test_http_get_blocks_redirect_to_private_host(monkeypatch):
    monkeypatch.setattr(tools, "ALLOW_PRIVATE_HTTP", False)
    monkeypatch.setattr(
        tools, "_host_is_internal", lambda host: host == "internal.example"
    )
    calls = _install_fake_get(
        monkeypatch,
        [_FakeResponse(302, "", {"Location": "https://internal.example/secret"})],
    )
    result = tools.http_get("https://example.com/start")
    assert "blocked redirect to an internal/loopback address" in result
    assert [call["url"] for call in calls] == ["https://example.com/start"]


def test_http_get_blocks_redirect_to_non_http_url(monkeypatch):
    monkeypatch.setattr(tools, "ALLOW_PRIVATE_HTTP", False)
    monkeypatch.setattr(tools, "_host_is_internal", lambda host: False)
    calls = _install_fake_get(
        monkeypatch,
        [_FakeResponse(302, "", {"Location": "ftp://example.com/file"})],
    )
    result = tools.http_get("https://example.com/start")
    assert "redirect to a non-http(s) URL blocked" in result
    assert len(calls) == 1


def test_http_get_gives_up_after_too_many_redirects(monkeypatch):
    monkeypatch.setattr(tools, "ALLOW_PRIVATE_HTTP", False)
    monkeypatch.setattr(tools, "_host_is_internal", lambda host: False)
    calls = _install_fake_get(
        monkeypatch,
        lambda url: _FakeResponse(302, "", {"Location": "/loop"}),
    )
    result = tools.http_get("https://example.com/loop")
    assert result == "ERROR: too many redirects"
    assert len(calls) == 4
    assert all(call["url"] == "https://example.com/loop" for call in calls)


def test_http_get_redirect_without_location_gives_up(monkeypatch):
    monkeypatch.setattr(tools, "ALLOW_PRIVATE_HTTP", False)
    monkeypatch.setattr(tools, "_host_is_internal", lambda host: False)
    calls = _install_fake_get(monkeypatch, [_FakeResponse(302, "")])
    result = tools.http_get("https://example.com/start")
    assert result == "ERROR: too many redirects"
    assert len(calls) == 1


def test_http_get_blocks_private_initial_host(monkeypatch):
    monkeypatch.setattr(tools, "ALLOW_PRIVATE_HTTP", False)
    monkeypatch.setattr(
        tools,
        "_host_is_internal",
        lambda host: host in {"localhost", "internal.example"},
    )
    calls = _install_fake_get(monkeypatch, [_FakeResponse(200, "ok")])
    result = tools.http_get("http://localhost:8800/admin")
    assert "blocked internal/loopback address" in result
    assert calls == []


def test_http_get_allows_private_host_when_explicitly_allowed(monkeypatch):
    monkeypatch.setattr(tools, "ALLOW_PRIVATE_HTTP", True)
    monkeypatch.setattr(tools, "_host_is_internal", lambda host: True)
    calls = _install_fake_get(monkeypatch, [_FakeResponse(200, "ok")])
    result = tools.http_get("http://localhost:8800/admin")
    assert "status=200" in result
    assert "ok" in result
    assert len(calls) == 1


def test_http_get_drops_authorization_when_redirect_changes_host(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(tools, "TOKENS_PATH", tmp_path / "tokens.json")
    monkeypatch.setattr(tools, "REQUIRE_APPROVAL", False)
    monkeypatch.setattr(tools, "ALLOW_PRIVATE_HTTP", False)
    monkeypatch.setattr(tools, "_host_is_internal", lambda host: False)
    assert "demo" in tools.save_token("Demo", "abcdef123456")
    calls = _install_fake_get(
        monkeypatch,
        [
            _FakeResponse(302, "", {"Location": "https://other.example/final"}),
            _FakeResponse(200, "ok"),
        ],
    )
    result = tools.http_get("https://example.com/start", token="demo")
    assert "status=200" in result
    assert calls[0]["headers"]["Authorization"] == "Bearer abcdef123456"
    assert calls[1]["url"] == "https://other.example/final"
    assert "Authorization" not in calls[1]["headers"]


def test_http_get_keeps_authorization_on_same_host_redirect(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "TOKENS_PATH", tmp_path / "tokens.json")
    monkeypatch.setattr(tools, "REQUIRE_APPROVAL", False)
    monkeypatch.setattr(tools, "ALLOW_PRIVATE_HTTP", False)
    monkeypatch.setattr(tools, "_host_is_internal", lambda host: False)
    assert "demo" in tools.save_token("Demo", "abcdef123456")
    calls = _install_fake_get(
        monkeypatch,
        [
            _FakeResponse(302, "", {"Location": "/final"}),
            _FakeResponse(200, "ok"),
        ],
    )
    result = tools.http_get("https://example.com/start", token="demo")
    assert "status=200" in result
    assert calls[0]["headers"]["Authorization"] == "Bearer abcdef123456"
    assert calls[1]["headers"]["Authorization"] == "Bearer abcdef123456"


def test_http_get_unknown_saved_token_errors_without_request(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "TOKENS_PATH", tmp_path / "tokens.json")
    monkeypatch.setattr(tools, "ALLOW_PRIVATE_HTTP", False)
    monkeypatch.setattr(tools, "_host_is_internal", lambda host: False)
    calls = _install_fake_get(monkeypatch, [_FakeResponse(200, "ok")])
    result = tools.http_get("https://example.com/x", token="missing")
    assert result == "ERROR: no saved token named 'missing'. Use save_token first."
    assert calls == []
