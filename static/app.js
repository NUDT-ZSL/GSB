const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

const state = {
  bootstrap: null,
  samples: [],
  sampleId: null,
  input: null,
  result: null,
  loading: false,
  activeTab: "aggregate",
  editorTab: "events",
  requestId: 0,
  toastTimer: null,
};

function escapeHtml(value) {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function formatNumber(value, options = {}) {
  if (value === null || value === undefined) return "—";
  if (typeof value === "string") return value;
  const number = Number(value);
  if (!Number.isFinite(number)) return String(value);
  if (number === 0) return options.zero || "0.0000";
  const absolute = Math.abs(number);
  if (absolute >= 100000 || absolute < 0.00001) {
    return number.toExponential(options.expDigits ?? 3).replace("e+", "e");
  }
  if (absolute >= 1000) {
    return number.toLocaleString("en-US", {
      maximumFractionDigits: 2,
      minimumFractionDigits: 0,
    });
  }
  let digits = options.digits;
  if (digits === undefined) {
    if (absolute >= 100) digits = 2;
    else if (absolute >= 1) digits = 4;
    else digits = 6;
  }
  return number.toFixed(digits).replace(/(\.\d*?[1-9])0+$|\.0+$/, "$1");
}

function formatMs(value) {
  const number = Number(value);
  if (!Number.isFinite(number)) return "—";
  if (number < 0.01) return "<0.010 ms";
  return `${number.toFixed(3)} ms`;
}

function formatBytes(value) {
  const number = Number(value);
  if (!Number.isFinite(number)) return "—";
  if (number < 1024) return `${number} B`;
  if (number < 1024 * 1024) return `${(number / 1024).toFixed(1)} KiB`;
  return `${(number / (1024 * 1024)).toFixed(2)} MiB`;
}

function vectorText(values, limit = 3) {
  if (!Array.isArray(values)) return "—";
  const visible = values.slice(0, limit).map((value) => formatNumber(value));
  return `${visible.join(" / ")}${values.length > limit ? " / …" : ""}`;
}

function displayWindow(window) {
  return typeof window === "string" ? window : String(window);
}

function badge(text, tone = "") {
  return `<span class="badge ${tone}">${escapeHtml(text)}</span>`;
}

function emptyState(text) {
  return `<div class="empty-state">${escapeHtml(text)}</div>`;
}

function showToast(message, isError = false) {
  const toast = $("#toast");
  toast.textContent = message;
  toast.classList.toggle("error", isError);
  toast.hidden = false;
  clearTimeout(state.toastTimer);
  state.toastTimer = setTimeout(() => {
    toast.hidden = true;
  }, 2800);
}

function setLoading(isLoading) {
  state.loading = isLoading;
  $("#executeBtn").disabled = isLoading;
  $("#loadingState").hidden = !isLoading;
}

function clearRenderedResult() {
  $("#resultRoot").hidden = true;
  $("#errorBanner").hidden = true;
  [
    "#aggregateTable",
    "#windowStrips",
    "#adjudicationList",
    "#ledgerStats",
    "#errorSources",
    "#errorTable",
    "#componentDetails",
    "#performanceHero",
    "#performanceTable",
    "#blockTable",
    "#costNotes",
    "#referenceHero",
    "#referenceTable",
    "#differenceList",
  ].forEach((selector) => {
    const node = $(selector);
    if (node) node.innerHTML = "";
  });
}

function parseEventList(text) {
  const pieces = text
    .split(/[\s,;，、]+/)
    .map((piece) => piece.trim())
    .filter(Boolean);
  const values = pieces.map((piece) => {
    const value = Number(piece);
    if (!Number.isInteger(value)) {
      throw new Error(`事件索引“${piece}”不是整数。`);
    }
    return value;
  });
  if (!values.length) throw new Error("事件索引清单不能为空。");
  return values;
}

function parseWindowList(text) {
  const trimmed = text.trim();
  if (trimmed.startsWith("[")) {
    const values = JSON.parse(trimmed);
    if (!Array.isArray(values) || !values.length) {
      throw new Error("分析窗标记必须是非空数组。");
    }
    return values.map((value) => {
      if (typeof value === "string" && value.trim()) return value;
      if (Number.isInteger(value)) return value;
      throw new Error("分析窗标记必须是整数或非空字符串。");
    });
  }
  const pieces = trimmed
    .split(/[\s,;，、]+/)
    .map((piece) => piece.trim())
    .filter(Boolean);
  if (!pieces.length) throw new Error("分析窗标记不能为空。");
  return pieces.map((piece) => (/^-?\d+$/.test(piece) ? Number(piece) : piece));
}

function parseEmbedding(text) {
  let values;
  try {
    values = JSON.parse(text);
  } catch (error) {
    throw new Error(`嵌入表不是合法 JSON：${error.message}`);
  }
  if (!Array.isArray(values) || !values.length) {
    throw new Error("嵌入表必须是非空二维数组。");
  }
  let width = null;
  values.forEach((row, rowIndex) => {
    if (!Array.isArray(row) || !row.length) {
      throw new Error(`嵌入表第 ${rowIndex + 1} 行必须是非空数组。`);
    }
    if (width === null) width = row.length;
    if (row.length !== width) {
      throw new Error("嵌入表各行维度必须一致。");
    }
    row.forEach((value) => {
      if (typeof value !== "number" || !Number.isFinite(value)) {
        throw new Error(`嵌入表第 ${rowIndex + 1} 行含非有限数值。`);
      }
    });
  });
  return values;
}

function parseChunkSizes(text, primary) {
  const values = text
    .split(/[\s,;，、]+/)
    .map((piece) => piece.trim())
    .filter(Boolean)
    .map((piece) => Number(piece));
  if (values.some((value) => !Number.isInteger(value) || value <= 0)) {
    throw new Error("比较分块配置只能包含正整数。");
  }
  return Array.from(new Set([...values, primary])).sort((left, right) => left - right);
}

function getEmbeddingRows() {
  if (!state.input) return [];
  const table = state.input.embedding_table;
  if (Array.isArray(table)) return table;
  return table?.values || table?.data || table?.matrix || table?.embedding || [];
}

function updateInputSummary() {
  if (!state.input) {
    $("#summaryEvents").textContent = "—";
    $("#summaryWindows").textContent = "—";
    $("#summaryTable").textContent = "—";
    return;
  }
  const events = state.input.events || [];
  const windows = state.input.windows || [];
  const embedding = getEmbeddingRows();
  $("#summaryEvents").textContent = events.length.toLocaleString();
  $("#summaryWindows").textContent = new Set(windows).size.toLocaleString();
  $("#summaryTable").textContent = `${embedding.length} × ${embedding[0]?.length || 0}`;
}

function applyInputToForm(config) {
  const options = config.options || {};
  $("#chunkSize").value = options.chunk_size ?? Math.min(16, Math.max(1, config.events?.length || 1));
  $("#chunkSizes").value = (options.chunk_sizes || [1, 2, 4, 8, 16, 32]).join(", ");
  $("#roundingSelect").value = options.rounding || "nearest_even";
  $("#toleranceInput").value = options.reference_tolerance ?? 1e-9;
  setPrecision(options.precision || "fp16");
  updateInputSummary();
}

function setPrecision(precision) {
  $$("#precisionControl button").forEach((button) => {
    button.classList.toggle("active", button.dataset.precision === precision);
  });
}

function selectSample(sampleId, executeAfterLoad = true) {
  const sample = state.samples.find((item) => item.id === sampleId);
  if (!sample) return;
  state.sampleId = sample.id;
  state.input = structuredClone(sample.config);
  $("#sampleSelect").value = sample.id;
  $("#sampleDescription").textContent = sample.description || "本地确定性数据样本。";
  applyInputToForm(state.input);
  if (executeAfterLoad) runBatch();
}

function markCustomInput(description) {
  state.sampleId = "__custom__";
  const select = $("#sampleSelect");
  if ($('option[value="__custom__"]', select)) {
    select.value = "__custom__";
  }
  $("#sampleDescription").textContent = description;
  updateInputSummary();
}

function syncOptionsFromForm() {
  if (!state.input) throw new Error("尚未载入输入配置。");
  const primaryChunk = Number($("#chunkSize").value);
  if (!Number.isInteger(primaryChunk) || primaryChunk <= 0) {
    throw new Error("主分块大小必须是正整数。");
  }
  const chunkSizes = parseChunkSizes($("#chunkSizes").value, primaryChunk);
  const precision = $("#precisionControl button.active")?.dataset.precision || "fp16";
  const rounding = $("#roundingSelect").value;
  const tolerance = Number($("#toleranceInput").value);
  if (!Number.isFinite(tolerance) || tolerance < 0) {
    throw new Error("参考比对容差必须大于或等于零。");
  }
  state.input.options = {
    ...(state.input.options || {}),
    chunk_size: primaryChunk,
    chunk_sizes: chunkSizes,
    precision,
    rounding,
    reference_tolerance: tolerance,
  };
  state.input.events = state.input.events || [];
  state.input.windows = state.input.windows || [];
  return state.input;
}

async function runBatch() {
  let config;
  try {
    config = syncOptionsFromForm();
  } catch (error) {
    showError({
      code: "E_FORM_INPUT",
      config_item: "options",
      message: error.message,
      details: {},
    });
    return;
  }

  const requestId = ++state.requestId;
  clearRenderedResult();
  setLoading(true);
  try {
    const response = await fetch("/api/execute", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(config),
    });
    let payload;
    try {
      payload = await response.json();
    } catch {
      throw {
        code: "E_RESPONSE",
        config_item: "server",
        message: "服务返回了无法解析的响应。",
        details: { status: response.status },
      };
    }
    if (!response.ok || !payload.ok) {
      throw payload.error || {
        code: "E_RESPONSE",
        config_item: "server",
        message: "算子执行失败。",
        details: { status: response.status },
      };
    }
    if (requestId !== state.requestId) return;
    state.result = payload.result;
    renderResult(payload.result);
  } catch (error) {
    if (requestId !== state.requestId) return;
    showError(error);
  } finally {
    if (requestId === state.requestId) setLoading(false);
  }
}

