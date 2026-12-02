"""Streamable HTTP transport plus loopback endpoint config and LaunchAgent."""

from __future__ import annotations

import base64
import errno
import fcntl
import hashlib
import hmac
import re
from contextlib import contextmanager
import http.server
import json
import os
import plistlib
import secrets
import stat
import tempfile
import subprocess
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from . import launch_agents
from .paths import config_dir, ensure_private_dir
from . import HTTP_AGENT_LABEL, HTTP_DEFAULT_PORT, SERVER_NAME
from . import credentials
from .jsonrpc import (
    HEADER_MISMATCH,
    INVALID_PARAMS,
    INVALID_REQUEST,
    METHOD_NOT_FOUND,
    PARSE_ERROR,
    UNSUPPORTED_PROTOCOL_VERSION,
    error_response,
    is_notification,
    loads,
)
from .protocol import (
    CLIENT_CAPABILITIES_META,
    HTTP,
    MISSING_CLIENT_CAPABILITY,
    LATEST_LEGACY_VERSION,
    LEGACY_VERSIONS,
    MODERN_VERSION,
    PROTOCOL_VERSION_META,
    SERVER_INFO,
)
from .server import Dispatcher, batch_error, debug
from .uploads import FileTransfers

PRINCIPAL = "tailnet-token"  # one bearer token, so one caller identity
TRANSFER_PATH = re.compile(r"^(?:/[A-Za-z0-9._~-]+)*?/(uploads|downloads)/([A-Za-z0-9_-]{16,64})$")

HTTP_MAX_BODY = 8 * 1024 * 1024
HTTP_HEALTH_PATH = "/health"
HEALTH_NONCE = re.compile(r"[0-9a-f]{32}")


def health_proof(token: str, nonce: str) -> str:
    """What `/health?nonce=…` answers: proof that the server holds the token.

    Any account on this Mac can listen on the endpoint's port while Frames is
    not running. A program doing that cannot compute this, so a health check
    that asks for it cannot be fooled into calling an impostor healthy.
    """
    return hmac.new(token.encode("utf-8"), f"frames-health:{nonce}".encode("utf-8"), hashlib.sha256).hexdigest()
# Which body field the Mcp-Name header repeats (2026-07-28 transport, Tasks extension).
NAME_FIELDS = {
    "tools/call": "name", "prompts/get": "name", "resources/read": "uri",
    "tasks/get": "taskId", "tasks/update": "taskId", "tasks/cancel": "taskId",
}
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
SUPPORTED_VERSIONS = (MODERN_VERSION, *LEGACY_VERSIONS)
HTTP_CONFIG_FILENAME = "mcp-http.json"


def host_of(value: str | None) -> str:
    """The host name in an Origin URL or a Host header, lowercased.

    `urlsplit` drops userinfo, so `http://localhost@example.com` is
    example.com, not loopback. A value it cannot parse, such as
    `http://[::1]@example.com`, comes back whole, which no allowed-host
    list contains.
    """

    if not value:
        return ""
    candidate = value.strip()
    try:
        parsed = urllib.parse.urlsplit(candidate if "://" in candidate else f"//{candidate}")
        return (parsed.hostname or "").lower()
    except ValueError:
        return candidate.lower()


def _decode_header_value(value: str) -> str:
    if value.startswith("=?base64?") and value.endswith("?="):
        try:
            return base64.b64decode(value[len("=?base64?") : -2], validate=True).decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            return value
    return value


def _http_status_for_error(code: int) -> int:
    if code == METHOD_NOT_FOUND:
        return 404
    if code in (INVALID_PARAMS, HEADER_MISMATCH, UNSUPPORTED_PROTOCOL_VERSION, INVALID_REQUEST, PARSE_ERROR,
                MISSING_CLIENT_CAPABILITY):
        return 400
    return 500


class HTTPError(Exception):
    def __init__(self, status: int, code: int, message: str):
        super().__init__(message)
        self.status = status
        self.code = code


