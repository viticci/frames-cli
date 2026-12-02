"""One health report for people and agents: host, permissions, engine, assets, ffmpeg."""

from __future__ import annotations

from typing import Any

from . import VERSION, host_client, jobs
from .paths import host_app_path, host_launch_agent_path

FOLDER_NAMES = {"desktop": "Desktop", "documents": "Documents", "downloads": "Downloads", "icloud": "iCloud Drive"}


def _check(name: str, ok: bool, detail: str, fix: str | None = None) -> dict[str, Any]:
    entry: dict[str, Any] = {"name": name, "ok": ok, "detail": detail}
    if not ok and fix:
        entry["fix"] = fix
    return entry


def report(*, run_engine: bool = True) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []
    app = host_app_path()
    checks.append(_check("host installed", app.is_dir(), str(app),
                         "Run `frames host install` on the Mac."))
    agent = host_launch_agent_path()
    checks.append(_check("host starts at login", agent.is_file(), str(agent),
                         "Run `frames host install` on the Mac."))
    status: dict[str, Any] | None = None
    try:
        status = host_client.call("status", timeout=5)
    except (host_client.HostUnavailable, host_client.HostError) as error:
        checks.append(_check("host answering", False, str(error),
                             "Run `frames host status`, then `frames host restart` or `frames host install`."))
    if status:
        checks.append(_check("host answering", True, f"Frames Capability Host {status.get('version')} (pid {status.get('pid')})"))
        engine = status.get("engine") or {}
        engine_version = engine.get("version")
        checks.append(_check(
            "host matches this frames", engine_version == VERSION,
            f"host engine {engine_version}, this frames {VERSION}",
            _mismatch_fix(str(engine_version)),
        ))
        checks.append(_check("ffmpeg", bool(status.get("ffmpeg") and status.get("ffprobe")),
                             str(status.get("ffmpeg") or "not found"),
                             "Video framing needs ffmpeg 5.1+: `brew install ffmpeg`."))
        for key, folder in (status.get("folders") or {}).items():
            state = folder.get("state")
            label = FOLDER_NAMES.get(key, key)
            fix = None
            if state == "notRequested":
                fix = "Run `frames host permissions` on the Mac to let Frames Capability Host ask for it."
            elif state == "denied":
                fix = (f"Open System Settings > Privacy & Security > Files & Folders, and turn on {label} for "
                       "Frames Capability Host. Do not grant it to Terminal or the AI app instead.")
            checks.append(_check(f"{label} access", state == "granted", f"{folder.get('path')}: {state}", fix))
    engine_report = None
    if status and run_engine:
        engine_report = _engine_doctor()
        ok = isinstance(engine_report, dict) and engine_report.get("ok") is True
        fix = "; ".join(engine_report.get("next_steps") or []) if isinstance(engine_report, dict) else None
        checks.append(_check("assets and engine", ok, _engine_summary(engine_report),
                             fix or "Run `frames setup` on the Mac to download the Apple Frames asset pack."))
    # Folder access is per folder: a missing one limits where Frames can read, it does not stop it.
    required = [check for check in checks if not check["name"].endswith(" access")]
    return {
        "ready": all(check["ok"] for check in required),
        "version": VERSION,
        "checks": checks,
        "host": status,
        "engine": engine_report,
    }


def _version_key(version: str) -> tuple[int, ...]:
    try:
        return tuple(int(part) for part in version.split("."))
    except ValueError:
        return ()


def _mismatch_fix(host_version: str) -> str:
    if _version_key(host_version) > _version_key(VERSION):
        return ("This frames is older than the host. Update it: `uv tool upgrade frames-cli`, "
                "`pipx upgrade frames-cli`, or `git pull` in your clone.")
    return ("Run `frames host install` for the latest release. From a clone, build your own instead: "
            "`scripts/build_capability_host.sh`, then `frames host install --app \"build/Frames Capability Host.app\"`.")


def _engine_doctor() -> Any:
    job = jobs.create()
    jobs.write_spec(job, "doctor", previews=False)
    try:
        jobs.start(job)
        final = jobs.wait(job, timeout=60)
    except (host_client.HostUnavailable, host_client.HostError, TimeoutError) as error:
        return {"error": str(error)}
    if final.get("status") != "completed":
        return {"error": final.get("statusMessage") or final.get("status")}
    record = jobs.read_result(job.id) or {}
    return record.get("result") if record.get("result") is not None else {"error": record.get("stderr")}


def _engine_summary(value: Any) -> str:
    if not isinstance(value, dict):
        return "no report"
    if value.get("error"):
        return str(value["error"])
    parts = [f"asset pack v{value.get('assets_version')} with {value.get('frame_pngs')} frames at {value.get('assets_path')}"]
    parts += [str(issue) for issue in value.get("issues") or []]
    return "; ".join(parts)
