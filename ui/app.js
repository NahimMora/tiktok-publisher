"use strict";

const $ = (id) => document.getElementById(id);
const when = new Intl.DateTimeFormat("es-AR", {day: "numeric", month: "short", hour: "2-digit", minute: "2-digit"});
const STAGES = {
  preparing: "Preparando el video…", validating: "Revisando la cuenta de TikTok…",
  uploading: "Subiendo el video…", processing: "TikTok está procesando el video…",
  verifying: "Comprobando que quedó publicado…",
};
const store = {
  get(key, fallback) { try { return JSON.parse(localStorage.getItem(key)) ?? fallback; } catch { return fallback; } },
  set(key, value) { try { localStorage.setItem(key, JSON.stringify(value)); } catch { /* sin espacio */ } },
};

let data = null;
let polling = null;
let changingGroup = false;
let autoFetched = false;
let autoStarted = false;
let pendingImport = null;
let acting = false;
const cards = new Map();
const drafts = new Map();
const saveTimers = new Map();
const excluded = new Set(store.get("tp-excluded", []));
let bannerDismissed = store.get("tp-banner-dismissed", 0);

// ---------- comunicación con el programa ----------

async function api(path, options = {}) {
  const init = {method: options.method || "GET", credentials: "same-origin", headers: {}};
  if (options.body !== undefined) {
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(options.body);
  }
  let response;
  try {
    response = await fetch(path, {...init, signal: AbortSignal.timeout(15000)});
  } catch {
    throw Object.assign(new Error("El programa no responde."), {offline: true});
  }
  let result = null;
  try { result = await response.json(); } catch { /* sin cuerpo */ }
  if (response.status === 401) {
    throw Object.assign(new Error("Abrí el programa desde el ícono del escritorio."), {locked: true});
  }
  if (!response.ok) {
    const detail = result?.detail;
    throw new Error(typeof detail === "string" ? detail : "No se pudo completar. Probá de nuevo.");
  }
  return result;
}

let toastTimer;
function toast(message, ms = 5000) {
  const box = $("toast");
  box.textContent = message;
  box.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { box.hidden = true; }, ms);
}

async function act(fn) {
  if (acting) return;
  acting = true;
  try {
    await fn();
  } catch (error) {
    toast(error.message);
  } finally {
    acting = false;
    await refresh();
  }
}

// ---------- ciclo de actualización ----------

async function refresh() {
  clearTimeout(polling);
  try {
    data = await api("/api/overview");
    $("offline").hidden = true;
    render();
    await automatic();
  } catch (error) {
    if (error.offline || error.locked) {
      $("offline").hidden = false;
      $("offline").querySelector("p").textContent = error.locked
        ? "Esta ventana perdió el permiso. Cerrala y abrí el programa desde el ícono Publicador de videos del escritorio."
        : "Puede que se haya cerrado. Abrilo de nuevo desde el ícono Publicador de videos del escritorio.";
      for (const id of ["setup", "queue", "actionbar", "history", "removed"]) $(id).hidden = true;
    }
  }
  const busy = data && (data.wa.batch.active || data.busy || ["waiting", "reading", "saving"].includes(data.wa.importing?.state)
    || data.wa.connection === "connecting");
  polling = setTimeout(refresh, busy ? 1500 : 4000);
}

async function automatic() {
  const wa = data.wa;
  // WhatsApp vinculado pero apagado: encenderlo solo, una vez.
  if (wa.linked && wa.connection === "closed" && !autoStarted) {
    autoStarted = true;
    try { await api("/api/wa/start", {method: "POST"}); } catch (error) { toast(error.message); }
  }
  // Al abrir la ventana: buscar videos nuevos solo, una vez.
  if (!autoFetched && wa.group && wa.connection === "open" && !wa.batch.active) {
    autoFetched = true;
    try {
      const result = await api("/api/wa/refresh", {method: "POST"});
      pendingImport = {id: result.importId, quiet: true};
    } catch { /* se puede volver a intentar con el botón */ }
  }
}

