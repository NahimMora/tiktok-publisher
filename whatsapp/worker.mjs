import makeWASocket, { DisconnectReason, downloadMediaMessage, jidNormalizedUser, useMultiFileAuthState } from "@whiskeysockets/baileys";
import qr from "qrcode-terminal";
import { createWriteStream } from "node:fs";
import { open, readFile, rm } from "node:fs/promises";
import path, { dirname } from "node:path";
import { fileURLToPath } from "node:url";
import { Transform } from "node:stream";
import { pipeline } from "node:stream/promises";
import { Inbox, getVideo } from "./inbox.mjs";

const root = path.resolve(dirname(fileURLToPath(import.meta.url)), "../data");
const config = JSON.parse(await readFile(path.join(root, "whatsapp.json"), "utf8").catch((error) => {
  if (error.code === "ENOENT") return "{}";
  throw error;
}));
const privacy = config.privacy ?? "private";
if (!["private", "public"].includes(privacy)) throw new Error("Privacidad de WhatsApp inválida.");

const leasePath = path.join(root, "whatsapp-worker.lock");
const lease = await open(leasePath, "wx");
await lease.writeFile(String(process.pid));
await lease.close();

const silent = {level:"silent", child:() => silent, trace(){}, debug(){}, info(){}, warn(){}, error(){}, fatal(){}};
const inbox = new Inbox(path.join(root, "whatsapp-inbox"), path.join(root, "api-key"), privacy);
let wa;
let queue = Promise.resolve();
let draining = false;
let drainAgain = false;
let closing = false;
let reconnect;
let retry;
let attempts = 0;

async function drain() {
  if (closing) return;
  if (draining) {
    drainAgain = true;
    return;
  }
  clearTimeout(retry);
  draining = true;
  let pending;
  try {
    pending = await inbox.flush();
  } catch (error) {
    pending = true;
    console.error("Cola de WhatsApp pendiente:", error.name);
  } finally {
    draining = false;
    if (!closing && drainAgain) {
      drainAgain = false;
      queueMicrotask(() => void drain());
    } else if (!closing && pending) {
      retry = setTimeout(() => void drain(), 15000);
    }
  }
}

async function receive(item, video) {
  if (await inbox.receive(video, async (destination, limit) => {
    const read = await downloadMediaMessage(item, "stream", {});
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
  })) void drain();
}

async function stop() {
  if (closing) return;
  closing = true;
  clearTimeout(retry);
  clearTimeout(reconnect);
  wa?.end();
  await queue;
  if (!draining) await rm(leasePath, {force:true});
  else {
    const wait = setInterval(() => {
      if (!draining) {
        clearInterval(wait);
        void rm(leasePath, {force:true});
      }
    }, 250);
  }
}

async function connect() {
  const {state, saveCreds} = await useMultiFileAuthState(path.join(root, "whatsapp-session"));
  wa = makeWASocket({
    auth:state, logger:silent, markOnlineOnConnect:false, syncFullHistory:false,
    shouldSyncHistoryMessage:() => false
  });
  wa.ev.on("creds.update", saveCreds);
  wa.ev.on("connection.update", ({connection, qr: code, lastDisconnect}) => {
    if (code) qr.generate(code, {small:true});
    if (connection === "open") {
      attempts = 0;
      console.log("WhatsApp vinculado. Enviá un video MP4 con descripción al chat con vos mismo.");
    }
    if (connection !== "close" || closing) return;
    const reason = lastDisconnect?.error?.output?.statusCode;
    if (reason === DisconnectReason.loggedOut || ++attempts > 8) {
      console.error("WhatsApp desconectado. Volvé a iniciar el puente.");
      void stop();
      return;
    }
    reconnect = setTimeout(() => void connect().catch(() => stop()), Math.min(30000, 1000 * attempts));
  });
  wa.ev.on("messages.upsert", ({type, messages}) => {
    if (type !== "notify" || closing) return;
    const own = new Set([wa?.user?.id, wa?.user?.lid, state.creds.me?.id, state.creds.me?.lid]
      .filter(Boolean).map(jidNormalizedUser));
    for (const item of messages) {
      const video = getVideo(item, own, jidNormalizedUser);
      if (!video) continue;
      queue = queue.then(() => receive(item, video)).catch((error) => {
        console.error("No se pudo recibir un video de WhatsApp:", error.name);
      });
    }
  });
}

process.on("SIGINT", () => void stop());
process.on("SIGTERM", () => void stop());
try {
  await inbox.setup();
  await connect();
  void drain();
} catch {
  console.error("No se pudo iniciar el puente de WhatsApp.");
  await stop();
  process.exitCode = 1;
}
