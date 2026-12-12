"""Run scheduled agent jobs in the background while the chat UI is closed.

Start it with `mybot-daemon` (or the Startup shortcut the installer adds). It
checks for due jobs every 20 seconds, runs each as one agent turn, and logs to
.mybot_daemon.log.
"""

import sys
import time
import traceback
from pathlib import Path

import jobs
import tools
from agent import Agent

LOG_PATH = Path(__file__).resolve().parent / ".mybot_daemon.log"
POLL_SECONDS = 20


def log(message: str) -> None:
    line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {message}"
    print(line, flush=True)
    try:
        with LOG_PATH.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    except OSError:
        pass


def approve(action: str) -> bool:
    # A job was approved when the user scheduled it; payments still need a human.
    return not str(action).upper().startswith("PAYMENT:")


def run_job(job: dict) -> str:
    prompt = (
        "You are mybot running a scheduled background job with no user watching. "
        "Do the task now with your tools, then reply with one short line for the log. "
        "Task: " + str(job.get("prompt"))
    )
    return Agent().respond(prompt)


def run_due() -> int:
    count = 0
    for job in jobs.due_jobs():
        count += 1
        log(f"job {job.get('id')}: {job.get('prompt')}")
        try:
            result = run_job(job)
        except Exception as exc:
            traceback.print_exc()
            result = f"ERROR: {exc}"
        log(f"job {job.get('id')} done: {str(result)[:300]}")
        jobs.finish_job(job.get("id", ""), result)
    return count


def main() -> None:
    tools.set_approval_handler(approve)
    if "--once" in sys.argv:
        run_due()
        return
    log("mybot daemon started")
    while True:
        try:
            run_due()
        except Exception:
            traceback.print_exc()
        time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    main()