class MCPHTTPHandler(http.server.BaseHTTPRequestHandler):
    server_version = "frames-mcp"
    sys_version = ""
    protocol_version = "HTTP/1.1"
    timeout = 120

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        # Request paths and parse errors may contain credentials sent by mistake.
        debug("http request completed")

    @property
    def endpoint(self) -> "MCPHTTPServer":
        return self.server  # type: ignore[return-value]

    def _send_json(self, status: int, payload: Any, headers: dict[str, str] | None = None) -> None:
        body = b"" if payload is None else json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        if body:
            self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _send_error(self, status: int, code: int, message: str, *, request_id: Any = None, data: Any = None, headers: dict[str, str] | None = None) -> None:
        self._send_json(status, error_response(request_id, code, message, data=data), headers)

    def _origin_ok(self) -> bool:
        """Origin and Host checks, on every request, health included (DNS rebinding)."""
        origin = self.headers.get("Origin")
        allowed = self.endpoint.allowed_hosts
        if origin and (origin.lower() == "null" or host_of(origin) not in allowed):
            self._send_error(403, INVALID_REQUEST, "Origin not allowed")
            return False
        host = host_of(self.headers.get("Host"))
        if host and host not in allowed:
            self._send_error(403, INVALID_REQUEST, "Host not allowed")
            return False
        return True

    def _gate(self) -> bool:
        if not self._origin_ok():
            return False
        scheme, _, credential = self.headers.get("Authorization", "").strip().partition(" ")
        # Bytes, not str: `compare_digest` raises on a str with any non-ASCII
        # character, and one such header dropped the connection with a
        # traceback instead of answering 401.
        presented = credential.strip().encode("utf-8")
        if scheme.lower() != "bearer" or not secrets.compare_digest(presented, self.endpoint.token.encode("utf-8")):
            self._send_error(401, INVALID_REQUEST, "Authentication required", headers={"WWW-Authenticate": f'Bearer realm="{SERVER_NAME}"'})
            return False
        return True

    def _read_body(self) -> bytes:
        if self.headers.get("Transfer-Encoding") or len(self.headers.get_all("Content-Length", [])) > 1:
            self.close_connection = True
            raise HTTPError(400, INVALID_REQUEST, "Ambiguous request framing")
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self.close_connection = True
            raise HTTPError(400, INVALID_REQUEST, "Invalid Content-Length") from None
        if length < 0:
            # A negative size would read until the peer disconnects, without a cap.
            self.close_connection = True
            raise HTTPError(400, INVALID_REQUEST, "Invalid Content-Length")
        if length > HTTP_MAX_BODY:
            self.close_connection = True
            raise HTTPError(413, INVALID_REQUEST, "Request body too large")
        return self.rfile.read(length) if length else b""

    def _transfer(self) -> tuple[str, str] | None:
        """(`uploads` or `downloads`, id) when the path is a file transfer target.

        Tailscale Serve may or may not strip its `/frames` mount from the
        path, so the target is matched at the end.
        """
        match = TRANSFER_PATH.match(self.path.split("?", 1)[0])
        return (match.group(1), match.group(2)) if match else None

    def _drop_unread_body(self) -> None:
        """GET and DELETE read no body. If one came, close the connection.

        Left in place, its bytes would be read as the next request on a
        kept-alive connection.
        """
        lengths = self.headers.get_all("Content-Length", [])
        if self.headers.get("Transfer-Encoding") or any(length.strip() != "0" for length in lengths):
            self.close_connection = True

    def do_GET(self) -> None:  # noqa: N802
        self._drop_unread_body()
        path, _, query = self.path.partition("?")
        path = path.rstrip("/")
        if path == "" or path.endswith(HTTP_HEALTH_PATH):
            if not self._origin_ok():
                return
            payload = {"ok": True, "name": SERVER_NAME, "version": SERVER_INFO["version"], "transport": "streamable-http", "protocolVersions": list(SUPPORTED_VERSIONS)}
            nonce = urllib.parse.parse_qs(query).get("nonce", [""])[0]
            if HEALTH_NONCE.fullmatch(nonce):
                payload["proof"] = health_proof(self.endpoint.token, nonce)
            self._send_json(200, payload)
            return
        if not self._gate():
            return
        transfer = self._transfer()
        if transfer and transfer[0] == "downloads":
            self._send_download(transfer[1])
            return
        self._send_error(405, INVALID_REQUEST, "This endpoint offers no server-initiated stream; use POST", headers={"Allow": "POST, DELETE"})

    def _send_download(self, token: str) -> None:
        entry = self.endpoint.transfers.download(token, PRINCIPAL)
        if entry is None:
            self._send_json(404, {"error": "No download at this address, or it expired."})
            return
        try:
            handle = open(entry.path, "rb")
        except OSError:
            self._send_json(404, {"error": "The file is gone."})
            return
        with handle:
            size = os.fstat(handle.fileno()).st_size
            self.send_response(200)
            self.send_header("Content-Type", entry.mime_type)
            self.send_header("Content-Length", str(size))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            while chunk := handle.read(1 << 20):
                self.wfile.write(chunk)

    def do_PUT(self) -> None:  # noqa: N802
        if not self._gate():
            self.close_connection = True
            return
        transfer = self._transfer()
        if not transfer or transfer[0] != "uploads":
            self.close_connection = True
            self._send_json(404, {"error": "Not an upload target."})
            return
        if self.headers.get("Transfer-Encoding") or len(self.headers.get_all("Content-Length", [])) != 1:
            self.close_connection = True
            self._send_json(411, {"error": "Send exactly one Content-Length and no Transfer-Encoding."})
            return
        try:
            length = int(self.headers["Content-Length"])
        except ValueError:
            length = -1
        if length < 0:
            self.close_connection = True
            self._send_json(400, {"error": "Invalid Content-Length."})
            return
        status, message = self.endpoint.transfers.receive(
            transfer[1], PRINCIPAL, length, self.headers.get("Content-Type"), self.rfile)
        if status >= 400:
            self.close_connection = True  # the unread body cannot be reused
        self._send_json(status, {"ok": status < 300, "message": message})

    def do_DELETE(self) -> None:  # noqa: N802
        self._drop_unread_body()
        if not self._gate():
            return
        session_id = self.headers.get("Mcp-Session-Id")
        if not session_id:
            self._send_json(405, None, {"Allow": "POST"})
            return
        self._send_json(200 if self.endpoint.drop_session(session_id) else 404, None)

    def do_POST(self) -> None:  # noqa: N802
        if not self._gate():
            self.close_connection = True
            return
        try:
            raw = self._read_body()
        except HTTPError as exc:
            self._send_error(exc.status, exc.code, str(exc))
            return
        try:
            message = loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError, RecursionError):
            self._send_error(400, PARSE_ERROR, "Parse error")
            return
        if self._is_modern(message):
            self._handle_modern(message)
        else:
            self._handle_legacy(message)

    def _is_modern(self, message: Any) -> bool:
        if self.headers.get("MCP-Protocol-Version") == MODERN_VERSION:
            return True
        if not isinstance(message, dict):
            return False
        params = message.get("params")
        meta = params.get("_meta") if isinstance(params, dict) else None
        return isinstance(meta, dict) and (PROTOCOL_VERSION_META in meta or CLIENT_CAPABILITIES_META in meta)

    def _check_modern_headers(self, message: dict[str, Any]) -> None:
        params = message.get("params") if isinstance(message.get("params"), dict) else {}
        meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
        header_version = self.headers.get("MCP-Protocol-Version")
        if header_version is None:
            raise HTTPError(400, HEADER_MISMATCH, "Header mismatch: MCP-Protocol-Version header is required")
        body_version = meta.get(PROTOCOL_VERSION_META)
        if body_version is None:
            raise HTTPError(400, INVALID_PARAMS, f"Modern MCP requests require {PROTOCOL_VERSION_META} in params._meta")
        if header_version != body_version:
            raise HTTPError(400, HEADER_MISMATCH, f"Header mismatch: MCP-Protocol-Version header {header_version!r} does not match the body's {body_version!r}")
        method = message.get("method")
        header_method = self.headers.get("Mcp-Method")
        if header_method is None:
            raise HTTPError(400, HEADER_MISMATCH, "Header mismatch: Mcp-Method header is required")
        if header_method != method:
            raise HTTPError(400, HEADER_MISMATCH, f"Header mismatch: Mcp-Method header {header_method!r} does not match the body's {method!r}")
        name_field = NAME_FIELDS.get(str(method))
        if name_field:
            body_name = params.get(name_field)
            header_name = self.headers.get("Mcp-Name")
            if header_name is None:
                raise HTTPError(400, HEADER_MISMATCH, "Header mismatch: Mcp-Name header is required")
            if _decode_header_value(header_name) != body_name:
                raise HTTPError(400, HEADER_MISMATCH, f"Header mismatch: Mcp-Name header {header_name!r} does not match the body's {name_field} {body_name!r}")

    def _handle_modern(self, message: Any) -> None:
        if not isinstance(message, dict):
            self._send_error(400, INVALID_REQUEST, "Modern MCP requests are single JSON-RPC objects")
            return
        try:
            self._check_modern_headers(message)
        except HTTPError as exc:
            self._send_error(exc.status, exc.code, str(exc), request_id=message.get("id"))
            return
        headers = {"MCP-Protocol-Version": MODERN_VERSION}
        response = self.endpoint.stateless.handle(message, principal=PRINCIPAL)
        if response is None:
            self._send_json(202, None, headers)
            return
        status = _http_status_for_error(response["error"]["code"]) if "error" in response else 200
        self._send_json(status, response, headers)

    def _handle_legacy(self, message: Any) -> None:
        header_version = self.headers.get("MCP-Protocol-Version")
        if header_version and header_version not in SUPPORTED_VERSIONS:
            request_id = message.get("id") if isinstance(message, dict) else None
            self._send_error(400, UNSUPPORTED_PROTOCOL_VERSION, "Unsupported protocol version", request_id=request_id,
                             data={"supported": list(SUPPORTED_VERSIONS), "requested": header_version})
            return
        headers: dict[str, str] = {}
        session_id = self.headers.get("Mcp-Session-Id")
        if isinstance(message, dict) and message.get("method") == "initialize":
            session_id, dispatcher = self.endpoint.new_session()
            headers["Mcp-Session-Id"] = session_id
        elif session_id:
            dispatcher = self.endpoint.session(session_id)
            if dispatcher is None:
                self._send_error(404, INVALID_REQUEST, "Session not found; send initialize again")
                return
        else:
            dispatcher = self.endpoint.anonymous
        if isinstance(message, list):
            if not dispatcher.batch_allowed(message):
                self._send_json(400, batch_error(), headers)
                return
            responses = [item for item in (dispatcher.handle(entry, principal=PRINCIPAL) for entry in message) if item is not None]
            headers["MCP-Protocol-Version"] = dispatcher.legacy_version or LATEST_LEGACY_VERSION
            self._send_json(200 if responses else 202, responses or None, headers)
            return
        response = dispatcher.handle(message, principal=PRINCIPAL)
        headers["MCP-Protocol-Version"] = dispatcher.legacy_version or LATEST_LEGACY_VERSION
        if response is None or (isinstance(message, dict) and is_notification(message)):
            self._send_json(202, None, headers)
            return
        self._send_json(200, response, headers)


