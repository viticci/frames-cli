"""Run one Frames job inside Frames Capability Host.

The host starts this script with its bundled Python, in the job's folder, as
its own child process. That makes macOS attribute every file this job reads
or writes to the host, which holds the folder permissions. See PROTOCOL.md.

    python3 -I -B runner.py <job folder>

The job folder holds `job.json`, written by the MCP server. This script turns
it into one `frames --json` command, runs it, moves the outputs to where they
belong without replacing any file, makes small previews, and records
`result.json` and a terminal `status.json`. Each output also stays in the job's
`out/` folder until the host removes the job, so the MCP server can serve it
without reading the person's folders.

A command that fails still completes the job: its result says so. A job only
ends `failed` when this script itself cannot finish, and then the host records
that for it.
"""

from __future__ import annotations

import ctypes
import errno
import fcntl
import hashlib
import importlib.machinery
import importlib.util
import json
import os
import secrets
import stat
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

TERMINAL = {"completed", "failed", "cancelled"}
JOB_VERSION = 1
STDERR_LIMIT = 16_000
PREVIEW_SIZE = 1024
# How long the engine may run. A job past this was most likely waiting on a
# macOS permission prompt nobody answered; it must not hold a job slot forever.
TIME_LIMITS = {"video": 3 * 60 * 60}
DEFAULT_TIME_LIMIT = 20 * 60
DESTINATION_MODES = {"job", "beside", "folder"}
# Everything run() creates. None may exist when it starts (host/PROTOCOL.md).
RUNNER_OUTPUTS = ("out", "previews", "result.json", "progress.jsonl", "runner.pid")

# Options each command accepts, and how each becomes a `--flag=value`.
# Values always travel in the `=` form so a value can never become a flag.
FLAG_OPTIONS = {
    "frame": {
        "color": "--color", "colors": "--colors", "device": "--device", "merge": "--merge",
        "batch": "--batch", "spacing": "--spacing", "no_scale": "--no-scale",
    },
    "video": {
        "color": "--color", "colors": "--colors", "device": "--device", "merge": "--merge",
        "playback_offset": "--playback-offset", "strip_audio": "--strip-audio",
        "background": "--background", "codec": "--codec", "alpha": "--alpha", "preset": "--preset",
        "quality": "--quality", "rotate": "--rotate", "spacing": "--spacing", "no_scale": "--no-scale",
    },
    "info": {},
    "video-info": {"color": "--color", "colors": "--colors", "device": "--device", "rotate": "--rotate"},
    "recent": {"limit": "--limit", "images": "--images", "videos": "--videos"},
    "list": {},
    "list-colors": {},
    "doctor": {},
}
RENDERS = {"frame", "video"}
IMAGE_TYPES = {".png": "image/png"}
VIDEO_TYPES = {".mp4": "video/mp4", ".mov": "video/quicktime", ".m4v": "video/x-m4v"}


class JobError(Exception):
    """The job description cannot run; the message is for the person."""


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ── Status ──────────────────────────────────────────────────────────────────