function showError(error) {
  state.result = null;
  setLoading(false);
  $("#resultRoot").hidden = true;
  $("#loadingState").hidden = true;
  const banner = $("#errorBanner");
  banner.hidden = false;
  $("#errorTitle").textContent =
    error.code === "E_FORM_INPUT" ? "配置在提交前被拒绝" : "整批输入已被原子拒绝";
  $("#errorMessage").textContent = error.message || "输入未通过业务校验。";
  $("#errorCode").textContent = error.code || "E_UNKNOWN";
  $("#errorItem").textContent = error.config_item || "—";
  $("#errorDetails").textContent = Object.keys(error.details || {}).length
    ? JSON.stringify(error.details, null, 2)
    : "没有附加明细。";
}

function renderResult(result) {
  $("#errorBanner").hidden = true;
  $("#loadingState").hidden = true;
  $("#resultRoot").hidden = false;
  renderHero(result);
  renderAggregate(result);
  renderAdjudications(result);
  renderErrorLedger(result);
  renderPerformance(result);
  renderReference(result);
  setActiveTab("aggregate");
}

function renderHero(result) {
  const { meta, config } = result;
  const sample = state.samples.find((item) => item.id === state.sampleId);
  $("#runSubtitle").textContent = sample
    ? sample.description
    : "本地事件批次 / 自定义输入";
  $("#runBadges").innerHTML = [
    badge(`${meta.event_count} EVENTS`, "amber"),
    badge(`${meta.window_count} WINDOWS`),
    badge(`${meta.embedding_rows} × ${meta.embedding_dimension} TABLE`, "teal"),
    badge(`${config.precision.toUpperCase()} / ${config.rounding.toUpperCase()}`),
    badge(`BLOCK ${config.primary_chunk_size}`),
  ].join("");
  $("#metricEvents").textContent = meta.event_count.toLocaleString();
  $("#metricEventsSub").textContent = `${meta.embedding_rows} 行嵌入表`;
  $("#metricWindows").textContent = meta.window_count.toLocaleString();
  $("#metricWindowsSub").textContent = `窗口 ${meta.windows.map(displayWindow).slice(0, 4).join(" / ")}${meta.windows.length > 4 ? " …" : ""}`;
  $("#metricDuplicates").textContent = meta.duplicate_event_count.toLocaleString();
  $("#metricDuplicatesSub").textContent = `${meta.duplicate_group_count} 个重复索引组`;
  $("#metricError").textContent = formatNumber(result.error_ledger.max_abs_error);
  $("#metricErrorSub").textContent = `${result.config.precision.toUpperCase()} / 参考 FP64`;
  $("#adjudicationCount").textContent = result.adjudication.record_count;
}