class MCPHTTPServer(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address: tuple[str, int], *, token: str, allowed_hosts: frozenset[str] = LOOPBACK_HOSTS,
                 transfers: FileTransfers | None = None):
        super().__init__(address, MCPHTTPHandler)
        self.token = token
        self.allowed_hosts = allowed_hosts
        self.transfers = transfers or FileTransfers()
        self.stateless = Dispatcher(profile=HTTP, transfers=self.transfers)
        self.anonymous = Dispatcher(profile=HTTP, transfers=self.transfers)
        self._sessions: dict[str, Dispatcher] = {}

    def new_session(self) -> tuple[str, Dispatcher]:
        session_id = uuid.uuid4().hex
        dispatcher = Dispatcher(profile=HTTP, transfers=self.transfers)
        self._sessions[session_id] = dispatcher
        return session_id, dispatcher

    def session(self, session_id: str) -> Dispatcher | None:
        return self._sessions.get(session_id)

    def drop_session(self, session_id: str) -> bool:
        return self._sessions.pop(session_id, None) is not None


def serve_http(config: dict[str, Any]) -> int:
    host = str(config.get("host") or "127.0.0.1")
    if host != "127.0.0.1":
        raise credentials.CredentialError("The HTTP endpoint must listen on 127.0.0.1.")
    port = int(config.get("port") or HTTP_DEFAULT_PORT)
    try:
        httpd = MCPHTTPServer((host, port), token=str(config["token"]), allowed_hosts=allowed_hosts_for(config))
    except OSError as exc:
        if exc.errno == errno.EADDRINUSE:
            _stop_serving_to_impostor(config)
        raise
    _restore_withdrawn_mount(config)
    debug(f"streamable HTTP endpoint on http://{host}:{port}/ (bearer token required)")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0


