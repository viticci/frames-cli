# iPhone Duo

Frames adds Apple's iPhone Duo bezels to screenshots and screen recordings of both displays, in portrait and landscape, in Night Sky and Star White. A separate view shows the phone's back beside the outer screen, and two partially open poses show inner screenshots on a folded phone. The artwork is part of the standard asset pack starting with Frames 1.5.0; the poses need Frames 1.7.2 and asset pack 4.2.2.

## Set up

Update Frames using your [installation method](../README.md#installation), then run `frames setup` to download the current pack, [AppleFrames433.zip](https://cdn.macstories.net/images/uploads/2026/12/05/appleframes433-1796476908063-9e51345c3b.zip). `frames doctor` tells you when your pack predates iPhone Duo or the partially open poses.

If you used the separate `Frames-Duo-Experimental` pack from Frames 1.4.1, run `frames setup` too. It saves the standard pack as your default, and you can delete the old folder. An existing `FRAMES_ASSETS` environment variable takes precedence over the saved path; update or unset it if it points at the old pack.

## Sizes

Frames detects the display and orientation from both input dimensions:

| Input width × height | Automatic frame |
| --- | --- |
| 1398 × 2034 | iPhone Duo Outer Portrait |
| 1383 × 2034 | iPhone Duo Outer Shifted Portrait (Shift Left Edge on) |
| 2034 × 1398 | iPhone Duo Outer Landscape |
| 2034 × 1383 | iPhone Duo Outer Shifted Landscape (Shift Left Edge on) |
| 2007 × 2853 | iPhone Duo Inner Portrait |
| 2853 × 2007 | iPhone Duo Inner Landscape |

These are the sizes the Xcode 27.1 iPhone Duo simulator captures, and they match the screen openings in Apple's artwork exactly. Apple's specifications list the inner display at 1878 × 2670; mockups made at that size, or 2670 × 1878, are also detected and scaled to the same frames. Do not resize screenshots yourself or add a camera cutout; the outer camera is part of Apple's frame.

### Shift Left Edge

Settings > Display & Brightness > Shift Left Edge moves the outer display's content away from the display's left edge to make room for a case, and leaves a black strip along that edge. Screenshots leave the strip out, so they are 15 pixels smaller across it, with rounded black corners on the strip's side:

| Orientation | Screenshot | Frame | Strip |
| --- | --- | --- | --- |
| Portrait | 1383 × 2034 | iPhone Duo Outer Shifted Portrait | Left |
| Landscape | 2034 × 1383 | iPhone Duo Outer Shifted Landscape | Bottom |

The frames draw the strip in black, so the content sits where it does on the phone. Both use your saved iPhone Duo Outer color. Portrait needs Frames 2.0.2 and asset pack 4.3.2; landscape needs Frames 2.0.3 and asset pack 4.3.3. Frames 2.0.2 with pack 4.3.3 frames landscape screenshots in Night Sky only.

Both sizes come from a real iPhone Duo; the setting is not in the Xcode 27.1 simulator. The landscape frame, like Outer Landscape, shows the phone with its camera at the top left, which puts the display's left edge, and the strip, at the bottom. A screenshot taken with the phone turned the other way has its strip at the top, but the frame still draws it at the bottom.

## Views and finishes

The outer screen alone is the automatic choice for a 1398 × 2034 screenshot. To show the phone's back beside it, select the rear view by name. Night Sky is the default finish:

```bash
frames outer-portrait.png
frames -d "iPhone Duo Outer Open" outer-portrait.png
frames -c "Star White" inner-landscape.png
frames --merge outer-portrait.png inner-landscape.png
```

`--device` (or `-d`) selects one frame for the whole command. To export both outer views, run two commands with different output folders.

## Capture screenshots in the simulator

Xcode 27.1 includes an iPhone Duo simulator. It needs the iOS 27.1 simulator runtime, which `xcodebuild -downloadPlatform iOS` installs. In Xcode 27's Device Hub app, the Closed, Book, and Open buttons fold and unfold the phone. The inner display is off while the phone is closed, and the outer display is off while it is open or in Book posture.

```bash
xcrun simctl io booted screenshot --display=1 outer.png   # outer display
xcrun simctl io booted screenshot --display=3 inner.png   # inner display
```

Screenshots follow the interface orientation, so rotate the simulator for landscape. Apps built for iPhone-size screens, like Settings, stay in portrait on the outer display; Safari rotates. Book posture captures the inner display as a flat image at the same resolution as Open. Some apps adjust their layout in Book posture.

## Partially open poses

The partially open poses are manual frames for inner-display screenshots. They use the perspective geometry, display mask, and camera from Apple's Photoshop templates, and reflections sampled from their previews. Each pose is sized so a screenshot is never enlarged, and cropped to the device like every other frame: Book Pose images are 2564 × 2026 and Laptop Pose images are 2064 × 1560. Select Book Pose for landscape screenshots or Laptop Pose for portrait screenshots:

```bash
frames -d "iPhone Duo Book Pose" -c "Star White" inner-landscape.png
frames -d "iPhone Duo Laptop Pose" -c "Star White" inner-portrait.png
```

`iPhone Duo Book Pose` and `iPhone Duo Laptop Pose` are aliases for `iPhone Duo Inner Partially Open Landscape` and `iPhone Duo Inner Partially Open Portrait`.

Book Pose accepts 2853 × 2007 screenshots and Laptop Pose accepts 2007 × 2853 screenshots, plus mockups at Apple's announced 2670 × 1878 and 1878 × 2670. Both come in Night Sky (the default) and Star White, and follow your saved default color for iPhone Duo Inner until you pick one for them in `frames colors`.

The poses need Frames 1.7.2 or later and asset pack 4.2.2. Run `frames setup` to download the pack. With an older pack, asking for a pose tells you to run `frames setup`, and `frames doctor` notes that the pack predates the poses. `frames list` shows them under Manual frames once they are installed. Framing a screenshot uses Pillow only.

Frames 1.7.3 or later also frames screen recordings in both poses; see [Videos](#videos). Frames 1.7.2 frames screenshots only.

## Videos

`frames video` and `frames video-info` use the same sizes, views, and finishes:

```bash
frames video outer-recording.mp4
frames video -d "iPhone Duo Outer Open" outer-recording.mp4
frames video --alpha -c "Star White" outer-recording.mp4
```

Simulator recordings of the inner display (`xcrun simctl io booted recordVideo --display=3`) are 2006 × 2852, because video encoders need even dimensions, and they carry rotation metadata. Frames doesn't detect them automatically yet, so select the frame that matches the recording's orientation, for example `frames video -d "iPhone Duo Inner Landscape" inner-recording.mov`.

Frames 1.7.3 or later frames recordings in the partially open poses as well, with the same pack. Select the pose by name:

```bash
frames video -d "iPhone Duo Book Pose" -c "Star White" inner-landscape.mov
frames video -d "iPhone Duo Laptop Pose" --alpha inner-portrait.mov
```

Frames projects every video frame onto the folded display the way it projects a screenshot, with the same geometry, filtering, display mask, and reflection, and the output keeps the hardware's transparency with `--alpha` or `--codec hevc-alpha`. The camera follows the content under it frame by frame, so it changes as a recording moves between dark and light screens. Where the fold compresses the recording, fine detail keeps a steady tone instead of shimmering. `--rotate` and every output codec work as they do for other frames. `--device` applies to every input, so a merge frames each recording in the same pose.

A framed video frame matches the same image framed as a screenshot; the two differ only by resampling differences too small to see. Like a screenshot, each frame is projected at twice the output size and filtered down, so these exports take several times longer than flat frames.

Any recording with the inner display's shape fits, at any scale, so recordings at the even sizes recorders produce, 2852 × 2006 and 2006 × 2852, work unchanged. For these two poses Frames reads the recording's rotation metadata, so a recording stored sideways with a rotation flag is framed the way it plays: one that plays in landscape goes to Book Pose, and one that plays in portrait goes to Laptop Pose. A recording with another shape is rejected instead of being stretched.

## Merging with other devices

Merged images and videos show devices at their real relative sizes. From Apple's specifications, iPhone Duo is 117.8 mm tall, 84.1 mm wide closed, and 164.6 mm wide open. Next to an iPhone 18 Pro, which is 150.0 mm tall, a closed Duo in portrait or an open Duo in landscape is about 79% of its height. Frames measures each device by its visible body, so differently padded frame images don't skew the result, and it aligns device bottoms.

## Known limitations

- Apple's outer landscape artwork has the camera at the top left. Screenshots taken in the opposite landscape orientation are the same size, but their camera area is at the bottom right, so the frame's camera covers part of the screenshot.
- Capture sizes are verified in the Xcode 27.1 simulator, not on iPhone Duo hardware. Display Zoom modes are untested.

## Rebuild the pack

The standard pack adds Apple's iPhone Duo artwork to the previous pack with `scripts/build_duo_assets.py`. Download Apple's [iPhone Duo artwork](https://devimages-cdn.apple.com/design/resources/download/Bezel-iPhone-Duo.dmg) and keep its `PNG` folder next to `Apple Design Resources License.rtf`. The base pack must not already include Duo, and the output folder and ZIP must not exist:

```bash
python3 scripts/build_duo_assets.py \
  --source /path/to/Bezel-iPhone-Duo/PNG \
  --base-assets /path/to/Frames \
  --output /path/to/new/Frames \
  --archive /path/to/AppleFrames402.zip
```

This builder copies the base PNGs unchanged and adds ten bezels, five screen masks, and six size entries to `NewFrames.json`. It checks each opening against the expected geometry, keeps the camera in the bezel, preserves the outer display's asymmetric corners, and verifies that lossless optimization leaves every decoded pixel unchanged. The ZIP has a fixed file order and timestamps. Apple's Design Resources License, included in the pack, governs the artwork; the repository's MIT license does not replace it.

The partially open poses come from the Photoshop templates in the same download. `scripts/build_duo_folded_assets.py` adds them to a pack that already has iPhone Duo. It needs only Python and Pillow, and reads the templates' layers directly. It writes each pose's two frames, screen mask, and camera layers, plus one catalog entry per pose with the perspective, camera, and reflection data. The build fails if a pose would enlarge a native screenshot anywhere on the display:

```bash
python3 scripts/build_duo_folded_assets.py \
  --source /Volumes/Bezel-iPhone-Duo/Photoshop \
  --base-assets /path/to/Frames \
  --output /path/to/Frames-with-folded-Duo
```

Use `frames --assets /path/to/Frames-with-folded-Duo -d "iPhone Duo Book Pose" inner-landscape.png` to try the built pack.

`scripts/release_pack.py` turns a built pack into a release. It checks that every file of the previous pack is still there and byte-identical, that the catalog only gains the named entries, and that every new file is a PNG for one of them. Then it copies the pack to a new folder, sets `version.txt`, writes the ZIP, and prints its size and SHA-256. The previous pack can be its published ZIP or a folder:

```bash
python3 scripts/release_pack.py /path/to/Frames-with-folded-Duo \
  --base /path/to/AppleFrames421.zip \
  --version 4.2.2 \
  --added "iPhone Duo Inner Partially Open Landscape" \
  --added "iPhone Duo Inner Partially Open Portrait" \
  --output /path/to/Frames-4.2.2 \
  --archive /path/to/AppleFrames422.zip
```