// ---------- dibujo ----------

function browser() { return data?.browser || "Edge"; }

function tiktokReady() { return ["connected", "saved"].includes(data.session.state); }

function render() {
  const {session, wa} = data;
  const tiktokOk = tiktokReady();
  const waOk = wa.linked && wa.connection !== "loggedOut";
  const groupOk = Boolean(wa.group) && !changingGroup;
  const ready = tiktokOk && waOk && groupOk;

  // Indicadores de arriba
  setPill("pill-tiktok", tiktokOk ? "on" : session.state === "authenticating" ? "wait" : "off",
    tiktokOk ? "TikTok · @" + session.username : session.state === "authenticating" ? "TikTok · conectando…" : "TikTok sin conectar");
  setPill("pill-wa", wa.connection === "open" ? "on" : waOk ? "wait" : "off",
    wa.connection === "open" ? "WhatsApp · " + (wa.groupName || "conectado")
      : waOk ? "WhatsApp · conectando…" : "WhatsApp sin vincular");

  for (const node of document.querySelectorAll(".browser-name")) node.textContent = browser();

  // Pasos
  $("setup").hidden = ready;
  renderTikTokStep(session, tiktokOk);
  renderWhatsAppStep(wa, tiktokOk, waOk);
  renderGroupStep(wa, waOk, groupOk);

  // Cola
  $("queue").hidden = !wa.group || changingGroup;
  if (!$("queue").hidden) renderQueue(wa, tiktokOk);
  $("actionbar").hidden = $("queue").hidden || !wa.items.length;
  renderHistory();
  renderRemoved();
}

function setPill(id, kind, text) {
  const pill = $(id);
  pill.className = "pill " + kind;
  pill.querySelector(".pill-text").textContent = text;
  pill.title = text;
}

function renderTikTokStep(session, ok) {
  const step = $("step-tiktok");
  step.classList.toggle("done", ok);
  const button = $("tiktok-connect");
  const text = $("tiktok-text");
  if (ok) {
    text.textContent = "Conectada como @" + session.username + ".";
  } else if (session.state === "authenticating") {
    text.textContent = "Se abrió una ventana de " + browser() + " con TikTok. Iniciá sesión ahí; cuando termines, se cierra sola.";
    button.disabled = true;
    button.textContent = "Esperando que inicies sesión…";
  } else if (session.state === "verification") {
    text.textContent = (session.message || "TikTok pide una verificación.") + "";
    button.disabled = data.busy;
    button.textContent = "Conectar TikTok";
  } else {
    text.textContent = session.state === "expired" || session.state === "error"
      ? (session.message || "Hay que volver a conectar TikTok.")
      : "Se abre una ventana de " + browser() + " con TikTok. Iniciá sesión ahí como siempre; cuando termines, se cierra sola.";
    button.disabled = data.busy;
    button.textContent = "Conectar TikTok";
  }
}

function renderWhatsAppStep(wa, tiktokOk, ok) {
  const step = $("step-wa");
  step.classList.toggle("done", ok);
  const button = $("wa-connect");
  const text = $("wa-text");
  $("qr").hidden = ok || !wa.qr;
  if (wa.qr && $("qr-img").getAttribute("src") !== wa.qr) $("qr-img").src = wa.qr;
  if (ok) {
    text.textContent = wa.connection === "open" ? "WhatsApp está vinculado." : "WhatsApp está vinculado. Conectando…";
  } else if (wa.qr) {
    text.textContent = "Escaneá este código con el celular. Si se vence, aparece uno nuevo solo.";
    button.hidden = true;
  } else if (wa.connection === "connecting") {
    text.textContent = "Preparando el código…";
    button.hidden = true;
  } else {
    text.textContent = wa.connection === "loggedOut"
      ? "WhatsApp cerró la vinculación de esta computadora. Volvé a escanear el código."
      : "Vas a escanear un código con el celular, igual que en WhatsApp Web.";
    button.hidden = false;
  }
}

