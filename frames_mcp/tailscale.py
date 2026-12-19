"""Serve the MCP endpoint to other devices over Tailscale Serve /frames."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from . import HTTP_DEFAULT_PORT, SERVER_NAME
from .credentials import CredentialError
from .launcher import quote
from .http_transport import (
    ensure_http_config,
    http_agent_status,
    http_health,
    install_http_agent,
    load_http_config,
    remove_http_agent,
    save_http_config,
)

TAILSCALE_DOWNLOAD_URL = "https://tailscale.com/download/mac"
MOUNT_PATH = f"/{SERVER_NAME}"
CLIENT_ID = "tailscale"
CLIENT_NAME = "Your other devices (Tailscale)"
STATUS_LIMIT = 1024 * 1024
# Where Tailscale installs its command when it isn't on PATH.
TAILSCALE_LOCATIONS = (
    "/usr/local/bin/tailscale",
    "/opt/homebrew/bin/tailscale",
    "/Applications/Tailscale.app/Contents/MacOS/Tailscale",
)


class TailnetError(RuntimeError):
    pass


def tailscale_path() -> Path | None:
    # os.path.isfile, not Path.is_file: /usr/local/bin can belong to root alone,
    # and up to Python 3.13 the Path version raises there.
    override = os.environ.get("FRAMES_TAILSCALE_PATH")
    if override:
        candidate = Path(override).expanduser()
        return candidate if os.path.isfile(candidate) else None
    found = shutil.which("tailscale")
    if found:
        return Path(found)
    for location in TAILSCALE_LOCATIONS:
        if os.path.isfile(location):
            return Path(location)
    return None


def _run(arguments: list[str], *, timeout: int) -> subprocess.CompletedProcess | None:
    binary = tailscale_path()
    if not binary:
        return None
    try:
        return subprocess.run(
            [str(binary), *arguments],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None


def _bounded_json(proc: subprocess.CompletedProcess | None) -> dict:
    if proc is None or proc.returncode != 0:
        return {}
    stdout = proc.stdout if isinstance(proc.stdout, str) else ""
    if len(stdout.encode("utf-8")) > STATUS_LIMIT:
        return {}
    try:
        payload = json.loads(stdout)
    except (UnicodeError, json.JSONDecodeError, RecursionError):
        return {}
    return payload if isinstance(payload, dict) else {}


def tailscale_status() -> dict[str, Any]:
    binary = tailscale_path()
    if not binary:
        return {"installed": False, "ready": False, "state": "not_installed", "downloadUrl": TAILSCALE_DOWNLOAD_URL}
    payload = _bounded_json(_run(["status", "--json"], timeout=8))
    self_info = payload.get("Self") if isinstance(payload.get("Self"), dict) else {}
    raw_dns_name = self_info.get("DNSName")
    dns_name = raw_dns_name.rstrip(".") if isinstance(raw_dns_name, str) else ""
    raw_backend = payload.get("BackendState")
    backend = raw_backend if isinstance(raw_backend, str) and raw_backend else "Unknown"
    raw_ips = self_info.get("TailscaleIPs")
    ips = [ip for ip in raw_ips if isinstance(ip, str)] if isinstance(raw_ips, list) else []
    cert_domains = payload.get("CertDomains")
    tailnet = payload.get("CurrentTailnet") if isinstance(payload.get("CurrentTailnet"), dict) else {}
    ready = backend == "Running" and bool(dns_name)
    return {
        "installed": True,
        "path": str(binary),
        "ready": ready,
        "state": "ready" if ready else "needs_sign_in",
        "backendState": backend,
        "dnsName": dns_name or None,
        "ips": ips,
        "magicDNS": bool(tailnet.get("MagicDNSEnabled")),
        "https": bool(dns_name and isinstance(cert_domains, list) and dns_name in cert_domains),
        "downloadUrl": TAILSCALE_DOWNLOAD_URL,
    }


def mount_target(path: str) -> str | None:
    payload = _bounded_json(_run(["serve", "status", "--json"], timeout=8))
    web = payload.get("Web")
    if not isinstance(web, dict):
        return None
    for key, value in web.items():
        if not isinstance(key, str) or not isinstance(value, dict):
            continue
        _, separator, raw_port = key.rpartition(":")
        if separator and raw_port != "443":
            continue
        handlers = value.get("Handlers")
        handler = handlers.get(path) if isinstance(handlers, dict) else None
        proxy = handler.get("Proxy") if isinstance(handler, dict) else None
        if isinstance(proxy, str):
            return proxy
    return None


def require_private_serve() -> None:
    """Do not add a Frames endpoint to a port exposed by Tailscale Funnel."""
    result = _run(["serve", "status", "--json"], timeout=8)
    if result is None or result.returncode:
        raise TailnetError("Could not verify Tailscale Serve privacy. No endpoint was published.")
    try:
        payload = json.loads(result.stdout)
    except (ValueError, TypeError):
        raise TailnetError("Could not read Tailscale Serve settings. No endpoint was published.") from None
    if not isinstance(payload, dict):
        raise TailnetError("Unexpected Tailscale Serve settings. No endpoint was published.")
    funnel = payload.get("AllowFunnel", {})
    if not isinstance(funnel, dict) or any(enabled and str(address).endswith(":443") for address, enabled in funnel.items()):
        raise TailnetError("Tailscale Funnel exposes port 443 publicly. Turn it off before enabling Frames.")


def _same_target(found: str | None, target: str) -> bool:
    """Tailscale may record a proxy target with or without a trailing slash."""

    return found is not None and found.rstrip("/") == target.rstrip("/")


def publish_path(*, path: str, target: str, previous: str | None = None) -> None:
    """Point `path` on the tailnet at `target`.

    A mount already there is replaced only when it is Frames's own
    `previous` target, as after a port change. Anything else is refused.
    """

    parsed = urlsplit(target)
    if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost"}:
        raise TailnetError(f"refusing to publish a non-loopback target: {target}")
    if not path.startswith("/") or len(path) < 2:
        raise TailnetError(f"invalid mount path: {path!r}")
    if not tailscale_path():
        raise TailnetError("Tailscale is not installed; install it from " + TAILSCALE_DOWNLOAD_URL)
    require_private_serve()
    existing = mount_target(path)
    ours = _same_target(existing, target) or (previous is not None and _same_target(existing, previous))
    if existing and not ours:
        raise TailnetError(f"{path} on the tailnet already serves {existing}")
    proc = _run(["serve", "--bg", "--yes", "--https=443", f"--set-path={path}", target], timeout=20)
    if proc is None:
        raise TailnetError("could not run the tailscale command")
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "tailscale serve failed").strip()
        raise TailnetError(f"could not configure Tailscale Serve: {detail}")
    require_private_serve()
    if not _same_target(mount_target(path), target):
        raise TailnetError("Tailscale did not publish the expected endpoint.")


def withdraw_path(*, path: str) -> None:
    if not path.startswith("/") or len(path) < 2:
        return
    result = _run(["serve", "--yes", "--https=443", f"--set-path={path}", "off"], timeout=15)
    if result is None or result.returncode or mount_target(path) is not None:
        raise TailnetError("Could not remove the Frames Tailscale Serve mount. Retry before uninstalling.")


def _target(config: dict[str, Any]) -> str:
    return f"http://127.0.0.1:{config.get('port', HTTP_DEFAULT_PORT)}"


def tailscale_url(config: dict[str, Any] | None) -> str | None:
    tailscale = config.get("tailscale") if isinstance(config, dict) and isinstance(config.get("tailscale"), dict) else None
    if not tailscale or not tailscale.get("hostname"):
        return None
    return f"https://{tailscale['hostname']}{tailscale.get('path') or MOUNT_PATH}"


def install(launcher: Path, *, port: int | None = None) -> dict[str, Any]:
    status = tailscale_status()
    entry: dict[str, Any] = {"client": CLIENT_ID, "name": CLIENT_NAME, "strategy": CLIENT_ID}
    if not status["installed"]:
        return {**entry, "ok": False, "error": f"Tailscale is not installed. Install it from {TAILSCALE_DOWNLOAD_URL}."}
    if not status["ready"] or not status["dnsName"]:
        return {**entry, "ok": False, "error": "Tailscale is installed but not connected. Open Tailscale, sign in, then rerun."}
    if not status["https"]:
        return {**entry, "ok": False, "error": "Enable MagicDNS and HTTPS certificates in the Tailscale admin console, then rerun."}
    try:
        require_private_serve()
    except TailnetError as exc:
        return {**entry, "ok": False, "error": str(exc)}
    # The target Frames published before this call. A new --port moves
    # the mount from it instead of tripping over it.
    saved = load_http_config()
    previous = _target(saved) if saved and saved.get("tailscale") else None
    config = ensure_http_config(port=port)
    config["tailscale"] = {"hostname": status["dnsName"], "ips": status["ips"], "path": MOUNT_PATH}
    save_http_config({key: value for key, value in config.items() if key != "token"})
    agent = install_http_agent(launcher)
    if not agent["ok"]:
        return {**entry, "ok": False, "error": f"Could not start the endpoint service: {agent['error']}"}
    try:
        publish_path(path=MOUNT_PATH, target=_target(config), previous=previous)
    except TailnetError as exc:
        return {**entry, "ok": False, "error": str(exc), "agent": agent}
    health = http_health(config)
    for _ in range(20):
        if health["ok"]:
            break
        time.sleep(0.25)
        health = http_health(config)
    return {
        **entry,
        "ok": bool(health["ok"]),
        "verified": bool(health["ok"]),
        "url": tailscale_url(config),
        "port": config["port"],
        "health": health,
        "agent": agent,
        "snippets": remote_snippets(config),
        "note": "Token stored in Keychain. Copy it with `frames mcp token --copy`. Connection commands: `frames mcp config --format tailscale`." if health["ok"] else "The endpoint did not become healthy. Run `frames mcp status`.",
    }


def remove() -> dict[str, Any]:
    config = load_http_config()
    withdrawn = False
    if config and tailscale_path():
        if _same_target(mount_target(MOUNT_PATH), _target(config)):
            try:
                withdraw_path(path=MOUNT_PATH)
            except TailnetError as exc:
                return {"client": CLIENT_ID, "ok": False, "error": str(exc)}
            withdrawn = True
    agent = remove_http_agent()
    if config and "tailscale" in config:
        config.pop("tailscale", None)
        save_http_config(config)
    return {"client": CLIENT_ID, "ok": True, "changed": withdrawn or agent["removed"]}


def state_text(view: dict[str, Any]) -> str:
    """One line for `mcp status`, doctor, and onboard."""

    if view.get("error"):
        return str(view["error"])
    if not view.get("installed"):
        return "Tailscale not installed"
    if view.get("configured"):
        if view.get("active"):
            return f"serving at {view.get('url')}"
        if view.get("healthUnchecked"):
            return f"could not check the endpoint. {view['healthUnchecked']}"
        missing = []
        if not view.get("agentRunning"):
            missing.append("service not running")
        if not view.get("served"):
            missing.append("Serve mount missing")
        if not view.get("healthy"):
            missing.append(f"not answering: {view['healthError']}" if view.get("healthError") else "not answering")
        detail = ", ".join(missing) if missing else "inactive"
        return f"configured but not serving ({detail}); run `frames mcp install --client tailscale` to repair"
    if not view.get("ready"):
        return "Tailscale installed but not connected"
    if not view.get("https"):
        return "available once MagicDNS and HTTPS certificates are enabled for the tailnet"
    return "available; run `frames mcp install --client tailscale`"


def overview() -> dict[str, Any]:
    status = tailscale_status()
    try:
        config = load_http_config()
    except CredentialError as exc:
        return {"installed": status["installed"], "ready": False, "error": str(exc)}
    configured = bool(config and config.get("tailscale"))
    result: dict[str, Any] = {
        "installed": status["installed"],
        "ready": status.get("ready", False),
        "hostname": status.get("dnsName"),
        "https": status.get("https", False),
        "configured": configured,
        "url": tailscale_url(config),
        "port": config.get("port") if config else None,
    }
    if configured and config is not None:
        agent = http_agent_status()
        served = status["installed"] and _same_target(mount_target(MOUNT_PATH), _target(config))
        health = http_health(config)
        result.update(agentRunning=agent["running"], served=served, healthy=health["ok"], active=agent["running"] and served and health["ok"])
        if health.get("unchecked"):
            # The token could not be read, so nothing was asked of the endpoint.
            result["healthUnchecked"] = health["error"]
        elif not health["ok"]:
            result["healthError"] = health.get("error")
    return result


# Devices on the tailnet keep the token in their own login Keychain, never in a
# command, shell file, or client config. `-w` comes last so `security` asks for
# the token instead of taking it as an argument, which keeps it out of shell
# history; `-U` replaces the saved token after a rotation.
KEYCHAIN_SERVICE = "frames-mcp-token"
KEYCHAIN_SAVE_COMMAND = f"security add-generic-password -U -a frames -s {KEYCHAIN_SERVICE} -w"
KEYCHAIN_READ_COMMAND = f"/usr/bin/security find-generic-password -a frames -s {KEYCHAIN_SERVICE} -w"
# Claude Code (headersHelper) and Codex (http_headers_helper) run this with
# `sh -c` each time they connect and send the JSON it prints as headers. `&&`
# makes it fail instead of sending an empty token when the item is missing.
HEADERS_HELPER = f"""t=$({KEYCHAIN_READ_COMMAND}) && printf '{{"Authorization":"Bearer %s"}}' "$t\""""


