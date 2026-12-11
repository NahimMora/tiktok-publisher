"use strict";

const origin = document.body.dataset.origin;
const approve = document.getElementById("approve");
const status = document.getElementById("status");
const parentWindow = window.opener;
const routes = /^GET \/api\/(status|history|jobs\/[a-f0-9]{32})$|^POST \/api\/(session\/(login|logout)|publish)$/;
let key = localStorage.getItem("publisher-bridge");
let started = false;

function send(message) {
  parentWindow?.postMessage(message, origin);
}

async function authorize() {
  approve.disabled = true;
  status.textContent = "Aprobá el vínculo en el aviso de Windows.";
  try {
    const response = await fetch("/bridge/approve", {method: "POST", headers: {"X-Publisher-Bridge": "1"}});
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail);
    key = result.key;
    localStorage.setItem("publisher-bridge", key);
    ready();
  } catch (error) {
    status.textContent = error.message || "El vínculo fue rechazado.";
    approve.disabled = false;
  }
}

function ready() {
  approve.hidden = true;
  status.textContent = "PC vinculada. Volvé a la pestaña de TikTok Publisher y dejá esta ventana abierta.";
  send({type: "publisher-connected"});
}

approve.addEventListener("click", authorize);
window.addEventListener("message", async (event) => {
  if (event.source !== parentWindow || event.origin !== origin || !event.data) return;
  const {type, id, method, path, upload} = event.data;
  if (type === "publisher-hello") {
    if (key) ready();
    else if (!started) {
      started = true;
      authorize();
    }
    return;
  }
  if (type !== "publisher-request" || typeof id !== "string") return;
  if (!key || !routes.test(method + " " + path)) {
    send({type: "publisher-response", id, error: "Ruta local inválida o vínculo pendiente."});
    return;
  }
  try {
    const headers = {"X-Publisher-Bridge": "1", Authorization: "Bearer " + key};
    let body;
    if (path === "/api/publish") {
      if (!(upload?.video instanceof File)) throw new Error("Elegí un video para publicar.");
      body = new FormData();
      body.append("video", upload.video);
      body.append("caption", upload.caption);
      body.append("privacy", upload.privacy);
      headers["Idempotency-Key"] = upload.idem;
    }
    const response = await fetch(path, {
      method, body, headers, credentials: "same-origin", redirect: "error",
      signal: AbortSignal.timeout(upload ? 100000 : 6000)
    });
    const result = await response.json();
    if (response.status === 401) {
      key = null;
      localStorage.removeItem("publisher-bridge");
      status.textContent = "El vínculo caducó. Aprobalo nuevamente.";
      approve.hidden = false;
      approve.disabled = false;
    }
    send({type: "publisher-response", id, result, error: response.ok ? null : result.detail});
  } catch (error) {
    send({type: "publisher-response", id, error: error.message});
  }
});
send({type: "publisher-ready"});