function renderGroupStep(wa, waOk, groupOk) {
  const step = $("step-group");
  step.classList.toggle("done", groupOk);
  step.classList.toggle("locked", !waOk);
  const text = $("group-text");
  const select = $("group-select");
  const open = wa.connection === "open";
  $("group-row").hidden = groupOk || !open;
  if (groupOk) text.textContent = "Grupo: " + (wa.groupName || "elegido") + ".";
  else if (!waOk) text.textContent = "Primero vinculá WhatsApp.";
  else if (!open) text.textContent = "Conectando con WhatsApp para traer tus grupos…";
  else text.textContent = "Elegí el grupo donde te mandan los videos.";
  const key = JSON.stringify(wa.groups);
  if (select.dataset.key !== key) {
    const previous = select.value || wa.group || "";
    select.dataset.key = key;
    select.replaceChildren(new Option("Elegí un grupo…", ""), ...wa.groups.map((g) => new Option(g.name, g.id)));
    select.value = wa.groups.some((g) => g.id === previous) ? previous : "";
  }
  $("group-save").disabled = !select.value;
  $("group-cancel").hidden = !(changingGroup && wa.group);
}

function renderQueue(wa, tiktokOk) {
  const batch = wa.batch;
  const items = wa.items;
  const importing = wa.importing;
  const searching = ["waiting", "reading", "saving"].includes(importing?.state);
  const locked = batch.active;

  $("queue-sub").textContent = items.length
    ? "Revisá los videos y sus descripciones. Los que estén tildados se publican en este orden."
    : "Grupo: " + (wa.groupName || "elegido") + ".";
  const fetchButton = $("fetch");
  fetchButton.disabled = searching || locked || wa.connection !== "open";
  fetchButton.querySelector("span").textContent = searching ? "Buscando…" : "Buscar videos nuevos";

  renderBanner(wa, importing, searching);
  announceImport(importing);

  $("empty").hidden = items.length > 0;
  if (!items.length) {
    $("empty-title").textContent = searching ? "Buscando videos en el grupo…" : "No hay videos para publicar";
    $("empty-text").innerHTML = searching
      ? "Esto puede tardar un minuto."
      : wa.connection === "open"
        ? "Cuando lleguen videos nuevos al grupo, tocá <b>Buscar videos nuevos</b>."
        : "Esperando a que WhatsApp se conecte…";
  }

  // Tarjetas: se actualizan sin recrearse (así no se cortan los videos).
  const present = new Set(items.map((item) => item.id));
  for (const [id, card] of cards) {
    if (!present.has(id)) {
      cards.delete(id);
      card.classList.add("leaving");
      setTimeout(() => card.remove(), 380);
    }
  }
  for (const id of [...excluded]) if (!present.has(id)) excluded.delete(id);
  store.set("tp-excluded", [...excluded]);

  const grid = $("grid");
  let order = 0;
  let ready = 0;
  let missing = 0;
  for (const item of items) {
    let card = cards.get(item.id);
    if (!card) {
      card = createCard(item);
      cards.set(item.id, card);
    }
    grid.append(card); // mantiene el orden
    const caption = drafts.get(item.id) ?? item.caption;
    const publishable = ["queued", "failed"].includes(item.status);
    const included = publishable && !excluded.has(item.id);
    const hasText = caption.trim().length > 0;
    if (included && hasText) ready += 1;
    if (included && !hasText) missing += 1;
    updateCard(card, item, {caption, included, hasText, locked, current: batch.current === item.id,
      order: included && hasText ? ++order : null});
  }

  const button = $("publish");
  button.textContent = ready === 0 ? "Publicar" : ready === 1 ? "Publicar 1 video" : "Publicar " + ready + " videos";
  button.disabled = !ready || locked || !tiktokOk || data.busy;
  const note = $("go-note");
  if (locked) note.textContent = "Publicando…";
  else if (!tiktokOk) note.textContent = "Conectá TikTok para poder publicar.";
  else if (!ready && !missing) note.textContent = "Tildá al menos un video para publicar.";
  else if (missing) note.textContent = missing === 1 ? "1 video no tiene descripción." : missing + " videos no tienen descripción.";
  else note.textContent = "";
  for (const input of document.querySelectorAll('input[name="privacy"]')) input.disabled = locked;
}

