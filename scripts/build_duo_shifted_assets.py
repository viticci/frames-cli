#!/usr/bin/env python3
"""Add iPhone Duo Shift Left Edge frames to a Frames 4 pack.

With Settings > Display & Brightness > Shift Left Edge turned on, iPhone Duo
moves its outer display content away from the display's left edge to make room
for a case, and leaves a black strip along that edge. Screenshots of the outer
display leave the strip out, so they are 15 px smaller across it:

- Portrait screenshots are 1383 x 2034 instead of 1398 x 2034. The strip is on
  the left.
- Landscape screenshots are 2034 x 1383 instead of 2034 x 1398. Outer Landscape
  is the portrait artwork turned counterclockwise, so the strip is at the bottom.

Each shifted frame is derived from the pack's own unshifted frame. The strip is
painted black, following the display's rounded corners, and the opening moves
past it. The mask is the unshifted mask without the strip. Nothing else changes,
so the CLI, video, and the Apple Frames shortcut composite them like any frame.

Frames the base pack already has are left as they are, so a pack with the
portrait frame gains only the landscape one. Requires Pillow. The base pack is
read-only; the destination must not exist.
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


COLORS = ("Night Sky", "Star White")
# Measured on real iPhone Duo screenshots taken with the setting on (Dec 2026).
INSET = 15
# Shifted frame, the frame it comes from, that frame's screen size, and the strip's side.
SHIFTED = (
    ("iPhone Duo Outer Shifted Portrait", "iPhone Duo Outer Portrait", (1398, 2034), "left"),
    ("iPhone Duo Outer Shifted Landscape", "iPhone Duo Outer Landscape", (2034, 1398), "bottom"),
)


def strip_box(screen, side):
    """The strip's rectangle in screen coordinates."""
    width, height = screen
    return (0, 0, INSET, height) if side == "left" else (0, height - INSET, width, height)


def visible_box(screen, side):
    """The rectangle a shifted screenshot fills, in screen coordinates."""
    width, height = screen
    return (INSET, 0, width, height) if side == "left" else (0, 0, width, height - INSET)


def shifted_frame(frame, mask, x, y, side):
    """Paint the strip black under the bezel."""
    box = strip_box(mask.size, side)
    black = Image.new("RGBA", frame.size, (0, 0, 0, 0))
    black.paste((0, 0, 0, 255), (x + box[0], y + box[1]), mask.crop(box))
    # Black behind the frame: the bezel's antialiased edge stays on top.
    return Image.alpha_composite(black, frame)


def add_frame(base, stage, catalog, name, source_name, screen, side):
    """Write one shifted frame's files to stage and its entry to catalog."""
    source = catalog.get(str(screen[0]), {}).get("overlap", {}).get(str(screen[1]))
    if not source or source.get("name") != source_name:
        raise ValueError("Base pack has no {} entry for {}x{}".format(source_name, *screen))
    left, top, right, bottom = visible_box(screen, side)
    size = (right - left, bottom - top)
    x, y = int(source["x"]), int(source["y"])
    with Image.open(base / "{}_mask.png".format(source_name)) as opened:
        mask = opened.convert("L")
    if mask.size != screen:
        raise ValueError("Unexpected {} mask size {}".format(source_name, mask.size))

    for color in COLORS:
        with Image.open(base / "{} {}.png".format(source_name, color)) as opened:
            frame = shifted_frame(opened.convert("RGBA"), mask, x, y, side)
        output = io.BytesIO()
        frame.save(output, "PNG", optimize=True)
        data = optimize_png(output.getvalue(), frame)
        (stage / "{} {}.png".format(name, color)).write_bytes(data)
        if color == COLORS[0]:
            # Engines that list no colors for this frame open the colorless
            # file, so they frame these screenshots in Night Sky.
            (stage / "{}.png".format(name)).write_bytes(data)
    mask.crop((left, top, right, bottom)).save(stage / "{}_mask.png".format(name), "PNG", optimize=True)

    # A width with its own entry has no overlap; adding one would hide that entry.
    slot = catalog.setdefault(str(size[0]), {"overlap": {}})
    if "overlap" not in slot:
        raise ValueError("Base already defines width {} without heights".format(size[0]))
    slot["overlap"][str(size[1])] = dict(source, name=name, x=str(x + left), y=str(y + top))


def build_pack(base, destination, archive=None):
    if destination.exists():
        raise ValueError("Destination must not exist: {}".format(destination))
    catalog = json.loads((base / "NewFrames.json").read_text(encoding="utf-8"))
    present = {entry.get("name") for slot in catalog.values() if isinstance(slot, dict)
               for entry in slot.get("overlap", {}).values()}
    missing = [frame for frame in SHIFTED if frame[0] not in present]
    if not missing:
        raise ValueError("Base already has every Shift Left Edge frame")

    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="duo-shifted-", dir=str(destination.parent)) as temporary:
        stage = Path(temporary) / "pack"
        stage.mkdir()
        for path in sorted(base.iterdir()):
            if path.is_file() and not path.name.startswith(".") and path.name not in ("NewFrames.json", "version.txt"):
                shutil.copyfile(path, stage / path.name)
        for frame in missing:
            add_frame(base, stage, catalog, *frame)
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
