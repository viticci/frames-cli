# Changelog

## 2.2.0 — 2026-12-19

Frames 2.2.0 fixes a crash on Macs where your account can't open `/usr/local/bin`. No new asset pack.

- `frames mcp status` stopped with "Permission denied: '/usr/local/bin/tailscale'" when only an administrator could open `/usr/local/bin`, because Frames looks for Tailscale there. So could other commands that check for Tailscale, such as `frames mcp install`. Frames now skips a folder it can't open and looks in the next place. Only the copy of Frames inside Frames Capability Host, or one running on Python 3.13 or earlier, was affected.
- The check for Homebrew, when Frames offers to install ffmpeg, had the same problem and the same fix.

## 2.1.1 — 2026-12-19

Frames 2.1.1 gives Frames Capability Host and Install Frames a new pixel icon: a phone frame. Nothing else changes, and there is no new asset pack.

## 2.1.0 — 2026-12-19

Frames 2.1.0 updates file uploads in the MCP server to the current draft of MCP's Files extension. It matters only if an AI app uploads files to Frames over Tailscale. Framing is unchanged, and there is no new asset pack.

### File uploads over MCP

- When an app calls Frames over Tailscale with a file that isn't in the request, Frames answers with an address to upload it to. On December 14 the draft [changed the form of that answer](https://github.com/modelcontextprotocol/experimental-ext-file-uploads/pull/21): it is now MCP's own `input_required` result, with the upload addresses in `_meta` under `io.modelcontextprotocol/files`. It used to be a separate `upload_required` result.
- Frames sends only the new form. An app that knows only `upload_required` can't upload large files to Frames 2.1.0 until it supports the new draft. It can still send files inline, up to 4 MiB over Tailscale.
- Files sent inline, the upload itself, the second call with `requestState`, and downloads work as before. So do apps on the same Mac, which send files inline or as paths.
- The Files extension is still experimental, so its format can change again.

## 2.0.4 — 2026-12-11

Frames 2.0.4 fills the screen when you pick a device with `--device` for a screenshot taken at another size, such as a Mac screenshot taken at a scaled display resolution. No new asset pack.

### Scaled screenshots with `--device`

- A MacBook set to a scaled resolution takes screenshots with the screen's shape but not its size: 2560 × 1656 on a 15-inch MacBook Air, whose panel is 2880 × 1864. With `-d "MacBook Air M5 15"`, Frames pasted the screenshot unscaled in the top-left corner of the screen and left the rest empty. Thanks to KevinLeeeee323 for the report (#22).
- With `--device`, a screenshot or recording with the screen's shape, within 1%, is now scaled to fill the screen exactly. Whether `--device` scaled at all used to depend on the order of the asset pack's catalog, so MacBook Pro M5 14 scaled to the right width but could leave a strip at the bottom, and MacBook Air M5 15, MacBook Pro 13, iMac, and Studio Display didn't scale.
- A size Frames already matches to the device you pick frames exactly as before, and so does automatic detection.
- A screenshot with a different shape is framed as before, with a warning that it may not fill the screen. Some of these still look right, such as a MacBook Pro PROLED 14 screenshot in the MacBook Pro M5 14 frame, whose extra rows fall under the bezel.
- Where the asset pack gives only the screen's width, as for iMac, Studio Display, and several iPads and Apple Watches, `--device` scales the input to that width.
- Without `--device`, Frames still picks a frame from the screenshot's width, so a scaled Mac screenshot can match another Mac or none. Pick the Mac with `--device`.

## 2.0.3 — 2026-12-05

Frames 2.0.3 frames landscape iPhone Duo screenshots taken with Shift Left Edge turned on, matches rotated screen recordings the way they play, and moves to asset pack 4.3.3. Run `frames setup` after updating to download it.

### iPhone Duo Shift Left Edge in landscape

- With the setting on, outer landscape screenshots are 2034 × 1383 instead of 2034 × 1398, and Frames stopped with "Unknown device" for them. 2.0.2 handled portrait only.
- These screenshots now frame as iPhone Duo Outer Shifted Landscape. Outer Landscape shows the phone with its camera at the top left, so the display's left edge, and the strip the setting leaves there, is at the bottom. The frame draws the strip in black below the screenshot. Night Sky and Star White; it uses your saved iPhone Duo Outer color.
- Measured on a real iPhone Duo: the screenshot's rounded black corners are on its bottom edge, next to the strip.

### Rotated screen recordings