function renderBanner(wa, importing, searching) {
  const batch = wa.batch;
  const banner = $("banner");
  const show = (kind, title, text, {spin = false, progress = null, stop = false, close = false} = {}) => {
    banner.hidden = false;
    banner.className = "banner " + kind;
    $("banner-title").textContent = title;
    $("banner-text").textContent = text;
    $("banner-spinner").hidden = !spin;
    $("banner-bar").hidden = progress === null;
    if (progress !== null) $("banner-bar").firstElementChild.style.width = Math.round(progress * 100) + "%";
    $("batch-stop").hidden = !stop;
    $("banner-close").hidden = !close;
  };
  if (batch.active && batch.waiting_until) {
    const left = Math.max(0, Math.round(batch.waiting_until - Date.now() / 1000));
    show("", "Pausa entre videos · " + batch.finished + " de " + batch.total + " listos",
      batch.stop ? "Se va a frenar acá."
        : "El próximo empieza en " + clock(left) + ". Cada pausa dura distinto (entre 1:30 y 2:30 por video) para que TikTok no lo tome como spam.",
      {spin: true, progress: batch.finished / batch.total, stop: !batch.stop});
    return;
  }
  if (batch.active) {
    const current = wa.items.find((item) => item.id === batch.current);
    const position = Math.min(batch.finished + 1, batch.total);
    show("", "Publicando video " + position + " de " + batch.total,
      batch.stop ? "Se va a frenar cuando termine este video."
        : (STAGES[current?.stage] || "Abriendo TikTok…") + " No cierres la ventana de " + browser() + " que se abrió.",
      {spin: true, progress: batch.finished / batch.total, stop: !batch.stop});
    return;
  }
  if (batch.ended && batch.ended !== bannerDismissed) {
    const ok = !batch.problems && !batch.message;
    const title = ok
      ? (batch.published === 1 ? "¡Listo! Se publicó 1 video." : "¡Listo! Se publicaron " + batch.published + " videos.")
      : "Se publicaron " + batch.published + " de " + batch.total + ".";
    show(ok ? "ok" : "warn", title,
      ok ? "Ya no aparecen en la lista. Los podés ver en Publicados recientemente."
        : batch.message || "Revisá los videos marcados: cada uno dice qué pasó y qué podés hacer.",
      {close: true});
    return;
  }
  if (searching) {
    show("", "Buscando videos nuevos en el grupo…",
      importing.state === "waiting" ? "Esperando a WhatsApp. Si tarda, abrí el grupo en el celular."
        : importing.state === "saving" ? "Descargando videos · " + importing.saved + " listos."
          : "Esto puede tardar un minuto.",
      {spin: true});
    return;
  }
  banner.hidden = true;
}

function announceImport(importing) {
  if (!pendingImport || !importing || importing.id !== pendingImport.id || importing.state !== "complete") return;
  const {quiet} = pendingImport;
  pendingImport = null;
  const saved = importing.saved || 0;
  if (saved) toast(saved === 1 ? "Llegó 1 video nuevo a la lista." : "Llegaron " + saved + " videos nuevos a la lista.");
  else if (!quiet) toast("No hay videos nuevos en el grupo.");
  if (importing.unavailable) {
    toast(importing.unavailable + (importing.unavailable === 1 ? " video no se pudo descargar" : " videos no se pudieron descargar")
      + " de WhatsApp (puede que ya no estén en el celular).", 8000);
  }
}

