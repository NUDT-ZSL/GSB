import { spawn } from "node:child_process";
import { randomBytes } from "node:crypto";
import {
  mkdir,
  readFile,
  readdir,
  stat,
  writeFile,
} from "node:fs/promises";
import { resolve } from "node:path";
import { buildPage, type PageTokens } from "../src/render.js";
import type {
  FragmentDecision,
  PathScope,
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
  hmacToken,
  pathExists,
  publicUrlForPath,
  readJsonl,
  sha256,
  sortPublicManifest,
  stableJson,
} from "../src/util.js";

const ROOT = process.cwd();
const CORPUS_PATH = resolve(ROOT, "corpus/fragments.baseline.jsonl");
const REFERENCE_PATH = resolve(ROOT, "reference/structure.baseline.jsonl");
const WORK_DIR = resolve(ROOT, "work");
const RELEASE_SRC_DIR = resolve(WORK_DIR, "release-src");
const EDITOR_DIR = resolve(WORK_DIR, "editor-pages");
const DIST_DIR = resolve(ROOT, "dist");
const PROVENANCE_DIR = resolve(ROOT, "provenance");
const ARTIFACTS_DIR = resolve(ROOT, "artifacts");
const SALT_PATH = resolve(ROOT, ".release-salt");
const PAGE_SIZE = 12;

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

