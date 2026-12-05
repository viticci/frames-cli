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

# Outer frames in pack 4.3.1: name, screen size, opening, and frame size.
OUTER = (
    ("iPhone Duo Outer Portrait", (1398, 2034), (77, 56), (1531, 2138)),
    ("iPhone Duo Outer Landscape", (2034, 1398), (56, 56), (2138, 1531)),
)


def base_pack(folder):
    """Outer frames, masks, and a catalog shaped like pack 4.3.1's."""
    catalog = {"variants": {}}
    for name, screen, (x, y), size in OUTER:
        mask = Image.new("L", screen)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, screen[0] - 1, screen[1] - 1), 120, fill=255)
        mask.save(folder / "{}_mask.png".format(name))
        for color in ("Night Sky", "Star White"):
            frame = Image.new("RGBA", size, (40, 50, 70, 255))
            frame.paste((0, 0, 0, 0), (x, y), mask)
            frame.save(folder / "{} {}.png".format(name, color))
        entry = {"name": name, "x": str(x), "y": str(y), "mask": "yes", "colors": "yes", "physicalHeight": 117.8}
        catalog[str(screen[0])] = {"overlap": {str(screen[1]): entry}}
    (folder / "NewFrames.json").write_text(json.dumps(catalog), encoding="utf-8")
    (folder / "version.txt").write_text("4.3.1", encoding="utf-8")


class ShiftLeftEdgeTests(unittest.TestCase):
    def frame(self, pack, size):
        shot = pack.parent / "shot.png"
        Image.new("RGB", size, (250, 30, 30)).save(shot)
        return frames.frame_screenshot(shot, pack, frames.load_json(pack))

    def test_shifted_screenshots_sit_beside_a_black_strip(self):
        black, red = (0, 0, 0, 255), (250, 30, 30, 255)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "base").mkdir()
            base_pack(root / "base")
            # Shift Left Edge screenshots are 15 px smaller; the old pack has no frame for them.
            for size in ((1383, 2034), (2034, 1383)):
                with self.assertRaises(ValueError):
                    self.frame(root / "base", size)

            builder.build_pack(root / "base", root / "pack")

            # Portrait: the strip is on the left.
            result, info = self.frame(root / "pack", (1383, 2034))
            self.assertEqual((info["device"], result.size), ("iPhone Duo Outer Shifted Portrait", (1531, 2138)))
            x, middle = 77, 56 + 1017
            self.assertEqual([result.getpixel((x + dx, middle)) for dx in (0, 14, 15, 1397)], [black, black, red, red])

            # Landscape: Outer Landscape is the portrait artwork turned counterclockwise, so the strip is at the bottom.
            result, info = self.frame(root / "pack", (2034, 1383))
            self.assertEqual((info["device"], result.size), ("iPhone Duo Outer Shifted Landscape", (2138, 1531)))
            center, y = 56 + 1017, 56
            self.assertEqual([result.getpixel((center, y + dy)) for dy in (0, 1382, 1383, 1397)], [red, red, black, black])

            # A pack that already has both frames has nothing to add.
            with self.assertRaisesRegex(ValueError, "already has every"):
                builder.build_pack(root / "pack", root / "again")

        for name in ("iPhone Duo Outer Shifted Portrait", "iPhone Duo Outer Shifted Landscape"):
            self.assertEqual(frames.FRAME_COLORS[name], ["Night Sky", "Star White"])
        # The default color follows the one saved for iPhone Duo Outer.
        self.assertEqual(frames.COLOR_DEFAULT_PARENTS["iPhone Duo Outer Shifted"], "iPhone Duo Outer")


if __name__ == "__main__":
    unittest.main()
