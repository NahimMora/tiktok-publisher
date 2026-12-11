# Publicador de videos

Publica en TikTok los videos que llegan a un grupo de WhatsApp. Reemplaza el trabajo manual: entrar a WhatsApp, descargar los videos de a uno, abrir TikTok y copiar y pegar cada descripción.

> **Un solo dispositivo:** el programa corre y se usa únicamente en la computadora (Windows o Debian) donde está instalado. No se abre desde el celular ni desde otra computadora; la página de GitHub solo es el botón que lo abre.

## Uso diario

1. Abrí la página del programa y tocá **Abrir el programa**. También podés usar el ícono **Publicador de videos** del escritorio.
2. Aparecen solos los últimos videos del grupo. Los que ya se publicaron no vuelven a aparecer.
3. Mirá los videos, corregí la descripción si hace falta y destildá los que no quieras publicar.
4. Tocá **Publicar**. Se publican de a uno y desaparecen de la lista cuando TikTok los confirma.
5. ¿Llegaron más videos? Tocá **Buscar videos nuevos**. Solo trae los posteriores a la última búsqueda.

Si TikTok no confirma un video, queda en la lista con un aviso amarillo y tres opciones: ver el perfil, **Sí, ya está publicado** o **No está, publicarlo de nuevo**. Si un video falla, queda en rojo y se reintenta la próxima vez que toques Publicar. Si fallan dos seguidos, la tanda se frena para no insistir.

## Instalación (una vez por computadora)

### Windows

Requiere Windows 10/11 y Microsoft Edge. No pide permisos de administrador.

1. Descargá el ZIP desde la página y extraelo (clic derecho → **Extraer todo**).
2. Doble clic en **Instalar.cmd**.

El instalador descarga `uv`, Python 3.13 y Node.js 24 (con verificación SHA-256), instala las dependencias y protege `data/`. Además registra el enlace `tiktokpublisher://` que usa el botón de la página y crea el ícono del escritorio. Al terminar, abre el programa. La primera vez te guía para conectar TikTok, vincular WhatsApp con un QR y elegir el grupo.

### Linux (Debian 13, también Debian 12 / Ubuntu)

En la Terminal:

```bash
curl -fsSL https://raw.githubusercontent.com/NahimMora/tiktok-publisher/main/instalar.sh | bash
```

Instala en `~/PublicadorDeVideos` (cambiable con `TP_DEST`): herramientas básicas por `apt`, `uv` + Python 3.13, Google Chrome (paquete oficial; en ARM usa Chromium de Playwright), Node.js 24 verificado por SHA-256, el enlace `tiktokpublisher://` (`xdg-mime`) y el acceso en el menú/escritorio. Pide la contraseña solo para `apt`. Volver a ejecutarlo actualiza el código y conserva `data/`. Para cerrarlo: `./detener.sh`. Requiere sesión de escritorio (X11 o Wayland) porque la ventana de TikTok tiene que verse.

## Al publicar

- **Portada:** se elige el fotograma de **0:02** con el selector nativo de TikTok Studio; si no se puede, se sube ese mismo fotograma como imagen. Si tampoco, se publica con la portada automática y queda anotado.
- **Ritmo:** entre el comienzo de un video y el del siguiente pasan entre 1:30 y 2:30 al azar. Si publicar ya tarda eso, no se espera de más.
- **Tiempos:** cada publicación guarda cuánto tardó cada etapa (abrir TikTok, subir y su velocidad, portada y texto, procesamiento de TikTok). En *Publicados recientemente* se ve el desglose y si la demora vino de internet, de la computadora o de TikTok.
- **Quitados:** los videos que sacás de la lista quedan en *Quitados de la lista*, desde donde se pueden ver o devolver.

## Cómo funciona

```
Página (GitHub Pages) ──tiktokpublisher://open──▶ launcher.pyw
                                                     │ inicia si hace falta
                                                     ▼
                     ventana de Edge ◀──── backend en 127.0.0.1:8787 (FastAPI)
                                                     │                │
                                     worker de WhatsApp (Baileys)   TikTok Studio en Edge (Playwright)
```

- **Página**: `docs/`, HTML estático publicado en GitHub Pages. Solo tiene el botón y las instrucciones; no recibe datos.
- **launcher.pyw**: si el backend no está corriendo, lo inicia en segundo plano. Después pide un ticket de un solo uso y abre la interfaz en una ventana de Edge (`--app`).
- **Interfaz**: `ui/`, servida por el backend. La ventana recibe una cookie `HttpOnly` y `SameSite=Strict`. La API rechaza solicitudes de otros orígenes y otros `Host`, así que una web externa no puede usarla.
- **WhatsApp**: `whatsapp/worker.mjs`. Arranca solo si ya está vinculado. La primera búsqueda trae los últimos 30 videos; las siguientes, solo los posteriores a la marca `data/whatsapp-watermark.json`. Si WhatsApp desvincula el dispositivo, borra la sesión y vuelve a mostrar el QR.
- **Publicación**: `engine.py` abre una sola ventana de Edge para toda la tanda. Un video se marca como publicado solo cuando aparece en TikTok Studio con su descripción.

## Datos (`data/`, nunca se suben a GitHub)

| Archivo | Qué guarda |
| --- | --- |
| `publisher.sqlite3` | Historial de publicaciones (columna `media` = video de WhatsApp) |
| `whatsapp-inbox/<id>.ready` | Videos en la lista (`.sent` publicado, `.done` quitado) |
| `whatsapp-seen/` | Videos ya vistos: nunca se vuelven a descargar |
| `whatsapp-session/`, `profile/` | Sesiones de WhatsApp y de TikTok |
| `api-key` | Clave local. Si la borrás, se invalidan todas las ventanas abiertas |

## Desarrollo

```powershell
.\.venv\Scripts\python.exe -m unittest -v test_api test_whatsapp
.\.tools\node-v24.13.0-win-x64\node.exe --test whatsapp/
.\Stop.ps1    # cierra el backend y el worker
.\Start.ps1   # lo mismo que el ícono del escritorio
```

Variables útiles para pruebas: `TP_DATA` (otra carpeta de datos), `TP_PORT` (otro puerto) y `TP_NO_WORKER=1` (no arranca WhatsApp).

La API para scripts usa `Authorization: Bearer <data/api-key>`, sin cabecera `Origin`. Rutas principales: `GET /api/overview`, `POST /api/wa/refresh`, `POST /api/wa/batch` `{items:[{id,caption,force?}], privacy}`, `POST /api/wa/items/{id}/remove|published|caption`, `POST /api/wa/stop`, `POST /api/publish` (multipart, publicación individual).

## Límites conocidos

TikTok no tiene API pública de publicación para cuentas personales, así que el motor usa la web de TikTok Studio. Si TikTok cambia su página, puede fallar hasta que se actualice el motor; en ese caso los videos quedan en la lista con su aviso, sin perderse. Los riesgos y las pruebas originales están en [INVESTIGACION.md](INVESTIGACION.md).
