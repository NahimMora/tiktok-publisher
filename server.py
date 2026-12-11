import asyncio
import base64
import hashlib
import hmac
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
from fastapi.staticfiles import StaticFiles
from playwright.async_api import Error as BrowserError

from engine import Studio, TikTokError
from plataforma import BROWSER_NAME
from upload import stage_file


ROOT = Path(__file__).resolve().parent
DATA = Path(os.environ.get("TP_DATA") or ROOT / "data")
STAGING = DATA / "staging"
UI = ROOT / "ui"
PORT = int(os.environ.get("TP_PORT", "8787"))
LOCAL = f"http://127.0.0.1:{PORT}"
COOKIE = "tp_ui"
ACTIVE = ("preparing", "validating", "uploading", "processing", "verifying")
UI_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data:; media-src 'self'; style-src 'self'; "
        "script-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
    ),
    "Referrer-Policy": "no-referrer",
}


def db():
    conn = sqlite3.connect(DATA / "publisher.sqlite3", timeout=10)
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
    return path.read_text(encoding="ascii").strip()


def ui_token(key):
    return hmac.new(key.encode(), b"tiktok-publisher-ui", "sha256").hexdigest()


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
tickets = {}
engine = Studio(DATA / "profile")


def migrate():
    execute("""CREATE TABLE IF NOT EXISTS jobs (
        id TEXT PRIMARY KEY, filename TEXT NOT NULL, caption TEXT NOT NULL, privacy TEXT NOT NULL,
        username TEXT NOT NULL, created REAL NOT NULL, finished REAL, status TEXT NOT NULL,
        error TEXT, video_id TEXT, url TEXT, fingerprint TEXT NOT NULL, idem TEXT UNIQUE
    )""")
    columns = {row["name"] for row in rows("PRAGMA table_info(jobs)")}
    if "media" not in columns:
        execute("ALTER TABLE jobs ADD COLUMN media TEXT")
    if "timings" not in columns:
        execute("ALTER TABLE jobs ADD COLUMN timings TEXT")
    execute("UPDATE jobs SET media = substr(idem, 4) WHERE media IS NULL AND idem LIKE 'wa-%' AND length(idem) = 67")
    execute("CREATE INDEX IF NOT EXISTS jobs_media ON jobs(media)")


@asynccontextmanager
async def lifespan(app):
    DATA.mkdir(exist_ok=True)
    STAGING.mkdir(exist_ok=True)
    app.state.key = local_key()
    migrate()
    execute("""UPDATE jobs SET status = CASE WHEN status IN ('processing','verifying')
        THEN 'pending' ELSE 'error' END, finished = ?, error = 'El programa se cerró mientras publicaba.'
        WHERE status IN ('preparing','validating','uploading','processing','verifying')""", (time.time(),))
    for candidate in STAGING.glob("*.mp4"):
        candidate.unlink(missing_ok=True)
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
        session_state("saved")
    whatsapp_startup()
    try:
        yield
    finally:
        if operation and not operation.done():
            operation.cancel()
            await asyncio.gather(operation, return_exceptions=True)


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def local_requests(request, call_next):
    if request.headers.get("host") != f"127.0.0.1:{PORT}":
        return HTMLResponse("Host inválido.", 400)
    response = await call_next(request)
    response.headers.setdefault("Cache-Control", "no-store")
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    return response


def script_client(request):
    """Programas locales (launcher, scripts): sin Origin ni cabeceras de navegador."""
    received = request.headers.get("authorization", "")
    return (
        request.headers.get("origin") is None
        and not request.headers.get("sec-fetch-site")
        and hmac.compare_digest(received.encode(), f"Bearer {request.app.state.key}".encode())
    )


def ui_client(request):
    """La ventana del programa: cookie propia y solicitudes del mismo origen."""
    cookie = request.cookies.get(COOKIE, "")
    if not cookie or not hmac.compare_digest(cookie, ui_token(request.app.state.key)):
        return False
    return (
        request.headers.get("sec-fetch-site") in (None, "same-origin", "none")
        and request.headers.get("origin") in (None, LOCAL)
    )


def authorized(request):
    if not (ui_client(request) or script_client(request)):
        raise HTTPException(401, "Abrí el programa desde el acceso directo o desde la página.")


@app.get("/health")
async def health():
    return {"ok": True, "app": "tiktok-publisher"}


@app.post("/api/local/ticket")
async def ticket(request: Request):
    if not script_client(request):
        raise HTTPException(403, "Solo el lanzador local puede abrir la ventana.")
    now = time.monotonic()
    for value, expires in list(tickets.items()):
        if expires < now:
            tickets.pop(value, None)
    value = secrets.token_urlsafe(24)
    tickets[value] = now + 120
    return {"ticket": value}


