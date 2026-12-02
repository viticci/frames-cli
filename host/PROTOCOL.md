# Frames Capability Host: protocol and job contract

This is the contract between the `frames` Python client (the CLI and its MCP
server) and **Frames Capability Host.app**, a small signed Mac app that holds
macOS folder permissions for Frames and runs framing jobs. Change both sides
together, and bump `protocol` for any incompatible change.

## Why the host exists

macOS asks before a process reads the Desktop, Documents, Downloads, iCloud
Drive, or an external disk. It attributes that access to the app that started
the process. When Claude Desktop or Codex starts `frames mcp serve`, the
prompt would name that AI app, and every AI app would need its own grant.

The host is one app that holds those grants. The MCP server never reads the
user's folders itself. It writes a job description into a job folder in
Application Support, which macOS does not protect, and asks the host to run
it. The host starts the Frames engine as its own child process, so macOS
attributes every file read and write to **Frames Capability Host**.

## Identity and paths

| Item | Value |
| --- | --- |
| App | `~/Applications/Frames Capability Host.app` |
| Bundle ID and LaunchAgent label | `net.macstories.frames.capability-host` |
| Support folder (`SUPPORT`) | `~/Library/Application Support/frames`, or `$FRAMES_SUPPORT_DIR` |
| Socket | `SUPPORT/host/capability-host.sock` (folder `0700`, socket `0600`) |
| Host state | `SUPPORT/host/state.json` |
| Jobs root | `SUPPORT/jobs` (`0700`) |
| Engine | `Contents/Resources/Engine/frames` and `Contents/Resources/Engine/runner.py` |
| Python | `Contents/Resources/Python/bin/python3` (pinned python-build-standalone with Pillow) |

The engine is a copy of the repository's `frames` script made at build time,
so the host must be rebuilt after the engine changes. `status` reports the
engine's version so the client can warn about a stale host.

## Transport

- Unix domain stream socket. The host checks the peer with `getpeereid` and
  closes connections from any other user ID.
- One request and one response per connection.
- Each message is a 4-byte big-endian unsigned length followed by that many
  bytes of UTF-8 JSON. Requests over 1 MiB are refused with `request_too_large`.
- The host answers within 5 seconds for every operation except
  `requestAccess`, which waits for the person to answer macOS prompts.

Request: `{"protocol": 1, "op": "<name>", ...}`

Success: `{"ok": true, ...}`

Failure: `{"ok": false, "code": "<snake_case>", "message": "<one sentence>"}`

A request whose `protocol` is not `1` fails with `protocol_mismatch` and
includes `"protocol": 1` so the client can say which side is stale.

## Operations

### `ping`

`{"ok": true, "version": "2.0.0", "protocol": 1, "pid": 123}`

### `status`

Never shows a macOS prompt.

```json
{
  "ok": true,
  "version": "2.0.0",
  "protocol": 1,
  "pid": 123,
  "bundlePath": "/Users/me/Applications/Frames Capability Host.app",
  "engine": {"python": "…/python3", "frames": "…/frames", "runner": "…/runner.py",
             "version": "2.0.0", "ok": true},
  "ffmpeg": "/opt/homebrew/bin/ffmpeg",
  "ffprobe": "/opt/homebrew/bin/ffprobe",
  "folders": {
    "desktop":   {"path": "/Users/me/Desktop",   "state": "granted"},
    "documents": {"path": "/Users/me/Documents", "state": "notRequested"},
    "downloads": {"path": "/Users/me/Downloads", "state": "denied"},
    "icloud":    {"path": "/Users/me/Library/Mobile Documents/com~apple~CloudDocs", "state": "granted"}
  },
  "jobsRoot": "…/jobs",
  "runningJobs": ["…"]
}
```

`engine.version` is read from the `VERSION = "…"` line of the bundled
`frames`, without running it. `ffmpeg` and `ffprobe` are the first executable
found in `/opt/homebrew/bin`, `/usr/local/bin`, `/opt/local/bin`, or `null`.
The host trusts these programs: they run inside a job with the host's folder
access, so they must be the ffmpeg the person installed.

Folder `state` is `granted`, `denied`, or `notRequested`. Only a folder that
`requestAccess` has asked about before is probed, because probing a folder
macOS has never asked about shows the prompt. The last result per folder is
kept in `state.json`; `status` re-probes recorded folders (which never
prompts) so a change in System Settings shows up.

### `requestAccess`

`{"op": "requestAccess", "folders": ["desktop", "documents", "downloads", "icloud"]}`

Lists each folder's contents (`contentsOfDirectory`) from the host process,
which shows the macOS prompt for any folder not yet decided, and blocks until
it is answered. Records each result in `state.json`. Returns `{"ok": true,
"folders": {…same shape as status…}}` with all four folders. Unknown folder
names, or an empty list, fail with `invalid_request`. One request runs at a
time. A folder that does not exist (iCloud Drive turned off) is reported
with `"exists": false` and keeps its recorded state.

### `start`

`{"op": "start", "jobId": "<id>"}`

Validates, then starts the runner and returns as soon as the child process
exists:

