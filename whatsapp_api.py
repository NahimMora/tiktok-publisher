import asyncio
import ctypes
import hashlib
import json
import os
import random
import re
import secrets
import shutil
import signal
import subprocess
import time
import uuid
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from playwright.async_api import Error as BrowserError

import server as core
from engine import TikTokError
from plataforma import BROWSER_NAME, WINDOWS, node_binary
from upload import validate_mp4


router = APIRouter(prefix="/api/wa")
FILE_ID = re.compile(r"[a-f0-9]{64}")
GROUP_ID = re.compile(r"[0-9-]{5,40}@g\.us")
# Tiempo entre el comienzo de un video y el del siguiente (segundos). Si publicar ya tarda eso, no se espera.
PACE = (90, 150)
batch = {
    "active": False, "total": 0, "finished": 0, "published": 0, "problems": 0,
    "current": None, "stop": False, "message": None, "ended": None, "waiting_until": None,
}
worker = None


# ---------- archivos ----------

def read_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def write_json(path, body):
    temporary = path.with_name(path.name + "." + secrets.token_hex(8) + ".tmp")
    try:
        temporary.write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def inbox():
    return core.DATA / "whatsapp-inbox"


def config():
    return read_json(core.DATA / "whatsapp.json")


def state_file():
    return read_json(core.DATA / "whatsapp-state.json")


def linked():
    """True solo si el celular ya escaneó el QR (creds.json existe antes de escanear)."""
    return bool(read_json(core.DATA / "whatsapp-session" / "creds.json").get("me"))


def synchronize_seen():
    ledger = core.DATA / "whatsapp-seen"
    ledger.mkdir(exist_ok=True)
    for row in core.rows("SELECT DISTINCT media FROM jobs WHERE media IS NOT NULL"):
        if FILE_ID.fullmatch(row["media"] or ""):
            (ledger / row["media"]).touch(exist_ok=True)


def retire(folder, suffix):
    """Saca un video de la cola (.sent publicado, .done quitado).

    Si Windows tiene el archivo abierto (por ejemplo, la vista previa), deja una marca
    y lo vuelve a intentar al próximo inicio: el video desaparece de la cola igual.
    """
    target = folder.with_suffix(suffix)
    for _ in range(6):
        try:
            folder.rename(target)
            return
        except FileNotFoundError:
            return
        except OSError:
            time.sleep(0.4)
    (folder / "retired").write_text(suffix, encoding="ascii")


def finish_retirements():
    for marker in inbox().glob("*.ready/retired"):
        suffix = marker.read_text(encoding="ascii").strip()
        if suffix in (".sent", ".done"):
            try:
                marker.unlink()
                marker.parent.rename(marker.parent.with_suffix(suffix))
            except OSError:
                marker.write_text(suffix, encoding="ascii")


def lookup(identifier, *, queued=False):
    if not FILE_ID.fullmatch(identifier):
        raise HTTPException(404, "Ese video ya no está.")
    for extension in ((".ready",) if queued else (".ready", ".sent", ".done")):
        item = inbox() / (identifier + extension)
        if (item / "video.mp4").is_file() and not (queued and (item / "retired").exists()):
            return item
    raise HTTPException(404, "Ese video ya no está en la lista.")


# ---------- proceso de WhatsApp ----------

def pid_alive(pid):
    if pid <= 0:
        return False
    if not WINDOWS:
        try:
            os.kill(pid, 0)
            command = Path(f"/proc/{pid}/cmdline").read_bytes()
        except OSError:
            return False
        return b"node" in command.split(b"\0", 1)[0]
    kernel = ctypes.windll.kernel32
    handle = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return False
    try:
        code = ctypes.c_ulong()
        if not kernel.GetExitCodeProcess(handle, ctypes.byref(code)) or code.value != 259:
            return False
        size = ctypes.c_ulong(1024)
        name = ctypes.create_unicode_buffer(1024)
        if kernel.QueryFullProcessImageNameW(handle, 0, name, ctypes.byref(size)):
            return name.value.lower().endswith("node.exe")
        return True
    finally:
        kernel.CloseHandle(handle)


def worker_pid():
    try:
        text = (core.DATA / "whatsapp-worker.lock").read_text(encoding="ascii").strip()
    except OSError:
        return None
    return int(text) if text.isdecimal() else None


