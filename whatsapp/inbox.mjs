import { createHash } from "node:crypto";
import { openAsBlob } from "node:fs";
import { mkdir, readFile, readdir, rename, rm, stat, writeFile } from "node:fs/promises";
import { join } from "node:path";

const MAX_BYTES = 150 * 1024 * 1024;
const LOCAL = "http://127.0.0.1:8787";

export function getVideo(item, own, normalize) {
  const key = item.key;
  if (!key?.fromMe || !key.id || !key.remoteJid || !own.has(normalize(key.remoteJid))) return null;
  const video = item.message?.videoMessage;
  if (!video || video.viewOnce || video.mimetype !== "video/mp4") return null;
  const bytes = Number(video.fileLength);
  const caption = video.caption;
  if (!Number.isFinite(bytes) || bytes <= 0 || bytes > MAX_BYTES
      || typeof caption !== "string" || !caption.trim() || [...caption].length > 2200) return null;
  const id = createHash("sha256").update(key.id).digest("hex");
  return {id, bytes, caption};
}

export class Inbox {
  constructor(root, keyPath, privacy, api = LOCAL) {
    this.root = root;
    this.keyPath = keyPath;
    this.privacy = privacy;
    this.api = api;
  }

  async setup() {
    await mkdir(this.root, {recursive: true});
    for (const name of await readdir(this.root)) {
      if (/^[a-f0-9]{64}\.part$/.test(name)) {
        await rm(join(this.root, name), {recursive: true, force: true});
      }
    }
  }

  async receive(video, save) {
    const id = video.id;
    const names = await readdir(this.root);
    if (names.some((name) => name.startsWith(id))) return false;
    if (names.filter((name) => name.endsWith(".ready") || name.endsWith(".part")).length >= 8) {
      throw new Error("La bandeja de WhatsApp está llena.");
    }
    const partial = join(this.root, id + ".part");
    const ready = join(this.root, id + ".ready");
    await mkdir(partial);
    try {
      const path = join(partial, "video.mp4");
      await save(path, MAX_BYTES);
      const info = await stat(path);
      if (info.size !== video.bytes || info.size > MAX_BYTES) throw new Error("Tamaño de video inválido.");
      await writeFile(join(partial, "message.json"), JSON.stringify({
        caption:video.caption, received:Date.now()
      }), {flag:"wx"});
      await rename(partial, ready);
      return true;
    } finally {
      await rm(partial, {recursive:true, force:true});
    }
  }

  async flush() {
    const pending = (await readdir(this.root)).filter((name) => /^[a-f0-9]{64}\.ready$/.test(name));
    const queue = await Promise.all(pending.map(async (name) => ({
      name, data:JSON.parse(await readFile(join(this.root, name, "message.json"), "utf8"))
    })));
    queue.sort((a, b) => a.data.received - b.data.received);
    for (const {name, data} of queue) {
      const result = await this.submit(name, data);
      if (result === "later") return true;
    }
    return false;
  }

  async submit(name, data) {
    const id = name.slice(0, 64);
    const path = join(this.root, name);
    const rejected = join(this.root, id + ".rejected");
    const done = join(this.root, id + ".done");
    const key = (await readFile(this.keyPath, "utf8")).trim();
    if (await stat(done).catch(() => null)) {
      await rm(path, {recursive:true, force:true});
      return "done";
    }
    if ((data.attempts ?? 0) >= 4) {
      await rename(path, join(this.root, id + ".paused"));
      console.error("Trabajo de WhatsApp en pausa después de varios intentos.");
      return "done";
    }
    const auth = {Authorization:"Bearer " + key};
    const status = await fetch(this.api + "/api/status", {headers:auth, signal:AbortSignal.timeout(5000)});
    if (!status.ok) throw new Error("Estado de la API: HTTP " + status.status);
    const current = await status.json();
    if (current.busy || !["saved", "connected"].includes(current.session?.state)) return "later";
    const form = new FormData();
    form.append("video", await openAsBlob(join(path, "video.mp4"), {type:"video/mp4"}), "WhatsApp-" + id.slice(0, 12) + ".mp4");
    form.append("caption", data.caption);
    form.append("privacy", this.privacy);
    data.attempts = (data.attempts ?? 0) + 1;
    const metadata = join(path, "message.json");
    const temporary = join(path, "message.tmp");
    await writeFile(temporary, JSON.stringify(data));
    await rename(temporary, metadata);
    const response = await fetch(this.api + "/api/publish", {
      method:"POST", body:form, redirect:"error", signal:AbortSignal.timeout(100000),
      headers:{...auth, "Idempotency-Key":"wa-" + id}
    });
    const result = await response.json().catch(() => ({}));
    if (response.ok && typeof result.id === "string") {
      await writeFile(done, JSON.stringify({job:result.id, at:Date.now()}), {flag:"wx"});
      await rm(path, {recursive:true, force:true});
      console.log("WhatsApp → TikTok, trabajo", result.id);
      return "done";
    }
    if ([400, 413, 415, 422].includes(response.status)) {
      await writeFile(rejected, JSON.stringify({status:response.status, at:Date.now()}));
      await rm(path, {recursive:true, force:true});
      console.error("Trabajo de WhatsApp rechazado por la API", response.status);
      return "done";
    }
    if (response.status === 409 || response.status >= 500) return "later";
    throw new Error("La API devolvió HTTP " + response.status);
  }
}
