# TikTok Publisher

Aplicación personal para Windows con un backend que escucha en `127.0.0.1:8787`. La interfaz funciona en la PC y se puede desplegar como sitio privado en ChatGPT Sites. Una ventana local recibe el MP4 de la pestaña del sitio y lo envía al backend de esa PC. El motor utiliza la interfaz de TikTok Studio en una ventana de Microsoft Edge con perfil dedicado. El historial vive en SQLite.

Para desplegar tu propia interfaz en ChatGPT Sites, publica los archivos de `site/dist` como sitio privado. Define `PUBLISHER_SITE_ORIGIN` con ese origen en PowerShell antes de ejecutar `Start.ps1`. El backend sigue escuchando en esta PC.

## Instalar e iniciar

Requiere Windows, Microsoft Edge, Python 3.13 y `uv` disponibles para el usuario. Desde este directorio:

```powershell
.\Install.ps1
.\Start.ps1
```

La instalación prepara `.venv`, instala las versiones de `requirements.txt` y restringe el acceso a `data` al usuario de Windows y a SYSTEM. El puerto debe estar disponible. `Start.ps1` deja el backend en segundo plano. Después de reiniciar la PC, ejecutá `Start.ps1` de nuevo desde tu sesión de Windows. Para detenerlo, ejecutá `Stop.ps1`. Si hay una operación en curso, esperá su resultado o cerrá la ventana de inicio de sesión.

## Usar el sitio

1. Abri la interfaz local en http://127.0.0.1:8787 desde Microsoft Edge.
2. Pulsá **Vincular esta PC** y aprobá el aviso de Windows la primera vez. Dejá abierta la pequeña ventana local mientras uses el sitio. Si el navegador bloquea la ventana emergente, habilitala para este sitio.
3. Pulsá **Conectar TikTok**. Iniciá sesión directamente en la ventana de TikTok y completá cualquier verificación allí. La ventana se cierra al detectar la cuenta. El nombre de usuario debe aparecer en el sitio.
4. Seleccioná un MP4 de hasta 150 MiB, ingresá la descripción y elegí la privacidad. **Solo yo** es el valor inicial. El archivo se transfiere al pulsar **Publicar en TikTok**.
5. Consultá el estado y el historial. **Resultado pendiente de confirmación** requiere comprobar el video en TikTok Studio antes de repetir el envío. El backend registra el resultado como **Publicado correctamente** al encontrar un enlace nuevo de la cuenta y comprobar la descripción publicada.

Después de reiniciar el backend, **Sesión guardada** indica que el perfil local se conservó. El motor vuelve a validar la cuenta al intentar publicar. Usá **Reconectar** cuando TikTok pida un nuevo inicio de sesión. **Cerrar sesión** elimina el perfil dedicado y el vínculo de cuenta en este backend. Podés revocar la sesión emitida desde la configuración de seguridad de TikTok si necesitás invalidarla del lado de TikTok.

## API HTTP

Base `http://127.0.0.1:8787`. Para integraciones locales, leé el secreto en `data/api-key` y envialo mediante `Authorization: Bearer …`. Las integraciones deben mantener el secreto local. La ventana local usa una credencial de API diferente y acepta mensajes solo de la pestaña del sitio que la abrió. La API de apagado acepta únicamente la clave local. Usá `127.0.0.1` como host literal.

| Método y ruta | Respuesta |
| --- | --- |
| `GET /health` | Disponibilidad del servicio. Acceso sin clave. |
| `GET /api/status`, `GET /api/session/status` | Estado de sesión, actividad y trabajo actual. |
| `POST /api/session/login` | Inicia una ventana de autenticación. Devuelve 202. |
| `GET /api/session/login/status` | Consulta el estado de autenticación. |
| `POST /api/session/logout` | Retira el perfil local de TikTok. |
| `POST /api/publish` | Recibe el MP4 y devuelve 202 con `id`. |
| `GET /api/jobs/{id}` | Obtiene etapa, fecha, resultado, URL y error. |
| `GET /api/history` | Últimos 100 trabajos, ordenados por fecha. |

`POST /api/publish` acepta multipart con `video`, `caption` y `privacy` (`private` o `public`). El cliente debe enviar `Content-Length`. Un `Idempotency-Key` opcional de hasta 100 caracteres devuelve el mismo trabajo si se repite después de ser aceptado. Reutilizá el identificador para el mismo intento. El backend también deduplica archivo, descripción, privacidad y cuenta para resultados activos, publicados o inciertos. Una operación de autenticación o publicación ocupa el motor. El servidor responde 409 si existe otra operación incompatible.

### curl en PowerShell

```powershell
$publisherKey = Get-Content -Raw data/api-key
curl.exe -fsS http://127.0.0.1:8787/api/status -H "Authorization: Bearer $publisherKey"
curl.exe -fsS http://127.0.0.1:8787/api/publish -H "Authorization: Bearer $publisherKey" `
  -H "Idempotency-Key: $([guid]::NewGuid())" -F "video=@clip.mp4;type=video/mp4" `
  --form-string "caption=Salta 🎬 #Argentina" -F "privacy=private"
```

### Python con requests

