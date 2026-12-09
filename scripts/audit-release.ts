import { spawn } from "node:child_process";
import { existsSync, readdirSync } from "node:fs";
import { mkdir, readdir, readFile, writeFile } from "node:fs/promises";
import { resolve } from "node:path";
import {
  chromium,
  type Browser,
  type BrowserContext,
  type Page,
} from "playwright";
import type {
  PosterFragment,
  PublicFileManifest,
  ReferenceDecision,
} from "../src/types.js";
import {
  analyzeCorpus,
  compareReferences,
} from "../src/validator.js";
import {
  fileManifest,
  percentile,
  readJsonl,
  round,
  sha256,
  stableJson,
} from "../src/util.js";

const ROOT = process.cwd();
const BASE = "http://127.0.0.1:4173";
const VIEWPORT = { width: 1280, height: 720 };
const ARTIFACTS_DIR = resolve(ROOT, "artifacts");
const PROVENANCE_PATH = resolve(ROOT, "provenance/release.json");
const DIST_DIR = resolve(ROOT, "dist");

const EXCLUDED_PROJECT_DIRS = new Set([
  ".git",
  "artifacts",
  "dist",
  "node_modules",
  "provenance",
  "runtime",
  "tooling-build",
  "work",
]);

interface ProvenanceShape {
  releaseToken: string;
  releaseId: string;
  corpus: {
    path: string;
    sha256: string;
    bytes: number;
    fragments: number;
    released: number;
    quarantined: number;
  };
  reference: {
    path: string;
    sha256: string;
    bytes: number;
    decisions: number;
    differences: number;
  };
  project: {
    digest: string;
    files: Array<{ path: string; sha256: string; bytes: number }>;
  };
  public: {
    root: string;
    files: PublicFileManifest[];
  };
  internal: {
    pages: Array<{
      pageIndex: number;
      publicPath: string;
      editorPath: string;
      fragments: Array<{
        internalId: string;
        publicAlias: string;
        title: string;
        blocks: Array<{ internalId: string; publicAlias: string }>;
        anchors: Array<{
          internalId: string;
          publicAlias: string;
          target: string;
        }>;
      }>;
    }>;
  };
  pathScopes: Array<{
    pattern: string;
    scope: string;
    coverage: string;
    basis: string;
  }>;
  contradictionsResolved: Array<Record<string, string>>;
}

interface RectMetric {
  x: number;
  y: number;
  width: number;
  height: number;
}

interface PrimitiveMetric {
  tag: string;
  geometry: Record<string, string>;
  fill: string;
  stroke: string;
  strokeWidth: string;
  opacity: string;
  rect: RectMetric;
}

interface LineMetric {
  text: string;
  rect: RectMetric;
}

interface BlockMetric {
  text: string;
  kind: string;
  box: RectMetric;
  lines: LineMetric[];
}

interface AnchorMetric {
  label: string;
  href: string;
  targetExists: boolean;
}

interface FragmentMetric {
  title: string;
  primitives: PrimitiveMetric[];
  blocks: BlockMetric[];
  anchors: AnchorMetric[];
}

interface PageMetric {
  fragments: FragmentMetric[];
}

interface FidelityComparison {
  pageIndex: number;
  publicPath: string;
  fragmentCount: number;
  checks: {
    title: { total: number; passed: number };
    svgPrimitive: { total: number; passed: number };
    textBlock: { total: number; passed: number };
    anchorTarget: { total: number; passed: number };
  };
  failures: Array<{
    fragmentIndex: number;
    category: string;
    detail: string;
  }>;
}

async function listProjectFiles(directory = ROOT): Promise<string[]> {
  const entries = await readdir(directory, { withFileTypes: true });
  const files: string[] = [];
  for (const entry of entries) {
    const absolute = resolve(directory, entry.name);
    const relative = absolute.slice(ROOT.length + 1).replace(/\\/g, "/");
    if (entry.isDirectory()) {
      if (EXCLUDED_PROJECT_DIRS.has(entry.name)) {
        continue;
      }
      files.push(...(await listProjectFiles(absolute)));
    } else if (entry.isFile()) {
      if (entry.name === ".release-salt" || entry.name.endsWith(".log")) {
        continue;
      }
      files.push(relative);
    }
  }
  return files.sort();
}

async function projectManifest(): Promise<{
  digest: string;
  files: Array<{ path: string; sha256: string; bytes: number }>;
}> {
  const files = await Promise.all(
    (await listProjectFiles()).map(async (path) => {
      const manifest = await fileManifest(resolve(ROOT, path));
      return { path, ...manifest };
    }),
  );
  return { digest: sha256(stableJson(files)), files };
}

async function listDistFiles(): Promise<string[]> {
  const files: string[] = [];
  const walk = async (directory: string): Promise<void> => {
    for (const entry of await readdir(directory, { withFileTypes: true })) {
      const absolute = resolve(directory, entry.name);
      if (entry.isDirectory()) {
        await walk(absolute);
      } else if (entry.isFile()) {
        files.push(absolute.slice(DIST_DIR.length + 1).replace(/\\/g, "/"));
      }
    }
  };
  await walk(DIST_DIR);
  return files.sort();
}

function isExternalUrl(url: string): boolean {
  try {
    const parsed = new URL(url);
    return (
      (parsed.protocol === "http:" || parsed.protocol === "https:") &&
      parsed.hostname !== "127.0.0.1" &&
      parsed.hostname !== "localhost"
    );
  } catch {
    return false;
  }
}

