"""The `frames host` command group: install and look after Frames Capability Host."""

from __future__ import annotations

import argparse
import plistlib
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from . import HOST_APP_NAME, HOST_LABEL, VERSION, host_client, launch_agents
from .doctor import FOLDER_NAMES, report
from .output import emit_error, emit_json
from .paths import (
    ensure_private_dir,
    host_app_path,
    host_executable_path,
    host_launch_agent_path,
    jobs_root,
    socket_path,
    support_dir,
)

LSREGISTER = "/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister"
FOLDERS = tuple(FOLDER_NAMES)


def register_host_command(sub: argparse._SubParsersAction, engine_path: Path) -> None:
    parser = sub.add_parser("host", help="Install and check Frames Capability Host",
                            description="Frames Capability Host holds folder permissions for Frames and runs its jobs.")
    parser.add_argument("--json", action="store_true", help="JSON on stdout")
    parser.add_argument("--no-color", action="store_true", help=argparse.SUPPRESS)
    actions = parser.add_subparsers(dest="host_action", metavar="ACTION", title="actions")

    def action(name: str, summary: str) -> argparse.ArgumentParser:
        added = actions.add_parser(name, help=summary, description=summary + ".")
        # SUPPRESS keeps a `--json` given before the action from being reset.
        added.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="JSON on stdout")
        added.add_argument("--no-color", action="store_true", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
        return added

    install = action("install", "Install the host from a build and start it at login")
    install.add_argument("--app", type=Path, default=engine_path.parent / "build" / HOST_APP_NAME,
                         help="The built app (default: build/Frames Capability Host.app in this checkout)")
    install.add_argument("--no-permissions", action="store_true",
                         help="Do not ask for folder access after installing")
    action("status", "Show the host, its folder permissions, and the engine")
    permissions = action("permissions", "Ask macOS for the host's folder access (shows prompts)")
    permissions.add_argument("folders", nargs="*", metavar="FOLDER",
                             help="desktop, documents, downloads, icloud (default: all)")
    action("restart", "Restart the host (after changing a permission in System Settings)")
    action("uninstall", "Stop the host and remove it and its LaunchAgent")


def dispatch(args: argparse.Namespace) -> int:
    json_mode = bool(getattr(args, "json", False))
    action = getattr(args, "host_action", None) or "status"
    try:
        if action == "install":
            return run_install(args.app, ask=not args.no_permissions, json_mode=json_mode)
        if action == "status":
            return run_status(json_mode)
        if action == "permissions":
            unknown = [name for name in args.folders if name not in FOLDERS]
            if unknown:
                emit_error(code="invalid_argument", message=f"Unknown folder {unknown[0]}. Use: {', '.join(FOLDERS)}.")
                return 2
            return run_permissions(args.folders or list(FOLDERS), json_mode)
        if action == "restart":
            return run_restart(json_mode)
        if action == "uninstall":
            return run_uninstall(json_mode)
    except (launch_agents.LaunchAgentError, host_client.HostError, host_client.HostUnavailable, OSError) as error:
        emit_error(code=getattr(error, "code", "host_error"), message=str(error))
        return 1
    print("Unknown host action. Use install, status, permissions, restart, or uninstall.", file=sys.stderr)
    return 2


def launch_agent_plist() -> dict[str, Any]:
    return {
        "Label": HOST_LABEL,
        "ProgramArguments": [str(host_executable_path()), "--run-capability-host", "--socket", str(socket_path())],
        "RunAtLoad": True,
        "KeepAlive": True,
        "LimitLoadToSessionType": "Aqua",
        # Someone waits on every request, so it runs at an app's priority.
        "ProcessType": "Interactive",
        "Umask": 0o077,
        "StandardOutPath": "/dev/null",
        "StandardErrorPath": "/dev/null",
    }


def _verify_signature(app: Path) -> None:
    result = subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", str(app)],
                            capture_output=True, text=True, timeout=120, check=False)
    if result.returncode != 0:
        raise OSError(f"{app} is not validly signed: {(result.stderr or result.stdout).strip()}")


