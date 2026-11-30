import importlib.machinery
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from argparse import Namespace
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock


FRAMES_PATH = Path(__file__).resolve().parents[1] / "frames"
loader = importlib.machinery.SourceFileLoader("frames_storage_paths", str(FRAMES_PATH))
spec = importlib.util.spec_from_loader(loader.name, loader)
frames = importlib.util.module_from_spec(spec)
loader.exec_module(frames)


def make_pack(path):
    path.mkdir(parents=True)
    (path / "NewFrames.json").write_text('{"variants": {}}', encoding="utf-8")
    (path / "version.txt").write_text("4", encoding="utf-8")
    (path / "frame.png").touch()
    return path


class StorageTestCase(unittest.TestCase):
    """Points every storage location at a temporary directory."""

    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.config_file = self.root / "new-config" / "config.json"
        self.legacy_config = self.root / "old-config" / "frames" / "config.json"
        self.cache = self.root / "cache" / "frames" / "assets"
        self.shortcuts = self.root / "icloud" / "Frames"
        self.legacy = self.root / "old-data" / "frames" / "assets"
        for name, value in (
            ("CONFIG_FILE", self.config_file),
            ("CONFIG_DIR", self.config_file.parent),
            ("LEGACY_CONFIG_FILE", self.legacy_config),
            ("DEFAULT_ASSETS", self.cache),
            ("SHORTCUTS_ASSETS", self.shortcuts),
            ("LEGACY_ASSETS", self.legacy),
        ):
            self.stack.enter_context(mock.patch.object(frames, name, value))
        self.stack.enter_context(mock.patch.dict(os.environ, {}, clear=True))
        self.stack.enter_context(mock.patch.object(frames.C, "enabled", False))
        self.stack.enter_context(mock.patch.object(frames, "_video_tools_error", return_value=None))

    def write_config(self, config, path=None):
        path = path or self.config_file
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(config), encoding="utf-8")

    def read_config(self):
        return json.loads(self.config_file.read_text(encoding="utf-8"))

    def terminal(self, interactive=True):
        self.stack.enter_context(mock.patch.object(frames, "_interactive", return_value=interactive))

    def doctor(self):
        stdout = io.StringIO()
        with redirect_stdout(stdout):
            frames.cmd_doctor(Namespace(json=True, assets=None))
        return json.loads(stdout.getvalue())


class LocationTests(unittest.TestCase):
    def test_config_and_assets_come_from_platformdirs(self):
        dirs = frames.platformdirs.PlatformDirs("frames", appauthor="viticci")
        self.assertEqual(frames.CONFIG_FILE, dirs.user_config_path / "config.json")
        self.assertEqual(frames.DEFAULT_ASSETS, dirs.user_cache_path / "assets")

    def test_legacy_assets_dir_matches_what_older_versions_used(self):
        home = Path("/home/u")
        cases = [
            ("darwin", {}, home / "Library/Application Support/frames/assets"),
            ("darwin", {"FRAMES_DATA_HOME": "/data"}, Path("/data/frames/assets")),
            ("linux", {"UNRELATED": "1"}, home / ".local/share/frames/assets"),
            ("linux", {"XDG_DATA_HOME": "/xdg"}, Path("/xdg/frames/assets")),
            ("win32", {"LOCALAPPDATA": "/local"}, Path("/local/frames/assets")),
        ]
        for platform, environ, expected in cases:
            with self.subTest(platform=platform, environ=environ):
                self.assertEqual(frames.get_legacy_assets_dir(home, platform, environ), expected)

    def test_missing_platformdirs_gives_an_install_hint(self):
        code = (
            "import runpy, sys; sys.modules['platformdirs'] = None; "
            f"runpy.run_path({str(FRAMES_PATH)!r}, run_name='__main__')"
        )
        process = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
        self.assertEqual(process.returncode, 1)
        self.assertIn("pip3 install platformdirs", process.stderr)
        self.assertNotIn("Traceback", process.stderr)