function renderAggregate(result) {
  const windows = result.aggregate.windows;
  const dimension = result.meta.embedding_dimension;
  $("#aggregateBadges").innerHTML = [
    badge(result.config.precision.toUpperCase(), "amber"),
    badge(result.config.rounding_label),
    badge("INDEX ↑ / POSITION ↑", "teal"),
  ].join("");

  const dimensionHeaders = Array.from(
    { length: dimension },
    (_, index) => `<th>D${index}</th>`,
  ).join("");
  const rows = windows
    .map((window) => {
      const values = window.embedding_sum
        .map((value) => {
          const zeroClass = Math.abs(Number(value)) < 1e-15 ? " value-zero" : "";
          return `<td class="value-cell${zeroClass}">${escapeHtml(formatNumber(value))}</td>`;
        })
        .join("");
      return `
        <tr>
          <td><span class="window-label">W${escapeHtml(displayWindow(window.window))}</span></td>
          <td class="muted-cell">${window.event_count}</td>
          <td class="muted-cell">${window.unique_index_count}</td>
          ${values}
        </tr>`;
    })
    .join("");
  $("#aggregateTable").innerHTML = `
    <thead>
      <tr>
        <th>分析窗</th><th>EVENTS</th><th>UNIQUE</th>${dimensionHeaders}
      </tr>
    </thead>
    <tbody>${rows}</tbody>`;

  const inputEvents = state.input?.events || [];
  $("#windowStrips").innerHTML = windows
    .map((window) => {
      const indices = window.event_positions.map((position) => inputEvents[position]);
      const counts = indices.reduce((map, index) => {
        map.set(index, (map.get(index) || 0) + 1);
        return map;
      }, new Map());
      const chips = indices
        .map((index, localPosition) => {
          const hue = (Number(index) * 47 + 28) % 360;
          const repeated = counts.get(index) > 1 ? " repeat" : "";
          const position = window.event_positions[localPosition];
          return `<span class="event-chip${repeated}" style="background:hsl(${hue} 45% 61%)" title="事件 #${position + 1} · index ${escapeHtml(index)}">${escapeHtml(index)}</span>`;
        })
        .join("");
      return `
        <div class="window-strip">
          <div class="window-strip-label">
            <span>W${escapeHtml(displayWindow(window.window))}</span>
            <small>${window.event_count} EV · ${window.duplicate_event_count} DUP</small>
          </div>
          <div class="event-chip-row">${chips}</div>
        </div>`;
    })
    .join("");
}

