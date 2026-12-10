(() => {
  "use strict";

  const byId = (id) => document.getElementById(id);
  const qs = (selector, root = document) => root.querySelector(selector);
  const qsa = (selector, root = document) => Array.from(root.querySelectorAll(selector));
  const now = () => performance.now();
  const appStartedAt = now();
  const navigationStart = performance.timeOrigin;

  const app = byId("app");
  const refs = {
    workspaceName: byId("workspace-name"),
    workspaceStation: byId("workspace-station"),
    workspaceDate: byId("workspace-date"),
    linkChip: byId("link-chip"),
    sectionSearch: byId("section-search"),
    searchForm: byId("search-form"),
    searchSummary: byId("search-summary"),
    sectionList: byId("section-list"),
    sectionCount: byId("section-count"),
    sectionFilterNote: byId("section-filter-note"),
    sectionFootNote: byId("section-foot-note"),
    mapCard: byId("map-card"),
    mapStatus: byId("map-status"),
    mapStage: byId("map-stage"),
    chartBase: byId("chart-base"),
    chartCanvas: byId("chart-canvas"),
    mapBadgeText: byId("map-badge-text"),
    mapFallback: byId("map-fallback"),
    mapFootMain: byId("map-foot-main"),
    fallbackSectionId: byId("fallback-section-id"),
    fallbackBuoyId: byId("fallback-buoy-id"),
    fallbackRecordCount: byId("fallback-record-count"),
    recordCount: byId("record-count"),
    recordChecked: byId("record-checked"),
    recordsScroll: byId("records-scroll"),
    recordsEmpty: byId("records-empty"),
    recordsTable: byId("records-table"),
    recordsBody: byId("records-body"),
    buoyCard: byId("buoy-card"),
    toggleBuoy: byId("toggle-buoy"),
    toggleBuoyText: byId("toggle-buoy-text"),
    buoyId: byId("buoy-id"),
    buoyModel: byId("buoy-model"),
    buoyName: byId("buoy-name"),
    buoyLat: byId("buoy-lat"),
    buoyLon: byId("buoy-lon"),
    buoyElementsCount: byId("buoy-elements-count"),
    readingSectionLabel: byId("reading-section-label"),
    readingOwnerHint: byId("reading-owner-hint"),
    readingList: byId("reading-list"),
    buoyCollapsed: byId("buoy-collapsed"),
    buoyCollapsedCount: byId("buoy-collapsed-count"),
    auditMiniStatus: byId("audit-mini-status"),
    auditMiniReason: byId("audit-mini-reason"),
    auditMiniChip: byId("audit-mini-chip"),
    auditOpen: byId("audit-open"),
    auditScrim: byId("audit-scrim"),
    auditDrawer: byId("audit-drawer"),
    auditClose: byId("audit-close"),
    auditSectionId: byId("audit-section-id"),
    auditSectionName: byId("audit-section-name"),
    auditVerdict: byId("audit-verdict"),
    auditReason: byId("audit-reason"),
    auditLocated: byId("audit-located"),
    auditGeometry: byId("audit-geometry"),
    auditReadings: byId("audit-readings"),
    auditRecords: byId("audit-records"),
    auditReadingsBody: byId("audit-readings-body"),
    auditRecordsBody: byId("audit-records-body"),
    auditRecordNote: byId("audit-record-note"),
    summaryTotal: byId("summary-total"),
    summaryComplete: byId("summary-complete"),
    summaryPending: byId("summary-pending"),
    summaryUnavailable: byId("summary-unavailable"),
    auditSummaryNote: byId("audit-summary-note"),
    copyAudit: byId("copy-audit"),
    exportAudit: byId("export-audit"),
    statusDot: byId("status-dot"),
    statusLink: byId("status-link"),
    statusSections: byId("status-sections"),
    statusRecords: byId("status-records"),
    latencyLabel: byId("latency-label"),
    resourceMap: byId("resource-map"),
    resourceStyle: byId("resource-style"),
    resourceData: byId("resource-data"),
    diagnosticsOpen: byId("diagnostics-open"),
    diagnosticsDialog: byId("diagnostics-dialog"),
    failMapSwitch: byId("fail-map-switch"),
    failStyleSwitch: byId("fail-style-switch"),
    diagnosticsReset: byId("diagnostics-reset"),
    diagnosticNote: byId("diagnostic-note"),
    metricReady: byId("metric-ready"),
    metricBytes: byId("metric-bytes"),
    metricLatency: byId("metric-latency"),
    importOpen: byId("import-open"),
    importDialog: byId("import-dialog"),
    modalScrim: byId("modal-scrim"),
    scenarioGrid: byId("scenario-grid"),
    scenarioApply: byId("scenario-apply"),
    dropZone: byId("drop-zone"),
    workspaceFile: byId("workspace-file"),
    importFileState: byId("import-file-state"),
    toast: byId("toast")
  };

  const state = {
    scenario: "default",
    sourceLabel: "内置场景",
    workspace: {
      id: "",
      name: "断面读图工作区",
      station: "岸基海洋观测中心",
      date: "",
      shift: ""
    },
    sections: [],
    sectionMap: new Map(),
    selectedId: null,
    selected: null,
    query: "",
    collapsed: false,
    network: "ship",
    failure: {
      baseMap: false,
      styles: false
    },
    failureOrigin: {
      baseMap: null,
      styles: null
    },
    timings: {
      ready: false,
      firstReadableAt: null,
      renderStart: null,
      initialBytes: null,
      initialResourceCount: 0,
      selectionLatencies: [],
      lastInteractionAt: null,
      lastPaintAt: null
    },
    pendingImport: null,
    pendingImportName: "",
    filterEmpty: false,
    mismatchCount: 0,
    lastRendered: {
      sectionId: null,
      readingIds: [],
      recordIds: []
    },
    mapBounds: null,
    drawFrame: 0,
    recordRenderToken: 0
  };

  function escapeHtml(value) {
    return String(value ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#039;");
  }

  function firstDefined(object, keys, fallback = undefined) {
    if (!object || typeof object !== "object") return fallback;
    for (const key of keys) {
      if (object[key] !== undefined && object[key] !== null && object[key] !== "") return object[key];
    }
    return fallback;
  }

  function numberOr(value, fallback = null) {
    if (value === null || value === undefined || value === "") return fallback;
    const numeric = Number(value);
    return Number.isFinite(numeric) ? numeric : fallback;
  }

  function normalizeQuality(value) {
    const text = String(value ?? "").trim();
    if (!text) return "已校验";
    if (/复核|review|check|待|人工|pending/i.test(text)) return text;
    return text;
  }

  function qualityClass(quality) {
    return /复核|review|待|人工|pending/i.test(String(quality || "")) ? "is-review" : "";
  }

  function parsePoint(point) {
    if (!point) return null;
    if (Array.isArray(point) && point.length >= 2) {
      const lon = numberOr(point[0]);
      const lat = numberOr(point[1]);
      return lon === null || lat === null ? null : [lon, lat];
    }
    if (typeof point === "object") {
      const lon = numberOr(firstDefined(point, ["lon", "lng", "longitude", "x", "经度"]));
      const lat = numberOr(firstDefined(point, ["lat", "latitude", "y", "纬度"]));
      return lon === null || lat === null ? null : [lon, lat];
    }
    return null;
  }

  function normalizeGeometry(section) {
    const geometry = firstDefined(section, ["geometry", "geom", "chartGeometry", "geometryPath"]);
    let points = [];
    if (geometry) {
      if (Array.isArray(geometry)) points = geometry;
      else if (typeof geometry === "object") {
        const coordinates = firstDefined(geometry, ["coordinates", "points", "path", "line", "coords"]);
        if (Array.isArray(coordinates)) {
          points = geometry.type === "MultiLineString" && Array.isArray(coordinates[0])
            ? coordinates[0]
            : coordinates;
        }
      }
    }
    if (!points.length) {
      points = firstDefined(section, ["points", "path", "outline", "coordinates", "track"], []);
    }
    if (!Array.isArray(points)) points = [];
    return points.map(parsePoint).filter(Boolean);
  }

  function normalizeElement(rawElement, index, sectionId, buoyId, observedAt) {
    let id;
    let label;
    let value;
    let unit;
    let quality;
    let time;

    if (Array.isArray(rawElement)) {
      [id, label, value, unit, quality, time] = rawElement;
    } else if (rawElement && typeof rawElement === "object") {
      id = firstDefined(rawElement, ["id", "key", "code", "elementId", "编号"]);
      label = firstDefined(rawElement, ["label", "name", "title", "metric", "要素", "名称"]);
      value = firstDefined(rawElement, ["value", "reading", "val", "数值"]);
      unit = firstDefined(rawElement, ["unit", "uom", "单位"], "");
      quality = firstDefined(rawElement, ["quality", "status", "state", "质量"], "");
      time = firstDefined(rawElement, ["observedAt", "time", "timestamp", "updatedAt", "时间"]);
    } else {
      value = rawElement;
    }

    const finalId = String(id || `${sectionId}-E${String(index + 1).padStart(2, "0")}`);
    const finalLabel = String(label || finalId);
    return {
      id: finalId,
      label: finalLabel,
      value: value === undefined || value === null || value === "" ? "—" : value,
      unit: String(unit || ""),
      quality: normalizeQuality(quality),
      observedAt: String(time || observedAt || ""),
      sectionId,
      buoyId
    };
  }

  function normalizeElements(rawElements, sectionId, buoyId, observedAt, observations) {
    let elements = [];
    if (Array.isArray(rawElements)) {
      elements = rawElements;
    } else if (rawElements && typeof rawElements === "object") {
      elements = Object.entries(rawElements).map(([key, rawValue]) => {
        if (rawValue && typeof rawValue === "object") {
          return {
            id: firstDefined(rawValue, ["id", "key", "code"], key),
            label: firstDefined(rawValue, ["label", "name", "title"], key),
            value: firstDefined(rawValue, ["value", "reading", "val"], ""),
            unit: firstDefined(rawValue, ["unit", "uom"], ""),
            quality: firstDefined(rawValue, ["quality", "status", "state"], ""),
            observedAt: firstDefined(rawValue, ["observedAt", "time", "timestamp"], observedAt)
          };
        }
        return [key, key, rawValue, "", ""];
      });
    }

    const normalized = elements.map((element, index) =>
      normalizeElement(element, index, sectionId, buoyId, observedAt)
    );

    if (!normalized.length && observations.length) {
      const first = observations[0];
      return first.items.map((item, index) => ({
        ...item,
        id: `${sectionId}-E${String(index + 1).padStart(2, "0")}`,
        quality: item.quality || "已校验",
        observedAt: first.time,
        sectionId,
        buoyId
      }));
    }
    return normalized;
  }

  function normalizeObservationItems(rawItems, recordId, sectionId, buoyId) {
    let items = [];
    if (Array.isArray(rawItems)) {
      items = rawItems;
    } else if (rawItems && typeof rawItems === "object") {
      items = Object.entries(rawItems).map(([key, rawValue]) => {
        if (rawValue && typeof rawValue === "object") {
          return {
            id: firstDefined(rawValue, ["id", "key", "code"], key),
            label: firstDefined(rawValue, ["label", "name", "title"], key),
            value: firstDefined(rawValue, ["value", "reading", "val"], ""),
            unit: firstDefined(rawValue, ["unit", "uom"], ""),
            quality: firstDefined(rawValue, ["quality", "status", "state"], "")
          };
        }
        return [key, key, rawValue, "", ""];
      });
    }

    return items.map((item, index) => {
      let id;
      let label;
      let value;
      let unit;
      let quality;
      if (Array.isArray(item)) {
        [id, label, value, unit, quality] = item;
      } else if (item && typeof item === "object") {
        id = firstDefined(item, ["id", "key", "code", "elementId"]);
        label = firstDefined(item, ["label", "name", "title", "metric"]);
        value = firstDefined(item, ["value", "reading", "val"]);
        unit = firstDefined(item, ["unit", "uom"], "");
        quality = firstDefined(item, ["quality", "status", "state"], "");
      } else {
        value = item;
      }
      const finalId = String(id || `${recordId}-I${index + 1}`);
      return {
        id: finalId,
        label: String(label || finalId),
        value: value === undefined || value === null || value === "" ? "—" : value,
        unit: String(unit || ""),
        quality: normalizeQuality(quality),
        sectionId,
        buoyId,
        recordId
      };
    });
  }

  function normalizeObservations(rawObservations, sectionId, buoyId) {
    let records = [];
    if (Array.isArray(rawObservations)) {
      records = rawObservations;
    } else if (rawObservations && typeof rawObservations === "object") {
      records = Object.entries(rawObservations).map(([key, value]) => {
        if (value && typeof value === "object") return { id: value.id || key, ...value };
        return { id: key, value };
      });
    }

    return records.map((rawRecord, index) => {
      const record = rawRecord && typeof rawRecord === "object" ? rawRecord : { value: rawRecord };
      const recordId = String(firstDefined(record, ["id", "recordId", "code", "observationId", "编号"], `${sectionId}-R${String(index + 1).padStart(3, "0")}`));
      const time = String(firstDefined(record, ["time", "timestamp", "observedAt", "dateTime", "datetime", "date", "观测时间"], ""));
      const rawItems = firstDefined(record, ["items", "readings", "values", "data", "metrics", "elements"], []);
      let items = normalizeObservationItems(rawItems, recordId, sectionId, buoyId);

      if (!items.length && record && typeof record === "object") {
        const reserved = new Set([
          "id", "recordId", "code", "observationId", "time", "timestamp", "observedAt",
          "dateTime", "datetime", "date", "items", "readings", "values", "data", "metrics",
          "elements", "note", "remark", "comment", "status", "quality", "source", "station",
          "buoyId", "sectionId", "owner", "checked"
        ]);
        items = Object.entries(record)
          .filter(([key, value]) => !reserved.has(key) && (typeof value === "string" || typeof value === "number"))
          .map(([key, value], itemIndex) => ({
            id: `${recordId}-I${itemIndex + 1}`,
            label: key,
            value,
            unit: "",
            quality: "已校验",
            sectionId,
            buoyId,
            recordId
          }));
      }

      const rawStatus = String(firstDefined(record, ["status", "checkStatus", "verification", "quality"], "已核对"));
      return {
        id: recordId,
        time,
        source: String(firstDefined(record, ["source", "provider", "origin", "来源"], "浮标自动站")),
        station: String(firstDefined(record, ["station", "buoyId", "owner", "target"], buoyId)),
        note: String(firstDefined(record, ["note", "remark", "comment", "说明"], "")),
        status: rawStatus,
        items,
        sectionId,
        buoyId
      };
    });
  }

  function normalizeVerification(rawVerification, rawSection, observationCount) {
    const verification = rawVerification && typeof rawVerification === "object" ? rawVerification : {};
    const rawStatus = String(
      firstDefined(verification, ["status", "state", "verdict"], firstDefined(rawSection, ["verificationStatus", "readStatus"], "complete"))
    ).toLowerCase();
    let status = "complete";
    if (/pending|tbd|待确认|待定|review/.test(rawStatus)) status = "pending";
    else if (/unavailable|blocked|failed|incomplete|unlocatable|无法|不可/.test(rawStatus)) status = "unavailable";
    return {
      status,
      reason: String(firstDefined(verification, ["reason", "note", "explanation"], "")),
      checkedRecords: numberOr(verification.checkedRecords, observationCount),
      updatedAt: String(firstDefined(verification, ["updatedAt", "time", "checkedAt"], ""))
    };
  }

  function normalizeSection(rawSection, index) {
    const raw = rawSection && typeof rawSection === "object" ? rawSection : { id: rawSection };
    const sectionId = String(
      firstDefined(raw, ["id", "sectionId", "section_id", "code", "number", "no", "编号"], `SD-${String(index + 1).padStart(3, "0")}`)
    );
    const rawBuoy = firstDefined(raw, ["buoy", "buoyInfo", "float", "platform", "station", "浮标"], {});
    const buoy = rawBuoy && typeof rawBuoy === "object" && !Array.isArray(rawBuoy) ? rawBuoy : {};
    const buoyId = String(firstDefined(buoy, ["id", "buoyId", "code", "stationId", "编号"], firstDefined(raw, ["buoyId", "buoy_id"], `${sectionId}-B`)));
    const observations = normalizeObservations(
      firstDefined(raw, ["observations", "records", "observationRecords", "history", "logs", "观测记录", "记录"], []),
      sectionId,
      buoyId
    );
    const rawElements = firstDefined(
      buoy,
      ["elements", "readings", "metrics", "indicators", "values", "要素", "读数"],
      firstDefined(raw, ["elements", "readings", "metrics", "indicators", "要素", "读数"], [])
    );

    const geometry = normalizeGeometry(raw);
    const position = firstDefined(buoy, ["position", "coordinates", "point"], {});
    const positionPoint = parsePoint(position) || parsePoint(firstDefined(raw, ["position", "coordinates"], null));
    const centerPoint = geometry.length
      ? geometry[Math.floor(geometry.length / 2)]
      : positionPoint;
    const buoyLat = numberOr(firstDefined(buoy, ["lat", "latitude", "纬度"], firstDefined(raw, ["lat", "latitude"], centerPoint ? centerPoint[1] : null)));
    const buoyLon = numberOr(firstDefined(buoy, ["lon", "lng", "longitude", "经度"], firstDefined(raw, ["lon", "lng", "longitude"], centerPoint ? centerPoint[0] : null)));
    const observedAt = String(firstDefined(buoy, ["observedAt", "updatedAt", "time"], observations[0]?.time || ""));
    const elements = normalizeElements(rawElements, sectionId, buoyId, observedAt, observations);
    const verification = normalizeVerification(firstDefined(raw, ["verification", "readback", "check"], {}), raw, observations.length);

    return {
      id: sectionId,
      name: String(firstDefined(raw, ["name", "title", "sectionName", "label", "名称"], `${sectionId} 断面`)),
      region: String(firstDefined(raw, ["region", "area", "seaArea", "zone", "海域"], "未标注海域")),
      geometry,
      buoy: {
        id: buoyId,
        name: String(firstDefined(buoy, ["name", "title", "label", "名称"], `${buoyId} 浮标`)),
        model: String(firstDefined(buoy, ["model", "type", "platformType", "型号"], "海洋观测浮标")),
        deployedAt: String(firstDefined(buoy, ["deployedAt", "deployed", "installDate"], "")),
        lat: buoyLat,
        lon: buoyLon,
        elements
      },
      observations,
      verification,
      readingCount: elements.length,
      recordCount: observations.length,
      locatable: true
    };
  }

  function uniqueSections(sections) {
    const used = new Map();
    return sections.map((section) => {
      const count = used.get(section.id) || 0;
      used.set(section.id, count + 1);
      if (!count) return section;
      const originalId = section.id;
      const id = `${originalId}__${count + 1}`;
      section.id = id;
      section.buoy.elements.forEach((item) => { item.sectionId = id; });
      section.observations.forEach((record) => {
        record.sectionId = id;
        record.items.forEach((item) => { item.sectionId = id; });
      });
      return section;
    });
  }

  function expandCompactWorkspace(raw) {
    if (!raw || raw.v !== 1 || !Array.isArray(raw.w) || !Array.isArray(raw.s)) return raw;
    const [id, name, station, operator, date, shift, description] = raw.w;
    return {
      workspace: { id, name, station, operator, date, shift, description },
      sections: raw.s.map((row) => {
        const [sectionId, sectionName, region, geometry, rawBuoy, rawRecords, rawVerification] = row;
        const [buoyId, buoyName, buoyModel, deployedAt, lat, lon, rawElements = []] = rawBuoy || [];
        return {
          id: sectionId,
          name: sectionName,
          region,
          geometry,
          buoy: {
            id: buoyId,
            name: buoyName,
            model: buoyModel,
            deployedAt,
            lat,
            lon,
            elements: rawElements.map(([elementId, label, value, unit, quality, observedAt]) => ({
              id: elementId,
              label,
              value,
              unit,
              quality,
              observedAt
            }))
          },
          observations: (rawRecords || []).map(([recordId, time, source, recordStation, note, status, rawItems = []]) => ({
            id: recordId,
            time,
            source,
            station: recordStation,
            note,
            status,
            items: rawItems.map(([label, value, unit, quality], index) => ({
              id: `${recordId}-I${index + 1}`,
              label,
              value,
              unit,
              quality
            }))
          })),
          verification: {
            status: rawVerification?.[0],
            reason: rawVerification?.[1],
            checkedRecords: rawVerification?.[2],
            updatedAt: rawVerification?.[3]
          }
        };
      })
    };
  }

  function normalizeWorkspace(rawInput) {
    let raw = rawInput;
    if (typeof raw === "string") raw = JSON.parse(raw);
    if (!raw || typeof raw !== "object") throw new Error("描述文件不是有效的 JSON 对象");
    raw = expandCompactWorkspace(raw);

    let root = raw;
    if (!Array.isArray(raw)) {
      root = firstDefined(raw, ["workspace", "workbench", "dataset", "data", "工作区"], raw);
      if (root && typeof root === "object" && !Array.isArray(root)) {
        if (root.workspace && root.workspace !== root && !root.sections) root = root.workspace;
      }
    }

    const sectionInput = Array.isArray(raw)
      ? raw
      : firstDefined(raw, ["sections", "sectionList", "crossSections", "transects", "断面", "断面对照表"], null)
        ?? firstDefined(root, ["sections", "sectionList", "crossSections", "transects", "断面", "断面对照表"], []);
    if (!Array.isArray(sectionInput)) throw new Error("描述文件缺少 sections 数组");

    const metaSource = !Array.isArray(raw) && raw.workspace && typeof raw.workspace === "object"
      ? raw.workspace
      : (!Array.isArray(raw) ? firstDefined(raw, ["meta", "metadata", "workbench", "dataset"], root) : {});
    const meta = metaSource && typeof metaSource === "object" ? metaSource : {};

    const sections = uniqueSections(sectionInput.map(normalizeSection));
    const workspace = {
      id: String(firstDefined(meta, ["id", "workspaceId", "code"], "local-workspace")),
      name: String(firstDefined(meta, ["name", "title", "label", "工作区"], "本地断面工作区")),
      station: String(firstDefined(meta, ["station", "organization", "unit", "单位"], "岸基海洋观测中心")),
      operator: String(firstDefined(meta, ["operator", "user", "作业员"], "海图作业席")),
      date: String(firstDefined(meta, ["date", "workDate", "day"], "")),
      shift: String(firstDefined(meta, ["shift", "watch", "班次"], "")),
      description: String(firstDefined(meta, ["description", "note", "说明"], ""))
    };

    return { workspace, sections };
  }

  function formatTime(value) {
    const raw = String(value || "");
    if (!raw) return { date: "时间未标注", time: "—" };
    const match = raw.match(/^(\d{4})-(\d{2})-(\d{2})[T ]?(\d{2}:\d{2})?/);
    if (match) {
      return {
        date: `${match[2]}-${match[3]}`,
        time: match[4] || "全天"
      };
    }
    return { date: raw, time: "" };
  }

  function formatMetric(value) {
    if (typeof value === "number") {
      return Number.isInteger(value) ? String(value) : String(Number(value.toFixed(2)));
    }
    return String(value ?? "—");
  }

  function formatCoordinate(value, positive, negative) {
    if (value === null || value === undefined || !Number.isFinite(Number(value))) return "—";
    const numeric = Number(value);
    return `${numeric >= 0 ? positive : negative} ${Math.abs(numeric).toFixed(3)}°`;
  }

  function p95(values) {
    if (!values.length) return null;
    const sorted = [...values].sort((a, b) => a - b);
    return sorted[Math.max(0, Math.ceil(sorted.length * 0.95) - 1)];
  }

  function getResourceBytes() {
    let bytes = 0;
    let count = 0;
    try {
      for (const entry of performance.getEntriesByType("navigation")) {
        bytes += entry.transferSize || 0;
        count += 1;
      }
      for (const entry of performance.getEntriesByType("resource")) {
        bytes += entry.transferSize || 0;
        count += 1;
      }
    } catch {
      return { bytes: null, count };
    }
    return { bytes, count };
  }

  function memorySnapshot() {
    const memory = performance.memory;
    if (!memory) return null;
    return {
      usedJSHeapSize: memory.usedJSHeapSize,
      totalJSHeapSize: memory.totalJSHeapSize,
      jsHeapSizeLimit: memory.jsHeapSizeLimit
    };
  }

  function updateMetrics() {
    const selectionP95 = p95(state.timings.selectionLatencies);
    const bytes = state.timings.initialBytes ?? getResourceBytes().bytes;
    if (refs.metricReady) {
      refs.metricReady.textContent = state.timings.firstReadableAt === null
        ? "装载中"
        : `${state.timings.firstReadableAt.toFixed(0)} ms`;
    }
    if (refs.metricBytes) {
      refs.metricBytes.textContent = bytes === null ? "—" : `${(bytes / 1024).toFixed(1)} KiB`;
    }
    if (refs.metricLatency) {
      refs.metricLatency.textContent = selectionP95 === null ? "—" : `${selectionP95.toFixed(0)} ms`;
    }
    refs.latencyLabel.textContent = selectionP95 === null
      ? "交互就绪"
      : `交互 ${selectionP95.toFixed(0)} ms`;
  }

  function showToast(message, kind = "normal", duration = 2600) {
    refs.toast.textContent = message;
    refs.toast.classList.toggle("is-error", kind === "error");
    refs.toast.classList.add("is-visible");
    clearTimeout(showToast.timer);
    showToast.timer = window.setTimeout(() => {
      refs.toast.classList.remove("is-visible");
    }, duration);
  }

  function renderWorkspaceMeta() {
    refs.workspaceName.textContent = state.workspace.name || "未命名工作区";
    refs.workspaceStation.firstChild.nodeValue = state.workspace.station || "岸基海洋观测中心";
    refs.workspaceDate.textContent = [state.workspace.date, state.workspace.shift].filter(Boolean).join(" · ");
    refs.resourceData.textContent = `读数数据 · ${state.sourceLabel}`;
  }

  function verificationLabel(status) {
    if (status === "pending") return "待确认";
    if (status === "unavailable") return "不可完成";
    return "可完成";
  }

  function verificationTone(status) {
    if (status === "pending") return "is-warn";
    if (status === "unavailable") return "is-bad";
    return "";
  }

  function visibleSections() {
    const query = state.query.trim().toLowerCase();
    if (!query) return state.sections;
    return state.sections.filter((section) => {
      return section.id.toLowerCase().includes(query)
        || section.name.toLowerCase().includes(query)
        || section.region.toLowerCase().includes(query);
    });
  }

  function sectionRowHtml(section, index) {
    const selected = section.id === state.selectedId;
    const tone = verificationTone(section.verification.status);
    const recordText = section.recordCount > 9999
      ? `${(section.recordCount / 1000).toFixed(1)}k`
      : String(section.recordCount);
    return `
      <button class="section-row${selected ? " is-selected" : ""}" type="button"
        role="option" aria-selected="${selected}" data-section-id="${escapeHtml(section.id)}"
        data-testid="section-row" data-verification="${escapeHtml(section.verification.status)}">
        <span class="row-index">${String(index + 1).padStart(2, "0")}</span>
        <span class="row-main">
          <strong>${escapeHtml(section.id)}</strong>
          <small>${escapeHtml(section.name)}</small>
        </span>
        <span class="row-meta">
          <b>${recordText}</b>
          <span class="${tone ? "tiny-ok" : "tiny-ok"}">${verificationLabel(section.verification.status)}</span>
        </span>
      </button>`;
  }

  function emptyStateHtml(message = "当前工作区暂无断面", detail = "仍可继续输入断面编号检索；也可以导入结构化描述文件建立工作区。") {
    return `
      <div class="empty-state" data-testid="empty-state">
        <div class="empty-mark" aria-hidden="true">∅</div>
        <strong>${escapeHtml(message)}</strong>
        <p>${escapeHtml(detail)}</p>
        <button class="btn btn-primary btn-sm" type="button" data-action="open-import">导入断面数据</button>
        <button class="btn btn-sm" type="button" data-action="load-default">载入综合示例</button>
      </div>`;
  }

  function renderSectionList(options = {}) {
    const preserveScroll = options.preserveScroll !== false;
    const scrollTop = preserveScroll ? refs.sectionList.scrollTop : 0;
    const visible = visibleSections();
    state.filterEmpty = visible.length === 0;
    if (!state.sections.length) {
      refs.sectionList.innerHTML = emptyStateHtml();
    } else if (!visible.length) {
      refs.sectionList.innerHTML = emptyStateHtml(
        "未找到匹配断面",
        `当前检索“${state.query}”没有对应断面。可继续修改编号，或清除检索条件。`
      );
    } else {
      refs.sectionList.innerHTML = visible.map((section, index) => sectionRowHtml(section, index)).join("");
    }
    if (preserveScroll) refs.sectionList.scrollTop = scrollTop;
    refs.sectionCount.textContent = state.query
      ? `${visible.length} / ${state.sections.length} 个断面`
      : `${state.sections.length} 个断面`;
    if (state.query) {
      refs.sectionFilterNote.classList.add("is-visible");
      refs.sectionFilterNote.textContent = visible.length
        ? `检索“${state.query}” · 显示 ${visible.length} 个断面；编号与名称均参与匹配。`
        : `检索“${state.query}” · 无匹配断面，检索入口保持可用。`;
    } else {
      refs.sectionFilterNote.classList.remove("is-visible");
      refs.sectionFilterNote.textContent = "";
    }
    refs.sectionFootNote.textContent = state.sections.length
      ? "编号、要素与记录同源"
      : "空工作区 · 检索入口保持可用";
  }

  function renderWorkspaceSummary() {
    const total = state.sections.length;
    const complete = state.sections.filter((section) => section.verification.status === "complete").length;
    const pending = state.sections.filter((section) => section.verification.status === "pending").length;
    const unavailable = state.sections.filter((section) => section.verification.status === "unavailable").length;
    refs.statusSections.textContent = String(total);
    refs.statusRecords.textContent = state.sections.reduce((sum, section) => sum + section.recordCount, 0).toLocaleString("zh-CN");
    refs.searchSummary.innerHTML = total
      ? `<strong>${complete}</strong> / ${total} 个断面读数核对可完成${pending ? ` · <span>${pending} 个待确认</span>` : ""}`
      : "<strong>0</strong> 个断面 · 空工作区";
    refs.summaryTotal.textContent = String(total);
    refs.summaryComplete.textContent = String(complete);
    refs.summaryPending.textContent = String(pending);
    refs.summaryUnavailable.textContent = String(unavailable);
  }

  function renderSectionIdentity(section) {
    if (!section) {
      refs.buoyId.textContent = "—";
      refs.buoyModel.textContent = "浮标";
      refs.buoyName.textContent = "尚无断面定位";
      refs.buoyLat.textContent = "—";
      refs.buoyLon.textContent = "—";
      refs.buoyElementsCount.textContent = "0 项要素";
      refs.readingOwnerHint.textContent = "归属随断面联动";
      refs.mapBadgeText.textContent = "等待断面";
      return;
    }
    refs.buoyId.textContent = section.buoy.id;
    refs.buoyModel.textContent = section.buoy.model;
    refs.buoyName.textContent = `${section.buoy.name} · ${section.buoy.id}`;
    refs.buoyLat.textContent = formatCoordinate(section.buoy.lat, "N", "S");
    refs.buoyLon.textContent = formatCoordinate(section.buoy.lon, "E", "W");
    refs.buoyElementsCount.textContent = `${section.readingCount} 项要素`;
    refs.readingOwnerHint.textContent = `${section.id} · ${section.buoy.id}`;
    refs.mapBadgeText.textContent = `${section.id} · ${section.region}`;
  }

  function readingItemHtml(element) {
    return `
      <div class="reading-item ${qualityClass(element.quality)}" data-testid="reading-row"
        data-section-id="${escapeHtml(element.sectionId)}" data-buoy-id="${escapeHtml(element.buoyId)}"
        data-reading-id="${escapeHtml(element.id)}">
        <div class="reading-label">
          <span>${escapeHtml(element.label)}</span>
          <span class="reading-owner">${escapeHtml(element.buoyId)}</span>
        </div>
        <div class="reading-value">${escapeHtml(formatMetric(element.value))}<small>${escapeHtml(element.unit)}</small></div>
        <div class="reading-quality">${escapeHtml(element.quality)} · 归属 ${escapeHtml(element.sectionId)}</div>
      </div>`;
  }

  function renderReadings(section) {
    if (!section) {
      refs.readingList.innerHTML = "";
      refs.buoyCollapsedCount.textContent = "0";
      return;
    }
    refs.readingList.innerHTML = section.buoy.elements.map(readingItemHtml).join("");
    refs.buoyCollapsedCount.textContent = String(section.buoy.elements.length);
  }

  function observationValueSummary(record) {
    const shown = record.items.slice(0, 4);
    if (!shown.length) return '<span class="value-chip">无读数</span>';
    return shown.map((item) => `
      <span class="value-chip" data-reading-id="${escapeHtml(item.id)}">
        ${escapeHtml(item.label)} <b>${escapeHtml(formatMetric(item.value))}</b><em>${escapeHtml(item.unit)}</em>
      </span>`).join("");
  }

  function observationRowHtml(record) {
    const time = formatTime(record.time);
    const review = /待|复核|review|pending/i.test(record.status);
    return `
      <tr data-testid="observation-row" data-section-id="${escapeHtml(record.sectionId)}"
        data-record-id="${escapeHtml(record.id)}" data-buoy-id="${escapeHtml(record.buoyId)}"
        data-record-owner="${escapeHtml(record.station || record.buoyId)}">
        <td>
          <span class="record-id">${escapeHtml(record.id)}</span>
          <span class="record-owner">归属 ${escapeHtml(record.sectionId)} · ${escapeHtml(record.buoyId)}</span>
        </td>
        <td>
          <span class="record-time">${escapeHtml(time.time)}<small>${escapeHtml(time.date)}</small></span>
        </td>
        <td>
          <div class="value-chips">${observationValueSummary(record)}</div>
          ${record.note ? `<span class="record-note" title="${escapeHtml(record.note)}">${escapeHtml(record.note)}</span>` : ""}
        </td>
        <td><span class="source-tag" title="${escapeHtml(record.source)}">${escapeHtml(record.source)}</span></td>
        <td><span class="check-tag${review ? " is-review" : ""}">${escapeHtml(record.status)}</span></td>
      </tr>`;
  }

  function compactObservationRowHtml(record) {
    const time = formatTime(record.time);
    const readings = record.items
      .map((item) => `${item.label} ${formatMetric(item.value)}${item.unit}`)
      .join(" · ");
    return `
      <tr data-testid="observation-row" data-section-id="${escapeHtml(record.sectionId)}"
        data-record-id="${escapeHtml(record.id)}" data-buoy-id="${escapeHtml(record.buoyId)}"
        data-record-owner="${escapeHtml(record.station || record.buoyId)}" data-compact="true">
        <td><b class="record-id">${escapeHtml(record.id)}</b><small class="record-owner">归属 ${escapeHtml(record.sectionId)} · ${escapeHtml(record.buoyId)}</small></td>
        <td><span class="record-time">${escapeHtml(time.time)}<small>${escapeHtml(time.date)}</small></span></td>
        <td><span class="compact-readings">${escapeHtml(readings)}</span></td>
        <td>${escapeHtml(record.source)}</td>
        <td><span class="check-tag">${escapeHtml(record.status)}</span></td>
      </tr>`;
  }

  function renderObservations(section) {
    const renderToken = ++state.recordRenderToken;
    if (!section || !section.observations.length) {
      refs.recordsBody.innerHTML = "";
      refs.recordsTable.classList.remove("is-compact");
      delete refs.recordsTable.dataset.rendering;
      refs.recordsTable.hidden = true;
      refs.recordsEmpty.hidden = false;
      refs.recordsEmpty.innerHTML = state.sections.length
        ? "<div><strong>该断面暂无观测记录</strong><p>断面仍已定位；浮标要素与核对判定可继续回读。</p></div>"
        : "<div><strong>当前工作区没有断面</strong><p>检索入口保持可用；可导入结构化描述文件继续。</p></div>";
      refs.recordCount.textContent = "0";
      refs.recordChecked.textContent = "0";
      return;
    }
    refs.recordsEmpty.hidden = true;
    refs.recordsTable.hidden = false;
    const compact = section.observations.length > 600;
    refs.recordsTable.classList.toggle("is-compact", compact);
    const renderRow = compact ? compactObservationRowHtml : observationRowHtml;
    if (section.observations.length > 600) {
      refs.recordsBody.innerHTML = section.observations.slice(0, 240).map(renderRow).join("");
      refs.recordsTable.dataset.rendering = "true";
      let rendered = 240;
      const renderChunk = () => {
        if (renderToken !== state.recordRenderToken) return;
        const next = section.observations.slice(rendered, rendered + 360);
        refs.recordsBody.insertAdjacentHTML("beforeend", next.map(renderRow).join(""));
        rendered += next.length;
        if (rendered < section.observations.length) {
          requestAnimationFrame(renderChunk);
        } else {
          refs.recordsTable.dataset.rendering = "false";
          verifyAssociation();
          updateMetrics();
        }
      };
      requestAnimationFrame(renderChunk);
    } else {
      refs.recordsTable.dataset.rendering = "false";
      refs.recordsBody.innerHTML = section.observations.map(renderRow).join("");
    }
    refs.recordCount.textContent = section.observations.length.toLocaleString("zh-CN");
    const checked = section.observations.filter((record) => !/待|未|review|pending/i.test(record.status)).length;
    refs.recordChecked.textContent = checked.toLocaleString("zh-CN");
    refs.recordsScroll.scrollTop = 0;
  }

  function auditFor(section = state.selected) {
    const reasons = [];
    if (!section) {
      return {
        section: null,
        locatable: false,
        geometryAvailable: false,
        status: "unavailable",
        reason: "无法定位：当前工作区没有该断面，或尚未选择断面。编号检索、读数条目与观测记录均无可回读归属。",
        reasons
      };
    }
    let status = section.verification.status;
    const geometryAvailable = section.geometry.length > 0 && !state.failure.baseMap;
    if (state.failure.baseMap) {
      reasons.push("图幅底图不可得：断面轮廓未绘制；编号检索、浮标要素与观测记录不依赖图幅，读数核对仍可完成。");
    } else if (!section.geometry.length) {
      reasons.push("断面未提供可绘制几何：已使用编号—要素—记录读数完成定位，读数核对可完成。");
    }
    if (state.failure.styles) {
      reasons.push("样式资源不可得：界面使用内置可读结构显示，读数条目与记录归属仍逐条可辨。");
    }
    if (status === "pending") {
      reasons.push(section.verification.reason || "断面列入待确认清单；已定位且读数可读，待值班复核后关闭。");
    } else if (status === "unavailable") {
      reasons.push(section.verification.reason || "断面数据不完整，当前无法完成读数核对。");
    } else if (!reasons.length) {
      reasons.push("断面已定位，图幅、浮标要素与观测记录归属逐条一致，读数核对可完成。");
    }
    return {
      section,
      locatable: true,
      geometryAvailable,
      status,
      reason: reasons.join(" "),
      reasons
    };
  }

  function renderAuditMini() {
    const audit = auditFor();
    refs.auditMiniStatus.className = `audit-mini-status ${verificationTone(audit.status)}`.trim();
    if (!audit.section) {
      refs.auditMiniStatus.textContent = "无法定位";
      refs.auditMiniReason.textContent = "当前工作区无断面；可用编号继续检索或导入断面描述文件。";
      refs.auditMiniChip.textContent = "定位状态：无法定位";
      refs.auditMiniChip.title = audit.reason;
      return;
    }
    refs.auditMiniStatus.textContent = verificationLabel(audit.status);
    refs.auditMiniReason.textContent = audit.reason;
    refs.auditMiniChip.textContent = state.failure.baseMap
      ? "图幅不可得 · 读数仍可读"
      : (state.failure.styles ? "样式降级 · 归属完整" : "断面与记录归属完整");
    refs.auditMiniChip.title = audit.reason;
  }

  function renderAuditDrawer() {
    if (refs.auditDrawer.hidden) return;
    const audit = auditFor();
    const section = audit.section;
    refs.auditVerdict.className = `audit-verdict ${verificationTone(audit.status)}`.trim();
    refs.auditVerdict.textContent = verificationLabel(audit.status);
    refs.auditReason.textContent = audit.reason;

    if (!section) {
      refs.auditSectionId.textContent = "—";
      refs.auditSectionName.textContent = "当前没有可定位断面";
      refs.auditLocated.textContent = "无法定位";
      refs.auditLocated.className = "is-warn";
      refs.auditGeometry.textContent = state.failure.baseMap ? "图幅不可得" : "无几何";
      refs.auditGeometry.className = "is-warn";
      refs.auditReadings.textContent = "0 项";
      refs.auditRecords.textContent = "0 条";
      refs.auditReadingsBody.innerHTML = '<tr><td colspan="3">无可回读读数条目</td></tr>';
      refs.auditRecordsBody.innerHTML = '<tr><td colspan="3">无可回读观测记录</td></tr>';
      refs.auditRecordNote.textContent = "无法定位与图幅不可得是两种不同状态：此处为断面本身无法定位。";
    } else {
      refs.auditSectionId.textContent = section.id;
      refs.auditSectionName.textContent = `${section.name} · ${section.region}`;
      refs.auditLocated.textContent = "已定位";
      refs.auditLocated.className = "is-good";
      if (state.failure.baseMap) {
        refs.auditGeometry.textContent = "不可得 · 未绘制";
        refs.auditGeometry.className = "is-warn";
      } else if (!section.geometry.length) {
        refs.auditGeometry.textContent = "未提供几何";
        refs.auditGeometry.className = "is-warn";
      } else {
        refs.auditGeometry.textContent = "几何可绘制";
        refs.auditGeometry.className = "is-good";
      }
      refs.auditReadings.textContent = `${section.readingCount} 项`;
      refs.auditRecords.textContent = `${section.recordCount.toLocaleString("zh-CN")} 条`;
      refs.auditReadingsBody.innerHTML = section.buoy.elements.map((element) => `
        <tr data-testid="audit-reading-row" data-section-id="${escapeHtml(section.id)}" data-reading-id="${escapeHtml(element.id)}">
          <td><strong>${escapeHtml(element.label)}</strong><span class="audit-owner">${escapeHtml(element.id)}</span></td>
          <td>${escapeHtml(formatMetric(element.value))} ${escapeHtml(element.unit)}</td>
          <td>${escapeHtml(section.id)}<span class="audit-owner">${escapeHtml(section.buoy.id)} · ${escapeHtml(element.quality)}</span></td>
        </tr>`).join("") || '<tr><td colspan="3">该断面没有浮标读数要素</td></tr>';
      refs.auditRecordsBody.innerHTML = section.observations.map((record) => `
        <tr data-testid="audit-record-row" data-section-id="${escapeHtml(section.id)}" data-record-id="${escapeHtml(record.id)}">
          <td><strong>${escapeHtml(record.id)}</strong><span class="audit-owner">${escapeHtml(record.status)}</span></td>
          <td>${escapeHtml(formatTime(record.time).date)} ${escapeHtml(formatTime(record.time).time)}</td>
          <td>${escapeHtml(section.id)}<span class="audit-owner">${escapeHtml(section.buoy.id)} · ${escapeHtml(record.source)}</span></td>
        </tr>`).join("") || '<tr><td colspan="3">该断面没有观测记录</td></tr>';
      refs.auditRecordNote.textContent = section.observations.length
        ? `共 ${section.observations.length.toLocaleString("zh-CN")} 条观测记录，记录归属均回读为 ${section.id} / ${section.buoy.id}。`
        : "该断面没有观测记录，但仍可回读浮标要素与定位状态。";
    }

    const total = state.sections.length;
    const complete = state.sections.filter((item) => item.verification.status === "complete").length;
    const pending = state.sections.filter((item) => item.verification.status === "pending").length;
    const unavailable = state.sections.filter((item) => item.verification.status === "unavailable").length;
    refs.summaryTotal.textContent = String(total);
    refs.summaryComplete.textContent = String(complete);
    refs.summaryPending.textContent = String(pending);
    refs.summaryUnavailable.textContent = String(unavailable);
    const failureParts = [];
    if (state.failure.baseMap) failureParts.push("图幅底图不可得");
    if (state.failure.styles) failureParts.push("样式资源不可得");
    refs.auditSummaryNote.textContent = failureParts.length
      ? `当前失败条件：${failureParts.join("、")}。全部 ${total} 个断面仍可定位；读数核对不可完成 ${unavailable} 个，待确认 ${pending} 个。`
      : `当前资源完整。全部 ${total} 个断面可定位；读数核对不可完成 ${unavailable} 个，待确认 ${pending} 个。`;
  }

  function computeMapBounds() {
    const points = [];
    for (const section of state.sections) {
      for (const point of section.geometry) points.push(point);
      if (Number.isFinite(section.buoy.lon) && Number.isFinite(section.buoy.lat)) {
        points.push([section.buoy.lon, section.buoy.lat]);
      }
    }
    if (!points.length) return null;
    let minLon = Infinity;
    let maxLon = -Infinity;
    let minLat = Infinity;
    let maxLat = -Infinity;
    for (const [lon, lat] of points) {
      minLon = Math.min(minLon, lon);
      maxLon = Math.max(maxLon, lon);
      minLat = Math.min(minLat, lat);
      maxLat = Math.max(maxLat, lat);
    }
    const lonPad = Math.max((maxLon - minLon) * 0.07, 0.12);
    const latPad = Math.max((maxLat - minLat) * 0.09, 0.12);
    return {
      minLon: minLon - lonPad,
      maxLon: maxLon + lonPad,
      minLat: minLat - latPad,
      maxLat: maxLat + latPad
    };
  }

  function drawMap() {
    if (state.drawFrame) cancelAnimationFrame(state.drawFrame);
    state.drawFrame = requestAnimationFrame(() => {
      state.drawFrame = 0;
      const canvas = refs.chartCanvas;
      if (!canvas || refs.mapStage.clientWidth <= 1 || refs.mapStage.clientHeight <= 1) return;
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const width = refs.mapStage.clientWidth;
      const height = refs.mapStage.clientHeight;
      const pixelWidth = Math.round(width * dpr);
      const pixelHeight = Math.round(height * dpr);
      if (canvas.width !== pixelWidth || canvas.height !== pixelHeight) {
        canvas.width = pixelWidth;
        canvas.height = pixelHeight;
      }
      const ctx = canvas.getContext("2d");
      if (!ctx) return;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, width, height);
      if (state.failure.baseMap) {
        canvas.hidden = true;
        return;
      }
      canvas.hidden = false;

      const bounds = state.mapBounds || computeMapBounds();
      state.mapBounds = bounds;
      if (!bounds) return;
      const padding = { left: 34, right: 24, top: 30, bottom: 25 };
      const innerWidth = Math.max(1, width - padding.left - padding.right);
      const innerHeight = Math.max(1, height - padding.top - padding.bottom);
      const scaleX = innerWidth / Math.max(bounds.maxLon - bounds.minLon, 0.001);
      const scaleY = innerHeight / Math.max(bounds.maxLat - bounds.minLat, 0.001);
      const project = ([lon, lat]) => [
        padding.left + (lon - bounds.minLon) * scaleX,
        padding.top + (bounds.maxLat - lat) * scaleY
      ];

      for (const section of state.sections) {
        if (section.geometry.length < 2) continue;
        const selected = section.id === state.selectedId;
        if (selected) continue;
        ctx.beginPath();
        section.geometry.forEach((point, index) => {
          const [x, y] = project(point);
          if (!index) ctx.moveTo(x, y);
          else ctx.lineTo(x, y);
        });
        ctx.strokeStyle = "rgba(46, 100, 96, 0.17)";
        ctx.lineWidth = 0.8;
        ctx.stroke();
      }

      const selected = state.selected;
      if (selected && selected.geometry.length) {
        ctx.save();
        ctx.beginPath();
        selected.geometry.forEach((point, index) => {
          const [x, y] = project(point);
          if (!index) ctx.moveTo(x, y);
          else ctx.lineTo(x, y);
        });
        ctx.strokeStyle = "rgba(255, 249, 237, 0.94)";
        ctx.lineWidth = 5.5;
        ctx.lineJoin = "round";
        ctx.lineCap = "round";
        ctx.stroke();
        ctx.strokeStyle = "#ce6e47";
        ctx.lineWidth = 2.2;
        ctx.stroke();
        ctx.restore();

        const end = project(selected.geometry[selected.geometry.length - 1]);
        const start = project(selected.geometry[0]);
        ctx.beginPath();
        ctx.arc(start[0], start[1], 2.6, 0, Math.PI * 2);
        ctx.fillStyle = "#536f68";
        ctx.fill();
        ctx.beginPath();
        ctx.arc(end[0], end[1], 3.4, 0, Math.PI * 2);
        ctx.fillStyle = "#fffaf0";
        ctx.fill();
        ctx.lineWidth = 1.4;
        ctx.strokeStyle = "#c5653e";
        ctx.stroke();
      }

      if (selected && Number.isFinite(selected.buoy.lon) && Number.isFinite(selected.buoy.lat)) {
        const [x, y] = project([selected.buoy.lon, selected.buoy.lat]);
        ctx.beginPath();
        ctx.arc(x, y, 12, 0, Math.PI * 2);
        ctx.fillStyle = "rgba(17, 125, 112, 0.10)";
        ctx.fill();
        ctx.beginPath();
        ctx.arc(x, y, 6.5, 0, Math.PI * 2);
        ctx.fillStyle = "rgba(255, 253, 246, 0.94)";
        ctx.fill();
        ctx.strokeStyle = "#0c756d";
        ctx.lineWidth = 2;
        ctx.stroke();
        ctx.beginPath();
        ctx.arc(x, y, 2.2, 0, Math.PI * 2);
        ctx.fillStyle = "#0c756d";
        ctx.fill();
        ctx.font = '600 10px "Ubuntu Mono", monospace';
        ctx.fillStyle = "#285a54";
        const label = selected.id;
        const textWidth = ctx.measureText(label).width;
        const labelX = Math.min(width - textWidth - 8, x + 10);
        const labelY = Math.max(14, y - 10);
        ctx.fillStyle = "rgba(255, 253, 247, 0.9)";
        ctx.fillRect(labelX - 3, labelY - 10, textWidth + 6, 14);
        ctx.fillStyle = "#285a54";
        ctx.fillText(label, labelX, labelY);
      }

      ctx.font = '10px "Ubuntu", sans-serif';
      ctx.fillStyle = "rgba(46, 84, 79, 0.62)";
      ctx.fillText(`${state.sections.length} 个断面 · 本地结构化数据`, 12, height - 7);
    });
  }

  function renderMap() {
    const section = state.selected;
    if (state.failure.baseMap) {
      refs.mapFallback.hidden = false;
      refs.chartBase.hidden = true;
      refs.chartCanvas.hidden = true;
      refs.mapStatus.textContent = "图幅底图不可得 · 读数定位";
      refs.mapStatus.className = "map-status is-bad";
      refs.fallbackSectionId.textContent = section ? section.id : "—";
      refs.fallbackBuoyId.textContent = section ? section.buoy.id : "—";
      refs.fallbackRecordCount.textContent = section ? `${section.recordCount} 条` : "—";
    } else {
      refs.mapFallback.hidden = true;
      refs.chartBase.hidden = false;
      refs.chartCanvas.hidden = false;
      if (state.failure.styles) {
        refs.mapStatus.textContent = "样式降级 · 几何可绘制";
        refs.mapStatus.className = "map-status is-warn";
      } else {
        refs.mapStatus.textContent = "图幅资源正常";
        refs.mapStatus.className = "map-status";
      }
      drawMap();
    }
    if (section) {
      refs.mapFootMain.innerHTML = `当前 <strong>${escapeHtml(section.id)}</strong> · 浮标 <strong>${escapeHtml(section.buoy.id)}</strong> · ${section.geometry.length ? `${section.geometry.length} 个折点` : "未提供几何"}`;
    } else {
      refs.mapFootMain.textContent = state.sections.length ? "请在断面目录中选择断面" : "空工作区 · 等待导入断面";
    }
  }

  function renderFailureIndicators() {
    const mapMissing = state.failure.baseMap;
    const styleMissing = state.failure.styles;
    refs.resourceMap.textContent = mapMissing ? "图幅底图 · 不可得" : "图幅底图 · 正常";
    refs.resourceMap.className = `resource-pill${mapMissing ? " is-bad" : ""}`;
    refs.resourceStyle.textContent = styleMissing ? "样式资源 · 不可得" : "样式资源 · 正常";
    refs.resourceStyle.className = `resource-pill${styleMissing ? " is-warn" : ""}`;
    refs.resourceData.className = "resource-pill";
    refs.failMapSwitch.setAttribute("aria-checked", String(mapMissing));
    refs.failStyleSwitch.setAttribute("aria-checked", String(styleMissing));
    refs.diagnosticNote.textContent = mapMissing || styleMissing
      ? "失败注入只影响增强资源；断面编号、浮标要素、观测记录与核对判定均未改动。"
      : "失败注入只影响增强资源，不修改断面、浮标与观测记录数据。";
    if (mapMissing && styleMissing) {
      refs.linkChip.textContent = "图幅与样式不可得 · 读数优先";
      refs.linkChip.className = "chip is-bad";
      refs.statusLink.textContent = "图幅与样式不可得 · 编号与读数仍可读";
      refs.statusDot.className = "status-dot is-warn";
    } else if (mapMissing) {
      refs.linkChip.textContent = "图幅不可得 · 读数优先";
      refs.linkChip.className = "chip is-warn";
      refs.statusLink.textContent = "图幅不可得 · 读数定位继续";
      refs.statusDot.className = "status-dot is-warn";
    } else if (styleMissing) {
      refs.linkChip.textContent = "样式降级 · 归属完整";
      refs.linkChip.className = "chip is-warn";
      refs.statusLink.textContent = "样式资源不可得 · 简化视图仍可读";
      refs.statusDot.className = "status-dot is-warn";
    } else {
      refs.linkChip.textContent = state.network === "shore" ? "岸基常规 · 资源完整" : "船岸弱网 · 读数优先";
      refs.linkChip.className = "chip";
      refs.statusLink.textContent = state.network === "shore" ? "岸基常规链路 · 资源正常" : "船岸弱网 · 本地读数优先";
      refs.statusDot.className = "status-dot";
    }
    document.body.classList.toggle("style-resource-missing", styleMissing);
    document.body.classList.toggle("map-resource-missing", mapMissing);
  }

  function updateSelectionDependentViews() {
    renderSectionIdentity(state.selected);
    renderReadings(state.selected);
    renderObservations(state.selected);
    renderMap();
    renderAuditMini();
    renderFailureIndicators();
  }

  function markSelectedInList() {
    qsa(".section-row", refs.sectionList).forEach((row) => {
      const selected = row.dataset.sectionId === state.selectedId;
      row.classList.toggle("is-selected", selected);
      row.setAttribute("aria-selected", String(selected));
    });
  }

  function verifyAssociation(section = state.selected) {
    if (!section) {
      return {
        sectionId: null,
        readingMismatches: 0,
        recordMismatches: 0,
        readingDomCount: 0,
        recordDomCount: 0,
        expectedReadings: 0,
        expectedRecords: 0,
        mismatchCount: 0
      };
    }
    const readingMismatches = section.buoy.elements.filter((element) =>
      element.sectionId !== section.id || element.buoyId !== section.buoy.id
    ).length;
    const recordMismatches = section.observations.filter((record) =>
      record.sectionId !== section.id
      || record.buoyId !== section.buoy.id
      || record.items.some((item) => item.sectionId !== section.id || item.recordId !== record.id)
    ).length;
    const readingRows = qsa('[data-testid="reading-row"]', refs.readingList);
    const recordRows = qsa('[data-testid="observation-row"]', refs.recordsBody);
    const domReadingMismatches = readingRows.filter((row) =>
      row.dataset.sectionId !== section.id || row.dataset.buoyId !== section.buoy.id
    ).length + (readingRows.length === section.buoy.elements.length ? 0 : 1);
    const recordRenderPending = refs.recordsTable.dataset.rendering === "true";
    const domRecordMismatches = recordRows.filter((row) =>
      row.dataset.sectionId !== section.id || row.dataset.buoyId !== section.buoy.id
    ).length + (!recordRenderPending && recordRows.length !== section.observations.length ? 1 : 0);
    const mismatchCount = readingMismatches + recordMismatches + domReadingMismatches + domRecordMismatches;
    state.mismatchCount = mismatchCount;
    state.lastRendered = {
      sectionId: section.id,
      readingIds: readingRows.map((row) => row.dataset.readingId),
      recordIds: recordRows.map((row) => row.dataset.recordId)
    };
    return {
      sectionId: section.id,
      buoyId: section.buoy.id,
      readingMismatches,
      recordMismatches,
      domReadingMismatches,
      domRecordMismatches,
      readingDomCount: readingRows.length,
      recordDomCount: recordRows.length,
      expectedReadings: section.buoy.elements.length,
      expectedRecords: section.observations.length,
      mismatchCount
    };
  }

  function finishInteraction(startedAt) {
    requestAnimationFrame(() => {
      const duration = now() - startedAt;
      state.timings.selectionLatencies.push(duration);
      if (state.timings.selectionLatencies.length > 160) state.timings.selectionLatencies.shift();
      state.timings.lastInteractionAt = startedAt;
      state.timings.lastPaintAt = now();
      verifyAssociation();
      updateMetrics();
    });
  }

  function selectSection(sectionId, options = {}) {
    const startedAt = options.interactionStartedAt ?? now();
    const section = state.sectionMap.get(String(sectionId));
    if (!section) {
      showToast(`无法定位：工作区中没有断面 ${sectionId}`, "error");
      return false;
    }
    state.selectedId = section.id;
    state.selected = section;
    markSelectedInList();
    updateSelectionDependentViews();
    verifyAssociation();
    renderAuditDrawer();
    if (options.updateUrl !== false) {
      try {
        const url = new URL(window.location.href);
        url.searchParams.set("section", section.id);
        history.replaceState(null, "", url);
      } catch {
        // URL state is a convenience and does not affect data association.
      }
    }
    if (options.userInitiated) finishInteraction(startedAt);
    return true;
  }

  function exactSectionForQuery(query) {
    const normalized = query.trim().toLowerCase();
    if (!normalized) return null;
    return state.sections.find((section) => section.id.toLowerCase() === normalized)
      || state.sections.find((section) => section.id.toLowerCase().replace(/[^a-z0-9]/g, "") === normalized.replace(/[^a-z0-9]/g, ""))
      || (() => {
        const compact = normalized.replace(/[^a-z0-9]/g, "");
        return state.sections.find((section) => {
          const candidate = section.id.toLowerCase().replace(/[^a-z0-9]/g, "");
          const numeric = compact.match(/^([a-z]*)(\d+)$/);
          const candidateNumeric = candidate.match(/^([a-z]*)(\d+)$/);
          return numeric && candidateNumeric
            && numeric[1] === candidateNumeric[1]
            && Number(numeric[2]) === Number(candidateNumeric[2]);
        });
      })()
      || null;
  }

  function performSearch(options = {}) {
    const startedAt = now();
    const query = refs.sectionSearch.value.trim();
    state.query = query;
    renderSectionList({ preserveScroll: false });
    if (!query) {
      showToast("已清除检索条件");
      return;
    }
    const exact = exactSectionForQuery(query);
    const visible = visibleSections();
    if (exact) {
      selectSection(exact.id, { userInitiated: options.userInitiated, interactionStartedAt: startedAt });
      showToast(`已定位断面 ${exact.id} · ${exact.recordCount} 条观测记录`);
      return;
    }
    if (visible.length === 1) {
      selectSection(visible[0].id, { userInitiated: options.userInitiated, interactionStartedAt: startedAt });
      showToast(`已定位断面 ${visible[0].id}`);
      return;
    }
    if (visible.length > 1) {
      showToast(`找到 ${visible.length} 个断面，请选择编号或继续输入`);
      return;
    }
    if (!state.sections.length) {
      showToast("当前工作区没有断面；检索入口保持可用", "error");
    } else {
      showToast(`无法定位：没有匹配 ${query} 的断面`, "error");
    }
  }

  function toggleBuoyPanel() {
    const startedAt = now();
    state.collapsed = !state.collapsed;
    refs.readingList.hidden = state.collapsed;
    refs.readingSectionLabel.hidden = state.collapsed;
    refs.buoyCollapsed.hidden = !state.collapsed;
    refs.toggleBuoy.setAttribute("aria-expanded", String(!state.collapsed));
    refs.toggleBuoyText.textContent = state.collapsed ? "展开" : "收起";
    refs.buoyCard.classList.toggle("is-collapsed", state.collapsed);
    refs.buoyCollapsedCount.textContent = String(state.selected?.buoy.elements.length || 0);
    finishInteraction(startedAt);
  }

  function setFailure(kind, failed, origin = "manual") {
    if (kind !== "baseMap" && kind !== "styles") return;
    state.failure[kind] = Boolean(failed);
    state.failureOrigin[kind] = failed ? origin : null;
    if (kind === "styles") {
      const loadedStyle = byId("optional-style-layer");
      if (loadedStyle) loadedStyle.media = failed ? "not all" : "all";
    }
    if (kind === "baseMap") {
      refs.chartBase.hidden = Boolean(failed);
    }
    renderMap();
    renderFailureIndicators();
    renderAuditMini();
    renderAuditDrawer();
  }

  function loadOptionalStyles() {
    if (state.failure.styles) return;
    fetch("./assets/workbench.css", { cache: "force-cache" })
      .then((response) => {
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        return response.text();
      })
      .then((css) => {
        const style = document.createElement("style");
        style.id = "optional-style-layer";
        style.media = state.failure.styles ? "not all" : "all";
        style.textContent = css;
        document.head.appendChild(style);
      })
      .catch(() => setFailure("styles", true, "network"));
  }

  function loadExtendedFont() {
    if (window.__workbenchExtendedFontPromise) return window.__workbenchExtendedFontPromise;
    window.__workbenchExtendedFontPromise = new Promise((resolve) => {
      if (typeof FontFace !== "function") {
        resolve(false);
        return;
      }
      const extended = new FontFace(
        "Workbench Extended",
        'url("./assets/workbench-extended.woff2") format("woff2")',
        { display: "swap", weight: "300 900" }
      );
      extended.load()
        .then((loaded) => {
          document.fonts.add(loaded);
          resolve(true);
        })
        .catch(() => resolve(false));
    });
    return window.__workbenchExtendedFontPromise;
  }

  function detectMapResource() {
    refs.chartBase.addEventListener("error", () => {
      setFailure("baseMap", true, "network");
      refs.resourceMap.textContent = "图幅底图 · 不可得";
    });
    refs.chartBase.addEventListener("load", () => {
      if (state.failureOrigin.baseMap === "network") setFailure("baseMap", false, "network");
      drawMap();
    });
    const verifyDecoded = () => {
      if (refs.chartBase.complete && refs.chartBase.naturalWidth === 0 && !state.failure.baseMap) {
        setFailure("baseMap", true, "network");
      }
    };
    if (refs.chartBase.complete) window.setTimeout(verifyDecoded, 0);
    else refs.chartBase.addEventListener("load", verifyDecoded, { once: true });
    refs.chartBase.addEventListener("error", verifyDecoded, { once: true });
  }

  function applyQueryFailureModes() {
    const params = new URLSearchParams(window.location.search);
    const fail = (params.get("fail") || "").toLowerCase();
    if (fail === "map" || fail === "base" || fail === "both" || fail === "all") {
      setFailure("baseMap", true, "query");
    }
    if (fail === "style" || fail === "styles" || fail === "both" || fail === "all") {
      setFailure("styles", true, "query");
    }
    const network = params.get("network");
    if (network === "shore") {
      state.network = "shore";
      qsa("[data-network]").forEach((button) => {
        button.classList.toggle("is-active", button.dataset.network === "shore");
      });
    }
  }

  function openOverlay(element, scrim = refs.modalScrim) {
    scrim.hidden = false;
    element.hidden = false;
    const focusable = element.querySelector("input, button, select, textarea, a[href]");
    if (focusable) window.setTimeout(() => focusable.focus(), 30);
  }

  function closeOverlay(element, scrim = refs.modalScrim) {
    element.hidden = true;
    if (refs.auditDrawer.hidden && refs.importDialog.hidden && refs.diagnosticsDialog.hidden) {
      scrim.hidden = true;
      refs.modalScrim.hidden = true;
    }
  }

  function openAudit() {
    refs.auditScrim.hidden = false;
    refs.auditDrawer.hidden = false;
    renderAuditDrawer();
    refs.auditClose.focus();
  }

  function closeAudit() {
    refs.auditDrawer.hidden = true;
    refs.auditScrim.hidden = true;
  }

  function openImport() {
    state.pendingImport = null;
    state.pendingImportName = "";
    resetImportButton();
    refs.importFileState.hidden = true;
    refs.importFileState.textContent = "";
    refs.workspaceFile.value = "";
    const current = qs(`input[name="scenario"][value="${CSS.escape(state.scenario)}"]`, refs.scenarioGrid);
    if (current) current.checked = true;
    openOverlay(refs.importDialog);
  }

  function openDiagnostics() {
    updateMetrics();
    openOverlay(refs.diagnosticsDialog);
  }

  function closeAllDialogs() {
    refs.importDialog.hidden = true;
    refs.diagnosticsDialog.hidden = true;
    refs.modalScrim.hidden = true;
    closeAudit();
  }

  function persistScenario(scenario) {
    try {
      localStorage.setItem("workbench.scenario.v1", scenario);
      if (scenario !== "import") localStorage.removeItem("workbench.workspace.v1");
    } catch {
      // Persistence is optional; the current in-memory data remains authoritative.
    }
  }

  function persistImportedWorkspace(raw) {
    try {
      const serialized = JSON.stringify(raw);
      localStorage.setItem("workbench.scenario.v1", "import");
      localStorage.setItem("workbench.workspace.v1", serialized);
      return true;
    } catch {
      return false;
    }
  }

  async function loadScenario(id) {
    const scenarioId = id || "default";
    const relativeUrl = `./data/scenarios/${encodeURIComponent(scenarioId)}.json`;
    if (window.__workbenchBootData?.url === relativeUrl) {
      return { raw: await window.__workbenchBootData.promise, scenarioId };
    }
    const response = await fetch(`./data/scenarios/${encodeURIComponent(scenarioId)}.json`, {
      cache: "force-cache",
      credentials: "omit"
    });
    if (!response.ok) throw new Error(`工作区数据不可得（HTTP ${response.status}）`);
    const raw = await response.json();
    return { raw, scenarioId };
  }

  function applyWorkspace(workspace, options = {}) {
    state.workspace = workspace.workspace;
    state.sections = workspace.sections;
    state.sectionMap = new Map(workspace.sections.map((section) => [section.id, section]));
    state.selectedId = null;
    state.selected = null;
    state.query = "";
    state.mapBounds = computeMapBounds();
    refs.sectionSearch.value = "";
    if (options.scenario) {
      state.scenario = options.scenario;
      app.dataset.scenario = options.scenario;
    }
    state.sourceLabel = options.sourceLabel || (options.scenario && options.scenario !== "import" ? "内置场景" : "用户文件");
    renderWorkspaceMeta();
    renderWorkspaceSummary();
    renderSectionList({ preserveScroll: false });
    updateSelectionDependentViews();
    renderAuditDrawer();

    if (workspace.sections.length) {
      const params = new URLSearchParams(window.location.search);
      const requested = options.initialId
        || params.get("section")
        || decodeURIComponent(window.location.hash.replace(/^#\/?/, ""))
        || workspace.sections[0].id;
      const initial = state.sectionMap.get(requested) || workspace.sections[0];
      selectSection(initial.id, { updateUrl: false });
    } else {
      updateSelectionDependentViews();
      renderAuditDrawer();
    }
  }

  async function loadInitialWorkspace() {
    const params = new URLSearchParams(window.location.search);
    const explicitData = params.get("data");
    const explicitScenario = params.get("scenario");
    let storedScenario = null;
    let storedWorkspace = null;
    try {
      storedScenario = localStorage.getItem("workbench.scenario.v1");
      if (!explicitScenario && storedScenario === "import") {
        storedWorkspace = localStorage.getItem("workbench.workspace.v1");
      }
    } catch {
      storedScenario = null;
    }

    if (explicitData) {
      if (window.__workbenchBootData?.url === explicitData) {
        const raw = await window.__workbenchBootData.promise;
        const workspace = normalizeWorkspace(raw);
        applyWorkspace(workspace, { scenario: "import", sourceLabel: "用户文件" });
        return;
      }
      const response = await fetch(explicitData, { cache: "no-store" });
      if (!response.ok) throw new Error(`指定描述文件不可得（HTTP ${response.status}）`);
      const raw = await response.json();
      const workspace = normalizeWorkspace(raw);
      applyWorkspace(workspace, { scenario: "import", sourceLabel: "用户文件" });
      return;
    }

    if (storedWorkspace) {
      try {
        const raw = JSON.parse(storedWorkspace);
        const workspace = normalizeWorkspace(raw);
        applyWorkspace(workspace, { scenario: "import", sourceLabel: "本地恢复" });
        return;
      } catch {
        // Fall through to an explicit or default scenario.
      }
    }

    const scenario = explicitScenario || (storedScenario && storedScenario !== "import" ? storedScenario : "default");
    const { raw, scenarioId } = await loadScenario(scenario);
    const workspace = normalizeWorkspace(raw);
    applyWorkspace(workspace, {
      scenario: scenarioId,
      sourceLabel: scenarioId === "default" ? "内置场景" : "验收场景"
    });
    persistScenario(scenarioId);
  }

  async function applyImport() {
    if (state.pendingImport) {
      try {
        const workspace = normalizeWorkspace(state.pendingImport);
        const persisted = persistImportedWorkspace(state.pendingImport);
        applyWorkspace(workspace, { scenario: "import", sourceLabel: state.pendingImportName || "用户文件" });
        closeAllDialogs();
        showToast(
          `已导入 ${workspace.sections.length} 个断面${persisted ? "" : "（文件较大，本次会话内有效）"}`
        );
        state.pendingImport = null;
      } catch (error) {
        showToast(`导入失败：${error.message}`, "error", 3600);
      }
      return;
    }

    const selected = qs('input[name="scenario"]:checked', refs.scenarioGrid);
    const scenario = selected ? selected.value : "default";
    refs.scenarioApply.disabled = true;
    try {
      const { raw, scenarioId } = await loadScenario(scenario);
      const workspace = normalizeWorkspace(raw);
      applyWorkspace(workspace, {
        scenario: scenarioId,
        sourceLabel: scenarioId === "default" ? "内置场景" : "验收场景"
      });
      persistScenario(scenarioId);
      closeAllDialogs();
      showToast(`已载入 ${workspace.sections.length} 个断面的工作区`);
    } catch (error) {
      showToast(`载入失败：${error.message}`, "error", 3600);
    } finally {
      refs.scenarioApply.disabled = false;
    }
  }

  async function readWorkspaceFile(file) {
    if (!file) return;
    refs.importFileState.hidden = false;
    refs.importFileState.textContent = `正在解析 ${file.name} …`;
    try {
      const text = await file.text();
      const raw = JSON.parse(text);
      const workspace = normalizeWorkspace(raw);
      state.pendingImport = raw;
      state.pendingImportName = file.name;
      refs.importFileState.textContent = `${file.name} · 已识别 ${workspace.sections.length} 个断面、${workspace.sections.reduce((sum, section) => sum + section.recordCount, 0).toLocaleString("zh-CN")} 条观测记录`;
      qsa('input[name="scenario"]', refs.scenarioGrid).forEach((input) => { input.checked = false; });
      refs.scenarioApply.textContent = "导入此描述文件";
    } catch (error) {
      state.pendingImport = null;
      state.pendingImportName = "";
      refs.importFileState.textContent = `无法解析：${error.message}`;
      showToast(`描述文件解析失败：${error.message}`, "error", 3600);
    }
  }

  function resetImportButton() {
    refs.scenarioApply.textContent = "载入所选工作区";
  }

  function auditSummaryText() {
    const total = state.sections.length;
    const complete = state.sections.filter((section) => section.verification.status === "complete").length;
    const pending = state.sections.filter((section) => section.verification.status === "pending").length;
    const unavailable = state.sections.filter((section) => section.verification.status === "unavailable").length;
    const failures = [];
    if (state.failure.baseMap) failures.push("图幅底图不可得");
    if (state.failure.styles) failures.push("样式资源不可得");
    const selected = auditFor().section;
    return [
      `断面读图工作台 · ${state.workspace.name}`,
      `日期：${state.workspace.date || "未标注"}　单位：${state.workspace.station}`,
      `失败条件：${failures.length ? failures.join("、") : "无"}`,
      `当前断面：${selected ? `${selected.id}（${selected.name}）` : "无法定位"}`,
      selected ? `浮标归属：${selected.buoy.id}；读数条目：${selected.readingCount} 项；观测记录：${selected.recordCount} 条` : "",
      selected ? `核对判定：${verificationLabel(selected.verification.status)}。${auditFor().reason}` : "",
      `工作区合计：断面 ${total}；可完成 ${complete}；待确认 ${pending}；不可完成 ${unavailable}。`,
      "说明：图幅不可得时仍以编号—浮标要素—观测记录完成定位与核对；与断面本身无法定位不同。"
    ].filter(Boolean).join("\n");
  }

  async function copyAuditSummary() {
    const text = auditSummaryText();
    try {
      await navigator.clipboard.writeText(text);
      showToast("核对说明已复制到剪贴板");
    } catch {
      const area = document.createElement("textarea");
      area.value = text;
      area.style.position = "fixed";
      area.style.opacity = "0";
      document.body.appendChild(area);
      area.select();
      const ok = document.execCommand("copy");
      area.remove();
      showToast(ok ? "核对说明已复制到剪贴板" : "复制失败，请手动选择文本", ok ? "normal" : "error");
    }
  }

  function exportAuditSummary() {
    const selected = auditFor().section;
    const lines = [
      ["section_id", "section_name", "buoy_id", "readings", "records", "verification", "geometry", "reason"],
      ...state.sections.map((section) => {
        const reason = section.id === selected?.id
          ? auditFor(section).reason
          : (section.verification.reason || "断面已定位，读数核对可完成。");
        return [
          section.id,
          section.name,
          section.buoy.id,
          section.readingCount,
          section.recordCount,
          verificationLabel(section.verification.status),
          state.failure.baseMap ? "不可得" : (section.geometry.length ? "可绘制" : "未提供"),
          reason
        ];
      })
    ];
    const csv = "\uFEFF" + lines.map((line) => line.map((cell) => `"${String(cell).replace(/"/g, '""')}"`).join(",")).join("\r\n");
    const blob = new Blob([csv], { type: "text/csv;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `断面核对清单-${state.workspace.date || "当日"}.csv`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    showToast("核对清单已导出");
  }

  async function markReady() {
    if (state.timings.ready) return;
    await Promise.race([
      document.fonts?.ready || Promise.resolve(),
      new Promise((resolve) => window.setTimeout(resolve, 1500))
    ]);
    requestAnimationFrame(() => {
      requestAnimationFrame(() => {
        state.timings.ready = true;
        state.timings.firstReadableAt = now();
        const bytes = getResourceBytes();
        state.timings.initialBytes = bytes.bytes;
        state.timings.initialResourceCount = bytes.count;
        app.dataset.ready = "true";
        document.documentElement.dataset.ready = "true";
        try {
          performance.mark("workbench-readable");
          performance.measure("workbench-first-readable", { start: navigationStart, end: performance.timeOrigin + state.timings.firstReadableAt });
        } catch {
          // The exposed metrics remain available when User Timing is restricted.
        }
        updateMetrics();
        verifyAssociation();
        window.setTimeout(loadOptionalStyles, 40);
        window.setTimeout(loadExtendedFont, 80);
      });
    });
  }

  function bindEvents() {
    refs.searchForm.addEventListener("submit", (event) => {
      event.preventDefault();
      performSearch({ userInitiated: true });
    });
    refs.sectionSearch.addEventListener("input", () => {
      const startedAt = now();
      const query = refs.sectionSearch.value.trim();
      state.query = query;
      renderSectionList({ preserveScroll: false });
      const exact = exactSectionForQuery(query);
      if (exact && state.selectedId !== exact.id) {
        selectSection(exact.id, { userInitiated: true, interactionStartedAt: startedAt });
      }
    });
    refs.sectionSearch.addEventListener("keydown", (event) => {
      if (event.key === "Escape") {
        refs.sectionSearch.value = "";
        state.query = "";
        renderSectionList({ preserveScroll: false });
        refs.sectionSearch.blur();
      }
    });

    refs.sectionList.addEventListener("click", (event) => {
      const row = event.target.closest("[data-section-id]");
      if (row) {
        selectSection(row.dataset.sectionId, { userInitiated: true });
        return;
      }
      const action = event.target.closest("[data-action]")?.dataset.action;
      if (action === "open-import") openImport();
      if (action === "load-default") {
        loadScenario("default")
          .then(({ raw, scenarioId }) => {
            const workspace = normalizeWorkspace(raw);
            applyWorkspace(workspace, { scenario: scenarioId, sourceLabel: "内置场景" });
            persistScenario(scenarioId);
            showToast("已载入综合示例工作区");
          })
          .catch((error) => showToast(`载入失败：${error.message}`, "error"));
      }
    });

    refs.toggleBuoy.addEventListener("click", toggleBuoyPanel);
    refs.auditOpen.addEventListener("click", openAudit);
    refs.auditClose.addEventListener("click", closeAudit);
    refs.auditScrim.addEventListener("click", closeAudit);
    refs.copyAudit.addEventListener("click", copyAuditSummary);
    refs.exportAudit.addEventListener("click", exportAuditSummary);

    refs.importOpen.addEventListener("click", openImport);
    refs.diagnosticsOpen.addEventListener("click", openDiagnostics);
    refs.modalScrim.addEventListener("click", closeAllDialogs);
    qsa("[data-close-dialog]").forEach((button) => {
      button.addEventListener("click", closeAllDialogs);
    });

    refs.scenarioGrid.addEventListener("change", () => {
      state.pendingImport = null;
      state.pendingImportName = "";
      refs.importFileState.hidden = true;
      refs.workspaceFile.value = "";
      resetImportButton();
    });
    refs.scenarioApply.addEventListener("click", applyImport);

    refs.workspaceFile.addEventListener("change", () => {
      readWorkspaceFile(refs.workspaceFile.files?.[0]);
    });
    ["dragenter", "dragover"].forEach((type) => {
      refs.dropZone.addEventListener(type, (event) => {
        event.preventDefault();
        refs.dropZone.classList.add("is-dragover");
      });
    });
    ["dragleave", "drop"].forEach((type) => {
      refs.dropZone.addEventListener(type, (event) => {
        event.preventDefault();
        refs.dropZone.classList.remove("is-dragover");
      });
    });
    refs.dropZone.addEventListener("drop", (event) => {
      const file = event.dataTransfer?.files?.[0];
      if (file) readWorkspaceFile(file);
    });

    refs.failMapSwitch.addEventListener("click", () => {
      setFailure("baseMap", !state.failure.baseMap, "manual");
    });
    refs.failStyleSwitch.addEventListener("click", () => {
      setFailure("styles", !state.failure.styles, "manual");
    });
    refs.diagnosticsReset.addEventListener("click", () => {
      setFailure("baseMap", false, "manual");
      setFailure("styles", false, "manual");
      showToast("增强资源状态已恢复");
    });
    qsa("[data-network]").forEach((button) => {
      button.addEventListener("click", () => {
        state.network = button.dataset.network;
        qsa("[data-network]").forEach((item) => item.classList.toggle("is-active", item === button));
        renderFailureIndicators();
      });
    });

    document.addEventListener("keydown", (event) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        refs.sectionSearch.focus();
        refs.sectionSearch.select();
      }
      if (event.key === "Escape") {
        if (!refs.auditDrawer.hidden) closeAudit();
        if (!refs.importDialog.hidden || !refs.diagnosticsDialog.hidden) closeAllDialogs();
      }
    });

    const observer = new ResizeObserver(() => drawMap());
    observer.observe(refs.mapStage);
    window.addEventListener("hashchange", () => {
      const id = decodeURIComponent(window.location.hash.replace(/^#\/?/, ""));
      if (id && state.sectionMap.has(id)) selectSection(id, { userInitiated: false, updateUrl: false });
    });
  }

  function getAuditSnapshot(sectionId = state.selectedId) {
    const section = sectionId ? state.sectionMap.get(sectionId) : null;
    if (!section) return auditFor(null);
    return auditFor(section);
  }

  function publicSnapshot() {
    return {
      workspace: { ...state.workspace },
      scenario: state.scenario,
      sectionCount: state.sections.length,
      selectedId: state.selectedId,
      selected: state.selected ? {
        id: state.selected.id,
        name: state.selected.name,
        buoyId: state.selected.buoy.id,
        readingCount: state.selected.readingCount,
        recordCount: state.selected.recordCount,
        verification: { ...state.selected.verification }
      } : null,
      failure: { ...state.failure },
      network: state.network,
      mismatchCount: state.mismatchCount,
      lastRendered: {
        sectionId: state.lastRendered.sectionId,
        readingCount: state.lastRendered.readingIds.length,
        recordCount: state.lastRendered.recordIds.length
      }
    };
  }

  function exposeApi() {
    window.__workbench = {
      ready: () => state.timings.ready,
      getState: publicSnapshot,
      getMetrics: () => {
        const bytes = state.timings.initialBytes ?? getResourceBytes().bytes;
        const selectionP95 = p95(state.timings.selectionLatencies);
        return {
          ready: state.timings.ready,
          firstReadableAt: state.timings.firstReadableAt,
          firstReadableSeconds: state.timings.firstReadableAt === null ? null : state.timings.firstReadableAt / 1000,
          initialTransferBytes: bytes,
          initialTransferKiB: bytes === null ? null : bytes / 1024,
          initialResourceCount: state.timings.initialResourceCount,
          selectionP95,
          selectionMax: state.timings.selectionLatencies.length ? Math.max(...state.timings.selectionLatencies) : null,
          selectionSamples: state.timings.selectionLatencies.length,
          mismatchCount: state.mismatchCount,
          sectionCount: state.sections.length,
          memory: memorySnapshot()
        };
      },
      verify: () => verifyAssociation(),
      getSection: (id) => {
        const section = state.sectionMap.get(String(id));
        if (!section) return null;
        return {
          id: section.id,
          name: section.name,
          region: section.region,
          buoy: {
            id: section.buoy.id,
            name: section.buoy.name,
            lat: section.buoy.lat,
            lon: section.buoy.lon,
            elements: section.buoy.elements.map((item) => ({ ...item }))
          },
          observations: section.observations.map((record) => ({
            id: record.id,
            time: record.time,
            sectionId: record.sectionId,
            buoyId: record.buoyId,
            status: record.status,
            items: record.items.map((item) => ({ ...item }))
          })),
          verification: { ...section.verification }
        };
      },
      getAudit: getAuditSnapshot,
      selectSection: (id) => selectSection(id, { userInitiated: true }),
      search: (query) => {
        refs.sectionSearch.value = String(query || "");
        performSearch({ userInitiated: true });
      },
      setFailure: (kind, failed) => setFailure(kind === "map" ? "baseMap" : kind === "style" ? "styles" : kind, failed, "api"),
      toggleBuoy: () => toggleBuoyPanel(),
      openAudit: () => openAudit(),
      closeAudit: () => closeAudit(),
      readyPromise: null
    };
  }

  async function boot() {
    state.timings.renderStart = now();
    applyQueryFailureModes();
    detectMapResource();
    bindEvents();
    exposeApi();
    try {
      await loadInitialWorkspace();
      renderFailureIndicators();
      renderWorkspaceSummary();
      renderSectionList({ preserveScroll: false });
      markReady();
    } catch (error) {
      refs.workspaceName.textContent = "工作区装载失败";
      refs.sectionList.innerHTML = emptyStateHtml(
        "断面数据暂不可得",
        `无法读取结构化断面数据：${error.message}。检索入口保留，可导入本地描述文件继续。`
      );
      refs.searchSummary.innerHTML = "<strong>0</strong> 个断面 · 等待数据";
      refs.mapFallback.hidden = false;
      refs.mapStatus.textContent = "数据不可得";
      refs.mapStatus.className = "map-status is-bad";
      renderFailureIndicators();
      markReady();
      showToast(`工作区装载失败：${error.message}`, "error", 4200);
    }
  }

  boot();
})();
