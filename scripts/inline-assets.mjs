import { readFile, writeFile, readdir } from "node:fs/promises";
import { existsSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const scriptDir = dirname(fileURLToPath(import.meta.url));
const distRoot = resolve(scriptDir, "..", "dist");
const indexPath = join(distRoot, "index.html");

if (!existsSync(indexPath)) {
  throw new Error("dist/index.html is missing; run vite build before inline-assets");
}

let html = await readFile(indexPath, "utf8");
const assetFiles = await readdir(join(distRoot, "assets")).catch(() => []);
const cssFile = assetFiles.find((name) => name.endsWith(".css"));
const jsFile = assetFiles.find((name) => name.endsWith(".js"));

if (cssFile) {
  const css = await readFile(join(distRoot, "assets", cssFile), "utf8");
  html = html.replace(/<link\b[^>]*\brel=["']stylesheet["'][^>]*>\s*/gi, () =>
    `<style data-inlined-css>${css}</style>\n`
  );
}

if (jsFile) {
  const js = await readFile(join(distRoot, "assets", jsFile), "utf8");
  const safeJs = js.replaceAll("</script", "<\\/script");
  html = html.replace(/<script\b[^>]*\btype=["']module["'][^>]*\bsrc=["']\/assets\/[^"']+\.js["'][^>]*>\s*<\/script>\s*/gi, () =>
    `<script type="module" data-inlined-entry>${safeJs}</script>\n`
  );
}

await writeFile(indexPath, html, "utf8");
console.log(`inlined ${cssFile ?? "no-css"} and ${jsFile ?? "no-js"} into dist/index.html`);