def _wait_for_host(timeout: float = 15.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    last: Exception | None = None
    while time.monotonic() < deadline:
        try:
            return host_client.call("ping", timeout=2)
        except (host_client.HostUnavailable, host_client.HostError) as error:
            last = error
            time.sleep(0.2)
    raise host_client.HostUnavailable(f"it did not start within {timeout:g} seconds: {last}")


def run_install(source: Path, *, ask: bool, json_mode: bool) -> int:
    source = source.expanduser().resolve()
    if not (source / "Contents" / "Info.plist").is_file():
        raise OSError(f"No built app at {source}. Build it with scripts/build_capability_host.sh.")
    _verify_signature(source)
    target = host_app_path()
    launch_agents.bootout(HOST_LABEL)
    ensure_private_dir(support_dir())
    ensure_private_dir(socket_path().parent)
    ensure_private_dir(jobs_root())
    target.parent.mkdir(parents=True, exist_ok=True)
    if source != target:
        staged = target.with_name(f".{target.name}.installing")
        shutil.rmtree(staged, ignore_errors=True)
        subprocess.run(["/usr/bin/ditto", str(source), str(staged)], check=True, timeout=300)
        if target.exists():
            shutil.rmtree(target)
        staged.rename(target)
    subprocess.run([LSREGISTER, "-f", str(target)], capture_output=True, timeout=30, check=False)
    plist = host_launch_agent_path()
    plist.parent.mkdir(parents=True, exist_ok=True)
    plist.write_bytes(plistlib.dumps(launch_agent_plist(), sort_keys=False))
    plist.chmod(0o644)
    launch_agents.bootstrap(HOST_LABEL, plist)
    ping = _wait_for_host()
    payload: dict[str, Any] = {"ok": ping.get("version") == VERSION, "app": str(target), "launchAgent": str(plist),
                               "version": ping.get("version"), "pid": ping.get("pid")}
    if not payload["ok"]:
        payload["error"] = f"The host reports version {ping.get('version')}, but this frames is {VERSION}."
    if ask and payload["ok"]:
        payload["folders"] = _request(list(FOLDERS))
    if json_mode:
        emit_json(payload)
    else:
        print(f"Frames Capability Host {ping.get('version')} installed at {target} (pid {ping.get('pid')}).")
        if payload.get("error"):
            print(payload["error"], file=sys.stderr)
        _print_folders(payload.get("folders"))
        print("Next: `frames mcp install` connects your AI apps.")
    return 0 if payload["ok"] else 1


def _request(folders: list[str]) -> dict[str, Any]:
    # Waits while the person answers each macOS prompt.
    return host_client.call("requestAccess", folders=folders, timeout=600)["folders"]


def _print_folders(folders: dict[str, Any] | None) -> None:
    for key, folder in (folders or {}).items():
        print(f"  {FOLDER_NAMES.get(key, key) + ':':14}{folder.get('state')}")


def run_permissions(folders: list[str], json_mode: bool) -> int:
    print("macOS may ask whether Frames Capability Host can access each folder. Choose Allow.", file=sys.stderr)
    states = _request(folders)
    if json_mode:
        emit_json({"ok": True, "folders": states})
    else:
        _print_folders(states)
        if any(folder.get("state") == "denied" for folder in states.values()):
            print("A denied folder stays denied until you turn it on in System Settings > Privacy & Security > "
                  "Files & Folders > Frames Capability Host, then run `frames host restart`.")
    return 0


def run_status(json_mode: bool) -> int:
    payload = report(run_engine=True)
    if json_mode:
        emit_json(payload)
    else:
        print(f"Frames {VERSION}: {'ready' if payload['ready'] else 'needs attention'}")
        for check in payload["checks"]:
            mark = "ok " if check["ok"] else "-- "
            print(f"  {mark}{check['name']}: {check['detail']}")
            if check.get("fix"):
                print(f"      fix: {check['fix']}")
    return 0 if payload["ready"] else 1


def run_restart(json_mode: bool) -> int:
    plist = host_launch_agent_path()
    launch_agents.bootstrap(HOST_LABEL, plist)
    ping = _wait_for_host()
    if json_mode:
        emit_json({"ok": True, **{k: ping.get(k) for k in ("version", "pid")}})
    else:
        print(f"Frames Capability Host restarted (pid {ping.get('pid')}).")
    return 0


def run_uninstall(json_mode: bool) -> int:
    launch_agents.bootout(HOST_LABEL)
    plist = host_launch_agent_path()
    removed_plist = plist.is_file()
    if removed_plist:
        plist.unlink()
    app = host_app_path()
    removed_app = app.is_dir()
    if removed_app:
        subprocess.run([LSREGISTER, "-u", str(app)], capture_output=True, timeout=30, check=False)
        shutil.rmtree(app)
    try:
        socket_path().unlink()
    except FileNotFoundError:
        pass
    payload = {"ok": True, "removedApp": removed_app, "removedLaunchAgent": removed_plist,
               "note": "Folder permissions stay in System Settings until you remove them there."}
    if json_mode:
        emit_json(payload)
    else:
        print("Frames Capability Host removed." if removed_app else "Frames Capability Host was not installed.")
        print(payload["note"])
    return 0