def worker_alive():
    if worker is not None and worker.poll() is None:
        return True
    pid = worker_pid()
    return pid is not None and pid_alive(pid)


def node_runtime():
    node = node_binary(core.ROOT)
    if node.is_file():
        return str(node)
    return shutil.which("node")


def start_worker():
    global worker
    if worker_alive():
        return
    runtime = node_runtime()
    if not runtime or not (core.ROOT / "whatsapp" / "node_modules").exists():
        raise HTTPException(409, "Falta instalar la parte de WhatsApp. Volvé a ejecutar Instalar.")
    (core.DATA / "whatsapp-worker.lock").unlink(missing_ok=True)
    view = state_file()
    write_json(core.DATA / "whatsapp-state.json", {
        "connection": "connecting", "groups": view.get("groups", []), "importing": view.get("importing"),
    })
    env = {**os.environ, "TP_DATA": str(core.DATA)}
    with (core.DATA / "whatsapp.log").open("ab") as output:
        worker = subprocess.Popen(
            [runtime, str(core.ROOT / "whatsapp" / "worker.mjs")],
            cwd=core.ROOT / "whatsapp", stdin=subprocess.DEVNULL, stdout=output, stderr=output, env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )


def stop_worker():
    global worker
    pid = worker.pid if worker is not None and worker.poll() is None else worker_pid()
    if pid and pid_alive(pid):
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
        for _ in range(20):
            if not pid_alive(pid):
                break
            time.sleep(0.1)
    worker = None
    (core.DATA / "whatsapp-worker.lock").unlink(missing_ok=True)


def request_import():
    current = config()
    if not current.get("group"):
        return None
    importing = state_file().get("importing") or {}
    if importing.get("state") in ("waiting", "reading", "saving") and importing.get("id") == current.get("importId"):
        return current["importId"]
    current["importId"] = uuid.uuid4().hex
    write_json(core.DATA / "whatsapp.json", current)
    return current["importId"]


def startup():
    """Al iniciar el programa: limpia, arranca WhatsApp y busca videos nuevos solo."""
    inbox().mkdir(parents=True, exist_ok=True)
    synchronize_seen()
    finish_retirements()
    if os.environ.get("TP_NO_WORKER") or not linked():
        return
    try:
        start_worker()
        request_import()
    except (HTTPException, OSError):
        pass


# ---------- estado para la ventana ----------

def item_status(job):
    if not job:
        return "queued"
    status = job["status"]
    if status in core.ACTIVE:
        return "publishing"
    return {"pending": "unconfirmed", "error": "failed", "duplicate": "duplicate", "published": "published"}.get(status, "failed")


def snapshot():
    view = state_file()
    alive = worker_alive()
    connection = view.get("connection", "closed")
    if not alive and connection != "loggedOut":
        connection = "closed"
    selected = config().get("group")
    jobs = {}
    for row in core.rows(
        "SELECT media, status, error, url, created FROM jobs WHERE media IS NOT NULL ORDER BY created"
    ):
        jobs[row["media"]] = row
    items = []
    for folder in inbox().glob("*.ready"):
        identifier = folder.stem
        if not FILE_ID.fullmatch(identifier) or (folder / "retired").exists():
            continue
        meta = read_json(folder / "message.json")
        if not selected or meta.get("group") != selected:
            continue
        try:
            size = (folder / "video.mp4").stat().st_size
        except OSError:
            continue
        job = jobs.get(identifier)
        status = item_status(job)
        if status == "published":
            continue
        items.append({
            "id": identifier,
            "caption": meta["edited"] if isinstance(meta.get("edited"), str) else meta.get("caption", ""),
            "date": meta.get("timestamp", 0), "size": size, "status": status,
            "stage": job["status"] if job and status == "publishing" else None,
            "error": job.get("error") if job else None,
        })
    items.sort(key=lambda item: (item["date"], item["id"]))
    removed = []
    for folder in list(inbox().glob("*.done")) + [m.parent for m in inbox().glob("*.ready/retired")
                                                   if m.read_text(encoding="ascii").strip() == ".done"]:
        meta = read_json(folder / "message.json")
        if not FILE_ID.fullmatch(folder.stem) or meta.get("group") != selected:
            continue
        removed.append({
            "id": folder.stem, "date": meta.get("timestamp", 0), "removed": meta.get("removed", 0),
            "caption": meta["edited"] if isinstance(meta.get("edited"), str) else meta.get("caption", ""),
        })
    removed.sort(key=lambda item: (item["removed"], item["date"]), reverse=True)
    groups = view.get("groups", [])
    group_name = next((g["name"] for g in groups if g.get("id") == selected), None)
    qr = view.get("qr") if connection == "connecting" else None
    if not isinstance(qr, str) or not qr.startswith("data:image/png;base64,"):
        qr = None
    return {
        "linked": linked(), "connection": connection, "qr": qr, "groups": groups,
        "group": selected, "groupName": group_name or config().get("groupName"),
        "importing": view.get("importing"), "batch": batch, "items": items, "removed": removed[:60],
    }


