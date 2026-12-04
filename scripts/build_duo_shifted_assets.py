#!/usr/bin/env python3
"""Add iPhone Duo Shift Left Edge frames to a Frames 4 pack.

With Settings > Display & Brightness > Shift Left Edge turned on, iPhone Duo
moves its outer display content right to make room for a case, and leaves a
black strip along the left edge. Portrait screenshots of the outer display are
then 1383 x 2034 instead of 1398 x 2034: the strip is not in the screenshot.

This derives "iPhone Duo Outer Shifted Portrait" from the pack's own Outer
Portrait frames. Each frame gets the strip painted black, following the
display's rounded corners, and the opening moves 15 px to the right. The mask
is the Outer Portrait mask without its first 15 columns. Nothing else changes,
so the CLI, video, and the Apple Frames shortcut composite it like any frame.

Requires Pillow. The base pack is read-only; the destination must not exist.
"""

import argparse
import io
import json
from pathlib import Path
import shutil
import sys
import tempfile

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_duo_assets import optimize_png, write_archive  # noqa: E402


SOURCE = "iPhone Duo Outer Portrait"
NAME = "iPhone Duo Outer Shifted Portrait"
COLORS = ("Night Sky", "Star White")
SCREEN = (1398, 2034)
# Measured on a real iPhone Duo screenshot taken with the setting on (Dec 2026).
INSET = 15


def shifted_frame(frame, mask, x, y):
    """Paint the display's first INSET columns black under the bezel."""
    strip = mask.crop((0, 0, INSET, mask.height))
    black = Image.new("RGBA", frame.size, (0, 0, 0, 0))
    black.paste((0, 0, 0, 255), (x, y), strip)
    # Black behind the frame: the bezel's antialiased edge stays on top.
    return Image.alpha_composite(black, frame)


def build_pack(base, destination, archive=None):
    if destination.exists():
        raise ValueError("Destination must not exist: {}".format(destination))
    catalog = json.loads((base / "NewFrames.json").read_text(encoding="utf-8"))
    source = catalog.get(str(SCREEN[0]), {}).get("overlap", {}).get(str(SCREEN[1]))
    if not source or source.get("name") != SOURCE:
        raise ValueError("Base pack has no {} entry for {}x{}".format(SOURCE, *SCREEN))
    width = SCREEN[0] - INSET
    if str(width) in catalog:
        raise ValueError("Base already defines width {}".format(width))
    x, y = int(source["x"]), int(source["y"])
    with Image.open(base / "{}_mask.png".format(SOURCE)) as opened:
        mask = opened.convert("L")
    if mask.size != SCREEN:
        raise ValueError("Unexpected {} mask size {}".format(SOURCE, mask.size))

    entry = dict(source, name=NAME, x=str(x + INSET))
    catalog[str(width)] = {"overlap": {str(SCREEN[1]): entry}}

    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="duo-shifted-", dir=str(destination.parent)) as temporary:
        stage = Path(temporary) / "pack"
        stage.mkdir()
        for path in sorted(base.iterdir()):
            if path.is_file() and not path.name.startswith(".") and path.name not in ("NewFrames.json", "version.txt"):
                shutil.copyfile(path, stage / path.name)
        for color in COLORS:
            with Image.open(base / "{} {}.png".format(SOURCE, color)) as opened:
                frame = shifted_frame(opened.convert("RGBA"), mask, x, y)
            output = io.BytesIO()
            frame.save(output, "PNG", optimize=True)
            data = optimize_png(output.getvalue(), frame)
            (stage / "{} {}.png".format(NAME, color)).write_bytes(data)
            if color == COLORS[0]:
                # Engines before 2.0.2 have no colors for this frame and open
                # the colorless file, so they frame these screenshots in Night Sky.
                (stage / "{}.png".format(NAME)).write_bytes(data)
        mask.crop((INSET, 0, SCREEN[0], SCREEN[1])).save(stage / "{}_mask.png".format(NAME), "PNG", optimize=True)
        (stage / "NewFrames.json").write_text(json.dumps(catalog, indent=2) + "\n", encoding="utf-8")
        # Builders keep the base version; release_pack.py sets the new one.
        shutil.copyfile(base / "version.txt", stage / "version.txt")
        stage.rename(destination)
    if archive:
        write_archive(destination, archive)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base-assets", type=Path, required=True, help="Existing Apple Frames 4 assets with iPhone Duo")
    parser.add_argument("--output", type=Path, required=True, help="New assets directory")
    parser.add_argument("--archive", type=Path, help="New ZIP file for distribution")
    args = parser.parse_args()
    try:
        build_pack(args.base_assets, args.output, args.archive)
    except (ValueError, OSError) as error:
        parser.exit(1, "Error: {}\n".format(error))
    print("Built {}".format(args.output))


if __name__ == "__main__":
    main()