// ---------- tarjetas ----------

function createCard(item) {
  const card = $("card-template").content.firstElementChild.cloneNode(true);
  card.dataset.id = item.id;
  const video = card.querySelector("video");
  video.src = "/api/wa/media/" + item.id + "#t=0.1";
  video.setAttribute("aria-label", "Video recibido el " + when.format(item.date * 1000));
  card.querySelector(".date").textContent = when.format(item.date * 1000);
  const checkbox = card.querySelector(".include input");
  checkbox.addEventListener("change", () => {
    if (checkbox.checked) excluded.delete(item.id);
    else excluded.add(item.id);
    store.set("tp-excluded", [...excluded]);
    render();
  });
  const textarea = card.querySelector("textarea");
  textarea.setAttribute("aria-label", "Descripción del video del " + when.format(item.date * 1000));
  textarea.addEventListener("input", () => {
    drafts.set(item.id, textarea.value);
    scheduleSave(item.id);
    render();
  });
  textarea.addEventListener("blur", () => flushSave(item.id));
  card.querySelector(".remove").addEventListener("click", () => act(async () => {
    await api("/api/wa/items/" + item.id + "/remove", {method: "POST"});
    toast("Listo, se quitó de la lista.");
  }));
  return card;
}

function updateCard(card, item, view) {
  const {caption, included, hasText, locked, current, order} = view;
  const status = item.status;
  card.classList.toggle("skip", !included && ["queued", "failed"].includes(status));
  card.classList.toggle("is-working", current || status === "publishing");
  card.classList.toggle("is-warn", ["unconfirmed", "duplicate"].includes(status));
  card.classList.toggle("is-bad", status === "failed");

  const badge = card.querySelector(".order");
  badge.hidden = order === null;
  badge.textContent = order ?? "";

  const checkbox = card.querySelector(".include input");
  checkbox.checked = included;
  checkbox.disabled = locked || !["queued", "failed"].includes(status);
  card.querySelector(".include").hidden = !["queued", "failed"].includes(status);

  const textarea = card.querySelector("textarea");
  if (document.activeElement !== textarea && textarea.value !== caption) textarea.value = caption;
  textarea.readOnly = locked || status === "publishing";
  card.querySelector(".count").textContent = [...caption].length + " / 2200";
  card.querySelector(".missing").hidden = hasText || !included;

  card.querySelector(".remove").disabled = locked || status === "publishing";
  card.querySelector(".remove").hidden = status === "duplicate";

  const working = card.querySelector(".working");
  working.hidden = !(current || status === "publishing");
  card.querySelector(".working-text").textContent = STAGES[item.stage] || "Publicando…";

  const notice = card.querySelector(".notice");
  const key = status + "|" + (item.error || "") + "|" + locked;
  if (notice.dataset.key === key) return;
  notice.dataset.key = key;
  const actions = notice.querySelector(".notice-actions");
  actions.replaceChildren();
  const text = notice.querySelector(".notice-text");
  const profile = data.session.username ? "https://www.tiktok.com/@" + encodeURIComponent(data.session.username) : "https://www.tiktok.com/";
  if (status === "unconfirmed") {
    notice.hidden = false;
    notice.className = "notice warn";
    setNotice(text, "No sabemos si se publicó", "TikTok no llegó a confirmarlo. Fijate en tu perfil si el video está antes de volver a publicarlo.");
    actions.append(
      linkButton("Ver mi perfil de TikTok", profile),
      actionButton("Sí, ya está publicado", locked, () => markPublished(item)),
      actionButton("No está, publicarlo de nuevo", locked, () => publishAgain(item)),
    );
  } else if (status === "duplicate") {
    notice.hidden = false;
    notice.className = "notice warn";
    setNotice(text, "Parece que ya está en TikTok", "Ya hay un video con esta misma descripción en tu cuenta.");
    actions.append(
      actionButton("Quitar de la lista", locked, () => act(async () => {
        await api("/api/wa/items/" + item.id + "/remove", {method: "POST"});
        toast("Listo, se quitó de la lista.");
      })),
      actionButton("Publicarlo igual", locked, () => publishAgain(item)),
    );
  } else if (status === "failed") {
    notice.hidden = false;
    notice.className = "notice bad";
    setNotice(text, "No se pudo publicar", (item.error || "Algo falló.") + " Se va a intentar de nuevo la próxima vez que toques Publicar.");
  } else {
    notice.hidden = true;
  }
}