async def request_json(request):
    length = request.headers.get("content-length", "")
    if not length.isdecimal() or int(length) > 300 * 1024:
        raise HTTPException(413, "Demasiado texto.")
    try:
        body = await request.json()
    except ValueError as error:
        raise HTTPException(400, "Formulario inválido.") from error
    if not isinstance(body, dict):
        raise HTTPException(400, "Formulario inválido.")
    return body


def clean_caption(value):
    if not isinstance(value, str) or len(value) > 2200:
        raise HTTPException(422, "La descripción puede tener hasta 2200 caracteres.")
    return value


def no_batch():
    if batch["active"]:
        raise HTTPException(409, "Esperá a que termine la publicación en curso.")


# ---------- acciones ----------

@router.get("/state")
async def status(request: Request):
    core.authorized(request)
    return snapshot()


@router.post("/start")
async def start(request: Request):
    core.authorized(request)
    if state_file().get("connection") == "loggedOut":
        write_json(core.DATA / "whatsapp-state.json", {"connection": "connecting"})
    start_worker()
    return {"started": True}


@router.post("/logout")
async def logout(request: Request):
    core.authorized(request)
    no_batch()
    stop_worker()
    shutil.rmtree(core.DATA / "whatsapp-session", ignore_errors=True)
    write_json(core.DATA / "whatsapp-state.json", {"connection": "closed"})
    return {"linked": False}


@router.post("/group")
async def select_group(request: Request):
    core.authorized(request)
    no_batch()
    payload = await request_json(request)
    group = payload.get("group")
    view = state_file()
    match = next((g for g in view.get("groups", []) if g.get("id") == group), None)
    if not isinstance(group, str) or not GROUP_ID.fullmatch(group) or not match:
        raise HTTPException(422, "Elegí uno de los grupos de la lista.")
    synchronize_seen()
    current = config()
    current.update(group=group, groupName=match.get("name"), importId=uuid.uuid4().hex)
    write_json(core.DATA / "whatsapp.json", current)
    return {"group": group, "importId": current["importId"]}


@router.post("/refresh")
async def refresh(request: Request):
    core.authorized(request)
    if not config().get("group"):
        raise HTTPException(409, "Primero elegí el grupo de WhatsApp.")
    if linked() and not worker_alive():
        start_worker()
    return {"importId": request_import()}


@router.get("/media/{identifier}")
async def preview(identifier: str, request: Request):
    core.authorized(request)
    folder = lookup(identifier)
    return FileResponse(folder / "video.mp4", media_type="video/mp4", headers={"Cache-Control": "private, max-age=3600"})


@router.post("/items/{identifier}/caption")
async def caption(identifier: str, request: Request):
    core.authorized(request)
    payload = await request_json(request)
    text = clean_caption(payload.get("caption"))
    folder = lookup(identifier, queued=True)
    meta = read_json(folder / "message.json")
    meta["edited"] = text
    write_json(folder / "message.json", meta)
    return {"saved": True}


@router.post("/items/{identifier}/remove")
async def remove(identifier: str, request: Request):
    core.authorized(request)
    if batch["active"] and batch["current"] == identifier:
        raise HTTPException(409, "Ese video se está publicando ahora.")
    folder = lookup(identifier, queued=True)
    meta = read_json(folder / "message.json")
    meta["removed"] = time.time()
    write_json(folder / "message.json", meta)
    retire(folder, ".done")
    return {"removed": True}


