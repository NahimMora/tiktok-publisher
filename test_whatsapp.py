import asyncio
import json
import time
import unittest
from contextlib import asynccontextmanager
from types import SimpleNamespace

import server
import test_api
import whatsapp_api
from engine import TikTokError

GROUP = "123456789@g.us"


class FakeStudio:
    """Decide el resultado según la descripción: ok, pendiente, duplicado o error."""

    def __init__(self):
        self.launches = 0
        self.seen = []

    @asynccontextmanager
    async def browser(self):
        self.launches += 1
        page = object()
        yield SimpleNamespace(pages=[page]), page

    async def publish_in(self, context, page, path, caption, privacy, account, update, allow_duplicate=False,
                         timings=None, dry_run=False):
        self.seen.append((caption, privacy, allow_duplicate))
        self.starts = getattr(self, "starts", []) + [time.monotonic()]
        if timings is not None:
            timings.update(prepare=1.0, upload=2.0, mbps=8.0, cover=True)
        update("uploading")
        await asyncio.sleep(.01)
        if caption.startswith("pendiente") and not allow_duplicate:
            update("verifying")
            raise TikTokError("TikTok no confirmó la publicación a tiempo.", "pending")
        if caption.startswith("duplicado") and not allow_duplicate:
            raise TikTokError("En TikTok ya hay un video con esta misma descripción.", "duplicate")
        if caption.startswith("error"):
            raise TikTokError("TikTok no respondió bien.")
        return str(len(self.seen)), "https://example.test/" + str(len(self.seen))


def box(kind, payload):
    return (len(payload) + 8).to_bytes(4, "big") + kind + payload


