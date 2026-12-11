# Investigación y validación

> **Nota (dic 2026):** la arquitectura con ChatGPT Sites y ventana puente que se describe abajo fue reemplazada. Ahora la interfaz la sirve el backend local y la página de GitHub Pages solo la abre con `tiktokpublisher://`. Ver el README.

Pruebas ejecutadas en Windows el 11 de diciembre de 2026. Los resultados de código y de laboratorio no acreditan publicaciones aceptadas en TikTok, elegibilidad de cuentas argentinas ni estabilidad a futuro.

## Comparativa

Se consultaron GitHub, PyPI y npm, se descargaron ocho revisiones de GitHub y se revisaron sus módulos de publicación, autenticación, dependencias y conexiones. El paquete `autotok` de npm declara el mismo repositorio que el de PyPI. El código Go también pertenece a ese repositorio. Los resultados de npm que remiten a una API comercial, reproducen videos o consultan datos no se incluyeron como motores. No se encontró un candidato Rust verificable en esta búsqueda. [Autotok en PyPI](https://pypi.org/project/autotok/) · [Autotok en npm](https://www.npmjs.com/package/autotok).

| Repositorio y revisión | Motor, autenticación y dependencias revisadas | Resultado de la evaluación |
| --- | --- | --- |
| [makiisthenes/TiktokAutoUploader](https://github.com/makiisthenes/TiktokAutoUploader), `9f55343`, 08 dic 2026, AGPL-3.0 | HTTP con Python, TypeScript o Go, navegador para autenticación y firmas de solicitudes, persistencia de cuentas y opciones de navegador remoto o proxy. Python usa requests, firma AWS y Playwright. | Pasaron 24 pruebas Python upstream con tráfico simulado. La ruta revisada depende de firmas de solicitudes internas y contempla configuración de navegador que altera señales de automatización. No seleccionado. |
| [chz-dev/tiktok-upload](https://github.com/chz-dev/tiktok-upload), `23fedbf`, 25 ene 2025, GPL-3.0 | Rama del motor histórico. Requests, componentes JavaScript de firma y Selenium en dependencias. | Comparación de código y dependencias. Duplica el enfoque de las ramas históricas y tiene la revisión más antigua del grupo. |
| [ugurhss/AutoUploader](https://github.com/ugurhss/AutoUploader), `73475db`, 09 may 2026, MIT en esta revisión | GitHub identifica un fork de makiisthenes. Cliente HTTP con firma, Selenium y aplicación web adicional. | Comparación de código. La interfaz y sus dependencias no resuelven el requisito de evitar la reproducción de firmas ni aportan prueba regional independiente. |
| [xtea/auto-tiktok](https://github.com/xtea/auto-tiktok), `e31a280`, 22 abr 2026, MIT | Wrapper de `tiktok-uploader`, Playwright, archivo de cookies exportadas y parches orientados a macOS. | El CLI invoca la publicación del motor subyacente. Comparte su dependencia y el usuario tendría que exportar sesión. |
| [Dan-Kert/tiktok-video-uploader](https://github.com/Dan-Kert/tiktok-video-uploader), `aeb1d8d`, 19 oct 2026, MIT | Playwright, Pydantic, configuración TOML. Incluye manejo de visibilidad y estados de carga conocidos. Sus opciones incluyen credenciales o cookies y configuración de user agent distinta del navegador real. | Dos pruebas upstream del cliente pasaron en un entorno separado. El flujo upstream acepta señales visuales o navegación a la gestión de contenido y, por sí solo, no acreditó ID de video. [Paquete de PyPI](https://pypi.org/project/tiktok-video-uploader/). |
| [haziq-exe/TikTokAutoUploader](https://github.com/haziq-exe/TikTokAutoUploader), `470888f`, 06 jul 2026, MIT | Scripts de navegador, login, VPN, avisos de Telegram y resolución automática de CAPTCHA. | Se verificó la presencia de estas funciones y se descartó sin ejecutar. |
| [wkaisertexas/tiktok-uploader](https://github.com/wkaisertexas/tiktok-uploader), `1cea92d`, 11 feb 2026, MIT | Playwright con Pydantic y configuración TOML. Maneja carga y privacidad en Studio. Incluye varios modos de credenciales, proxies opcionales y ajustes del contexto del navegador. | Dos pruebas upstream del cliente pasaron en un entorno separado. Dan-Kert comparte una estructura y selectores cercanos, y xtea utiliza esta librería directamente. [Paquete de PyPI](https://pypi.org/project/tiktok-uploader/). |
| [lZXGl/tiktok-auto-uploader](https://github.com/lZXGl/tiktok-auto-uploader), `a9f6ed8`, 24 sep 2026, MIT | Playwright y perfil persistente. El login requiere confirmación en terminal. El navegador se configura para ocultar una señal de automatización y el CLI puede mover originales. | La lectura del código acredita el flujo de interfaz Studio y las razones de descarte. |

Los tests de cliente upstream ejercitan código local. Para las alternativas descartadas quedaron sin medir inicio de sesión, publicación, duración, URL, estabilidad, CPU, RAM y funcionamiento con una cuenta argentina. Las fechas identifican commits descargados. La auditoría cubrió las rutas de sesión y publicación y los manifiestos relevantes. Quedaron fuera las dependencias transitivas que esas rutas no utilizan directamente.

## Motor de la aplicación

El único motor en ejecución es un adaptador de Playwright para la interfaz web de TikTok Studio, con Edge visible y perfil persistente. Se eligió por permitir el inicio manual legítimo y el aislamiento de sesión sin importar cookies ni reproducir firmas. La publicación pública se comprobó con la cuenta vinculada. Las revisiones y dependencias de las alternativas quedan registradas en este informe. El motor de producción depende de Playwright, además de las dependencias HTTP de la aplicación.

El motor se abre bajo demanda y cierra al finalizar. Para marcar una publicación como confirmada busca un enlace nuevo de la cuenta en Studio y verifica su descripción. Un cambio de selectores, una revisión de contenido o la falta de un enlace para videos privados puede producir un estado pendiente. Los desafíos de login se completan en la ventana legítima. Si aparece un bloqueo durante la publicación, el trabajo se detiene.

## Capacidad de Sites y comunicación

Sites registró y desplegó un sitio con acceso del propietario. Sirve HTML, CSS y JavaScript. El documento de capacidades local de Sites también describe Workers con 128 MB y salida HTTP, secretos de entorno y almacenamiento opcional. Un Worker no controla Edge en la PC ni llega al loopback de Windows. Los límites de solicitud de Workers dependen del plan y el despliegue usa el sitio como frontend estático. El historial, los secretos y los MP4 se gestionan en Windows. [Límites de Workers](https://developers.cloudflare.com/workers/platform/limits/).

La primera prueba en el sitio publicado cargó el frontend, pero Edge rechazó las solicitudes de red desde el origen web al loopback. La arquitectura revisada abre una ventana local en otra superficie del navegador. El Site y esa ventana se autentican mediante su relación de apertura y sus orígenes exactos. La ventana usa su propio origen para HTTP y conserva la credencial local tras aprobación en Windows. El backend no escucha en la LAN. [Acceso a red local en Chromium](https://developer.chrome.com/docs/modern-web-guidance/guides/security/local-network-access).

El diseño se adapta a pantallas móviles. Con una PC como backend, un teléfono distinto no puede usar su propia dirección `127.0.0.1` para comunicarse con esa PC. Alcanzar el backend desde otro dispositivo requeriría un canal adicional, por ejemplo HTTPS en una LAN con identidad explícita o un relay de salida con autorización en ambos extremos. Esto requeriría acordar la arquitectura y comprobar compatibilidad antes de habilitarlo.

## Pruebas y recursos

- `test_api.py` levantó un servidor HTTP aislado, usando una base temporal, un motor de prueba y una confirmación de escritorio de prueba. Pasaron autenticación por origen de la ventana, rechazo de una llamada sin clave, vínculo, carga multipart, rechazo de MP4 inválido, preservación de tildes, emojis y hashtags, estado pendiente, deduplicación, historial, limpieza y desconexión.
- Playwright abrió TikTok en Edge con un perfil descartable y recibió HTTP 200 para la URL de inicio de sesión. Se llegó a la página de login sin conectar una cuenta.
- El sitio fue desplegado en modo privado. Un visitante sin autenticación recibió HTTP 401 y una prueba con autorización de servicio de Sites recibió HTTP 200 y comprobó que se ejecuta el frontend.
- Una segunda comprobación en Edge abrió el sitio desplegado, usó una autorización local de prueba en el perfil desechable y cruzó la ventana local real. La interfaz mostró el backend conectado, habilitó **Conectar TikTok** y leyó el historial real. El aviso de Windows queda para la comprobación del titular.
- Otra prueba en Edge abrió el sitio desplegado y dirigió las llamadas de la ventana local exclusivamente a la API aislada. El navegador generó un MP4 técnico de 180 × 320 para la prueba y mostró sus metadatos. El motor de prueba recibió la descripción exacta con tilde, emoji y hashtag y recibió la opción privada. La interfaz consultó al backend y mostró el resultado pendiente y el historial.
- El titular conectó su cuenta e inició una publicación pública desde el sitio. El primer trabajo terminó a los 143 s con un error previo al clic final de **Publicar**. La sesión guardada se reutilizó tras reiniciar el backend. La comprobación en Studio mostró que el selector de archivo podía aparecer tarde y que la página registraba un error de JavaScript. La causa exacta del fallo inicial sigue sin determinarse.
- En el reintento autorizado se publicó un video de 37 s y 720 × 1280. El backend llegó a verificación y terminó en pendiente a los 111 s. Tras localizar el video nuevo en Studio se comprobó que la descripción inicial era incorrecta. Se editó el mismo post en TikTok Studio mediante teclado y se verificó como visitante, con una página nueva, que la descripción completa coincidía con el original y que el video era público. Se registró el enlace confirmado en la API. La publicación privada sigue pendiente. [Video publicado](https://www.tiktok.com/@holasalta/video/7717901884048100629).
- Baileys 7.2.0 quedó instalado localmente en el proyecto. Pasaron dos pruebas de selección de mensajes y cola con una API aislada. La auditoría del registro npm informó cero vulnerabilidades conocidas entre las 62 dependencias de ejecución. La conexión de WhatsApp y el flujo real desde el teléfono quedan pendientes del vínculo por QR. [Guía de Baileys](https://github.com/WhiskeySockets/docs/blob/main/quickstart.mdx).

| Medición en esta PC | RAM residente | RAM privada | CPU |
| --- | --- | --- | --- |
| Backend en reposo, dos muestras | 5,07 a 18,66 MiB | 40,70 a 42,51 MiB | 0,0156 a 0,0313 s en 5 s |
| Edge visible en login, siete procesos del perfil de prueba | 425,70 MiB sumados, con posibles páginas compartidas | 384,93 MiB | 0,75 s en 5 s |
| Trabajo real, backend | 16,0 MiB | 45,4 MiB | Sin muestra |
| Trabajo real, Edge, once procesos del perfil dedicado | 566,5 MiB sumados, con posibles páginas compartidas | 1.167,4 MiB | Sin muestra |

El entorno virtual ocupó 117,60 MiB. El perfil de Edge de prueba ocupó 21,81 MiB después de una apertura del login. La medición del navegador excluye otros perfiles de Edge de la PC. La herramienta de ejecución bloqueó la limpieza recursiva de `.tools` y `.uv-cache`. El Node.js portátil de `.tools` ahora ejecuta el puente de WhatsApp. La caché de instalación permanece local al proyecto.

## Riesgos observados

El acceso es sensible a cookies vencidas, cambios en el DOM y restricciones por cuenta o región. El uso de Studio mediante automatización puede quedar sujeto a las condiciones de TikTok y a restricciones de la cuenta. Las condiciones aplicables a una cuenta argentina no se pudieron verificar con la referencia legal bloqueada durante la consulta. [Centro de ayuda de TikTok](https://support.tiktok.com/).
