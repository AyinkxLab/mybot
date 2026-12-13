import pytest

import os

import doctor


def test_python_check():
    assert doctor.check_python().ok
    assert not doctor.check_python((3, 9, 0)).ok


def test_workspace_check(tmp_path):
    assert doctor.check_workspace(tmp_path / "ws").ok


def test_config_check_flags_world_readable_file(tmp_path):
    if os.name == "nt":
        pytest.skip("POSIX mode-bit semantics")
    config = tmp_path / "config.json"
    config.write_text("{}", encoding="utf-8")
    os.chmod(config, 0o644)
    check = doctor.check_config(config)
    assert not check.ok
    assert "other users" in check.detail
    os.chmod(config, 0o600)
    assert doctor.check_config(config).ok


def test_windows_acl_branch_is_not_a_tautology(tmp_path):
    path = tmp_path / "config.json"
    path.write_text("{}", encoding="utf-8")
    # Owner-only and world-readable ACLs must be distinguishable on Windows too.
    assert doctor.is_owner_only(path, platform="nt", acl_reader=lambda _: True)
    assert not doctor.is_owner_only(path, platform="nt", acl_reader=lambda _: False)
    # icacls unavailable -> fail closed, not "assume private".
    assert not doctor.is_owner_only(path, platform="nt", acl_reader=lambda _: None)


def test_windows_acl_parser_flags_broad_grants(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    path.write_text("{}", encoding="utf-8")

    class Result:
        def __init__(self, text, code=0):
            self.stdout = text
            self.returncode = code

    monkeypatch.setattr(
        doctor.subprocess,
        "run",
        lambda *a, **k: Result("NT AUTHORITY\\SYSTEM:(F)\nBUILTIN\\Users:(RX)\n"),
    )
    assert doctor._windows_acl_is_private(path) is False

    monkeypatch.setattr(
        doctor.subprocess,
        "run",
        lambda *a, **k: Result("DESKTOP\\me:(F)\nNT AUTHORITY\\SYSTEM:(F)\n"),
    )
    assert doctor._windows_acl_is_private(path) is True


def test_config_check_missing_is_not_a_failure(tmp_path):
    check = doctor.check_config(tmp_path / "missing.json")
    assert check.ok and not check.required


def test_run_checks_reports_required_and_optional(tmp_path):
    checks = doctor.run_checks(workspace=tmp_path / "ws", port=0)
    names = {check.name for check in checks}
    assert "python" in names and "workspace" in names and "provider" in names
    assert any(not check.required for check in checks)


def test_config_check_passes_for_owner_only_file(tmp_path):
    config = tmp_path / "config.json"
    config.write_text("{}", encoding="utf-8")
    os.chmod(config, 0o600)
    check = doctor.check_config(config)
    assert check.ok
    assert "readable" in check.detail


def test_port_check_detects_a_listening_port():
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        port = server.getsockname()[1]
        check = doctor.check_port("127.0.0.1", port)
        assert not check.ok
        assert "in use" in check.detail