class ResolutionTests(StorageTestCase):
    def test_fallback_order_is_cache_then_shortcuts_then_legacy(self):
        self.assertEqual(frames.resolve_assets_dir(), (self.cache, "default"))
        make_pack(self.legacy)
        self.assertEqual(frames.resolve_assets_dir(), (self.legacy, "legacy"))
        make_pack(self.shortcuts)
        self.assertEqual(frames.resolve_assets_dir(), (self.shortcuts, "shortcuts"))
        make_pack(self.cache)
        self.assertEqual(frames.resolve_assets_dir(), (self.cache, "default"))

    def test_shortcuts_folder_is_skipped_off_macos(self):
        make_pack(self.shortcuts)
        with mock.patch.object(frames, "SHORTCUTS_ASSETS", None):
            self.assertEqual(frames.resolve_assets_dir(), (self.cache, "default"))

    def test_saved_path_still_wins_over_every_default(self):
        custom = make_pack(self.root / "custom")
        make_pack(self.cache)
        self.write_config({"assets_path": str(custom)})
        self.assertEqual(frames.resolve_assets_dir(), (custom, "config"))

    def test_guided_setup_offers_the_cache_directory(self):
        with mock.patch.object(frames, "download_assets", return_value=True) as download, \
                mock.patch.object(frames, "offer_video_tools_setup"), \
                mock.patch("builtins.input", return_value=""), \
                redirect_stdout(io.StringIO()):
            self.assertTrue(frames.guided_setup())
        download.assert_called_once_with(self.cache)
        self.assertEqual(self.read_config(), {"assets_path": str(self.cache)})


class ConfigMigrationTests(StorageTestCase):
    def migrate(self):
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            moved = frames.migrate_legacy_config()
        return moved, stderr.getvalue()

    def test_old_config_moves_and_its_empty_folder_is_removed(self):
        self.write_config({"use_subfolder": True, "extra": 1}, self.legacy_config)
        moved, message = self.migrate()
        self.assertTrue(moved)
        self.assertIn(str(self.config_file), message)
        self.assertEqual(self.read_config(), {"use_subfolder": True, "extra": 1})
        self.assertFalse(self.legacy_config.parent.exists())

    def test_existing_new_config_is_never_overwritten(self):
        self.write_config({"use_subfolder": True}, self.legacy_config)
        self.write_config({"use_subfolder": False})
        self.assertEqual(self.migrate(), (False, ""))
        self.assertEqual(self.read_config(), {"use_subfolder": False})
        self.assertTrue(self.legacy_config.exists())

    def test_nothing_happens_without_an_old_config_or_when_paths_match(self):
        self.assertEqual(self.migrate(), (False, ""))
        self.write_config({"use_subfolder": True}, self.legacy_config)
        with mock.patch.object(frames, "CONFIG_FILE", self.legacy_config):
            self.assertEqual(self.migrate(), (False, ""))
        self.assertTrue(self.legacy_config.exists())

    def test_unwritable_new_location_keeps_using_the_old_file(self):
        self.write_config({"use_subfolder": True}, self.legacy_config)
        with mock.patch.object(frames.os, "replace", side_effect=OSError("read-only")):
            moved, message = self.migrate()
            self.assertFalse(moved)
            self.assertIn("Warning", message)
            self.assertEqual(frames.CONFIG_FILE, self.legacy_config)
            self.assertEqual(frames.load_config(), {"use_subfolder": True})
        self.assertFalse(self.config_file.exists())
        self.assertEqual(list(self.config_file.parent.iterdir()), [])

    def test_main_migrates_before_reading_config(self):
        custom = make_pack(self.root / "custom")
        self.write_config({"assets_path": str(custom)}, self.legacy_config)
        stdout, stderr = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "argv", ["frames", "--json", "doctor"]), \
                redirect_stdout(stdout), redirect_stderr(stderr):
            frames.main()
        result = json.loads(stdout.getvalue())
        self.assertEqual(result["assets_source"], "config")
        self.assertEqual(result["config_path"], str(self.config_file))
        self.assertEqual(result["legacy_leftovers"], [])
        self.assertIn("Moved Frames config", stderr.getvalue())


