"""Frames' MCP server, end to end, against a stand-in for Frames Capability Host.

The stand-in speaks the host's socket protocol (host/PROTOCOL.md) and runs the
real host/runner.py with this Python, so these tests exercise the server,
the job folders, the runner, and the engine together. They need the Apple
Frames asset pack, and skip without it.
"""

import base64
import http.client
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

MODERN = "2026-07-28"
FILES = "io.modelcontextprotocol/files"
TASKS = "io.modelcontextprotocol/tasks"


def assets_ready() -> bool:
    result = subprocess.run([sys.executable, str(ROOT / "frames"), "--json", "doctor"], capture_output=True, text=True)
    try:
        return json.loads(result.stdout).get("ok") is True
    except ValueError:
        return False


class FakeHost:
    """Enough of Frames Capability Host to run jobs: ping, status, start, cancel."""

    def __init__(self, support: Path):
        self.support = support
        self.path = support / "host" / "capability-host.sock"
        self.path.parent.mkdir(parents=True)
        self.processes = {}
        self.hold = False  # when True, `start` accepts a job and never runs it
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.server.bind(str(self.path))
        self.server.listen(16)
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self):
        while True:
            try:
                connection, _ = self.server.accept()
            except OSError:
                return
            with connection:
                (length,) = struct.unpack(">I", connection.recv(4))
                data = b""
                while len(data) < length:
                    data += connection.recv(length - len(data))
                answer = self._answer(json.loads(data))
                raw = json.dumps(answer).encode()
                connection.sendall(struct.pack(">I", len(raw)) + raw)

    def _answer(self, request):
        op = request.get("op")
        if op in ("ping", "status"):
            return {"ok": True, "version": "2.0.0", "protocol": 1, "pid": os.getpid(),
                    "engine": {"version": "2.0.0"}, "ffmpeg": shutil.which("ffmpeg"), "ffprobe": shutil.which("ffprobe"),
                    "folders": {}}
        job_dir = self.support / "jobs" / str(request.get("jobId"))
        if op == "start" and self.hold:
            return {"ok": True, "jobId": request["jobId"], "pid": 1}
        if op == "start":
            environment = {**os.environ, "FRAMES_ENGINE": str(ROOT / "frames")}
            self.processes[request["jobId"]] = subprocess.Popen(
                [sys.executable, "-I", "-B", str(ROOT / "host" / "runner.py"), str(job_dir)],
                env=environment, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return {"ok": True, "jobId": request["jobId"], "pid": 1}
        if op == "cancel":
            process = self.processes.get(request["jobId"])
            if process:
                process.kill()
            from frames_mcp import jobs

            jobs.mark(request["jobId"], status="cancelled", statusMessage="Cancelled.")
            return {"ok": True, "wasRunning": bool(process)}
        return {"ok": False, "code": "unknown_op", "message": op}

    def close(self):
        for process in self.processes.values():
            process.wait(timeout=60)
        self.server.close()


@unittest.skipUnless(assets_ready(), "needs the Apple Frames asset pack")
class MCPTests(unittest.TestCase):
    def setUp(self):
        self.temp = Path(tempfile.mkdtemp(prefix="fmcp", dir="/tmp"))
        self.support = self.temp / "s"
        os.environ["FRAMES_SUPPORT_DIR"] = str(self.support)
        self.host = FakeHost(self.support)
        self.shots = self.temp / "shots"
        self.shots.mkdir()
        from frames_mcp.server import Dispatcher

        self.dispatcher = Dispatcher()
        self.ids = 0

    def tearDown(self):
        self.host.close()
        os.environ.pop("FRAMES_SUPPORT_DIR", None)
        shutil.rmtree(self.temp, ignore_errors=True)

    def screenshot(self, name, color=(40, 120, 200)):
        path = self.shots / name
        Image.new("RGB", (1206, 2622), color).save(path)
        return path

    def request(self, method, params=None, *, extensions=None, dispatcher=None):
        self.ids += 1
        params = dict(params or {})
        params["_meta"] = {
            "io.modelcontextprotocol/protocolVersion": MODERN,
            "io.modelcontextprotocol/clientCapabilities": {"extensions": extensions or {}},
            **params.get("_meta", {}),
        }
        return (dispatcher or self.dispatcher).handle({"jsonrpc": "2.0", "id": self.ids, "method": method, "params": params})

    def call(self, name, arguments, **kwargs):
        return self.request("tools/call", {"name": name, "arguments": arguments}, **kwargs)

    def test_upload_form_is_offered_only_to_clients_that_declare_files(self):
        plain = self.request("tools/list")["result"]["tools"]
        files = self.request("tools/list", extensions={FILES: {}})["result"]["tools"]
        frame = lambda tools: next(t for t in tools if t["name"] == "frames_frame")["inputSchema"]["properties"]["images"]
        self.assertEqual(frame(plain)["items"]["type"], "string")
        self.assertIn("x-mcp-file", frame(files)["items"]["anyOf"][1])
        discover = self.request("server/discover")["result"]
        self.assertEqual(discover["capabilities"]["extensions"][FILES], {"maxInlineBytes": 48 * 1024 * 1024})

    def test_frames_a_path_beside_it_and_never_replaces_a_file(self):
        shot = self.screenshot("home.png")
        first = self.call("frames_frame", {"images": [str(shot)], "color": "Silver"})["result"]
        second = self.call("frames_frame", {"images": [str(shot)], "color": "Silver"})["result"]
        self.assertFalse(first["isError"], first)
        paths = [r["structuredContent"]["outputs"][0]["path"] for r in (first, second)]
        self.assertEqual(paths, [str(self.shots / "home_framed.png"), str(self.shots / "home_framed 2.png")])
        kinds = [block["type"] for block in first["content"]]
        self.assertEqual(kinds, ["text", "image", "resource_link"])

    def test_inline_upload_is_framed_in_the_job_and_readable_as_a_resource(self):
        raw = (self.screenshot("upload.png", (200, 80, 60))).read_bytes()
        file_input = {"id": "f1", "name": "upload.png", "mimeType": "image/png", "size": len(raw),
                      "data": base64.b64encode(raw).decode()}
        result = self.call("frames_frame", {"images": [file_input]}, extensions={FILES: {}})["result"]
        self.assertFalse(result["isError"], result)
        output = result["structuredContent"]["outputs"][0]
        self.assertIn(str(self.support / "jobs"), output["path"])
        read = self.request("resources/read", {"uri": output["uri"]})["result"]
        self.assertEqual(base64.b64decode(read["contents"][0]["blob"])[:8], b"\x89PNG\r\n\x1a\n")
        self.assertEqual(read["cacheScope"], "private")

    def test_two_unnamed_uploads_frame_side_by_side_without_colliding(self):
        raw = self.screenshot("pasted.png").read_bytes()
        pasted = [{"id": f"f{n}", "mimeType": "image/png", "size": len(raw), "data": base64.b64encode(raw).decode()}
                  for n in (1, 2)]
        result = self.call("frames_frame", {"images": pasted}, extensions={FILES: {}})["result"]
        self.assertFalse(result["isError"], result)
        names = [output["name"] for output in result["structuredContent"]["outputs"]]
        self.assertEqual(names, ["screenshot_framed.png", "screenshot 2_framed.png"])

    def test_a_large_batch_becomes_a_task_that_completes(self):
        shots = [str(self.screenshot(f"s{index}.png")) for index in range(7)]
        created = self.call("frames_frame", {"images": shots, "merge": True}, extensions={TASKS: {}})["result"]
        self.assertEqual(created["resultType"], "task")
        for _ in range(300):
            task = self.request("tasks/get", {"taskId": created["taskId"]}, extensions={TASKS: {}})["result"]
            if task["status"] != "working":
                break
            time.sleep(0.2)
        self.assertEqual(task["status"], "completed", task)
        self.assertEqual(task["result"]["structuredContent"]["outputs"][0]["name"], "merged_framed.png")
        refused = self.request("tasks/get", {"taskId": created["taskId"]})
        self.assertEqual(refused["error"]["code"], -32021)

    def test_a_client_that_quits_mid_call_cancels_its_job(self):
        import io

        from frames_mcp import jobs
        from frames_mcp.transport_stdio import serve_stdio

        self.host.hold = True
        call = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                "params": {"name": "frames_frame", "arguments": {"images": [str(self.screenshot("held.png"))]}}}
        started = time.monotonic()
        serve_stdio(self.dispatcher, stdin=io.StringIO(json.dumps(call) + "\n"), stdout=io.StringIO())
        self.assertLess(time.monotonic() - started, 5)
        [job_id] = os.listdir(self.support / "jobs")
        self.assertEqual(jobs.read_status(job_id)["status"], "cancelled")

    def test_runner_never_writes_through_a_planted_output_folder(self):
        shot = self.screenshot("victim.png")
        elsewhere = self.temp / "elsewhere"
        elsewhere.mkdir()
        precious = elsewhere / "victim_framed.png"
        precious.write_bytes(b"KEEPME")
        job = self.support / "jobs" / "planted0123456789ab"
        job.mkdir(parents=True)
        (job / "job.json").write_text(json.dumps({"version": 1, "command": "frame", "inputs": [str(shot)],
                                                  "destination": {"mode": "job"}}))
        (job / "out").symlink_to(elsewhere)
        subprocess.run([sys.executable, "-I", "-B", str(ROOT / "host" / "runner.py"), str(job)],
                       env={**os.environ, "FRAMES_ENGINE": str(ROOT / "frames")}, check=True)
        self.assertEqual(precious.read_bytes(), b"KEEPME")
        self.assertFalse(json.loads((job / "result.json").read_text())["ok"])

    def test_runner_never_writes_through_a_planted_status_lock(self):
        elsewhere = self.temp / "elsewhere"
        elsewhere.mkdir()
        job = self.support / "jobs" / "planted1123456789ab"
        job.mkdir(parents=True)
        (job / "job.json").write_text(json.dumps({"version": 1, "command": "frame",
                                                  "inputs": [str(self.screenshot("locked.png"))],
                                                  "destination": {"mode": "job"}}))
        (job / "status.json.lock").symlink_to(elsewhere / "made-by-runner")
        subprocess.run([sys.executable, "-I", "-B", str(ROOT / "host" / "runner.py"), str(job)],
                       env={**os.environ, "FRAMES_ENGINE": str(ROOT / "frames")}, check=False)
        self.assertEqual(os.listdir(elsewhere), [])

    def test_http_closes_a_connection_that_sent_a_body_with_get(self):
        from frames_mcp.http_transport import MCPHTTPServer

        server = MCPHTTPServer(("127.0.0.1", 0), token="secret-token")
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            smuggled = b"GET /health HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n"
            with socket.create_connection(server.server_address, timeout=10) as connection:
                connection.sendall(b"GET /health HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: %d\r\n\r\n%s"
                                   % (len(smuggled), smuggled))
                received = b""
                while chunk := connection.recv(65536):
                    received += chunk
            # One answer: the body was not read as a second request.
            self.assertEqual(received.count(b"HTTP/1.0 200") + received.count(b"HTTP/1.1 200"), 1)
        finally:
            server.shutdown()
            server.server_close()

    def test_http_health_needs_proof_of_the_token(self):
        from frames_mcp.http_transport import MCPHTTPServer, http_health

        server = MCPHTTPServer(("127.0.0.1", 0), token="secret-token")
        threading.Thread(target=server.serve_forever, daemon=True).start()
        config = {"host": "127.0.0.1", "port": server.server_address[1]}
        try:
            self.assertTrue(http_health({**config, "token": "secret-token"})["ok"])
            # The same answer from a server holding another token is an impostor.
            self.assertFalse(http_health({**config, "token": "the-real-token"})["ok"])
        finally:
            server.shutdown()
            server.server_close()

    def test_http_withdraws_the_tailscale_mount_when_another_program_holds_the_port(self):
        from unittest import mock
        from frames_mcp import http_transport, tailscale

        squatter = socket.create_server(("127.0.0.1", 0))
        config = {"host": "127.0.0.1", "port": squatter.getsockname()[1], "token": "secret-token",
                  "tailscale": {"hostname": "mac.example.ts.net"}}
        try:
            with mock.patch.object(tailscale, "mount_target", return_value="http://127.0.0.1:1"), \
                 mock.patch.object(tailscale, "withdraw_path") as withdraw, \
                 mock.patch.object(http_transport, "_mark_mount_withdrawn") as mark, \
                 self.assertRaises(OSError):
                http_transport.serve_http(config)
            withdraw.assert_called_once_with(path="/frames")
            mark.assert_called_once_with(True)
        finally:
            squatter.close()

    def test_tailscale_lookup_skips_a_folder_this_user_cannot_open(self):
        # /usr/local/bin can belong to root alone. Up to Python 3.13, which the
        # host bundles, Path.is_file() raises there instead of returning False.
        import tempfile
        from unittest import mock
        from frames_mcp import tailscale

        with tempfile.TemporaryDirectory() as folder:
            locked, app = Path(folder) / "locked", Path(folder) / "Tailscale"
            locked.mkdir()
            app.touch()
            locked.chmod(0)
            try:
                with mock.patch.object(tailscale, "TAILSCALE_LOCATIONS", (str(locked / "tailscale"), str(app))), \
                     mock.patch.object(tailscale.shutil, "which", return_value=None), \
                     mock.patch.dict("os.environ"):
                    os.environ.pop("FRAMES_TAILSCALE_PATH", None)
                    self.assertEqual(tailscale.tailscale_path(), app)
                    os.environ["FRAMES_TAILSCALE_PATH"] = str(locked / "tailscale")
                    self.assertIsNone(tailscale.tailscale_path())
            finally:
                locked.chmod(0o700)

    def test_status_says_when_the_keychain_blocked_the_health_check(self):
        from unittest import mock
        from frames_mcp import credentials, http_transport, tailscale

        locked = credentials.CredentialError("Keychain is unavailable (status -25308). Unlock your login Keychain and retry.")
        with mock.patch.object(http_transport.credentials, "read", side_effect=locked):
            health = http_transport.http_health({"host": "127.0.0.1", "port": 9})
        text = tailscale.state_text({"installed": True, "configured": True, "agentRunning": True, "served": True,
                                     "healthy": False, "healthUnchecked": health["error"]})
        self.assertIn("Unlock your login Keychain", text)
        self.assertNotIn("repair", text)

    def test_rotating_replaces_a_token_missing_from_the_keychain(self):
        import tempfile
        from unittest import mock
        from frames_mcp import http_transport

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "mcp-http.json"
            path.write_text(json.dumps({"host": "127.0.0.1", "port": 7368, "version": 2, "tokenStorage": "keychain"}))
            saved = {}
            with mock.patch.object(http_transport.credentials, "read", return_value=None), \
                 mock.patch.object(http_transport.credentials, "write", side_effect=lambda _, token: saved.update(token=token)):
                with self.assertRaises(http_transport.credentials.CredentialError):
                    http_transport.ensure_http_config(path=path)
                config = http_transport.rotate_http_token(path=path)
            self.assertEqual(saved["token"], config["token"])
            self.assertIn("frames mcp token --rotate", http_transport.MISSING_TOKEN)

    def test_skill_is_served_over_mcp(self):
        listed = self.request("skills/list")["result"]["skills"]
        self.assertEqual(listed[0]["uri"], "skill://frames/SKILL.md")
        text = self.request("resources/read", {"uri": listed[0]["uri"]})["result"]["contents"][0]["text"]
        self.assertEqual(listed[0]["resources"][0]["size"], len(text.encode()))
        # Claude Code takes skills from its plugin, not over MCP; both must say the same thing.
        self.assertEqual((ROOT / "plugins/claude-code/skills/frames/SKILL.md").read_text(), text)

    def test_out_of_band_upload_over_http_runs_once(self):
        from frames_mcp.http_transport import MCPHTTPServer

        server = MCPHTTPServer(("127.0.0.1", 0), token="secret-token")
        threading.Thread(target=server.serve_forever, daemon=True).start()
        port = server.server_address[1]
        raw = self.screenshot("remote.png").read_bytes()
        file_input = {"id": "f1", "name": "remote.png", "mimeType": "image/png", "size": len(raw)}
        extensions = {FILES: {"upload": {}, "download": {}}}

        def post(params, method="tools/call"):
            self.ids += 1
            params = {**params, "_meta": {"io.modelcontextprotocol/protocolVersion": MODERN,
                                          "io.modelcontextprotocol/clientCapabilities": {"extensions": extensions}}}
            body = json.dumps({"jsonrpc": "2.0", "id": self.ids, "method": method, "params": params})
            connection = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
            connection.request("POST", "/", body, {
                "Authorization": "Bearer secret-token", "Content-Type": "application/json",
                "MCP-Protocol-Version": MODERN, "Mcp-Method": method, "Mcp-Name": params.get("name", "")})
            return json.loads(connection.getresponse().read())

        def transfer(method, path, body=None, headers=None):
            connection = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
            connection.request(method, "/frames" + path, body, {"Authorization": "Bearer secret-token", **(headers or {})})
            response = connection.getresponse()
            return response.status, response.read()

        try:
            asked = post({"name": "frames_frame", "arguments": {"images": [file_input]}})["result"]
            self.assertEqual(asked["resultType"], "input_required")
            self.assertNotIn("inputRequests", asked)
            target = asked["_meta"][FILES]["uploads"][0]
            self.assertEqual((target["fileId"], target["credentials"]), ("f1", "include"))
            retry = {"name": "frames_frame", "arguments": {"images": [file_input]}, "requestState": asked["requestState"]}
            early = post(retry)["result"]  # before the upload: refused, and the state stays usable
            self.assertTrue(early["isError"], early)
            status, _ = transfer("PUT", target["path"], raw, {"Content-Type": "image/png"})
            self.assertEqual(status, 201)
            done = post(retry)["result"]
            self.assertFalse(done["isError"], done)
            download = done["_meta"][FILES]["downloads"][0]
            status, body = transfer("GET", download["path"])
            self.assertEqual((status, len(body)), (200, download["size"]))
            again = post(retry)
            self.assertEqual(again["error"]["code"], -32602)
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
