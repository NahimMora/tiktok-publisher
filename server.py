import asyncio
import base64
import ctypes
import hashlib
import hmac
import html
import json
import os
import secrets
import shutil
import sqlite3
import time
import uuid
from contextlib import asynccontextmanager, closing
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from playwright.async_api import Error as BrowserError
from starlette.staticfiles import StaticFiles

from engine import Studio, TikTokError
from upload import stage_file


ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
STAGING = DATA / "staging"
LOCAL = "http://127.0.0.1:8787"
ORIGIN = os.environ.get("PUBLISHER_SITE_ORIGIN", LOCAL).rstrip("/")
ACTIVE = ("preparing", "validating", "uploading", "processing", "verifying")


def db():
    conn = sqlite3.connect(DATA / "publisher.sqlite3")
    conn.row_factory = sqlite3.Row
    return closing(conn)


def execute(sql, args=()):
    with db() as conn, conn:
        return conn.execute(sql, args).rowcount


def rows(sql, args=()):
    with db() as conn:
        return [dict(row) for row in conn.execute(sql, args)]


def local_key():
    path = DATA / "api-key"
    if not path.exists():
        with path.open("x", encoding="ascii") as file:
            file.write(secrets.token_urlsafe(32))
    return path.read_text(encoding="ascii")


def session_state(state, message=None):
    session["state"] = state
    session["message"] = message


def forget_session():
    for path in (DATA / "profile", DATA / "account", DATA / "account.tmp"):
        if path.is_dir():
            shutil.rmtree(path)
        elif path.exists():
            path.unlink()
    session["username"] = None
    session["avatar"] = None
    session_state("unlinked")


session = {"state": "unlinked", "username": None, "avatar": None, "message": None}
operation = None
operation_type = None
approval_in_progress = False
engine = Studio(DATA / "profile")


@asynccontextmanager
async def lifespan(app):
    DATA.mkdir(exist_ok=True)
    STAGING.mkdir(exist_ok=True)
    app.state.key = local_key()
    execute("""CREATE TABLE IF NOT EXISTS jobs (
        id TEXT PRIMARY KEY, filename TEXT NOT NULL, caption TEXT NOT NULL, privacy TEXT NOT NULL,
        username TEXT NOT NULL, created REAL NOT NULL, finished REAL, status TEXT NOT NULL,
        error TEXT, video_id TEXT, url TEXT, fingerprint TEXT NOT NULL, idem TEXT UNIQUE
    )""")
    execute("""UPDATE jobs SET status = CASE WHEN status IN ('processing','verifying')
        THEN 'pending' ELSE 'error' END, finished = ?, error = 'El backend se interrumpió.'
        WHERE status IN ('preparing','validating','uploading','processing','verifying')""", (time.time(),))
    for candidate in STAGING.glob("*.mp4"):
        candidate.unlink()
    if (DATA / "account").exists():
        saved = (DATA / "account").read_text(encoding="utf-8")
        try:
            account = json.loads(saved)
        except json.JSONDecodeError:
            account = None
        if not isinstance(account, dict):
            account = {"username": saved}
        session["username"] = account.get("username")
        session["avatar"] = account.get("avatar")
        session_state("saved", "La sesión guardada se comprueba al usar TikTok.")
    try:
        yield
    finally:
        if operation and not operation.done():
            operation.cancel()
            await asyncio.gather(operation, return_exceptions=True)


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
@app.middleware("http")
async def local_requests(request, call_next):
    if request.headers.get("host") != "127.0.0.1:8787":
        return HTMLResponse("Host inválido.", 400)
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


def authorized(request):
    received = request.headers.get("authorization", "")
    origin = request.headers.get("origin")
    key = request.app.state.key
    if trusted_bridge(request):
        expected = bridge_key(key)
    else:
        expected = key if origin is None and not request.headers.get("sec-fetch-site") else ""
    if not expected or not hmac.compare_digest(received.encode(), f"Bearer {expected}".encode()):
        raise HTTPException(401, "Abr? el sitio y vincul? esta PC.")