function setNotice(node, title, body) {
  const strong = document.createElement("b");
  strong.textContent = title;
  node.replaceChildren(strong, document.createTextNode(body));
}

function actionButton(label, disabled, handler) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "btn secondary small";
  button.textContent = label;
  button.disabled = disabled;
  button.addEventListener("click", handler);
  return button;
}

function linkButton(label, href) {
  const link = document.createElement("a");
  link.className = "btn ghost small";
  link.textContent = label;
  link.href = href;
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  return link;
}

// ---------- descripciones ----------

function scheduleSave(id) {
  clearTimeout(saveTimers.get(id));
  saveTimers.set(id, setTimeout(() => flushSave(id), 800));
}

async function flushSave(id) {
  clearTimeout(saveTimers.get(id));
  saveTimers.delete(id);
  if (!drafts.has(id)) return;
  const text = drafts.get(id);
  try {
    await api("/api/wa/items/" + id + "/caption", {method: "POST", body: {caption: text}});
    if (drafts.get(id) === text) drafts.delete(id);
  } catch (error) {
    if (!/ya no está/.test(error.message)) toast("No se pudo guardar la descripción: " + error.message);
  }
}

async function flushAll() {
  await Promise.all([...drafts.keys()].map(flushSave));
}

// ---------- publicar ----------

function privacy() {
  return document.querySelector('input[name="privacy"]:checked').value;
}

function captionOf(item) {
  return drafts.get(item.id) ?? item.caption;
}

function confirmDialog(title, text, okLabel) {
  const dialog = $("confirm");
  $("confirm-title").textContent = title;
  $("confirm-text").textContent = text;
  $("confirm-ok").textContent = okLabel;
  dialog.returnValue = "";
  dialog.showModal();
  return new Promise((resolve) => {
    dialog.addEventListener("close", () => resolve(dialog.returnValue === "ok"), {once: true});
  });
}

function audience() {
  return privacy() === "public" ? "para que los vea todo el mundo" : "visibles solo para vos";
}

async function publishSelected() {
  const items = data.wa.items.filter((item) => ["queued", "failed"].includes(item.status)
    && !excluded.has(item.id) && captionOf(item).trim());
  if (!items.length) return;
  const count = items.length === 1 ? "1 video" : items.length + " videos";
  const ok = await confirmDialog("¿Publicar " + count + "?",
    "Se van a publicar en @" + data.session.username + " " + audience() + ". Tarda unos 2 minutos por video.",
    "Sí, publicar " + count);
  if (!ok) return;
  await startBatch(items.map((item) => ({id: item.id, caption: captionOf(item)})));
}

async function publishAgain(item) {
  if (!captionOf(item).trim()) {
    toast("Escribí una descripción antes de publicarlo.");
    return;
  }
  const ok = await confirmDialog("¿Publicar este video de nuevo?",
    "Asegurate de que no esté ya en TikTok, así no queda repetido. Se va a publicar en @" + data.session.username + " " + audience() + ".",
    "Sí, publicarlo");
  if (!ok) return;
  await startBatch([{id: item.id, caption: captionOf(item), force: true}]);
}

async function startBatch(items) {
  await act(async () => {
    await flushAll();
    store.set("tp-privacy", privacy());
    await api("/api/wa/batch", {method: "POST", body: {items, privacy: privacy()}});
    window.scrollTo({top: 0, behavior: "smooth"});
  });
}