@router.post("/items/{identifier}/restore")
async def restore(identifier: str, request: Request):
    """Devuelve a la lista un video que se había quitado."""
    core.authorized(request)
    if not FILE_ID.fullmatch(identifier):
        raise HTTPException(404, "Ese video ya no está.")
    marker = inbox() / (identifier + ".ready") / "retired"
    if marker.is_file():
        marker.unlink()
        return {"restored": True}
    folder = inbox() / (identifier + ".done")
    if not (folder / "video.mp4").is_file():
        raise HTTPException(404, "Ese video ya no está.")
    try:
        folder.rename(folder.with_suffix(".ready"))
    except OSError as error:
        raise HTTPException(409, "No se pudo devolver. Probá de nuevo en unos segundos.") from error
    return {"restored": True}


@router.post("/items/{identifier}/published")
async def mark_published(identifier: str, request: Request):
    """La persona revisó TikTok y el video sí está publicado."""
    core.authorized(request)
    if batch["active"] and batch["current"] == identifier:
        raise HTTPException(409, "Ese video se está publicando ahora.")
    folder = lookup(identifier, queued=True)
    meta = read_json(folder / "message.json")
    text = meta["edited"] if isinstance(meta.get("edited"), str) else meta.get("caption", "")
    previous = core.rows("SELECT privacy FROM jobs WHERE media=? ORDER BY created DESC LIMIT 1", (identifier,))
    now = time.time()
    core.execute("""INSERT INTO jobs (id, filename, caption, privacy, username, created, finished, status, error,
        fingerprint, idem, media) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""", (
        uuid.uuid4().hex, "WhatsApp-" + identifier[:12] + ".mp4", text,
        previous[0]["privacy"] if previous else "public", core.session.get("username") or "",
        now, now, "published", "Confirmado a mano.", "manual-" + uuid.uuid4().hex,
        "wa-" + identifier + "-" + secrets.token_hex(4), identifier))
    retire(folder, ".sent")
    return {"published": True}


@router.post("/stop")
async def stop_batch(request: Request):
    core.authorized(request)
    if batch["active"]:
        batch["stop"] = True
    return {"stopping": batch["active"]}


def digest_file(path):
    validate_mp4(path)
    with path.open("rb") as video:
        return hashlib.file_digest(video, "sha256").hexdigest()


async def pause_between(previous_start):
    """Espera hasta completar entre 1:30 y 2:30 desde que empezó el video anterior."""
    if previous_start is None:
        return
    wait = random.uniform(*PACE) - (time.monotonic() - previous_start)
    if wait <= 0:
        return
    batch["waiting_until"] = time.time() + wait
    try:
        end = time.monotonic() + wait
        while time.monotonic() < end and not batch["stop"]:
            await asyncio.sleep(min(1, end - time.monotonic()))
    finally:
        batch["waiting_until"] = None


