import { build as esbuild } from "esbuild";
import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import {
  copyFileSync,
  existsSync,
  mkdirSync,
  readdirSync,
  readFileSync,
  rmSync,
  statSync,
  writeFileSync,
} from "node:fs";
import { dirname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const DIST = resolve(ROOT, "dist");
const ARTIFACTS = resolve(ROOT, "artifacts");

function sha256File(path: string): string {
  return createHash("sha256").update(readFileSync(path)).digest("hex");
}

function walkFiles(dir: string): string[] {
  if (!existsSync(dir)) return [];
  const out: string[] = [];
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const full = join(dir, entry.name);
    if (entry.isDirectory()) out.push(...walkFiles(full));
    else if (entry.isFile()) out.push(full);
  }
  return out.sort();
}

function copyDirContents(src: string, dst: string): void {
  mkdirSync(dst, { recursive: true });
  for (const file of walkFiles(src)) {
    const rel = relative(src, file);
    const target = join(dst, rel);
    mkdirSync(dirname(target), { recursive: true });
    copyFileSync(file, target);
  }
}

function htmlShell(options: {
  title: string;
  mountId: string;
  css: string;
  js: string;
  bodyExtra?: string;
  lang?: string;
}): string {
  const { title, mountId, css, js, bodyExtra = "", lang = "zh-CN" } = options;
  return `<!doctype html>
<html lang="${lang}">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover" />
  <meta name="referrer" content="no-referrer" />
  <title>${title}</title>
  <link rel="stylesheet" href="${css}" />
</head>
<body>
  <div id="${mountId}"></div>
  ${bodyExtra}
  <script src="${js}"></script>
</body>
</html>
`;
}

function kioskWrapper(options: { title: string; src: string; sandbox: string; hostScript?: string }): string {
  const host = options.hostScript ? `  <script src="${options.hostScript}"></script>\n` : "";
  return `<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover" />
  <title>${options.title}</title>
  <style>
    html, body { margin: 0; padding: 0; height: 100%; background: #0e1726; }
    .kiosk-bar { display: flex; align-items: center; gap: 12px; padding: 10px 16px; color: #e8eef8; font: 600 15px/1.4 system-ui, sans-serif; background: #16233a; border-bottom: 1px solid #2c4163; }
    .kiosk-bar .tag { margin-left: auto; font-weight: 400; font-size: 12px; color: #9db0cc; }
    iframe { width: 100%; height: calc(100vh - 53px); border: 0; display: block; background: #0e1726; }
  </style>
</head>
<body>
  <div class="kiosk-bar"><span>${options.title}</span><span class="tag">沙盒 sandbox=&quot;${options.sandbox}&quot;</span></div>
  <iframe src="${options.src}" sandbox="${options.sandbox}" title="展厅页面沙盒容器" allow="autoplay; fullscreen"></iframe>
${host}</body>
</html>
`;
}