def remote_snippets(config: dict[str, Any], *, name: str = SERVER_NAME) -> dict[str, str]:
    """Connection commands for devices on the tailnet. None of them contains the token."""

    url = tailscale_url(config) or f"http://127.0.0.1:{config.get('port', HTTP_DEFAULT_PORT)}/"
    # JSON allows \u0027 for a single quote, so the whole object fits in one single-quoted shell word.
    claude_json = json.dumps({"type": "http", "url": url, "headersHelper": HEADERS_HELPER}, separators=(",", ":")).replace("'", "\\u0027")
    # mcp-remote expands ${AUTH_HEADER} from its own environment, so the token never appears in a process's arguments.
    desktop_script = (f"t=$({KEYCHAIN_READ_COMMAND}) && export AUTH_HEADER=\"Bearer $t\" && "
                      f"exec npx -y mcp-remote {quote(url)} --header 'Authorization:${{AUTH_HEADER}}'")
    desktop = {"mcpServers": {name: {"command": "/bin/sh", "args": ["-c", desktop_script]}}}
    hermes_helper = f"t=$({KEYCHAIN_READ_COMMAND}) && printf \"FRAMES_MCP_TOKEN=%s\\n\" \"$t\""
    return {
        "url": url,
        "keychain": KEYCHAIN_SAVE_COMMAND,
        "claude-code": f"claude mcp add-json --scope user {name} '{claude_json}'",
        "codex": f"[mcp_servers.{name}]\nurl = {json.dumps(url)}\nhttp_headers_helper = {json.dumps(HEADERS_HELPER)}\n",
        "claude-desktop": json.dumps(desktop, indent=2),
        # Hermes reads secrets from one helper (secrets.command) and fills ${FRAMES_MCP_TOKEN} from its output.
        "hermes": (
            "secrets:\n"
            "  command:\n"
            "    enabled: true\n"
            f"    command: '{hermes_helper}'\n"
            "mcp_servers:\n"
            f"  {name}:\n"
            f"    url: {json.dumps(url)}\n"
            "    headers:\n"
            "      Authorization: \"Bearer ${FRAMES_MCP_TOKEN}\"\n"
        ),
        "json": json.dumps({"mcpServers": {name: {"type": "http", "url": url, "headers": {"Authorization": "Bearer <token>"}}}}, indent=2),
        "curl": f'curl -s {url.rstrip("/")}/health',
    }
