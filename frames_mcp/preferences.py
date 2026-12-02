"""MCP settings in ~/.config/frames/mcp.json, apart from the engine's config.json."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from .paths import config_dir, ensure_private_dir


def path() -> Path:
    return ensure_private_dir(config_dir()) / "mcp.json"


def load() -> dict[str, Any]:
    target = path()
    try:
        value = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def save(data: dict[str, Any]) -> Path:
    target = path()
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    return target


def mcp_installed_clients() -> list[str]:
    value = load().get("mcpClients")
    return [str(item) for item in value] if isinstance(value, list) else []


def add_mcp_client(client_id: str) -> None:
    data = load()
    clients = mcp_installed_clients()
    if client_id not in clients:
        clients.append(client_id)
    data["mcpClients"] = clients
    save(data)


def remove_mcp_client(client_id: str) -> None:
    data = load()
    data["mcpClients"] = [item for item in mcp_installed_clients() if item != client_id]
    save(data)
