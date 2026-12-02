"""Transport-agnostic MCP dispatcher for Frames."""

from __future__ import annotations

import os
import sys
import threading
from typing import Any, Callable

from . import jobs
from .discovery import PROMPTS, RESOURCE_NOT_FOUND, RESOURCE_TEMPLATES, RESOURCES, get_prompt, read_resource
from .jsonrpc import (
    INTERNAL_ERROR,
    INVALID_PARAMS,
    INVALID_REQUEST,
    METHOD_NOT_FOUND,
    JsonRpcError,
    error_response,
    is_notification,
    result_response,
    validate_request,
)
from .protocol import (
    BATCH_LEGACY_VERSIONS,
    MISSING_CLIENT_CAPABILITY,
    MODERN_VERSION,
    SERVER_INFO,
    SERVER_INSTRUCTIONS,
    STDIO,
    TASK_METHODS,
    ProtocolContext,
    TransportProfile,
    context_for_message,
    server_capabilities,
    wrap_result,
)
from .skills import SKILL_SCHEME, read_skill_file, skill_get, skills_list
from .tools import TASK_REQUIRED, TOOLS_BY_NAME, CallContext, call, finished_result, task_fields, tool_list, validate

_DEBUG = os.environ.get("FRAMES_MCP_DEBUG", "").strip().lower() in {"1", "true", "yes", "on"}

Notify = Callable[[dict[str, Any]], None]


def debug(message: str) -> None:
    if _DEBUG:
        sys.stderr.write(f"[frames mcp] {message}\n")
        sys.stderr.flush()


