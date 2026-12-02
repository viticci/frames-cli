"""JSON-RPC 2.0 message helpers."""

from __future__ import annotations

import json
from typing import Any

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603
HEADER_MISMATCH = -32020
UNSUPPORTED_PROTOCOL_VERSION = -32022

_ERROR_MESSAGES = {
    PARSE_ERROR: "Parse error",
    INVALID_REQUEST: "Invalid Request",
    METHOD_NOT_FOUND: "Method not found",
    INVALID_PARAMS: "Invalid params",
    INTERNAL_ERROR: "Internal error",
    HEADER_MISMATCH: "Header mismatch",
    UNSUPPORTED_PROTOCOL_VERSION: "Unsupported protocol version",
}


class JsonRpcError(Exception):
    def __init__(self, code: int, message: str | None = None, *, data: Any = None, request_id: Any = None):
        super().__init__(message or _ERROR_MESSAGES.get(code, "Error"))
        self.code = code
        self.data = data
        self.request_id = request_id


def encode(message: Any) -> str:
    return json.dumps(message, ensure_ascii=False, separators=(",", ":"))


def result_response(request_id: Any, result: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def error_response(request_id: Any, code: int, message: str | None = None, *, data: Any = None) -> dict[str, Any]:
    error: dict[str, Any] = {"code": code, "message": message or _ERROR_MESSAGES.get(code, "Error")}
    if data is not None:
        error["data"] = data
    return {"jsonrpc": "2.0", "id": request_id, "error": error}


def is_notification(message: dict[str, Any]) -> bool:
    """A notification has no `id` member at all. `"id": null` is a malformed request."""
    return "id" not in message


def _reject_constant(name: str) -> Any:
    raise ValueError(f"{name} is not JSON")


def loads(text: str | bytes) -> Any:
    """Strict JSON: NaN and Infinity are parse errors, as JSON-RPC requires."""
    return json.loads(text, parse_constant=_reject_constant)


def parse_line(line: str) -> Any:
    # A line nested thousands deep exhausts the parser's recursion; it is
    # still just a line that does not parse.
    try:
        return loads(line)
    except (ValueError, RecursionError) as exc:
        raise JsonRpcError(PARSE_ERROR) from exc


def validate_request(message: Any) -> dict[str, Any]:
    if not isinstance(message, dict):
        raise JsonRpcError(INVALID_REQUEST)
    request_id = message.get("id")
    if "id" in message and (isinstance(request_id, bool) or not isinstance(request_id, (str, int))):
        # MCP request ids are strings or integers, never null.
        raise JsonRpcError(INVALID_REQUEST, "Request id must be a string or an integer")
    if message.get("jsonrpc") != "2.0":
        raise JsonRpcError(INVALID_REQUEST, request_id=request_id)
    method = message.get("method")
    if not isinstance(method, str) or not method:
        raise JsonRpcError(INVALID_REQUEST, request_id=request_id)
    params = message.get("params")
    if params is not None and not isinstance(params, dict):
        raise JsonRpcError(INVALID_REQUEST, request_id=request_id)
    return message