function renderAdjudications(result) {
  const records = result.adjudication.records;
  if (!records.length) {
    $("#adjudicationList").innerHTML = emptyState("本批输入没有重复事件索引，无需合并裁决。");
    return;
  }
  $("#adjudicationList").innerHTML = records
    .map(
      (record) => `
      <details class="adjudication-item">
        <summary>
          <span class="adj-window">W${escapeHtml(displayWindow(record.window))}</span>
          <span class="adj-index">IDX ${escapeHtml(record.index)}</span>
          <span class="adj-occ">${record.occurrences} 次命中</span>
          <span class="adj-order">合并序 <code>[${record.merge_order_event_nos.map((value) => `#${value}`).join(" → ")}]</code></span>
          <span class="adj-sum">${escapeHtml(vectorText(record.group_sum))}</span>
          <span class="adj-chevron">›</span>
        </summary>
        <div class="adjudication-detail">
          <div class="adjudication-rule">
            先按索引值升序分组，组内按原事件位置升序执行 ${escapeHtml(result.config.precision.toUpperCase())}
            Scatter-Add；合并记录包含 ${record.merge_count} 次重复写入。
          </div>
          <table class="step-table">
            <thead>
              <tr>
                <th>次序</th><th>事件位置</th><th>INDEX</th>
                <th>本次贡献</th><th>组累加后</th><th>窗口累加后</th>
              </tr>
            </thead>
            <tbody>
              ${record.steps
                .map(
                  (step) => `
                <tr>
                  <td>${step.sequence}</td>
                  <td>#${step.event_no} <span class="muted-cell">(${step.event_position})</span></td>
                  <td>${escapeHtml(step.index)}</td>
                  <td>${escapeHtml(vectorText(step.contribution))}</td>
                  <td>${escapeHtml(vectorText(step.group_accumulator_after))}</td>
                  <td>${escapeHtml(vectorText(step.window_accumulator_after))}</td>
                </tr>`,
                )
                .join("")}
            </tbody>
          </table>
        </div>
      </details>`,
    )
    .join("");
}

function renderErrorLedger(result) {
  const ledger = result.error_ledger;
  $("#ledgerDescription").textContent =
    `${ledger.precision_label} · ${ledger.rounding_label}；每个 Scatter-Add 结果归整后继续参与累加。`;
  $("#ledgerStats").innerHTML = `
    <div class="ledger-stat"><span>MAX ABS</span><strong>${escapeHtml(formatNumber(ledger.max_abs_error))}</strong></div>
    <div class="ledger-stat"><span>MEAN ABS</span><strong>${escapeHtml(formatNumber(ledger.mean_abs_error))}</strong></div>
    <div class="ledger-stat"><span>MAX REL</span><strong>${escapeHtml(formatNumber(ledger.max_relative_error))}</strong></div>
    <div class="ledger-stat"><span>ROUNDED ADDS</span><strong>${ledger.total_rounded_additions.toLocaleString()}</strong></div>`;

  $("#errorSources").innerHTML = ledger.sources
    .map((source) => {
      const stats =
        source.source === "full_precision_reference"
          ? `<div class="source-meta"><span>magnitude 0</span><span>float64 reference</span></div>`
          : `<div class="source-meta">
              <span>affected ${source.affected_additions}</span>
              <span>max |e| ${escapeHtml(formatNumber(source.max_abs_error))}</span>
              <span>mean |e| ${escapeHtml(formatNumber(source.mean_abs_error))}</span>
            </div>`;
      return `
        <div class="source-item">
          <strong>${escapeHtml(source.source)}</strong>
          <p>${escapeHtml(source.description)}</p>
          ${stats}
        </div>`;
    })
    .join("");

  $("#errorTable").innerHTML = `
    <thead>
      <tr>
        <th>分析窗</th><th>EVENTS</th><th>ROUNDED ADDS</th><th>MAX ABS</th>
        <th>MEAN ABS</th><th>RMSE</th><th>MAX REL</th><th>SIGNED BIAS</th>
      </tr>
    </thead>
    <tbody>
      ${ledger.windows
        .map(
          (window) => `
        <tr>
          <td><span class="window-label">W${escapeHtml(displayWindow(window.window))}</span></td>
          <td class="muted-cell">${window.event_count}</td>
          <td class="muted-cell">${window.rounded_additions}</td>
          <td>${escapeHtml(formatNumber(window.max_abs_error))}</td>
          <td>${escapeHtml(formatNumber(window.mean_abs_error))}</td>
          <td>${escapeHtml(formatNumber(window.rmse))}</td>
          <td>${escapeHtml(formatNumber(window.max_relative_error))}</td>
          <td>${escapeHtml(formatNumber(window.mean_signed_error))}</td>
        </tr>`,
        )
        .join("")}
    </tbody>`;

  $("#componentDetails").innerHTML = ledger.windows
    .map(
      (window) => `
      <details class="component-detail">
        <summary>
          <span>W${escapeHtml(displayWindow(window.window))} · ${window.components.length} 个嵌入维度</span>
          <span>max |e| = ${escapeHtml(formatNumber(window.max_abs_error))}</span>
        </summary>
        <div class="detail-body">
          <table class="data-table">
            <thead>
              <tr><th>维度</th><th>低精度值</th><th>FP64 参考</th><th>绝对偏差</th><th>相对偏差</th></tr>
            </thead>
            <tbody>
              ${window.components
                .map(
                  (component) => `
                <tr>
                  <td>D${component.dimension}</td>
                  <td>${escapeHtml(formatNumber(component.value))}</td>
                  <td>${escapeHtml(formatNumber(component.reference))}</td>
                  <td>${escapeHtml(formatNumber(component.abs_error))}</td>
                  <td>${escapeHtml(formatNumber(component.relative_error))}</td>
                </tr>`,
                )
                .join("")}
            </tbody>
          </table>
        </div>
      </details>`,
    )
    .join("");
}

function renderPerformance(result) {
  const performance = result.performance;
  const primary = performance.primary;
  $("#performanceHero").innerHTML = `
    <div class="perf-lead">
      <span>PRIMARY CHUNK</span>
      <strong>${primary.chunk_size} rows</strong>
      <small>主分块 / ${primary.block_count} blocks</small>
    </div>
    <div class="perf-stat">
      <span>READ</span><strong>${primary.total_read_rows.toLocaleString()}</strong><small>Gather 行</small>
    </div>
    <div class="perf-stat">
      <span>CROSS-BLOCK</span><strong>${primary.cross_block_repeat_rows.toLocaleString()}</strong><small>跨块重复行</small>
    </div>
    <div class="perf-stat">
      <span>PEAK BLOCK</span><strong>${escapeHtml(formatBytes(primary.peak_block_bytes))}</strong><small>瞬时读取量</small>
    </div>
    <div class="perf-stat">
      <span>GATHER TIME</span><strong>${escapeHtml(formatMs(primary.gather_elapsed_ms))}</strong><small>${formatNumber(primary.rows_per_ms, { digits: 3 })} rows/ms</small>
    </div>`;

  const maxThroughput = Math.max(
    ...performance.configurations.map((item) => item.rows_per_ms),
    0.000001,
  );
  $("#performanceTable").className = "data-table performance-table";
  $("#performanceTable").innerHTML = `
    <thead>
      <tr>
        <th>CHUNK</th><th>BLOCKS</th><th>READ ROWS</th><th>UNIQUE FETCH</th>
        <th>CROSS-BLOCK</th><th>INTRA-BLOCK</th><th>PEAK BYTES</th>
        <th>GATHER TIME</th><th>THROUGHPUT</th>
      </tr>
    </thead>
    <tbody>
      ${performance.configurations
        .map(
          (config) => `
        <tr>
          <td><span class="window-label">${config.chunk_size}</span></td>
          <td>${config.block_count}</td>
          <td>${config.total_read_rows}</td>
          <td>${config.total_unique_row_fetches}</td>
          <td>${config.cross_block_repeat_rows}</td>
          <td>${config.intra_block_duplicate_rows}</td>
          <td>${escapeHtml(formatBytes(config.peak_block_bytes))}</td>
          <td>${escapeHtml(formatMs(config.gather_elapsed_ms))}</td>
          <td class="bar-cell">
            <div class="bar-track"><div class="bar-fill" style="width:${Math.max(2, (config.rows_per_ms / maxThroughput) * 100)}%"></div></div>
            <span class="bar-label">${formatNumber(config.rows_per_ms, { digits: 3 })} rows/ms</span>
          </td>
        </tr>`,
        )
        .join("")}
    </tbody>`;

  $("#blockDetailSubtitle").textContent =
    `主分块 ${primary.chunk_size} / 共 ${primary.block_count} 块 / 尾块对齐 ${primary.all_blocks_aligned ? "通过" : "异常"}`;
  $("#blockTable").innerHTML = `
    <thead>
      <tr>
        <th>BLOCK</th><th>EVENT RANGE</th><th>READ</th><th>UNIQUE</th>
        <th>CROSS</th><th>INTRA</th><th>BYTES</th><th>TIME</th><th>ALIGN</th>
      </tr>
    </thead>
    <tbody>
      ${primary.blocks
        .map(
          (block) => `
        <tr>
          <td>B${String(block.block).padStart(2, "0")}</td>
          <td class="muted-cell">[${block.start_event}, ${block.end_event_exclusive})</td>
          <td>${block.read_rows}</td>
          <td>${block.unique_row_fetches}</td>
          <td>${block.cross_block_repeat_rows}</td>
          <td>${block.intra_block_duplicate_rows}</td>
          <td>${escapeHtml(formatBytes(block.read_bytes))}</td>
          <td>${escapeHtml(formatMs(block.elapsed_ms))}</td>
          <td><span class="badge ${block.alignment_ok ? "teal" : "red"}">${block.alignment_ok ? "OK" : "ERR"}</span></td>
        </tr>`,
        )
        .join("")}
    </tbody>`;

  $("#costNotes").innerHTML = performance.cost_notes
    .map(
      (note) => `
      <div class="cost-note">
        <strong>${escapeHtml(note.topic)}</strong>
        <p>${escapeHtml(note.observation)}</p>
        <small>${escapeHtml(note.tradeoff)}</small>
      </div>`,
    )
    .join("");
}

function renderReference(result) {
  const comparison = result.comparison;
  $("#referenceToleranceChip").textContent = `TOL ${comparison.tolerance}`;
  const fullMatched = comparison.all_matched;
  $("#referenceHero").innerHTML = `
    <div>
      <span class="section-kicker">SEQUENTIAL REFERENCE</span>
      <h3>独立全精度参考路径</h3>
      <p>候选值为索引序全精度聚合；参考值为逐事件 Gather + 到达序 float64 Scatter-Add。</p>
    </div>
    <div class="reference-result">
      <div class="result-orb ${fullMatched ? "" : "warning"}">${fullMatched ? "✓" : "!"}</div>
      <div>
        <strong>${fullMatched ? "全精度路径逐窗口一致" : `${comparison.mismatched_windows} 个窗口超出容差`}</strong>
        <p>${comparison.window_count} windows · tol ${escapeHtml(comparison.tolerance)} · configured mismatches ${comparison.configured_mismatched_windows}</p>
      </div>
    </div>`;

  $("#referenceTable").innerHTML = `
    <thead>
      <tr>
        <th>分析窗</th><th>EVENTS</th><th>MAX DIFF / FULL</th><th>MAX DIFF / CONFIGURED</th>
        <th>FULL MATCH</th><th>CONFIGURED MATCH</th>
      </tr>
    </thead>
    <tbody>
      ${comparison.windows
        .map(
          (window) => `
        <tr>
          <td><span class="window-label">W${escapeHtml(displayWindow(window.window))}</span></td>
          <td class="muted-cell">${window.event_count}</td>
          <td>${escapeHtml(formatNumber(window.max_abs_diff))}</td>
          <td>${escapeHtml(formatNumber(window.configured_max_abs_diff))}</td>
          <td><span class="badge ${window.matched ? "teal" : "red"}">${window.matched ? "PASS" : "DIFF"}</span></td>
          <td><span class="badge ${window.configured_matched ? "teal" : "amber"}">${window.configured_matched ? "PASS" : "ROUNDED"}</span></td>
        </tr>`,
        )
        .join("")}
    </tbody>`;

  const mismatched = comparison.windows.filter((window) => !window.matched);
  if (!mismatched.length) {
    $("#differenceList").innerHTML = emptyState(
      "所有分析窗均在容差内；没有需要定位的参考差异。低精度档位偏差请查看「误差账目」。",
    );
    return;
  }
  $("#differenceList").innerHTML = mismatched
    .map(
      (window) => `
      <details class="difference-item" open>
        <summary>
          <span>W${escapeHtml(displayWindow(window.window))} / ${window.differences.length} 个维度越界</span>
          <span>max |e| ${escapeHtml(formatNumber(window.max_abs_diff))}</span>
        </summary>
        <div class="difference-body">
          ${window.differences
            .map(
              (difference) => `
            <div class="difference-component">
              <strong>D${difference.dimension} · |e| ${escapeHtml(formatNumber(difference.abs_diff))}</strong>
              <p>candidate ${escapeHtml(formatNumber(difference.candidate))} / reference ${escapeHtml(formatNumber(difference.reference))}</p>
              <div class="event-locator-row">
                ${difference.window_events
                  .map(
                    (event) =>
                      `<span class="event-locator">#${event.event_no} → idx ${escapeHtml(event.index)} · ${escapeHtml(formatNumber(event.contribution_to_dimension))}</span>`,
                  )
                  .join("")}
              </div>
            </div>`,
            )
            .join("")}
        </div>
      </details>`,
    )
    .join("");
}