def _stop_serving_to_impostor(config: dict[str, Any]) -> None:
    """The port is taken. Unless Frames holds it, stop sending tailnet requests there.

    Tailscale Serve forwards each request, token included, to whatever
    listens on the port. Another account on this Mac can take the port while
    Frames restarts, so the mount is withdrawn until Frames has the port back.
    """
    tailnet = config.get("tailscale")
    if not isinstance(tailnet, dict) or tailnet.get("withdrawn") or http_health(config)["ok"]:
        return
    from . import tailscale

    debug(f"port {config.get('port')} is held by another program; withdrawing the Tailscale Serve mount")
    try:
        if tailscale.mount_target(tailscale.MOUNT_PATH) is not None:
            tailscale.withdraw_path(path=tailscale.MOUNT_PATH)
        _mark_mount_withdrawn(True)
    except (tailscale.TailnetError, OSError) as exc:
        debug(f"could not withdraw the Tailscale Serve mount: {exc}")


def _restore_withdrawn_mount(config: dict[str, Any]) -> None:
    """Publish the mount again after `_stop_serving_to_impostor` took it down."""
    tailnet = config.get("tailscale")
    if not isinstance(tailnet, dict) or not tailnet.get("withdrawn"):
        return
    from . import tailscale

    try:
        tailscale.publish_path(path=tailscale.MOUNT_PATH, target=f"http://127.0.0.1:{config.get('port', HTTP_DEFAULT_PORT)}")
        _mark_mount_withdrawn(False)
    except (tailscale.TailnetError, OSError) as exc:
        debug(f"could not publish the Tailscale Serve mount again: {exc}")


