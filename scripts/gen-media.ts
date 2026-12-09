import { execFileSync } from "node:child_process";
import { existsSync, mkdirSync, statSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const OUT_DIR = resolve(ROOT, "media-assets", "clips");

interface ClipSpec {
  file: string;
  source: string;
  tone: number;
  label: string;
}

const CLIPS: ClipSpec[] = [
  { file: "clip-01.webm", source: "testsrc2=size=320x240:rate=24:duration=3", tone: 440, label: "clip-01" },
  { file: "clip-02.webm", source: "smptebars=size=320x240:rate=24:duration=3", tone: 523, label: "clip-02" },
  { file: "clip-03.webm", source: "rgbtestsrc=size=320x240:rate=24:duration=3", tone: 659, label: "clip-03" },
];

function hasFfmpeg(): boolean {
  try {
    execFileSync("ffmpeg", ["-version"], { stdio: "ignore" });
    return true;
  } catch {
    return false;
  }
}

function main(): void {
  mkdirSync(OUT_DIR, { recursive: true });
  if (!hasFfmpeg()) {
    throw new Error("未找到 ffmpeg，无法生成本地媒体片段");
  }
  for (const clip of CLIPS) {
    const out = resolve(OUT_DIR, clip.file);
    if (existsSync(out) && statSync(out).size > 10_000) {
      console.log(`[media] 已存在 ${clip.file} (${statSync(out).size} B)，跳过生成`);
      continue;
    }
    execFileSync(
      "ffmpeg",
      [
        "-y",
        "-hide_banner",
        "-loglevel", "error",
        "-f", "lavfi",
        "-i", clip.source,
        "-f", "lavfi",
        "-i", `sine=frequency=${clip.tone}:duration=3`,
        "-map", "0:v:0",
        "-map", "1:a:0",
        "-c:v", "libvpx",
        "-b:v", "220k",
        "-pix_fmt", "yuv420p",
        "-deadline", "good",
        "-cpu-used", "4",
        "-c:a", "libvorbis",
        "-q:a", "3",
        "-shortest",
        "-metadata", `title=GSB ${clip.label}`,
        out,
      ],
      { stdio: "inherit" },
    );
    console.log(`[media] 生成 ${clip.file} (${statSync(out).size} B)`);
  }
}

main();