function setActiveTab(tabName) {
  state.activeTab = tabName;
  $$("#tabBar [data-tab]").forEach((button) => {
    const active = button.dataset.tab === tabName;
    button.classList.toggle("active", active);
    button.setAttribute("aria-selected", String(active));
  });
  $$(".tab-panel").forEach((panel) => {
    panel.hidden = panel.id !== `panel-${tabName}`;
  });
}

function openEditor() {
  if (!state.input) return;
  $("#eventsEditor").value = (state.input.events || []).join(", ");
  $("#windowsEditor").value =
    (state.input.windows || []).some((value) => typeof value === "string")
      ? JSON.stringify(state.input.windows, null, 2)
      : (state.input.windows || []).join(", ");
  $("#embeddingEditor").value = JSON.stringify(getEmbeddingRows(), null, 2);
  setEditorTab("events");
  updateEditorCounts();
  $("#editorError").hidden = true;
  $("#editorOverlay").hidden = false;
  $("#eventsEditor").focus();
}

function closeEditor() {
  $("#editorOverlay").hidden = true;
}

function setEditorTab(tabName) {
  state.editorTab = tabName;
  $$("#editorTabs [data-editor-tab]").forEach((button) => {
    button.classList.toggle("active", button.dataset.editorTab === tabName);
  });
  $$(".editor-field").forEach((field) => {
    field.hidden = field.id !== `editor-field-${tabName}`;
  });
  if (tabName === "embedding") {
    updateEditorCounts();
  }
}

