"""Abre el Publicador de videos: inicia el programa si hace falta y muestra su ventana.

Lo ejecutan el ícono del escritorio/menú y el enlace tiktokpublisher:// de la página.
Funciona en Windows y en Linux (Debian).
"""
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
URL = "http://127.0.0.1:8787"
TITLE = "Publicador de videos"
WINDOWS = os.name == "nt"


def message(text):
    if WINDOWS:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, text, TITLE, 0x10 | 0x10000)
        return
    for command in (["zenity", "--error", "--title", TITLE, "--text", text],
                    ["kdialog", "--title", TITLE, "--error", text],
                    ["notify-send", TITLE, text]):
        if shutil.which(command[0]):
            subprocess.run(command, check=False)
            return
    print(text, file=sys.stderr)


def request(path, *, method="GET", key=None, timeout=2):
    req = urllib.request.Request(URL + path, method=method, data=b"" if method == "POST" else None)
    if key:
        req.add_header("Authorization", "Bearer " + key)
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return json.loads(response.read())


def running():
    try:
        return request("/health", timeout=1).get("app") == "tiktok-publisher"
    except (OSError, ValueError):
        return False


def python_for_backend():
    if WINDOWS:
        return ROOT / ".venv" / "Scripts" / "pythonw.exe"
    return ROOT / ".venv" / "bin" / "python"


def start_backend():
    python = python_for_backend()
    if not python.is_file():
        message("Falta instalar el programa. Abrí la carpeta del programa y ejecutá el instalador.")
        sys.exit(1)
    DATA.mkdir(exist_ok=True)
    log = (DATA / "backend.log").open("ab")
    options = {"cwd": ROOT, "stdin": subprocess.DEVNULL, "stdout": log, "stderr": log, "close_fds": True}
    if WINDOWS:
        options["creationflags"] = 0x00000008 | 0x00000200 | 0x08000000  # DETACHED, NEW_PROCESS_GROUP, NO_WINDOW
    else:
        options["start_new_session"] = True
    subprocess.Popen([str(python), str(ROOT / "run.py")], **options)
    for _ in range(100):
        if running():
            return
        time.sleep(0.25)
    message("El programa no pudo arrancar.\n\nReiniciá la computadora y probá de nuevo. "
            "Si sigue pasando, mandá el archivo data/backend.log a quien te lo instaló.")
    sys.exit(1)


def app_browser():
    """Un navegador que sepa abrir la ventana como aplicación (--app)."""
    candidates = []
    if WINDOWS:
        try:
            import winreg
            for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
                try:
                    with winreg.OpenKey(hive, r"Software\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe") as key:
                        candidates.append(winreg.QueryValue(key, None))
                except OSError:
                    pass
        except ImportError:
            pass
        for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")):
            if base:
                candidates.append(os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe"))
        candidates.append(shutil.which("msedge"))
    else:
        for name in ("google-chrome", "google-chrome-stable", "microsoft-edge", "chromium", "chromium-browser"):
            candidates.append(shutil.which(name))
    return next((path for path in candidates if path and os.path.isfile(path)), None)


def main():
    if not running():
        start_backend()
    try:
        key = (DATA / "api-key").read_text(encoding="ascii").strip()
        ticket = request("/api/local/ticket", method="POST", key=key)["ticket"]
    except (OSError, ValueError, KeyError):
        message("No se pudo abrir la ventana del programa. Probá de nuevo en unos segundos.")
        sys.exit(1)
    address = URL + "/enter?t=" + ticket
    browser = app_browser()
    if browser:
        subprocess.Popen([browser, "--app=" + address, "--window-size=1280,880"], close_fds=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=not WINDOWS)
    elif WINDOWS:
        os.startfile(address)
    else:
        subprocess.Popen(["xdg-open", address], start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


if __name__ == "__main__":
    main()