def _mark_mount_withdrawn(withdrawn: bool) -> None:
    stored = load_http_config()
    if not stored or not isinstance(stored.get("tailscale"), dict):
        return
    if withdrawn:
        stored["tailscale"]["withdrawn"] = True
    else:
        stored["tailscale"].pop("withdrawn", None)
    save_http_config(stored)


def http_config_path() -> Path:
    return ensure_private_dir(config_dir()) / HTTP_CONFIG_FILENAME


def load_http_config(path: Path | None = None) -> dict[str, Any] | None:
    """Read metadata without accessing Keychain or changing an existing installation."""
    path = path or http_config_path()
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(mode):
        raise credentials.CredentialError("The endpoint config must be a regular file, not a symlink.")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise credentials.CredentialError("The endpoint config is unreadable. Restore it before configuring remote access.") from None
    if not isinstance(value, dict) or not (
        isinstance(value.get("token"), str) and value["token"] or value.get("tokenStorage") == "keychain"
    ):
        raise credentials.CredentialError("The endpoint config has no credential reference. Restore it before continuing.")
    port = value.get("port", HTTP_DEFAULT_PORT)
    if type(port) is not int or not 1 <= port <= 65535 or value.get("host", "127.0.0.1") != "127.0.0.1":
        raise credentials.CredentialError("The endpoint requires host 127.0.0.1 and a port from 1 to 65535.")
    return value


