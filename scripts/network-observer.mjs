const SELECTED_RESPONSE_HEADERS = [
  "cache-control",
  "etag",
  "content-length",
  "x-asset-sha256",
  "x-resource-id",
  "x-business-id",
  "x-release-version",
];

function headerValue(headers, name) {
  if (!headers) return null;
  const target = name.toLowerCase();
  const entry = Object.entries(headers).find(([key]) => key.toLowerCase() === target);
  return entry ? String(entry[1]) : null;
}

function numberOrNull(value) {
  const number = Number(value);
  return Number.isFinite(number) ? number : null;
}

export class NetworkObserver {
  constructor(cdpSession) {
    this.cdp = cdpSession;
    this.records = new Map();
    this.listeners = [];
  }

  async attach() {
    await this.cdp.send("Network.enable");
    this.on("Network.requestWillBeSent", (event) => {
      this.records.set(event.requestId, {
        requestId: event.requestId,
        url: event.request.url,
        method: event.request.method,
        resourceType: event.type ?? null,
        initiatorType: event.initiator?.type ?? null,
        requestHeaders: event.request.headers ?? {},
        cdpRequestTimestamp: event.timestamp ?? null,
        nodeReceivedAt: new Date().toISOString(),
        servedFromCacheEvent: false,
        responseFromDiskCache: false,
        responseFromPrefetchCache: false,
        status: null,
        responseHeaders: {},
        mimeType: null,
        protocol: null,
        cdpResponseTimestamp: null,
        extraStatusCode: null,
        cdpFinishTimestamp: null,
        cdpEncodedDataLength: null,
        failed: false,
        errorText: null,
      });
    });

    this.on("Network.requestServedFromCache", (event) => {
      const record = this.records.get(event.requestId);
      if (record) record.servedFromCacheEvent = true;
    });

    this.on("Network.responseReceived", (event) => {
      const record = this.records.get(event.requestId);
      if (!record) return;
      record.status = event.response.status;
      record.responseHeaders = event.response.headers ?? {};
      record.mimeType = event.response.mimeType ?? null;
      record.protocol = event.response.protocol ?? null;
      record.cdpResponseTimestamp = event.timestamp ?? null;
      record.responseFromDiskCache = Boolean(event.response.fromDiskCache);
      record.responseFromPrefetchCache = Boolean(event.response.fromPrefetchCache);
    });

    this.on("Network.responseReceivedExtraInfo", (event) => {
      const record = this.records.get(event.requestId);
      if (record && Number.isInteger(event.statusCode)) {
        record.extraStatusCode = event.statusCode;
      }
    });

    this.on("Network.loadingFinished", (event) => {
      const record = this.records.get(event.requestId);
      if (!record) return;
      record.cdpFinishTimestamp = event.timestamp ?? null;
      record.cdpEncodedDataLength = numberOrNull(event.encodedDataLength);
    });

    this.on("Network.loadingFailed", (event) => {
      const record = this.records.get(event.requestId);
      if (!record) return;
      record.failed = true;
      record.errorText = event.errorText ?? "loading failed";
    });
  }

  on(eventName, handler) {
    this.cdp.on(eventName, handler);
    this.listeners.push([eventName, handler]);
  }

  detach() {
    for (const [eventName, handler] of this.listeners) {
      this.cdp.off(eventName, handler);
    }
    this.listeners = [];
  }

