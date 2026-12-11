---
name: frames
description: Frame screenshots and screen recordings with Apple device bezels using the Frames MCP tools. Use when the user asks to add device frames or bezels, make device mockups, frame their latest screenshot, merge screenshots side by side, or check which device a screenshot matches.
---

# Framing with Frames

Use the Frames MCP tools. Frames runs on the user's Mac. Its signed
Capability Host reads and writes the files, so you never need folder access
yourself.

## Find the inputs

- "My latest screenshot" or "the recording I just made": call
  `frames_recent` (`kind: images` or `videos`, small `limit`). It looks in
  the macOS screenshot folder and on the Desktop and says which device each
  image matches.
- A file the user names: pass its absolute path on the Mac. Folders work too.
- A file the user attached in this app: upload it when the tool offers the
  upload form. Otherwise ask where it is saved on the Mac.

## Frame

- Screenshots: `frames_frame` with `images`. Frames detects the device from
  the pixel size. Add `color` (a name from `frames_devices`, or `random`).
- Several screenshots in one image: `merge: true`, or `batch: N` for groups.
- Recordings: `frames_frame_video` with `videos`. It can take minutes. If you
  get a task, poll it until it completes; do not call the tool again.
- Unsure of the device? `frames_info` or `frames_video_info` shows the match
  without rendering. Force one with `device` (exact names in
  `frames_devices`).

## Choose video options

The defaults (H.264 MP4, white background, `best`, audio kept) suit most
requests. Change them only when the user asks for something they do not give:

- Smaller file: `preset: compact`. For a small file with a dark canvas, add
  `background: black` or `#RRGGBB`.
- Transparent background: `codec: hevc-alpha` to send to Apple apps; it is
  compact, but not every app plays it. `alpha: true`
  makes a ProRes 4444 MOV for editing and compositing; it is much larger.
  Ask which one when the user does not say where the video is going.
- Silent output, or a test clip: `strip_audio: true`.
- Several recordings in one video: `merge: true` plays them all at once and
  drops the audio. `playback_offset: true` plays them left to right, one
  after another, and keeps each one's audio.
- Sideways result: Frames turns a recording upright from its rotation flag.
  When the content is landscape but `frames_video_info` matches a portrait
  frame, the recording has no flag: call it again with `rotate: clockwise`
  or `counterclockwise`, and render once it matches the landscape frame.
  Don't add `rotate` to a recording that already matches.
- Checking a transparent result: HEVC-alpha transparency shows only in Apple
  players. A probe that reports an opaque video does not mean the alpha is
  missing; do not tell the user it is.

## Frames to pick by name

Frames detects most devices from the pixel size, and picks the newest frame
when several share one. Pass `device` (exact names in `frames_devices`,
which lists these under `manual`) when:

- The user wants an older model that shares a size. An iPhone 17 screenshot
  frames as iPhone 18 Pro by default; ask for `iPhone 17 Pro Portrait` by name.
- iPhone Duo poses: `iPhone Duo Book Pose` (inner landscape screenshot) and
  `iPhone Duo Laptop Pose` (inner portrait) show a half-open phone.
  `iPhone Duo Outer Open` shows the back of the open phone, display on the
  right, for an outer portrait screenshot. None is chosen automatically.
- iPhone Duo inner-display recordings from the simulator: name
  `iPhone Duo Inner Portrait` or `iPhone Duo Inner Landscape`.
- A Mac screenshot taken at a scaled resolution, such as 2560 × 1656 from a
  15-inch MacBook Air: name the Mac. Frames scales a screenshot with the
  screen's shape to fill it, and warns when the shape differs.
- Apple HomeView on a wall: `HomeView Wall Mounted`. Plain `HomeView` is
  the default.

Pass the screenshot as it is. Do not resize it or draw a camera cutout: the
frame already has the camera. Two things to say plainly when they come up:
iPhone Duo sizes were checked in the Xcode simulator, except 1383 × 2034
and 2034 × 1383 (outer screenshots with Shift Left Edge on, from a real phone),
and the HomeView frames are unofficial, made from Apple Store photos.

## Where files go

- Framed files are saved next to the originals, or in `output_folder` or a
  `subfolder` when the user asks. Uploaded files stay in Frames' job folder.
- Frames never replaces a file. A taken name gets a number:
  `shot_framed 2.png`.
- Each result shows a preview, the saved path, and a `frames://jobs/...`
  link to the full file. Tell the user the path.

## When something fails

- "Capability Host is unavailable", or a folder permission is missing: call
  `frames_doctor` and give the user its fix. Never suggest granting Desktop,
  Documents, or Downloads access to Terminal, Python, or the AI app.
- "Assets not found": the user runs `frames setup` on the Mac.
- A file outside the Mac (a URL, another device): Frames cannot reach it.
  Ask the user to upload it or save it on the Mac first.
