"""The `frames host` command group: install and look after Frames Capability Host."""

from __future__ import annotations

import argparse
import os
import plistlib
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from . import HOST_APP_NAME, HOST_LABEL, VERSION, host_client, launch_agents, release
from .doctor import FOLDER_NAMES, _engine_doctor, report
from .launcher import quote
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

    install = action("install", "Install the notarized host from the latest release and start it at login")
    install.add_argument("--app", type=Path,
                         help="Install this build instead, such as build/Frames Capability Host.app "
                              "from scripts/build_capability_host.sh")
    install.add_argument("--no-permissions", action="store_true",
                         help="Do not ask for folder access after installing")
    # Install Frames (the app in the disk image) adds the asset pack, the
    # `frames` command, and the AI apps after the host.
    install.add_argument("--guided", action="store_true", help=argparse.SUPPRESS)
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
            if args.app is None:
                return release.install_latest(ask=not args.no_permissions, json_mode=json_mode)
            return run_install(args.app, ask=not args.no_permissions, guided=args.guided, json_mode=json_mode)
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


def run_install(source: Path, *, ask: bool, json_mode: bool, guided: bool = False) -> int:
    source = source.expanduser().resolve()
    if not (source / "Contents" / "Info.plist").is_file():
        raise OSError(f"No built app at {source}. Build it with scripts/build_capability_host.sh, "
                      "or run `frames host install` without --app for the notarized release.")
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
        # A downloaded release is quarantined, and launchd cannot show the
        # first-launch dialog for a background app. Drop the flag only once the
        # copy has passed the publisher and Gatekeeper checks.
        try:
            release.verify(source)
            copy = ["/usr/bin/ditto", "--noqtn"]
        except release.ReleaseError:
            copy = ["/usr/bin/ditto"]
        subprocess.run([*copy, str(source), str(staged)], check=True, timeout=300)
        # The disk image hides the host so Finder shows only Install Frames.
        subprocess.run(["/usr/bin/chflags", "nohidden", str(staged)], check=True, timeout=30)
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
        try:
            payload["folders"] = _request(list(FOLDERS))
        except (host_client.HostUnavailable, host_client.HostError) as error:
            # An unanswered prompt should not cost the person the rest of the setup.
            payload["foldersError"] = f"Folder access was not answered ({error}). Later: `frames host permissions`."
    if json_mode:
        emit_json(payload)
    else:
        print(f"Frames Capability Host {ping.get('version')} installed at {target} (pid {ping.get('pid')}).")
        if payload.get("error"):
            print(payload["error"], file=sys.stderr)
        _print_folders(payload.get("folders"))
        if payload.get("foldersError"):
            print(payload["foldersError"])
        if guided and payload["ok"]:
            _guided()
        elif payload["ok"]:
            print("Next: `frames mcp install` connects your AI apps.")
    return 0 if payload["ok"] else 1


def _ask(question: str) -> bool:
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return False
    try:
        return input(question).strip().lower() in ("", "y", "yes")
    except (EOFError, KeyboardInterrupt):
        print()
        return False


def _guided() -> None:
    """The rest of Install Frames: the asset pack, the `frames` command, and the AI apps."""
    launcher = host_app_path() / "Contents" / "Resources" / "bin" / "frames"
    print()
    # The host checks the assets, so Terminal never reads the iCloud folder they may be in.
    engine = _engine_doctor()
    version = engine.get("assets_version") if isinstance(engine, dict) else None
    assets = isinstance(version, int) and version >= 4 and bool(engine.get("frame_pngs"))
    if assets:
        print("Device frames: ready.")
    else:
        # Application Support, not the Shortcuts folder in iCloud Drive: this
        # runs in Terminal, which should never need iCloud Drive access.
        env = {**os.environ, "FRAMES_ASSETS": str(support_dir() / "assets")}
        assets = subprocess.run([str(launcher), "setup"], env=env, check=False).returncode == 0
    print(add_command(launcher))
    _connect_apps()
    print()
    if assets:
        print("Frames is ready. Ask your AI app to frame your latest screenshot.")
    else:
        print("Frames needs its device frames before it can frame anything. Run `frames setup`.")


COMMAND_MARK = "# Added by Install Frames"


def add_command(launcher: Path) -> str:
    """Put `frames` in ~/.local/bin, unless this Mac already has a `frames` command."""
    target = Path.home() / ".local" / "bin" / "frames"
    try:
        ours = COMMAND_MARK in target.read_text(errors="replace")
    except OSError:
        ours = False
    found = shutil.which("frames")
    if found and Path(found) != target:
        return f"Your `frames` command stays at {found}. AI apps use the one inside Frames Capability Host."
    if (target.exists() or target.is_symlink()) and not ours:
        return f"{target} already exists, so Install Frames left it alone."
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(f'#!/bin/sh\n{COMMAND_MARK}: Frames, on Frames Capability Host\'s own Python.\n'
                      f'exec {quote(str(launcher))} "$@"\n')
    target.chmod(0o755)
    message = f"Added the `frames` command at {target}."
    if str(target.parent) not in os.environ.get("PATH", "").split(os.pathsep):
        message += (" To use it, add that folder to your PATH: "
                    "echo 'export PATH=\"$HOME/.local/bin:$PATH\"' >> ~/.zprofile")
    return message


def _connect_apps() -> None:
    from .installers import CLIENT_LABELS, configured_ids, detected_ids, install_client

    detected = detected_ids()
    if not detected:
        print("No AI app found. After you install one, run `frames mcp install`.")
        return
    configured = set(configured_ids())
    for client in detected:
        if client in configured:
            print(f"{CLIENT_LABELS[client]}: already connected.")
    missing = [client for client in detected if client not in configured]
    if not missing:
        return
    names = ", ".join(CLIENT_LABELS[client] for client in missing)
    if not _ask(f"Connect Frames to {names}? [Y/n] "):
        print("Skipped. Later: `frames mcp install`.")
        return
    for client in missing:
        result = install_client(client)
        print(f"{CLIENT_LABELS[client]}: {'connected' if result.get('ok') else result.get('error') or 'failed'}")
    if "claude-desktop" in missing:
        print("Quit and reopen Claude Desktop to use Frames there.")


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

