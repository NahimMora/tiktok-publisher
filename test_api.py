import contextlib
import json
import os
import socket
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

os.environ["TP_NO_WORKER"] = "1"

import uvicorn  # noqa: E402

import server  # noqa: E402
from engine import TikTokError  # noqa: E402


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


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class ServerCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        original = server.DATA, server.STAGING, server.engine
        self.addCleanup(self.restore, original)
        server.DATA = Path(self.temp.name)
        server.STAGING = server.DATA / "staging"
        server.engine = TestEngine()
        self.listen = socket.socket()
        self.addCleanup(self.listen.close)
        self.listen.bind(("127.0.0.1", 0))
        self.port = self.listen.getsockname()[1]
        config = uvicorn.Config(server.app, log_level="error", access_log=False)
        self.uvicorn = uvicorn.Server(config)
        worker = threading.Thread(target=self.uvicorn.run, kwargs={"sockets": [self.listen]}, daemon=True)
        worker.start()
        self.addCleanup(self.stop, worker)
        for _ in range(1500):
            if self.uvicorn.started:
                break
            time.sleep(0.01)
        self.assertTrue(self.uvicorn.started)
        self.key = (server.DATA / "api-key").read_text()
        self.script = {"Authorization": "Bearer " + self.key}

    def stop(self, worker):
        self.uvicorn.should_exit = True
        worker.join(5)
        self.assertFalse(worker.is_alive())

    @staticmethod
    def restore(original):
        server.DATA, server.STAGING, server.engine = original
        server.session.update(state="unlinked", username=None, message=None, avatar=None)

    def request(self, path, *, data=None, headers=None, expected=200, method=None):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}" + path, data=data, method=method)
        req.add_header("Host", f"127.0.0.1:{server.PORT}")
        for name, value in (headers or {}).items():
            req.add_header(name, value)
        opener = urllib.request.build_opener(NoRedirect)
        try:
            response = opener.open(req, timeout=8)
        except urllib.error.HTTPError as error:
            response = error
        with contextlib.closing(response):
            body = response.read()
            self.assertEqual(response.status, expected, body.decode(errors="replace"))
            if response.headers.get_content_type() == "application/json":
                body = json.loads(body)
            return body, response.headers

    def post(self, path, payload=None, headers=None, expected=200):
        merged = {**(headers or {}), "Content-Type": "application/json"}
        return self.request(path, data=json.dumps(payload or {}).encode(), headers=merged, expected=expected)

    def window(self):
        """Simula el launcher: pide un ticket y abre la ventana con él."""
        ticket, _ = self.request("/api/local/ticket", data=b"", headers=self.script)
        _, headers = self.request("/enter?t=" + ticket["ticket"], expected=303)
        cookie = headers["set-cookie"].split(";", 1)[0]
        self.assertIn("HttpOnly", headers["set-cookie"])
        self.assertIn("SameSite=strict", headers["set-cookie"])
        return {"Cookie": cookie, "Sec-Fetch-Site": "same-origin", "Origin": server.LOCAL}


class ApiTest(ServerCase):
    def test_window_auth_rejects_other_sites(self):
        self.request("/health")
        self.request("/api/overview", expected=401)
        page, _ = self.request("/")
        self.assertIn(b"tiktokpublisher://open", page)  # sin cookie: pantalla para abrir desde el ícono
        self.request("/enter?t=inventado", expected=303)
        # Un sitio web no puede pedir un ticket aunque conozca la ruta.
        self.request("/api/local/ticket", data=b"", headers={**self.script, "Origin": "https://malo.example"}, expected=403)
        ticket, _ = self.request("/api/local/ticket", data=b"", headers=self.script)
        self.request("/enter?t=" + ticket["ticket"], expected=303)
        self.request("/enter?t=" + ticket["ticket"], expected=303)  # el ticket es de un solo uso
        ui = self.window()
        page, headers = self.request("/", headers=ui)
        self.assertIn(b"/ui/app.js", page)
        self.assertIn("frame-ancestors 'none'", headers["content-security-policy"])
        self.request("/api/overview", headers=ui)
        self.request("/api/overview", headers={**ui, "Origin": "https://malo.example"}, expected=401)
        self.request("/api/overview", headers={**ui, "Sec-Fetch-Site": "cross-site"}, expected=401)
        self.request("/api/overview", headers={"Host": "evil.example:8787"}, expected=400)
        self.request("/api/local/stop", data=b"", headers=ui, expected=403)

    def test_login_publish_replay_and_cleanup(self):
        good = self.script
        self.request("/api/session/login", data=b"", headers=good, expected=202)
        for _ in range(40):
            state, _ = self.request("/api/status", headers=good)
            if not state["busy"]:
                break
            time.sleep(0.02)
        self.assertEqual(state["session"]["username"], "cuenta_prueba")
        self.assertNotIn(self.key, json.dumps(state))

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
