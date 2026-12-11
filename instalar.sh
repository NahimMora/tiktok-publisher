#!/usr/bin/env bash
# Instalador del Publicador de videos para Debian 13 (también Debian 12 y Ubuntu).
#
# Forma más fácil (en la Terminal):
#   curl -fsSL https://raw.githubusercontent.com/NahimMora/tiktok-publisher/main/instalar.sh | bash
# O dentro de la carpeta del programa:
#   ./instalar.sh
#
# Volver a ejecutarlo actualiza el programa y conserva tus datos (sesiones, lista, historial).
set -Eeuo pipefail

REPO="NahimMora/tiktok-publisher"
DEST="${TP_DEST:-$HOME/PublicadorDeVideos}"
NODE_VERSION="v24.13.0"

say() { printf '\n\033[1;36m> %s\033[0m\n' "$*"; }
fail() { printf '\n\033[1;31mNo se pudo terminar la instalación: %s\033[0m\n' "$*" >&2; exit 1; }
trap 'fail "falló el paso anterior (línea $LINENO). Sacale una foto a esta ventana y mandásela a quien te pasó el programa."' ERR

[ "$(id -u)" -ne 0 ] || fail "ejecutalo con tu usuario normal, sin sudo."
command -v apt-get >/dev/null 2>&1 || fail "este instalador es para Debian o Ubuntu."

case "$(uname -m)" in
  x86_64 | amd64) ARCH=x64 ;;
  aarch64 | arm64) ARCH=arm64 ;;
  *) fail "este tipo de procesador ($(uname -m)) no está soportado." ;;
esac

say "Revisando herramientas básicas"
missing=()
for pair in curl:curl unzip:unzip xz:xz-utils xdg-mime:xdg-utils sha256sum:coreutils; do
  command -v "${pair%%:*}" >/dev/null 2>&1 || missing+=("${pair##*:}")
done
if [ ${#missing[@]} -gt 0 ]; then
  echo "Hace falta instalar: ${missing[*]}. Te va a pedir tu contraseña."
  sudo apt-get update -qq
  sudo apt-get install -y -qq ca-certificates "${missing[@]}"
fi

# Carpeta del programa: la del script si ya está descargado; si no, se descarga (o actualiza) en $DEST.
HERE=""
if [ -n "${BASH_SOURCE[0]:-}" ] && [ -f "${BASH_SOURCE[0]}" ]; then
  HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
fi
if [ -n "$HERE" ] && [ -f "$HERE/server.py" ]; then
  ROOT="$HERE"
else
  say "Descargando el programa en $DEST"
  tmp="$(mktemp -d)"
  curl -fsSL "https://github.com/$REPO/archive/refs/heads/main.zip" -o "$tmp/programa.zip"
  unzip -q "$tmp/programa.zip" -d "$tmp"
  mkdir -p "$DEST"
  cp -a "$tmp"/*-main/. "$DEST"/
  rm -rf "$tmp"
  ROOT="$DEST"
fi
cd "$ROOT"
chmod +x instalar.sh detener.sh 2>/dev/null || true

say "Preparando Python"
export PATH="$HOME/.local/bin:$PATH"
if ! command -v uv >/dev/null 2>&1; then
  curl -LsSf https://astral.sh/uv/install.sh | sh
fi
export UV_CACHE_DIR="$ROOT/.uv-cache"
[ -x .venv/bin/python ] || uv venv -q --python 3.13 .venv
uv pip sync -q --python .venv/bin/python requirements.txt

say "Preparando el navegador para TikTok (puede pedir tu contraseña)"
if [ "$ARCH" = x64 ]; then
  if ! command -v google-chrome >/dev/null 2>&1 && [ ! -x /opt/google/chrome/chrome ]; then
    deb="$(mktemp -d)/google-chrome-stable_current_amd64.deb"
    curl -fsSL https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb -o "$deb"
    echo "Instalando Google Chrome. Te va a pedir tu contraseña."
    sudo apt-get install -y -qq "$deb"
    rm -f "$deb"
  fi
else
  # Google Chrome no existe para ARM en Linux: se usa Chromium.
  sudo .venv/bin/python -m playwright install-deps chromium || true
  .venv/bin/python -m playwright install chromium
fi

say "Preparando la parte de WhatsApp"
NODE_DIR=".tools/node-$NODE_VERSION-linux-$ARCH"
if [ ! -x "$NODE_DIR/bin/node" ]; then
  mkdir -p .tools
  file="node-$NODE_VERSION-linux-$ARCH.tar.xz"
  curl -fsSL "https://nodejs.org/dist/$NODE_VERSION/$file" -o ".tools/$file"
  expected="$(curl -fsSL "https://nodejs.org/dist/$NODE_VERSION/SHASUMS256.txt" | awk -v f="$file" '$2 == f {print $1}')"
  actual="$(sha256sum ".tools/$file" | awk '{print $1}')"
  [ -n "$expected" ] && [ "$expected" = "$actual" ] || fail "la descarga de Node.js no pasó la verificación."
  tar -xJf ".tools/$file" -C .tools
  rm -f ".tools/$file"
fi
(
  cd whatsapp
  PATH="$ROOT/$NODE_DIR/bin:$PATH" npm_config_cache="$ROOT/.uv-cache/npm" \
    "$ROOT/$NODE_DIR/bin/npm" ci --ignore-scripts --no-fund --audit=false --loglevel=error
)

say "Protegiendo la carpeta de datos"
mkdir -p data
chmod 700 data

say "Creando el ícono y el botón de la página"
APPS="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
mkdir -p "$APPS"
ENTRY="$APPS/publicador-videos.desktop"
cat > "$ENTRY" <<EOF
[Desktop Entry]
Type=Application
Name=Publicador de videos
Comment=Publicar en TikTok los videos del grupo de WhatsApp
Exec="$ROOT/.venv/bin/python" "$ROOT/launcher.pyw" %u
Icon=$ROOT/ui/icon.png
Terminal=false
Categories=AudioVideo;Network;
MimeType=x-scheme-handler/tiktokpublisher;
StartupNotify=true
EOF
xdg-mime default publicador-videos.desktop x-scheme-handler/tiktokpublisher
command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database -q "$APPS" || true
DESK="$(xdg-user-dir DESKTOP 2>/dev/null || echo "$HOME/Desktop")"
if [ -d "$DESK" ]; then
  cp "$ENTRY" "$DESK/publicador-videos.desktop"
  chmod +x "$DESK/publicador-videos.desktop"
  command -v gio >/dev/null 2>&1 && gio set "$DESK/publicador-videos.desktop" metadata::trusted true 2>/dev/null || true
fi

say "Listo"
echo "El programa quedó en: $ROOT"
echo "Lo abrís desde el menú de aplicaciones (Publicador de videos) o con el botón de la página."
if [ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]; then
  echo "Abriendo el Publicador de videos..."
  nohup .venv/bin/python launcher.pyw >/dev/null 2>&1 &
fi