  finalize(resourceTiming = [], navigationTimeOrigin = null, navigationTiming = null) {
    const timingByUrl = new Map();
    for (const timing of resourceTiming) {
      if (!timingByUrl.has(timing.name)) timingByUrl.set(timing.name, timing);
    }

    return [...this.records.values()].map((record) => {
      const timing =
        timingByUrl.get(record.url) ??
        (navigationTiming && navigationTiming.name === record.url ? navigationTiming : null) ??
        null;
      const requestHeaders = record.requestHeaders;
      const conditionalRequest = Boolean(
        headerValue(requestHeaders, "if-none-match") || headerValue(requestHeaders, "if-modified-since"),
      );
      const cacheServed =
        record.servedFromCacheEvent ||
        record.responseFromDiskCache ||
        record.responseFromPrefetchCache;
      const contentLength = numberOrNull(headerValue(record.responseHeaders, "content-length"));
      const cacheControl = headerValue(record.responseHeaders, "cache-control") ?? "";
      const encodedBodySize = numberOrNull(timing?.encodedBodySize);
      const transferSize = numberOrNull(timing?.transferSize);
      const extraRevalidation = record.extraStatusCode === 304;
      const normalizedHeaderOnlyRevalidation =
        record.extraStatusCode === null &&
        record.status === 200 &&
        !cacheServed &&
        cacheControl.includes("no-cache") &&
        contentLength !== null &&
        (transferSize !== null
          ? transferSize <= 512 && encodedBodySize !== null && encodedBodySize > 1000
          : record.cdpEncodedDataLength !== null &&
            record.cdpEncodedDataLength > 0 &&
            record.cdpEncodedDataLength < 1024 &&
            contentLength > 1000);
      const headerOnlyRevalidation = extraRevalidation || normalizedHeaderOnlyRevalidation;

      let behavior = "unknown";
      let validationOutcome = null;
      if (record.failed) {
        behavior = "failed";
      } else if (cacheServed) {
        behavior = "cache_hit";
      } else if (record.status === 304 || headerOnlyRevalidation) {
        behavior = "conditional_revalidation";
        validationOutcome = "not_modified_304";
      } else if (record.status === 304) {
        behavior = "conditional_revalidation";
        validationOutcome = "not_modified_304";
      } else if (conditionalRequest && record.status >= 200 && record.status < 300) {
        behavior = "full_download";
        validationOutcome = "changed_200_after_conditional";
      } else if (record.status >= 200 && record.status < 300) {
        behavior = "full_download";
        validationOutcome = "fresh_200";
      }

      const downloadedBodyBytes =
        behavior === "full_download"
          ? encodedBodySize ?? contentLength ?? record.cdpEncodedDataLength ?? 0
          : 0;
      const occurredAtMs = numberOrNull(timing?.startTime);
      const absoluteOccurredAt =
        navigationTimeOrigin && occurredAtMs !== null
          ? new Date(navigationTimeOrigin + occurredAtMs).toISOString()
          : record.nodeReceivedAt;

      const selectedResponseHeaders = {};
      for (const name of SELECTED_RESPONSE_HEADERS) {
        const value = headerValue(record.responseHeaders, name);
        if (value !== null) selectedResponseHeaders[name] = value;
      }
      const validator =
        headerValue(requestHeaders, "if-none-match") ??
        headerValue(requestHeaders, "if-modified-since") ??
        null;

      return {
        requestId: record.requestId,
        url: record.url,
        method: record.method,
        resourceType: record.resourceType,
        initiatorType: record.initiatorType,
        behavior,
        validationOutcome,
        conditionalRequest,
        cacheServed,
        status: record.status,
        extraStatusCode: record.extraStatusCode,
        actualHttpStatus: record.extraStatusCode ?? record.status,
        classificationBasis: extraRevalidation
          ? "cdp-response-received-extra-info-304"
          : normalizedHeaderOnlyRevalidation
            ? "normalized-304-header-only-transfer"
            : cacheServed
              ? "browser-cache-served-event"
              : "http-status-and-transfer",
        mimeType: record.mimeType,
        protocol: record.protocol,
        downloadedBodyBytes,
        cdpEncodedDataLength: record.cdpEncodedDataLength,
        transferSize,
        encodedBodySize,
        decodedBodySize: numberOrNull(timing?.decodedBodySize),
        contentLength,
        occurredAtMs,
        responseEndMs: numberOrNull(timing?.responseEnd),
        durationMs: numberOrNull(timing?.duration),
        absoluteOccurredAt,
        validator: validator ? validator.slice(0, 80) : null,
        responseHeaders: selectedResponseHeaders,
        errorText: record.errorText,
      };
    });
  }
}

export async function collectResourceTiming(page) {
  return page.evaluate(() => {
    const navigation = performance.getEntriesByType("navigation")[0];
    return {
      timeOrigin: performance.timeOrigin,
      navigationStartRelativeMs: navigation?.startTime ?? 0,
      navigation: navigation
        ? {
            name: navigation.name,
            startTime: navigation.startTime,
            responseStart: navigation.responseStart,
            responseEnd: navigation.responseEnd,
            duration: navigation.duration,
            transferSize: navigation.transferSize,
            encodedBodySize: navigation.encodedBodySize,
            decodedBodySize: navigation.decodedBodySize,
          }
        : null,
      resources: performance.getEntriesByType("resource").map((entry) => ({
        name: entry.name,
        startTime: entry.startTime,
        responseStart: entry.responseStart,
        responseEnd: entry.responseEnd,
        duration: entry.duration,
        transferSize: entry.transferSize,
        encodedBodySize: entry.encodedBodySize,
        decodedBodySize: entry.decodedBodySize,
        initiatorType: entry.initiatorType,
      })),
    };
  });
}
