"use strict";

const local = "http://127.0.0.1:8787";
const labels = {
  unlinked: "Cuenta sin vincular", authenticating: "Autenticación en curso",
  connected: "Cuenta conectada", saved: "Sesión guardada", expired: "Sesión vencida",
  verification: "Verificación requerida", error: "Error",
  preparing: "Preparando archivo", validating: "Validando sesión", uploading: "Subiendo video",
  processing: "Procesando publicación", verifying: "Verificando resultado",
  published: "Publicado correctamente", pending: "Resultado pendiente de confirmación"
};
const $ = (id) => document.getElementById(id);
const compactDate = new Intl.DateTimeFormat("es-AR", {dateStyle: "short", timeStyle: "short"});
const pending = new Map();
let bridge = null;
let bridgeReady = false;
let selected = null;
let objectURL = null;
let canPublish = false;
let sending = false;
let paired = false;
let pairing = false;
let currentJob = null;
let lastPainted = "";

function call(path, options = {}) {
  return new Promise((resolve, reject) => {
    if (!bridgeReady || !bridge || bridge.closed) {
      reject(new Error("Abrí la ventana local desde Vincular esta PC."));
      return;
    }
    const id = crypto.randomUUID();
    const timeout = window.setTimeout(() => {
      pending.delete(id);
      reject(new Error("La conexión con la ventana local tardó demasiado."));
    }, options.upload ? 105000 : 8000);
    pending.set(id, {resolve, reject, timeout});
    bridge.postMessage({
      type:"publisher-request", id, path, method:options.method || "GET", upload:options.upload
    }, local);
  });
}

window.addEventListener("message", (event) => {
  if (!bridge || event.source !== bridge || event.origin !== local || !event.data) return;
  const {type, id, result, error} = event.data;
  if (type === "publisher-ready") {
    bridge.postMessage({type:"publisher-hello"}, local);
  } else if (type === "publisher-connected") {
    bridgeReady = true;
    pairing = false;
    $("pair").disabled = false;
    refresh();
  } else if (type === "publisher-response" && pending.has(id)) {
    const task = pending.get(id);
    pending.delete(id);
    window.clearTimeout(task.timeout);
    if (error) task.reject(new Error(typeof error === "string" ? error : "El backend rechazó la operación."));
    else task.resolve(result);
  }
});

function setBackend(online) {
  const badge = $("backend");
  badge.classList.toggle("online", online);
  badge.lastChild.textContent = online ? " Backend conectado" : " Backend desconectado";
}

function controls() {
  $("publish").disabled = !canPublish || !selected || sending || [...$("caption").value].length > 2200;
}

function progress(text, url) {
  $("progress").hidden = false;
  $("progress-text").textContent = text;
  $("result").hidden = !url;
  $("result-link").href = url || "#";
}

function statusText(item) {
  if (item.status === "error") return "Error de publicación";
  return labels[item.status] || item.status;
}

function paintHistory(history) {
  const version = JSON.stringify(history);
  if (version === lastPainted) return;
  lastPainted = version;
  const root = $("history");
  const open = new Set([...root.querySelectorAll("details[open]")].map((item) => item.dataset.id));
  root.replaceChildren();
  $("empty-history").textContent = "Todavía no hay publicaciones.";
  $("empty-history").hidden = history.length > 0;
  for (const item of history) {
    const details = document.createElement("details");
    details.dataset.id = item.id;
    details.open = open.has(item.id);
    const summary = document.createElement("summary");
    summary.textContent = compactDate.format(item.created * 1000) + " · " + item.filename + " · " + statusText(item);
    details.append(summary);
    const body = document.createElement("p");
    body.textContent = "@" + item.username + " · " + (item.privacy === "private" ? "Solo yo" : "Público")
      + (item.finished ? " · " + Math.round(item.finished - item.created) + " s" : "")
      + (item.caption ? "\n" + item.caption : "") + (item.error ? "\n" + item.error : "")
      + (item.video_id ? "\nID " + item.video_id : "");
    details.append(body);
    if (item.url) {
      const link = document.createElement("a");
      link.href = item.url;
      link.textContent = "Abrir video";
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      details.append(link);
    }
    root.append(details);
  }
}

