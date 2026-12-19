# Frames in AI apps (MCP)

MCP (Model Context Protocol) is the open protocol AI apps use to find and call
tools. Frames 2.0 includes an MCP server, so Claude Code, Claude Desktop,
Codex, Cursor, and other MCP apps can frame screenshots and recordings on your
Mac by asking for it in plain language: "frame my last screenshot in Silver",
"put these three side by side".

It works with the current MCP revision, 2026-07-28, and with apps still on the
older ones (2024-11-05 to 2025-11-25).

## How it fits together

```text
AI app  ->  frames mcp serve  ->  job folder  ->  Frames Capability Host  ->  frames engine
                (stdio)           (Application Support)   (signed app)          (Pillow, ffmpeg)
```

- **The MCP server** (`frames mcp serve`) is a process the AI app starts. It
  never opens your screenshots itself.
- **Frames Capability Host** is a small signed Mac app that runs in the
  background, starts at login, and holds the folder permissions. macOS asks
  once, naming **Frames Capability Host**, before it reads your Desktop,
  Documents, Downloads, or iCloud Drive. No AI app, Terminal, or Python needs
  those permissions.
- **A job** is one tool call. The server writes it to a folder in
  `~/Library/Application Support/frames/jobs/`, which macOS does not protect.
  The host runs the Frames engine on it as its own child process, so macOS
  credits every file read and write to the host.

The host also carries its own Python and Pillow, and the `frames` command AI
apps run lives inside it. A Homebrew Python update cannot break the MCP
server. [host/PROTOCOL.md](../host/PROTOCOL.md) documents the host's socket
protocol and job folders.

## Set up

