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
server.stdout.on("data", (chunk) => {
  serverOutput += chunk;
});
server.stderr.on("data", (chunk) => {
  serverOutput += chunk;
});

async function waitForServer() {
  const deadline = Date.now() + 8000;
  while (Date.now() < deadline) {
    try {
      const response = await fetch(`${base}/health`);
      if (response.ok) return;
    } catch {
      // The local server is still starting.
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
  assert.match(page.headers.get("content-encoding") || "", /^(br|gzip)$/);
  assert.match(page.headers.get("content-type") || "", /text\/html/);
  const html = await page.text();
  assert.match(html, /闸口值班工作台/);
  assert.match(html, /data-testid="yard-table"/);
  assert.match(html, /data-testid="table-header-row"/);
  assert.match(html, /gantry-var\.woff2/);

  const cssMatch = html.match(/href="([^"]+\.css)"/);
  assert.ok(cssMatch, "built HTML should reference a stylesheet");
  const css = await fetch(`${base}${cssMatch[1]}`, {
    headers: { "Accept-Encoding": "br, gzip" }
  });
  assert.equal(css.status, 200);
  assert.match(css.headers.get("content-type") || "", /text\/css/);
  assert.match(css.headers.get("content-encoding") || "", /^(br|gzip)$/);

  const jsMatch = html.match(/src="([^"]+\.js)"/);
  assert.ok(jsMatch, "built HTML should reference a script");
  const script = await fetch(`${base}${jsMatch[1]}`, {
    headers: { "Accept-Encoding": "br, gzip" }
  });
  assert.equal(script.status, 200);
  assert.match(script.headers.get("content-type") || "", /javascript/);

  const font = await fetch(`${base}/assets/gantry-var.woff2`);
  assert.equal(font.status, 200);
  assert.match(font.headers.get("content-type") || "", /font\/woff2/);
  assert.ok((await font.arrayBuffer()).byteLength > 50_000);

  const fontManifest = JSON.parse(readFileSync(resolve(root, "data/font-manifest.json"), "utf8"));
  assert.equal(fontManifest.family, "Gantry Variable");
  assert.deepEqual(
    fontManifest.axes.map((axis) => axis.tag).sort(),
    ["wdth", "wght"]
  );
  assert.equal(fontManifest.axes.find((axis) => axis.tag === "wdth").min, 75);
  assert.equal(fontManifest.axes.find((axis) => axis.tag === "wght").max, 900);

  const expectations = {
    empty: 0,
    single: 1,
    base: 2000,
    scale3x: 5998
  };
  for (const [scenario, expected] of Object.entries(expectations)) {
    const response = await fetch(`${base}/data/scenarios/${scenario}.json`, {
      headers: { "Accept-Encoding": "br, gzip" }
    });
    assert.equal(response.status, 200);
    const payload = await response.json();
    assert.equal(payload.schema, "gantry-yard-workbench/v1");
    assert.equal(payload.rows.length, expected);
    assert.equal(payload.zones.reduce((sum, zone) => sum + zone.total, 0), expected);
    assert.equal(payload.zones.reduce((sum, zone) => sum + zone.statusSum, 0), expected);
  }

  const baseData = JSON.parse(readFileSync(resolve(root, "public/data/scenarios/base.json"), "utf8"));
  assert.deepEqual(
    baseData.zones.map((zone) => [zone.id, zone.total]),
    [
      ["A01", 1740],
      ["B02", 1],
      ["C03", 0],
      ["D04", 259]
    ]
  );
  assert.equal(baseData.zones.find((zone) => zone.id === "C03").empty, true);
  assert.equal(
    baseData.zones.find((zone) => zone.id === "A01").statuses.reduce((sum, group) => sum + group.count, 0),
    1740
  );

  console.log("smoke: static serving, compression, font axes, scenario sizes and groups are valid");
} finally {
  server.kill("SIGTERM");
}