```python
from pathlib import Path
from uuid import uuid4
import requests

base = "http://127.0.0.1:8787"
headers = {"Authorization": "Bearer " + Path("data/api-key").read_text().strip()}
with Path("clip.mp4").open("rb") as video:
    result = requests.post(
        base + "/api/publish",
        headers={**headers, "Idempotency-Key": str(uuid4())},
        files={"video": ("clip.mp4", video, "video/mp4")},
        data={"caption": "Salta 🎬 #Argentina", "privacy": "private"},
        timeout=100,
    )
result.raise_for_status()
job = requests.get(base + "/api/jobs/" + result.json()["id"], headers=headers, timeout=5)
job.raise_for_status()
print(job.json())
```

### Node.js 22+

```javascript
import { openAsBlob, readFile } from "node:fs";
import { randomUUID } from "node:crypto";

const base = "http://127.0.0.1:8787";
const key = (await readFile("data/api-key", "utf8")).trim();
const auth = { Authorization: "Bearer " + key };
const body = new FormData();
body.append("video", await openAsBlob("clip.mp4", { type: "video/mp4" }), "clip.mp4");
body.append("caption", "Salta 🎬 #Argentina");
body.append("privacy", "private");
const result = await fetch(base + "/api/publish", {
  method: "POST", headers: { ...auth, "Idempotency-Key": randomUUID() }, body,
  signal: AbortSignal.timeout(100000),
});
if (!result.ok) throw new Error(await result.text());
const { id } = await result.json();
const job = await fetch(base + "/api/jobs/" + id, { headers: auth, signal: AbortSignal.timeout(5000) });
if (!job.ok) throw new Error(await job.text());
console.log(await job.json());
```

## Persistencia y recuperación

- `data/profile` contiene el perfil dedicado de Edge. `data/account` identifica la cuenta vinculada. `data/publisher.sqlite3` contiene el historial.
- `data/staging` solo guarda el MP4 temporal. Los videos originales permanecen en su ubicación. Si el servicio se interrumpe, el próximo inicio limpia los temporales y conserva como pendientes los trabajos que llegaron al envío final.
- El vínculo del navegador se conserva cuando reinicia el backend, siempre que se mantengan `data/api-key` y los datos del sitio en Edge. Para revocar todos los vínculos y tokens locales, detené el servicio, eliminá `data/api-key` y volvé a iniciarlo. El backend genera otra clave. Luego repetí **Vincular esta PC**.
- `data/backend.log` contiene el diagnóstico de arranque. Los logs de acceso HTTP están desactivados.

## Publicar desde WhatsApp

El puente usa Baileys como dispositivo vinculado separado. El backend de TikTok debe estar iniciado y con su sesión conectada o guardada. Desde el directorio del proyecto, ejecutá `.\Start-WhatsApp.ps1` y, cuando aparezca el QR, escanealo en WhatsApp desde **Dispositivos vinculados**. Mantené abierta esa consola. Para detener el puente usá **Ctrl+C**. Después de reiniciar la PC, ejecutá `.\Start.ps1` y `.\Start-WhatsApp.ps1`. WhatsApp volverá a pedir el QR si ya no acepta la sesión vinculada.

Mandá un MP4 al chat **Mensaje a ti mismo** con la descripción en el mismo mensaje. El puente acepta videos MP4 de hasta 150 MiB que hayas enviado desde tu cuenta a ese chat. Cada mensaje aceptado entra a la cola de la misma API que usa el sitio y se publica automáticamente cuando haya una sesión disponible. El estado y el resultado aparecen en el historial de Sites. El puente procesa solo entregas en vivo; los mensajes anteriores a su conexión no entran al publicador.

El modo inicial es **Solo yo**. Para autorizar publicaciones públicas automáticas, creá `data/whatsapp.json` con `{"privacy":"public"}` y reiniciá el puente. La sesión de este dispositivo vinculado queda en `data/whatsapp-session`. La cola local elimina el MP4 de WhatsApp cuando el backend acepta el trabajo. Si el envío a la API resulta incierto, usa la misma clave hasta cuatro veces y conserva en un estado de pausa los archivos que requieran intervención.

Usa Node.js 22 o superior y npm para el puente. Si hace falta instalar sus dependencias, ejecutá `.\Install-WhatsApp.ps1`. La prueba de selección de mensajes, carga multipart, cola e idempotencia se ejecuta con `.node --test whatsapp/inbox.test.mjs`. [Guía de Baileys](https://github.com/WhiskeySockets/docs/blob/main/quickstart.mdx).

## Verificación y alcance

Ejecutá `.\.venv\Scripts\python.exe -m unittest -v test_api` para la prueba local de HTTP, autorización, vínculo, carga, historial, limpieza e idempotencia con un motor de prueba. La comprobación con una cuenta real y las mediciones se detallan en [Investigación y pruebas](INVESTIGACION.md).

La interfaz se adapta al tamaño de pantalla. Con el backend en una PC Windows, un teléfono distinto carece de la ruta de red al servicio local. Tampoco hay medición del porcentaje de subida hacia TikTok Studio en esta implementación. El motor muestra etapas, y deja pendientes los resultados para los que no puede asociar un enlace confirmado. La sesión, el selector de privacidad y la detección de resultados dependen de la interfaz que entregue TikTok a esta cuenta.