def update_status(job_dir: Path, **fields) -> bool:
    """Apply a status change under the lock. A terminal status never changes.

    Nothing here follows a symlink: another process running as the same
    person can plant one in the job folder, and a write through it would
    replace a file the host is allowed to reach.
    """
    lock = os.open(job_dir / "status.json.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        path = job_dir / "status.json"
        try:
            current = json.loads(read_no_follow(path))
        except (OSError, ValueError):
            current = {}
        if current.get("status") in TERMINAL:
            return False
        updated = {**current, **fields}
        updated.setdefault("createdAt", now())
        updated["lastUpdatedAt"] = now()
        temporary = job_dir / f".status.{secrets.token_hex(8)}.tmp"
        create_exclusive(temporary, json.dumps(updated))
        os.replace(temporary, path)  # replaces a planted symlink itself, never its target
        return True
    finally:
        os.close(lock)


def read_no_follow(path: Path, offset: int = 0) -> bytes:
    """The bytes of a regular file from `offset`; a symlink is refused."""
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as handle:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise OSError(errno.EINVAL, "not a regular file", str(path))
        handle.seek(offset)
        return handle.read()


class ProgressWatcher(threading.Thread):
    """Turn the engine's progress lines into status messages while it runs."""

    def __init__(self, job_dir: Path, progress_file: Path):
        super().__init__(daemon=True)
        self.job_dir = job_dir
        self.progress_file = progress_file
        self.stopped = threading.Event()

    def run(self) -> None:
        offset = 0
        last = None
        while not self.stopped.wait(0.5):
            try:
                chunk = read_no_follow(self.progress_file, offset)
            except OSError:
                continue
            # Keep a half-written last line for the next pass.
            chunk = chunk[:chunk.rfind(b"\n") + 1]
            offset += len(chunk)
            for line in chunk.splitlines():
                try:
                    last = json.loads(line)
                except ValueError:
                    continue
            if last:
                total = float(last.get("total") or 1)
                fraction = min(1.0, max(0.0, float(last.get("current") or 0) / total))
                label = str(last.get("label") or "Rendering")
                update_status(
                    self.job_dir,
                    statusMessage=f"{label}: {round(fraction * 100)}%",
                    progress={"current": round(fraction, 4), "total": 1.0},
                )


# ── Job description ─────────────────────────────────────────────────────────


def load_engine(path: Path):
    """Import the bundled `frames` script for its helpers (config, Pillow)."""
    loader = importlib.machinery.SourceFileLoader("frames_engine", str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def absolute_path(value, what: str) -> Path:
    if not isinstance(value, str) or not value or "\x00" in value or not os.path.isabs(value):
        raise JobError(f"{what} must be an absolute path on this Mac.")
    return Path(value)


def build_argv(engine: Path, job: dict, out_dir: Path) -> list[str]:
    command = job.get("command")
    if command not in FLAG_OPTIONS:
        raise JobError(f"Unknown job command: {command!r}.")
    options = job.get("options") or {}
    if not isinstance(options, dict):
        raise JobError("Job options must be an object.")
    argv = [sys.executable, "-I", "-B", str(engine), "--json", "--no-color", command]
    allowed = FLAG_OPTIONS[command]
    for name, value in options.items():
        if name == "device_name" and command == "list-colors":
            continue
        if name not in allowed:
            raise JobError(f"Option {name!r} does not apply to {command}.")
        flag = allowed[name]
        if value is None or value is False:
            continue
        if value is True:
            argv.append(flag)
        elif isinstance(value, list):
            if not all(isinstance(item, str) and "," not in item for item in value):
                raise JobError(f"Option {name} must be a list of names without commas.")
            argv.append(f"{flag}={','.join(value)}")
        elif isinstance(value, (str, int)) and not isinstance(value, bool):
            text = str(value)
            if "\x00" in text or "\n" in text:
                raise JobError(f"Option {name} has a character it cannot contain.")
            argv.append(f"{flag}={text}")
        else:
            raise JobError(f"Option {name} has an unsupported value.")
    inputs = [str(absolute_path(item, "Each input")) for item in job.get("inputs") or []]
    if command in RENDERS:
        if not inputs:
            raise JobError("Name at least one input.")
        argv.append(f"--output={out_dir}")
    if command == "list-colors":
        name = options.get("device_name")
        if not isinstance(name, str) or not name.strip():
            raise JobError("list-colors needs a device name.")
        argv += ["--", name]
    elif command in RENDERS or command in ("info", "video-info", "recent"):
        if inputs:
            argv += ["--", *inputs]
    return argv


def duplicate_stems(inputs: list[str]) -> str | None:
    seen = set()
    for item in inputs:
        stem = Path(item).stem.lower()
        if stem in seen:
            return Path(item).name
        seen.add(stem)
    return None


# ── Outputs ─────────────────────────────────────────────────────────────────


def free_name(folder: Path, name: str) -> Path:
    """`name`, or `name 2`, `name 3`… the first that does not exist yet."""
    candidate = folder / name
    stem, suffix = Path(name).stem, Path(name).suffix
    number = 2
    while candidate.exists() or candidate.is_symlink():
        candidate = folder / f"{stem} {number}{suffix}"
        number += 1
    return candidate


_libc = ctypes.CDLL(None, use_errno=True)
_libc.clonefile.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint32]
_libc.clonefile.restype = ctypes.c_int


def copy_without_replacing(source: Path, folder: Path) -> Path:
    """Put a copy of a rendered file in a folder. Never replaces an existing file.

    The original stays in the job folder, where the MCP server can read it
    without touching a folder macOS protects. On APFS the copy is a clone,
    which takes no extra space; `clonefile` refuses an existing name, so a
    race cannot replace anything either. Another volume gets a byte copy into
    a name created exclusively.
    """
    folder.mkdir(parents=True, exist_ok=True)
    while True:
        target = free_name(folder, source.name)
        if _libc.clonefile(os.fsencode(source), os.fsencode(target), 0) == 0:
            return target
        code = ctypes.get_errno()
        if code == errno.EEXIST:
            continue
        if code not in (errno.EXDEV, errno.ENOTSUP, errno.EOPNOTSUPP):
            raise OSError(code, os.strerror(code), str(target))
        break
    while True:
        target = free_name(folder, source.name)
        try:
            with open(source, "rb") as reader, open(target, "xb") as writer:
                while chunk := reader.read(1 << 20):
                    writer.write(chunk)
        except FileExistsError:
            continue
        return target


def check_destination(job: dict, engine) -> None:
    """Refuse a destination that cannot work before rendering anything."""
    destination = job.get("destination") or {}
    if not isinstance(destination, dict) or destination.get("mode", "job") not in DESTINATION_MODES:
        raise JobError("The job's destination mode must be job, beside, or folder.")
    if destination.get("mode") == "folder":
        folder = absolute_path(destination.get("folder"), "The output folder")
        if folder.exists() and not folder.is_dir():
            raise JobError(f"The output folder {folder} is a file, not a folder.")
    if destination.get("subfolder") is not None:
        try:
            engine.validate_subfolder_name(destination["subfolder"])
        except ValueError as error:
            raise JobError(str(error)) from None


def destination_for(source: str | None, job: dict, job_dir: Path, engine) -> Path | None:
    """Where an output belongs, or None to keep it in the job folder."""
    destination = job.get("destination") or {}
    mode = destination.get("mode", "job")
    if mode == "folder":
        return absolute_path(destination.get("folder"), "The output folder")
    if mode != "beside" or not source:
        return None
    source_path = Path(source)
    if job_dir in source_path.parents:
        return None  # an uploaded input has no folder of its own on this Mac
    subfolder = destination.get("subfolder")
    if subfolder is None:
        subfolder = engine.get_subfolder_setting(type("Args", (), {"subfolder": None})())
    else:
        subfolder = engine.validate_subfolder_name(subfolder)
    return source_path.parent / subfolder if subfolder else source_path.parent


def publish(result, job: dict, job_dir: Path, out_dir: Path, engine) -> list[dict]:
    """Copy every output the engine wrote to its destination; rewrite its path in the result."""
    published: list[dict] = []
    moved: dict[str, str] = {}  # a merged video's frames repeat its path
    first_input = (job.get("inputs") or [None])[0]

    def visit(node, source=None):
        if isinstance(node, list):
            for item in node:
                visit(item, source)
            return
        if not isinstance(node, dict):
            return
        source = node.get("source", source)
        for key in ("merged", "output"):
            value = node.get(key)
            if not isinstance(value, str):
                continue
            if value in moved:
                node[key] = moved[value]
                continue
            path = Path(value)
            if path.parent != out_dir or not path.is_file():
                continue
            folder = destination_for(source if key == "output" else first_input, job, job_dir, engine)
            final = copy_without_replacing(path, folder) if folder else path
            moved[value] = str(final)
            node[key] = str(final)
            published.append({"path": final, "jobPath": path, "source": source if key == "output" else None})
        for key, value in node.items():
            if key not in ("output", "merged"):
                visit(value, source)

    visit(result)
    return published


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while chunk := handle.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def make_preview(path: Path, target: Path, engine) -> bool:
    """A PNG no larger than PREVIEW_SIZE on its long side, for an agent to look at.

    The runner creates the preview file itself, refusing a name that exists
    or is a symlink, and everything is written into that open file. Nothing
    opens the name again, so a symlink planted later is never followed.
    """
    try:
        descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    except OSError:
        return False
    try:
        with os.fdopen(descriptor, "wb") as handle:
            if path.suffix.lower() in VIDEO_TYPES:
                scale = f"scale='min({PREVIEW_SIZE},iw)':'min({PREVIEW_SIZE},ih)':force_original_aspect_ratio=decrease"
                # Half a second in; a shorter video gives its first frame.
                for seek in (["-ss", "0.5"], []):
                    completed = subprocess.run(
                        ["ffmpeg", "-v", "error", *seek, "-i", str(path), "-frames:v", "1", "-vf", scale,
                         "-f", "image2pipe", "-c:v", "png", "-"],
                        capture_output=True, timeout=60, check=False,
                    )
                    if completed.returncode == 0 and completed.stdout:
                        handle.write(completed.stdout)
                        return True
                return False
            with engine.Image.open(path) as image:
                image.thumbnail((PREVIEW_SIZE, PREVIEW_SIZE))
                image.save(handle, "PNG", optimize=True)
            return True
    except Exception:  # noqa: BLE001 — a preview is optional
        return False


def describe_outputs(published: list[dict], job_dir: Path, engine, want_previews: bool) -> list[dict]:
    previews = job_dir / "previews"
    # The runner made this folder. If it is now a symlink, a preview written
    # into it would land in someone else's folder, so make none.
    want_previews = want_previews and previews.is_dir() and not previews.is_symlink()
    outputs = []
    for index, item in enumerate(published):
        path: Path = item["path"]
        job_path: Path = item["jobPath"]
        suffix = path.suffix.lower()
        kind = "video" if suffix in VIDEO_TYPES else "image"
        preview = previews / f"{index}.png"
        has_preview = want_previews and make_preview(job_path, preview, engine)
        outputs.append({
            "path": str(path),
            "jobPath": str(job_path),
            "name": path.name,
            "kind": kind,
            "mimeType": VIDEO_TYPES.get(suffix) or IMAGE_TYPES.get(suffix, "application/octet-stream"),
            "size": job_path.stat().st_size,
            "sha256": sha256(job_path),
            "source": item.get("source"),
            "preview": str(preview) if has_preview else None,
        })
    return outputs


# ── Main ────────────────────────────────────────────────────────────────────


def parse_output(stdout: str):
    text = stdout.strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except ValueError:
        return None


def summary(command: str, ok: bool, outputs: list[dict], result) -> str:
    if not ok:
        return f"frames {command} failed."
    if outputs:
        names = ", ".join(output["name"] for output in outputs[:3])
        more = f" and {len(outputs) - 3} more" if len(outputs) > 3 else ""
        return f"Saved {names}{more}."
    return f"frames {command} finished."


def run(job_dir: Path) -> int:
    started = time.monotonic()
    engine_path = Path(os.environ.get("FRAMES_ENGINE") or Path(__file__).with_name("frames"))
    job = json.loads((job_dir / "job.json").read_text(encoding="utf-8"))
    if job.get("version") != JOB_VERSION:
        raise JobError(f"This host runs job version {JOB_VERSION}; the job is version {job.get('version')}.")
    command = job.get("command")
    # The runner makes every folder it writes in. One that is already there,
    # a symlink to someone's folder say, is refused, so no write can follow
    # it and replace a file. The host refuses such job folders too.
    out_dir = job_dir / "out"
    for name in RUNNER_OUTPUTS:
        if os.path.lexists(job_dir / name):
            raise JobError("This job folder was used before; each job runs once, in a fresh folder.")
    try:
        out_dir.mkdir(mode=0o700)
        (job_dir / "previews").mkdir(mode=0o700)
        create_exclusive(job_dir / "runner.pid", str(os.getpid()))
        create_exclusive(job_dir / "progress.jsonl", "")  # the engine appends to this file
    except FileExistsError:
        raise JobError("This job folder was used before; each job runs once, in a fresh folder.") from None
    argv = build_argv(engine_path, job, out_dir)
    engine = load_engine(engine_path)
    if command in RENDERS:
        check_destination(job, engine)
    if command == "frame" and not (job.get("options") or {}).get("merge") and not (job.get("options") or {}).get("batch"):
        clash = duplicate_stems(job.get("inputs") or [])
        if clash:
            raise JobError(f"Two inputs are named like {clash}; their framed copies would collide. Frame them in separate calls.")

    progress_file = job_dir / "progress.jsonl"
    environment = dict(os.environ)
    environment["FRAMES_PROGRESS_FILE"] = str(progress_file)
    count = len(job.get("inputs") or [])
    if command == "frame":
        update_status(job_dir, statusMessage=f"Framing {count} image{'s' if count != 1 else ''}")
    elif command == "video":
        update_status(job_dir, statusMessage=f"Preparing {count} video{'s' if count != 1 else ''}")
    watcher = ProgressWatcher(job_dir, progress_file)
    watcher.start()
    limit = TIME_LIMITS.get(command, DEFAULT_TIME_LIMIT)
    try:
        completed = subprocess.run(
            argv, capture_output=True, text=True, cwd=str(job_dir), env=environment, check=False,
            stdin=subprocess.DEVNULL, timeout=limit,
        )
    except subprocess.TimeoutExpired:
        # The engine is killed; the host stops anything it left in the job's group.
        raise JobError(
            f"frames {command} did not finish within {limit // 60} minutes and was stopped. If this was the "
            "first time Frames read a folder, macOS may have been waiting for someone to answer a permission "
            "prompt on the Mac; run `frames host permissions` there.") from None
    finally:
        watcher.stopped.set()
        watcher.join(timeout=2)

    result = parse_output(completed.stdout)
    ok = completed.returncode == 0
    outputs = []
    if command in RENDERS:
        published = publish(result, job, job_dir, out_dir, engine)
        outputs = describe_outputs(published, job_dir, engine, bool(job.get("previews", True)))
    stderr = completed.stderr
    record = {
        "ok": ok,
        "exitCode": completed.returncode,
        "command": command,
        "result": result,
        "stdout": "" if result is not None else completed.stdout[-STDERR_LIMIT:],
        "stderr": stderr[-STDERR_LIMIT:],
        "stderrTruncated": len(stderr) > STDERR_LIMIT,
        "outputs": outputs,
        "durationSeconds": round(time.monotonic() - started, 3),
    }
    write_result(job_dir, record)
    update_status(
        job_dir, status="completed", statusMessage=summary(command, ok, outputs, result),
        progress={"current": 1.0, "total": 1.0},
    )
    return 0


def create_exclusive(path: Path, text: str) -> None:
    """A new file with this text. Fails if the name exists, symlink included."""
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(text)


def write_result(job_dir: Path, record: dict) -> None:
    """result.json by rename, which replaces a planted symlink itself, never its target."""
    temporary = job_dir / f".result.{os.getpid()}.tmp"
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(json.dumps(record))
    os.replace(temporary, job_dir / "result.json")


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: runner.py <job folder>", file=sys.stderr)
        return 64
    job_dir = Path(argv[1]).resolve()
    try:
        return run(job_dir)
    except JobError as error:
        # The request was wrong, not the runner: the job completes with a tool error.
        record = {"ok": False, "exitCode": 2, "command": None, "result": None, "stdout": "",
                  "stderr": str(error), "stderrTruncated": False, "outputs": [], "durationSeconds": 0}
        write_result(job_dir, record)
        update_status(job_dir, status="completed", statusMessage=str(error))
        return 0
    except Exception as error:  # noqa: BLE001 — record why, then let the host see the exit
        update_status(
            job_dir, status="failed", statusMessage=f"The job runner failed: {error}",
            error={"code": -32603, "message": f"The Frames job runner failed: {error}"},
        )
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