async function getSalt(): Promise<string> {
  if (await pathExists(SALT_PATH)) {
    return (await readFile(SALT_PATH, "utf8")).trim();
  }
  const salt = randomBytes(32).toString("hex");
  await writeFile(SALT_PATH, `${salt}\n`, "utf8");
  return salt;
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
      if (
        entry.name === ".release-salt" ||
        entry.name.endsWith(".log")
      ) {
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
  return {
    digest: sha256(stableJson(files)),
    files,
  };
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

async function buildPublicManifest(): Promise<PublicFileManifest[]> {
  const files = await listDistFiles();
  const manifest = await Promise.all(
    files.map(async (path) => {
      const absolute = resolve(DIST_DIR, path);
      const metadata = await fileManifest(absolute);
      return {
        url: publicUrlForPath(`dist/${path}`),
        path: `dist/${path}`,
        ...metadata,
      };
    }),
  );
  return sortPublicManifest(manifest);
}

function aliases(
  secret: string,
  releaseToken: string,
  fragments: PosterFragment[],
): {
  fragmentAliases: Map<string, string>;
  blockAliases: Map<string, string>;
  anchorAliases: Map<string, string>;
  targetAliases: Map<string, string>;
  targetFragments: Map<string, number>;
  fragmentPages: Map<string, number>;
  pages: PosterFragment[][];
} {
  const pages: PosterFragment[][] = [];
  for (let index = 0; index < fragments.length; index += PAGE_SIZE) {
    pages.push(fragments.slice(index, index + PAGE_SIZE));
  }
  const fragmentAliases = new Map<string, string>();
  const blockAliases = new Map<string, string>();
  const anchorAliases = new Map<string, string>();
  const targetAliases = new Map<string, string>();
  const targetFragments = new Map<string, number>();
  const fragmentPages = new Map<string, number>();

  pages.forEach((pageFragments, pageIndex) => {
    for (const fragment of pageFragments) {
      fragmentPages.set(fragment.id, pageIndex);
      fragmentAliases.set(
        fragment.id,
        `f-${hmacToken(secret, `${releaseToken}:fragment:${fragment.id}`, 12)}`,
      );
      targetFragments.set(fragment.id, pageIndex);
    }
  });
  for (const fragment of fragments) {
    for (const block of fragment.blocks) {
      blockAliases.set(
        block.id,
        `b-${hmacToken(secret, `${releaseToken}:block:${block.id}`, 12)}`,
      );
      targetFragments.set(block.id, fragmentPages.get(fragment.id) ?? 0);
    }
    for (const anchor of fragment.anchors) {
      anchorAliases.set(
        anchor.id,
        `a-${hmacToken(secret, `${releaseToken}:anchor:${anchor.id}`, 12)}`,
      );
      targetFragments.set(anchor.id, fragmentPages.get(fragment.id) ?? 0);
    }
  }
  for (const fragment of fragments) {
    targetAliases.set(
      fragment.id,
      fragmentAliases.get(fragment.id) ?? fragment.id,
    );
    for (const block of fragment.blocks) {
      targetAliases.set(block.id, blockAliases.get(block.id) ?? block.id);
    }
    for (const anchor of fragment.anchors) {
      targetAliases.set(anchor.id, anchorAliases.get(anchor.id) ?? anchor.id);
    }
  }
  return {
    fragmentAliases,
    blockAliases,
    anchorAliases,
    targetAliases,
    targetFragments,
    fragmentPages,
    pages,
  };
}

async function runViteBuild(): Promise<void> {
  const viteBinary = resolve(ROOT, "node_modules/.bin/vite");
  await new Promise<void>((resolvePromise, rejectPromise) => {
    const child = spawn(viteBinary, ["build", "--config", "vite.config.ts"], {
      cwd: ROOT,
      stdio: "inherit",
      env: { ...process.env, NODE_ENV: "production" },
    });
    child.on("error", rejectPromise);
    child.on("exit", (code) => {
      if (code === 0) {
        resolvePromise();
      } else {
        rejectPromise(new Error(`vite build exited with code ${code}`));
      }
    });
  });
}

function pathScopes(): PathScope[] {
  return [
    {
      pattern: "dist/index.html",
      scope: "public-shared",
      coverage: "共享链接首页，承载第一组合法片段和本页目录锚点。",
      basis: "Vite build 的 index 入口，位于实际托管的 dist 根目录。",
    },
    {
      pattern: "dist/pages/*.html",
      scope: "public-shared",
      coverage: "全部合法片段的分页共享视图；文件名与片段编号无关。",
      basis: "Vite build 的 page 入口，位于实际托管的 dist/pages。",
    },
    {
      pattern: "dist/**",
      scope: "public-shared",
      coverage: "Vite 实际产物根；审计逐文件枚举，不依赖目录声明。",
      basis: "vite preview 仅以 dist 为服务根。",
    },
    {
      pattern: "corpus/**",
      scope: "internal-only",
      coverage: "输入语料、规模档与批次语料。",
      basis: "不复制进 dist，vite preview 无法访问。",
    },
    {
      pattern: "reference/**",
      scope: "internal-only",
      coverage: "独立结构参考结论。",
      basis: "仅构建与判定进程读取。",
    },
    {
      pattern: "src/**",
      scope: "internal-only",
      coverage: "判定、清洗、渲染源码与内部模块标识。",
      basis: "Vite 页面不含模块脚本，源码不复制进 dist。",
    },
    {
      pattern: "scripts/**",
      scope: "internal-only",
      coverage: "生成、构建、审计与基准脚本。",
      basis: "位于 dist 外，静态服务不可达。",
    },
    {
      pattern: "provenance/**",
      scope: "internal-only",
      coverage: "发布 token 到片段、页面、源码的复核映射。",
      basis: "仅内部保留，不进入 dist。",
    },
    {
      pattern: "runtime/**",
      scope: "internal-only",
      coverage: "本地 Chromium 的隔离 NSS/NSPR 运行库。",
      basis: "位于 dist 外，仅注入浏览器进程的 LD_LIBRARY_PATH。",
    },
    {
      pattern: "dist/**/*.map",
      scope: "forbidden",
      coverage: "任意 source map 候选路径。",
      basis: "sourcemap=false 且 emptyOutDir=true；审计对响应逐一确认 404。",
    },
  ];
}

async function main(): Promise<void> {
  const [salt, corpus, reference] = await Promise.all([
    getSalt(),
    readJsonl<PosterFragment>(CORPUS_PATH),
    readJsonl<ReferenceDecision>(REFERENCE_PATH),
  ]);
  const decisions = analyzeCorpus(corpus);
  const differences = compareReferences(decisions, reference);
  if (differences.differences.length > 0) {
    throw new Error(
      `Structural reference mismatch: ${differences.differences.length} fragments`,
    );
  }

  await Promise.all([
    mkdir(RELEASE_SRC_DIR, { recursive: true }),
    mkdir(resolve(RELEASE_SRC_DIR, "pages"), { recursive: true }),
    mkdir(EDITOR_DIR, { recursive: true }),
    mkdir(PROVENANCE_DIR, { recursive: true }),
    mkdir(ARTIFACTS_DIR, { recursive: true }),
  ]);

  const currentProject = await projectManifest();
  const [corpusManifest, referenceManifest] = await Promise.all([
    fileManifest(CORPUS_PATH),
    fileManifest(REFERENCE_PATH),
  ]);
  const releaseToken = hmacToken(
    salt,
    `${currentProject.digest}:${corpusManifest.sha256}:${referenceManifest.sha256}`,
    20,
  );
  const releaseId = sha256(
    stableJson({
      projectDigest: currentProject.digest,
      corpusDigest: corpusManifest.sha256,
      referenceDigest: referenceManifest.sha256,
      releaseToken,
    }),
  );
  const releaseFragments = decisions
    .filter((decision) => decision.verdict === "release")
    .map(
      (decision) =>
        corpus.find((fragment) => fragment.id === decision.fragmentId)!,
    );
  const tokenData = aliases(salt, releaseToken, releaseFragments);
  const pageCount = tokenData.pages.length;
  const pagePaths = tokenData.pages.map((pageFragments, pageIndex) =>
    pageIndex === 0
      ? "/index.html"
      : `/pages/p-${hmacToken(
          salt,
          `${releaseToken}:page:${pageFragments.map((fragment) => fragment.id).join(",")}`,
          14,
        )}.html`,
  );
  const tokens: PageTokens = {
    releaseToken,
    pagePaths,
    svgAlias: (fragmentId, id) =>
      `v-${hmacToken(salt, `${releaseToken}:svg:${fragmentId}:${id}`, 10)}`,
    fragmentAliases: tokenData.fragmentAliases,
    blockAliases: tokenData.blockAliases,
    anchorAliases: tokenData.anchorAliases,
    targetAliases: tokenData.targetAliases,
    targetFragments: tokenData.targetFragments,
    fragmentPages: tokenData.fragmentPages,
  };

  const pageFiles: string[] = [];
  const editorPages: string[] = [];
  for (let pageIndex = 0; pageIndex < pageCount; pageIndex += 1) {
    const pageFragments = tokenData.pages[pageIndex] ?? [];
    const publicPagePath = pagePaths[pageIndex] ?? "/index.html";
    const publicRelative = publicPagePath.replace(/^\//, "");
    pageFiles.push(publicRelative);
    await writeFile(
      resolve(RELEASE_SRC_DIR, publicRelative),
      buildPage({
        fragments: pageFragments,
        allFragments: releaseFragments,
        tokens,
        pageIndex,
        pageCount,
      }),
      "utf8",
    );
    const editorRelative = `page-${pageIndex}.html`;
    editorPages.push(editorRelative);
    await writeFile(
      resolve(EDITOR_DIR, editorRelative),
      buildPage({
        fragments: pageFragments,
        allFragments: releaseFragments,
        tokens,
        pageIndex,
        pageCount,
        editor: true,
      }),
      "utf8",
    );
  }
  await writeFile(
    resolve(RELEASE_SRC_DIR, ".vite-inputs.json"),
    `${JSON.stringify({ pageFiles: pageFiles.slice(1) }, null, 2)}\n`,
    "utf8",
  );

  await writeFile(
    resolve(ARTIFACTS_DIR, "structural-baseline.jsonl"),
    `${decisions.map((decision) => JSON.stringify(decision)).join("\n")}\n`,
    "utf8",
  );
  await runViteBuild();

  const publicFiles = await buildPublicManifest();
  const forbidden = publicFiles.filter(
    (file) =>
      file.path.endsWith(".map") ||
      file.path.endsWith(".js") ||
      file.path.includes("/assets/"),
  );
  if (forbidden.length > 0) {
    throw new Error(
      `Release contains forbidden asset paths: ${forbidden.map((file) => file.path).join(", ")}`,
    );
  }

  const pageMap = tokenData.pages.map((pageFragments, pageIndex) => ({
    pageIndex,
    publicPath: pagePaths[pageIndex] ?? "/index.html",
    editorPath: `work/editor-pages/${editorPages[pageIndex] ?? `page-${pageIndex}.html`}`,
    fragments: pageFragments.map((fragment) => ({
      internalId: fragment.id,
      publicAlias: tokenData.fragmentAliases.get(fragment.id),
      title: fragment.title,
      blocks: fragment.blocks.map((block) => ({
        internalId: block.id,
        publicAlias: tokenData.blockAliases.get(block.id),
      })),
      anchors: fragment.anchors.map((anchor) => ({
        internalId: anchor.id,
        publicAlias: tokenData.anchorAliases.get(anchor.id),
        target: anchor.target,
      })),
    })),
  }));
  const sharedLinks = pageMap.flatMap((page) =>
    page.fragments.map((fragment) => ({
      internalId: fragment.internalId,
      publicAlias: fragment.publicAlias,
      publicPath: `${page.publicPath}#${fragment.publicAlias}`,
    })),
  );

  const provenance = {
    schemaVersion: 1,
    releaseToken,
    releaseId,
    generatedAt: new Date().toISOString(),
    corpus: {
      path: "corpus/fragments.baseline.jsonl",
      sha256: corpusManifest.sha256,
      bytes: corpusManifest.bytes,
      fragments: corpus.length,
      released: releaseFragments.length,
      quarantined: corpus.length - releaseFragments.length,
    },
    reference: {
      path: "reference/structure.baseline.jsonl",
      sha256: referenceManifest.sha256,
      bytes: referenceManifest.bytes,
      decisions: reference.length,
      differences: differences.differences.length,
    },
    project: currentProject,
    public: {
      root: "dist",
      service: "vite preview",
      files: publicFiles,
    },
    internal: {
      pages: pageMap,
      sharedLinks,
      fragmentAliasMap: Object.fromEntries(tokenData.fragmentAliases),
      blockAliasMap: Object.fromEntries(tokenData.blockAliases),
      anchorAliasMap: Object.fromEntries(tokenData.anchorAliases),
      sourceDirectories: [
        "src",
        "scripts",
        "corpus",
        "reference",
        "provenance",
        "work",
      ],
    },
    sourceMapPolicy: {
      enabled: false,
      expectedStatusForMapPaths: 404,
      forbiddenExtensions: [".map", ".js"],
    },
    pathScopes: pathScopes(),
    contradictionsResolved: [
      {
        pathPattern: "dist/**/*.map",
        publicCandidate: "dist/** 作为托管根目录时会被视作公开候选。",
        internalCandidate: "source map 只在内部保留，发布构建明令禁止。",
        final: "forbidden/not-served/404",
        basis:
          "build.sourcemap=false、emptyOutDir=true，且审计逐条请求所有 map 候选并核对 404。",
      },
      {
        pathPattern: "work/editor-pages/*.html",
        publicCandidate: "与共享页同源的渲染对比页。",
        internalCandidate: "包含原始片段标识，仅用于编辑端对照。",
        final: "internal-only",
        basis: "位于 dist 外，vite preview 服务根仅覆盖 dist。",
      },
    ],
  };
  await writeFile(
    resolve(PROVENANCE_DIR, "release.json"),
    `${JSON.stringify(provenance, null, 2)}\n`,
    "utf8",
  );
  await writeFile(
    resolve(ARTIFACTS_DIR, "build-summary.json"),
    `${JSON.stringify(
      {
        releaseToken,
        releaseId,
        corpusFragments: corpus.length,
        releasedFragments: releaseFragments.length,
        quarantinedFragments: corpus.length - releaseFragments.length,
        structuralDifferences: differences.differences.length,
        publicFiles: publicFiles.length,
        publicBytes: publicFiles.reduce((sum, file) => sum + file.bytes, 0),
        pages: pageCount,
      },
      null,
      2,
    )}\n`,
    "utf8",
  );
  process.stdout.write(
    `release ${releaseToken}: ${releaseFragments.length}/${corpus.length} fragments, ${publicFiles.length} public files\n`,
  );
}

await main();
