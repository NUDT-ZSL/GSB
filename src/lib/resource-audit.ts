export type ResourceCategory =
  | "first-screen-required"
  | "pre-disconnect-unnecessary"
  | "post-first-screen";

export interface ResourceRecord {
  name: string;
  initiatorType: string;
  startTime: number;
  duration: number;
  transferSize: number;
  encodedBodySize: number;
  category: ResourceCategory;
  reason: string;
  requestedBeforeReady: boolean;
}

export interface ResourceAuditReport {
  readyAtMs: number;
  records: ResourceRecord[];
  firstScreenBytes: number;
  firstScreenTransferBytes: number;
  unnecessaryBeforeDisconnectBytes: number;
  unnecessaryRatio: number;
  postFirstScreenBytes: number;
  unknownCategoryCount: number;
}

export class ResourceAudit {
  private readonly records = new Map<string, ResourceRecord>();
  private observer: PerformanceObserver | null = null;
  private readyAt = Number.POSITIVE_INFINITY;

  constructor(private readonly essentialUrls: Set<string>) {}

  start(): void {
    for (const entry of performance.getEntriesByType("resource")) {
      this.ingest(entry as PerformanceResourceTiming);
    }
    if (typeof PerformanceObserver !== "undefined") {
      this.observer = new PerformanceObserver((list) => {
        for (const entry of list.getEntries()) this.ingest(entry as PerformanceResourceTiming);
      });
      this.observer.observe({ type: "resource", buffered: true });
    }
  }

  markReady(readyAt: number): void {
    this.readyAt = readyAt;
    const navigation = performance.getEntriesByType("navigation")[0] as PerformanceNavigationTiming | undefined;
    if (navigation) {
      this.records.set("navigation:document", {
        name: window.location.pathname || "/",
        initiatorType: "navigation",
        startTime: 0,
        duration: navigation.duration,
        transferSize: navigation.transferSize,
        encodedBodySize: navigation.encodedBodySize,
        category: "first-screen-required",
        reason: "HTML 文档承载首屏外壳与内联启动脚本",
        requestedBeforeReady: true
      });
    }
    for (const record of this.records.values()) this.classify(record);
  }

  private ingest(entry: PerformanceResourceTiming): void {
    if (this.records.has(entry.name)) return;
    const record: ResourceRecord = {
      name: entry.name,
      initiatorType: entry.initiatorType,
      startTime: entry.startTime,
      duration: entry.duration,
      transferSize: entry.transferSize,
      encodedBodySize: entry.encodedBodySize,
      category: "post-first-screen",
      reason: "待就绪标记后分类",
      requestedBeforeReady: entry.startTime <= this.readyAt
    };
    this.records.set(entry.name, record);
    this.classify(record);
  }

  private classify(record: ResourceRecord): void {
    record.requestedBeforeReady = record.startTime <= this.readyAt;
    if (record.name === "navigation:document" || record.initiatorType === "navigation") {
      record.category = "first-screen-required";
      record.reason = "HTML 首屏文档";
      return;
    }
    const url = record.name;
    const isEssential = this.essentialUrls.has(url) || this.essentialUrls.has(new URL(url, window.location.origin).pathname);
    if (record.requestedBeforeReady && isEssential) {
      record.category = "first-screen-required";
      record.reason = "首屏三栏渲染与当前成功同步口径必需";
    } else if (record.requestedBeforeReady) {
      record.category = "pre-disconnect-unnecessary";
      record.reason = "首屏可读前已请求，但不属于首屏必需资源";
    } else {
      record.category = "post-first-screen";
      record.reason = "首屏可读之后才需要的资源";
    }
  }

  report(): ResourceAuditReport {
    const records = [...this.records.values()].sort((left, right) => left.startTime - right.startTime);
    let firstScreenBytes = 0;
    let firstScreenTransferBytes = 0;
    let unnecessaryBytes = 0;
    let postBytes = 0;
    let unknownCategoryCount = 0;
    for (const record of records) {
      if (!["first-screen-required", "pre-disconnect-unnecessary", "post-first-screen"].includes(record.category)) {
        unknownCategoryCount += 1;
      }
      if (record.category === "first-screen-required") {
        firstScreenBytes += record.encodedBodySize || record.transferSize;
        firstScreenTransferBytes += record.transferSize || record.encodedBodySize;
      } else if (record.category === "pre-disconnect-unnecessary") {
        unnecessaryBytes += record.transferSize || record.encodedBodySize;
      } else {
        postBytes += record.transferSize || record.encodedBodySize;
      }
    }
    return {
      readyAtMs: this.readyAt,
      records,
      firstScreenBytes,
      firstScreenTransferBytes,
      unnecessaryBeforeDisconnectBytes: unnecessaryBytes,
      unnecessaryRatio: firstScreenTransferBytes > 0 ? unnecessaryBytes / firstScreenTransferBytes : 0,
      postFirstScreenBytes: postBytes,
      unknownCategoryCount
    };
  }
}