@contextmanager
def _config_lock(path: Path):
    """Serialize migration and rotation across CLI and service processes."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    descriptor = os.open(path.with_suffix(".lock"), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        yield
    finally:
        os.close(descriptor)


def save_http_config(config: dict[str, Any], path: Path | None = None) -> Path:
    path = path or http_config_path()
    with _config_lock(path):
        return _save_http_config(config, path)


def _save_http_config(config: dict[str, Any], path: Path | None = None) -> Path:
    """Write metadata atomically, saving any supplied credential to Keychain first."""
    path = path or http_config_path()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.is_symlink():
        raise credentials.CredentialError("Refusing a symlink for the endpoint config.")
    stored = {key: value for key, value in config.items() if key != "token"}
    if "token" in config:
        credentials.write(path, config["token"])
    stored.update(version=2, tokenStorage="keychain")
    fd, temporary = tempfile.mkstemp(prefix=".mcp-http-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(stored, indent=2, ensure_ascii=False) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return path


MISSING_TOKEN = ("The endpoint token is missing from Keychain. Run `frames mcp token --rotate` to make a new one, "
                 "then give it to your other devices.")


def ensure_http_config(*, port: int | None = None, path: Path | None = None) -> dict[str, Any]:
    path = path or http_config_path()
    with _config_lock(path):
        return _ensure_http_config(port=port, path=path)


def _ensure_http_config(*, port: int | None = None, path: Path, replacing_token: bool = False) -> dict[str, Any]:
    """The endpoint config with its token. `replacing_token` lets a rotation go ahead
    when the Keychain no longer has the old token; nothing else makes a token silently."""
    if port is not None and (type(port) is not int or not 1 <= port <= 65535):
        raise credentials.CredentialError("The endpoint port must be from 1 to 65535.")
    path = path or http_config_path()
    config = load_http_config(path)
    if config is None:
        config = {"host": "127.0.0.1", "port": port or HTTP_DEFAULT_PORT,
                  "token": credentials.read(path) or secrets.token_urlsafe(32),
                  "createdAt": datetime.now().isoformat(timespec="seconds")}
    elif "token" not in config:
        token = credentials.read(path)
        if token:
            config["token"] = token
        elif not replacing_token:
            raise credentials.CredentialError(MISSING_TOKEN)
    if port is not None:
        config["port"] = port
    config.setdefault("host", "127.0.0.1")
    config.setdefault("port", HTTP_DEFAULT_PORT)
    _save_http_config(config, path)
    return config


def rotate_http_token(path: Path | None = None) -> dict[str, Any]:
    path = path or http_config_path()
    with _config_lock(path):
        config = _ensure_http_config(path=path, replacing_token=True)
        config["token"] = secrets.token_urlsafe(32)
        config["rotatedAt"] = datetime.now().isoformat(timespec="seconds")
        _save_http_config(config, path)
        return config


def allowed_hosts_for(config: dict[str, Any]) -> frozenset[str]:
    hosts = set(LOOPBACK_HOSTS)
    tailscale = config.get("tailscale") if isinstance(config.get("tailscale"), dict) else {}
    if tailscale.get("hostname"):
        hosts.add(str(tailscale["hostname"]).lower())
    hosts.update(str(ip).lower() for ip in tailscale.get("ips") or [])
    hosts.update(str(extra).lower() for extra in config.get("allowedHosts") or [])
    return frozenset(hosts)


def http_health(config: dict[str, Any], *, timeout: float = 2.0) -> dict[str, Any]:
    """Whether Frames's own server answers on the endpoint's port.

    The answer must prove it holds the token, so another program listening
    on the port is not reported as healthy.
    """
    base = f"http://{config.get('host', '127.0.0.1')}:{config.get('port', HTTP_DEFAULT_PORT)}{HTTP_HEALTH_PATH}"
    try:
        token = config.get("token") or credentials.read(http_config_path())
    except credentials.CredentialError as exc:
        return {"ok": False, "url": base, "unchecked": True, "error": str(exc)}
    if not token:
        return {"ok": False, "url": base, "unchecked": True, "error": MISSING_TOKEN}
    nonce = secrets.token_hex(16)
    try:
        with urllib.request.urlopen(f"{base}?nonce={nonce}", timeout=timeout) as response:  # noqa: S310
            payload = json.loads(response.read(65537).decode("utf-8"))
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return {"ok": False, "url": base, "error": str(getattr(exc, "reason", exc))}
    if not isinstance(payload, dict) or payload.get("ok") is not True or payload.get("name") != SERVER_NAME:
        return {"ok": False, "url": base, "error": "Something else answered on the endpoint's port."}
    if not secrets.compare_digest(str(payload.get("proof") or ""), health_proof(str(token), nonce)):
        return {"ok": False, "url": base, "version": payload.get("version"),
                "error": "The program on the endpoint's port does not hold the Frames token."}
    return {"ok": True, "version": payload.get("version"), "url": base}


def http_agent_plist_path() -> Path:
    directory = os.environ.get("FRAMES_LAUNCH_AGENT_DIR")
    base = Path(directory).expanduser() if directory else Path.home() / "Library" / "LaunchAgents"
    return base / f"{HTTP_AGENT_LABEL}.plist"


def http_agent_log_path() -> Path:
    return Path.home() / "Library" / "Logs" / "Frames" / "mcp-http.log"


def http_agent_plist(launcher: Path) -> dict[str, Any]:
    return {
        "Label": HTTP_AGENT_LABEL,
        "ProgramArguments": [str(launcher), "mcp", "serve", "--http"],
        "RunAtLoad": True,
        "KeepAlive": True,
        "LimitLoadToSessionType": "Aqua",
        # Someone is waiting on every request. `Background` runs below all
        # other work, and a busy Mac then took a minute to answer.
        "ProcessType": "Interactive",
        "EnvironmentVariables": {"NO_COLOR": "1", "PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"},
        "StandardOutPath": str(http_agent_log_path()),
        "StandardErrorPath": str(http_agent_log_path()),
    }


def http_agent_status() -> dict[str, Any]:
    plist = http_agent_plist_path()
    status = {"label": HTTP_AGENT_LABEL, "plist": str(plist), "installed": plist.is_file(), "loaded": False, "running": False}
    try:
        result = subprocess.run(["/bin/launchctl", "print", f"{launch_agents.domain()}/{HTTP_AGENT_LABEL}"], capture_output=True, text=True, timeout=8, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return status
    if result.returncode == 0:
        status["loaded"] = True
        status["running"] = "pid = " in result.stdout
        for line in result.stdout.splitlines():
            key, _, value = line.strip().partition(" = ")
            if key == "pid" and value.isdigit():
                status["pid"] = int(value)
                break
    return status


def install_http_agent(launcher: Path) -> dict[str, Any]:
    plist = http_agent_plist_path()
    plist.parent.mkdir(parents=True, exist_ok=True)
    http_agent_log_path().parent.mkdir(parents=True, exist_ok=True)
    plist.write_bytes(plistlib.dumps(http_agent_plist(launcher), sort_keys=False))
    plist.chmod(0o644)
    try:
        launch_agents.bootstrap(HTTP_AGENT_LABEL, plist)
    except launch_agents.LaunchAgentError as exc:
        return {"ok": False, "error": str(exc), "plist": str(plist)}
    return {"ok": True, "plist": str(plist)}


def remove_http_agent() -> dict[str, Any]:
    plist = http_agent_plist_path()
    launch_agents.bootout(HTTP_AGENT_LABEL)
    existed = plist.is_file()
    if existed:
        plist.unlink()
    return {"ok": True, "plist": str(plist), "removed": existed}


def restart_http_agent() -> bool:
    """Restart the endpoint under the LaunchAgent this version defines.

    An upgrade calls this, so the service picks up a changed definition as
    well as the new client code. The launcher stays the one it was installed
    with.
    """
    try:
        launcher = plistlib.loads(http_agent_plist_path().read_bytes())["ProgramArguments"][0]
    except (OSError, ValueError, LookupError, TypeError):
        return False
    return bool(install_http_agent(Path(str(launcher)))["ok"])
