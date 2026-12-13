"""Scheduled agent jobs the background daemon runs while the UI is closed."""

import os
import re
import time
from datetime import datetime
from pathlib import Path

from state import read_json, update_json, write_json

BASE_DIR = Path(os.getenv("MYBOT_DATA_DIR") or Path(__file__).resolve().parent)
JOBS_PATH = BASE_DIR / ".mybot_jobs.json"


def load_jobs(path: Path | None = None) -> list:
    data = read_json(path or JOBS_PATH, [])
    if not isinstance(data, list):
        return []
    return [job for job in data if isinstance(job, dict)]


def save_jobs(jobs: list, path: Path | None = None) -> None:
    write_json(path or JOBS_PATH, jobs)


def parse_when(text: str, now: float | None = None) -> float | None:
    """Turn '+30m', '12:00', '2026-12-12 12:00' or '2026-12-12' into a timestamp."""
    text = (text or "").strip()
    now = time.time() if now is None else now
    if not text:
        return None
    match = re.fullmatch(r"\+(\d+)\s*([smhd])", text, re.IGNORECASE)
    if match:
        unit = {"s": 1, "m": 60, "h": 3600, "d": 86400}[match.group(2).lower()]
        return now + int(match.group(1)) * unit
    match = re.fullmatch(r"(\d{1,2}):(\d{2})", text)
    if match:
        hour, minute = int(match.group(1)), int(match.group(2))
        if hour > 23 or minute > 59:
            return None
        due = datetime.fromtimestamp(now).replace(
            hour=hour, minute=minute, second=0, microsecond=0
        ).timestamp()
        return due if due > now else due + 86400
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt).timestamp()
        except ValueError:
            continue
    return None


def add_job(prompt: str, next_at: float, every: int = 0, path: Path | None = None) -> dict:
    job = {
        "id": f"j{time.time_ns()}",
        "prompt": prompt,
        "next": float(next_at),
        "every": int(every or 0),
        "enabled": True,
        "runs": 0,
        "last": 0.0,
        "last_result": "",
    }
    update_json(path or JOBS_PATH, lambda jobs: jobs.append(job), default=[])
    return job


def cancel_job(job_id: str, path: Path | None = None) -> bool:
    """Remove a job under the state lock; returns False when it does not exist."""
    removed = False

    def mutate(rows: list) -> None:
        nonlocal removed
        kept = [job for job in rows if job.get("id") != job_id]
        removed = len(kept) != len(rows)
        rows[:] = kept

    update_json(path or JOBS_PATH, mutate, default=[])
    return removed


def due_jobs(now: float | None = None) -> list:
    now = time.time() if now is None else now
    return [
        job
        for job in load_jobs()
        if job.get("enabled", True) and float(job.get("next") or 0) <= now
    ]


def finish_job(job_id: str, result: str) -> bool:
    """Record the run under the state lock; repeating jobs move to the next slot."""
    found = False

    def mutate(rows: list) -> None:
        nonlocal found
        for job in rows:
            if job.get("id") != job_id:
                continue
            found = True
            job["last"] = time.time()
            job["runs"] = int(job.get("runs") or 0) + 1
            job["last_result"] = (result or "")[:1000]
            every = int(job.get("every") or 0)
            if every > 0:
                job["next"] = time.time() + every
            else:
                rows.remove(job)
            return

    update_json(JOBS_PATH, mutate, default=[])
    return found
