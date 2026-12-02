"""Job folders: how the MCP server hands work to Frames Capability Host.

A job is a folder under `jobs_root()` named by a random ID. The server writes
`job.json` and an initial `status.json`, asks the host to `start` it, then reads
`status.json` and `result.json` as the host's runner updates them. The same ID
is the MCP task ID, so a new server process can answer `tasks/get` for a job
an earlier one started. See host/PROTOCOL.md.
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import secrets
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from . import host_client
from .paths import ensure_private_dir, jobs_root

JOB_VERSION = 1
JOB_ID = re.compile(r"^[A-Za-z0-9_-]{16,64}$")
TERMINAL = frozenset({"completed", "failed", "cancelled"})
# The host removes job folders 48 hours after their last status change.
JOB_TTL_MS = 48 * 60 * 60 * 1000


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass(frozen=True)
class Job:
    id: str
    dir: Path

    @property
    def inputs_dir(self) -> Path:
        return self.dir / "in"


def create() -> Job:
    """A new, empty job folder with a `working` status."""
    root = ensure_private_dir(jobs_root())
    job_id = secrets.token_urlsafe(24)
    folder = root / job_id
    folder.mkdir(mode=0o700)
    timestamp = now()
    _write_json(folder / "status.json", {"status": "working", "statusMessage": "Queued",
                                         "createdAt": timestamp, "lastUpdatedAt": timestamp})
    return Job(job_id, folder)


def stage_path(job: Job, index: int, name: str) -> Path:
    """Where an uploaded file waits inside the job: `in/<index>/<name>`."""
    folder = job.inputs_dir / str(index)
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    return folder / name


def write_client(job: Job, **fields: Any) -> None:
    """What the tools/call that made this job declared, for answering its later tasks/get."""
    _write_json(job.dir / "client.json", fields)


def read_client(job_id: str) -> dict[str, Any]:
    folder = folder_for(job_id)
    try:
        value = json.loads((folder / "client.json").read_text(encoding="utf-8")) if folder else {}
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def write_spec(job: Job, command: str, *, inputs: list[str] | None = None, options: dict[str, Any] | None = None,
               destination: dict[str, Any] | None = None, previews: bool = True) -> None:
    _write_json(job.dir / "job.json", {
        "version": JOB_VERSION,
        "command": command,
        "inputs": list(inputs or []),
        "options": {key: value for key, value in (options or {}).items() if value is not None},
        "destination": destination or {"mode": "job"},
        "previews": previews,
    })


def start(job: Job) -> None:
    try:
        host_client.call("start", jobId=job.id)
    except Exception as error:
        mark(job.id, status="failed", statusMessage=str(error),
             error={"code": -32603, "message": str(error)})
        raise


def folder_for(job_id: str) -> Path | None:
    """The job's folder, or None for an ID that is malformed or unknown."""
    if not isinstance(job_id, str) or not JOB_ID.fullmatch(job_id):
        return None
    folder = jobs_root() / job_id
    try:
        if folder.is_symlink() or not folder.is_dir():
            return None
    except OSError:
        return None
    return folder


def read_status(job_id: str) -> dict[str, Any] | None:
    folder = folder_for(job_id)
    if folder is None:
        return None
    try:
        value = json.loads((folder / "status.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def read_result(job_id: str) -> dict[str, Any] | None:
    folder = folder_for(job_id)
    if folder is None:
        return None
    try:
        value = json.loads((folder / "result.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def mark(job_id: str, **fields: Any) -> None:
    """Apply a status change under the job's lock, unless the status is terminal."""
    folder = folder_for(job_id)
    if folder is None:
        return
    with open(folder / "status.json.lock", "a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            current = json.loads((folder / "status.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            current = {}
        if current.get("status") in TERMINAL:
            return
        current.update(fields)
        current.setdefault("createdAt", now())
        current["lastUpdatedAt"] = now()
        _write_json(folder / "status.json", current)


def cancel(job_id: str) -> None:
    """Ask the host to stop a job. Cancellation is cooperative: it may finish first."""
    try:
        host_client.call("cancel", jobId=job_id)
    except host_client.HostUnavailable:
        mark(job_id, status="cancelled", statusMessage="Cancelled.")


def wait(job: Job, *, cancelled: threading.Event | None = None, timeout: float = 3600.0,
         on_progress: Callable[[dict[str, Any]], None] | None = None) -> dict[str, Any]:
    """Block until the job ends; report each new status message as it changes."""
    deadline = time.monotonic() + timeout
    last_message = None
    delay = 0.05
    while True:
        status = read_status(job.id) or {}
        if status.get("statusMessage") != last_message:
            last_message = status.get("statusMessage")
            if on_progress and status.get("status") == "working":
                on_progress(status)
        if status.get("status") in TERMINAL:
            return status
        if cancelled is not None and cancelled.is_set():
            cancel(job.id)
            cancelled = None  # keep waiting for the host to record the outcome
            deadline = min(deadline, time.monotonic() + 10)
        if time.monotonic() > deadline:
            cancel(job.id)
            raise TimeoutError(
                f"The job did not finish within {timeout:g} seconds and was cancelled. If this was its first "
                "time reading a folder, Frames Capability Host may have been waiting for someone to answer a "
                "macOS permission prompt on the Mac; `frames host permissions` asks for every folder at once.")
        time.sleep(delay)
        delay = min(delay * 1.5, 0.5)


def _write_json(path: Path, value: Any) -> None:
    temporary = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(json.dumps(value))
    os.replace(temporary, path)
