"""Environment diagnostics for mybot.

Run `python doctor.py` (or `mybot doctor` once installed) before filing a bug:
it reports the Python version, required/optional packages, credential file
permissions, workspace writability, provider configuration and whether the web
port is free. It performs no network calls and never prints secret values.
"""

from __future__ import annotations

import importlib.util
import os
import socket
import stat
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

MINIMUM_PYTHON = (3, 10)

REQUIRED_MODULES = {
    "openai": "LLM provider client",
    "dotenv": ".env loading",
    "requests": "HTTP and GitHub tools",
}
INSTALL_HINTS = {
    "PIL": "Pillow",
    "telegram": "python-telegram-bot",
    "discord": "discord.py",
}
OPTIONAL_MODULES = {
    "playwright": "browser tools (python -m playwright install chromium)",
    "pyautogui": "desktop control tools",
    "textual": "terminal UI",
    "PIL": "screenshots and vision attachments",
    "telegram": "Telegram adapter",
    "discord": "Discord adapter",
}


@dataclass
class Check:
    name: str
    ok: bool
    detail: str
    hint: str = ""
    required: bool = True

    @property
    def status(self) -> str:
        if self.ok:
            return "ok"
        return "FAIL" if self.required else "warn"


def check_python(version: tuple[int, ...] | None = None) -> Check:
    current = version or sys.version_info[:3]
    ok = tuple(current[:2]) >= MINIMUM_PYTHON
    return Check(
        "python",
        ok,
        f"{'.'.join(str(part) for part in current)} (need >={'.'.join(map(str, MINIMUM_PYTHON))})",
        "Install Python 3.10 or newer.",
    )


def check_modules(modules: dict[str, str], required: bool) -> list[Check]:
    checks = []
    for name, purpose in modules.items():
        found = importlib.util.find_spec(name) is not None
        checks.append(
            Check(
                f"module:{name}",
                found,
                purpose if found else f"missing — {purpose}",
                f"pip install {INSTALL_HINTS.get(name, name)}",
                required=required,
            )
        )
    return checks


# ACL entries that make a file readable by people other than its owner.
WINDOWS_BROAD_ACL_MARKERS = (
    "everyone:",
    "builtin\\users:",
    "authenticated users:",
    "nt authority\\authenticated users:",
)


def _windows_acl_is_private(path: Path) -> bool | None:
    """Ask icacls whether any non-owner principal can read the file.

    Returns None when icacls is unavailable, so callers can report "unknown"
    instead of silently treating the file as private.
    """
    try:
        result = subprocess.run(
            ["icacls", str(path)],
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    acl = result.stdout.lower()
    return not any(marker in acl for marker in WINDOWS_BROAD_ACL_MARKERS)


def is_owner_only(path: Path, *, platform: str | None = None, acl_reader=None) -> bool:
    """True when only the owner can read/write *path*.

    POSIX uses the mode bits; Windows asks icacls (the mode bits there only
    carry the read-only flag). Tests inject both the platform and the ACL reader
    so the Windows branch is exercised on every OS.
    """
    platform = platform or os.name
    if platform != "nt":
        try:
            mode = os.stat(path).st_mode
        except OSError:
            return False
        return not mode & (stat.S_IRWXG | stat.S_IRWXO)
    reader = acl_reader or _windows_acl_is_private
    return bool(reader(path))


def check_config(path: Path) -> Check:
    if not path.exists():
        return Check(
            "config",
            True,
            "not configured yet (the keyless free model still works)",
            "Run /connect to add a provider key.",
            required=False,
        )
    if not os.access(path, os.R_OK):
        return Check("config", False, f"{path} is not readable", "chmod 600 the file or delete it.")
    if is_owner_only(path):
        return Check("config", True, f"{path} is readable and owner-only", required=False)
    return Check(
        "config",
        False,
        f"{path} is readable by other users",
        "Restrict the file to your account (chmod 600 on POSIX; remove inherited "
        "Everyone/Users read access on Windows) and re-run doctor.",
        required=False,
    )


def check_workspace(path: Path) -> Check:
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".mybot_write_test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return Check("workspace", True, f"{path} is writable")
    except OSError as exc:
        return Check("workspace", False, f"{path} is not writable: {exc}", "Set BOT_WORKSPACE to a writable directory.")


def check_port(host: str, port: int, timeout: float = 0.25) -> Check:
    """Report whether something is already listening on host:port.

    A connect() probe is used because bind() alone is unreliable on Windows,
    where SO_REUSEADDR (or default semantics) can make an occupied port look
    free. Port 0 always means "pick any free port".
    """
    if port != 0:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.settimeout(timeout)
            if probe.connect_ex((host, port)) == 0:
                return Check(
                    f"port:{port}",
                    False,
                    f"{host}:{port} is already in use",
                    "Use --port to pick another port.",
                    required=False,
                )
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind((host, port))
        return Check(f"port:{port}", True, f"{host}:{port} is free", required=False)
    except OSError as exc:
        return Check(
            f"port:{port}",
            False,
            f"{host}:{port} is busy ({exc})",
            "Use --port to pick another port.",
            required=False,
        )


def check_provider() -> Check:
    try:
        from config import LLM_BASE_URL, LLM_MODEL
    except Exception as exc:  # noqa: BLE001  # pragma: no cover - defensive, config is local
        return Check("provider", False, f"could not load config: {exc}", required=False)
    return Check(
        "provider",
        True,
        f"model={LLM_MODEL} endpoint={LLM_BASE_URL}",
        "Use /connect to change provider.",
        required=False,
    )


def run_checks(workspace: Path | None = None, port: int = 8800) -> list[Check]:
    checks = [check_python()]
    checks.extend(check_modules(REQUIRED_MODULES, required=True))
    checks.extend(check_modules(OPTIONAL_MODULES, required=False))

    # The credential path lives in auth.py; the workspace is resolved by config.
    # Import lazily so `doctor.py` still works when a dependency is missing, and
    # never fall back to a relative path that would create a stray workspace/.
    try:
        from auth import AUTH_PATH

        checks.append(check_config(Path(AUTH_PATH)))
    except Exception as exc:  # noqa: BLE001 - reported as a check, not a crash
        checks.append(
            Check("config", False, f"could not import auth: {exc}", required=False)
        )
    try:
        from config import WORKSPACE

        checks.append(check_workspace(Path(workspace or WORKSPACE)))
    except Exception as exc:  # noqa: BLE001 - reported as a check, not a crash
        checks.append(
            Check("workspace", False, f"could not import config: {exc}", required=False)
        )

    checks.append(check_port("127.0.0.1", port))
    checks.append(check_provider())
    return checks


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    port = 8800
    for index, arg in enumerate(argv):
        if arg == "--port" and index + 1 < len(argv):
            try:
                port = int(argv[index + 1])
            except ValueError:
                print(f"Invalid --port value: {argv[index + 1]}")
                return 2
    checks = run_checks(port=port)
    width = max(len(check.name) for check in checks)
    for check in checks:
        print(f"{check.status:4}  {check.name:<{width}}  {check.detail}")
        if not check.ok and check.hint:
            print(f"      hint: {check.hint}")
    failed = [check for check in checks if not check.ok and check.required]
    print()
    print("All required checks passed." if not failed else f"{len(failed)} required check(s) failed.")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
