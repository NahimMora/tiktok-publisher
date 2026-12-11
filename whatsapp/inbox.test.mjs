import assert from "node:assert/strict";
import { createServer } from "node:http";
import { mkdtemp, readdir, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { Inbox, getVideo } from "./inbox.mjs";

test("solo acepta MP4 con descripción desde el chat propio", () => {
  const own = new Set(["own@lid"]);
  const item = {
    key:{fromMe:true, id:"test", remoteJid:"own@lid"},
    message:{videoMessage:{mimetype:"video/mp4", fileLength:12, caption:"mañana 🧪 #prueba"}}
  };
  assert.equal(getVideo(item, own, String).caption, "mañana 🧪 #prueba");
  assert.equal(getVideo({...item, key:{...item.key, remoteJid:"otro@lid"}}, own, String), null);
  assert.equal(getVideo({...item, key:{...item.key, fromMe:false}}, own, String), null);
  item.message.videoMessage.viewOnce=true;
  assert.equal(getVideo(item, own, String), null);
});

test("guarda una sola entrega, espera al backend y envía multipart una vez", async () => {
  const root = await mkdtemp(join(tmpdir(), "publisher-inbox-"));
  let busy = true;
  let deliveries = 0;
  let received;
  const api = createServer(async (req, res) => {
    res.setHeader("Content-Type", "application/json");
    if (req.url === "/api/status") {
      res.end(JSON.stringify({busy, session:{state:"connected"}}));
      return;
    }
    const bytes = [];
    for await (const chunk of req) bytes.push(chunk);
    received = {id:req.headers["idempotency-key"], data:Buffer.concat(bytes).toString("utf8")};
    deliveries++;
    res.writeHead(202).end(JSON.stringify({id:"local-test"}));
  });
  try {
    await new Promise(resolve => api.listen(0, "127.0.0.1", resolve));
    const key = join(root, "key");
    await writeFile(key, "only-for-test");
    const spool = join(root, "spool");
    const inbox = new Inbox(spool, key, "private", "http://127.0.0.1:" + api.address().port);
    await inbox.setup();
    const video = {id:"a".repeat(64), bytes:3, caption:"mañana 🧪 #prueba"};
    const save = path => writeFile(path, "mp4");
    assert.equal(await inbox.receive(video, save), true);
    assert.equal(await inbox.receive(video, save), false);
    await inbox.flush();
    assert.equal(deliveries, 0);
    busy = false;
    await inbox.flush();
    await inbox.flush();
    assert.equal(deliveries, 1);
    assert.equal(received.id, "wa-" + video.id);
    assert.match(received.data, /mañana 🧪 #prueba/u);
    assert.match(received.data, /private/);
    assert.deepEqual(await readdir(spool), [video.id + ".done"]);
  } finally {
    await new Promise(resolve => api.close(resolve));
    await rm(root, {recursive:true, force:true});
  }
});
