import json
import os
import sys
import threading
from pathlib import Path

import pytest

import auth
import state


def test_write_json_is_atomic_and_leaves_no_temp_files(tmp_path):
    target = tmp_path / "state.json"
    state.write_json(target, {"a": 1})
    assert json.loads(target.read_text(encoding="utf-8")) == {"a": 1}
    assert [p.name for p in tmp_path.iterdir() if p.name.startswith(".")] == []


def test_read_json_falls_back_on_corrupt_state(tmp_path):
    target = tmp_path / "broken.json"
    target.write_text("{not json", encoding="utf-8")
    assert state.read_json(target, []) == []
    assert state.read_json(tmp_path / "missing.json", None) is None


def test_private_files_are_owner_only(tmp_path):
    target = tmp_path / "secret.json"
    state.write_json(target, {"key": "value"}, private=True)
    if os.name == "nt":
        pytest.skip("POSIX permission bits are not enforced on Windows")
    assert state.is_private(target)
    assert (target.stat().st_mode & 0o777) == 0o600


def test_update_json_serialises_concurrent_writers(tmp_path):
    target = tmp_path / "counter.json"
    state.write_json(target, {"n": 0})
    threads = []

    def bump():
        for _ in range(25):
            state.update_json(
                target, lambda data: data.__setitem__("n", data["n"] + 1), default={"n": 0}
            )

    for _ in range(8):
        thread = threading.Thread(target=bump)
        threads.append(thread)
        thread.start()
    for thread in threads:
        thread.join()

    assert json.loads(target.read_text(encoding="utf-8"))["n"] == 200


def test_save_auth_sets_owner_only_permissions(tmp_path, monkeypatch):
    monkeypatch.setattr(auth, "AUTH_PATH", tmp_path / "config.json")
    auth.save_auth({"api_key": "sk-test"})
    assert auth.load_auth() == {"api_key": "sk-test"}
    if os.name != "nt":
        assert (tmp_path / "config.json").stat().st_mode & 0o777 == 0o600


def test_jobs_and_triggers_survive_round_trip(tmp_path, monkeypatch):
    import jobs
    import triggers

    monkeypatch.setattr(jobs, "JOBS_PATH", tmp_path / "jobs.json")
    monkeypatch.setattr(triggers, "TRIGGERS_PATH", tmp_path / "triggers.json")

    job = jobs.add_job("hello", 1_000.0, every=60)
    assert jobs.finish_job(job["id"], "ok")
    assert not jobs.finish_job("missing", "nope")
    assert jobs.cancel_job(job["id"])

    trigger = triggers.add_trigger("interval", command="echo hi", seconds=5)
    assert triggers.remove_trigger(trigger["id"]) == 1
