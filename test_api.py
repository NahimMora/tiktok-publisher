import contextlib
import hashlib
import hmac
import json
import socket
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

import uvicorn

import server
from engine import TikTokError


class TestEngine:
    async def login(self, update):
        update("verification")
        return "cuenta_prueba", None

    async def publish(self, path, caption, privacy, handle, update):
        assert path.exists() and caption == "Descripción 🎬 #salta" and privacy == "private"
        assert handle == "cuenta_prueba"
        for stage in ("validating", "uploading", "processing", "verifying"):
            update(stage)
        raise TikTokError("Confirmación pendiente en esta prueba local.", "pending")


class ApiTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        original = server.DATA, server.STAGING, server.engine, server.approve_on_desktop
        self.addCleanup(self.restore, original)
        server.DATA = Path(self.temp.name)
        server.STAGING = server.DATA / "staging"
        server.engine = TestEngine()
        server.approve_on_desktop = lambda: True
        self.listen = socket.socket()
        self.addCleanup(self.listen.close)
        self.listen.bind(("127.0.0.1", 0))
        self.port = self.listen.getsockname()[1]
        config = uvicorn.Config(server.app, log_level="error", access_log=False)
        self.uvicorn = uvicorn.Server(config)
        worker = threading.Thread(target=self.uvicorn.run, kwargs={"sockets": [self.listen]}, daemon=True)
        worker.start()
        self.addCleanup(self.stop, worker)
        for _ in range(300):
            if self.uvicorn.started:
                break
            time.sleep(0.01)
        self.assertTrue(self.uvicorn.started)
        self.key = (server.DATA / "api-key").read_text()

    def stop(self, worker):
        self.uvicorn.should_exit = True
        worker.join(5)
        self.assertFalse(worker.is_alive())

    @staticmethod
    def restore(original):
        server.DATA, server.STAGING, server.engine, server.approve_on_desktop = original
        server.session.update(state="unlinked", username=None, message=None, avatar=None)

    def request(self, path, *, data=None, headers=None, expected=200):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}" + path, data=data)
        req.add_header("Host", "127.0.0.1:8787")
        for name, value in (headers or {}).items():
            req.add_header(name, value)
        try:
            response = urllib.request.urlopen(req, timeout=8)
        except urllib.error.HTTPError as error:
            response = error
        with contextlib.closing(response):
            body = response.read()
            self.assertEqual(response.status, expected, body.decode(errors="replace"))
            if response.headers.get_content_type() == "application/json":
                body = json.loads(body)
            return body, response.headers

    def test_pair_login_publish_replay_and_cleanup(self):
        self.request("/health")
        self.request("/api/history", expected=401)
        host = {"Origin": server.LOCAL, "Sec-Fetch-Site": "same-origin", "X-Publisher-Bridge": "1"}
        self.request("/bridge")
        self.request("/bridge/approve", data=b"", headers={**host, "Origin": "https://otro.example"}, expected=403)
        claimed, _ = self.request("/bridge/approve", data=b"", headers=host)
        expected = hmac.new(self.key.encode(), server.ORIGIN.encode(), hashlib.sha256).hexdigest()
        self.assertEqual(expected, claimed["key"])
        good = {**host, "Authorization": "Bearer " + claimed["key"]}
        bad = {**good, "Origin": "https://otro.example"}
        self.request("/api/history", headers=bad, expected=401)
        self.request("/api/session/login", data=b"", headers=good, expected=202)
        for _ in range(40):
            state, _ = self.request("/api/status", headers=good)
            if not state["busy"]:
                break
            time.sleep(0.02)
        self.assertEqual(state["session"]["username"], "cuenta_prueba")
        self.assertNotIn("api-key", json.dumps(state))

        def box(kind, value):
            return (len(value) + 8).to_bytes(4, "big") + kind + value

        video = box(b"ftyp", b"isom0000") + box(b"moov", b"fixture") + box(b"mdat", b"fixture")
        boundary = b"publisher-test-boundary"

        def body_for(contents):
            form = (
                ('caption', 'Descripción 🎬 #salta'.encode(), ''),
                ('privacy', b'private', ''),
                ('video', contents, '; filename="clip.mp4"'),
            )
            return b"".join(
                b"--" + boundary + b"\r\n" + f'Content-Disposition: form-data; name="{field}"{extra}\r\n\r\n'.encode()
                + value + b"\r\n" for field, value, extra in form
            ) + b"--" + boundary + b"--\r\n"

        posting = {**good, "Content-Type": "multipart/form-data; boundary=" + boundary.decode()}
        self.request("/api/publish", data=body_for(b"bad"), headers=posting, expected=422)
        idem = {**posting, "Idempotency-Key": "local-test"}
        first, _ = self.request("/api/publish", data=body_for(video), headers=idem, expected=202)
        replay, _ = self.request("/api/publish", data=body_for(video), headers=idem, expected=202)
        self.assertEqual(first, replay)
        for _ in range(40):
            result, _ = self.request("/api/jobs/" + first["id"], headers=good)
            if result["status"] == "pending":
                break
            time.sleep(0.02)
        self.assertEqual(result["status"], "pending")
        self.assertIsNone(result["url"])
        duplicate, _ = self.request("/api/publish", data=body_for(video), headers=posting, expected=202)
        self.assertEqual(first, duplicate)
        history, _ = self.request("/api/history", headers=good)
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["caption"], "Descripción 🎬 #salta")
        self.assertFalse(list(server.STAGING.iterdir()))
        self.request("/api/session/logout", data=b"", headers=good)
        state, _ = self.request("/api/status", headers=good)
        self.assertEqual(state["session"]["state"], "unlinked")


if __name__ == "__main__":
    unittest.main()
