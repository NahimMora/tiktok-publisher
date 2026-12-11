import makeWASocket, { DisconnectReason, downloadMediaMessage, useMultiFileAuthState } from "@whiskeysockets/baileys";
import qrcode from "qrcode";
import qrTerminal from "qrcode-terminal";
import { createWriteStream, watch } from "node:fs";
import { open, readFile, rename, rm, writeFile } from "node:fs/promises";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { Transform } from "node:stream";
import { pipeline } from "node:stream/promises";
import { Inbox, getVideo, historyTimestampMs, latestVideos } from "./inbox.mjs";

const root = process.env.TP_DATA ? join(process.env.TP_DATA, "/") : fileURLToPath(new URL("../data/", import.meta.url));
const statePath = join(root, "whatsapp-state.json");
const configPath = join(root, "whatsapp.json");
const cursorPath = join(root, "whatsapp-history-cursor.json");
const importReceiptPath = join(root, "whatsapp-import-receipt.json");
const watermarkPath = join(root, "whatsapp-watermark.json");
const sessionPath = join(root, "whatsapp-session");
const leasePath = join(root, "whatsapp-worker.lock");
const lease = await open(leasePath, "wx");
await lease.writeFile(String(process.pid));
await lease.close();
const silent = {level:"silent", child:() => silent, trace(){}, debug(){}, info(){}, warn(){}, error(){}, fatal(){}};
const inbox = new Inbox(join(root, "whatsapp-inbox"), join(root, "whatsapp-seen"));
const histories = new Map();
const previousImport = JSON.parse(await readFile(importReceiptPath, "utf8").catch(() => "null"));
const view = {connection:"connecting", qr:null, groups:[], importing:previousImport, group:null};
let stateWrites = Promise.resolve();
let queue = Promise.resolve();
let config = {};
let socket;
let closing = false;
let attempts = 0;
let reconnect;
let watcher;
let commandTimer;
let onHistory;
let currentImport;
let cursorWrite = Promise.resolve();
let lastSavedCursor;
let settled = Promise.resolve();
let markSettled = () => {};
const storedCursor = JSON.parse(await readFile(cursorPath, "utf8").catch(() => "{}"));
if (storedCursor.key?.remoteJid?.endsWith("@g.us") && storedCursor.key.id && storedCursor.messageTimestamp) {
  histories.set(storedCursor.key.remoteJid, {oldest:storedCursor, newest:storedCursor, videos:new Map()});
}

function report(change) {
  Object.assign(view, change);
  const body = JSON.stringify(view);
  stateWrites = stateWrites.catch(() => {}).then(async () => {
    await writeFile(statePath + ".tmp", body);
    await rename(statePath + ".tmp", statePath);
  });
  return stateWrites;
}

function remember(item) {
  const group = item.key?.remoteJid;
  const timestamp = Number(item.messageTimestamp);
  if (!group?.endsWith("@g.us") || !item.key?.id || !timestamp) return;
  const cursor = {key:item.key, messageTimestamp:timestamp};
  if (!histories.has(group)) {
    if (histories.size >= 150) histories.delete(histories.keys().next().value);
    histories.set(group, {oldest:cursor, newest:cursor, videos:new Map()});
  }
  const record = histories.get(group);
  if (timestamp < Number(record.oldest.messageTimestamp)) record.oldest = cursor;
  if (timestamp > Number(record.newest.messageTimestamp)) record.newest = cursor;
  const video = getVideo(item, group);
  if (video && (currentImport?.group !== group || !currentImport.known.has(video.id))) {
    record.videos.set(item.key.id, item);
    if (record.videos.size > 150) {
      const oldest = [...record.videos.values()].sort((a,b) => Number(a.messageTimestamp)-Number(b.messageTimestamp))[0];
      record.videos.delete(oldest.key.id);
    }
  }
}

function saveCursor(group) {
  const newest = histories.get(group)?.newest;
  if (!newest || newest.key.id === lastSavedCursor) return;
  lastSavedCursor = newest.key.id;
  cursorWrite = cursorWrite.catch(() => {}).then(async () => {
    await writeFile(cursorPath + ".tmp", JSON.stringify(newest));
    await rename(cursorPath + ".tmp", cursorPath);
  });
}

