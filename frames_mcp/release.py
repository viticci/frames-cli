"""The notarized download: Frames-arm64.dmg from the latest GitHub release.

`frames host install` without `--app` downloads it, checks that the host
inside is signed with the MacStories Developer ID and accepted by
Gatekeeper, and only then runs the installer inside that release. Running
the release's own `frames` keeps an older command from installing a newer
host with its own, older steps. scripts/build_release.sh makes the image.
"""

from __future__ import annotations

import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from . import HOST_APP_NAME, HOST_LABEL

RELEASE_URL = "https://github.com/viticci/frames-cli/releases/latest/download/Frames-arm64.dmg"
TEAM_ID = "4W35M4UN6R"
PUBLISHER = (
    "anchor apple generic and certificate leaf[field.1.2.840.113635.100.6.1.13] exists "
    f'and certificate leaf[subject.OU] = "{TEAM_ID}"'
)
HOST_REQUIREMENT = f'=identifier "{HOST_LABEL}" and {PUBLISHER}'


class ReleaseError(OSError):
    code = "release_unavailable"


def _run(argv: list[str], failure: str, *, timeout: float = 600) -> None:
    try:
        result = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        raise ReleaseError(f"{failure}: no answer within {timeout:g} seconds.") from None
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        raise ReleaseError(f"{failure}{': ' + detail if detail else '.'}")


def verify(app: Path) -> None:
    """Refuse a host that MacStories did not sign, or that Gatekeeper rejects."""
    _run(["/usr/bin/codesign", "--verify", "--deep", "--strict", "-R", HOST_REQUIREMENT, str(app)],
         f"{app} is not signed by MacStories, so Frames will not install it")
    _run(["/usr/sbin/spctl", "--assess", "--type", "execute", str(app)],
         f"Gatekeeper rejected {app}")


def _macos_major() -> int:
    try:
        return int(platform.mac_ver()[0].split(".")[0])
    except ValueError:
        return 0


def install_latest(*, ask: bool, json_mode: bool) -> int:
    if sys.platform != "darwin" or platform.machine() != "arm64" or _macos_major() < 15:
        raise ReleaseError("Frames Capability Host needs a Mac with Apple silicon and macOS 15 or later.")
    stage = Path(tempfile.mkdtemp(prefix="frames-release-"))
    image = stage / "Frames-arm64.dmg"
    mount = stage / "mounted"
    mount.mkdir()
    try:
        print("Downloading the notarized Frames release…", file=sys.stderr)
        _run(["/usr/bin/curl", "--fail", "--location", "--silent", "--show-error", "--proto", "=https",
              "--tlsv1.2", RELEASE_URL, "-o", str(image)],
             f"Could not download {RELEASE_URL}. To install a build of your own, pass --app")
        _run(["/usr/bin/hdiutil", "attach", str(image), "-readonly", "-nobrowse", "-mountpoint", str(mount),
              "-quiet"], "Could not open the downloaded disk image")
        try:
            app = mount / HOST_APP_NAME
            verify(app)
            argv = [str(app / "Contents" / "Resources" / "bin" / "frames"), "host", "install", "--app", str(app)]
            if not ask:
                argv.append("--no-permissions")
            if json_mode:
                argv.append("--json")
            return subprocess.run(argv, check=False).returncode
        finally:
            _detach(mount)
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def _detach(mount: Path) -> None:
    """Eject the image; Spotlight or Gatekeeper may still have it open for a moment."""
    for argv in (["/usr/bin/hdiutil", "detach", str(mount), "-quiet"],
                 ["/usr/bin/hdiutil", "detach", "-force", str(mount), "-quiet"]):
        try:
            if subprocess.run(argv, capture_output=True, timeout=60, check=False).returncode == 0:
                return
        except subprocess.TimeoutExpired:
            pass