function updateEditorCounts() {
  try {
    $("#eventsEditorCount").textContent = `${parseEventList($("#eventsEditor").value).length} entries`;
  } catch {
    $("#eventsEditorCount").textContent = "invalid";
  }
  try {
    $("#windowsEditorCount").textContent = `${parseWindowList($("#windowsEditor").value).length} entries`;
  } catch {
    $("#windowsEditorCount").textContent = "invalid";
  }
  try {
    const embedding = parseEmbedding($("#embeddingEditor").value);
    $("#embeddingEditorCount").textContent = `${embedding.length} × ${embedding[0].length}`;
  } catch {
    $("#embeddingEditorCount").textContent = "invalid JSON";
  }
}

function applyEditor() {
  try {
    const events = parseEventList($("#eventsEditor").value);
    const windows = parseWindowList($("#windowsEditor").value);
    const values = parseEmbedding($("#embeddingEditor").value);
    if (events.length !== windows.length) {
      throw new Error(`事件索引 ${events.length} 条，分析窗标记 ${windows.length} 条；长度必须一致。`);
    }
    const currentTable = state.input.embedding_table;
    const embeddingTable = Array.isArray(currentTable)
      ? values
      : {
          ...(currentTable || {}),
          description: currentTable?.description || "自定义本地嵌入表",
          row_labels: currentTable?.row_labels || [],
          values,
        };
    state.input = {
      ...(state.input || {}),
      name: "自定义事件批",
      description: "通过原始输入编辑器提交的本地批次。",
      events,
      windows,
      embedding_table: embeddingTable,
    };
    markCustomInput(`原始编辑器 / ${events.length} events / ${values.length} × ${values[0].length} table`);
    $("#editorError").hidden = true;
    closeEditor();
    runBatch();
  } catch (error) {
    const node = $("#editorError");
    node.textContent = error.message;
    node.hidden = false;
  }
}

