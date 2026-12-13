import os
import time
from pathlib import Path

from state import read_json, update_json, write_json

BASE_DIR = Path(os.getenv("MYBOT_DATA_DIR") or Path(__file__).resolve().parent)
MEMORY_PATH = BASE_DIR / ".mybot_memory.json"
SESSIONS_PATH = BASE_DIR / ".mybot_sessions.json"
HISTORY_PATH = BASE_DIR / ".mybot_history.json"


def load_notes() -> list:
    data = read_json(MEMORY_PATH, [])
    return data if isinstance(data, list) else []


def save_notes(notes: list) -> None:
    write_json(MEMORY_PATH, notes[-500:])


def add_note(text: str) -> str:
    text = text.strip()
    if not text:
        return "Nothing to remember."
    note = {"text": text, "time": time.time()}

    def _add(notes: list) -> None:
        notes[:] = (notes + [note])[-500:]

    update_json(MEMORY_PATH, _add, default=[])
    return f"Remembered ({len(load_notes())} total)."


def search_notes(query: str = "") -> list:
    notes = load_notes()
    if not query:
        return notes
    needle = query.lower()
    return [note for note in notes if needle in note.get("text", "").lower()]


def format_notes(limit: int = 12) -> str:
    notes = load_notes()[-limit:]
    if not notes:
        return "(nothing remembered yet)"
    return "\n".join(f"- {note.get('text', '')}" for note in notes)


def load_history() -> list:
    data = read_json(HISTORY_PATH, [])
    return [str(item) for item in data] if isinstance(data, list) else []


def save_history(history: list) -> None:
    write_json(HISTORY_PATH, history[-500:])


def save_sessions(sessions: list) -> None:
    write_json(SESSIONS_PATH, sessions)


def load_sessions() -> list:
    data = read_json(SESSIONS_PATH, [])
    return data if isinstance(data, list) else []