def trusted_bridge(request):
    return (
        request.headers.get("origin") in (LOCAL, None)
        and request.headers.get("sec-fetch-site") == "same-origin"
        and request.headers.get("x-publisher-bridge") == "1"
    )


def bridge_key(key):
    return hmac.new(key.encode(), ORIGIN.encode(), "sha256").hexdigest()


@app.get("/bridge")
async def bridge():
    return HTMLResponse(
        '<!doctype html><html lang="es"><head><meta charset="utf-8"><meta name="viewport" '
        'content="width=device-width,initial-scale=1"><title>Vincular TikTok Publisher</title>'
        '<link rel="stylesheet" href="/bridge.css"><script src="/bridge.js" defer></script></head>'
        f'<body data-origin="{html.escape(ORIGIN)}"><main><h1>Vincular esta PC</h1>'
        '<p id="status" role="status">Esperando a TikTok Publisher.</p>'
        '<button id="approve" disabled>Aprobar v?nculo</button></main></body></html>',
        headers={
            "Content-Security-Policy": "default-src 'none'; connect-src 'self'; script-src 'self'; style-src 'self'; frame-ancestors 'none'",
            "Referrer-Policy": "no-referrer",
        },
    )


@app.get("/bridge.js")
async def bridge_script():
    return FileResponse(ROOT / "bridge.js", media_type="text/javascript")


@app.get("/bridge.css")
async def bridge_style():
    return FileResponse(ROOT / "bridge.css", media_type="text/css")


@app.post("/bridge/approve")
async def approve(request: Request):
    global approval_in_progress
    if request.headers.get("origin") != LOCAL or not trusted_bridge(request):
        raise HTTPException(403, "El vínculo debe aprobarse en la ventana local.")
    if approval_in_progress:
        raise HTTPException(409, "Ya hay una solicitud de vínculo abierta.")
    approval_in_progress = True
    try:
        if not await asyncio.to_thread(approve_on_desktop):
            raise HTTPException(403, "Vínculo rechazado.")
        return {"key": bridge_key(request.app.state.key)}
    finally:
        approval_in_progress = False


def approve_on_desktop():
    options = 0x04 | 0x20 | 0x100 | 0x10000 | 0x40000
    return ctypes.windll.user32.MessageBoxW(
        None, f"¿Querés permitir que {ORIGIN} use TikTok Publisher en esta PC?",
        "TikTok Publisher", options,
    ) == 6


@app.get("/health")
async def health():
    return {"ok": True}


@app.post("/api/local/stop")
async def stop(request: Request):
    authorized(request)
    if trusted_bridge(request):
        raise HTTPException(403, "Usá el script local.")
    reserve()
    request.app.state.stop()
    return {"stopping": True}


@app.get("/api/status")
@app.get("/api/session/status")
@app.get("/api/session/login/status")
async def status(request: Request):
    authorized(request)
    active_job = rows("SELECT id FROM jobs WHERE finished IS NULL LIMIT 1")
    return {"session": session, "busy": busy(), "job": active_job[0]["id"] if active_job else None}


def busy():
    return operation is not None and not operation.done()


def reserve():
    if busy():
        raise HTTPException(409, "Ya hay una operación en curso.")


async def login_task():
    try:
        handle, image = await engine.login(session_state)
        avatar = "data:image/png;base64," + base64.b64encode(image).decode("ascii") if image and len(image) <= 48_000 else None
        tmp = DATA / "account.tmp"
        tmp.write_text(json.dumps({"username": handle, "avatar": avatar}), encoding="utf-8")
        tmp.replace(DATA / "account")
        session["username"] = handle
        session["avatar"] = avatar
        session_state("connected")
    except TikTokError as error:
        session_state(error.state, str(error))
    except (BrowserError, OSError):
        session_state("error", "No se pudo abrir o verificar la sesión en Edge.")


@app.post("/api/session/login", status_code=202)
async def login(request: Request):
    global operation, operation_type
    authorized(request)
    reserve()
    session_state("authenticating", "Abriendo TikTok en Edge.")
    operation_type = "login"
    operation = asyncio.create_task(login_task())
    return {"accepted": True}