class AssetMigrationTests(StorageTestCase):
    def offer(self, answer, args_assets=None):
        with mock.patch("builtins.input", return_value=answer) as prompt, redirect_stdout(io.StringIO()):
            frames.offer_assets_migration(args_assets)
        return prompt

    def test_accepting_moves_the_pack_and_repoints_config(self):
        make_pack(self.legacy)
        self.write_config({"assets_path": str(self.legacy), "use_subfolder": True})
        self.terminal()
        self.assertEqual(self.offer("").call_count, 1)
        self.assertEqual(frames.check_assets_version(self.cache), (True, 4))
        self.assertFalse(self.legacy.parent.exists())
        self.assertEqual(self.read_config(), {"assets_path": str(self.cache), "use_subfolder": True})
        self.assertEqual(frames.resolve_assets_dir(), (self.cache, "config"))

    def test_pack_found_without_config_moves_and_writes_no_config(self):
        make_pack(self.legacy)
        self.terminal()
        self.offer("y")
        self.assertEqual(frames.resolve_assets_dir(), (self.cache, "default"))
        self.assertFalse(self.config_file.exists())

    def test_declining_is_remembered_and_leaves_the_pack_alone(self):
        make_pack(self.legacy)
        self.terminal()
        self.assertEqual(self.offer("n").call_count, 1)
        self.assertEqual(self.read_config(), {"assets_migration_declined": True})
        self.assertEqual(self.offer("").call_count, 0)
        self.assertEqual(frames.resolve_assets_dir(), (self.legacy, "legacy"))
        self.assertFalse(self.cache.exists())

    def test_no_prompt_and_no_move_without_a_terminal(self):
        make_pack(self.legacy)
        self.terminal(False)
        self.assertEqual(self.offer("").call_count, 0)
        self.assertTrue(self.legacy.exists())
        self.assertFalse(self.config_file.exists())

    def test_main_does_not_prompt_in_json_mode(self):
        make_pack(self.legacy)
        self.terminal()
        with mock.patch.object(sys, "argv", ["frames", "--json", "list"]), \
                mock.patch.object(frames, "cmd_list"), \
                mock.patch("builtins.input") as prompt:
            frames.main()
        prompt.assert_not_called()
        self.assertTrue(self.legacy.exists())

    def test_only_the_old_default_location_in_use_is_offered(self):
        custom = make_pack(self.root / "custom")
        make_pack(self.legacy)
        self.assertEqual(frames.pending_assets_migration(), self.legacy)
        # Explicit choices are respected, even when they name the old folder.
        self.assertIsNone(frames.pending_assets_migration(str(self.legacy)))
        with mock.patch.dict(os.environ, {"FRAMES_ASSETS": str(self.legacy)}):
            self.assertIsNone(frames.pending_assets_migration())
        self.write_config({"assets_path": str(custom)})
        self.assertIsNone(frames.pending_assets_migration())
        self.write_config({})
        # The shortcut's folder wins over the old location and is never moved.
        make_pack(self.shortcuts)
        self.assertIsNone(frames.pending_assets_migration())

    def test_occupied_cache_directory_blocks_the_move(self):
        make_pack(self.legacy)
        self.write_config({"assets_path": str(self.legacy)})
        self.cache.mkdir(parents=True)
        self.assertEqual(frames.pending_assets_migration(), self.legacy)
        (self.cache / "stray.txt").touch()
        self.assertIsNone(frames.pending_assets_migration())

    def test_setup_migrate_moves_without_prompting_when_scripted(self):
        make_pack(self.legacy)
        self.write_config({"assets_path": str(self.legacy), "assets_migration_declined": True})
        self.terminal(False)
        stdout = io.StringIO()
        with mock.patch("builtins.input") as prompt, redirect_stdout(stdout):
            frames.cmd_setup(Namespace(path=None, subfolder=None, migrate=True))
        prompt.assert_not_called()
        self.assertIn("Moved assets", stdout.getvalue())
        self.assertEqual(self.read_config(), {"assets_path": str(self.cache)})
        self.assertEqual(frames.check_assets_version(self.cache), (True, 4))

    def test_setup_migrate_reports_when_there_is_nothing_to_do(self):
        self.terminal(False)
        stdout = io.StringIO()
        with redirect_stdout(stdout):
            frames.cmd_setup(Namespace(path=None, subfolder=None, migrate=True))
        self.assertIn("Nothing to migrate or clean up", stdout.getvalue())

    def test_setup_migrate_rejects_other_setup_arguments(self):
        for extra in ({"path": "somewhere"}, {"subfolder": True}):
            with self.subTest(extra=extra):
                args = Namespace(**dict({"path": None, "subfolder": None, "migrate": True}, **extra))
                with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
                    frames.cmd_setup(args)


