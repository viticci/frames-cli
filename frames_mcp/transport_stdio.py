"""Newline-delimited JSON-RPC over stdin/stdout."""

from __future__ import annotations

import io
import os
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any, TextIO

from .jsonrpc import INVALID_REQUEST, JsonRpcError, encode, error_response, is_notification, parse_line
from .server import Dispatcher, batch_error


class _StdoutSink:
    encoding = "utf-8"
    errors = "replace"

    def write(self, data: str) -> int:
        return len(data)

    def flush(self) -> None:
        return None

    def isatty(self) -> bool:
        return False


def hijack_stdout() -> TextIO:
    rpc_fd = os.dup(1)
    devnull_fd = os.open(os.devnull, os.O_WRONLY)
    try:
        os.dup2(devnull_fd, 1)
    finally:
        os.close(devnull_fd)
    sys.stdout = _StdoutSink()
    return os.fdopen(rpc_fd, "w", encoding="utf-8", buffering=1)


def serve_stdio(
    dispatcher: Dispatcher,
    *,
    stdin: TextIO | None = None,
    stdout: TextIO | None = None,
    max_workers: int = 8,
) -> int:
    if stdout is None:
        stdout = hijack_stdout()
    if stdin is None:
        stdin = io.TextIOWrapper(sys.stdin.buffer, encoding="utf-8", errors="replace")
    write_lock = threading.Lock()

    def send(payload: Any) -> None:
        if payload is None:
            return
        with write_lock:
            stdout.write(encode(payload) + "\n")
            stdout.flush()

    def answer(message: Any) -> None:
        # Progress notifications for this request go out on the same pipe.
        send(dispatcher.handle(message, notify=send))

    def answer_batch(batch: list[Any]) -> None:
        responses = [response for response in (dispatcher.handle(item, notify=send) for item in batch) if response is not None]
        send(responses or None)

    pool = ThreadPoolExecutor(max_workers=max(1, max_workers), thread_name_prefix="frames-mcp-rpc")
    try:
        for line in iter(stdin.readline, ""):
            if not line.strip():
                continue
            try:
                payload = parse_line(line)
            except JsonRpcError as exc:
                send(error_response(None, exc.code, str(exc)))
                continue
            if isinstance(payload, list):
                if not dispatcher.batch_allowed(payload):
                    send(batch_error())
                elif payload:
                    pool.submit(answer_batch, payload)
                else:
                    send(error_response(None, INVALID_REQUEST))
            elif not isinstance(payload, dict):
                send(error_response(None, INVALID_REQUEST))
            elif is_notification(payload) or payload.get("method") == "initialize":
                answer(payload)
            else:
                pool.submit(answer, payload)
    finally:
        # stdin closed: the app quit or dropped Frames. Nobody will read these answers.
        dispatcher.cancel_all()
        pool.shutdown(wait=True)
    return 0