class Dispatcher:
    def __init__(self, *, profile: TransportProfile = STDIO, transfers: Any = None):
        self.profile = profile
        self.transfers = transfers
        self.legacy_version: str | None = None
        self.legacy_capabilities: dict[str, Any] = {}
        self._running: dict[str, threading.Event] = {}
        self._closed = False
        self._lock = threading.Lock()

    def handle(self, message: Any, *, notify: Notify | None = None, principal: str = "local") -> dict[str, Any] | None:
        try:
            request = validate_request(message)
        except JsonRpcError as exc:
            if isinstance(message, dict) and is_notification(message):
                return None
            return error_response(exc.request_id, exc.code, str(exc), data=exc.data)
        request_id = request.get("id")
        method = request["method"]
        notification = is_notification(request)
        if notification:
            if method == "notifications/cancelled":
                self._cancel(request.get("params"))
            debug(f"notification {method}")
            return None
        cancelled = threading.Event()
        key = repr(request_id)
        with self._lock:
            self._running[key] = cancelled
            if self._closed:
                cancelled.set()
        try:
            context = context_for_message(
                request, legacy_version=self.legacy_version, legacy_capabilities=self.legacy_capabilities
            )
            debug(f"request {request_id} {method}")
            result = self._dispatch(method, request, context, notify=notify, principal=principal, cancelled=cancelled)
        except JsonRpcError as exc:
            return None if cancelled.is_set() else error_response(request_id, exc.code, str(exc), data=exc.data)
        except Exception as exc:  # noqa: BLE001 — protocol boundary
            debug(f"internal error: {exc!r}")
            return error_response(request_id, INTERNAL_ERROR, str(exc) or "Internal error")
        finally:
            with self._lock:
                self._running.pop(key, None)
        if cancelled.is_set():
            debug(f"request {request_id} was cancelled; no response")
            return None
        return result_response(request_id, wrap_result(result, context))

    def _cancel(self, params: Any) -> None:
        if not isinstance(params, dict):
            return
        with self._lock:
            event = self._running.get(repr(params.get("requestId")))
        if event is not None:
            event.set()

    def cancel_all(self) -> None:
        """The client went away: stop waiting on every call still running.

        A call waiting on a job cancels that job. Jobs returned as tasks are
        not waited on here, so they keep running for a later tasks/get.
        """
        with self._lock:
            self._closed = True
            events = list(self._running.values())
        for event in events:
            event.set()

    def batch_allowed(self, messages: list[Any]) -> bool:
        """JSON-RPC batches exist only in the 2024-11-05 and 2025-03-26 revisions."""
        if self.legacy_version in BATCH_LEGACY_VERSIONS:
            return True
        for item in messages:
            if isinstance(item, dict) and item.get("method") == "initialize":
                params = item.get("params") if isinstance(item.get("params"), dict) else {}
                return params.get("protocolVersion") in BATCH_LEGACY_VERSIONS
        return False

    def _dispatch(self, method: str, request: dict[str, Any], context: ProtocolContext, *,
                  notify: Notify | None, principal: str, cancelled: threading.Event) -> dict[str, Any]:
        params = request.get("params") if isinstance(request.get("params"), dict) else {}
        if method == "initialize":
            if context.is_modern:
                raise JsonRpcError(METHOD_NOT_FOUND, "initialize is a legacy method; use per-request _meta with server/discover.",
                                   data={"supported": [MODERN_VERSION]})
            self.legacy_version = context.version
            self.legacy_capabilities = context.client_capabilities
            return {
                "protocolVersion": context.version,
                "capabilities": server_capabilities(context, self.profile),
                "serverInfo": SERVER_INFO,
                "instructions": SERVER_INSTRUCTIONS,
            }
        if method == "server/discover":
            return {
                "supportedVersions": [MODERN_VERSION],
                "capabilities": server_capabilities(context, self.profile),
                "instructions": SERVER_INSTRUCTIONS,
            }
        if method in ("ping", "logging/setLevel") and not context.is_modern:
            return {}  # 2026-07-28 removed both
        if method == "tools/list":
            return {"tools": tool_list(context)}
        if method == "tools/call":
            return self._tools_call(params, context, notify=notify, principal=principal, cancelled=cancelled)
        if method in TASK_METHODS:
            return self._task(method, params, context, principal=principal)
        if method == "resources/list":
            return {"resources": RESOURCES}
        if method == "resources/templates/list":
            return {"resourceTemplates": RESOURCE_TEMPLATES}
        if method == "resources/read":
            uri = params.get("uri")
            if not isinstance(uri, str) or not uri:
                raise JsonRpcError(INVALID_PARAMS, "resources/read requires uri")
            if context.is_modern and uri.startswith(SKILL_SCHEME):
                return read_skill_file(uri)
            try:
                return read_resource(uri)
            except JsonRpcError as exc:
                if context.is_modern and exc.code == RESOURCE_NOT_FOUND:
                    raise JsonRpcError(INVALID_PARAMS, str(exc), data=exc.data) from exc
                raise
        if context.is_modern and method == "skills/list":
            return skills_list()
        if context.is_modern and method == "skills/get":
            return skill_get(params.get("uri"))
        if method == "prompts/list":
            return {"prompts": PROMPTS}
        if method == "prompts/get":
            name = params.get("name")
            if not isinstance(name, str) or not name:
                raise JsonRpcError(INVALID_PARAMS, "prompts/get requires name")
            arguments = params.get("arguments")
            if arguments is not None and not isinstance(arguments, dict):
                raise JsonRpcError(INVALID_PARAMS, "prompts/get arguments must be an object")
            return get_prompt(name, arguments)
        raise JsonRpcError(METHOD_NOT_FOUND, f"Method not found: {method}")

    def _tools_call(self, params: dict[str, Any], context: ProtocolContext, *, notify: Notify | None,
                    principal: str, cancelled: threading.Event) -> dict[str, Any]:
        name = params.get("name")
        if not isinstance(name, str) or not name:
            raise JsonRpcError(INVALID_PARAMS, "tools/call requires name")
        tool = TOOLS_BY_NAME.get(name)
        if tool is None:
            raise JsonRpcError(INVALID_PARAMS, f"Unknown tool: {name}", data={"availableTools": list(TOOLS_BY_NAME)})
        arguments = validate(tool, params.get("arguments"))
        ctx = CallContext(
            protocol=context, profile=self.profile, principal=principal,
            request_state=params.get("requestState"), cancelled=cancelled, transfers=self.transfers,
            progress=self._progress_sender(params, notify),
        )
        return call(tool, arguments, ctx)

    @staticmethod
    def _progress_sender(params: dict[str, Any], notify: Notify | None):
        meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
        token = meta.get("progressToken")
        if notify is None or not isinstance(token, (str, int)) or isinstance(token, bool):
            return None
        last = [-1.0]

        def send(fraction: float, message: str) -> None:
            # Progress must increase; a repeated value with a new message still moves it on.
            value = max(fraction, last[0] + 0.0001)
            last[0] = value
            notify({"jsonrpc": "2.0", "method": "notifications/progress",
                    "params": {"progressToken": token, "progress": round(value, 4), "total": 1.0, "message": message}})

        return send

    def _task(self, method: str, params: dict[str, Any], context: ProtocolContext, *, principal: str) -> dict[str, Any]:
        if not context.tasks:
            raise JsonRpcError(MISSING_CLIENT_CAPABILITY, "Missing required client capability", data=TASK_REQUIRED)
        task_id = params.get("taskId")
        status = jobs.read_status(task_id) if isinstance(task_id, str) else None
        if status is None:
            raise JsonRpcError(INVALID_PARAMS, f"Unknown task: {task_id!r}. Tasks last 48 hours.")
        if method == "tasks/update":
            return {}  # Frames tasks never ask for input, so there is nothing to answer.
        if method == "tasks/cancel":
            if status.get("status") not in jobs.TERMINAL:
                jobs.cancel(task_id)
            return {}
        fields = task_fields(task_id, status)
        state = fields["status"]
        if state == "completed":
            ctx = CallContext(protocol=context, profile=self.profile, principal=principal, transfers=self.transfers)
            fields["result"] = {"resultType": "complete", **finished_result(task_id, status, ctx)}
        elif state == "failed":
            error = status.get("error") or {}
            fields["error"] = {"code": int(error.get("code") or INTERNAL_ERROR),
                               "message": str(error.get("message") or status.get("statusMessage") or "The job failed.")}
        elif state not in ("working", "cancelled"):
            fields["status"] = "working"
        return fields


def batch_error() -> dict[str, Any]:
    return error_response(None, INVALID_REQUEST, "JSON-RPC batches are not accepted for this protocol version")
