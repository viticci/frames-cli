"""User LaunchAgent helpers for Frames services."""

from __future__ import annotations

import os
import re
import subprocess
import time
from pathlib import Path
from typing import Any


class LaunchAgentError(RuntimeError):
    """A LaunchAgent could not be started or stopped."""


def domain() -> str:
    return f"gui/{os.getuid()}"


def bootout(label: str, *, wait: float = 10) -> None:
    """Stop a job and wait until launchd has let go of its label.

    `launchctl bootout` returns while the process is still shutting down,
    and launchd will not load a label it still holds. A `bootstrap` right
    after it failed whenever the old process took a moment to exit.
    """
    target = f"{domain()}/{label}"
    deadline = time.monotonic() + wait
    try:
        subprocess.run(["/bin/launchctl", "bootout", target], capture_output=True, text=True, timeout=8, check=False)
        while time.monotonic() < deadline:
            loaded = subprocess.run(["/bin/launchctl", "print", target], capture_output=True, timeout=5, check=False)
            if loaded.returncode != 0:
                return
            time.sleep(0.1)
    except (OSError, subprocess.TimeoutExpired):
        pass


def bootstrap(label: str, plist: Path) -> None:
    if not plist.is_file():
        raise LaunchAgentError(f"{label} LaunchAgent is not installed; run ./install.sh")
    bootout(label)
    try:
        proc = subprocess.run(
            ["/bin/launchctl", "bootstrap", domain(), str(plist)],
            capture_output=True,
            text=True,
            timeout=8,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise LaunchAgentError(f"could not start {label}: {exc}") from exc
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "launchctl bootstrap failed").strip()
        raise LaunchAgentError(f"could not start {label}: {detail}")


# Darwin's numbering, which is what launchctl reports ("Trace/BPT trap: 5").
# Linux numbers several of these differently, so this is not signal.Signals.
_SIGNAL_NAMES = {
    4: "SIGILL",
    5: "SIGTRAP",
    6: "SIGABRT",
    8: "SIGFPE",
    9: "SIGKILL",
    10: "SIGBUS",
    11: "SIGSEGV",
    12: "SIGSYS",
    13: "SIGPIPE",
    15: "SIGTERM",
    17: "SIGSTOP",
    18: "SIGTSTP",
    19: "SIGCONT",
}

# SIGTRAP is how a Swift runtime failure ends on Apple silicon: a failed
# `try!`, a nil force-unwrap, an index out of range. Leaving it out meant a
# Capability Host crashing that way never read as a crash, let alone a loop.
_CRASH_SIGNALS = frozenset(
    {"SIGILL", "SIGTRAP", "SIGABRT", "SIGFPE", "SIGBUS", "SIGSEGV", "SIGSYS", "SIGPIPE"}
)


def _parse_int(raw: str | None) -> int | None:
    if raw is None:
        return None
    try:
        return int(raw)
    except ValueError:
        return None


def _signal_name(raw: str | None, number: int | None) -> str | None:
    if number is not None and number in _SIGNAL_NAMES:
        return _SIGNAL_NAMES[number]
    if not raw:
        return None
    lowered = raw.lower()
    # Darwin's strsignal wording. "Abort trap" goes before the trace trap.
    if "abort" in lowered or "sigabrt" in lowered:
        return "SIGABRT"
    if "broken pipe" in lowered or "sigpipe" in lowered:
        return "SIGPIPE"
    if "segmentation" in lowered or "sigsegv" in lowered:
        return "SIGSEGV"
    if "bus error" in lowered or "sigbus" in lowered:
        return "SIGBUS"
    if "illegal instruction" in lowered or "sigill" in lowered:
        return "SIGILL"
    if "floating point" in lowered or "sigfpe" in lowered:
        return "SIGFPE"
    if "trace/bpt" in lowered or "sigtrap" in lowered:
        return "SIGTRAP"
    if "bad system call" in lowered or "sigsys" in lowered:
        return "SIGSYS"
    if "killed" in lowered or "sigkill" in lowered:
        return "SIGKILL"
    if "stop" in lowered or "sigstop" in lowered:
        return "SIGSTOP"
    if "terminated" in lowered or "sigterm" in lowered:
        return "SIGTERM"
    return raw.strip() or None


def _process_stopped(pid: int | None) -> bool:
    if not pid:
        return False
    try:
        proc = subprocess.run(
            ["/bin/ps", "-p", str(pid), "-o", "state="],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    state = (proc.stdout or "").strip()
    return bool(state) and state[0] == "T"


def inspect(label: str | None = None) -> dict[str, Any]:
    """Richer LaunchAgent status than {installed, loaded}."""

    from . import LAUNCH_AGENT_LABEL
    from .paths import launch_agent_path

    path = launch_agent_path()
    job = label or path.stem or LAUNCH_AGENT_LABEL
    payload: dict[str, Any] = {
        "path": str(path),
        "installed": path.is_file(),
        "loaded": False,
        "state": "missing",
        "pid": None,
        "runs": None,
        "lastExitCode": None,
        "lastTerminatingSignal": None,
        "lastTerminatingSignalName": None,
        "stopped": False,
        "crashLoop": False,
        "recentCrash": False,
    }
    if not path.is_file():
        return payload

    try:
        proc = subprocess.run(
            ["/bin/launchctl", "print", f"{domain()}/{job}"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        payload["state"] = "unknown"
        return payload

    if proc.returncode != 0:
        payload["state"] = "unloaded"
        return payload

    return _apply_print(payload, proc.stdout or "")


def _apply_print(payload: dict[str, Any], text: str) -> dict[str, Any]:
    payload["loaded"] = True
    state_match = re.search(r"^\s*state = (.+)$", text, re.MULTILINE)
    job_state_match = re.search(r"^\s*job state = (.+)$", text, re.MULTILINE)
    pid_match = re.search(r"^\s*pid = (\d+)$", text, re.MULTILINE)
    runs_match = re.search(r"^\s*runs = (\d+)$", text, re.MULTILINE)
    exit_match = re.search(r"^\s*last exit code = (.+)$", text, re.MULTILINE)
    signal_match = re.search(r"^\s*last terminating signal = (.+)$", text, re.MULTILINE)

    launchd_state = (state_match.group(1).strip() if state_match else "") or (
        job_state_match.group(1).strip() if job_state_match else ""
    )
    payload["pid"] = _parse_int(pid_match.group(1) if pid_match else None)
    payload["runs"] = _parse_int(runs_match.group(1) if runs_match else None)
    if exit_match:
        payload["lastExitCode"] = _parse_int(exit_match.group(1).strip())
    signal_text = signal_match.group(1).strip() if signal_match else None
    payload["lastTerminatingSignal"] = signal_text
    number = None
    if signal_text:
        number_match = re.search(r"(\d+)\s*$", signal_text)
        number = _parse_int(number_match.group(1) if number_match else None)
    signal_name = _signal_name(signal_text, number)
    payload["lastTerminatingSignalName"] = signal_name
    payload["stopped"] = launchd_state.lower() == "stopped" or _process_stopped(payload["pid"])

    if payload["stopped"]:
        payload["state"] = "stopped"
    elif launchd_state.lower() == "running" or payload["pid"]:
        payload["state"] = "running"
    elif launchd_state:
        payload["state"] = launchd_state
    else:
        payload["state"] = "not running"

    runs = payload["runs"] or 0
    payload["recentCrash"] = signal_name in _CRASH_SIGNALS
    payload["crashLoop"] = payload["recentCrash"] and runs >= 5
    return payload
