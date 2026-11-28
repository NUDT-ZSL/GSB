const app = {
  result: null,
  source: "",
  lastIncremental: null,
  tab: "demands",
  selectedDemand: null,
  search: null,
};

const $ = (selector) => document.querySelector(selector);
const main = $("#mainPane");
const toast = $("#toast");

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (key === "class") node.className = value;
    else if (key === "dataset") Object.assign(node.dataset, value);
    else if (key.startsWith("on") && typeof value === "function") {
      node.addEventListener(key.slice(2).toLowerCase(), value);
    } else if (value !== false && value !== null && value !== undefined) {
      node.setAttribute(key, value === true ? "" : String(value));
    }
  }
  for (const child of children.flat(Infinity)) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

function clear(node) {
  node.replaceChildren();
}

function chip(text, tone = "") {
  return el("span", { class: `chip ${tone}` }, text);
}

function fmt(value) {
  if (value === null || value === undefined) return "—";
  if (typeof value === "number") {
    return Number.isInteger(value) ? String(value) : String(Math.round(value * 1000) / 1000);
  }
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

function jsonPretty(value) {
  return JSON.stringify(value, null, 2);
}

function showToast(message, tone = "") {
  toast.textContent = message;
  toast.className = `toast ${tone}`;
  clearTimeout(showToast.timer);
  showToast.timer = setTimeout(() => toast.classList.add("hidden"), 4500);
}

function showError(payload) {
  const issues = payload?.issues || [{ code: "error", path: "$", message: String(payload) }];
  showToast(issues.map((item) => `${item.path}: ${item.message}`).join("\n"), "bad");
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  const data = await response.json();
  if (!response.ok || data.ok === false) {
    const error = new Error("request failed");
    error.payload = data;
    throw error;
  }
  return data;
}

function setState(data) {
  app.result = data.result || data;
  app.source = data.source || app.source;
  app.lastIncremental = data.last_incremental ?? app.lastIncremental;
  if (!app.selectedDemand || !app.result.demand_results.some(
    (item) => item.demand.id === app.selectedDemand
  )) {
    app.selectedDemand = app.result.demand_results[0]?.demand.id || null;
  }
  $("#sourceBadge").textContent = app.source || app.result.summary.project_id;
}

function renderSummary() {
  const summary = app.result.summary;
  const entries = [
    ["需求", summary.demands],
    ["可行", summary.feasible_demands],
    ["组合", summary.combinations],
    ["素材", summary.materials],
    ["配方", summary.recipes],
    ["缺失", summary.missing_demands],
  ];
  const grid = $("#summaryGrid");
  clear(grid);
  entries.forEach(([label, value]) => {
    grid.append(el("div", { class: "metric" },
      el("div", { class: "value" }, fmt(value)),
      el("div", { class: "label" }, label),
    ));
  });
}

function renderDemandList() {
  const list = $("#demandList");
  clear(list);
  for (const item of app.result.demand_results) {
    const active = item.demand.id === app.selectedDemand;
    list.append(el("button", {
      class: `demand-item ${active ? "active" : ""}`,
      onclick: () => {
        app.selectedDemand = item.demand.id;
        app.tab = "demands";
        renderAll();
      },
    },
      el("div", { class: "top" },
        el("span", { class: "name" }, item.demand.name),
        el("span", { class: "small muted" }, item.demand.id),
      ),
      el("div", { class: "meta" },
        el("span", { class: `status-dot ${item.feasible ? "ok" : ""}` }),
        item.feasible
          ? `${item.combination_count} 条可行组合`
          : "无可行组合",
      ),
    ));
  }
}

function pageHead(kicker, title, description, actions = []) {
  return el("div", { class: "page-head" },
    el("div", {},
      el("div", { class: "kicker" }, kicker),
      el("h2", {}, title),
      description ? el("p", {}, description) : null,
    ),
    el("div", { class: "chips" }, actions),
  );
}

function constraintsCell(checks) {
  if (!checks || checks.length === 0) return el("span", { class: "muted" }, "无附加约束");
  return el("div", { class: "chips" }, checks.map((check) => chip(
    `${check.attribute} ${check.operator}=${fmt(check.expected)} · ${fmt(check.actual)}`,
    check.passed ? "good" : "bad",
  )));
}

function stepTable(steps) {
  if (!steps || steps.length === 0) return el("div", { class: "muted small" }, "无步骤");
  const table = el("table", {},
    el("thead", {}, el("tr", {},
      ["序", "配方/步骤", "加工类型", "执行", "参数", "属性账目", "输入约束"].map((name) => el("th", {}, name)),
    )),
    el("tbody", {}, steps.map((step) => el("tr", {},
      el("td", { class: "mono" }, fmt(step.sequence)),
      el("td", {}, el("div", { class: "mono" }, `${step.recipe_id} / ${step.step_id}`), el("div", { class: "muted small" }, step.name)),
      el("td", { class: "mono" }, step.process),
      el("td", {}, `×${step.execution_count}`),
      el("td", { class: "params" }, jsonPretty(step.params || {})),
      el("td", {},
        el("div", {},
          el("span", { class: "muted" }, "before "),
          el("span", { class: "mono" }, JSON.stringify(step.attributes_before || {})),
        ),
        el("div", { class: "step-arrow" }, "↓"),
        el("div", {},
          el("span", { class: "muted" }, "after "),
          el("span", { class: "mono" }, JSON.stringify(step.attributes_after || {})),
        ),
      ),
      el("td", {}, constraintsCell(step.constraints)),
    ))),
  );
  return el("div", { class: "table-wrap" }, table);
}

function materialTable(selections) {
  if (!selections || selections.length === 0) return el("div", { class: "muted small" }, "无素材");
  return el("div", { class: "table-wrap" }, el("table", {},
    el("thead", {}, el("tr", {},
      ["配方", "槽位", "素材", "类型", "场次", "每次/总用量", "属性"].map((name) => el("th", {}, name)),
    )),
    el("tbody", {}, selections.map((item) => el("tr", {},
      el("td", { class: "mono" }, item.recipe_id),
      el("td", { class: "mono" }, item.slot),
      el("td", { class: "mono" }, item.material_id),
      el("td", {}, item.material_type),
      el("td", {}, item.scene),
      el("td", {}, `${item.units_per_run} / ${item.total_units}`),
      el("td", { class: "mono small" }, JSON.stringify(item.attributes)),
    ))),
  ));
}

function basisDetails(combo) {
  const basis = combo.execution_basis;
  const sections = [
    ["素材约束", basis.material_checks],
    ["步骤约束", basis.step_checks],
    ["需求量", [basis.quantity_check]],
    ["库存", basis.stock_checks],
  ];
  return el("details", { class: "raw" },
    el("summary", {}, `执行依据 · 素材 ${basis.material_checks.length} · 步骤约束 ${basis.step_checks.length} · 已满足`),
    ...sections.map(([title, rows]) => el("div", {},
      el("h4", {}, title),
      rows.length
        ? el("div", { class: "table-wrap" }, el("table", {},
            el("thead", {}, el("tr", {}, Object.keys(rows[0]).map((key) => el("th", {}, key)))),
            el("tbody", {}, rows.map((row) => el("tr", {}, Object.entries(row).map(([key, value]) =>
              el("td", {
                class: key === "passed" ? (value ? "constraint-pass" : "constraint-fail") : "",
              }, key === "passed" ? (value ? "PASS" : "FAIL") : fmt(value)),
            )))),
          ))
        : el("div", { class: "muted small" }, "无"),
    )),
    el("h4", {}, "过程覆盖"),
    el("div", { class: "chips" },
      ...(basis.executed_processes || []).map((process) => chip(process, "good")),
      ...(basis.missing_processes || []).map((process) => chip(`缺 ${process}`, "bad")),
    ),
  );
}

function combinationCard(combo) {
  const recipePlans = combo.recipe_plans || [];
  return el("details", { class: "combination" },
    el("summary", {},
      el("div", {},
        el("div", { class: "combo-title" }, `${combo.combination_id} · ${combo.recipe_id}`),
        el("div", { class: "combo-meta" },
          chip(`产物 ${combo.output_quantity}`, "good"),
          chip(`素材用量 ${combo.material_use_units}`),
          chip(`复用单位 ${combo.material_reuse_units}`),
          chip(`步骤 ${combo.step_count}`),
          ...(combo.processes || []).map((process) => chip(process)),
        ),
      ),
      el("div", { class: "mono small muted" }, `sort ${JSON.stringify(combo.sort_key)}`),
    ),
    el("div", { class: "combination-body" },
      el("div", { class: "split" },
        el("div", {},
          el("h4", {}, "选用素材"),
          materialTable(combo.material_selections),
        ),
        el("div", {},
          el("h4", {}, "产物属性"),
          el("div", { class: "chips" }, Object.entries(combo.output_attributes || {}).map(
            ([key, value]) => chip(`${key}=${fmt(value)}`)
          )),
          el("h4", {}, "前置配方路径"),
          el("div", { class: "chips" }, ...recipePlans.map((plan) => chip(
            `${plan.recipe_id} ×${plan.runs} / ${plan.output_quantity}`,
            plan.role === "root" ? "good" : "",
          ))),
        ),
      ),
      el("h4", {}, "逐步骤合成账目"),
      stepTable(combo.steps),
      el("h4", {}, "执行依据"),
      basisDetails(combo),
      el("details", { class: "raw" },
        el("summary", {}, "查看完整组合 JSON"),
        el("pre", {}, jsonPretty(combo)),
      ),
    ),
  );
}

function renderMissingBlock(item) {
  const missing = item.missing_attribution;
  if (!missing) return null;
  const kindNames = {
    missing_material: "缺少素材",
    missing_step: "缺少加工步骤",
    attribute_gap: "属性未达标",
  };
  return el("div", { class: "cards" },
    el("div", { class: "notice bad" }, missing.note),
    el("div", { class: "card" },
      el("h3", {}, "缺失归因项"),
      el("div", { class: "cards" }, missing.items.map((reason) => el("div", { class: "notice warn" },
        el("div", { class: "chips" },
          chip(kindNames[reason.kind] || reason.kind, "bad"),
          reason.recipe_id ? chip(`配方 ${reason.recipe_id}`) : null,
          reason.slot ? chip(`槽位 ${reason.slot}`) : null,
          reason.processes ? chip(`步骤 ${(reason.processes || []).join(", ")}`, "warn") : null,
          reason.attribute ? chip(`属性 ${reason.attribute}`) : null,
        ),
        el("div", { class: "small" }, reason.message),
        reason.deficit !== undefined && reason.deficit !== null
          ? el("div", { class: "small muted" }, `差距 ${fmt(reason.deficit)} · 最接近实际值 ${fmt(reason.best_actual)}`)
          : null,
      ))),
    ),
    el("div", { class: "card" },
      el("h3", {}, "最接近候选组合"),
      missing.closest_candidates.length
        ? el("div", { class: "cards" }, missing.closest_candidates.map((candidate) => el("div", { class: "notice" },
            el("div", { class: "chips" },
              chip(candidate.candidate_id),
              chip(candidate.recipe_id),
              chip(`素材用量 ${candidate.material_use_units}`),
              chip(`步骤 ${candidate.step_count}`),
              ...(candidate.missing_processes || []).map((process) => chip(`缺步骤 ${process}`, "bad")),
              ...(candidate.failed_material_constraints || []).map((check) =>
                chip(`素材约束失败 ${check.attribute}`, "bad")
              ),
            ),
            el("h4", {}, "候选素材"),
            materialTable(candidate.material_selections),
            el("h4", {}, "属性差距"),
            candidate.deficits.length
              ? el("div", { class: "chips" }, ...candidate.deficits.map((deficit) =>
                  chip(
                    `${deficit.attribute}: ${fmt(deficit.actual)} / ${fmt(deficit.requirements)} (差 ${fmt(deficit.deficit)})`,
                    "bad",
                  )
                ))
              : el("div", { class: "muted small" }, "属性已满足，缺口来自其他约束"),
            el("h4", {}, "候选步骤"),
            stepTable(candidate.steps),
          )))
        : el("div", { class: "muted" }, "没有可枚举的接近候选。"),
    ),
  );
}

function renderDemandView() {
  const item = app.result.demand_results.find(
    (candidate) => candidate.demand.id === app.selectedDemand
  );
  if (!item) {
    main.append(el("div", { class: "empty-state" }, "没有需求。"));
    return;
  }
  const demand = item.demand;
  const constraints = Object.entries(demand.attributes || {}).map(
    ([key, spec]) => chip(`${key} ${JSON.stringify(spec)}`)
  );
  main.append(
    pageHead(
      `${demand.id} · ${demand.asset_type}`,
      demand.name,
      `数量 ${demand.quantity} · ${item.feasible ? `${item.combination_count} 条可行组合，按素材用量、步骤数、配方号稳定排序` : "当前无可行组合"}`,
      [
        ...constraints,
        ...(demand.required_processes || []).map((process) => chip(`步骤 ${process}`, "warn")),
      ],
    ),
  );
  if (!item.feasible) {
    main.append(renderMissingBlock(item));
    return;
  }
  main.append(el("div", { class: "cards" },
    el("div", { class: "notice good" },
      `组合输出与统计同源：本需求 ${item.combination_count} 条可行组合，素材引用 ${item.combinations.reduce((sum, combo) => sum + combo.material_use_units, 0)} 个单位。`,
    ),
    el("div", { class: "card" },
      el("h3", {}, "可行组合与合成账目"),
      ...item.combinations.map(combinationCard),
    ),
  ));
}

function renderMissingView() {
  const missing = app.result.demand_results.filter((item) => !item.feasible);
  main.append(pageHead(
    "ATTRIBUTION",
    "缺失归因",
    "只对无可行组合的需求生成；可达但未被选用的组合不会被当成缺失。",
    [chip(`${missing.length} 条缺失需求`, missing.length ? "bad" : "good")],
  ));
  if (!missing.length) {
    main.append(el("div", { class: "notice good" }, "所有需求都有至少一条可行组合。"));
    return;
  }
  for (const item of missing) {
    main.append(el("section", { class: "card", style: "margin-bottom:14px" },
      el("h3", {}, `${item.demand.id} · ${item.demand.name}`),
      renderMissingBlock(item),
    ));
  }
}

function renderDiscoveryView() {
  const discovery = app.result.discovery;
  main.append(pageHead(
    "DISCOVERY ORDER",
    "首次发现与重复发现",
    "按需求顺序与稳定组合顺序记录首次路径；后续触达关联到首次发现记录。",
    [
      chip(`首次 ${discovery.distribution.first}`, "good"),
      chip(`重复 ${discovery.distribution.duplicate}`),
      chip(`不可达 ${discovery.distribution.unreachable_recipes}`, "warn"),
    ],
  ));
  main.append(el("div", { class: "card" },
    el("h3", {}, "首次发现表"),
    el("div", { class: "table-wrap" }, el("table", {},
      el("thead", {}, el("tr", {},
        ["顺序", "配方", "触发需求", "组合", "路径素材", "前置配方", "重复数"].map((name) => el("th", {}, name)),
      )),
      el("tbody", {}, discovery.first_discoveries.map((row) => el("tr", {},
        el("td", {}, row.discovery_index),
        el("td", { class: "mono" }, row.recipe_id),
        el("td", { class: "mono" }, row.demand_id),
        el("td", { class: "mono" }, row.combination_id),
        el("td", { class: "mono" }, row.path.material_ids.join(", ") || "—"),
        el("td", { class: "mono" }, row.path.prerequisite_recipe_ids.join(", ") || "—"),
        el("td", {}, row.duplicate_count),
      ))),
    )),
  ));
  main.append(el("div", { class: "split", style: "margin-top:12px" },
    el("div", { class: "card" },
      el("h3", {}, "不可达配方"),
      discovery.unreachable_recipes.length
        ? el("div", { class: "cards" }, discovery.unreachable_recipes.map((row) => el("div", { class: "notice warn" },
            el("div", { class: "chips" }, chip(row.recipe_id, "warn"), chip(row.output_asset_type)),
            el("div", { class: "small" }, row.reason),
          )))
        : el("div", { class: "muted" }, "无"),
    ),
    el("div", { class: "card" },
      el("h3", {}, "发现事件分布"),
      el("div", { class: "summary-grid" },
        ...[
          ["首次", discovery.distribution.first],
          ["重复", discovery.distribution.duplicate],
          ["事件总数", discovery.distribution.total],
          ["可达配方", discovery.distribution.reachable_recipes],
        ].map(([label, value]) => el("div", { class: "metric" },
          el("div", { class: "value" }, fmt(value)),
          el("div", { class: "label" }, label),
        )),
      ),
    ),
  ));
  main.append(el("div", { class: "card", style: "margin-top:12px" },
    el("h3", {}, "重复发现关联"),
    el("div", { class: "table-wrap" }, el("table", {},
      el("thead", {}, el("tr", {},
        ["事件", "状态", "配方", "需求", "组合", "首次记录"].map((name) => el("th", {}, name)),
      )),
      el("tbody", {}, discovery.events.filter((event) => event.status === "duplicate").map((event) => el("tr", {},
        el("td", { class: "mono" }, event.event_id),
        el("td", {}, chip("重复", "warn")),
        el("td", { class: "mono" }, event.recipe_id),
        el("td", { class: "mono" }, event.demand_id),
        el("td", { class: "mono" }, event.combination_id),
        el("td", { class: "mono" }, event.first_discovery_id),
      ))),
    )),
  ));
}

function renderSearchResults() {
  const box = $("#searchResults");
  if (!box) return;
  clear(box);
  if (!app.search) return;
  const { materials, recipes } = app.search;
  box.append(
    el("h4", {}, `素材结果 ${materials.length}`),
    el("div", { class: "table-wrap" }, el("table", {},
      el("thead", {}, el("tr", {},
        ["素材", "类型", "场次", "属性", "引用单位", "组合数", "相关配方"].map((name) => el("th", {}, name)),
      )),
      el("tbody", {}, materials.map((row) => el("tr", {},
        el("td", { class: "mono" }, row.material_id),
        el("td", {}, row.material_type),
        el("td", {}, row.scene),
        el("td", { class: "mono small" }, JSON.stringify(row.attributes)),
        el("td", {}, row.reference_count),
        el("td", {}, row.combination_references),
        el("td", { class: "mono" }, row.recipes.join(", ") || "未使用"),
      ))),
    )),
    el("h4", {}, `配方结果 ${recipes.length}`),
    el("div", { class: "table-wrap" }, el("table", {},
      el("thead", {}, el("tr", {},
        ["配方", "名称", "产物", "组合引用", "执行次数", "重复发现"].map((name) => el("th", {}, name)),
      )),
      el("tbody", {}, recipes.map((row) => el("tr", {},
        el("td", { class: "mono" }, row.recipe_id),
        el("td", {}, row.recipe_name),
        el("td", {}, row.output_asset_type),
        el("td", {}, row.combination_references),
        el("td", {}, row.executions),
        el("td", {}, row.duplicate_discoveries),
      ))),
    )),
  );
}

function renderStatsView() {
  const stats = app.result.stats;
  main.append(pageHead(
    "REUSE LEDGER",
    "复用统计与资产检索",
    "统计只来自可行组合与发现记录，与逐需求搜索输出保持同一口径。",
    [
      chip(`素材引用单位 ${stats.materials.total_reference_units}`, "good"),
      chip(`已用素材 ${stats.materials.used_materials}`),
      chip(`已用配方 ${stats.recipes.used_recipes}`),
    ],
  ));
  main.append(
    el("div", { class: "card" },
      el("h3", {}, "按类型或属性检索可复用资产"),
      el("div", { class: "form-row" },
        el("input", { id: "searchType", placeholder: "素材类型，如 video / audio" }),
        el("input", { id: "searchAttr", placeholder: "属性下限，如 quality:70,stability:0.8" }),
        el("input", { id: "searchQuery", placeholder: "文本检索，如 S01 或 R01" }),
        el("button", { class: "button", onclick: runAssetSearch }, "检索"),
      ),
      el("div", { id: "searchResults" }),
    ),
    el("div", { class: "split", style: "margin-top:12px" },
      el("div", { class: "card" },
        el("h3", {}, "素材复用"),
        el("div", { class: "table-wrap" }, el("table", {},
          el("thead", {}, el("tr", {},
            ["素材", "类型", "引用单位", "组合数", "相关配方"].map((name) => el("th", {}, name)),
          )),
          el("tbody", {}, stats.materials.rows.map((row) => el("tr", {},
            el("td", { class: "mono" }, row.material_id),
            el("td", {}, row.material_type),
            el("td", {}, row.reference_count),
            el("td", {}, row.combination_references),
            el("td", { class: "mono" }, row.recipes.join(", ") || "未使用"),
          ))),
        )),
      ),
      el("div", { class: "card" },
        el("h3", {}, "配方复用"),
        el("div", { class: "table-wrap" }, el("table", {},
          el("thead", {}, el("tr", {},
            ["配方", "产物", "组合引用", "执行次数", "步骤执行", "重复发现"].map((name) => el("th", {}, name)),
          )),
          el("tbody", {}, stats.recipes.rows.map((row) => el("tr", {},
            el("td", { class: "mono" }, row.recipe_id),
            el("td", {}, row.output_asset_type),
            el("td", {}, row.combination_references),
            el("td", {}, row.executions),
            el("td", {}, row.step_executions),
            el("td", {}, row.duplicate_discoveries),
          ))),
        )),
      ),
    ),
  );
  renderSearchResults();
}

function renderGraphView() {
  const graph = app.result.graph;
  main.append(pageHead(
    "COMPOSITION GRAPH",
    "带约束的合成图",
    "素材、配方、中间产物与需求目标均为显式节点；步骤参数与属性约束保留在边上。",
    [
      ...Object.entries(graph.node_counts).map(([key, value]) => chip(`${key} ${value}`)),
      ...Object.entries(graph.edge_counts).map(([key, value]) => chip(`${key} ${value}`, "good")),
    ],
  ));
  main.append(el("div", { class: "card" },
    el("h3", {}, "约束清单"),
    el("div", { class: "table-wrap" }, el("table", {},
      el("thead", {}, el("tr", {},
        ["边", "从", "到", "类型", "约束"].map((name) => el("th", {}, name)),
      )),
      el("tbody", {}, graph.constraint_manifest.map((row) => el("tr", {},
        el("td", { class: "mono small" }, row.edge_id),
        el("td", { class: "mono small" }, row.from),
        el("td", { class: "mono small" }, row.to),
        el("td", {}, row.type),
        el("td", {}, el("div", { class: "chips" }, ...row.constraints.map((constraint) =>
          chip(`${constraint.attribute} ${constraint.operator}=${fmt(constraint.value)}`)
        ))),
      ))),
    )),
  ));
  main.append(el("details", { class: "raw", style: "margin-top:12px" },
    el("summary", {}, "查看完整节点与边 JSON"),
    el("pre", {}, jsonPretty(graph)),
  ));
}

function renderEventReport(report) {
  const box = $("#eventReport");
  if (!box) return;
  clear(box);
  box.append(
    el("div", { class: `notice ${report.consistency.consistent ? "good" : "bad"}` },
      report.consistency.consistent
        ? "增量重发现与同一工程全量重算逐需求一致。"
        : "一致性检查失败：增量结果与全量重算存在差异。",
    ),
    el("div", { class: "chips", style: "margin-bottom:10px" },
      chip(`重算需求 ${report.affected.recomputed_demands.length}`, "warn"),
      chip(`复用需求 ${report.affected.reused_demands.length}`, "good"),
      chip(`受影响配方 ${report.affected.dependency_closure_recipes.length}`),
      chip(`直接素材 ${report.affected.direct_materials.length}`),
    ),
    el("h4", {}, "受影响依赖闭包"),
    el("div", { class: "chips" },
      ...report.affected.dependency_closure_recipes.map((id) => chip(id, "warn")),
      ...report.affected.recomputed_demands.map((id) => chip(`需求 ${id}`, "bad")),
      ...report.affected.reused_demands.map((id) => chip(`复用 ${id}`, "good")),
    ),
    el("h4", {}, "逐需求全量比对"),
    el("div", { class: "table-wrap" }, el("table", {},
      el("thead", {}, el("tr", {},
        ["需求", "一致", "增量组合", "全量组合", "差异"].map((name) => el("th", {}, name)),
      )),
      el("tbody", {}, report.consistency.per_demand.map((row) => el("tr", {},
        el("td", { class: "mono" }, row.demand_id),
        el("td", { class: row.consistent ? "constraint-pass" : "constraint-fail" }, row.consistent ? "PASS" : "FAIL"),
        el("td", {}, row.incremental_combination_count),
        el("td", {}, row.full_combination_count),
        el("td", {}, row.differences.join("; ") || "—"),
      ))),
    )),
    el("div", { class: "chips", style: "margin-top:10px" },
      chip(`发现表一致 ${report.consistency.global.discovery_equal}`, report.consistency.global.discovery_equal ? "good" : "bad"),
      chip(`统计一致 ${report.consistency.global.stats_equal}`, report.consistency.global.stats_equal ? "good" : "bad"),
      chip(`合成图一致 ${report.consistency.global.graph_equal}`, report.consistency.global.graph_equal ? "good" : "bad"),
    ),
    el("details", { class: "raw", style: "margin-top:10px" },
      el("summary", {}, "查看完整一致性报告 JSON"),
      el("pre", {}, jsonPretty(report)),
    ),
  );
}

async function loadEventExamples() {
  try {
    const data = await api("/api/event-examples");
    const box = $("#eventExamples");
    if (!box) return;
    clear(box);
    for (const example of data.events || []) {
      box.append(el("button", {
        class: "button secondary small",
        onclick: () => {
          $("#eventJson").value = jsonPretty(example.event);
        },
      }, example.label));
    }
  } catch (error) {
    showError(error.payload || error.message);
  }
}

function renderEventsView() {
  main.append(pageHead(
    "INCREMENTAL REDISCOVERY",
    "事件注入与一致性报告",
    "素材替换与配方参数变更先整体校验；随后按合成图依赖闭包只重算受影响需求。",
  ));
  main.append(el("div", { class: "card" },
    el("h3", {}, "注入事件"),
    el("div", { id: "eventExamples", class: "chips", style: "margin-bottom:10px" }),
    el("textarea", { id: "eventJson", spellcheck: "false" }, jsonPretty({
      type: "update_recipe",
      recipe_id: "R01",
      step_id: "grade",
      params: { contrast: 1.18, saturation: 1.12 },
      effects: { quality: { add: 9 }, color: { add: 0.08 } },
    })),
    el("div", { class: "form-row" },
      el("button", { class: "button", onclick: submitEvent }, "应用事件并比对"),
      el("button", {
        class: "button secondary",
        onclick: () => {
          const example = {
            type: "replace_material",
            material_id: "M001",
            replacement: {
              id: "M001",
              type: "video",
              duration: 14,
              scene: "S01",
              attributes: {
                quality: 52,
                color: 0.62,
                stability: 0.8,
                compatibility: 45,
              },
              available: 3,
            },
          };
          $("#eventJson").value = jsonPretty(example);
        },
      }, "填入素材替换"),
    ),
    el("div", { id: "eventReport" }),
  ));
  if (app.lastIncremental) renderEventReport(app.lastIncremental);
  loadEventExamples();
}

function renderLoaderView() {
  main.append(pageHead(
    "PROJECT LOADER",
    "工程装载与校验",
    "服务端先校验整份工程；任一错误都会返回具体 JSON 路径并拒绝部分装载。",
  ));
  main.append(el("div", { class: "card" },
    el("h3", {}, "装载 JSON 工程"),
    el("textarea", { id: "projectJson", spellcheck: "false" }, jsonPretty(app.result.project || {})),
    el("div", { class: "form-row" },
      el("button", { class: "button secondary", onclick: validateProject }, "仅校验"),
      el("button", { class: "button", onclick: loadProject }, "装载到内核"),
      el("button", {
        class: "button secondary",
        onclick: async () => {
          $("#projectJson").value = jsonPretty(await api("/api/project").then((data) => data.project));
        },
      }, "恢复当前工程文本"),
    ),
    el("div", { id: "loaderReport" }),
  ));
}

function renderAll() {
  if (!app.result) return;
  document.querySelectorAll("#tabBar .tab").forEach((button) => {
    button.classList.toggle("active", button.dataset.tab === app.tab);
  });
  renderSummary();
  renderDemandList();
  clear(main);
  if (app.tab === "demands") renderDemandView();
  else if (app.tab === "missing") renderMissingView();
  else if (app.tab === "discovery") renderDiscoveryView();
  else if (app.tab === "stats") renderStatsView();
  else if (app.tab === "graph") renderGraphView();
  else if (app.tab === "events") renderEventsView();
  else if (app.tab === "loader") renderLoaderView();
}

async function runAssetSearch() {
  const type = $("#searchType").value.trim();
  const attrText = $("#searchAttr").value.trim();
  const query = $("#searchQuery").value.trim();
  const params = new URLSearchParams();
  if (type) params.set("type", type);
  if (query) params.set("q", query);
  for (const pair of attrText.split(",").map((item) => item.trim()).filter(Boolean)) {
    params.append("attr", pair);
  }
  try {
    app.search = await api(`/api/search?${params.toString()}`);
    renderSearchResults();
  } catch (error) {
    showError(error.payload || error.message);
  }
}

async function submitEvent() {
  try {
    const event = JSON.parse($("#eventJson").value);
    const data = await api("/api/event", {
      method: "POST",
      body: JSON.stringify({ event }),
    });
    setState({ result: data.result, source: app.source });
    app.lastIncremental = data.incremental;
    app.tab = "events";
    renderAll();
    showToast(
      data.incremental.consistency.consistent
        ? "事件已应用，增量结果与全量重算一致。"
        : "事件已应用，但一致性检查失败。",
      data.incremental.consistency.consistent ? "good" : "bad",
    );
  } catch (error) {
    showError(error.payload || error.message);
  }
}

async function validateProject() {
  const box = $("#loaderReport");
  clear(box);
  try {
    const project = JSON.parse($("#projectJson").value);
    const data = await api("/api/validate", {
      method: "POST",
      body: JSON.stringify({ project }),
    });
    box.append(el("div", { class: "notice good" },
      `校验通过：${data.project_id} · 素材 ${data.counts.materials} · 配方 ${data.counts.recipes} · 需求 ${data.counts.demands} · 节点 ${Object.values(data.graph.node_counts).reduce((a, b) => a + b, 0)}`,
    ));
  } catch (error) {
    if (error.payload) {
      box.append(el("div", { class: "notice bad" },
        ...(error.payload.issues || []).map((issue) =>
          el("div", {}, el("span", { class: "mono" }, issue.path), ` · ${issue.message}`)
        ),
      ));
    } else {
      box.append(el("div", { class: "notice bad" }, String(error)));
    }
    showError(error.payload || error.message);
  }
}

async function loadProject() {
  const box = $("#loaderReport");
  clear(box);
  try {
    const project = JSON.parse($("#projectJson").value);
    const data = await api("/api/load", {
      method: "POST",
      body: JSON.stringify({ project }),
    });
    setState(data);
    app.lastIncremental = null;
    app.tab = "demands";
    renderAll();
    showToast("工程已完整校验并装入内核。", "good");
  } catch (error) {
    if (error.payload) {
      box.append(el("div", { class: "notice bad" },
        ...(error.payload.issues || []).map((issue) =>
          el("div", {}, el("span", { class: "mono" }, issue.path), ` · ${issue.message}`)
        ),
      ));
    }
    showError(error.payload || error.message);
  }
}

async function boot() {
  try {
    const data = await api("/api/state");
    setState(data);
    renderAll();
  } catch (error) {
    main.replaceChildren(el("div", { class: "empty-state" }, "内核装载失败"));
    showError(error.payload || error.message);
  }
}

document.querySelectorAll("#tabBar .tab").forEach((button) => {
  button.addEventListener("click", () => {
    app.tab = button.dataset.tab;
    renderAll();
  });
});

$("#resetButton").addEventListener("click", async () => {
  try {
    const data = await api("/api/reset", { method: "POST", body: "{}" });
    app.lastIncremental = null;
    app.search = null;
    setState(data);
    renderAll();
    showToast("已重载磁盘样本。", "good");
  } catch (error) {
    showError(error.payload || error.message);
  }
});

boot();
