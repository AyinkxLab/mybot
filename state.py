"""Crash-safe persistence for mybot's small JSON state files.

Every store (credentials, tokens, jobs, triggers, memory, sessions) used to
call ``Path.write_text`` directly. A crash mid-write, or the daemon and the UI
writing at the same time, could leave a truncated JSON file that silently
resets user state on the next read.

`write_json` writes to a temporary file in the same directory, fsyncs it, and
atomically replaces the target. `locked` serialises read-modify-write cycles
across processes (the background daemon and the chat UI both touch job files),
and `update_json` combines the two.
"""

import contextlib
import json
import os
import stat
import tempfile
from pathlib import Path


def read_json(path, default):
    """Return the parsed JSON at *path*, or *default* when missing/corrupt."""
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def atomic_write_text(path, text: str, *, private: bool = False) -> None:
    """Write *text* to *path* atomically, optionally with 0600 permissions."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        if private:
            _chmod_private(temporary)
        os.replace(temporary, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temporary)
        raise
    if private:
        _chmod_private(path)


def write_json(path, data, *, private: bool = False) -> None:
    """Serialise *data* and write it atomically to *path*."""
    atomic_write_text(
        path,
        json.dumps(data, indent=2, ensure_ascii=False) + "\n",
        private=private,
    )


def _chmod_private(path) -> None:
    # chmod is advisory on Windows, where per-user ACLs already apply.
    with contextlib.suppress(OSError):
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)


def is_private(path) -> bool:
    """True when the file is readable/writable only by its owner (POSIX)."""
    try:
        mode = os.stat(path).st_mode
    except OSError:
        return False
    return not mode & (stat.S_IRWXG | stat.S_IRWXO)


@contextlib.contextmanager
def locked(path):
    """Hold an exclusive lock for a state file (no-op semantics on failure)."""
    lock_path = Path(f"{path}.lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(lock_path, "a+b")
    try:
        if os.name == "nt":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(  # type: ignore[attr-defined]
                handle.fileno(), msvcrt.LK_LOCK, 1  # type: ignore[attr-defined]
            )
        else:
            import fcntl

            fcntl.flock(  # type: ignore[attr-defined]
                handle.fileno(), fcntl.LOCK_EX  # type: ignore[attr-defined]
            )
        yield
    finally:
        try:
            if os.name == "nt":
                import msvcrt

                handle.seek(0)
                msvcrt.locking(  # type: ignore[attr-defined]
                    handle.fileno(), msvcrt.LK_UNLCK, 1  # type: ignore[attr-defined]
                )
            else:
                import fcntl

                fcntl.flock(  # type: ignore[attr-defined]
                    handle.fileno(), fcntl.LOCK_UN  # type: ignore[attr-defined]
                )
        finally:
            handle.close()


def update_json(path, mutate, default=None):
    """Read-modify-write *path* while holding its lock.

    ``mutate(data)`` may change the list/dict in place or return a replacement.
    """
    with locked(path):
        data = read_json(path, [] if default is None else default)
        replacement = mutate(data)
        write_json(path, data if replacement is None else replacement)
        return data if replacement is None else replacement
