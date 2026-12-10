const STATUS_LABELS: Record<string, string> = {
  open: "开放",
  closed: "封闭",
  maintenance: "维保",
  weather: "天气管控",
  running: "运行",
  stopped: "停运",
  active: "处置中",
  resolved: "已解除",
  revoked: "已撤销",
  reopened: "恢复开放",
  beginner: "初级",
  intermediate: "中级",
  advanced: "高级",
  expert: "专家",
  closure: "封道通告",
  safety: "安全告警",
  reopening: "恢复开放",
  revocation: "撤销通告",
  information: "运行信息"
};

export function labelOf(key: string | undefined): string {
  return (key && STATUS_LABELS[key]) ?? key ?? "未知";
}

export function formatTime(value: string | number | Date | undefined | null, withSeconds = true): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "—";
  return new Intl.DateTimeFormat("zh-CN", {
    timeZone: "Asia/Shanghai",
    hour12: false,
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    ...(withSeconds ? { second: "2-digit" } : {})
  }).format(date);
}

export function formatClock(value: string | number | Date | undefined | null, withSeconds = true): string {
  return formatTime(value, withSeconds).replace(/\//g, "-");
}

export function formatDurationMs(ms: number): string {
  if (!Number.isFinite(ms) || ms < 0) return "—";
  if (ms < 1000) return `${Math.round(ms)} ms`;
  if (ms < 60_000) return `${(ms / 1000).toFixed(1)} 秒`;
  const minutes = Math.floor(ms / 60_000);
  const seconds = Math.round((ms % 60_000) / 1000);
  return `${minutes} 分 ${seconds} 秒`;
}

export function escapeHtml(value: unknown): string {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

export function nextAnimationFrames(frames = 2): Promise<void> {
  return new Promise((resolve) => {
    let remaining = frames;
    const step = () => {
      remaining -= 1;
      if (remaining <= 0) resolve();
      else requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  });
}

export function percentile(samples: number[], ratio: number): number {
  if (samples.length === 0) return 0;
  const sorted = [...samples].sort((left, right) => left - right);
  const index = Math.min(sorted.length - 1, Math.max(0, Math.ceil(sorted.length * ratio) - 1));
  return sorted[index] ?? 0;
}