Download [Frames-arm64.dmg](https://github.com/viticci/frames-cli/releases/latest/download/Frames-arm64.dmg)
from the [latest release](https://github.com/viticci/frames-cli/releases/latest),
open it, and open **Install Frames**. It needs a Mac with Apple silicon and
macOS 15 or later. Terminal opens and, in order:

1. Copies Frames Capability Host to `~/Applications`, adds the LaunchAgent
   `net.macstories.frames.capability-host`, and starts it.
2. Asks macOS for each folder. Choose **Allow** in each prompt.
3. Downloads the Apple Frames asset pack (about 55 MB) if this Mac doesn't
   have it.
4. Adds the `frames` command to `~/.local/bin`, unless you already have one.
5. Offers to connect the AI apps it finds: Claude Code, Claude Desktop,
   Codex, and Cursor.

Restart Claude Desktop afterwards; other apps pick Frames up in a new
session. The app and the disk image are signed with the MacStories Developer
ID and notarized by Apple. Before it runs anything, the installer checks that
signature.

Already have `frames` 2.0.1 or later from a clone, uv, or pipx?
`frames host install` downloads the same release, checks it the same way, and installs the host. Then
`frames mcp install` connects your AI apps.

### Build it yourself

From a clone, with Xcode:

```bash
scripts/build_capability_host.sh                         # builds and signs build/Frames Capability Host.app
frames host install --app "build/Frames Capability Host.app"
frames mcp install
```

The build signs the app with your first Apple Development identity, or with
`FRAMES_CODESIGN_IDENTITY`. Keep using the same identity: macOS ties the
folder permissions to it, so switching between your own build and the
release asks for folder access again. `scripts/build_release.sh` makes the
notarized disk image (MacStories' Developer ID only).

| Command | What it does |
| --- | --- |
| `frames host install [--app APP]` | Installs the notarized host from the latest release, or a build of your own |
| `frames host status` | Checks the host, its folder access, the asset pack, and ffmpeg, with a fix for each problem |
| `frames host permissions [desktop documents downloads icloud]` | Asks macOS again for folder access (shows prompts) |
| `frames host restart` | Restarts the host, for example after changing a permission in System Settings |
| `frames host uninstall` | Stops and removes the host and its LaunchAgent |
| `frames mcp install [claude-code claude-desktop codex cursor tailscale]` | Connects AI apps |
| `frames mcp status` | Shows which apps are connected |
| `frames mcp config` | Prints the entry to paste into an app Frames does not know |
| `frames mcp uninstall` | Disconnects AI apps |

Rebuild and reinstall the host after changing the `frames` script or
`frames_mcp`: the host carries its own copy. `frames host status` says when
the host and your `frames` differ, and which one to update.

## Tools

| Tool | What it does | Writes files |
| --- | --- | --- |
| `frames_frame` | Frames screenshots: one each, or merged side by side (`merge`, `batch`) | Yes, new ones only |
| `frames_frame_video` | Frames screen recordings with ffmpeg | Yes, new ones only |
| `frames_info` | Says which device each screenshot matches, without rendering | No |
| `frames_video_info` | Probes recordings: duration, codec, audio, matching device | No |
| `frames_recent` | Lists the newest screenshots and recordings (screenshot folder and Desktop) | No |
| `frames_devices` | Lists devices, sizes, and colors; with `device`, one device's colors | No |
| `frames_doctor` | The same checks as `frames host status` | No |

Inputs are absolute paths on the Mac, files or folders, or uploaded files
(see below). Options match the CLI flags: `color`, `colors`, `device`,
`merge`, `batch`, `spacing`, `no_scale`, and for video `codec`, `alpha`,
`background`, `preset`, `quality`, `rotate`, `strip_audio`, `playback_offset`.

**Where framed files go.** Next to each original, or in `output_folder`, or a
`subfolder` next to each original. Files that were uploaded stay in the job
folder. Frames never replaces a file: when `shot_framed.png` exists, the new
one is `shot_framed 2.png`. The writing tools are marked
`destructiveHint: false` for that reason.

**What a result contains.** A short text summary with each saved path, a PNG
preview of up to three outputs (a frame from the middle of a video), and a
`resource_link` to each full file at `frames://jobs/<job>/outputs/<n>`.
`structuredContent` has the engine's JSON, plus `outputs` with each file's
path, size, and SHA-256. Job folders, and so these links, last 48 hours.

## Uploading files

MCP's draft Files extension (`io.modelcontextprotocol/files`) lets an app send
a file it holds, such as a screenshot pasted into a chat, without the model
typing it out. Frames marks its `images` and `videos` items with
`x-mcp-file`, but only for apps that declare the extension; others see the
path form only.

- **On this Mac (stdio):** files travel inline, base64 in the call, up to
  48 MiB per call.
- **Over Tailscale (HTTP):** files up to 4 MiB can go inline. Larger ones,
  such as screen recordings up to 4 GiB, upload out of band. The call
  returns `input_required` with one upload target per file, listed in
  `_meta` under `io.modelcontextprotocol/files`. The app PUTs each file
  there with its usual token and calls again with the `requestState` it got.
  Frames checks the state, the arguments, and the bytes, uses each state
  once, then frames the files.
- **Downloads (HTTP):** an app that declares `download` gets a download
  target for each framed file in the result's `_meta`.

Frames checks every uploaded file's size and its first bytes, so a PNG
labelled as a video, or the reverse, is refused before anything runs.

## Long jobs

Framing a recording takes seconds to minutes. An app that declares the Tasks
extension (`io.modelcontextprotocol/tasks`) gets a task back at once, for
every video call and for more than six images. It polls with `tasks/get`
and can stop the job with `tasks/cancel`. The task ID is the job's ID, so
polling keeps working after the app or the server restarts. Tasks never
ask for input, so `tasks/update` has nothing to answer.

Other apps wait for the result. On stdio, an app that sends a
`progressToken` gets `notifications/progress` with the percentage ffmpeg has
reached.

## Claude Code

Claude Code 2.1 speaks MCP 2026-07-28 but declares none of its extensions
yet, so it gets the seven tools without uploads, tasks, or the skill. The
Claude Code plugin in this repository supplies the server and the same
`frames` skill (`/frames:frames`):

```bash
claude plugin marketplace add /path/to/frames-cli
claude plugin install frames@frames
frames mcp install claude-code     # removes a duplicate direct connection
```

`claude --plugin-dir ./plugins/claude-code` loads it for one session. The
plugin runs the host's bundled `frames`; set `FRAMES_MCP_LAUNCHER` to use
another one.

## Skill, resources, prompts

- **Skill:** apps on MCP 2026-07-28 find the `frames` skill through the Skills
  extension (`skills/list`, `skill://frames/SKILL.md`). It tells an agent how
  to find inputs, which tool to use, and what to do when something fails.
- **Resources:** `frames://guide` (a short guide) and the
  `frames://jobs/{jobId}/outputs/{index}` template.
- **Prompts:** `frame-latest-screenshot` and `frame-and-merge`.

## Other devices (Tailscale)

`frames mcp install tailscale` serves the same tools at
`https://<this Mac>.<tailnet>.ts.net/frames`, for your other devices only. It
listens on `127.0.0.1:7368` behind Tailscale Serve, refuses to run when
Funnel would make port 443 public, and keeps its token in Keychain.
`frames mcp token --copy` copies the token without printing it, and
`frames mcp config --format tailscale` prints the setup for another Mac.

## When something fails

| You see | Do this |
| --- | --- |
| "Frames Capability Host is not answering" | `frames host status`, then `frames host restart`, or `frames host install` |
| A folder shows `denied` | System Settings > Privacy & Security > Files & Folders > Frames Capability Host, turn the folder on, then `frames host restart` |
| A job waits a long time the first time | macOS may be showing a permission prompt on the Mac. Answer it, or run `frames host permissions` first |
| "Assets not found" | `frames setup` |
| "host engine 2.0.1, this frames 2.x" | Follow the fix `frames host status` prints: update `frames`, or reinstall the host |

Never grant Desktop, Documents, or Downloads access to Terminal, Python, or
an AI app to make Frames work. The host is the only thing that needs it.