async function refresh() {
  if (!bridgeReady || pairing) return;
  try {
    const data = await call("/api/status");
    const session = data.session;
    paired = true;
    setBackend(true);
    $("account").textContent = session.username ? "@" + session.username : labels[session.state];
    const avatar = $("avatar");
    const image = typeof session.avatar === "string" && session.avatar.startsWith("data:image/png;base64,");
    avatar.hidden = !image;
    if (image && avatar.getAttribute("src") !== session.avatar) avatar.src = session.avatar;
    if (!image) avatar.removeAttribute("src");
    $("hint").textContent = labels[session.state] + (session.message ? ". " + session.message : "");
    $("pair").hidden = true;
    $("connect").hidden = false;
    $("connect").disabled = data.busy;
    $("connect").textContent = session.username || session.state === "verification" ? "Reconectar" : "Conectar TikTok";
    $("logout").hidden = !session.username && !data.busy;
    $("logout").disabled = Boolean(data.job);
    canPublish = !data.busy && ["connected", "saved"].includes(session.state);
    currentJob ||= data.job;
    const history = await call("/api/history");
    paintHistory(history);
    const item = history.find((entry) => entry.id === currentJob);
    if (item) progress(statusText(item) + (item.error ? ". " + item.error : ""), item.url);
  } catch (error) {
    paired = false;
    canPublish = false;
    setBackend(false);
    $("pair").hidden = false;
    $("connect").hidden = true;
    $("logout").hidden = true;
    $("avatar").hidden = true;
    $("hint").textContent = "Comprobá que el backend esté iniciado y que la ventana local siga abierta.";
    $("history").replaceChildren();
    $("empty-history").hidden = false;
    $("empty-history").textContent = "Vinculá esta PC para consultar el historial.";
    lastPainted = "";
  }
  controls();
}

$("pair").addEventListener("click", () => {
  if (pairing) return;
  bridge = window.open(local + "/bridge", "publisherBridge", "popup,width=495,height=315");
  if (!bridge) {
    $("hint").textContent = "Habilitá la ventana emergente e intentá nuevamente.";
    return;
  }
  bridgeReady = false;
  pairing = true;
  $("hint").textContent = "Confirmá el aviso de Windows si aparece. Dejá abierta la ventana local.";
  const check = window.setInterval(() => {
    if (pairing && bridge.closed) {
      pairing = false;
      $("hint").textContent = "La ventana local se cerró. Verificá que el backend esté iniciado y volvé a vincular.";
    }
    if (!pairing) window.clearInterval(check);
  }, 500);
});

async function connectionAction(action) {
  if (!paired) return;
  $("connect").disabled = true;
  $("logout").disabled = true;
  try {
    await call("/api/session/" + action, {method:"POST"});
    await refresh();
  } catch (error) {
    $("hint").textContent = error.message;
  }
}

$("connect").addEventListener("click", () => connectionAction("login"));
$("logout").addEventListener("click", () => connectionAction("logout"));

function select(file) {
  if (objectURL) URL.revokeObjectURL(objectURL);
  selected = null;
  $("video").removeAttribute("src");
  $("video").load();
  $("preview").hidden = true;
  if (file && (!/\.mp4$/i.test(file.name) || file.size > 150 * 1024 * 1024)) {
    progress("Elegí un MP4 de hasta 150 MiB.");
  } else if (file) {
    selected = file;
    objectURL = URL.createObjectURL(file);
    $("video").src = objectURL;
    $("filename").textContent = file.name;
    $("metadata").textContent = (file.size / 1048576).toFixed(1) + " MiB";
    $("preview").hidden = false;
    $("progress").hidden = true;
    currentJob = null;
  }
  controls();
}

$("file").addEventListener("change", (event) => select(event.target.files[0]));
$("remove").addEventListener("click", () => {
  $("file").value = "";
  select(null);
});
for (const type of ["dragenter", "dragover", "dragleave", "drop"]) {
  $("drop").addEventListener(type, (event) => {
    event.preventDefault();
    $("drop").classList.toggle("drag", type === "dragenter" || type === "dragover");
    if (type === "drop") select(event.dataTransfer.files[0]);
  });
}
$("video").addEventListener("loadedmetadata", () => {
  const video = $("video");
  if (selected && Number.isFinite(video.duration)) {
    $("metadata").textContent += " · " + video.duration.toFixed(1) + " s · " + video.videoWidth + " × " + video.videoHeight;
  }
});
$("caption").addEventListener("input", () => {
  $("count").textContent = [...$("caption").value].length + " / 2200";
  controls();
});
$("copy").addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText($("result-link").href);
    $("copy").textContent = "Copiado";
  } catch {
    $("copy").textContent = "Abrí el video para copiar el enlace";
  }
});
$("publish-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if ($("publish").disabled) return;
  sending = true;
  controls();
  currentJob = null;
  const upload = {
    video:selected, caption:$("caption").value, privacy:$("privacy").value, idem:crypto.randomUUID()
  };
  progress("Preparando archivo y enviándolo al backend local.");
  try {
    const result = await call("/api/publish", {method:"POST", upload});
    currentJob = result.id;
    progress("Video recibido por el backend.");
  } catch (error) {
    progress(error.message + " Revisá el historial antes de repetir el envío.");
  } finally {
    sending = false;
    await refresh();
  }
});

async function poll() {
  await refresh();
  window.setTimeout(poll, currentJob ? 2500 : 5000);
}
poll();
