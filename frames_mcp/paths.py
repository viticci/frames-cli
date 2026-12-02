"""Where Frames keeps its sockets, jobs, uploads, and service config."""

from __future__ import annotations

import os
from pathlib import Path

from . import HOST_APP_NAME, HOST_EXECUTABLE_NAME, HOST_LABEL


def support_dir() -> Path:
    """`~/Library/Application Support/frames`, shared with the engine's asset folder.

    FRAMES_SUPPORT_DIR points a development copy somewhere else.
    """
    override = os.environ.get("FRAMES_SUPPORT_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    return Path.home() / "Library" / "Application Support" / "frames"


def socket_path() -> Path:
    return support_dir() / "host" / "capability-host.sock"


def jobs_root() -> Path:
    return support_dir() / "jobs"


def uploads_root() -> Path:
    """Bytes uploaded out of band wait here until the tool call that asked for them."""
    return support_dir() / "uploads"


def host_app_path() -> Path:
    override = os.environ.get("FRAMES_CAPABILITY_HOST_APP", "").strip()
    if override:
        return Path(override).expanduser()
    return Path.home() / "Applications" / HOST_APP_NAME


def host_executable_path(app: Path | None = None) -> Path:
    return (app or host_app_path()) / "Contents" / "MacOS" / HOST_EXECUTABLE_NAME


def launch_agent_dir() -> Path:
    override = os.environ.get("FRAMES_LAUNCH_AGENT_DIR", "").strip()
    return Path(override).expanduser() if override else Path.home() / "Library" / "LaunchAgents"


def host_launch_agent_path() -> Path:
    return launch_agent_dir() / f"{HOST_LABEL}.plist"


def config_dir() -> Path:
    """`~/.config/frames`, where the engine keeps config.json too."""
    xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
    base = Path(xdg).expanduser() if xdg else Path.home() / ".config"
    return base / "frames"


def ensure_private_dir(path: Path, mode: int = 0o700) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    try:
        path.chmod(mode)
    except OSError:
        pass
    return path
