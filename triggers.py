import os
import time
from pathlib import Path

from state import read_json, update_json, write_json

BASE_DIR = Path(os.getenv("MYBOT_DATA_DIR") or Path(__file__).resolve().parent)
TRIGGERS_PATH = BASE_DIR / ".mybot_triggers.json"

_counter = {"n": 0}


def load_triggers() -> list:
    data = read_json(TRIGGERS_PATH, [])
    return data if isinstance(data, list) else []


def save_triggers(triggers: list) -> None:
    write_json(TRIGGERS_PATH, triggers)


def add_trigger(kind: str, target: str = "", command: str = "", seconds: int = 0) -> dict:
    _counter["n"] += 1
    trigger = {
        "id": f"t{int(time.time())}{_counter['n']}",
        "kind": kind,
        "target": target,
        "command": command,
        "seconds": int(seconds or 0),
        "enabled": True,
        "last": 0.0,
        "stamp": None,
        "based": False,
    }
    update_json(TRIGGERS_PATH, lambda rows: rows.append(trigger), default=[])
    return trigger


def remove_trigger(trigger_id: str) -> int:
    removed = 0

    def mutate(rows: list) -> None:
        nonlocal removed
        kept = [t for t in rows if t.get("id") != trigger_id]
        removed = len(rows) - len(kept)
        rows[:] = kept

    update_json(TRIGGERS_PATH, mutate, default=[])
    return removed


def _stamp(path: str):
    try:
        p = Path(path)
        return p.stat().st_mtime if p.exists() else None
    except Exception:
        return None


def evaluate(now: float | None = None) -> list:
    now = now if now is not None else time.time()
    triggers = load_triggers()
    fired = []
    changed = False
    for t in triggers:
        if not t.get("enabled", True):
            continue
        if t.get("kind") == "interval":
            seconds = int(t.get("seconds") or 0)
            if seconds > 0 and now - float(t.get("last") or 0) >= seconds:
                t["last"] = now
                fired.append(t)
                changed = True
        elif t.get("kind") == "watch":
            stamp = _stamp(t.get("target", ""))
            if not t.get("based"):
                t["stamp"] = stamp
                t["based"] = True
                changed = True
            elif stamp != t.get("stamp"):
                t["stamp"] = stamp
                fired.append(t)
                changed = True
    if changed:
        save_triggers(triggers)
    return fired