async function importConfigFile(file) {
  try {
    const text = await file.text();
    let config;
    try {
      config = JSON.parse(text);
    } catch (error) {
      throw new Error(`JSON 解析失败：${error.message}`);
    }
    if (!config || !Array.isArray(config.events) || !Array.isArray(config.windows) || !config.embedding_table) {
      throw new Error("配置缺少 events、windows 或 embedding_table。");
    }
    state.input = config;
    applyInputToForm(config);
    markCustomInput(`本地导入 / ${file.name}`);
    showToast(`已载入 ${file.name}`);
  } catch (error) {
    showToast(error.message, true);
  } finally {
    $("#configFileInput").value = "";
  }
}

async function copyResult() {
  if (!state.result) return;
  const text = JSON.stringify({ ok: true, result: state.result }, null, 2);
  try {
    await navigator.clipboard.writeText(text);
    showToast("结果 JSON 已复制到剪贴板。");
  } catch {
    const area = document.createElement("textarea");
    area.value = text;
    document.body.appendChild(area);
    area.select();
    document.execCommand("copy");
    area.remove();
    showToast("结果 JSON 已复制到剪贴板。");
  }
}

function downloadResult() {
  if (!state.result) return;
  const blob = new Blob([JSON.stringify({ ok: true, result: state.result }, null, 2)], {
    type: "application/json;charset=utf-8",
  });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  const stamp = new Date().toISOString().replaceAll(":", "-").replaceAll(".", "-");
  anchor.href = url;
  anchor.download = `event-ops-result-${stamp}.json`;
  anchor.click();
  URL.revokeObjectURL(url);
  showToast("结果 JSON 已下载。");
}

