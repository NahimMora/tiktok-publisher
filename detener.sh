#!/usr/bin/env bash
# Cierra el programa y la conexión con WhatsApp (Linux).
cd "$(dirname "$0")"
if [ -f data/api-key ]; then
  curl -fsS -m 3 -X POST -H "Authorization: Bearer $(tr -d '\r\n' < data/api-key)" \
    http://127.0.0.1:8787/api/local/stop >/dev/null 2>&1 && echo "Programa detenido." \
    || echo "El programa no estaba abierto o está publicando."
fi
if [ -f data/whatsapp-worker.lock ]; then
  pid="$(tr -cd '0-9' < data/whatsapp-worker.lock)"
  if [ -n "$pid" ] && tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null | grep -q node; then
    kill "$pid" 2>/dev/null || true
  fi
  rm -f data/whatsapp-worker.lock
fi