@app.get("/enter")
async def enter(request: Request, t: str = ""):
    expires = tickets.pop(t, None)
    if expires is None or expires < time.monotonic():
        return RedirectResponse("/", 303)
    response = RedirectResponse("/", 303)
    response.set_cookie(
        COOKIE, ui_token(request.app.state.key), max_age=400 * 24 * 3600,
        httponly=True, samesite="strict", path="/",
    )
    return response


@app.get("/")
async def home(request: Request):
    if ui_client(request):
        return FileResponse(UI / "index.html", media_type="text/html", headers=UI_HEADERS)
    return FileResponse(UI / "locked.html", media_type="text/html", headers=UI_HEADERS)


app.mount("/ui", StaticFiles(directory=UI), name="ui")


@app.post("/api/local/stop")
async def stop(request: Request):
    if not script_client(request):
        raise HTTPException(403, "Usá el script local.")
    reserve()
    request.app.state.stop()
    return {"stopping": True}


def busy():
    return operation is not None and not operation.done()


def reserve():
    if busy():
        raise HTTPException(409, "Esperá a que termine lo que se está haciendo.")


@app.get("/api/status")
@app.get("/api/session/status")
@app.get("/api/session/login/status")
async def status(request: Request):
    authorized(request)
    active_job = rows("SELECT id FROM jobs WHERE finished IS NULL LIMIT 1")
    return {"session": session, "busy": busy(), "job": active_job[0]["id"] if active_job else None}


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
        session_state("error", f"No se pudo abrir TikTok en {BROWSER_NAME}. Cerrá las ventanas de {BROWSER_NAME} del programa y probá de nuevo.")


@app.post("/api/session/login", status_code=202)
async def login(request: Request):
    global operation, operation_type
    authorized(request)
    reserve()
    session_state("authenticating", f"Se abrió una ventana de {BROWSER_NAME} con TikTok.")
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
        session_state("error", f"Cerrá la ventana de {BROWSER_NAME} de TikTok y probá de nuevo.")
        raise HTTPException(409, session["message"]) from error
    return {"session": session}


def update_job(identifier, state, *, error=None, video_id=None, url=None):
    execute("UPDATE jobs SET status=?, error=?, video_id=?, url=?, finished=? WHERE id=?",
            (state, error, video_id, url, None if state in ACTIVE else time.time(), identifier))


async def publish_task(identifier, path, caption, privacy, handle, *, browser=None, keep=False, allow_duplicate=False):
    stage = "preparing"
    timings = {}

    def update(state):
        nonlocal stage
        update_job(identifier, state)
        stage = state

    try:
        async with asyncio.timeout(480):
            if browser is None:
                video_id, url = await engine.publish(path, caption, privacy, handle, update)
            else:
                video_id, url = await engine.publish_in(
                    *browser, path, caption, privacy, handle, update, allow_duplicate=allow_duplicate, timings=timings)
        update_job(identifier, "published", video_id=video_id, url=url)
    except TikTokError as error:
        if error.state in ("expired", "verification"):
            session_state(error.state, str(error))
        if error.state == "duplicate":
            state = "duplicate"
        elif stage in ("processing", "verifying") or error.state == "pending":
            state = "pending"
        else:
            state = "error"
        update_job(identifier, state, error=str(error))
    except (BrowserError, TimeoutError, OSError, asyncio.CancelledError):
        state = "pending" if stage in ("processing", "verifying") else "error"
        update_job(identifier, state, error=(
            "TikTok no confirmó la publicación a tiempo." if state == "pending"
            else f"TikTok tardó demasiado o la ventana de {BROWSER_NAME} se cerró."
        ))
    finally:
        if timings:
            execute("UPDATE jobs SET timings=? WHERE id=?", (json.dumps(timings), identifier))
        if not keep:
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


FIELDS = "id, filename, caption, privacy, username, created, finished, status, error, video_id, url, media"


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


@app.get("/api/overview")
async def overview(request: Request):
    """Todo lo que la ventana necesita en una sola consulta."""
    authorized(request)
    return {
        "session": session,
        "browser": BROWSER_NAME,
        "busy": busy(),
        "operation": operation_type if busy() else None,
        "wa": whatsapp_snapshot(),
        "history": rows(
            "SELECT id, caption, privacy, created, finished, status, url, timings FROM jobs "
            "WHERE status IN ('published','pending','duplicate') ORDER BY created DESC LIMIT 40"
        ),
    }


from whatsapp_api import router as whatsapp_router, snapshot as whatsapp_snapshot, startup as whatsapp_startup  # noqa: E402

app.include_router(whatsapp_router)
