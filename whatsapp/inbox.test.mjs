import assert from "node:assert/strict";
import { mkdtemp, readFile, readdir, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { Inbox, getVideo, historyTimestampMs, latestVideos } from "./inbox.mjs";

const group = "123456789@g.us";
test("normaliza las fechas del mensaje al solicitar páginas de historial", () => {
  assert.equal(historyTimestampMs(1796991000), 1796991000000);
  assert.equal(historyTimestampMs(1796991000000), 1796991000000);
  assert.throws(() => historyTimestampMs(undefined));
});
function message(number, remoteJid = group) {
  return {
    key:{id:"video-" + number, remoteJid, fromMe:false}, messageTimestamp:number,
    message:{videoMessage:{mimetype:"video/mp4", fileLength:3, caption:"mañana 🧪 #prueba"}}
  };
}

test("toma los últimos 30 videos elegibles del grupo, en orden cronológico", () => {
  const messages = Array.from({length:41}, (_,i) => message(41-i));
  messages.push(message(99, "555555@g.us"));
  messages[0].message.videoMessage.viewOnce = true;
  const result = latestVideos(messages, group);
  assert.equal(result.length, 30);
  assert.equal(result[0].video.timestamp, 11);
  assert.equal(result.at(-1).video.timestamp, 40);
  assert.equal(getVideo(messages.at(-1), group), null);
});

test("omite la tanda anterior y elige los siguientes 30 en orden", () => {
  const messages = Array.from({length:72}, (_, i) => message(72-i));
  const first = latestVideos(messages, group);
  const known = new Set(first.map(({video}) => video.id));
  const second = latestVideos(messages, group, 30, known);
  assert.equal(second.length, 30);
  assert.equal(second.at(0).video.timestamp, 13);
  assert.equal(second.at(-1).video.timestamp, 42);
  assert.ok(second.every(({video}) => !known.has(video.id)));
});

test("guarda el MP4 y la descripción una sola vez en la carpeta local", async () => {
  const root = await mkdtemp(join(tmpdir(), "publisher-queue-"));
  try {
    const storage = join(root, "media");
    const ledger = join(root, "seen");
    const inbox = new Inbox(storage, ledger);
    await inbox.setup();
    const video = getVideo(message(1), group);
    const save = path => writeFile(path, "mp4");
    assert.equal(await inbox.receive(video, save), true);
    assert.equal(await inbox.receive(video, save), false);
    assert.deepEqual(await readdir(storage), [video.id + ".ready"]);
    const item = JSON.parse(await readFile(join(storage, video.id + ".ready", "message.json"), "utf8"));
    assert.equal(item.caption, "mañana 🧪 #prueba");
    assert.equal(await readFile(join(storage, video.id + ".ready", "video.mp4"), "utf8"), "mp4");
    await rm(join(storage, video.id + ".ready"), {recursive:true});
    const reopened = new Inbox(storage, ledger);
    await reopened.setup();
    assert.equal(await reopened.receive(video, save), false);
    assert.deepEqual(await readdir(storage), []);
    assert.ok((await reopened.known()).has(video.id));
  } finally {
    await rm(root, {recursive:true, force:true});
  }
});

test("con marca de agua solo trae videos más nuevos que la última búsqueda", async () => {
  const messages = Array.from({length:50}, (_, i) => message(i + 1));
  const fresh = latestVideos(messages, group, 100, new Set(), 45);
  assert.deepEqual(fresh.map(({video}) => video.timestamp), [46, 47, 48, 49, 50]);
  const dir = await mkdtemp(join(tmpdir(), "wm-"));
  try {
    const box = new Inbox(join(dir, "in"), join(dir, "seen"));
    await box.setup();
    assert.equal(await box.newestFor(group), 0);
    for (const n of [12, 30]) {
      const video = getVideo(message(n), group);
      await box.receive(video, (path) => writeFile(path, "abc"));
    }
    assert.equal(await box.newestFor(group), 30);
    assert.equal(await box.newestFor("otro@g.us"), 0);
  } finally {
    await rm(dir, {recursive:true, force:true});
  }
});