async function main(): Promise<void> {
  mkdirSync(ARTIFACTS, { recursive: true });
  rmSync(DIST, { recursive: true, force: true });

  const entryPoints: Record<string, string> = {
    "app/kiosk/assets/kiosk": resolve(ROOT, "src/entries/kiosk.ts"),
    "app/config/assets/config": resolve(ROOT, "src/entries/config.ts"),
    "app/media/assets/media": resolve(ROOT, "src/entries/media.ts"),
    "candidates/config-legacy/assets/config-legacy": resolve(ROOT, "src/candidates/config-legacy.ts"),
    "candidates/media-legacy/assets/media-legacy": resolve(ROOT, "src/candidates/media-legacy.ts"),
    "candidates/config-overtight/assets/config-overtight": resolve(ROOT, "src/candidates/config-overtight.ts"),
    "candidates/media-overtight/assets/media-overtight": resolve(ROOT, "src/candidates/media-overtight.ts"),
  };

  await esbuild({
    entryPoints,
    outdir: DIST,
    bundle: true,
    format: "iife",
    platform: "browser",
    target: ["es2020"],
    sourcemap: false,
    minify: false,
    legalComments: "none",
    logLevel: "warning",
  });
  console.log("[build] esbuild 打包 7 个页面入口完成");

  // 发布档（当前工程收敛产物）
  writeFileSync(resolve(DIST, "app/kiosk/index.html"), htmlShell({ title: "GSB 展厅轮换宿主 · 发布档", mountId: "kiosk-root", css: "./assets/kiosk.css", js: "./assets/kiosk.js" }));
  writeFileSync(resolve(DIST, "app/config/index.html"), htmlShell({ title: "设备状态配置页 · 发布档", mountId: "app", css: "./assets/config.css", js: "./assets/config.js" }));
  writeFileSync(resolve(DIST, "app/media/index.html"), htmlShell({ title: "展陈媒体播放页 · 发布档", mountId: "app", css: "./assets/media.css", js: "./assets/media.js" }));

  mkdirSync(resolve(DIST, "app/config/data"), { recursive: true });
  copyFileSync(resolve(ROOT, "public-data/devices.json"), resolve(DIST, "app/config/data/devices.json"));
  copyFileSync(resolve(ROOT, "public-data/device-status.json"), resolve(DIST, "app/config/data/device-status.json"));
  mkdirSync(resolve(DIST, "app/media/data"), { recursive: true });
  copyFileSync(resolve(ROOT, "public-data/media-manifest.json"), resolve(DIST, "app/media/data/media-manifest.json"));
  copyDirContents(resolve(ROOT, "media-assets/clips"), resolve(DIST, "app/media/clips"));

  // 事故候选：config-legacy（调试入口 + 内部路径泄露）
  writeFileSync(resolve(DIST, "candidates/config-legacy/index.html"), htmlShell({ title: "设备状态配置页 · 候选 config-legacy（暂缓）", mountId: "app", css: "./assets/config-legacy.css", js: "./assets/config-legacy.js" }));
  writeFileSync(resolve(DIST, "candidates/config-legacy/kiosk.html"), kioskWrapper({ title: "配置页候选 config-legacy 沙盒宿主", src: "./index.html", sandbox: "allow-scripts allow-same-origin" }));
  copyDirContents(resolve(ROOT, "candidate-assets/config-legacy"), resolve(DIST, "candidates/config-legacy"));
  mkdirSync(resolve(DIST, "candidates/config-legacy/data"), { recursive: true });
  copyFileSync(resolve(ROOT, "public-data/device-status.json"), resolve(DIST, "candidates/config-legacy/data/device-status.json"));

  // 事故候选：config-overtight（过紧沙盒致初始化崩溃）
  writeFileSync(resolve(DIST, "candidates/config-overtight/index.html"), htmlShell({ title: "设备状态配置页 · 候选 config-overtight（暂缓）", mountId: "app", css: "./assets/config-overtight.css", js: "./assets/config-overtight.js" }));
  writeFileSync(resolve(DIST, "candidates/config-overtight/kiosk.html"), kioskWrapper({ title: "配置页候选 config-overtight 过紧沙盒宿主", src: "./index.html", sandbox: "allow-scripts" }));
  mkdirSync(resolve(DIST, "candidates/config-overtight/data"), { recursive: true });
  copyFileSync(resolve(ROOT, "public-data/device-status.json"), resolve(DIST, "candidates/config-overtight/data/device-status.json"));

  // 事故候选：media-legacy（宿主往来 + 外部主机）
  writeFileSync(resolve(DIST, "candidates/media-legacy/index.html"), htmlShell({ title: "展陈媒体播放页 · 候选 media-legacy（暂缓）", mountId: "app", css: "./assets/media-legacy.css", js: "./assets/media-legacy.js" }));
  writeFileSync(resolve(DIST, "candidates/media-legacy/kiosk.html"), kioskWrapper({ title: "媒体页候选 media-legacy 沙盒宿主", src: "./index.html", sandbox: "allow-scripts allow-same-origin", hostScript: "./kiosk-host.js" }));
  copyFileSync(resolve(ROOT, "candidate-assets/kiosk-host-legacy.js"), resolve(DIST, "candidates/media-legacy/kiosk-host.js"));
  copyDirContents(resolve(ROOT, "media-assets/clips"), resolve(DIST, "candidates/media-legacy/clips"));

  // 事故候选：media-overtight（过紧沙盒致播放初始化崩溃）
  writeFileSync(resolve(DIST, "candidates/media-overtight/index.html"), htmlShell({ title: "展陈媒体播放页 · 候选 media-overtight（暂缓）", mountId: "app", css: "./assets/media-overtight.css", js: "./assets/media-overtight.js" }));
  writeFileSync(resolve(DIST, "candidates/media-overtight/kiosk.html"), kioskWrapper({ title: "媒体页候选 media-overtight 过紧沙盒宿主", src: "./index.html", sandbox: "allow-scripts" }));
  copyDirContents(resolve(ROOT, "media-assets/clips"), resolve(DIST, "candidates/media-overtight/clips"));

  console.log("[build] HTML 外壳与静态资源就位");

  const distFiles = walkFiles(DIST).map((file) => {
    const rel = relative(DIST, file).split(sep()).join("/");
    return { path: `dist/${rel}`, size: statSync(file).size, sha256: sha256File(file) };
  });
  const buildId = createHash("sha256").update(distFiles.map((f) => `${f.path}:${f.sha256}`).join("\n")).digest("hex");

  const sourceRoots = ["src", "scripts", "public-data", "candidate-assets", "media-assets"];
  const sourceHashes: Record<string, string> = {};
  for (const rootName of sourceRoots) {
    for (const file of walkFiles(resolve(ROOT, rootName))) {
      sourceHashes[relative(ROOT, file).split(sep()).join("/")] = sha256File(file);
    }
  }

  const readPkgVersion = (pkg: string): string => {
    try {
      return JSON.parse(readFileSync(resolve(ROOT, "node_modules", pkg, "package.json"), "utf8")).version as string;
    } catch {
      return "unknown";
    }
  };
  let ffmpegVersion = "unknown";
  try {
    ffmpegVersion = execFileSync("ffmpeg", ["-version"], { encoding: "utf8" }).split("\n")[0];
  } catch {
    // 媒体已预生成时不强制
  }

  const manifest = {
    builtAt: new Date().toISOString(),
    command: "npm run build (tsx scripts/build.ts)",
    buildId,
    node: process.version,
    tools: {
      esbuild: readPkgVersion("esbuild"),
      typescript: readPkgVersion("typescript"),
      playwright: readPkgVersion("playwright"),
      tsx: readPkgVersion("tsx"),
      ffmpeg: ffmpegVersion,
      chromiumRevision: "1255 (Chrome for Testing 159.0.8154.6)",
    },
    distFileCount: distFiles.length,
    distFiles,
    sourceHashes,
    trees: {
      publishable: ["dist/app/kiosk/index.html", "dist/app/config/index.html", "dist/app/media/index.html"],
      hold: [
        "dist/candidates/config-legacy/kiosk.html",
        "dist/candidates/config-overtight/kiosk.html",
        "dist/candidates/media-legacy/kiosk.html",
        "dist/candidates/media-overtight/kiosk.html",
      ],
    },
  };
  writeFileSync(resolve(ARTIFACTS, "build-manifest.json"), JSON.stringify(manifest, null, 2), "utf8");
  console.log(`[build] 产物文件 ${distFiles.length} 个，buildId=${buildId.slice(0, 20)}…，清单写入 artifacts/build-manifest.json`);
}

function sep(): string {
  return process.platform === "win32" ? "\\" : "/";
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
