"""MCP resources and prompts for Frames."""

from __future__ import annotations

import base64
import re
from typing import Any

from .jsonrpc import INVALID_PARAMS, JsonRpcError

RESOURCE_NOT_FOUND = -32002  # legacy code; 2026-07-28 uses -32602
MAX_BLOB_BYTES = 32 * 1024 * 1024
OUTPUT_PATTERN = re.compile(r"^frames://jobs/([A-Za-z0-9_-]{16,64})/outputs/(\d{1,4})$")

GUIDE = """# Frames over MCP

Frames adds Apple device bezels to screenshots and screen recordings on the Mac
that runs it.

- **Inputs.** Give absolute paths on this Mac (files or folders), or upload a
  file when your app supports MCP file uploads. `frames_recent` finds the
  newest screenshots and recordings.
- **Devices.** Frames detects the device from the pixel size. `frames_info`
  and `frames_video_info` show the match without rendering; `device` forces a
  frame; `frames_devices` lists devices and colors.
- **Outputs.** Framed files are saved next to the originals (or in
  `output_folder`, or a `subfolder`). Frames never replaces a file: a name
  that is taken gets a number. Uploaded files stay in Frames' job folder.
  Each result has a preview, the saved path, and a `frames://jobs/...` link
  to the full file, kept for 48 hours.
- **Long jobs.** Video framing can take minutes. Apps with the Tasks
  extension get a task to poll; others wait, with progress on stdio.
- **Permissions.** Frames Capability Host holds the folder permissions.
  Never grant Desktop, Documents, or Downloads to Terminal, Python, or the AI
  app. If a tool says the host is unavailable, call `frames_doctor`.
"""

RESOURCES = [
    {"uri": "frames://guide", "name": "guide", "title": "Frames guide", "mimeType": "text/markdown",
     "description": "How Frames' tools take inputs, save outputs, and handle long jobs."},
]
RESOURCE_TEMPLATES = [
    {"uriTemplate": "frames://jobs/{jobId}/outputs/{index}", "name": "output", "title": "Framed file",
     "description": "A file a Frames job produced, for 48 hours after the job. Results link to these.",
     "mimeType": "application/octet-stream"},
]

PROMPTS = [
    {
        "name": "frame-latest-screenshot",
        "title": "Frame my latest screenshot",
        "description": "Find the newest screenshot on this Mac and frame it.",
        "arguments": [{"name": "color", "description": "Frame color, e.g. Silver or random", "required": False}],
    },
    {
        "name": "frame-and-merge",
        "title": "Frame and merge recent screenshots",
        "description": "Frame the newest screenshots and put them side by side in one image.",
        "arguments": [{"name": "count", "description": "How many screenshots, 2 to 10 (default 3)", "required": False}],
    },
]


def read_resource(uri: str) -> dict[str, Any]:
    if uri == "frames://guide":
        return {"contents": [{"uri": uri, "mimeType": "text/markdown", "text": GUIDE}]}
    match = OUTPUT_PATTERN.match(uri)
    if match:
        from .tools import output_file

        found = output_file(match.group(1), int(match.group(2)))
        if found is None:
            raise JsonRpcError(RESOURCE_NOT_FOUND, "Resource not found: the job or output does not exist (outputs last 48 hours)",
                               data={"uri": uri})
        path, output = found
        size = path.stat().st_size
        if size > MAX_BLOB_BYTES:
            raise JsonRpcError(INVALID_PARAMS, f"The file is {size} bytes, over the {MAX_BLOB_BYTES}-byte limit for a "
                               f"resource read. It is saved on the Mac at {output.get('path')}.", data={"uri": uri})
        blob = base64.b64encode(path.read_bytes()).decode("ascii")
        return {"contents": [{"uri": uri, "mimeType": output.get("mimeType") or "application/octet-stream", "blob": blob}]}
    raise JsonRpcError(RESOURCE_NOT_FOUND, f"Resource not found: {uri}", data={"uri": uri})


def get_prompt(name: str, arguments: dict[str, Any] | None) -> dict[str, Any]:
    arguments = arguments or {}
    if name == "frame-latest-screenshot":
        color = str(arguments.get("color") or "").strip()
        color_text = f" in {color}" if color else ""
        text = (f"Use frames_recent with kind images and limit 1 to find my newest screenshot, then frame it{color_text} "
                "with frames_frame. Show me the preview and tell me where the framed file was saved.")
    elif name == "frame-and-merge":
        raw = str(arguments.get("count") or "3").strip()
        if not raw.isdigit() or not 2 <= int(raw) <= 10:
            raise JsonRpcError(INVALID_PARAMS, "count must be a whole number from 2 to 10")
        text = (f"Use frames_recent with kind images and limit {raw} to find my newest screenshots, then frame them "
                "with frames_frame and merge true. Show me the merged preview and where it was saved.")
    else:
        raise JsonRpcError(INVALID_PARAMS, f"Unknown prompt: {name}", data={"available": [p["name"] for p in PROMPTS]})
    return {"messages": [{"role": "user", "content": {"type": "text", "text": text}}]}

