"""Installing the host from the notarized release, and what Install Frames adds after it."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from frames_mcp import hostctl, release  # noqa: E402


class ReleaseInstallTests(unittest.TestCase):
    def test_a_release_that_fails_the_signature_check_never_runs(self):
        calls = []

        def run(argv, **kwargs):
            calls.append(argv)
            failed = argv[0] == "/usr/bin/codesign"
            return subprocess.CompletedProcess(argv, 1 if failed else 0, "", "code object is not signed" if failed else "")

        with mock.patch.object(release.platform, "machine", return_value="arm64"), \
                mock.patch.object(release.sys, "platform", "darwin"), \
                mock.patch.object(release, "_macos_major", return_value=15), \
                mock.patch.object(release.subprocess, "run", side_effect=run):
            with self.assertRaisesRegex(release.ReleaseError, "not signed by MacStories"):
                release.install_latest(ask=True, json_mode=False)
        tools = [Path(argv[0]).name for argv in calls]
        self.assertEqual(tools, ["curl", "hdiutil", "codesign", "hdiutil"])
        self.assertIn(release.RELEASE_URL, calls[0])
        self.assertIn(release.HOST_REQUIREMENT, calls[2])
        self.assertEqual(calls[3][1], "detach")


class AddCommandTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp(prefix="fhome"))
        self.bin = self.home / "elsewhere"
        self.bin.mkdir()
        self.launcher = self.home / "Applications" / "Frames Capability Host.app" / "Contents" / "Resources" / "bin" / "frames"
        patcher = mock.patch.dict(os.environ, {"HOME": str(self.home), "PATH": str(self.bin)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_adds_frames_when_the_mac_has_none(self):
        message = hostctl.add_command(self.launcher)
        command = self.home / ".local" / "bin" / "frames"
        self.assertIn(str(command), message)
        self.assertIn("add that folder to your PATH", message)
        self.assertTrue(os.access(command, os.X_OK))
        self.assertIn(f"exec '{self.launcher}' \"$@\"", command.read_text())

    def test_leaves_an_existing_frames_command_alone(self):
        existing = self.bin / "frames"
        existing.write_text("#!/bin/sh\n")
        existing.chmod(0o755)
        message = hostctl.add_command(self.launcher)
        self.assertIn(f"stays at {existing}", message)
        self.assertFalse((self.home / ".local" / "bin" / "frames").exists())


if __name__ == "__main__":
    unittest.main()