async function receive(item, video) {
  return inbox.receive(video, async (destination, limit) => {
    const read = await downloadMediaMessage(item, "stream", {}, {
      logger:silent, reuploadRequest:socket.updateMediaMessage
    });
    let bytes = 0;
    const bounded = new Transform({
      transform(chunk, encoding, done) {
        bytes += chunk.length;
        if (bytes > limit) done(new Error("Video demasiado grande."));
        else done(null, chunk);
      }
    });
    await pipeline(read, bounded, createWriteStream(destination, {flags:"wx"}), {
      signal:AbortSignal.timeout(90000)
    });
  });
}

async function requestOlder(group, oldest, count = 50, timestamp = historyTimestampMs(oldest.messageTimestamp)) {
  let timeout;
  let next = null;
  const received = new Promise(resolve => {
    onHistory = messages => {
      if (!messages) {
        resolve();
        return;
      }
      const matching = messages.filter(item => item.key?.remoteJid === group && item.key.id && Number(item.messageTimestamp));
      if (!matching.length) return;
      const earlier = matching.reduce((a, b) => Number(a.messageTimestamp) < Number(b.messageTimestamp) ? a : b);
      next = {key:earlier.key, messageTimestamp:Number(earlier.messageTimestamp)};
      resolve();
    };
    timeout = setTimeout(resolve, 22_000);
  });
  try {
    await socket.fetchMessageHistory(count, oldest.key, timestamp);
    await received;
  } finally {
    onHistory = null;
    clearTimeout(timeout);
  }
  return next;
}

async function readWatermark(group) {
  const marks = JSON.parse(await readFile(watermarkPath, "utf8").catch(() => "{}"));
  if (Number(marks[group]) > 0) return Number(marks[group]);
  // Primera vez con marca: tomar el video más nuevo que ya está en la bandeja.
  return inbox.newestFor(group);
}

async function writeWatermark(group, value) {
  const marks = JSON.parse(await readFile(watermarkPath, "utf8").catch(() => "{}"));
  if (Number(marks[group]) >= value) return;
  marks[group] = value;
  await writeFile(watermarkPath + ".tmp", JSON.stringify(marks));
  await rename(watermarkPath + ".tmp", watermarkPath);
}

async function importRecent(group, id) {
  const record = histories.get(group);
  if (!record) {
    await report({importing:{id, state:"waiting", saved:0, unavailable:0, reason:"needs_recent_message"}});
    return;
  }
  saveCursor(group);
  const known = await inbox.known();
  // Sin marca: los últimos 30. Con marca: solo los más nuevos que la última búsqueda.
  const floor = await readWatermark(group);
  currentImport = {group, known};
  try {
    for (const [key, message] of record.videos) {
      if (known.has(getVideo(message, group)?.id)) record.videos.delete(key);
    }
    await report({importing:{id, state:"reading", saved:0, unavailable:0}});
    let cursor = record.newest;
    const requested = new Set();
    let reason = null;
    let legacyTimestamp = false;
    for (let page = 0; (floor || record.videos.size < 30) && page < 12 && !closing; page++) {
      if (floor && Number(cursor.messageTimestamp) <= floor) break;
      if (requested.has(cursor.key.id)) {
        reason = "no_older_messages";
        break;
      }
      requested.add(cursor.key.id);
      try {
        let next = legacyTimestamp
          ? await requestOlder(group, cursor, 20, Math.floor(historyTimestampMs(cursor.messageTimestamp) / 1000))
          : await requestOlder(group, cursor);
        if (!legacyTimestamp && !next && !closing) {
          next = await requestOlder(group, cursor, 20, Math.floor(historyTimestampMs(cursor.messageTimestamp) / 1000));
          legacyTimestamp = Boolean(next);
        }
        if (!next) {
          reason = "phone_did_not_return_history";
          break;
        }
        cursor = next;
      } catch {
        reason = "history_request_failed";
        break;
      }
    }
    const items = latestVideos([...record.videos.values()], group, floor ? 100 : 30, known, floor);
    const newest = items.reduce((max, {video}) => Math.max(max, video.timestamp), floor);
    let saved = 0;
    let unavailable = 0;
    for (const {item,video} of items) {
      if (closing) break;
      try { if (await receive(item, video)) saved++; } catch { unavailable++; }
      await report({importing:{id, state:"saving", saved, unavailable}});
    }
    if (!closing) {
      if (newest > floor) await writeWatermark(group, newest);
      const receipt = {id, state:"complete", saved, unavailable, reason, newOnly:Boolean(floor), at:Date.now()};
      await writeFile(importReceiptPath + ".tmp", JSON.stringify(receipt));
      await rename(importReceiptPath + ".tmp", importReceiptPath);
      await report({importing:receipt});
    }
  } finally {
    currentImport = null;
  }
}

