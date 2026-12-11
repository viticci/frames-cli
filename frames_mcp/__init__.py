"""Frames' MCP server and its link to Frames Capability Host.

`frames mcp serve` speaks MCP over stdio (or Streamable HTTP for Tailscale).
Every tool that touches the person's files runs as a job inside Frames
Capability Host, the signed app that holds the folder permissions. See
host/PROTOCOL.md.
"""

from __future__ import annotations

VERSION = "2.0.4"
SERVER_NAME = "frames"
SERVER_TITLE = "Frames"
HTTP_DEFAULT_PORT = 7368
HTTP_AGENT_LABEL = "net.macstories.frames.mcp-http"
HOST_LABEL = "net.macstories.frames.capability-host"
HOST_APP_NAME = "Frames Capability Host.app"
HOST_EXECUTABLE_NAME = "Frames Capability Host"
HOST_PROTOCOL = 1
