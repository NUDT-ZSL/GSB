import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

const root = resolve(import.meta.dirname, "..");
const port = 5600 + (process.pid % 300);
const base = `http://127.0.0.1:${port}`;

const server = spawn(process.execPath, ["server.mjs", String(port)], {
  cwd: root,
  stdio: ["ignore", "pipe", "pipe"]
});

let serverOutput = "";
server.stdout.on("data", (chunk) => { serverOutput += chunk; });
server.stderr.on("data", (chunk) => { serverOutput += chunk; });

async function waitForServer() {
  const deadline = Date.now() + 5000;
  while (Date.now() < deadline) {
    try {
      const response = await fetch(`${base}/health`);
      if (response.ok) return;
    } catch {
      // Retry while the local process starts.
    }
    await new Promise((resolveDelay) => setTimeout(resolveDelay, 80));
  }
  throw new Error(`静态服务未启动：${serverOutput}`);
}

try {
  await waitForServer();

  const page = await fetch(`${base}/`, {
    headers: { "Accept-Encoding": "br, gzip" }
  });
  assert.equal(page.status, 200);
  assert.equal(page.headers.get("content-encoding"), "br");
  assert.match(page.headers.get("content-type") || "", /text\/html/);
  const html = await page.text();
  assert.match(html, /断面读图工作台/);
  assert.match(html, /data-testid="section-search"/);
  assert.match(html, /data-testid="reading-list"/);

  const dataResponse = await fetch(`${base}/data/scenarios/default.json`, {
    headers: { "Accept-Encoding": "br" }
  });
  assert.equal(dataResponse.status, 200);
  assert.equal(dataResponse.headers.get("content-encoding"), "br");
  assert.ok(Number(dataResponse.headers.get("content-length")) < 620 * 1024);
  const defaultBundle = await dataResponse.json();
  assert.equal(defaultBundle.v, 1);
  assert.equal(defaultBundle.s.length, 40);
  assert.equal(defaultBundle.s[0][0], "SD-001");
  assert.equal(defaultBundle.s[0][4][0], "YB-001");
  assert.ok(defaultBundle.s[0][5].length > 0);

  const scale240 = JSON.parse(readFileSync(resolve(root, "data/scenarios/scale240.json"), "utf8"));
  assert.equal(scale240.s.length, 240);
  assert.equal(scale240.s[239][0], "SD-240");
  assert.equal(scale240.s[239][5].length, 6);

  const empty = JSON.parse(readFileSync(resolve(root, "data/scenarios/empty.json"), "utf8"));
  assert.equal(empty.s.length, 0);

  const long = JSON.parse(readFileSync(resolve(root, "data/scenarios/long.json"), "utf8"));
  assert.equal(long.s[0][5].length, 3200);

  const font = await fetch(`${base}/assets/workbench-sans.woff2`);
  assert.equal(font.status, 200);
  assert.match(font.headers.get("content-type") || "", /font\/woff2/);
  assert.ok((await font.arrayBuffer()).byteLength > 1000);
  const extendedFont = await fetch(`${base}/assets/workbench-extended.woff2`);
  assert.equal(extendedFont.status, 200);
  assert.ok((await extendedFont.arrayBuffer()).byteLength > 1000);

  const style = await fetch(`${base}/assets/workbench.css`, {
    headers: { "Accept-Encoding": "br" }
  });
  assert.equal(style.status, 200);
  assert.equal(style.headers.get("content-encoding"), "br");

  const app = await fetch(`${base}/app.js`, {
    headers: { "Accept-Encoding": "br" }
  });
  assert.equal(app.status, 200);
  assert.match(await app.text(), /mismatchCount/);

  console.log("smoke: static serving, compression, compact data and boundary fixtures are valid");
} finally {
  server.kill("SIGTERM");
}
