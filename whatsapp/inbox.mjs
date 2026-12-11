import { createHash } from "node:crypto";
import { mkdir, readFile, readdir, rename, rm, stat, writeFile } from "node:fs/promises";
import { join } from "node:path";

export const MAX_BYTES = 150 * 1024 * 1024;

export function historyTimestampMs(timestamp) {
  const value = Number(timestamp);
  if (!Number.isSafeInteger(value) || value <= 0) throw new Error("Fecha de historial inválida.");
  return value < 100_000_000_000 ? value * 1000 : value;
}

export function getVideo(item, group) {
  const key = item.key;
  const video = item.message?.videoMessage;
  if (!group || key?.remoteJid !== group || !key.id || !video || video.viewOnce
      || video.mimetype?.split(";")[0] !== "video/mp4") return null;
  const bytes = Number(video.fileLength);
  if (!Number.isFinite(bytes) || bytes <= 0 || bytes > MAX_BYTES) return null;
  const id = createHash("sha256").update(group + ":" + key.id).digest("hex");
  return {
    id, bytes, group, caption:typeof video.caption === "string" ? video.caption : "",
    timestamp:Number(item.messageTimestamp) || Math.floor(Date.now() / 1000)
  };
}

export function latestVideos(items, group, count = 30, known = new Set(), floor = 0) {
  return items.map(item => ({item, video:getVideo(item, group)}))
    .filter(({video}) => video && !known.has(video.id) && video.timestamp > floor)
    .sort((a, b) => a.video.timestamp - b.video.timestamp)
    .slice(-count);
}

export class Inbox {
  constructor(root, ledger) {
    this.root = root;
    this.ledger = ledger;
  }

  async setup() {
    await mkdir(this.root, {recursive:true});
    await mkdir(this.ledger, {recursive:true});
    for (const name of await readdir(this.root)) {
      if (/^[a-f0-9]{64}\.part$/.test(name)) {
        await rm(join(this.root, name), {recursive:true, force:true});
      } else if (/^[a-f0-9]{64}\.(ready|sent|done)$/.test(name)) {
        await this.remember(name.slice(0, 64));
      }
    }
  }

  async remember(id) {
    await writeFile(join(this.ledger, id), "", {flag:"wx"}).catch(error => {
      if (error.code !== "EEXIST") throw error;
    });
  }

  async newestFor(group) {
    let newest = 0;
    for (const name of await readdir(this.root)) {
      if (!/^[a-f0-9]{64}\.(ready|sent|done)$/.test(name)) continue;
      try {
        const meta = JSON.parse(await readFile(join(this.root, name, "message.json"), "utf8"));
        if (meta.group === group) newest = Math.max(newest, Number(meta.timestamp) || 0);
      } catch {}
    }
    return newest;
  }

  async known() {
    return new Set((await readdir(this.ledger)).filter(id => /^[a-f0-9]{64}$/.test(id)));
  }

  async receive(video, save) {
    const recorded = await stat(join(this.ledger, video.id)).catch(error => {
      if (error.code !== "ENOENT") throw error;
      return null;
    });
    if (recorded) return false;
    const names = await readdir(this.root);
    if (names.some(name => name.startsWith(video.id + "."))) return false;
    const partial = join(this.root, video.id + ".part");
    const ready = join(this.root, video.id + ".ready");
    await mkdir(partial);
    try {
      const path = join(partial, "video.mp4");
      await save(path, MAX_BYTES);
      const info = await stat(path);
      if (info.size !== video.bytes || info.size > MAX_BYTES) throw new Error("Tamaño de video inválido.");
      await writeFile(join(partial, "message.json"), JSON.stringify({
        caption:video.caption, timestamp:video.timestamp, received:Date.now(), group:video.group
      }), {flag:"wx"});
      await rename(partial, ready);
      await this.remember(video.id);
      return true;
    } finally {
      await rm(partial, {recursive:true, force:true});
    }
  }
}