1. `jobId` matches `^[A-Za-z0-9_-]{16,64}$`.
2. `jobsRoot/jobId` exists, is a directory and not a symlink (`lstat`), and is
   owned by the host's user.
3. `job.json` inside it is a regular file, not a symlink, at most 1 MiB.
4. `status.json` and `status.json.lock`, when present, are regular files, so
   a writer can always record a terminal status.
5. Nothing the runner creates exists yet: `out`, `previews`, `result.json`,
   `progress.jsonl`, `runner.pid`. A job runs once, in a fresh folder; a
   planted symlink can never turn one of its writes into a replacement.
6. The job is not running and its status is not terminal (`invalid_job`).
   At most 4 jobs run at once; a fifth fails with `busy`.

The child is `Python -I -B runner.py <jobDir>` with:

- working directory `<jobDir>`, stdin `/dev/null`, stdout and stderr appended
  to `<jobDir>/runner.log`
- its own process group, so `cancel` can stop ffmpeg too
- a fixed environment, nothing inherited from the request: `HOME`, `USER`,
  `LOGNAME`, `TMPDIR` (the host's), `LANG=en_US.UTF-8`,
  `PATH=/opt/homebrew/bin:/usr/local/bin:/opt/local/bin:/usr/bin:/bin:/usr/sbin:/sbin`,
  `FRAMES_ENGINE=<…/Engine/frames>`, `FRAMES_HOST_VERSION=<version>`,
  `PYTHONDONTWRITEBYTECODE=1`, and `FRAMES_SUPPORT_DIR` when the host has one.

Returns `{"ok": true, "jobId": "…", "pid": 456}`.

When the child exits, the host stops anything left in its process group (an
ffmpeg, say), then reads `status.json` under the status lock (see below). If
the status is not terminal, the host writes `failed` with
`error: {"code": -32603, "message": "The Frames job runner stopped (exit code N) before it finished."}`.
A runner ended by a signal reports 128 plus the signal number.

### `cancel`

`{"op": "cancel", "jobId": "<id>"}`

Answers at once. If the job is running: send `SIGTERM` to its process group,
then `SIGKILL` 5 seconds later if anything in it is still alive. Under the
status lock, if the status is not terminal, write `cancelled` with
`statusMessage: "Cancelled."`, also for a job that exists but is not
running. Returns `{"ok": true, "wasRunning": true|false}`.

### Errors

`invalid_request`, `protocol_mismatch`, `request_too_large`, `unknown_op`,
`invalid_job`, `busy`, `spawn_failed`, `engine_missing`.

## Job folder

The client creates `jobsRoot/<jobId>/` (mode `0700`) with:

| File | Written by | Meaning |
| --- | --- | --- |
| `job.json` | client | What to run. Read only by `runner.py`. |
| `status.json` | client (initial), runner, host | The task state. |
| `status.json.lock` | anyone | `flock` target for status writes. |
| `result.json` | runner | The finished result. |
| `runner.log` | host | The runner's stdout and stderr. |
| `in/` | client | Uploaded inputs staged for this job. |
| `out/` | runner | Rendered outputs before they move to their destination. |
| `previews/` | runner | Small PNG previews of each output. |

`status.json`:

```json
{"status": "working", "statusMessage": "Rendering 1 of 2 (40%)",
 "createdAt": "2026-11-30T10:00:00Z", "lastUpdatedAt": "2026-11-30T10:00:05Z",
 "progress": {"current": 0.4, "total": 1.0}}
```

`status` is one of `working`, `completed`, `failed`, `cancelled`. The last
three are terminal and never change again. Failed jobs also carry
`error: {"code", "message"}`.

The runner writes `runner.pid` (its process ID) when it starts, and gives
the engine 20 minutes, or 3 hours for `video`. A job past its limit was most
likely waiting on a macOS permission prompt nobody answered; it completes
with a tool error that says so instead of holding a job slot.

**Status writes.** Every writer takes an exclusive `flock` on
`status.json.lock`, reads `status.json`, does nothing if it is already
terminal, then writes the new value to a temporary file in the same folder and
renames it over `status.json`. Writers preserve `createdAt`.

## Housekeeping

At launch the host ends every job left `working` with nobody to finish it,
as `failed`: one whose `runner.pid` names no live process running the
bundled Python (the Mac restarted, or the host and runner both died), and
one never started whose status is more than 10 minutes old. A runner
orphaned by a host crash alone is still alive and finishes its job.

At launch and every hour the host removes job folders under `jobsRoot` whose
`status.json` (or, without one, the folder) was last modified more than 48
hours ago and which are not running. It only considers names that are valid
job IDs.

When launchd stops the host with `SIGTERM`, it stops its running jobs and
marks them `failed` ("Frames Capability Host quit before the job finished.").

## Launch

- `--run-capability-host [--socket PATH]`: run as the background host. The
  LaunchAgent uses this.
- With no arguments (opened from Finder), the app shows one alert that says
  what it is and where to manage it (`frames host status`), then quits.
- Opened from Finder while the host runs, macOS hands the open to the
  running host, which shows the same alert and keeps serving. The host runs
  a full AppKit event loop for this: an app that never finishes launching
  makes Finder say it "is not open anymore".
