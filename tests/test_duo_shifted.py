import importlib.machinery
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

from PIL import Image, ImageDraw


ROOT = Path(__file__).resolve().parents[1]


def load_module(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


frames = load_module("frames_duo_shifted", ROOT / "frames")
builder = load_module("build_duo_shifted", ROOT / "scripts/build_duo_shifted_assets.py")

X, Y = 77, 56  # Outer Portrait opening in pack 4.3.1


def base_pack(folder):
    """An Outer Portrait frame, mask, and catalog shaped like pack 4.3.1's."""
    mask = Image.new("L", (1398, 2034))
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, 1397, 2033), 120, fill=255)
    mask.save(folder / "iPhone Duo Outer Portrait_mask.png")
    for color in ("Night Sky", "Star White"):
        frame = Image.new("RGBA", (1531, 2138), (40, 50, 70, 255))
        frame.paste((0, 0, 0, 0), (X, Y), mask)
        frame.save(folder / "iPhone Duo Outer Portrait {}.png".format(color))
    entry = {"name": "iPhone Duo Outer Portrait", "x": str(X), "y": str(Y),
             "mask": "yes", "colors": "yes", "physicalHeight": 117.8}
    catalog = {"1398": {"overlap": {"2034": entry}}, "variants": {}}
    (folder / "NewFrames.json").write_text(json.dumps(catalog), encoding="utf-8")
    (folder / "version.txt").write_text("4.3.1", encoding="utf-8")


class ShiftLeftEdgeTests(unittest.TestCase):
    def test_shifted_screenshot_sits_right_of_a_black_strip(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "base").mkdir()
            base_pack(root / "base")
            shot = root / "shifted.png"
            Image.new("RGB", (1383, 2034), (250, 30, 30)).save(shot)

            # Shift Left Edge screenshots are 15 px narrower; the old pack has no frame for them.
            with self.assertRaises(ValueError):
                frames.frame_screenshot(shot, root / "base", frames.load_json(root / "base"))

            builder.build_pack(root / "base", root / "pack")
            result, info = frames.frame_screenshot(shot, root / "pack", frames.load_json(root / "pack"))
            self.assertEqual(info["device"], "iPhone Duo Outer Shifted Portrait")
            self.assertEqual(result.size, (1531, 2138))
            middle = Y + 1017
            self.assertEqual(result.getpixel((X, middle)), (0, 0, 0, 255))
            self.assertEqual(result.getpixel((X + 14, middle)), (0, 0, 0, 255))
            self.assertEqual(result.getpixel((X + 15, middle)), (250, 30, 30, 255))
            self.assertEqual(result.getpixel((X + 1397, middle)), (250, 30, 30, 255))
            # The default color follows the one saved for iPhone Duo Outer.
            self.assertEqual(frames.FRAME_COLORS["iPhone Duo Outer Shifted Portrait"], ["Night Sky", "Star White"])
            self.assertEqual(frames.COLOR_DEFAULT_PARENTS["iPhone Duo Outer Shifted"], "iPhone Duo Outer")


if __name__ == "__main__":
    unittest.main()
