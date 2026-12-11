"""Diferencias entre Windows y Linux (Debian) en un solo lugar."""
import os
import platform
import shutil
from pathlib import Path

WINDOWS = os.name == "nt"
NODE_VERSION = "v24.13.0"


def _arch():
    machine = platform.machine().lower()
    return "arm64" if machine in ("aarch64", "arm64") else "x64"


def node_dir():
    return f"node-{NODE_VERSION}-{'win' if WINDOWS else 'linux'}-{_arch()}"


def node_binary(root):
    base = Path(root) / ".tools" / node_dir()
    return base / "node.exe" if WINDOWS else base / "bin" / "node"


def browser_channel():
    """Navegador para TikTok: Edge en Windows; Chrome (o Edge) en Linux; si no, el Chromium de Playwright."""
    forced = os.environ.get("TP_BROWSER")
    if forced:
        return None if forced == "chromium" else forced
    if WINDOWS:
        return "msedge"
    if shutil.which("google-chrome") or Path("/opt/google/chrome/chrome").exists():
        return "chrome"
    if shutil.which("microsoft-edge") or Path("/opt/microsoft/msedge/msedge").exists():
        return "msedge"
    return None


BROWSER_NAME = {"msedge": "Edge", "chrome": "Chrome"}.get(browser_channel(), "Chromium")