class CleanupTests(StorageTestCase):
    def cleanup(self, answer):
        stdout = io.StringIO()
        with mock.patch("builtins.input", return_value=answer) as prompt, redirect_stdout(stdout):
            frames.offer_legacy_cleanup(frames.find_legacy_leftovers())
        return prompt, stdout.getvalue()

    def test_unused_old_pack_and_stale_old_config_are_listed(self):
        make_pack(self.cache)
        make_pack(self.legacy)
        self.write_config({}, self.legacy_config)
        self.write_config({})
        self.assertEqual(
            frames.find_legacy_leftovers(),
            [("assets", self.legacy), ("config", self.legacy_config)],
        )
        self.assertEqual(self.doctor()["legacy_leftovers"], [str(self.legacy), str(self.legacy_config)])

    def test_packs_in_use_and_the_shortcuts_folder_are_never_listed(self):
        make_pack(self.legacy)
        self.assertEqual(frames.find_legacy_leftovers(), [])  # in use as the fallback

        make_pack(self.cache)
        self.write_config({"assets_path": str(self.legacy)})
        self.assertEqual(frames.find_legacy_leftovers(), [])  # in use through config

        self.write_config({})
        with mock.patch.dict(os.environ, {"FRAMES_ASSETS": str(self.legacy)}):
            self.assertEqual(frames.find_legacy_leftovers(), [])  # in use through the environment

        with mock.patch.object(frames, "SHORTCUTS_ASSETS", self.legacy):
            self.assertEqual(frames.find_legacy_leftovers(), [])

        make_pack(self.shortcuts)
        self.assertEqual(frames.find_legacy_leftovers(), [("assets", self.legacy)])

    def test_folder_that_is_not_a_frames_pack_is_never_listed(self):
        make_pack(self.cache)
        self.legacy.mkdir(parents=True)
        (self.legacy / "notes.txt").touch()
        self.assertEqual(frames.find_legacy_leftovers(), [])

    def test_deletion_needs_an_explicit_yes(self):
        make_pack(self.cache)
        make_pack(self.legacy)
        self.terminal()
        for answer in ("", "n"):
            prompt, _ = self.cleanup(answer)
            self.assertEqual(prompt.call_count, 1)
            self.assertTrue(self.legacy.exists())
        self.cleanup("y")
        self.assertFalse(self.legacy.parent.exists())
        self.assertTrue(self.cache.exists())

    def test_without_a_terminal_leftovers_are_listed_not_deleted(self):
        make_pack(self.cache)
        make_pack(self.legacy)
        self.terminal(False)
        prompt, output = self.cleanup("y")
        prompt.assert_not_called()
        self.assertIn(str(self.legacy), output)
        self.assertTrue(self.legacy.exists())


class DoctorTests(StorageTestCase):
    def test_doctor_reports_pending_migration(self):
        make_pack(self.legacy)
        result = self.doctor()
        self.assertTrue(result["ok"])
        self.assertEqual(result["assets_source"], "legacy")
        self.assertEqual(result["legacy_leftovers"], [])
        self.assertTrue(any(str(self.cache) in note for note in result["notes"]))
        self.assertTrue(any("frames setup --migrate" in step for step in result["next_steps"]))

    def test_doctor_names_the_shortcuts_source(self):
        make_pack(self.shortcuts)
        result = self.doctor()
        self.assertEqual(result["assets_source"], "shortcuts")
        self.assertEqual(result["next_steps"], ["No action needed."])


if __name__ == "__main__":
    unittest.main()
