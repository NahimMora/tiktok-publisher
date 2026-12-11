"""Abre el Publicador de videos: inicia el programa si hace falta y muestra su ventana.

Lo ejecutan el ícono del escritorio y el enlace tiktokpublisher:// de la página.
"""
import ctypes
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


def message(text):
    ctypes.windll.user32.MessageBoxW(None, text, TITLE, 0x10 | 0x10000)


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


def start_backend():
    pythonw = ROOT / ".venv" / "Scripts" / "pythonw.exe"
    if not pythonw.is_file():
        message("Falta instalar el programa. Abrí la carpeta del programa y hacé doble clic en Instalar.")
        sys.exit(1)
    DATA.mkdir(exist_ok=True)
    log = (DATA / "backend.log").open("ab")
    flags = 0x00000008 | 0x00000200 | 0x08000000  # DETACHED, NEW_PROCESS_GROUP, NO_WINDOW
    subprocess.Popen([str(pythonw), str(ROOT / "run.py")], cwd=ROOT, stdin=subprocess.DEVNULL,
                     stdout=log, stderr=log, creationflags=flags, close_fds=True)
    for _ in range(80):
        if running():
            return
        time.sleep(0.25)
    message("El programa no pudo arrancar.\n\nReiniciá la computadora y probá de nuevo. "
            "Si sigue pasando, mandá el archivo data\\backend.log a quien te lo instaló.")
    sys.exit(1)


def edge():
    candidates = []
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
    browser = edge()
    if browser:
        subprocess.Popen([browser, "--app=" + address, "--window-size=1280,880"], close_fds=True)
    else:
        os.startfile(address)


if __name__ == "__main__":
    main()
