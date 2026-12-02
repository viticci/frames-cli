"""The absolute `frames` launcher written into every MCP client config."""

from __future__ import annotations

import os
import re
import shutil
import sys
from pathlib import Path
from typing import Any

from . import SERVER_NAME
from .paths import host_app_path

LAUNCHER_ENV = "FRAMES_MCP_LAUNCHER"
_SHELL_SAFE = re.compile(r"^[A-Za-z0-9_./:@%+=,-]+$")
_ENGINE: Path | None = None


def set_engine(path: Path) -> None:
    """Remember the `frames` script that started this process."""
    global _ENGINE
    _ENGINE = path


def launcher_path() -> Path:
    """The command AI apps run: the host's bundled `frames`, the one on PATH, or this script.

    A full path keeps working in apps that start servers with a minimal PATH.
    """
    override = os.environ.get(LAUNCHER_ENV, "").strip()
    if override:
        return Path(override).expanduser()
    # The installed host carries a `frames` that runs on its own bundled
    # Python, so the server starts even where the AI app's PATH has no Pillow.
    bundled = host_app_path() / "Contents" / "Resources" / "bin" / "frames"
    if bundled.is_file() and os.access(bundled, os.X_OK):
        return bundled
    found = shutil.which("frames")
    if found:
        return Path(found)
    if _ENGINE is not None:
        return _ENGINE
    return Path(sys.argv[0]).expanduser().resolve()


def serve_argv(launcher: Path | None = None) -> list[str]:
    return [str(launcher or launcher_path()), "mcp", "serve"]


def quote(value: str) -> str:
    if _SHELL_SAFE.match(value):
        return value
    return "'" + value.replace("'", "'\"'\"'") + "'"


def claude_add_argv(launcher: Path) -> list[str]:
    return ["claude", "mcp", "add", "--scope", "user", "--transport", "stdio", SERVER_NAME, "--",
            str(launcher), "mcp", "serve"]


def claude_remove_argv() -> list[str]:
    return ["claude", "mcp", "remove", "--scope", "user", SERVER_NAME]


def codex_add_argv(launcher: Path) -> list[str]:
    return ["codex", "mcp", "add", SERVER_NAME, "--", str(launcher), "mcp", "serve"]


def claude_desktop_entry(launcher: Path) -> dict[str, Any]:
    return {"command": str(launcher), "args": ["mcp", "serve"]}