async function loadBootstrap() {
  try {
    const response = await fetch("/api/bootstrap");
    const payload = await response.json();
    if (!response.ok || !payload.ok) throw new Error("bootstrap failed");
    state.bootstrap = payload;
    state.samples = payload.samples || [];
    if (!state.samples.length) throw new Error("没有可用的本地样本。");

    const sampleSelect = $("#sampleSelect");
    sampleSelect.innerHTML = state.samples
      .map(
        (sample) =>
          `<option value="${escapeHtml(sample.id)}">${escapeHtml(sample.name)}</option>`,
      )
      .join("");

    const customOption = document.createElement("option");
    customOption.value = "__custom__";
    customOption.textContent = "自定义 / 已导入配置";
    sampleSelect.appendChild(customOption);

    $("#precisionControl").innerHTML = payload.precision_options
      .map(
        (option) => `
        <button type="button" data-precision="${escapeHtml(option.id)}" title="${escapeHtml(option.description)}">
          ${escapeHtml(option.label)}
        </button>`,
      )
      .join("");
    $("#roundingSelect").innerHTML = payload.rounding_options
      .map(
        (option) =>
          `<option value="${escapeHtml(option.id)}">${escapeHtml(option.label)}</option>`,
      )
      .join("");

    const defaultSample = payload.default_sample || state.samples[0].id;
    selectSample(defaultSample, true);
  } catch (error) {
    showError({
      code: "E_BOOTSTRAP",
      config_item: "config/*.json",
      message: "本地样本或界面配置加载失败，请确认服务从项目根目录启动。",
      details: { error: error.message },
    });
  }
}

function bindEvents() {
  $("#sampleSelect").addEventListener("change", (event) => {
    if (event.target.value === "__custom__") return;
    selectSample(event.target.value, true);
  });
  $("#precisionControl").addEventListener("click", (event) => {
    const button = event.target.closest("button[data-precision]");
    if (button) setPrecision(button.dataset.precision);
  });
  $("#executeBtn").addEventListener("click", runBatch);
  $("#editInputBtn").addEventListener("click", openEditor);
  $("#importConfigBtn").addEventListener("click", () => $("#configFileInput").click());
  $("#configFileInput").addEventListener("change", (event) => {
    const file = event.target.files?.[0];
    if (file) importConfigFile(file);
  });
  $("#tabBar").addEventListener("click", (event) => {
    const button = event.target.closest("button[data-tab]");
    if (button) setActiveTab(button.dataset.tab);
  });
  $("#copyResultBtn").addEventListener("click", copyResult);
  $("#downloadResultBtn").addEventListener("click", downloadResult);
  $("#closeEditorBtn").addEventListener("click", closeEditor);
  $("#cancelEditorBtn").addEventListener("click", closeEditor);
  $("#applyEditorBtn").addEventListener("click", applyEditor);
  $("#editorTabs").addEventListener("click", (event) => {
    const button = event.target.closest("button[data-editor-tab]");
    if (button) setEditorTab(button.dataset.editorTab);
  });
  ["#eventsEditor", "#windowsEditor", "#embeddingEditor"].forEach((selector) => {
    $(selector).addEventListener("input", updateEditorCounts);
  });
  $("#editorOverlay").addEventListener("click", (event) => {
    if (event.target === $("#editorOverlay")) closeEditor();
  });
  document.addEventListener("keydown", (event) => {
    if ((event.metaKey || event.ctrlKey) && event.key === "Enter") {
      event.preventDefault();
      if (!$("#editorOverlay").hidden) applyEditor();
      else runBatch();
    }
    if (event.key === "Escape" && !$("#editorOverlay").hidden) closeEditor();
  });
  $("#chunkSize").addEventListener("input", updateInputSummary);
}

function startClock() {
  const update = () => {
    $("#runtimeClock").textContent = new Intl.DateTimeFormat("en-GB", {
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
      hour12: false,
    }).format(new Date());
  };
  update();
  setInterval(update, 1000);
}

document.addEventListener("DOMContentLoaded", () => {
  bindEvents();
  startClock();
  loadBootstrap();
});
