"""Scheduled agent jobs the background daemon runs while the UI is closed."""

import json
import os
import re
import time
from datetime import datetime
from pathlib import Path

BASE_DIR = Path(os.getenv("MYBOT_DATA_DIR") or Path(__file__).resolve().parent)
JOBS_PATH = BASE_DIR / ".mybot_jobs.json"


def load_jobs(path: Path | None = None) -> list:
    path = path or JOBS_PATH
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(data, list):
        return []
    return [job for job in data if isinstance(job, dict)]


def save_jobs(jobs: list, path: Path | None = None) -> None:
    (path or JOBS_PATH).write_text(json.dumps(jobs, indent=2), encoding="utf-8")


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
    jobs = load_jobs(path)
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
    jobs.append(job)
    save_jobs(jobs, path)
    return job


def due_jobs(now: float | None = None) -> list:
    now = time.time() if now is None else now
    return [
        job
        for job in load_jobs()
        if job.get("enabled", True) and float(job.get("next") or 0) <= now
    ]


def finish_job(job_id: str, result: str) -> bool:
    """Record the run; repeating jobs move to the next slot, one-shots are removed."""
    jobs = load_jobs()
    for job in jobs:
        if job.get("id") != job_id:
            continue
        job["last"] = time.time()
        job["runs"] = int(job.get("runs") or 0) + 1
        job["last_result"] = (result or "")[:1000]
        every = int(job.get("every") or 0)
        if every > 0:
            job["next"] = time.time() + every
        else:
            jobs.remove(job)
        save_jobs(jobs)
        return True
    return False
