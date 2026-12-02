"""Frames' MCP tools: their schemas, and how a call becomes a host job and a result.

Every tool runs as a job in Frames Capability Host (see jobs.py), so the
person's folders are only ever read by the host. A call either waits for its
job (with progress notifications on stdio) or, for a client that declared the
Tasks extension, returns the job as a task to poll.
"""

from __future__ import annotations

import base64
import json
import os
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from . import host_client, jobs
from .files import (
    FileInputError,
    FileRef,
    check_bytes,
    check_metadata,
    decode_inline,
    display,
    input_item_schema,
    media_type_for,
    parse_file_input,
    safe_name,
    sniff,
    write_exclusive,
)
from .jsonrpc import INTERNAL_ERROR, INVALID_PARAMS, JsonRpcError
from .protocol import FILES_EXTENSION, MISSING_CLIENT_CAPABILITY, TASKS_EXTENSION, ProtocolContext, TransportProfile

MAX_PREVIEWS = 3
MAX_IMAGES = 50
MAX_VIDEOS = 8
IMAGE_TASK_THRESHOLD = 6  # more images than this become a task for clients that take tasks
OUTPUT_URI = "frames://jobs/{jobId}/outputs/{index}"
VIDEO_CODECS = ["h264", "hevc", "prores", "hevc-alpha"]
VIDEO_PRESETS = ["compact", "balanced", "best"]
ROTATIONS = ["none", "clockwise", "counterclockwise", "180"]


@dataclass
class CallContext:
    """Everything about one tools/call beyond its arguments."""

    protocol: ProtocolContext
    profile: TransportProfile
    principal: str = "local"
    request_state: Any = None
    progress: Callable[[float, str], None] | None = None
    cancelled: threading.Event = field(default_factory=threading.Event)
    transfers: Any = None  # uploads.FileTransfers on HTTP


@dataclass(frozen=True)
class Tool:
    name: str
    title: str
    description: str
    command: str
    annotations: dict[str, Any]
    schema: Callable[[bool], dict[str, Any]]  # files_enabled -> inputSchema
    input_key: str | None = None
    kind: str | None = None  # "image" or "video" for file inputs

    def descriptor(self, files_enabled: bool) -> dict[str, Any]:
        return {
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "inputSchema": self.schema(files_enabled),
            "annotations": {"title": self.title, **self.annotations},
        }


# ── Schemas ─────────────────────────────────────────────────────────────────


def _string(description: str, **extra: Any) -> dict[str, Any]:
    return {"type": "string", "description": description, "maxLength": 200, **extra}


def _bool(description: str) -> dict[str, Any]:
    return {"type": "boolean", "description": description}