async def publish_batch(items, privacy, username):
    errors_in_row = 0
    previous_start = None
    try:
        async with core.engine.browser() as browser:
            for media_id, folder, text, force in items:
                await pause_between(previous_start)
                if batch["stop"]:
                    batch["message"] = "Frenaste la publicación. Los videos que faltan siguen en la lista."
                    break
                if core.session["state"] not in ("connected", "saved"):
                    batch["message"] = core.session.get("message") or "TikTok pidió volver a iniciar sesión."
                    break
                batch["current"] = media_id
                path = folder / "video.mp4"
                job_id = uuid.uuid4().hex
                idem = "wa-" + media_id + "-" + secrets.token_hex(4)
                filename = "WhatsApp-" + media_id[:12] + ".mp4"
                (core.DATA / "whatsapp-seen" / media_id).touch(exist_ok=True)
                try:
                    digest = await asyncio.to_thread(digest_file, path)
                except (OSError, HTTPException):
                    core.execute("""INSERT INTO jobs (id, filename, caption, privacy, username, created, finished,
                        status, error, fingerprint, idem, media) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (job_id, filename, text, privacy, username, time.time(), time.time(), "error",
                         "El archivo del video está dañado y no se puede subir.", "invalid-" + job_id, idem, media_id))
                    batch["finished"] += 1
                    batch["problems"] += 1
                    continue
                fingerprint = hashlib.sha256(json.dumps([digest, text, privacy, username]).encode()).hexdigest()
                earlier = None if force else next(iter(core.rows(
                    "SELECT status, video_id, url FROM jobs WHERE fingerprint=? AND status='published' "
                    "ORDER BY created DESC LIMIT 1", (fingerprint,))), None)
                core.execute("""INSERT INTO jobs (id, filename, caption, privacy, username, created, status,
                    fingerprint, idem, media) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                    (job_id, filename, text, privacy, username, time.time(), "preparing", fingerprint, idem, media_id))
                if earlier:
                    core.update_job(job_id, "published", url=earlier["url"], video_id=earlier["video_id"])
                else:
                    previous_start = time.monotonic()
                    try:
                        await core.publish_task(job_id, path, text, privacy, username,
                                                browser=browser, keep=True, allow_duplicate=force)
                    finally:
                        context, main_page = browser
                        for page in list(context.pages):
                            if page != main_page:
                                try:
                                    await page.close()
                                except BrowserError:
                                    pass
                result = core.rows("SELECT status FROM jobs WHERE id=?", (job_id,))[0]["status"]
                batch["finished"] += 1
                if result == "published":
                    batch["published"] += 1
                    errors_in_row = 0
                    retire(folder, ".sent")
                    continue
                batch["problems"] += 1
                errors_in_row = errors_in_row + 1 if result == "error" else 0
                if errors_in_row >= 2:
                    batch["message"] = ("Se frenó porque fallaron dos videos seguidos. "
                                        f"Revisá que TikTok funcione bien en {BROWSER_NAME} y probá de nuevo.")
                    break
    except (OSError, BrowserError, TikTokError):
        batch["message"] = (f"No se pudo abrir TikTok en {BROWSER_NAME}. Cerrá las ventanas de {BROWSER_NAME} que abrió el programa "
                            "y probá de nuevo.")
    finally:
        batch.update(active=False, current=None, stop=False, ended=time.time(), waiting_until=None)


@router.post("/batch", status_code=202)
async def start_batch(request: Request):
    core.authorized(request)
    payload = await request_json(request)
    core.reserve()
    no_batch()
    if core.session["state"] not in ("connected", "saved"):
        raise HTTPException(409, "Primero conectá TikTok.")
    selected = config().get("group")
    privacy = payload.get("privacy")
    requested = payload.get("items")
    if not selected or privacy not in ("private", "public") or not isinstance(requested, list) or not 1 <= len(requested) <= 100:
        raise HTTPException(422, "Elegí al menos un video.")
    jobs = {}
    for row in core.rows("SELECT media, status FROM jobs WHERE media IS NOT NULL ORDER BY created"):
        jobs[row["media"]] = row
    items = {}
    for record in requested:
        if not isinstance(record, dict) or not isinstance(record.get("id"), str):
            raise HTTPException(422, "Selección inválida.")
        identifier = record["id"]
        text = clean_caption(record.get("caption"))
        force = record.get("force") is True
        if not text.strip():
            raise HTTPException(422, "Hay videos sin descripción. Escribila antes de publicar.")
        folder = lookup(identifier, queued=True)
        meta = read_json(folder / "message.json")
        if meta.get("group") != selected:
            raise HTTPException(409, "Uno de los videos es de otro grupo.")
        status = item_status(jobs.get(identifier))
        if status == "published" or status == "publishing":
            raise HTTPException(409, "Uno de los videos ya se publicó. Actualizá la lista.")
        if status in ("unconfirmed", "duplicate") and not force:
            raise HTTPException(409, "Hay videos que tenés que revisar antes de volver a publicarlos.")
        if meta.get("edited") != text:
            meta["edited"] = text
            write_json(folder / "message.json", meta)
        items[identifier] = (identifier, folder, text, force, meta.get("timestamp", 0))
    ordered = [item[:4] for item in sorted(items.values(), key=lambda item: (item[4], item[0]))]
    batch.update(active=True, total=len(ordered), finished=0, published=0, problems=0,
                 current=None, stop=False, message=None, ended=None, privacy=privacy)
    core.operation_type = "whatsapp-batch"
    core.operation = asyncio.create_task(publish_batch(ordered, privacy, core.session["username"]))
    return {"total": len(ordered)}