async function markPublished(item) {
  const ok = await confirmDialog("¿Ya está publicado?",
    "Lo sacamos de la lista y queda anotado como publicado. Hacelo solo si lo viste en TikTok.", "Sí, ya está");
  if (!ok) return;
  await act(async () => {
    await api("/api/wa/items/" + item.id + "/published", {method: "POST"});
    toast("Anotado como publicado.");
  });
}

// ---------- historial ----------

function clock(seconds) {
  const s = Math.max(0, Math.round(seconds));
  return Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0");
}

function secs(value) {
  return value >= 60 ? clock(value) + " min" : Math.round(value) + " s";
}

function diagnose(t) {
  const uploadLimit = 20 + (t.mb || 0) * 8 / 4; // lento si sube a menos de ~4 Mbps
  const steps = [
    [t.prepare, 40, "abrir TikTok tardó más de lo normal; suele ser internet lento o la computadora muy ocupada"],
    [t.upload, uploadLimit, "la subida del video fue lenta; es la conexión a internet"],
    [t.edit, 50, "preparar la portada y la descripción tardó; suele ser la computadora ocupada"],
    [t.tiktok, 120, "TikTok tardó en procesarlo; es del lado de TikTok, no de tu internet ni de tu computadora"],
  ].filter(([value]) => typeof value === "number");
  const slow = steps.filter(([value, limit]) => value > limit).sort((a, b) => b[0] / b[1] - a[0] / a[1]);
  return slow.length ? "Más lento de lo normal: " + slow[0][2] + "." : "Tiempo normal.";
}

function timingText(raw) {
  let t;
  try { t = JSON.parse(raw || "null"); } catch { t = null; }
  if (!t || typeof t.total !== "number") return null;
  const parts = [];
  if (t.prepare != null) parts.push("abrir TikTok " + secs(t.prepare));
  if (t.upload != null) parts.push("subir " + secs(t.upload) + (t.mb ? " (" + t.mb.toLocaleString("es-AR") + " MB)" : ""));
  if (t.edit != null) parts.push("portada y texto " + secs(t.edit));
  if (t.tiktok != null) parts.push("TikTok " + secs(t.tiktok));
  const cover = t.cover === false ? " · No se pudo poner la portada en 0:02; quedó la de TikTok." : "";
  return {line: "Tardó " + secs(t.total) + ": " + parts.join(" · ") + cover, why: diagnose(t)};
}

function renderHistory() {
  const published = (data.history || []).filter((row) => row.status === "published");
  $("history").hidden = !published.length || !$("offline").hidden;
  $("history-count").textContent = "(" + published.length + ")";
  const key = JSON.stringify(published.map((row) => row.id));
  const list = $("history-list");
  if (list.dataset.key === key) return;
  list.dataset.key = key;
  list.replaceChildren(...published.map((row) => {
    const li = document.createElement("li");
    const caption = document.createElement("span");
    caption.className = "h-caption";
    caption.textContent = row.caption || "(sin descripción)";
    caption.title = row.caption || "";
    const tag = document.createElement("span");
    tag.className = "tag " + (row.privacy === "private" ? "warn" : "ok");
    tag.textContent = row.privacy === "private" ? "Solo yo" : "Todos";
    const date = document.createElement("span");
    date.className = "h-date";
    date.textContent = when.format((row.finished || row.created) * 1000);
    li.append(caption, tag, date);
    const timing = timingText(row.timings);
    if (timing) {
      const detail = document.createElement("small");
      detail.className = "h-time";
      detail.textContent = timing.line + ". " + timing.why;
      li.append(detail);
    }
    if (row.url) {
      const link = document.createElement("a");
      link.href = row.url;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.textContent = "Ver";
      li.append(link);
    }
    return li;
  }));
}