def _obj(properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    schema: dict[str, Any] = {"type": "object", "properties": properties, "additionalProperties": False}
    if required:
        schema["required"] = required
    return schema


def _inputs(kind: str, files_enabled: bool, maximum: int) -> dict[str, Any]:
    noun = "screenshots" if kind == "image" else "recordings"
    upload = " or files you upload" if files_enabled else ""
    return {
        "type": "array",
        "description": f"The {noun} to use: absolute paths on this Mac (files or folders){upload}.",
        "items": input_item_schema(kind, files_enabled),
        "minItems": 1,
        "maxItems": maximum,
    }


COLOR = _string("Frame color name or number from frames_devices, or 'random'. Default: the device's saved or first color.")
COLORS = {"type": "array", "items": {"type": "string", "maxLength": 100}, "maxItems": 50,
          "description": "One color per input, in order; overrides color."}
DEVICE = _string("Force a named frame instead of detecting it from the pixel size, e.g. 'iPhone Duo Outer Open'.")
OUTPUT_FOLDER = {"type": "string", "maxLength": 4096,
                 "description": "Absolute folder on this Mac for the framed files. Default: next to each original; "
                                "uploaded files stay in Frames' job folder and come back in the result."}
SUBFOLDER = _string("Save into this subfolder next to each original, e.g. 'framed'.")


def frame_schema(files_enabled: bool) -> dict[str, Any]:
    return _obj({
        "images": _inputs("image", files_enabled, MAX_IMAGES),
        "color": COLOR,
        "colors": COLORS,
        "device": DEVICE,
        "merge": _bool("Merge all framed images side by side into one image."),
        "batch": {"type": "integer", "minimum": 2, "maximum": MAX_IMAGES,
                  "description": "Merge in groups of this many instead of one image."},
        "spacing": {"type": "integer", "minimum": 0, "maximum": 2000, "description": "Merge spacing in pixels (default 60)."},
        "no_scale": _bool("When merging different devices, keep pixel sizes instead of real-world proportions."),
        "output_folder": OUTPUT_FOLDER,
        "subfolder": SUBFOLDER,
    }, ["images"])


def video_schema(files_enabled: bool) -> dict[str, Any]:
    return _obj({
        "videos": _inputs("video", files_enabled, MAX_VIDEOS),
        "color": COLOR,
        "colors": COLORS,
        "device": DEVICE,
        "merge": _bool("Merge the framed videos side by side into one video."),
        "playback_offset": _bool("With merge: play the videos one after another, left to right."),
        "strip_audio": _bool("Remove the audio track."),
        "background": _string("Canvas color: white, black, transparent, or #RRGGBB. Default white."),
        "codec": {"type": "string", "enum": VIDEO_CODECS,
                  "description": "h264 (default, MP4), hevc (MP4), prores (MOV with alpha), hevc-alpha (MOV, Apple players)."},
        "alpha": _bool("Transparent background: ProRes 4444 MOV unless codec is hevc-alpha."),
        "preset": {"type": "string", "enum": VIDEO_PRESETS, "description": "Size and quality for H.264 and HEVC (default best)."},
        "quality": {"type": "integer", "minimum": 0, "maximum": 51, "description": "Software CRF override; lower is better."},
        "rotate": {"type": "string", "enum": ROTATIONS, "description": "Rotate before detecting the device."},
        "spacing": {"type": "integer", "minimum": 0, "maximum": 2000, "description": "Merge spacing in pixels (default 60)."},
        "no_scale": _bool("When merging different devices, keep pixel sizes instead of real-world proportions."),
        "output_folder": OUTPUT_FOLDER,
        "subfolder": SUBFOLDER,
    }, ["videos"])


def info_schema(files_enabled: bool) -> dict[str, Any]:
    return _obj({"images": _inputs("image", files_enabled, MAX_IMAGES)}, ["images"])


def video_info_schema(files_enabled: bool) -> dict[str, Any]:
    return _obj({
        "videos": _inputs("video", files_enabled, MAX_VIDEOS),
        "color": COLOR, "colors": COLORS, "device": DEVICE,
        "rotate": {"type": "string", "enum": ROTATIONS, "description": "Rotate before detecting the device."},
    }, ["videos"])


def recent_schema(_: bool) -> dict[str, Any]:
    return _obj({
        "limit": {"type": "integer", "minimum": 1, "maximum": 50, "description": "How many to list (default 10)."},
        "kind": {"type": "string", "enum": ["all", "images", "videos"], "description": "Default all."},
        "folders": {"type": "array", "maxItems": 10, "items": {"type": "string", "maxLength": 4096},
                    "description": "Absolute folders on this Mac. Default: the macOS screenshot folder and the Desktop."},
    })


def devices_schema(_: bool) -> dict[str, Any]:
    return _obj({"device": _string("Show the colors of devices whose name contains this, e.g. '18 Pro'. "
                                   "Without it, lists every supported device.")})


def doctor_schema(_: bool) -> dict[str, Any]:
    return _obj({})


WRITES = {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": False}
READS = {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False}

TOOLS: list[Tool] = [
    Tool("frames_frame", "Frame screenshots",
         "Add Apple device bezels to screenshots. Detects the device from each image's pixel size. "
         "Saves new PNG files (never replaces one) and returns a preview of each, its path on the Mac, "
         "and a resource link to the full file. merge or batch puts several devices side by side.",
         "frame", WRITES, frame_schema, "images", "image"),
    Tool("frames_frame_video", "Frame screen recordings",
         "Add Apple device bezels to screen recordings (MP4, MOV, M4V) with ffmpeg on this Mac. "
         "Takes seconds to minutes; clients with the Tasks extension get a task to poll. Saves new files "
         "(never replaces one) and returns a preview frame, the path, and a resource link.",
         "video", WRITES, video_schema, "videos", "video"),
    Tool("frames_info", "Detect devices in screenshots",
         "Report which device frame each screenshot matches, from its pixel size, without rendering.",
         "info", READS, info_schema, "images", "image"),
    Tool("frames_video_info", "Detect devices in recordings",
         "Probe recordings: duration, codec, audio, and the device frame each one matches, without rendering.",
         "video-info", READS, video_info_schema, "videos", "video"),
    Tool("frames_recent", "Find recent screenshots",
         "List the newest screenshots and screen recordings on this Mac, newest first, with the device each "
         "image matches. Looks in the macOS screenshot folder and on the Desktop unless folders are given.",
         "recent", READS, recent_schema),
    Tool("frames_devices", "List devices and colors",
         "List the devices Frames can frame, their screenshot sizes, and their frame colors; or, with "
         "device, just the colors of matching devices.",
         "list", READS, devices_schema),
    Tool("frames_doctor", "Check Frames",
         "Check Frames Capability Host, its folder permissions, the asset pack, and ffmpeg, with a fix for "
         "each problem. Call this when another tool says the host is unavailable.",
         "doctor", READS, doctor_schema),
]
TOOLS_BY_NAME = {tool.name: tool for tool in TOOLS}
MCP_TOOL_NAMES = tuple(TOOLS_BY_NAME)


def tool_list(context: ProtocolContext) -> list[dict[str, Any]]:
    """Tools in a fixed order. The file-upload form appears only for clients that declared it."""
    files_enabled = context.files is not None
    return [tool.descriptor(files_enabled) for tool in TOOLS]


# ── Validation ──────────────────────────────────────────────────────────────


def validate(tool: Tool, arguments: Any) -> dict[str, Any]:
    """Check arguments against the tool's schema (the upload form always allowed)."""
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        raise JsonRpcError(INVALID_PARAMS, "Tool arguments must be an object")
    schema = tool.schema(True)
    properties = schema["properties"]
    for name in schema.get("required", []):
        if name not in arguments:
            raise JsonRpcError(INVALID_PARAMS, f"Missing required argument: {name}")
    for name, value in arguments.items():
        if name not in properties:
            raise JsonRpcError(INVALID_PARAMS, f"Unknown argument: {name}. Allowed: {', '.join(properties) or 'none'}")
        _check(name, properties[name], value)
    return arguments


def _check(name: str, spec: dict[str, Any], value: Any) -> None:
    if "anyOf" in spec:
        if isinstance(value, str):
            _check(name, spec["anyOf"][0], value)
        elif not isinstance(value, dict):
            raise JsonRpcError(INVALID_PARAMS, f"{name} must be a path or a file object")
        return  # FileInput objects are checked by parse_file_input
    kind = spec.get("type")
    if kind == "string":
        if not isinstance(value, str) or "\x00" in value:
            raise JsonRpcError(INVALID_PARAMS, f"{name} must be a string")
        if len(value) > spec.get("maxLength", 10**9) or len(value) < spec.get("minLength", 0):
            raise JsonRpcError(INVALID_PARAMS, f"{name} has the wrong length")
        if "enum" in spec and value not in spec["enum"]:
            raise JsonRpcError(INVALID_PARAMS, f"{name} must be one of: {', '.join(spec['enum'])}")
    elif kind == "integer":
        if isinstance(value, bool) or not isinstance(value, (int, float)) or int(value) != value:
            raise JsonRpcError(INVALID_PARAMS, f"{name} must be a whole number")
        if value < spec.get("minimum", -10**18) or value > spec.get("maximum", 10**18):
            raise JsonRpcError(INVALID_PARAMS, f"{name} must be from {spec.get('minimum')} to {spec.get('maximum')}")
    elif kind == "boolean":
        if not isinstance(value, bool):
            raise JsonRpcError(INVALID_PARAMS, f"{name} must be true or false")
    elif kind == "array":
        if not isinstance(value, list):
            raise JsonRpcError(INVALID_PARAMS, f"{name} must be an array")
        if len(value) < spec.get("minItems", 0) or len(value) > spec.get("maxItems", 10**6):
            raise JsonRpcError(INVALID_PARAMS, f"{name} needs {spec.get('minItems', 0)} to {spec.get('maxItems')} items")
        for index, item in enumerate(value):
            _check(f"{name}[{index}]", spec["items"], item)


def _absolute(value: str, what: str) -> str:
    if not os.path.isabs(value):
        raise FileInputError(f"{what} {value!r} is not an absolute path. Give the full path on this Mac, starting with /.")
    return os.path.normpath(value)


# ── Calls ───────────────────────────────────────────────────────────────────


def call(tool: Tool, arguments: dict[str, Any], ctx: CallContext) -> dict[str, Any]:
    """Run a tool. Returns a CallToolResult, a CreateTaskResult, or an upload request."""
    # A retry that answers an upload request is checked before anything else,
    # in the order the Files extension sets: a bad state is -32602, whatever the tool.
    state = None
    if ctx.request_state is not None:
        if ctx.transfers is None:
            raise JsonRpcError(INVALID_PARAMS, "requestState is not one this server issued")
        state = ctx.transfers.verify(ctx.request_state, tool.name, arguments, ctx.principal)
    try:
        if tool.command == "doctor":
            return _doctor(ctx)
        return _run_job(tool, arguments, ctx, state)
    except FileInputError as error:
        return tool_error(str(error))
    except host_client.HostUnavailable as error:
        return tool_error(str(error), code=error.code)
    except host_client.HostError as error:
        return tool_error(str(error), code=error.code)


def _run_job(tool: Tool, arguments: dict[str, Any], ctx: CallContext, state: dict[str, Any] | None) -> dict[str, Any]:
    kind = tool.kind or "image"
    paths: list[tuple[int, str]] = []
    refs: list[tuple[int, FileRef]] = []
    for index, item in enumerate(arguments.get(tool.input_key, []) if tool.input_key else []):
        if isinstance(item, str):
            paths.append((index, _absolute(item, "Input")))
        else:
            ref = parse_file_input(item, f"{tool.input_key}[{index}]")
            check_metadata(ref, kind)
            refs.append((index, ref))
    _check_unique_ids([ref for _, ref in refs])

    # Everything that needs no upload is checked before asking for one.
    inline_total = sum(ref.size for _, ref in refs if ref.inline)
    if inline_total > ctx.profile.max_inline_bytes:
        return tool_error(
            f"The inline files total {inline_total} bytes; this connection accepts {ctx.profile.max_inline_bytes} "
            "bytes inline. Send fewer at once, or pass paths on this Mac.")
    inline_bytes = {ref.id: decode_inline(ref) for _, ref in refs if ref.inline}
    for _, ref in refs:
        if ref.inline and sniff(inline_bytes[ref.id][:32]) != kind:
            raise FileInputError(f"{display(ref)} is not {'an image' if kind == 'image' else 'a video'} Frames can read.")

    # Out-of-band files: the upload request comes before any job or task exists.
    pending = [ref for _, ref in refs if not ref.inline]
    arrived: dict[str, Path] = {}
    if pending and state is None:
        return _ask_for_uploads(tool, arguments, ctx, pending)
    if state is not None:
        arrived, missing = ctx.transfers.arrived(state)
        if missing:
            ref = next((ref for ref in pending if ref.id == missing[0]), None)
            label = display(ref) if ref else f"File {missing[0]!r}"
            return tool_error(f"{label} has not finished uploading, so the tool did not run. "
                              "Retry after every upload has succeeded.")
        ctx.transfers.consume(state)

    job = jobs.create()
    jobs.write_client(job, download=_wants_downloads(ctx))
    inputs: list[tuple[int, str]] = list(paths)
    taken = {Path(path).stem.lower() for _, path in paths}
    try:
        for index, ref in refs:
            target = jobs.stage_path(job, index, safe_name(ref, kind, taken))
            if ref.id in arrived:
                os.replace(arrived[ref.id], target)
            else:
                write_exclusive(target, inline_bytes[ref.id])
            check_bytes(target, ref, kind)
            inputs.append((index, str(target)))
    except FileInputError:
        jobs.mark(job.id, status="cancelled", statusMessage="Rejected an input.")
        for path in arrived.values():  # uploads not yet moved into the job
            path.unlink(missing_ok=True)
        raise
    inputs.sort()
    ordered = [path for _, path in inputs]

    command, options = _command_and_options(tool, arguments)
    destination = _destination(arguments, has_paths=bool(paths))
    if command == "recent":
        ordered = [_absolute(folder, "Folder") for folder in arguments.get("folders", [])]
    jobs.write_spec(job, command, inputs=ordered, options=options, destination=destination,
                    previews=command in ("frame", "video"))
    jobs.start(job)

    if ctx.protocol.tasks and _as_task(tool, ordered):
        return create_task_result(job.id)

    def report(status: dict[str, Any]) -> None:
        if ctx.progress:
            progress = status.get("progress") or {}
            ctx.progress(float(progress.get("current") or 0.0), str(status.get("statusMessage") or "Working"))

    status = jobs.wait(job, cancelled=ctx.cancelled, on_progress=report)
    return finished_result(job.id, status, ctx)


def _wants_downloads(ctx: CallContext) -> bool:
    """Whether this tools/call may get download targets: decided by the call, not by a later poll."""
    files = ctx.protocol.files
    return bool(ctx.profile.download and ctx.transfers is not None and isinstance(files, dict) and "download" in files)


def _check_unique_ids(refs: list[FileRef]) -> None:
    seen = set()
    for ref in refs:
        if ref.id in seen:
            raise FileInputError(f"Two files share the id {ref.id!r}; each file needs its own id.")
        seen.add(ref.id)


def _ask_for_uploads(tool: Tool, arguments: dict[str, Any], ctx: CallContext, pending: list[FileRef]) -> dict[str, Any]:
    declared = ctx.protocol.files
    if ctx.profile.upload and ctx.transfers is not None:
        if declared is None or "upload" not in declared:
            raise JsonRpcError(
                MISSING_CLIENT_CAPABILITY, "Missing required client capability",
                data={"requiredCapabilities": {"extensions": {FILES_EXTENSION: {"upload": {}}}}},
            )
        kind = tool.kind or "image"
        return ctx.transfers.upload_request(tool.name, arguments, ctx.principal,
                                           [(ref, media_type_for(ref, kind)) for ref in pending])
    return tool_error(
        f"{display(pending[0])} has no data. Over this connection Frames takes files inline, up to "
        f"{ctx.profile.max_inline_bytes} bytes in one call, or as a path on this Mac.")


def _as_task(tool: Tool, inputs: list[str]) -> bool:
    if tool.command == "video":
        return True
    return tool.command == "frame" and len(inputs) > IMAGE_TASK_THRESHOLD


def _command_and_options(tool: Tool, arguments: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """The engine command and the options the runner turns into flags."""
    if tool.command == "list":
        if arguments.get("device"):
            return "list-colors", {"device_name": arguments["device"]}
        return "list", {}
    if tool.command == "recent":
        kind = arguments.get("kind", "all")
        return "recent", {"limit": arguments.get("limit", 10), "images": kind == "images", "videos": kind == "videos"}
    skip = {tool.input_key, "output_folder", "subfolder"}
    return tool.command, {key: value for key, value in arguments.items() if key not in skip}


def _destination(arguments: dict[str, Any], *, has_paths: bool) -> dict[str, Any]:
    folder = arguments.get("output_folder")
    if folder:
        return {"mode": "folder", "folder": _absolute(folder, "output_folder")}
    if not has_paths:
        return {"mode": "job"}
    destination: dict[str, Any] = {"mode": "beside"}
    if arguments.get("subfolder"):
        destination["subfolder"] = arguments["subfolder"]
    return destination


# ── Results ─────────────────────────────────────────────────────────────────


def tool_error(message: str, *, code: str | None = None) -> dict[str, Any]:
    payload = {"ok": False, "error": message}
    if code:
        payload["code"] = code
    return {"content": [{"type": "text", "text": message}], "structuredContent": payload, "isError": True}


def create_task_result(job_id: str) -> dict[str, Any]:
    status = jobs.read_status(job_id) or {}
    return {
        "resultType": "task",
        **task_fields(job_id, status),
    }


def task_fields(job_id: str, status: dict[str, Any]) -> dict[str, Any]:
    fields = {
        "taskId": job_id,
        "status": status.get("status", "working"),
        "createdAt": status.get("createdAt") or jobs.now(),
        "lastUpdatedAt": status.get("lastUpdatedAt") or status.get("createdAt") or jobs.now(),
        "ttlMs": jobs.JOB_TTL_MS,
        "pollIntervalMs": 1000,
    }
    if status.get("statusMessage"):
        fields["statusMessage"] = status["statusMessage"]
    return fields


def finished_result(job_id: str, status: dict[str, Any], ctx: CallContext | None) -> dict[str, Any]:
    """The CallToolResult for a job that reached a terminal status."""
    state = status.get("status")
    if state == "failed":
        error = status.get("error") or {}
        raise JsonRpcError(int(error.get("code") or INTERNAL_ERROR), str(error.get("message") or "The job failed."))
    if state == "cancelled":
        return tool_error("The job was cancelled before it finished. Files it already saved stay where they are.")
    record = jobs.read_result(job_id)
    if record is None:
        raise JsonRpcError(INTERNAL_ERROR, "The job finished without a result.")
    if not record.get("ok"):
        return tool_error(_failure_text(record))
    return _success(job_id, record, ctx)


def _failure_text(record: dict[str, Any]) -> str:
    result = record.get("result")
    if isinstance(result, dict) and result.get("error"):
        text = str(result["error"])
        if result.get("setup_required"):
            text += " Run `frames setup` on the Mac to download the Apple Frames asset pack."
        return text
    lines = [line.strip() for line in str(record.get("stderr") or "").splitlines() if line.strip()]
    errors = [line.removeprefix("Error:").strip() for line in lines if line.startswith("Error")]
    return " ".join(errors or lines[-3:]) or f"frames exited with status {record.get('exitCode')}."


def _success(job_id: str, record: dict[str, Any], ctx: CallContext | None) -> dict[str, Any]:
    outputs = []
    content: list[dict[str, Any]] = []
    downloads = []
    want_downloads = ctx is not None and ctx.transfers is not None and ctx.profile.download and \
        jobs.read_client(job_id).get("download") is True
    for index, output in enumerate(record.get("outputs") or []):
        uri = OUTPUT_URI.format(jobId=job_id, index=index)
        outputs.append({key: output.get(key) for key in ("path", "name", "kind", "mimeType", "size", "sha256", "source")}
                       | {"uri": uri})
        preview = output.get("preview")
        if preview and index < MAX_PREVIEWS:
            data = _read_preview(job_id, preview)
            if data:
                content.append({"type": "image", "data": base64.b64encode(data).decode("ascii"), "mimeType": "image/png"})
        content.append({"type": "resource_link", "uri": uri, "name": output.get("name") or f"output {index}",
                        "mimeType": output.get("mimeType"), "size": output.get("size"),
                        "description": f"Framed {output.get('kind', 'file')}, saved at {output.get('path')}"})
        if want_downloads:
            job_path = _job_file(job_id, output.get("jobPath"))
            if job_path is not None:
                downloads.append(ctx.transfers.download_target(
                    job_path, name=str(output.get("name")), mime_type=str(output.get("mimeType")),
                    size=int(output.get("size") or 0), sha256_hex=str(output.get("sha256")), principal=ctx.principal))
    structured = {"ok": True, "jobId": job_id, "command": record.get("command"), "result": record.get("result"),
                  "durationSeconds": record.get("durationSeconds")}
    if outputs:
        structured["outputs"] = outputs
    summary = _summary_text(record, outputs)
    result: dict[str, Any] = {
        "content": [{"type": "text", "text": summary}, *content],
        "structuredContent": structured,
        "isError": False,
    }
    if downloads:
        result["_meta"] = {FILES_EXTENSION: {"downloads": downloads}}
    return result


def _summary_text(record: dict[str, Any], outputs: list[dict[str, Any]]) -> str:
    if outputs:
        lines = [f"Saved {len(outputs)} framed file{'s' if len(outputs) != 1 else ''}:"]
        lines += [f"- {output['path']}" for output in outputs]
        lines.append("")
        lines.append(json.dumps(record.get("result"), ensure_ascii=False))
        return "\n".join(lines)
    return json.dumps(record.get("result"), ensure_ascii=False)


def _job_file(job_id: str, value: Any) -> Path | None:
    """A path inside this job's folder, or None. The server reads nothing else."""
    folder = jobs.folder_for(job_id)
    if folder is None or not isinstance(value, str):
        return None
    path = Path(value)
    try:
        resolved = path.resolve(strict=True)
    except OSError:
        return None
    return resolved if folder.resolve() in resolved.parents and resolved.is_file() else None


def _read_preview(job_id: str, value: Any) -> bytes | None:
    path = _job_file(job_id, value)
    try:
        return path.read_bytes() if path else None
    except OSError:
        return None


def output_file(job_id: str, index: int) -> tuple[Path, dict[str, Any]] | None:
    """The job's own copy of output `index`, for resources/read."""
    record = jobs.read_result(job_id)
    if record is None:
        return None
    outputs = record.get("outputs") or []
    if not 0 <= index < len(outputs):
        return None
    path = _job_file(job_id, outputs[index].get("jobPath"))
    return (path, outputs[index]) if path else None


# ── Doctor ──────────────────────────────────────────────────────────────────


def _doctor(ctx: CallContext) -> dict[str, Any]:
    from .doctor import report

    payload = report(run_engine=True)
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    return {"content": [{"type": "text", "text": text}], "structuredContent": payload, "isError": False}


TASK_REQUIRED = {"requiredCapabilities": {"extensions": {TASKS_EXTENSION: {}}}}