@app.post("/api/session/logout")
async def logout(request: Request):
    authorized(request)
    if busy() and operation_type == "login":
        operation.cancel()
        await asyncio.gather(operation, return_exceptions=True)
    reserve()
    try:
        forget_session()
    except OSError as error:
        session_state("error", "Cerrá la ventana dedicada de Edge y volvé a intentar.")
        raise HTTPException(409, session["message"]) from error
    return {"session": session}


def update_job(identifier, state, *, error=None, video_id=None, url=None):
    execute("UPDATE jobs SET status=?, error=?, video_id=?, url=?, finished=? WHERE id=?",
            (state, error, video_id, url, None if state in ACTIVE else time.time(), identifier))


async def publish_task(identifier, path, caption, privacy, handle):
    stage = "preparing"

    def update(state):
        nonlocal stage
        update_job(identifier, state)
        stage = state

    try:
        async with asyncio.timeout(420):
            video_id, url = await engine.publish(path, caption, privacy, handle, update)
        update_job(identifier, "published", video_id=video_id, url=url)
    except TikTokError as error:
        if error.state in ("expired", "verification"):
            session_state(error.state, str(error))
        state = "pending" if stage in ("processing", "verifying") or error.state == "pending" else "error"
        update_job(identifier, state, error=str(error))
    except (BrowserError, TimeoutError, OSError, asyncio.CancelledError):
        state = "pending" if stage in ("processing", "verifying") else "error"
        update_job(identifier, state, error=(
            "Verificá el resultado en TikTok Studio." if state == "pending"
            else "TikTok Studio tardó demasiado, se cerró o cambió su interfaz."
        ))
    finally:
        path.unlink(missing_ok=True)


@app.post("/api/publish", status_code=202)
async def publish(request: Request):
    global operation, operation_type
    authorized(request)
    idem = request.headers.get("idempotency-key")
    if idem:
        previous = rows("SELECT id FROM jobs WHERE idem=?", (idem,))
        if previous:
            return previous[0]
    reserve()
    if session["state"] not in ("connected", "saved"):
        raise HTTPException(409, "Primero conectá TikTok.")
    handle = session["username"]
    identifier = uuid.uuid4().hex
    path = STAGING / f"{identifier}.mp4"
    current = asyncio.current_task()
    operation = current
    operation_type = "receiving"
    try:
        async with asyncio.timeout(90):
            filename, caption, privacy, digest, idem = await stage_file(request, path)
        fingerprint = hashlib.sha256(json.dumps([digest, caption, privacy, handle]).encode()).hexdigest()
        previous = rows(
            "SELECT id FROM jobs WHERE fingerprint=? AND status<>'error' ORDER BY created DESC LIMIT 1",
            (fingerprint,),
        )
        if previous:
            return previous[0]
        execute("""INSERT INTO jobs (id, filename, caption, privacy, username, created, status, fingerprint, idem)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (identifier, filename, caption, privacy, handle, time.time(), "preparing", fingerprint, idem))
        operation_type = "publish"
        operation = asyncio.create_task(publish_task(identifier, path, caption, privacy, handle))
        return {"id": identifier}
    except TimeoutError as error:
        raise HTTPException(408, "La transferencia tardó demasiado.") from error
    finally:
        if operation is current:
            path.unlink(missing_ok=True)
            operation = None


FIELDS = "id, filename, caption, privacy, username, created, finished, status, error, video_id, url"


@app.get("/api/jobs/{identifier}")
async def job(identifier: str, request: Request):
    authorized(request)
    result = rows(f"SELECT {FIELDS} FROM jobs WHERE id=?", (identifier,))
    if not result:
        raise HTTPException(404, "Publicación inexistente.")
    return result[0]


@app.get("/api/history")
async def history(request: Request):
    authorized(request)
    return rows(f"SELECT {FIELDS} FROM jobs ORDER BY created DESC LIMIT 100")


@app.get("/")
async def site():
    if ORIGIN != LOCAL:
        return RedirectResponse(ORIGIN)
    return FileResponse(ROOT / 'site' / 'dist' / 'index.html')


app.mount('/', StaticFiles(directory=ROOT / 'site' / 'dist'), name='site')