- A recording stored sideways with a rotation flag, like some landscape iPad mini recordings, matched the frame for its stored shape. A landscape recording got the portrait frame, with half the screen left white. Frames now matches the size the recording plays at. Thanks to guitaripod for the fix (#21).
- `--rotate` now turns the picture after the flag, so it's only for recordings that still play sideways, which have no flag. The README and skills suggested `--rotate counterclockwise` for these iPad recordings. For flagged ones, that picked the landscape frame but left the picture sideways and clipped. The docs now say when to use it.
- `video-info --rotate` showed the stored size as the source, for example "1512x2316 → 1512x2316". It now shows the upright size.

### Asset pack 4.3.3

`frames setup` now downloads [AppleFrames433.zip](https://cdn.macstories.net/images/uploads/2026/12/05/appleframes433-1796476908063-9e51345c3b.zip), pack version 4.3.3.

- Adds the two landscape Shift Left Edge frames, their mask, and a colorless copy of the Night Sky frame to pack 4.3.2, for 327 PNGs. Every file from 4.3.2 is byte-identical, and the catalog only gains the 2034 × 1383 entry. With the colorless copy, Frames 2.0.2, including the engine inside Frames Capability Host, frames these screenshots in Night Sky once the pack is installed.
- `scripts/build_duo_shifted_assets.py` builds both orientations and adds whichever the base pack lacks. Built from pack 4.3.1, it gives the same portrait files as 4.3.2.
- The Apple Frames shortcut 4.3.2 puts pack 4.3.2 back the next time it runs. Update the shortcut to 4.3.3 with this release.
- The ZIP is 56,890,259 bytes with SHA-256 `31f63eec882e94c53716beb2c93acde84b1a7ec7327184e04f4b0a3fb666235b`.

## 2.0.2 — 2026-12-04

Frames 2.0.2 frames iPhone Duo screenshots taken with Shift Left Edge turned on, and moves to asset pack 4.3.2. Run `frames setup` after updating to download it.

### iPhone Duo Shift Left Edge

- Settings > Display & Brightness > Shift Left Edge moves iPhone Duo's outer display content right to make room for a case, and leaves a black strip along the left edge. Outer portrait screenshots are then 1383 × 2034 instead of 1398 × 2034, and Frames stopped with "no frame" for them.
- These screenshots now frame as iPhone Duo Outer Shifted Portrait. The frame draws the strip in black and places the screenshot to its right, so it matches the phone. Night Sky and Star White; it uses your saved iPhone Duo Outer color. Screen recordings at that size work too.
- Measured on a real iPhone Duo. Landscape outer screenshots with the setting on are not supported yet.

### Asset pack 4.3.2

`frames setup` now downloads [AppleFrames432.zip](https://cdn.macstories.net/images/uploads/2026/12/04/appleframes432-1796385474177-39e9252ad7.zip), pack version 4.3.2.

- Adds the two Shift Left Edge frames, their mask, and a colorless copy of the Night Sky frame to pack 4.3.1, for 323 PNGs. With the copy, Frames 2.0.1 and earlier, including the engine inside Frames Capability Host, frame these screenshots in Night Sky once the pack is installed. Every file from 4.3.1 is byte-identical, and the catalog only gains the 1383 × 2034 entry.
- `scripts/build_duo_shifted_assets.py` builds the new files from the pack's own Outer Portrait frames.
- The Apple Frames shortcut 4.3.1 puts pack 4.3.1 back the next time it runs. Update the shortcut to 4.3.2 with this release.
- The ZIP is 56,046,118 bytes with SHA-256 `0d0778f72cc44366c37fb8c6690ef5fe8964eaa32651652eed55f8b01635e9f9`.

## 2.0.1 — 2026-12-03

Frames 2.0.1 adds a notarized download, so you no longer need Xcode or an Apple Development certificate to use Frames in AI apps.

- **Download Frames-arm64.dmg, open it, and open Install Frames.** Terminal then:
  - installs Frames Capability Host and asks macOS for folder access;
  - downloads the device frames if this Mac doesn't have them;
  - adds the `frames` command to `~/.local/bin`, unless you already have one;
  - offers to connect Claude Code, Claude Desktop, Codex, and Cursor.

  The apps and the disk image are signed with the MacStories Developer ID and notarized by Apple. Needs a Mac with Apple silicon and macOS 15 or later.
- **`frames host install` now downloads the notarized release.** It checks the release's Developer ID and Gatekeeper before running anything in it. To install your own build, pass it: `frames host install --app "build/Frames Capability Host.app"`.
- **If you built the host yourself for 2.0.0,** macOS asks for folder access once more after you switch to the release, because the release has a different signature.
- **`frames host status` tells you which side to update** when the host and your `frames` command are different versions.
- **`scripts/build_release.sh`** builds, notarizes, and staples the disk image.

## 2.0.0 — 2026-12-02

![Frames 2.0: ask your AI app to frame your screenshots](https://cdn.macstories.net/images/uploads/2026/12/02/shortcut-upload-1796227834405-62bb9301ea.png)

Frames adds Apple device bezels to screenshots and screen recordings from the command line. Version 2.0.0 brings Frames to AI apps: an MCP server, and Frames Capability Host, a signed Mac app that holds the folder permissions so no AI app, Terminal, or Python needs them. It uses asset pack 4.3.1, so there is nothing new to download.

### MCP server

- `frames mcp serve` speaks MCP 2026-07-28 (stateless, with `server/discover`) and the older initialize-based revisions back to 2024-11-05. `frames mcp install` connects Claude Code, Claude Desktop, Codex, and Cursor; `frames mcp install tailscale` serves your other devices over Tailscale.
- Seven tools: `frames_frame`, `frames_frame_video`, `frames_info`, `frames_video_info`, `frames_recent`, `frames_devices`, `frames_doctor`. Results include a preview, the saved path, and a link to the full file.
- **File uploads** with the draft Files extension: apps that declare it can send files inline (up to 48 MiB on this Mac), or out of band over Tailscale (up to 4 GiB, with `upload_required` and a one-time `requestState`). Framed files come back as download targets.
- **Long jobs** with the Tasks extension: video calls, and calls with more than six images, return a task to poll and cancel. Other apps get progress notifications.
- **A skill over MCP**: the `frames` skill is served with the Skills extension. It covers choosing video options (size, transparency, audio, rotation) and the frames that must be picked by name.
- The Tailscale endpoint's health check makes the server prove it holds the token, so `frames mcp status` cannot mistake another program on the port for Frames. If another program holds the port when Frames starts, Frames removes its Tailscale Serve mount until it has the port back.
- MCP never replaces a file. A taken name gets a number: `shot_framed 2.png`.
- A Claude Code plugin (`frames@frames`) supplies the server and the `frames` skill there, because Claude Code does not use the MCP Skills extension yet.

### Frames Capability Host

- A signed background app with a cute icon, started at login by the LaunchAgent `net.macstories.frames.capability-host`. macOS asks once, naming Frames Capability Host, for the Desktop, Documents, Downloads, and iCloud Drive.
- It runs each MCP job as its own child process, so macOS credits every file access to the host. It carries its own Python 3.13 and Pillow 12.3.0, so a Homebrew Python update cannot break the MCP server.
- `frames host install`, `status`, `permissions`, `restart`, and `uninstall`. `scripts/build_capability_host.sh` builds and signs it. [host/PROTOCOL.md](host/PROTOCOL.md) documents its socket protocol.

### CLI

- Install Frames as a Python tool with `uv tool install`, `pipx install`, or `pip install`; the package takes its version from the `frames` script. Thanks to [Frank Rupprecht](https://github.com/frankschlegel) ([#13](https://github.com/viticci/frames-cli/pull/13)).
- `frames recent` lists the newest screenshots and recordings in the macOS screenshot folder and on the Desktop.
- `frames list` and `frames list-colors` accept `--json`.
- Video progress can go to a file (`FRAMES_PROGRESS_FILE`), which the host turns into task progress.
- Asset pack downloads refuse an archive entry named with a drive letter (`D:/…`), which on Windows could be written outside the assets folder.
- Requires Python 3.9 or later (was 3.8). Installing with uv or pipx now includes the MCP server.

## 1.8.0 — 2026-11-18

Frames adds Apple device bezels to screenshots and screen recordings from the command line. Version 1.8.0 adds Apple HomeView and moves to asset pack 4.3.1. Run `frames setup` after updating to download it.

### Apple HomeView

- Frames HomeView screenshots and recordings: the tabletop model in Silver, Starlight, Rose Pink, and Space Gray, and the wall-mounted model in Silver and Space Gray. Silver is the default.
- 1088 × 1088 inputs, the display's native size and what the [HomeView Capture](https://github.com/DylanMcD8/HomeView-Capture) app saves, frame at 1:1.
- The tabletop model is automatic. Select the wall-mounted model with `--device "HomeView Wall Mounted"`. QuickTime's 1080 × 1080 captures scale up in both models, for screenshots and recordings.
- Apple publishes no HomeView bezels. `scripts/build_homeview_assets.py` builds the frames from Apple Store product images: it finds the display opening, removes the picture on it, and scales each image so the opening is exactly 1088 × 1088.
- `frames doctor` notes when the pack predates HomeView.

### Asset pack 4.3.1

`frames setup` now downloads [AppleFrames431.zip](https://cdn.macstories.net/images/uploads/2026/11/18/appleframes431-1795036082113-06f3c2ecbf.zip), pack version 4.3.1.

- Adds 6 HomeView frames and 2 screen masks to pack 4.2.2, for 319 PNGs. Every file from 4.2.2 is byte-identical, and the catalog only gains the HomeView entries.
- The Apple Frames shortcut 4.2.2 puts pack 4.2.2 back the next time it runs, which removes HomeView until `frames setup` runs again. Update the shortcut to 4.3.1 with this release.
- `scripts/release_pack.py` now accepts new screenshot sizes as well as manual variants. `--added` names frames instead of variants.
- Pack 4.3.0, a test build shared before release, left 1080 × 1080 captures unscaled in the wall-mounted frame. If you installed it, run `frames setup` again.
- The ZIP is 55,029,373 bytes with SHA-256 `97c0009a9c0de1bd635bae74f2906d3036eadfe4cededc4bef27ab9894a5ad08`.

## 1.7.3 — 2026-11-13

Frames adds Apple device bezels to screenshots and screen recordings from the command line. Version 1.7.3 frames screen recordings in the two partially open iPhone Duo poses. It uses asset pack 4.2.2, so there is nothing new to download.

### Videos in Book Pose and Laptop Pose

- `frames video` frames inner-display recordings on a partially open iPhone Duo. Select the pose by name, as for screenshots:

  ```bash
  frames video -d "iPhone Duo Book Pose" inner-landscape.mov
  frames video -d "iPhone Duo Laptop Pose" -c "Star White" inner-portrait.mov
  ```

- Every frame is projected the way a screenshot is, with the same perspective, filtering, display mask, and reflection, so a video frame matches the same image framed as a screenshot.
- The camera follows the content under it frame by frame, as it does for screenshots. It changes as a recording moves between dark and light screens.
- Where the fold compresses the recording, fine detail keeps a steady tone instead of shimmering as it scrolls.
- Any recording with the inner display's shape works, at any scale, including 2852 × 2006 and 2006 × 2852 recordings from the simulator. For these two poses Frames reads a recording's rotation metadata. A recording with another shape stops with an error that names the accepted sizes.
- `--alpha`, `--codec hevc-alpha`, `--background`, and `--rotate` work as they do for other frames. `--merge` frames every recording in the same pose, because `--device` applies to all inputs. Videos are 2564 × 2026 for Book Pose and 2064 × 1560 for Laptop Pose.
- These exports take several times longer than flat frames, because each frame is projected at twice the output size and filtered down, as a screenshot is.
- Videos in every other frame are unchanged.

## 1.7.2 — 2026-11-13

Frames adds Apple device bezels to screenshots and screen recordings from the command line. Version 1.7.2 adds two partially open iPhone Duo poses for screenshots, and moves to asset pack 4.2.2. The Apple Frames shortcut 4.2.2 uses the same pack. Run `frames setup` after updating to download it.

### iPhone Duo Book Pose and Laptop Pose

Thanks to [Frank Rupprecht](https://github.com/frankschlegel) ([#14](https://github.com/viticci/frames-cli/pull/14)):

- Frames inner-display screenshots on a partially open iPhone Duo, using Apple's official artwork in Night Sky and Star White. Book Pose holds the phone like an open book and takes landscape screenshots (2853 × 2007). Laptop Pose stands it like a small laptop and takes portrait screenshots (2007 × 2853). Mockups at Apple's announced 2670 × 1878 and 1878 × 2670 work too.
- Select a pose by name. Inner screenshots still get the flat Inner frames unless you ask for a pose:

  ```bash
  frames -d "iPhone Duo Book Pose" inner-landscape.png
  frames -d "iPhone Duo Laptop Pose" -c "Star White" inner-portrait.png
  ```

- Frames bends the screenshot across the fold with the perspective from Apple's Photoshop templates, then adds the reflection and the camera from the same templates.
- Framed images are 2564 × 2026 pixels for Book Pose and 2064 × 1560 pixels for Laptop Pose. Screenshots are never upscaled.
- The poses are for still images. `frames video` stops with a message that they are available for screenshots only.
- The poses use your saved default color for iPhone Duo Inner until you pick one for them. `frames colors` lists them once your pack has them, and `frames list-colors "Book Pose"` finds their finishes by short name.
- With an older pack, asking for a pose tells you the pack predates it and to run `frames setup`. `frames doctor` notes the same.

### Manual frames in `frames list`

- `frames list` now shows every installed frame that only `--device` selects under Manual frames. That adds the two poses with their short names, and older frames a newer default replaced, such as iPhone 17 Pro, iPhone 16 Pro, MacBook Pro 2021, and Studio Display XDR. Before, their exact names appeared in no command.

### Asset pack 4.2.2

`frames setup` now downloads [AppleFrames422.zip](https://cdn.macstories.net/images/uploads/2026/11/13/appleframes422-1794588278649-fcc6c33965.zip), pack version 4.2.2. It adds the pose frames, screen masks, and camera layers to pack 4.2.1, for 311 PNGs in total. Every file from 4.2.1 is byte-identical, and the catalog only gains the two pose entries.

- The Apple Frames shortcut 4.2.2 reads the same pack. It does not use the new entries, so its output does not change. Shortcut 4.2.1 puts pack 4.2.1 back the next time it runs, so update the shortcut too.
- `scripts/build_duo_folded_assets.py` builds the pose files from Apple's Photoshop templates. `scripts/release_pack.py` checks a new pack against the one it replaces and writes the ZIP.
- The ZIP is 52,516,512 bytes with SHA-256 `2e6082b101829e4bc939194123f2bf2a53a9b686454d28143e98e283bd734114`.

## 1.7.1 — 2026-11-10

- Frames the 16-inch PROLED screenshot captured at the Default display setting (3822 × 2478), its 2000 × 1297 chat copy, and the hardware's 4128 × 2694 More Space mode. Matches use both dimensions, so other images with these widths remain unsupported.
- Fits the full screenshot to the 3472 × 2266 frame opening before masking, including an explicit target height. Native PROLED and older MacBook Pro matches stay unchanged.
- Apple Frames shortcut 4.2.1 uses the same pack and target dimensions. Unsupported sizes stop with a readable alert before the variant lookup can use an empty model name.
- Asset pack [AppleFrames421.zip](https://cdn.macstories.net/images/uploads/2026/11/10/appleframes421-1794327573824-2869ef1354.zip) keeps all 303 PNG assets byte-identical to 4.2.0. Only the catalog and version change. ZIP: 51,739,608 bytes; SHA-256 `ac8b00e64fdc27900982796c738a51bb1b097056c3efa6830fc7753bd35ac299`.

## 1.7.0 — 2026-11-04

Frames adds Apple device bezels to screenshots and screen recordings from the command line. Version 1.7.0 adds iPad mini (A20 Pro) and Apple Watch Ultra 4, and moves to asset pack 4.2.0. The Apple Frames shortcut uses the same pack. Run `frames setup` after updating to download it.

### iPad mini (A20 Pro)

- Frames iPad mini (A20 Pro) screenshots with Apple's official bezels in Midnight and Starlight. Screenshots are 1512 × 2316 in portrait and 2316 × 1512 in landscape, verified with real captures from the device.
- The new size has its own frame, so 1488 × 2266 screenshots from older models still use the iPad mini 2021 frame.

### Apple Watch Ultra 4

- Frames Apple Watch Ultra 4 screenshots with Apple's official bezels, in all six case and band combinations. Screenshots are 422 × 514, verified in the Xcode 27.1 device profile.
- Ultra 3 has the same screen size, so Ultra 4 is now the default for 422 × 514 screenshots. Ultra 3 stays available with `--device "Watch Ultra 3"`.
- Apple's Ultra 4 artwork tints the whole screen with 4/255 black, which would darken every screenshot by about 1.6%. The pack clears that tint, so screenshots keep their exact colors.

### Asset pack 4.2.0

`frames setup` now downloads [AppleFrames420.zip](https://cdn.macstories.net/images/uploads/2026/11/04/appleframes420-1793823397151-4b30e2106a.zip), pack version 4.2.0. It adds 10 frames to pack 4.1.1, and every existing frame is byte-identical.

- `scripts/build_mini_ultra4_assets.py` adds Apple's PNGs with the same crop and optimization as the rest of the pack. `frames doctor` notes when a pack predates these frames.
- The ZIP is 51,739,555 bytes with SHA-256 `44e8416a12379e93defcdc85a5cb164aea45b12aaebd9a92f88ee0c954bca79a`.

## 1.6.1 — 2026-11-02

Frames adds Apple device bezels to screenshots and screen recordings from the command line. Version 1.6.1 moves to asset pack 4.1.1, which crops every frame to its device. Merges in the Apple Frames shortcut now get real-world proportions right, and framed images no longer carry an empty border. Run `frames setup` after updating to download the new pack.

### Asset pack 4.1.1: frames without empty borders

`frames setup` now downloads [AppleFrames411.zip](https://cdn.macstories.net/images/uploads/2026/11/02/appleframes411-1793621345258-74f1948d42.zip), pack version 4.1.1. Every frame is cropped to the device itself, and its offsets move with it.

- **Merges in the Apple Frames shortcut have the right proportions.** The shortcut scales merged devices by the height of the whole frame image and lines up their bottom edges. Apple's artwork has empty borders of different sizes, so devices came out up to 13% too small (the 2020 MacBook Air about a third too small) and sat at different heights. An unfolded iPhone Duo next to a folded one was 2% shorter and 24 pixels higher. The CLI already measured the device itself, so its merges do not change.
- **Framed images no longer include an empty transparent border.** A framed iPhone 18 Pro screenshot is 32 pixels narrower and 43 pixels shorter, and the device itself is pixel-identical.
- Lone stray pixels left in some of Apple's frames are gone, including an opaque dot in the corner of the colorless iPhone 17 Pro frame.
- `scripts/trim_pack.py` crops a pack. All colors of a device share one crop, and anything it removes is invisible: pixels at most 8/255 opaque, or isolated single pixels.
- The ZIP is 49,732,165 bytes with SHA-256 `09735118e8d2a35eb84e9fb33579a290ffc965d7e6364398893e04d2ccf1be90`.

## 1.6.0 — 2026-11-02

Frames adds Apple device bezels to screenshots and screen recordings from the command line. Version 1.6.0 adds MacBook Pro with PROLED XDR Display, fixes iPad mini alignment, and moves to asset pack 4.1.0, the same pack the Apple Frames shortcut uses. Run `frames setup` after updating to download it.

### MacBook Pro with PROLED XDR Display

- Frames MacBook Pro with PROLED XDR Display screenshots with Apple's official bezels in Silver and Space Black. 14-inch screenshots are 3024 × 1986 and 16-inch screenshots are 3472 × 2266. The Dynamic Island is part of Apple's frame.
- The 14-inch shares its width with the M5 MacBook Pro, so 3024-wide screenshots now match by height: 3024 × 1964 still uses the M5 frame.
- `scripts/build_proled_assets.py` adds Apple's PNGs to the standard pack, and `frames doctor` notes when a pack predates these frames.

### One asset pack, 17% smaller

`frames setup` now downloads [AppleFrames410.zip](https://cdn.macstories.net/images/uploads/2026/11/02/appleframes410-1793619065631-29622fdbc3.zip) (50.2 MB, down from 60.8 MB), pack version 4.1.0. The Apple Frames shortcut uses the same pack, so the CLI and the shortcut no longer ship different files.

- `scripts/optimize_pack.py` recompresses every frame. A frame is reduced to 256 colors only when that change is invisible: its worst 32-pixel block may differ by at most 2/255 on white and black backgrounds. The rest, including every mask, are recompressed losslessly. PNG data went from 66.1 MB to 51.3 MB.
- The ZIP is 50,212,957 bytes with SHA-256 `3baf1d730cf5769582b37570841cc8a7e2c4c6e9000364412ff489bfbf861b0d`.

### Fixes

Thanks to [Gianpiero Spinelli](https://github.com/gianpispi) ([#11](https://github.com/viticci/frames-cli/pull/11)):

- **iPad mini screenshots line up with the bezel.** Older packs swapped the x and y offsets, which clipped 4 pixels off two edges and left a 4-pixel gap on the other two. Pack 4.1.0 has the correct offsets, and the CLI corrects older packs when it loads them. Screenshots and videos both benefit.

## 1.5.1 — 2026-10-23

Frames adds Apple device bezels to screenshots and screen recordings from the command line. Version 1.5.1 makes video framing and merges faster and fixes video support on Arch Linux. It uses the same asset pack as 1.5.0, so there is nothing to download after updating the CLI.

### Faster video framing and merges

Thanks to [Finn Voorhees](https://github.com/finnvoor) ([#10](https://github.com/viticci/frames-cli/pull/10)):

- **Bezels and masks are decoded once** per export instead of once per frame. Output frames are unchanged.
- **Transparent ProRes uses the hardware encoder on macOS.** Macs without a ProRes engine fall back to the software encoder automatically. On an M5 Ultra, a transparent merge of two 4-second iPhone recordings dropped from 12.4s to 3.2s. Opaque pixels stay fully opaque, and hardware-encoded files are tagged with the BT.601 color matrix they already used.
- **Merges composite each device at 30fps in RGBA**, the merge's own frame rate, instead of compositing at full rate and dropping frames afterwards. A merge of two 11-second recordings went from about 7s to 5.5s with H.264, and from about 8.3s to 6.6s with HEVC.

H.264 and HEVC merges still use the software encoder. The hardware encoder saved about a second but made merged screen recordings 5 to 9 times larger.

### Fixes

- `frames doctor` and `frames video` accept ffmpeg version strings with an `n` prefix, such as `ffmpeg version n9.0.1` on Arch Linux. Before, Frames reported video tools as missing on those systems. Thanks to [guitaripod](https://github.com/guitaripod) for the report ([#9](https://github.com/viticci/frames-cli/issues/9)).

## 1.5.0 — 2026-09-30

Frames adds Apple device bezels to screenshots and screen recordings from the command line. Version 1.5.0 adds **iPhone 18 Pro, iPhone 18 Pro Max, and iPhone Duo** using Apple's official artwork. The 18 Pro models become the default for their screen sizes, Duo joins the standard asset pack, and merged frames now match real-world proportions more precisely.

### Update the CLI and the asset pack

The new devices need **Frames 1.5.0 or later plus the new standard asset pack**. Updating the CLI alone does not download the new artwork.

1. Update Frames using your existing [installation method](README.md#installation), then check that `frames --version` prints `frames v1.5.0`.
2. Run `frames setup` and accept the download. It fetches [AppleFrames402.zip](https://cdn.macstories.net/images/uploads/2026/09/30/appleframes402-1790756136687-572a1ccddd.zip) (60.8 MB): the previous pack plus 16 iPhone 18 Pro bezels, 10 iPhone Duo bezels, nine screen masks, and Apple's Design Resources License.
3. Run `frames doctor`. If it says your pack predates iPhone 18 Pro or iPhone Duo, the CLI is still reading an older folder; run `frames setup` again or point it at the new one.

The ZIP is 60,821,581 bytes with SHA-256 `5fecdd29acf4c3c6215a05629a07e2c5b30439597933859a7a71e153adad8fd3`.

### iPhone 18 Pro is the new default

iPhone 18 Pro and 18 Pro Max share screen sizes with the 17 Pro models, so these inputs now use the new frames automatically:

| Input width × height | Automatic frame |
| --- | --- |
| 1206 × 2622 | iPhone 18 Pro Portrait |
| 2622 × 1206 | iPhone 18 Pro Landscape |
| 1320 × 2868 | iPhone 18 Pro Max Portrait |
| 2868 × 1320 | iPhone 18 Pro Max Landscape |

Both models come in **Burgundy** (the default), **Glacier**, **Silver**, and **Black**, in portrait and landscape, for images and videos. The 17 Pro frames remain available with `--device`:

```bash
frames -c Glacier screenshot.png
frames video recording.mp4
frames -d "iPhone 17 Pro Portrait" screenshot.png
```

With an older pack, these sizes keep using the 17 Pro frames. `frames list` shows the defaults your installed pack provides, and `frames info` lists only the variants it can render.

### iPhone Duo

Both displays work in portrait and landscape, in **Night Sky** (the default) and **Star White**, for images and videos:

| Input width × height | Automatic frame |
| --- | --- |
| 1398 × 2034 | iPhone Duo Outer Portrait |
| 2034 × 1398 | iPhone Duo Outer Landscape |
| 2007 × 2853 | iPhone Duo Inner Portrait |
| 2853 × 2007 | iPhone Duo Inner Landscape |

These are the sizes the Xcode 27.1 iPhone Duo simulator captures, and they match the screen openings in Apple's artwork exactly. Mockups at Apple's announced inner resolution, 1878 × 2670, are still detected and scaled. A manual view shows the phone's back beside the outer screen:

```bash
frames -d "iPhone Duo Outer Open" outer-portrait.png
```

Duo is no longer a separate, experimental pack. If you selected `Frames-Duo-Experimental` from 1.4.1, run `frames setup` to switch to the standard pack; JSON output no longer includes an `experimental` field. Simulator recordings of the inner display aren't detected automatically yet; select their frame with `--device`. See the [iPhone Duo guide](docs/iphone-duo.md) for capturing screenshots in the simulator and known limitations.

### More accurate proportional merges

Merged images and videos scale each device to its real-world size. Frames now measures each device by its visible body instead of its frame image, because Apple pads each image differently, and it aligns the bottoms of the devices themselves. Previously, an iPhone Duo next to an iPhone 18 Pro came out about 1% too small and 10 pixels out of alignment.

## 1.4.1 — 2026-09-10

Frames adds Apple device bezels to screenshots and screen recordings from the command line. Version 1.4.1 adds **experimental iPhone Duo support** using Apple's official artwork and published display resolutions. Developers can test both displays in both orientations, choose either finish, and show the outer screen alone or beside the phone's back.

### Install the separate Duo pack

Duo requires **Frames 1.4.1 or later plus the new asset pack**. Updating the CLI alone does not install the artwork. The standard `frames setup` download remains AppleFrames401.zip, so existing users keep their current setup unless they select the Duo pack.

1. Update Frames using your existing [installation method](README.md#installation), then check `frames --version`.
2. Download [Frames-Duo-Experimental.zip](https://cdn.macstories.net/images/uploads/2026/09/09/frames-duo-experimental-1788997654596-a33ef863e7.zip) (95.2 MB) and extract it.
3. Select the enclosed `Frames-Duo-Experimental` folder with `--assets` for one command, or save it as your default with `frames setup`.

```bash
# Verify and use the pack without changing your saved default
frames --assets /path/to/Frames-Duo-Experimental --json doctor
frames --assets /path/to/Frames-Duo-Experimental --json info duo.png
frames --assets /path/to/Frames-Duo-Experimental duo.png

# Optional: save the pack as your default
frames setup /path/to/Frames-Duo-Experimental
```

The path must identify the **extracted folder**, not the ZIP or CDN URL. The pack includes all existing frames and has 519 PNGs. Its asset format version remains 4. See the [complete Duo guide](https://github.com/viticci/frames-cli/blob/1.4.1/docs/iphone-duo-experimental.md) for copyable download commands, checksums, setup verification, and restoring a previous pack.

### Choose the outer-screen view

Once the Duo pack is selected, a **1398 × 2034** input automatically uses the single outer-screen frame. Both examples below use the same screenshot; separate output folders retain both results:

```bash
# Outer screen only
frames --device "iPhone Duo Outer Portrait" -o outer-screen outer-portrait.png

# Back of the phone on the left, outer screen on the right
frames --device "iPhone Duo Outer Open" -o outer-and-back outer-portrait.png
```

`--device` also works with `frames video` and `frames video-info`. The outer-and-back view is an explicit choice; automatic detection always selects the single-screen view.

### Displays, colors, and videos

| Exact input width × height | Automatic frame |
| --- | --- |
| 1398 × 2034 | iPhone Duo Outer Portrait |
| 2034 × 1398 | iPhone Duo Outer Landscape |
| 1878 × 2670 | iPhone Duo Inner Portrait |
| 2670 × 1878 | iPhone Duo Inner Landscape |

All five views support **Night Sky** and **Star White**. Night Sky is the default unless another color preference is saved. Existing merge, batch, output, and video options work with the pack:

```bash
frames --color "Star White" inner-landscape.png
frames --merge --colors "Star White,Night Sky" outer-portrait.png inner-landscape.png
frames --json video-info outer-recording.mp4
frames video --device "iPhone Duo Outer Open" outer-recording.mp4
frames video --alpha inner-recording.mp4
```

Use `--assets /path/to/Frames-Duo-Experimental` with these examples if the pack is not your saved default. Video framing requires ffmpeg 5.1+ and ffprobe 5.1+. Normal video output has an opaque white canvas; `--alpha` produces transparent ProRes MOV.

### Framing and asset changes

- Detection checks both native dimensions, including orientation, instead of accepting a matching width with an unrelated height.
- Duo image/video metadata reports `experimental: true`. `frames list` labels the installed experimental views and lists the outer-and-back view as a manual choice.
- Added explicit asset `resizeHeight` support alongside `resizeWidth`. Inner screenshots scale to the larger openings in Apple's supplied artwork; existing entries without an explicit height keep their previous proportional behavior.
- Screen masks follow the enclosed openings in Apple's PNGs. The asymmetric outer corners, camera, and partly transparent bezel edges are preserved. Frames does not add concept interface controls to screenshots.
- Added a reproducible asset builder. It preserves existing frame files, checks the expected artwork dimensions, includes provenance and Apple's license, and refuses to overwrite an existing destination.
- Removed unused descriptive metadata from the ten Duo bezel PNGs and applied lossless compression where smaller. This saves 248,931 bytes (1.82%), with identical decoded RGBA pixels. The complete asset archive is 95,246,128 bytes.
- Updated the README, agent skill, help, splash, and dedicated Duo guide with installation and view-selection instructions.

### Experimental status and verification

The mappings use Apple's announced resolutions and official artwork. Generated screenshots and recordings verify framing geometry; they do not establish real-device capture behavior, Display Zoom support, or shipping iOS interface placement. Keep native input dimensions and let Frames perform the inner-display scaling.

The release checks include a fresh download from the final CDN URL, matching ZIP checksum and contents, temporary and saved-default asset selection, all five views in both finishes, an existing iPhone frame, image merging, and four Duo test-video exports. All 87 tests pass on Python 3.8 and 3.14, including native HEVC-alpha verification on the verification Mac. The complete CLI, builder, and tests compile under Python 3.8 through 3.14.

[Full comparison with 1.4.0](https://github.com/viticci/frames-cli/compare/1.4.0...1.4.1)

## 1.4.0 — 2026-09-08

Frames adds Apple device bezels to screenshots and screen recordings from the command line. Version 1.4.0 adds compressed video with transparency through an optional HEVC-alpha export mode on macOS. It also improves video merging, image transparency, output file handling, and scripting reliability.

### Compressed transparent video

- Added `frames video --codec hevc-alpha` for transparent HEVC-with-alpha MOV exports. This provides a smaller delivery format for compatible Apple apps and devices.
- Supports single videos, simultaneous merges, and sequential merges with `--playback-offset`, including device masks, rotation, per-input colors, and scaling by physical size.
- Defaults to a transparent canvas. An explicit `--background white`, `--background black`, or `--background "#RRGGBB"` overrides the whole canvas, including padding.
- Uses `.mov` filenames automatically. Explicit output files must also use `.mov`.
- Supports the existing size/quality presets with these HEVC-alpha bitrate targets:

| Preset | Target bitrate |
| --- | --- |
| `compact` | 4 Mbps |
| `balanced` | 7 Mbps |
| `best` (default) | 10 Mbps |

These are encoder bitrate targets, not file-size guarantees. Lower presets trade image detail for smaller files. HEVC-alpha rejects `--quality`; use `--preset` instead.

```bash
# Transparent HEVC MOV at the default best preset
frames video --codec hevc-alpha recording.mp4

# Smaller transparent export
frames video --codec hevc-alpha --preset compact recording.mp4

# Transparent side-by-side merge
frames video -m --codec hevc-alpha first.mp4 second.mp4

# Transparent merge with sequential playback
frames video -m --playback-offset --codec hevc-alpha first.mp4 second.mp4
```

HEVC-alpha requires macOS and an FFmpeg build with HEVC alpha support through VideoToolbox, Apple's video encoding framework. Frames checks alpha-encoder support before rendering. Unsupported configurations produce an error; Frames does not silently substitute opaque HEVC or ProRes. The receiving app must support HEVC with alpha.

HEVC-alpha output uses even encoded dimensions. Individual exports pad the device frame when necessary. Merges keep each device's original frame geometry for physical scaling and pad only the final canvas. Padding uses the selected background.

### File size example

Before release, a 20.27-second iPhone recording was framed at 1350 × 2760 pixels with its original audio:

| Export | File size |
| --- | --- |
| ProRes 4444 with transparency | 3.70 GB |
| HEVC-alpha, `best` | 30.3 MB |
| HEVC-alpha, `balanced` | 22.8 MB |
| HEVC-alpha, `compact` | 15.8 MB |

Sizes use decimal units and describe this recording, not a guaranteed compression ratio. Apple's native decoder verified that sampled transparency matched exactly for every HEVC-alpha preset. Copied audio packets matched the source.

### Existing export behavior

- The default H.264 MP4 still has a white canvas outside the device bezel. Use `--background` to choose another color.
- `--alpha` and `--background transparent` still select ProRes 4444 MOV unless `--codec hevc-alpha` is explicitly selected. `--alpha --codec hevc` also remains ProRes.
- ProRes is an editing and compositing format that can produce much larger files than the source recording. Its large size is expected, and `--preset compact` does not change ProRes encoding settings.
- Plain `--codec hevc` still creates opaque HEVC MP4. Select `--codec hevc-alpha` for compressed transparency.
- Single-video exports preserve audio unless `--strip-audio` is passed. Sequential merges concatenate audio and provide silence for inputs without audio. Simultaneous merges continue to omit mixed audio.

### Video rendering and output files

- Video merges now frame and combine their sources in one FFmpeg operation. This removes the temporary encoded video for each input and the extra encoding pass.
- Direct merges retain device masks, transparent spacing, bottom alignment, and sequential playback holds for future and completed videos.
- Video metadata inspection reads frame-image headers without decoding and caching full frame images.
- Fixed a progress-reporting stall that could occur when FFmpeg produced enough diagnostic output to fill its error pipe. Error details remain available, and interrupted renders stop the child process.
- When an output refers to an input file, including through a symbolic or hard link, rendering uses a temporary destination and replaces the output only after success. Failed renders preserve the original input.
- Multiple individual exports reject paths that would overwrite another input or send distinct inputs to the same output filename before any rendering begins.
- Source-size and savings reports use the original input sizes, including when an export replaces an input.

### Image framing

- Fixed merged images applying transparency twice. Partly transparent bezel pixels now retain their original alpha and color values.
- Reduced retained frame/mask images and avoided unnecessary image copies to limit memory use during repeated framing.
- Corrected batch-merge JSON so each frame's `scale_factor` describes the batch that was actually written.

### Command-line and configuration fixes

- Global `--json`, `--assets`, `--verbose`/`-v`, and `--no-color` options now work before or after every command without discarding earlier values.
- Verbose device, resize, and mask diagnostics go to standard error, keeping JSON on standard output parseable.
- Invalid configuration produces an actionable error that identifies the configuration file. Saved settings are no longer silently ignored. `frames doctor` remains usable to diagnose the problem.
- `frames setup --subfolder` and `frames setup --no-subfolder`, when used without an asset path, update only the saved output preference. They no longer enter interactive setup or check video dependencies.
- Asset checks handle unreadable version files and malformed metadata more reliably.

### JSON, documentation, and validation

- Added `output_codec` to rendered-video JSON for individual exports, merged output, and each merged input. Values are `h264`, `hevc`, `prores`, or `hevc-alpha`; the existing per-input `codec` field still describes the source.
- Documented HEVC-alpha merge geometry: per-input `output_dimensions` describes the original framed tile with `padded: false`; top-level `dimensions` describes the final encoded canvas.
- Updated the README, agent skill, CLI help, and splash with export recipes, format tradeoffs, configuration behavior, and JSON guidance.
- Documented native alpha verification. `ffprobe` and software HEVC decoders can expose only the opaque base layer; that alone does not show whether an HEVC-alpha file contains transparency.
- All 82 tests passed on Python 3.8 and 3.14, with no skipped tests on the verification Mac. The complete CLI and all six test modules compiled under CPython 3.8 through 3.14.
- Added an optional macOS regression test that decodes real HEVC-alpha exports with AVFoundation and checks masks, partly transparent pixels, merged geometry, and opaque padding. It requires FFmpeg, ffprobe, and a working Swift compiler, and skips when those prerequisites are unavailable.
- Verified all ten help pages, the splash, real screenshot and video exports, native transparency, audio preservation, rotation, both merge playback modes, and the installed CLI and skill.

Thanks to @iTwenty for the report and use case in [issue #5](https://github.com/viticci/frames-cli/issues/5).

[Full comparison with 1.3.2](https://github.com/viticci/frames-cli/compare/1.3.2...1.4.0)