class WhatsAppQueueTest(test_api.ServerCase):
    def setUp(self):
        super().setUp()
        self.fake = FakeStudio()
        server.engine = self.fake
        server.session.update(state="connected", username="cuenta_prueba")
        self.addCleanup(whatsapp_api.batch.update, active=False, total=0, finished=0, stop=False, ended=None)
        (server.DATA / "whatsapp.json").write_text(json.dumps({"group": GROUP, "groupName": "Videos"}))
        self.ui = self.window()
        pace = whatsapp_api.PACE
        whatsapp_api.PACE = (0, 0)
        self.addCleanup(setattr, whatsapp_api, "PACE", pace)

    def add(self, number, caption):
        identifier = f"{number:064x}"
        folder = whatsapp_api.inbox() / (identifier + ".ready")
        folder.mkdir(parents=True)
        (folder / "message.json").write_text(json.dumps({"caption": caption, "timestamp": number + 1, "group": GROUP}))
        (folder / "video.mp4").write_bytes(box(b"ftyp", b"isom0000") + box(b"moov", b"x") + box(b"mdat", bytes([number]) * 64))
        return identifier

    def overview(self):
        view, _ = self.request("/api/overview", headers=self.ui)
        return view

    def wait(self):
        for _ in range(300):
            view = self.overview()
            if not view["wa"]["batch"]["active"]:
                return view
            time.sleep(.02)
        self.fail("La tanda no terminó.")

    def publish(self, items, expected=202, privacy="public"):
        return self.post("/api/wa/batch", {"privacy": privacy, "items": items}, headers=self.ui, expected=expected)

    def test_queue_flow(self):
        ids = [self.add(i, c) for i, c in enumerate(["ok 0", "pendiente 1", "ok 2", "duplicado 3", "ok 4"])]
        view = self.overview()
        self.assertEqual(view["wa"]["groupName"], "Videos")
        self.assertEqual([item["status"] for item in view["wa"]["items"]], ["queued"] * 5)
        self.assertEqual(self.fake.launches, 0)  # nada se publica solo

        # vista previa con saltos (Range) para el reproductor
        partial, headers = self.request("/api/wa/media/" + ids[0], headers={**self.ui, "Range": "bytes=0-15"}, expected=206)
        self.assertEqual(len(partial), 16)
        self.request("/api/wa/media/" + ids[0], expected=401)

        # editar una descripción queda guardado
        self.post(f"/api/wa/items/{ids[4]}/caption", {"caption": "ok 4 editado ✨"}, headers=self.ui)
        self.assertEqual(self.overview()["wa"]["items"][4]["caption"], "ok 4 editado ✨")

        # sin descripción no se publica
        self.publish([{"id": ids[0], "caption": "   "}], expected=422)

        self.publish([{"id": i, "caption": c} for i, c in zip(ids, ["ok 0", "pendiente 1", "ok 2", "duplicado 3", "ok 4 editado ✨"])])
        view = self.wait()
        batch = view["wa"]["batch"]
        self.assertEqual(self.fake.launches, 1)  # una sola ventana de Edge para toda la tanda
        self.assertEqual((batch["finished"], batch["published"], batch["problems"]), (5, 3, 2))
        # los publicados desaparecen; los dudosos quedan con su aviso
        left = {item["id"]: item for item in view["wa"]["items"]}
        self.assertEqual(set(left), {ids[1], ids[3]})
        self.assertEqual(left[ids[1]]["status"], "unconfirmed")
        self.assertEqual(left[ids[3]]["status"], "duplicate")
        self.assertIn("no confirmó", left[ids[1]]["error"])
        self.assertEqual(len([h for h in view["history"] if h["status"] == "published"]), 3)
        self.assertEqual(len(list(whatsapp_api.inbox().glob("*.sent"))), 3)

        # los dudosos no se vuelven a mandar sin confirmar
        self.publish([{"id": ids[1], "caption": "pendiente 1"}], expected=409)
        self.publish([{"id": ids[1], "caption": "pendiente 1", "force": True}])
        view = self.wait()
        self.assertEqual(self.fake.seen[-1], ("pendiente 1", "public", True))
        self.assertEqual([item["id"] for item in view["wa"]["items"]], [ids[3]])

        # "Sí, ya está publicado" lo saca de la lista y lo anota
        self.post(f"/api/wa/items/{ids[3]}/published", headers=self.ui)
        view = self.overview()
        self.assertEqual(view["wa"]["items"], [])
        self.assertEqual(len([h for h in view["history"] if h["status"] == "published"]), 5)

        # un video ya publicado no se puede volver a mandar
        self.publish([{"id": ids[0], "caption": "ok 0"}], expected=404)

        # los ya vistos quedan anotados aunque se borre la marca
        marker = server.DATA / "whatsapp-seen" / ids[0]
        marker.unlink()
        whatsapp_api.synchronize_seen()
        self.assertTrue(marker.exists())

    def test_remove_and_stop_after_two_errors(self):
        ids = [self.add(i, c) for i, c in enumerate(["error a", "error b", "ok c", "quitar"])]
        self.post(f"/api/wa/items/{ids[3]}/remove", headers=self.ui)
        self.assertTrue((whatsapp_api.inbox() / (ids[3] + ".done")).is_dir())
        self.publish([{"id": i, "caption": c} for i, c in zip(ids[:3], ["error a", "error b", "ok c"])])
        view = self.wait()
        batch = view["wa"]["batch"]
        self.assertEqual((batch["finished"], batch["published"]), (2, 0))
        self.assertIn("dos videos seguidos", batch["message"])
        statuses = {item["id"]: item["status"] for item in view["wa"]["items"]}
        self.assertEqual(statuses, {ids[0]: "failed", ids[1]: "failed", ids[2]: "queued"})
        # los fallidos se reintentan sin confirmación extra
        server.session.update(state="connected")
        self.publish([{"id": ids[2], "caption": "ok c"}, {"id": ids[0], "caption": "ok a"}])
        view = self.wait()
        self.assertEqual([item["id"] for item in view["wa"]["items"]], [ids[1]])

    def test_stop_button(self):
        ids = [self.add(i, "ok " + str(i)) for i in range(4)]
        original = self.fake.publish_in

        async def slow(*args, **kwargs):
            # El primer video no termina hasta que se toca "Frenar".
            for _ in range(500):
                if whatsapp_api.batch["stop"]:
                    break
                await asyncio.sleep(.01)
            return await original(*args, **kwargs)

        self.fake.publish_in = slow
        self.publish([{"id": i, "caption": "ok " + str(n)} for n, i in enumerate(ids)])
        for _ in range(200):
            if self.overview()["wa"]["batch"]["current"]:
                break
            time.sleep(.02)
        self.post("/api/wa/stop", headers=self.ui)
        view = self.wait()
        self.assertEqual(view["wa"]["batch"]["published"], 1)
        self.assertIn("Frenaste", view["wa"]["batch"]["message"])
        self.assertEqual(len(view["wa"]["items"]), 3)

    def test_pause_between_videos_and_timings(self):
        ids = [self.add(i, "ok " + str(i)) for i in range(3)]
        whatsapp_api.PACE = (0.4, 0.5)
        self.publish([{"id": i, "caption": "ok " + str(n)} for n, i in enumerate(ids)])
        waited = False
        for _ in range(200):
            view = self.overview()
            waited = waited or bool(view["wa"]["batch"]["waiting_until"])
            if not view["wa"]["batch"]["active"]:
                break
            time.sleep(.02)
        self.assertTrue(waited)
        gaps = [b - a for a, b in zip(self.fake.starts, self.fake.starts[1:])]
        self.assertTrue(all(0.38 <= gap <= 1.5 for gap in gaps), gaps)
        timings = json.loads(view["history"][0]["timings"])
        self.assertEqual(timings["upload"], 2.0)

    def test_removed_section_and_restore(self):
        ids = [self.add(i, "ok " + str(i)) for i in range(2)]
        self.post(f"/api/wa/items/{ids[0]}/remove", headers=self.ui)
        view = self.overview()
        self.assertEqual([item["id"] for item in view["wa"]["items"]], [ids[1]])
        self.assertEqual([item["id"] for item in view["wa"]["removed"]], [ids[0]])
        self.request("/api/wa/media/" + ids[0], headers=self.ui)  # se puede ver aunque esté quitado
        self.post(f"/api/wa/items/{ids[0]}/restore", headers=self.ui)
        view = self.overview()
        self.assertEqual([item["id"] for item in view["wa"]["items"]], ids)
        self.assertEqual(view["wa"]["removed"], [])

    def test_old_rows_are_migrated(self):
        media = "a" * 64
        server.execute("""INSERT INTO jobs (id, filename, caption, privacy, username, created, status, fingerprint, idem)
            VALUES ('x','f','c','public','u',1,'published','fp',?)""", ("wa-" + media,))
        server.execute("UPDATE jobs SET media=NULL")
        server.migrate()
        self.assertEqual(server.rows("SELECT media FROM jobs")[0]["media"], media)


if __name__ == "__main__":
    unittest.main()
