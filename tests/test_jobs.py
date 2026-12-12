import smtplib
from datetime import datetime

import jobs
import tools


def test_parse_when_formats(monkeypatch):
    now = datetime(2026, 12, 12, 10, 0).timestamp()
    assert jobs.parse_when("+30m", now) == now + 1800
    assert jobs.parse_when("+2h", now) == now + 7200
    noon = datetime(2026, 12, 12, 12, 0).timestamp()
    assert jobs.parse_when("12:00", now) == noon
    assert jobs.parse_when("12:00", noon + 1) == noon + 86400
    assert jobs.parse_when("2026-12-13 09:30", now) == datetime(2026, 12, 13, 9, 30).timestamp()
    assert jobs.parse_when("not a time", now) is None


def test_jobs_run_once_or_repeat(tmp_path, monkeypatch):
    monkeypatch.setattr(jobs, "JOBS_PATH", tmp_path / "jobs.json")
    now = 1_000_000.0
    once = jobs.add_job("one shot", now - 1)
    repeat = jobs.add_job("again", now - 1, every=60)
    assert {j["id"] for j in jobs.due_jobs(now)} == {once["id"], repeat["id"]}

    jobs.finish_job(once["id"], "done")
    assert [j["id"] for j in jobs.load_jobs()] == [repeat["id"]]

    jobs.finish_job(repeat["id"], "done again")
    remaining = jobs.load_jobs()[0]
    assert remaining["runs"] == 1
    assert remaining["last_result"] == "done again"
    assert remaining["next"] > now
    assert jobs.due_jobs(now) == []


def test_schedule_list_and_cancel_job(tmp_path, monkeypatch):
    monkeypatch.setattr(jobs, "JOBS_PATH", tmp_path / "jobs.json")
    monkeypatch.setattr(tools, "REQUIRE_APPROVAL", True)
    asked = []
    tools.set_approval_handler(lambda action: asked.append(action) or True)
    try:
        message = tools.schedule_job("email the report", when="+5m")
        assert "Scheduled" in message
        assert asked and "email the report" in asked[0]
        listing = tools.list_jobs()
        job_id = listing.split()[0]
        assert "email the report" in listing
        assert "Cancelled" in tools.cancel_job(job_id)
        assert tools.list_jobs() == "No background jobs."
    finally:
        tools.set_approval_handler(None)


def test_schedule_job_can_be_denied(tmp_path, monkeypatch):
    monkeypatch.setattr(jobs, "JOBS_PATH", tmp_path / "jobs.json")
    monkeypatch.setattr(tools, "REQUIRE_APPROVAL", True)
    tools.set_approval_handler(lambda action: False)
    try:
        assert "DENIED" in tools.schedule_job("do something", when="+5m")
        assert jobs.load_jobs() == []
    finally:
        tools.set_approval_handler(None)


def test_send_email_without_setup_explains_config():
    assert "ERROR" in tools.send_email("me@example.com", "hi", "body")


def test_send_email_uses_smtp(monkeypatch):
    sent = []

    class FakeSMTP:
        def __init__(self, host, port, timeout=30):
            self.host, self.port = host, port

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def starttls(self, context=None):
            pass

        def login(self, user, password):
            sent.append(("login", user, password))

        def send_message(self, message, from_addr=None, to_addrs=None):
            sent.append((str(message["Subject"]), message.get_content(), from_addr, to_addrs))

    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(tools, "SMTP_HOST", "smtp.example.com")
    monkeypatch.setattr(tools, "SMTP_PORT", 587)
    monkeypatch.setattr(tools, "SMTP_USER", "me@example.com")
    monkeypatch.setattr(tools, "SMTP_PASSWORD", "secret")
    monkeypatch.setattr(tools, "SMTP_FROM", "me@example.com")

    result = tools.send_email("you@example.com", "Hello", "Body text")

    assert result == "Email sent to you@example.com."
    assert ("login", "me@example.com", "secret") in sent
    subject, body, from_addr, to_addrs = sent[-1]
    assert subject == "Hello"
    assert "Body text" in body
    assert to_addrs == ["you@example.com"]

def test_free_route_fits_the_keyless_limit():
    import json

    import agent
    import config

    specs = [s for s in tools.all_tool_specs() if s["function"]["name"] in config.FREE_TOOLS]
    baseline = len(config.SYSTEM_PROMPT) + len(json.dumps(specs))
    assert baseline + 4000 < 16000

    fake = object.__new__(agent.Agent)
    fake.messages = [{"role": "system", "content": "s"}]
    for i in range(20):
        fake.messages.append({"role": "user", "content": "x" * 500})
        fake.messages.append({"role": "assistant", "content": "y" * 500})
    trimmed = fake._free_history()
    assert trimmed[0]["role"] == "system"
    assert trimmed[1]["role"] == "user"
    assert len(json.dumps(trimmed)) <= 4600
