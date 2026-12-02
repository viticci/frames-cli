"""JSON and error output for `frames mcp` and `frames host`."""

from __future__ import annotations

import json
import sys
from typing import Any


def emit_json(payload: Any) -> None:
    print(json.dumps(payload, indent=2, ensure_ascii=False))


def emit_error(*, code: str, message: str) -> None:
    """Errors go to stderr as one JSON object, with or without --json."""
    print(json.dumps({"status": "error", "code": code, "message": message}, ensure_ascii=False), file=sys.stderr)