function renderRemoved() {
  const removed = data.wa.removed || [];
  $("removed").hidden = !removed.length || !$("offline").hidden || $("queue").hidden;
  $("removed-count").textContent = "(" + removed.length + ")";
  const key = JSON.stringify([removed.map((row) => row.id), data.wa.batch.active]);
  const list = $("removed-list");
  if (list.dataset.key === key) return;
  list.dataset.key = key;
  list.replaceChildren(...removed.map((row) => {
    const li = document.createElement("li");
    const caption = document.createElement("span");
    caption.className = "h-caption";
    caption.textContent = row.caption || "(sin descripción)";
    caption.title = row.caption || "";
    const date = document.createElement("span");
    date.className = "h-date";
    date.textContent = "Llegó el " + when.format(row.date * 1000);
    const watch = document.createElement("a");
    watch.href = "/api/wa/media/" + row.id;
    watch.target = "_blank";
    watch.textContent = "Ver";
    const back = actionButton("Volver a la lista", data.wa.batch.active, () => act(async () => {
      await api("/api/wa/items/" + row.id + "/restore", {method: "POST"});
      toast("Listo, volvió a la lista.");
    }));
    li.append(caption, date, watch, back);
    return li;
  }));
}

// ---------- eventos ----------

$("tiktok-connect").addEventListener("click", () => act(() => api("/api/session/login", {method: "POST"})));
$("wa-connect").addEventListener("click", () => act(() => api("/api/wa/start", {method: "POST"})));
$("group-select").addEventListener("change", () => { $("group-save").disabled = !$("group-select").value; });
$("group-save").addEventListener("click", () => act(async () => {
  const result = await api("/api/wa/group", {method: "POST", body: {group: $("group-select").value}});
  changingGroup = false;
  autoFetched = true;
  pendingImport = {id: result.importId, quiet: false};
  toast("Grupo guardado. Buscando sus videos…");
}));
$("group-cancel").addEventListener("click", () => { changingGroup = false; render(); });
$("fetch").addEventListener("click", () => act(async () => {
  const result = await api("/api/wa/refresh", {method: "POST"});
  pendingImport = {id: result.importId, quiet: false};
}));
$("publish").addEventListener("click", publishSelected);
$("batch-stop").addEventListener("click", () => act(async () => {
  await api("/api/wa/stop", {method: "POST"});
  toast("Se va a frenar cuando termine el video que se está publicando.");
}));
$("banner-close").addEventListener("click", () => {
  bannerDismissed = data.wa.batch.ended;
  store.set("tp-banner-dismissed", bannerDismissed);
  render();
});
$("offline-retry").addEventListener("click", () => location.reload());
for (const input of document.querySelectorAll('input[name="privacy"]')) {
  if (input.value === store.get("tp-privacy", "public")) input.checked = true;
  input.addEventListener("change", () => store.set("tp-privacy", privacy()));
}
$("menu").addEventListener("click", async (event) => {
  const action = event.target.closest("button")?.dataset.action;
  if (!action) return;
  $("menu").open = false;
  if (action === "change-group") {
    changingGroup = true;
    render();
    window.scrollTo({top: 0});
  } else if (action === "tiktok-login") {
    act(() => api("/api/session/login", {method: "POST"}));
  } else if (action === "tiktok-logout") {
    if (await confirmDialog("¿Cerrar la sesión de TikTok?", "Para volver a publicar vas a tener que iniciar sesión de nuevo.", "Sí, cerrar sesión")) {
      act(() => api("/api/session/logout", {method: "POST"}));
    }
  } else if (action === "wa-logout") {
    if (await confirmDialog("¿Desvincular WhatsApp?", "La computadora deja de recibir los videos del grupo hasta que vuelvas a escanear el código.", "Sí, desvincular")) {
      act(() => api("/api/wa/logout", {method: "POST"}));
    }
  }
});
document.addEventListener("click", (event) => {
  if (!event.target.closest("#menu")) $("menu").open = false;
});
window.addEventListener("beforeunload", () => { for (const id of drafts.keys()) flushSave(id); });

refresh();