function rectsClose(
  left: RectMetric | undefined,
  right: RectMetric | undefined,
  tolerance = 1,
): boolean {
  return Boolean(
    left &&
      right &&
      Math.abs(left.x - right.x) <= tolerance &&
      Math.abs(left.y - right.y) <= tolerance &&
      Math.abs(left.width - right.width) <= tolerance &&
      Math.abs(left.height - right.height) <= tolerance,
  );
}

function normalizePaint(value: string): string {
  return value.trim().replace(/url\(\s*#[^)]+\s*\)/gi, "url(#local)");
}

function compareMetrics(
  editor: PageMetric,
  release: PageMetric,
  page: ProvenanceShape["internal"]["pages"][number],
): FidelityComparison {
  const result: FidelityComparison = {
    pageIndex: page.pageIndex,
    publicPath: page.publicPath,
    fragmentCount: release.fragments.length,
    checks: {
      title: { total: 0, passed: 0 },
      svgPrimitive: { total: 0, passed: 0 },
      textBlock: { total: 0, passed: 0 },
      anchorTarget: { total: 0, passed: 0 },
    },
    failures: [],
  };
  result.checks.title.total = Math.max(
    editor.fragments.length,
    release.fragments.length,
  );
  if (editor.fragments.length !== release.fragments.length) {
    result.failures.push({
      fragmentIndex: -1,
      category: "fragment-count",
      detail: `editor=${editor.fragments.length}, release=${release.fragments.length}`,
    });
  }
  for (
    let fragmentIndex = 0;
    fragmentIndex <
    Math.max(editor.fragments.length, release.fragments.length);
    fragmentIndex += 1
  ) {
    const expected = editor.fragments[fragmentIndex];
    const actual = release.fragments[fragmentIndex];
    if (!expected || !actual) {
      continue;
    }
    if (expected.title === actual.title) {
      result.checks.title.passed += 1;
    } else {
      result.failures.push({
        fragmentIndex,
        category: "title",
        detail: `${expected.title} != ${actual.title}`,
      });
    }

    result.checks.svgPrimitive.total += Math.max(
      expected.primitives.length,
      actual.primitives.length,
    );
    for (
      let pathIndex = 0;
      pathIndex <
      Math.max(expected.primitives.length, actual.primitives.length);
      pathIndex += 1
    ) {
      const expectedPath = expected.primitives[pathIndex];
      const actualPath = actual.primitives[pathIndex];
      const passed = Boolean(
        expectedPath &&
          actualPath &&
          expectedPath.tag === actualPath.tag &&
          stableJson(expectedPath.geometry) ===
            stableJson(actualPath.geometry) &&
          normalizePaint(expectedPath.fill) === normalizePaint(actualPath.fill) &&
          expectedPath.stroke === actualPath.stroke &&
          expectedPath.strokeWidth === actualPath.strokeWidth &&
          expectedPath.opacity === actualPath.opacity &&
          rectsClose(expectedPath.rect, actualPath.rect, 0.75),
      );
      if (passed) {
        result.checks.svgPrimitive.passed += 1;
      } else {
        result.failures.push({
          fragmentIndex,
          category: "svg-primitive",
          detail: `primitive index ${pathIndex}`,
        });
      }
    }

    result.checks.textBlock.total += Math.max(
      expected.blocks.length,
      actual.blocks.length,
    );
    for (
      let blockIndex = 0;
      blockIndex < Math.max(expected.blocks.length, actual.blocks.length);
      blockIndex += 1
    ) {
      const expectedBlock = expected.blocks[blockIndex];
      const actualBlock = actual.blocks[blockIndex];
      const passed = Boolean(
        expectedBlock &&
          actualBlock &&
          expectedBlock.text === actualBlock.text &&
          expectedBlock.kind === actualBlock.kind &&
          rectsClose(expectedBlock.box, actualBlock.box, 1) &&
          expectedBlock.lines.length === actualBlock.lines.length &&
          expectedBlock.lines.every((line, lineIndex) => {
            const actualLine = actualBlock.lines[lineIndex];
            return Boolean(
              actualLine &&
                line.text === actualLine.text &&
                rectsClose(line.rect, actualLine.rect, 1),
            );
          }),
      );
      if (passed) {
        result.checks.textBlock.passed += 1;
      } else {
        result.failures.push({
          fragmentIndex,
          category: "text-block",
          detail: `block index ${blockIndex}`,
        });
      }
    }

    result.checks.anchorTarget.total += Math.max(
      expected.anchors.length,
      actual.anchors.length,
    );
    for (
      let anchorIndex = 0;
      anchorIndex < Math.max(expected.anchors.length, actual.anchors.length);
      anchorIndex += 1
    ) {
      const expectedAnchor = expected.anchors[anchorIndex];
      const actualAnchor = actual.anchors[anchorIndex];
      const passed = Boolean(
        expectedAnchor &&
          actualAnchor &&
          expectedAnchor.label === actualAnchor.label &&
          actualAnchor.href.length > 0,
      );
      if (passed) {
        result.checks.anchorTarget.passed += 1;
      } else {
        result.failures.push({
          fragmentIndex,
          category: "anchor-target",
          detail: `anchor index ${anchorIndex}`,
        });
      }
    }
  }
  return result;
}

async function collectPageMetrics(page: Page): Promise<PageMetric> {
  return page.evaluate(() => {
    const roundedRect = (rect: DOMRect): {
      x: number;
      y: number;
      width: number;
      height: number;
    } => ({
      x: Math.round(rect.x * 1000) / 1000,
      y: Math.round(rect.y * 1000) / 1000,
      width: Math.round(rect.width * 1000) / 1000,
      height: Math.round(rect.height * 1000) / 1000,
    });
    const lineMetrics = (
      block: HTMLElement,
    ): Array<{
      text: string;
      rect: { x: number; y: number; width: number; height: number };
    }> => {
      const characterRects: Array<{
        character: string;
        rect: DOMRect;
      }> = [];
      const walker = document.createTreeWalker(block, NodeFilter.SHOW_TEXT);
      let textNode = walker.nextNode();
      while (textNode) {
        const node = textNode as Text;
        for (let index = 0; index < node.data.length; index += 1) {
          const range = document.createRange();
          range.setStart(node, index);
          range.setEnd(node, index + 1);
          const rect = range.getBoundingClientRect();
          if (rect.width === 0 && rect.height === 0) {
            continue;
          }
          characterRects.push({ character: node.data[index] ?? "", rect });
        }
        textNode = walker.nextNode();
      }
      const fontSize = Number.parseFloat(
        window.getComputedStyle(block).fontSize,
      );
      const lineThreshold = Math.max(2.5, fontSize * 0.65);
      const lines: Array<{
        text: string;
        rect: { x: number; y: number; width: number; height: number };
      }> = [];
      let current:
        | {
            text: string;
            top: number;
            left: number;
            right: number;
            bottom: number;
          }
        | undefined;
      for (const character of characterRects) {
        const top = character.rect.top;
        if (!current || Math.abs(top - current.top) > lineThreshold) {
          if (current) {
            lines.push({
              text: current.text,
              rect: {
                x: Math.round(current.left * 1000) / 1000,
                y: Math.round(current.top * 1000) / 1000,
                width: Math.round((current.right - current.left) * 1000) / 1000,
                height: Math.round((current.bottom - current.top) * 1000) / 1000,
              },
            });
          }
          current = {
            text: character.character,
            top,
            left: character.rect.left,
            right: character.rect.right,
            bottom: character.rect.bottom,
          };
        } else {
          current.text += character.character;
          current.left = Math.min(current.left, character.rect.left);
          current.right = Math.max(current.right, character.rect.right);
          current.bottom = Math.max(current.bottom, character.rect.bottom);
        }
      }
      if (current) {
        lines.push({
          text: current.text,
          rect: {
            x: Math.round(current.left * 1000) / 1000,
            y: Math.round(current.top * 1000) / 1000,
            width: Math.round((current.right - current.left) * 1000) / 1000,
            height: Math.round((current.bottom - current.top) * 1000) / 1000,
          },
        });
      }
      return lines;
    };
    return {
      fragments: [...document.querySelectorAll("section.fragment")].map(
        (fragment) => {
          const geometryAttributes = [
            "d",
            "x",
            "y",
            "width",
            "height",
            "cx",
            "cy",
            "r",
            "rx",
            "ry",
            "x1",
            "y1",
            "x2",
            "y2",
            "points",
          ];
          const primitives = [
            ...fragment.querySelectorAll(
              "svg path, svg rect, svg circle, svg ellipse, svg line, svg polygon, svg polyline",
            ),
          ].map((primitive) => {
            const geometry: Record<string, string> = {};
            for (const name of geometryAttributes) {
              const value = (primitive.getAttribute(name) ?? "")
                .trim()
                .replace(/\s+/g, " ");
              if (value) {
                geometry[name] = value;
              }
            }
            return {
              tag: primitive.tagName.toLowerCase(),
              geometry,
              fill: primitive.getAttribute("fill") ?? "",
              stroke: primitive.getAttribute("stroke") ?? "",
              strokeWidth:
                primitive.getAttribute("stroke-width") ?? "",
              opacity: primitive.getAttribute("opacity") ?? "",
              rect: roundedRect(primitive.getBoundingClientRect()),
            };
          });
          const blocks = [...fragment.querySelectorAll(".text-block")].map(
            (block) => ({
              text: block.textContent ?? "",
              kind: [...(block as HTMLElement).classList].find((name) =>
                ["heading", "formula", "body", "footnote"].includes(name),
              ) ?? "",
              box: roundedRect(block.getBoundingClientRect()),
              lines: lineMetrics(block as HTMLElement),
            }),
          );
          const anchors = [...fragment.querySelectorAll(".fragment-links a")].map(
            (anchor) => {
              const href = anchor.getAttribute("href") ?? "";
              const target = href.startsWith("#")
                ? document.getElementById(href.slice(1))
                : null;
              return {
                label: anchor.textContent ?? "",
                href,
                targetExists: Boolean(target),
              };
            },
          );
          return {
            title: fragment.querySelector("h2")?.textContent ?? "",
            primitives,
            blocks,
            anchors,
          };
        },
      ),
    };
  });
}

async function waitForPreview(): Promise<void> {
  const deadline = Date.now() + 10_000;
  while (Date.now() < deadline) {
    try {
      const response = await fetch(`${BASE}/index.html`);
      if (response.ok) {
        return;
      }
    } catch {
      // Retry until the preview server is listening.
    }
    await new Promise((resolvePromise) => setTimeout(resolvePromise, 100));
  }
  throw new Error("vite preview did not become ready");
}

async function startPreview(): Promise<ReturnType<typeof spawn>> {
  const viteBinary = resolve(ROOT, "node_modules/.bin/vite");
  const child = spawn(viteBinary, ["preview", "--config", "vite.config.ts"], {
    cwd: ROOT,
    stdio: ["ignore", "pipe", "pipe"],
  });
  let output = "";
  child.stdout?.on("data", (chunk) => {
    output += String(chunk);
  });
  child.stderr?.on("data", (chunk) => {
    output += String(chunk);
  });
  child.on("exit", (code) => {
    if (code && code !== 0) {
      process.stderr.write(`vite preview exited (${code}):\n${output}\n`);
    }
  });
  await waitForPreview();
  return child;
}

function findChromiumExecutable(): string | undefined {
  const roots = [
    process.env.PLAYWRIGHT_BROWSERS_PATH,
    resolve(process.env.FEEDBACK_GATEWAY_HOME ?? "/home/liang", ".cache/ms-playwright"),
    "/home/liang/.cache/ms-playwright",
  ].filter((candidate): candidate is string => Boolean(candidate));
  for (const root of roots) {
    if (!existsSync(root)) {
      continue;
    }
    for (const directory of readdirSync(root).sort().reverse()) {
      if (!directory.startsWith("chromium-")) {
        continue;
      }
      const executable = resolve(
        root,
        directory,
        "chrome-linux64/chrome",
      );
      if (existsSync(executable)) {
        return executable;
      }
    }
  }
  return undefined;
}

async function verifyStructure(): Promise<{
  baseline: {
    fragments: number;
    differences: number;
    released: number;
    rejected: number;
    rejectWithoutEvidence: number;
    partitionSumsToTotal: boolean;
    categoryCounts: Record<string, number>;
  };
  scale3: {
    fragments: number;
    differences: number;
    released: number;
    rejected: number;
    rejectWithoutEvidence: number;
    partitionSumsToTotal: boolean;
    categoryCounts: Record<string, number>;
  };
}> {
  const verify = async (
    name: string,
  ): Promise<{
    fragments: number;
    differences: number;
    released: number;
    rejected: number;
    rejectWithoutEvidence: number;
    partitionSumsToTotal: boolean;
    categoryCounts: Record<string, number>;
  }> => {
    const fragments = await readJsonl<PosterFragment>(
      resolve(ROOT, `corpus/fragments.${name}.jsonl`),
    );
    const reference = await readJsonl<ReferenceDecision>(
      resolve(ROOT, `reference/structure.${name}.jsonl`),
    );
    const decisions = analyzeCorpus(fragments);
    const differences = compareReferences(decisions, reference);
    const released = decisions.filter(
      (decision) => decision.verdict === "release",
    ).length;
    const rejected = decisions.length - released;
    const rejectWithoutEvidence = decisions.filter(
      (decision) =>
        decision.verdict === "reject" && decision.evidenceCount < 1,
    ).length;
    const categoryCounts = decisions.reduce<Record<string, number>>(
      (counts, decision) => {
        for (const issue of decision.issues) {
          counts[issue.category] = (counts[issue.category] ?? 0) + 1;
        }
        return counts;
      },
      {},
    );
    await writeFile(
      resolve(ARTIFACTS_DIR, `structural-${name}.jsonl`),
      `${decisions.map((decision) => JSON.stringify(decision)).join("\n")}\n`,
      "utf8",
    );
    return {
      fragments: fragments.length,
      differences: differences.differences.length,
      released,
      rejected,
      rejectWithoutEvidence,
      partitionSumsToTotal: released + rejected === fragments.length,
      categoryCounts,
    };
  };
  return {
    baseline: await verify("baseline"),
    scale3: await verify("scale3"),
  };
}

function buildSourceMapCandidates(files: PublicFileManifest[]): string[] {
  const candidates = new Set<string>();
  for (const file of files) {
    if (!file.path.endsWith(".html")) {
      candidates.add(`${file.url}.map`);
      continue;
    }
    candidates.add(`${file.url}.map`);
    candidates.add(file.url.replace(/\.html$/, ".map"));
    candidates.add(file.url.replace(/\.html$/, ".js.map"));
  }
  for (const path of [
    "/assets/index.js.map",
    "/assets/main.js.map",
    "/assets/app.js.map",
    "/src/main.ts.map",
    "/src/main.ts",
    "/src/validator.ts",
    "/src/render.ts",
    "/scripts/build-release.ts",
    "/corpus/fragments.baseline.jsonl",
    "/reference/structure.baseline.jsonl",
    "/provenance/release.json",
  ]) {
    candidates.add(path);
  }
  return [...candidates].sort();
}

async function main(): Promise<void> {
  await mkdir(ARTIFACTS_DIR, { recursive: true });
  const preview = await startPreview();
  let browser: Browser | undefined;
  let sharedContext: BrowserContext | undefined;
  let weakContext: BrowserContext | undefined;
  try {
    const provenance = JSON.parse(
      await readFile(PROVENANCE_PATH, "utf8"),
    ) as ProvenanceShape;
    const structure = await verifyStructure();
    const currentProject = await projectManifest();
    const [corpusManifest, referenceManifest] = await Promise.all([
      fileManifest(resolve(ROOT, provenance.corpus.path)),
      fileManifest(resolve(ROOT, provenance.reference.path)),
    ]);
    const distFiles = await listDistFiles();
    const distManifestPaths = provenance.public.files
      .map((file) => file.path.replace(/^dist\//, ""))
      .sort();

    const executablePath = findChromiumExecutable();
    const localChromiumLibraries = resolve(
      ROOT,
      "runtime/chromium-libs/usr/lib/x86_64-linux-gnu",
    );
    if (existsSync(localChromiumLibraries)) {
      process.env.LD_LIBRARY_PATH = [
        localChromiumLibraries,
        process.env.LD_LIBRARY_PATH,
      ]
        .filter(Boolean)
        .join(":");
    }
    browser = await chromium.launch({
      headless: true,
      chromiumSandbox: false,
      ...(executablePath ? { executablePath } : {}),
      args: ["--no-sandbox", "--disable-dev-shm-usage"],
    });
    sharedContext = await browser.newContext({
      viewport: VIEWPORT,
      locale: "zh-CN",
      timezoneId: "Asia/Shanghai",
      serviceWorkers: "block",
    });
    const page = await sharedContext.newPage();
    let contentRequests = 0;
    let externalAttempts = 0;
    let scriptRequests = 0;
    let pageErrors = 0;
    let contentScriptsParsed = 0;
    const externalUrls: string[] = [];
    page.on("request", (request) => {
      contentRequests += 1;
      if (isExternalUrl(request.url())) {
        externalAttempts += 1;
        externalUrls.push(request.url());
      }
      if (request.resourceType() === "script") {
        scriptRequests += 1;
      }
    });
    page.on("pageerror", () => {
      pageErrors += 1;
    });
    await sharedContext.route("**/*", async (route) => {
      const url = route.request().url();
      if (isExternalUrl(url)) {
        externalAttempts += 1;
        externalUrls.push(url);
        await route.abort("blockedbyclient");
      } else {
        await route.continue();
      }
    });
    const cdp = await sharedContext.newCDPSession(page);
    await cdp.send("Debugger.enable");
    cdp.on("Debugger.scriptParsed", (event) => {
      if (event.url?.startsWith(BASE)) {
        contentScriptsParsed += 1;
      }
    });

    const fetchedPublic = new Map<
      string,
      {
        status: number;
        body: Buffer;
        headers: Record<string, string>;
      }
    >();
    for (const file of provenance.public.files) {
      const response = await sharedContext.request.get(`${BASE}${file.url}`);
      fetchedPublic.set(file.url, {
        status: response.status(),
        body: await response.body(),
        headers: response.headers(),
      });
    }
    const publicHashChecks = provenance.public.files.map((file) => {
      const fetched = fetchedPublic.get(file.url);
      return {
        url: file.url,
        expectedStatus: 200,
        actualStatus: fetched?.status ?? 0,
        expectedSha256: file.sha256,
        actualSha256: fetched ? sha256(fetched.body) : "",
        bytesMatch: fetched?.body.byteLength === file.bytes,
      };
    });
    const publicHashesMatch =
      publicHashChecks.every(
        (check) =>
          check.actualStatus === 200 &&
          check.expectedSha256 === check.actualSha256 &&
          check.bytesMatch,
      ) &&
      JSON.stringify(distFiles) === JSON.stringify(distManifestPaths);
    const indexResponse = fetchedPublic.get("/index.html");
    const cspHeader =
      indexResponse?.headers["content-security-policy"] ??
      indexResponse?.headers["Content-Security-Policy"] ??
      "";

    const sourceMapCandidates = buildSourceMapCandidates(
      provenance.public.files,
    );
    const sourceMapResponses = await Promise.all(
      sourceMapCandidates.map(async (url) => {
        const response = await sharedContext!.request.get(`${BASE}${url}`);
        const body = await response.text();
        return {
          url,
          status: response.status(),
          contentType: response.headers()["content-type"] ?? "",
          looksLikeMap:
            /sourceMappingURL|sourcesContent|mappings/i.test(body) ||
            /application\/json|javascript/i.test(
              response.headers()["content-type"] ?? "",
            ),
        };
      }),
    );
    const obtainableMapFiles = sourceMapResponses.filter(
      (response) =>
        response.status >= 200 &&
        response.status < 300 &&
        response.looksLikeMap,
    );
    const mapStatusCounts = sourceMapResponses.reduce<Record<string, number>>(
      (counts, response) => {
        const key = String(response.status);
        counts[key] = (counts[key] ?? 0) + 1;
        return counts;
      },
      {},
    );

    const cluePattern =
      /sourceMappingURL|sourcesContent|webpack:\/\/|node_modules\/|corpus\/|reference\/|provenance\/|scripts\/|src\/|fragment-[0-9]|formula-[0-9]|footnote-[0-9]|anchor-formula-|\.ts\.map|\.js\.map|<script\b|https?:\/\/|\son[a-z]+\s*=/i;
    const clueEntries: Array<{ url: string; matches: string[] }> = [];
    let embeddedScriptTagEntries = 0;
    let externalUrlReferenceEntries = 0;
    for (const file of provenance.public.files) {
      const fetched = fetchedPublic.get(file.url);
      if (!fetched) {
        continue;
      }
      const body = fetched.body.toString("utf8");
      embeddedScriptTagEntries += (body.match(/<script\b/gi) ?? []).length;
      externalUrlReferenceEntries += (body.match(/https?:\/\//gi) ?? []).length;
      const matches = body.match(cluePattern);
      if (matches) {
        clueEntries.push({ url: file.url, matches: [...new Set(matches)] });
      }
    }

    const fidelityComparisons: FidelityComparison[] = [];
    for (const pageEntry of provenance.internal.pages) {
      const editorHtml = await readFile(
        resolve(ROOT, pageEntry.editorPath),
        "utf8",
      );
      await page.setContent(editorHtml, { waitUntil: "load" });
      await page.evaluate(() => window.scrollTo(0, 0));
      const editorMetrics = await collectPageMetrics(page);
      await page.goto(`${BASE}${pageEntry.publicPath}`, {
        waitUntil: "load",
        timeout: 10_000,
      });
      await page.evaluate(() => window.scrollTo(0, 0));
      const releaseMetrics = await collectPageMetrics(page);
      fidelityComparisons.push(
        compareMetrics(editorMetrics, releaseMetrics, pageEntry),
      );
    }

    const anchorChecks: Array<{
      pageIndex: number;
      alias: string;
      hashPresent: boolean;
      targetExists: boolean;
      targetVisible: boolean;
    }> = [];
    for (const pageEntry of provenance.internal.pages) {
      await page.goto(`${BASE}${pageEntry.publicPath}`, {
        waitUntil: "load",
        timeout: 10_000,
      });
      for (const fragment of pageEntry.fragments) {
        await page.evaluate((alias) => {
          window.location.hash = "";
          window.location.hash = alias;
        }, fragment.publicAlias);
        await page.waitForTimeout(4);
        anchorChecks.push(
          await page.evaluate((alias) => {
            const target = document.getElementById(alias);
            const rect = target?.getBoundingClientRect();
            return {
              pageIndex: -1,
              alias,
              hashPresent: window.location.hash === `#${alias}`,
              targetExists: Boolean(target),
              targetVisible: Boolean(
                rect &&
                  rect.top < window.innerHeight &&
                  rect.bottom > 0,
              ),
            };
          }, fragment.publicAlias).then((result) => ({
            ...result,
            pageIndex: pageEntry.pageIndex,
          })),
        );
      }
    }
    const passedAnchorChecks = anchorChecks.filter(
      (check) =>
        check.hashPresent && check.targetExists && check.targetVisible,
    ).length;

    const anchorLinkSources: Array<{
      sourcePage: number;
      label: string;
      targetUrl: string;
    }> = [];
    for (const pageEntry of provenance.internal.pages) {
      await page.goto(`${BASE}${pageEntry.publicPath}`, {
        waitUntil: "load",
        timeout: 10_000,
      });
      const links = await page.evaluate(() =>
        [...document.querySelectorAll(".fragment-links a")].map((anchor) => ({
          label: anchor.textContent ?? "",
          targetUrl: new URL(
            anchor.getAttribute("href") ?? "",
            window.location.href,
          ).href,
        })),
      );
      for (const link of links) {
        anchorLinkSources.push({
          sourcePage: pageEntry.pageIndex,
          ...link,
        });
      }
    }
    const uniqueAnchorTargetUrls = [
      ...new Set(anchorLinkSources.map((link) => link.targetUrl)),
    ];
    const anchorTargetResults = new Map<
      string,
      {
        hashPresent: boolean;
        targetExists: boolean;
        targetVisible: boolean;
      }
    >();
    for (const targetUrl of uniqueAnchorTargetUrls) {
      await page.goto(targetUrl, {
        waitUntil: "domcontentloaded",
        timeout: 10_000,
      });
      const expectedHash = new URL(targetUrl).hash.slice(1);
      anchorTargetResults.set(
        targetUrl,
        await page.evaluate((hash) => {
          const target = document.getElementById(hash);
          const rect = target?.getBoundingClientRect();
          return {
            hashPresent: window.location.hash === `#${hash}`,
            targetExists: Boolean(target),
            targetVisible: Boolean(
              rect &&
                rect.top < window.innerHeight &&
                rect.bottom > 0,
            ),
          };
        }, expectedHash),
      );
    }
    const anchorLinkChecks = anchorLinkSources.map((link) => ({
      ...link,
      passed: Boolean(
        anchorTargetResults.get(link.targetUrl)?.hashPresent &&
          anchorTargetResults.get(link.targetUrl)?.targetExists &&
          anchorTargetResults.get(link.targetUrl)?.targetVisible,
      ),
    }));
    const passedAnchorLinkChecks = anchorLinkChecks.filter(
      (check) => check.passed,
    ).length;

    const probeExecuted = await page.evaluate(
      () => Boolean((globalThis as { __posterProbe?: unknown }).__posterProbe),
    );
    const documentScripts = await page.evaluate(
      () => document.querySelectorAll("script").length,
    );

    weakContext = await browser.newContext({
      viewport: VIEWPORT,
      locale: "zh-CN",
      timezoneId: "Asia/Shanghai",
      serviceWorkers: "block",
    });
    const weakPage = await weakContext.newPage();
    let weakExternalAttempts = 0;
    weakPage.on("request", (request) => {
      if (isExternalUrl(request.url())) {
        weakExternalAttempts += 1;
      }
    });
    await weakContext.route("**/*", async (route) => {
      if (isExternalUrl(route.request().url())) {
        weakExternalAttempts += 1;
        await route.abort("blockedbyclient");
      } else {
        await route.continue();
      }
    });
    const weakCdp = await weakContext.newCDPSession(weakPage);
    await weakCdp.send("Network.enable");
    await weakCdp.send("Network.setCacheDisabled", { cacheDisabled: true });
    await weakCdp.send("Network.emulateNetworkConditions", {
      offline: false,
      latency: 200,
      downloadThroughput: 187_500,
      uploadThroughput: 93_750,
      connectionType: "cellular3g",
    });
    const startedAt = Date.now();
    await weakPage.goto(`${BASE}/index.html`, {
      waitUntil: "domcontentloaded",
      timeout: 15_000,
    });
    await weakPage.waitForFunction(
      () => {
        const cards = [...document.querySelectorAll("section.fragment")];
        if (cards.length < 3) {
          return false;
        }
        return cards.slice(0, 3).every((card) => {
          const title = card.querySelector("h2");
          const firstPath = card.querySelector("svg path");
          if (!title || !firstPath) {
            return false;
          }
          const titleRect = title.getBoundingClientRect();
          const pathRect = firstPath.getBoundingClientRect();
          return (
            titleRect.top < window.innerHeight &&
            titleRect.bottom > 0 &&
            pathRect.top < window.innerHeight &&
            pathRect.bottom > 0
          );
        });
      },
      undefined,
      { timeout: 10_000 },
    );
    const readableMs = Date.now() - startedAt;
    const weakViewportFragments = await weakPage.evaluate(() => {
      return [...document.querySelectorAll("section.fragment")].filter(
        (card) => {
          const title = card.querySelector("h2");
          const firstPath = card.querySelector("svg path");
          if (!title || !firstPath) {
            return false;
          }
          const titleRect = title.getBoundingClientRect();
          const pathRect = firstPath.getBoundingClientRect();
          return (
            titleRect.top < window.innerHeight &&
            titleRect.bottom > 0 &&
            pathRect.top < window.innerHeight &&
            pathRect.bottom > 0
          );
        },
      ).length;
    });
    const navigationTiming = await weakPage.evaluate(() => {
      const navigation = performance.getEntriesByType(
        "navigation",
      )[0] as PerformanceNavigationTiming | undefined;
      return {
        duration: navigation?.duration ?? 0,
        transferSize: navigation?.transferSize ?? 0,
        encodedBodySize: navigation?.encodedBodySize ?? 0,
        domContentLoaded: navigation?.domContentLoadedEventEnd ?? 0,
      };
    });
    const weakScriptRequests = await weakPage.evaluate(
      () => document.querySelectorAll("script").length,
    );
    await weakContext.close();
    weakContext = undefined;

    const allChecks = fidelityComparisons.flatMap((comparison) =>
      Object.values(comparison.checks),
    );
    const totalChecks = allChecks.reduce(
      (sum, check) => sum + check.total,
      0,
    );
    const passedChecks = allChecks.reduce(
      (sum, check) => sum + check.passed,
      0,
    );
    const categoryRates = {
      title: (() => {
        const total = fidelityComparisons.reduce(
          (sum, item) => sum + item.checks.title.total,
          0,
        );
        const passed = fidelityComparisons.reduce(
          (sum, item) => sum + item.checks.title.passed,
          0,
        );
        return total === 0 ? 1 : passed / total;
      })(),
      svgPrimitive: (() => {
        const total = fidelityComparisons.reduce(
          (sum, item) => sum + item.checks.svgPrimitive.total,
          0,
        );
        const passed = fidelityComparisons.reduce(
          (sum, item) => sum + item.checks.svgPrimitive.passed,
          0,
        );
        return total === 0 ? 1 : passed / total;
      })(),
      textBlock: (() => {
        const total = fidelityComparisons.reduce(
          (sum, item) => sum + item.checks.textBlock.total,
          0,
        );
        const passed = fidelityComparisons.reduce(
          (sum, item) => sum + item.checks.textBlock.passed,
          0,
        );
        return total === 0 ? 1 : passed / total;
      })(),
      anchorTarget: (() => {
        const total = fidelityComparisons.reduce(
          (sum, item) => sum + item.checks.anchorTarget.total,
          0,
        );
        const passed = fidelityComparisons.reduce(
          (sum, item) => sum + item.checks.anchorTarget.passed,
          0,
        );
        return total === 0 ? 1 : passed / total;
      })(),
    };
    const fidelityRate = totalChecks === 0 ? 0 : passedChecks / totalChecks;
    const failures = fidelityComparisons.flatMap((comparison) =>
      comparison.failures.map((failure) => ({
        pageIndex: comparison.pageIndex,
        publicPath: comparison.publicPath,
        ...failure,
      })),
    );
    const pageRates = fidelityComparisons.map((comparison) => {
      const checks = Object.values(comparison.checks);
      const total = checks.reduce((sum, check) => sum + check.total, 0);
      const passed = checks.reduce((sum, check) => sum + check.passed, 0);
      return {
        pageIndex: comparison.pageIndex,
        publicPath: comparison.publicPath,
        rate: total === 0 ? 1 : passed / total,
      };
    });

    const releasedFragments = provenance.internal.pages.reduce(
      (sum, pageEntry) => sum + pageEntry.fragments.length,
      0,
    );
    const requestSummary = {
      contentRequests,
      externalAttempts,
      externalUrls: [...new Set(externalUrls)],
      scriptRequests,
      contentScriptsParsed,
      documentScripts,
      pageErrors,
      probeExecuted,
    };
    const report = {
      generatedAt: new Date().toISOString(),
      releaseToken: provenance.releaseToken,
      releaseId: provenance.releaseId,
      structuralVerification: {
        ...structure,
        zeroDifference:
          structure.baseline.differences === 0 &&
          structure.scale3.differences === 0,
      },
      provenanceVerification: {
        corpusHashMatches:
          corpusManifest.sha256 === provenance.corpus.sha256 &&
          corpusManifest.bytes === provenance.corpus.bytes,
        referenceHashMatches:
          referenceManifest.sha256 === provenance.reference.sha256 &&
          referenceManifest.bytes === provenance.reference.bytes,
        projectDigestMatches:
          currentProject.digest === provenance.project.digest,
        publicHashesMatch,
        publicHashChecks,
        publicHashMismatches: publicHashChecks.filter(
          (check) =>
            check.actualStatus !== 200 ||
            check.expectedSha256 !== check.actualSha256 ||
            !check.bytesMatch,
        ),
        publicFileCount: provenance.public.files.length,
        distFileCount: distFiles.length,
        releaseTokenPresentInIndex: Boolean(
          fetchedPublic
            .get("/index.html")
            ?.body.toString("utf8")
            .includes(provenance.releaseToken),
        ),
        cspHeader,
      },
      artifactClueAudit: {
        sourceMapCandidates: sourceMapCandidates.length,
        sourceMapStatusCounts: mapStatusCounts,
        sourceMapChecks: sourceMapResponses,
        obtainableSourceMapFiles: obtainableMapFiles,
        clueScanFileCount: provenance.public.files.length,
        clueEntryCount: clueEntries.length,
        clueEntries,
        embeddedScriptTagEntries,
        externalUrlReferenceEntries,
        jsAssetPaths: provenance.public.files
          .filter((file) => file.path.endsWith(".js"))
          .map((file) => file.path),
        mapAssetPaths: provenance.public.files
          .filter((file) => file.path.endsWith(".map"))
          .map((file) => file.path),
        pathScopes: provenance.pathScopes,
        contradictionsResolved: provenance.contradictionsResolved,
      },
      browserSession: {
        browser: "local Chromium via Playwright",
        browserLaunches: 1,
        sharedAuditContexts: 1,
        weakNetworkContexts: 1,
        sharedSessionRequests: requestSummary,
        releasedFragments,
        pagesRendered: fidelityComparisons.length,
      },
      renderingFidelity: {
        totalChecks,
        passedChecks,
        fidelityRate,
        categoryRates,
        minimumPageRate: Math.min(...pageRates.map((item) => item.rate)),
        pageRates,
        failures,
        anchorJumpChecks: {
          total: anchorChecks.length,
          passed: passedAnchorChecks,
          failures: anchorChecks.filter(
            (check) =>
              !check.hashPresent ||
              !check.targetExists ||
              !check.targetVisible,
          ),
        },
        anchorLinkChecks: {
          total: anchorLinkChecks.length,
          passed: passedAnchorLinkChecks,
          uniqueTargetUrls: uniqueAnchorTargetUrls.length,
          failures: anchorLinkChecks.filter((check) => !check.passed),
        },
      },
      weakNetwork: {
        profile: {
          bandwidth: "1.5 Mbps",
          roundTripTimeMs: 200,
          coldCache: true,
          downloadThroughputBytesPerSecond: 187_500,
        },
        readableMs,
        limitMs: 2_500,
        firstViewportFragments: weakViewportFragments,
        minimumFirstViewportFragments: 3,
        externalAttempts: weakExternalAttempts,
        scriptElements: weakScriptRequests,
        navigationTiming,
      },
      verdict: {
        structuralZeroDifference:
          structure.baseline.differences === 0 &&
          structure.scale3.differences === 0,
        provenanceReproducible: false,
        zeroExternalRequests: externalAttempts === 0 && weakExternalAttempts === 0,
        zeroContentScripts:
          scriptRequests === 0 &&
          documentScripts === 0 &&
          contentScriptsParsed === 0 &&
          !probeExecuted,
        renderingFidelityAtLeast98Percent: fidelityRate >= 0.98,
        anchorTargetsAtLeast98Percent:
          (anchorChecks.length === 0 && anchorLinkChecks.length === 0) ||
          (passedAnchorChecks + passedAnchorLinkChecks) /
            (anchorChecks.length + anchorLinkChecks.length) >=
            0.98,
        noObtainableSourceMaps: obtainableMapFiles.length === 0,
        noInternalStructureClues: clueEntries.length === 0,
        weakNetworkReadableWithinLimit: readableMs <= 2_500,
        firstViewportHasAtLeastThree: weakViewportFragments >= 3,
      },
    };
    report.verdict.provenanceReproducible =
      report.provenanceVerification.corpusHashMatches &&
      report.provenanceVerification.referenceHashMatches &&
      report.provenanceVerification.projectDigestMatches &&
      report.provenanceVerification.publicHashesMatch &&
      report.provenanceVerification.releaseTokenPresentInIndex;

    const checks = Object.values(report.verdict);
    const passed = checks.filter(Boolean).length;
    await writeFile(
      resolve(ARTIFACTS_DIR, "browser-audit.json"),
      `${JSON.stringify(report, null, 2)}\n`,
      "utf8",
    );
    await writeFile(
      resolve(ARTIFACTS_DIR, "browser-audit.md"),
      `# 浏览器与发布审计\n\n- 发布 token: \`${report.releaseToken}\`\n- 结构判定差异: baseline ${structure.baseline.differences} / ${structure.baseline.fragments}，scale3 ${structure.scale3.differences} / ${structure.scale3.fragments}\n- 外联尝试: ${externalAttempts + weakExternalAttempts}；内容脚本解析: ${contentScriptsParsed}；页面 script 元素/脚本请求: ${documentScripts}/${scriptRequests}\n- 渲染保真: ${round(fidelityRate * 100, 3)}%（${passedChecks}/${totalChecks}）\n- 分享页锚点: ${passedAnchorChecks}/${anchorChecks.length}；片段内链接目标: ${passedAnchorLinkChecks}/${anchorLinkChecks.length}（${uniqueAnchorTargetUrls.length} 个唯一目标 URL）\n- 可取得源码映射: ${obtainableMapFiles.length}；内部结构线索条目: ${clueEntries.length}\n- 弱网可读: ${readableMs} ms；首屏完整片段: ${weakViewportFragments}\n- 审计项通过: ${passed}/${checks.length}\n`,
      "utf8",
    );
    process.stdout.write(
      `${JSON.stringify(
        {
          releaseToken: report.releaseToken,
          structuralDifferences:
            structure.baseline.differences + structure.scale3.differences,
          externalAttempts:
            externalAttempts + weakExternalAttempts,
          contentScriptsParsed,
          fidelityRate,
          checks: `${passed}/${checks.length}`,
          mapFiles: obtainableMapFiles.length,
          clueEntries: clueEntries.length,
          readableMs,
          firstViewportFragments: weakViewportFragments,
        },
        null,
        2,
      )}\n`,
    );
  } finally {
    await weakContext?.close().catch(() => undefined);
    await sharedContext?.close().catch(() => undefined);
    await browser?.close().catch(() => undefined);
    preview.kill("SIGTERM");
  }
}

await main();