async function readCommand() {
  config = JSON.parse(await readFile(configPath, "utf8").catch(() => "{}"));
  if (view.connection !== "open") return;
  const group = view.groups.some(item => item.id === config.group) ? config.group : null;
  if (view.group !== group) await report({group});
  const id = config.importId;
  if (group && id && (view.importing?.id !== id || ["waiting","reading","saving"].includes(view.importing?.state))) {
    await Promise.race([settled, new Promise(resolve => setTimeout(resolve, 12_000))]);
    if (!closing) await importRecent(group, id);
  }
}

function command() {
  clearTimeout(commandTimer);
  commandTimer = setTimeout(() => {
    queue = queue.then(() => closing || readCommand()).catch(() => {});
  }, 400);
}

async function stop(final = "closed") {
  if (closing) return;
  closing = true;
  clearTimeout(commandTimer);
  clearTimeout(reconnect);
  watcher?.close();
  socket?.end();
  onHistory?.(null);
  await queue;
  await cursorWrite.catch(() => {});
  await report({connection:final, qr:null});
  await rm(leasePath, {force:true});
}

async function listGroups(active) {
  try {
    const groups = await active.groupFetchAllParticipating();
    if (socket !== active || closing) return;
    await report({groups:Object.values(groups).map(group => ({id:group.id, name:group.subject || group.id}))
      .sort((a,b) => a.name.localeCompare(b.name))});
    command();
  } catch (error) {
    console.error("No se pudieron cargar los grupos:", error.name);
  }
}

async function connect() {
  const {state, saveCreds} = await useMultiFileAuthState(sessionPath);
  const active = makeWASocket({
    auth:state, logger:silent, markOnlineOnConnect:false, syncFullHistory:false,
    shouldSyncHistoryMessage:() => true
  });
  socket = active;
  settled = new Promise(resolve => { markSettled = resolve; });
  active.ev.on("creds.update", saveCreds);
  active.ev.on("connection.update", ({connection, qr, lastDisconnect, receivedPendingNotifications}) => {
    if (socket !== active || closing) return;
    if (receivedPendingNotifications) markSettled();
    if (qr) {
      if (process.stdout.isTTY) qrTerminal.generate(qr, {small:true});
      void qrcode.toDataURL(qr, {width:280, margin:3}).then(image => {
        if (socket === active && view.connection !== "open" && !closing) return report({qr:image});
      }).catch(() => {});
    }
    if (connection === "open") {
      attempts = 0;
      void report({connection:"open", qr:null});
      void listGroups(active);
    }
    if (connection !== "close") return;
    void report({connection:"connecting", qr:null});
    const reason = lastDisconnect?.error?.output?.statusCode;
    if (reason === DisconnectReason.loggedOut) {
      // WhatsApp cerró este dispositivo: borrar la sesión para que vuelva a aparecer el QR.
      void rm(sessionPath, {recursive:true, force:true}).finally(() => stop("loggedOut"));
      return;
    }
    if (++attempts > 8) {
      void stop();
      return;
    }
    reconnect = setTimeout(() => void connect().catch(() => stop()), Math.min(30000, 1000 * attempts));
  });
  active.ev.on("groups.upsert", () => void listGroups(active));
  active.ev.on("messaging-history.set", ({messages}) => {
    for (const item of messages) remember(item);
    saveCursor(view.group);
    onHistory?.(messages);
    if (view.importing?.state === "waiting") command();
  });
  active.ev.on("messages.upsert", ({type, messages}) => {
    for (const item of messages) {
      remember(item);
      const video = getVideo(item, view.group);
      if (type !== "notify" || !video || closing) continue;
      queue = queue.then(() => receive(item, video)).catch(error => {
        console.error("No se pudo guardar un video de WhatsApp:", error.name);
      });
    }
    saveCursor(view.group);
    if (view.importing?.state === "waiting") command();
  });
}

process.on("SIGINT", () => void stop());
process.on("SIGTERM", () => void stop());
try {
  await report({});
  await inbox.setup();
  watcher = watch(root, (_, name) => { if (name === "whatsapp.json") command(); });
  await connect();
} catch (error) {
  console.error("No se pudo iniciar el puente de WhatsApp:", error.name);
  await stop();
  process.exitCode = 1;
}
