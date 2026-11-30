"use strict";

const state = {
  samples: [],
  source: null,
  game: null,
  response: null,
  selectedNodeId: null,
  branchTab: "abandoned",
  traceTab: "nodes",
  traceLimit: 100,
  loading: false,
  editorDirty: false,
};

const BRANCH_LABELS = {
  abandoned: "搜索放弃",
  volatile: "胜率波动",
  concentrated: "访问集中",
};

const TRACE_LABELS = {
  nodes: "节点快照",
  selections: "选择事件",
  expansions: "扩展事件",
  evaluations: "回传记录",
};

const STATUS_LABELS = {
  searched: "已搜索",
  budget_insufficient: "预算不足",
  zero_visits: "零访问",
};

const CHART_COLORS = [
  "#58d6bd",
  "#f2b95e",
  "#78aefa",
  "#b59cff",
  "#ff8585",
  "#72c0e8",
  "#d6e07a",
  "#e89ac8",
  "#9ddf8a",
  "#d7a778",
];

const $ = (selector) => document.querySelector(selector);

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function fmt(value, digits = 4) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return "—";
  return Number(value).toFixed(digits);
}

function pct(value, digits = 1) {
  if (value === null || value === undefined) return "—";
  return `${(Number(value) * 100).toFixed(digits)}%`;
}

function integer(value) {
  return Number(value ?? 0).toLocaleString("zh-CN");
}

function shortHash(value) {
  return value ? `${value.slice(0, 12)}…${value.slice(-6)}` : "—";
}

function statusBadge(status) {
  if (status === "searched") return '<span class="status-badge good">已搜索</span>';
  if (status === "budget_insufficient") {
    return '<span class="status-badge bad">预算不足</span>';
  }
  if (status === "zero_visits") return '<span class="status-badge warn">零访问</span>';
  return `<span class="status-badge neutral">${escapeHtml(status)}</span>`;
}

function reasonBadge(type) {
  const map = {
    abandoned: ["bad", "放弃"],
    volatile: ["warn", "波动"],
    concentrated: ["cool", "集中"],
  };
  const [kind, text] = map[type] || ["neutral", type];
  return `<span class="status-badge ${kind}">${escapeHtml(text)}</span>`;
}

function causeBadge(cause) {
  return cause === "prior"
    ? '<span class="status-badge warn">先验主导</span>'
    : '<span class="status-badge cool">探索项主导</span>';
}

async function api(url, options = {}) {
  const response = await fetch(url, options);
  let payload;
  try {
    payload = await response.json();
  } catch {
    throw new Error(`本地服务返回了非 JSON 响应（HTTP ${response.status}）`);
  }
  if (!response.ok || payload.ok === false) {
    throw new Error(payload.error || `请求失败（HTTP ${response.status}）`);
  }
  return payload;
}

function showError(message) {
  const banner = $("#errorBanner");
  banner.textContent = message;
  banner.hidden = false;
}

function clearError() {
  const banner = $("#errorBanner");
  banner.textContent = "";
  banner.hidden = true;
}

function setLoading(loading, text = "") {
  state.loading = loading;
  $("#loadingOverlay").hidden = !loading;
  $("#runButton").disabled = loading;
  if (text) $("#loadingText").textContent = text;
  if (loading) setRunStatus("running", "本地推演中");
}

function setRunStatus(kind, text) {
  const element = $("#runStatus");
  element.className = `run-status ${kind}`;
  element.innerHTML = `<i></i> ${escapeHtml(text)}`;
}

function currentFormPayload() {
  const budgets = $("#budgets")
    .value.split(",")
    .map((item) => item.trim())
    .filter(Boolean)
    .map((item) => {
      const number = Number(item);
      if (!Number.isInteger(number) || number < 0) {
        throw new Error(`预算扫描值不合法：${item}`);
      }
      return number;
    });
  if (!budgets.length) throw new Error("预算扫描至少需要一个整数");

  if (!state.source) throw new Error("尚未载入棋局");
  const payload = {
    budget: Number($("#budget").value),
    max_children: Number($("#maxChildren").value),
    seed: Number($("#seed").value),
    c_puct: Number($("#cPuct").value),
    rollout_noise: Number($("#noise").value),
    repeats: Number($("#repeats").value),
    budgets,
    refine: $("#refine").checked,
  };
  if (state.source.type === "sample") {
    payload.sample = state.source.file;
  } else {
    payload.game = state.source.data;
  }
  return payload;
}

async function runSearch() {
  if (state.loading) return;
  clearError();
  let payload;
  try {
    payload = currentFormPayload();
    if (!Number.isInteger(payload.budget) || payload.budget < 0) {
      throw new Error("总预算必须是非负整数");
    }
    if (!Number.isInteger(payload.max_children) || payload.max_children < 1) {
      throw new Error("单节点扩展上限必须是正整数");
    }
    if (!Number.isInteger(payload.seed)) throw new Error("随机种子必须是整数");
  } catch (error) {
    showError(error.message);
    setRunStatus("failed", "参数错误");
    return;
  }

  const scanCount = payload.refine
    ? Math.max(...payload.budgets) - Math.min(...payload.budgets) + 1
    : payload.budgets.length;
  setLoading(
    true,
    `预算 ${payload.budget} · 重复 ${payload.repeats} 次 · 扫描 ${scanCount} 个预算点`
  );
  try {
    const data = await api("/api/search", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    state.response = data;
    state.game = data.result.game;
    const validSelection = data.result.ranking.some(
      (item) => item.node_id === state.selectedNodeId
    );
    if (!validSelection) {
      state.selectedNodeId = data.result.ranking[0]?.node_id || null;
    }
    state.traceLimit = 100;
    $("#downloadReport").disabled = false;
    renderAll();
    setRunStatus("ready", "逐位可复核");
  } catch (error) {
    showError(error.message);
    setRunStatus("failed", "运行失败");
    console.error(error);
  } finally {
    setLoading(false);
  }
}

function renderAll() {
  if (!state.response) return;
  renderHeader();
  renderMetrics();
  renderRanking();
  renderRecommendation();
  renderPV();
  renderBranches();
  renderSubtree();
  renderLedger();
  renderStability();
  renderTrace();
}

function renderHeader() {
  const result = state.response.result;
  const game = result.game;
  $("#gameTitle").textContent = game.title;
  const sourceLabel = state.source?.type === "sample" ? state.source.file : "编辑器棋局";
  $("#gameMeta").textContent =
    `${game.game_id} · ${game.description || "人工构造棋局"} · ${sourceLabel}`;
  $("#footerBuild").textContent =
    `SEED ${result.config.seed} · BUDGET ${result.config.budget} · CAP ${result.config.max_children}`;
}

function renderMetrics() {
  const result = state.response.result;
  const analysis = state.response.review_analysis;
  const top = result.ranking[0];
  const repeatable = analysis?.repeatability?.strict_bitwise_equal;
  const metrics = [
    {
      cls: "recommend",
      label: "RECOMMENDED MOVE",
      value: top?.visits ? top.move : "无有效推荐",
      detail: top
        ? `访问 ${top.visits} · 胜率 ${fmt(top.win_rate)} · 先验 ${fmt(top.prior)}`
        : "预算为零或输入异常",
    },
    {
      label: "BUDGET USED",
      value: `${result.summary.completed_simulations} / ${result.config.budget}`,
      detail: result.ledger.completion_equation,
    },
    {
      label: "ROOT WIN RATE",
      value: fmt(result.summary.root_win_rate, 4),
      detail: `${result.summary.node_count} 个节点 · ${result.summary.evaluation_count} 次回传`,
    },
    {
      label: "REPEATABILITY",
      value: repeatable ? "逐位一致" : "存在差异",
      detail: `${analysis?.repeatability?.repeats || 0} 次固定种子重跑`,
    },
    {
      label: "AUDIT EVENTS",
      value: integer(result.summary.selection_event_count),
      detail: `平局裁决 ${result.ledger.tie_break_events} · 扩展截断 ${result.ledger.truncated_expansions}`,
    },
  ];
  $("#metrics").innerHTML = metrics
    .map(
      (metric) => `
      <div class="metric ${metric.cls || ""}">
        <div class="metric-label">${escapeHtml(metric.label)}</div>
        <div class="metric-value">${escapeHtml(metric.value)}</div>
        <div class="metric-detail">${escapeHtml(metric.detail)}</div>
      </div>`
    )
    .join("");
}

function renderRanking() {
  const result = state.response.result;
  const maxVisits = Math.max(1, ...result.ranking.map((item) => item.visits));
  const rows = result.ranking
    .map((item) => {
      const selected = item.node_id === state.selectedNodeId ? "selected" : "";
      return `
        <tr class="${selected}" data-node-id="${escapeHtml(item.node_id)}" tabindex="0">
          <td><span class="rank-num">${item.rank}</span></td>
          <td>
            <div class="move-name">${escapeHtml(item.move)}</div>
            <div class="tree-node-id">${escapeHtml(item.node_id)}</div>
          </td>
          <td class="visit-cell">
            <span class="mono">${integer(item.visits)}</span>
            <div class="visit-bar"><span style="width:${(item.visits / maxVisits) * 100}%"></span></div>
          </td>
          <td class="mono">${fmt(item.win_rate, 5)}</td>
          <td class="mono">${fmt(item.prior, 4)}</td>
          <td class="mono">${fmt(item.composite_score, 5)}</td>
          <td>${statusBadge(item.status)}</td>
        </tr>`;
    })
    .join("");
  $("#rankingTable").innerHTML = `
    <table class="ranking-table">
      <thead><tr>
        <th>#</th><th>候选着法 / 稳定节点</th><th>访问</th>
        <th>胜率</th><th>先验</th><th>综合评分</th><th>状态</th>
      </tr></thead>
      <tbody>${rows}</tbody>
    </table>`;
  $("#rankingTable")
    .querySelectorAll("tr[data-node-id]")
    .forEach((row) => {
      const select = () => {
        state.selectedNodeId = row.dataset.nodeId;
        state.traceLimit = 100;
        renderAll();
      };
      row.addEventListener("click", select);
      row.addEventListener("keydown", (event) => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          select();
        }
      });
    });
}

function renderRecommendation() {
  const evidence = state.response.result.recommendation_evidence;
  if (!evidence.top) {
    $("#recommendationEvidence").innerHTML =
      '<div class="empty-state">没有推荐证据</div>';
    return;
  }
  const top = evidence.top;
  const runner = evidence.runner_up;
  const delta = evidence.runner_up_delta;
  const basis = evidence.root_selection_basis_counts || {};
  const basisMax = Math.max(1, ...Object.values(basis));
  const basisRows = Object.entries(basis)
    .map(
      ([key, value]) => `
      <div class="basis-row">
        <span>${escapeHtml(key)}</span>
        <div class="basis-track"><span style="width:${(value / basisMax) * 100}%"></span></div>
        <span class="mono">${value}</span>
      </div>`
    )
    .join("");
  const bestChild = evidence.best_child;
  $("#recommendationEvidence").innerHTML = `
    <div class="evidence-summary">${escapeHtml(evidence.summary)}</div>
    <div class="evidence-grid">
      <div class="evidence-cell">
        <div class="label">VISIT SHARE</div>
        <div class="value">${pct(top.visit_share)}</div>
      </div>
      <div class="evidence-cell">
        <div class="label">WIN RATE</div>
        <div class="value">${fmt(top.win_rate, 4)}</div>
      </div>
      <div class="evidence-cell">
        <div class="label">PRIOR</div>
        <div class="value">${fmt(top.prior, 4)}</div>
      </div>
    </div>
    ${
      runner
        ? `<div class="formula-note">
            次选 ${escapeHtml(runner.move)}：访问差 ${integer(delta.visits_delta)}，
            胜率差 ${delta.win_rate_delta === null ? "—" : (delta.win_rate_delta >= 0 ? "+" : "") + fmt(delta.win_rate_delta, 5)}，
            先验差 ${delta.prior_delta >= 0 ? "+" : ""}${fmt(delta.prior_delta, 4)}
          </div>`
        : ""
    }
    <div class="basis-list">${basisRows}</div>
    <div class="formula-note">
      根层选择 ${evidence.root_selection_events} 次，其中平局裁决 ${evidence.root_tie_break_count} 次。
      ${bestChild ? `当前最佳子着法 ${escapeHtml(bestChild.move)}，访问 ${bestChild.visits}。` : ""}
      <br>${escapeHtml(evidence.formula)}
    </div>`;
}

function renderPV() {
  const pv = state.response.result.main_variation;
  const reasonLabels = {
    terminal: "终局停止",
    expansion_cap: "扩展上限",
    zero_visits: "零访问",
    frontier_unexpanded: "未展开前沿",
    budget_insufficient: "预算不足",
  };
  const badge = $("#pvStopBadge");
  badge.textContent = reasonLabels[pv.stop_reason] || pv.stop_reason;
  badge.className = `status-badge ${
    pv.stop_reason === "terminal" ? "good" : pv.stop_reason === "expansion_cap" ? "warn" : "neutral"
  }`;
  $("#principalVariation").innerHTML = pv.steps.length
    ? pv.steps
        .map(
          (step) => `
        <div class="pv-step ${step.cap_hit ? "cap-hit" : ""}" data-node-id="${escapeHtml(step.node_id)}">
          <div class="pv-ply">PLY ${step.ply}</div>
          <div class="pv-move">${escapeHtml(step.move)}</div>
          <div class="pv-stats">
            N ${step.visits} · Q ${fmt(step.win_rate, 4)}<br>
            P ${fmt(step.prior, 4)}${step.cap_hit ? ` · 截断 ${step.omitted_children}` : ""}
          </div>
        </div>`
        )
        .join("")
    : '<div class="empty-state">主要变例为空</div>';
  $("#pvStopReason").textContent = pv.stop_text || "无停止说明";
  $("#principalVariation")
    .querySelectorAll(".pv-step")
    .forEach((element) => {
      element.addEventListener("click", () => {
        state.selectedNodeId = element.dataset.nodeId;
        renderAll();
      });
    });
}

function renderBranches() {
  const branches = state.response.result.key_branches;
  const tabData = [
    ["abandoned", branches.abandoned.length],
    ["volatile", branches.volatile.length],
    ["concentrated", branches.concentrated.length],
  ];
  $("#branchTabs").innerHTML = tabData
    .map(
      ([key, count]) => `
      <button type="button" class="tab-button ${state.branchTab === key ? "active" : ""}" data-branch="${key}">
        ${BRANCH_LABELS[key]} <span class="mono">${count}</span>
      </button>`
    )
    .join("");
  const items = branches[state.branchTab] || [];
  $("#branchList").innerHTML = items.length
    ? items
        .map(
          (item) => `
        <div class="branch-item" data-node-id="${escapeHtml(item.node_id)}">
          <div class="branch-head">
            <span class="branch-move">${escapeHtml(item.move || "根节点")} <small class="tree-node-id">${escapeHtml(item.node_id)}</small></span>
            ${reasonBadge(item.type)}
          </div>
          <div class="branch-reason">${escapeHtml(item.reason)}</div>
        </div>`
        )
        .join("")
    : `<div class="empty-state">当前阈值下没有“${BRANCH_LABELS[state.branchTab]}”分支</div>`;
  $("#branchTabs")
    .querySelectorAll("[data-branch]")
    .forEach((button) => {
      button.addEventListener("click", () => {
        state.branchTab = button.dataset.branch;
        state.traceLimit = 100;
        renderBranches();
      });
    });
  $("#branchList")
    .querySelectorAll(".branch-item[data-node-id]")
    .forEach((item) => {
      item.addEventListener("click", () => {
        state.selectedNodeId = item.dataset.nodeId;
        renderAll();
      });
    });
}

function nodesById() {
  const map = new Map();
  for (const node of state.response.result.trace.nodes) map.set(node.node_id, node);
  return map;
}

function descendantNodes(nodeId, map) {
  const root = map.get(nodeId);
  if (!root) return [];
  const output = [];
  const visit = (node, level) => {
    output.push({ node, level });
    for (const childId of node.children || []) {
      const child = map.get(childId);
      if (child) visit(child, level + 1);
    }
  };
  visit(root, 0);
  return output;
}

function rootCandidateId(nodeId) {
  if (!nodeId) return null;
  const match = nodeId.match(/^(root\/c\d+)/);
  return match ? match[1] : null;
}

function renderSubtree() {
  const result = state.response.result;
  const map = nodesById();
  const fallback = result.ranking[0]?.node_id;
  let selected = map.get(state.selectedNodeId) || map.get(fallback);
  if (!selected) {
    $("#subtreeTable").innerHTML = '<div class="empty-state">无节点记录</div>';
    $("#candidateLedger").innerHTML = "";
    return;
  }
  state.selectedNodeId = selected.node_id;
  const rows = descendantNodes(selected.node_id, map);
  const candidateId = rootCandidateId(selected.node_id);
  const ledger = result.ledger.candidates.find((item) => item.candidate_id === candidateId);
  $("#subtreeTitle").textContent = `子树与预算分项 · ${selected.move || "根"}`;
  $("#subtreeBadge").textContent = selected.node_id;

  $("#subtreeTable").innerHTML = `
    <table>
      <thead><tr>
        <th>节点 / 着法</th><th>访问</th><th>胜率</th><th>先验</th>
        <th>展开序</th><th>选择依据</th><th>状态</th>
      </tr></thead>
      <tbody>
        ${rows
          .map(({ node, level }) => {
            const basis = Object.entries(node.selection_basis_counts || {})
              .map(([key, value]) => `${key}:${value}`)
              .join(" · ");
            const status = node.cap_hit
              ? '<span class="status-badge warn">截断</span>'
              : node.visits === 0
                ? '<span class="status-badge neutral">0 访问</span>'
                : '<span class="status-badge good">有访问</span>';
            return `
              <tr data-node-id="${escapeHtml(node.node_id)}">
                <td>
                  <div class="tree-move" style="padding-left:${Math.min(level, 8) * 13}px">
                    <span class="tree-branch">${level > 0 ? "└" : "◆"}</span>
                    <span>${escapeHtml(node.move || "root")}</span>
                    <span class="tree-node-id">${escapeHtml(node.node_id)}</span>
                  </div>
                </td>
                <td class="mono">${node.visits}</td>
                <td class="mono">${fmt(node.win_rate, 4)}</td>
                <td class="mono">${fmt(node.prior, 4)}</td>
                <td class="mono">${node.expansion_index ?? "—"}</td>
                <td class="mono muted">${escapeHtml(basis || "—")}</td>
                <td>${status}</td>
              </tr>`;
          })
          .join("")}
      </tbody>
    </table>`;
  $("#subtreeTable")
    .querySelectorAll("tr[data-node-id]")
    .forEach((row) => {
      row.addEventListener("click", () => {
        state.selectedNodeId = row.dataset.nodeId;
        state.traceLimit = 100;
        renderAll();
      });
    });

  if (!ledger) {
    $("#candidateLedger").innerHTML = '<div class="empty-state">当前节点不在根候选分支内</div>';
  } else {
    const ledgerData = [
      ["根候选排名", ledger.rank],
      ["状态", STATUS_LABELS[ledger.status] || ledger.status],
      ["分配模拟", ledger.allocated_simulations],
      ["实际完成", ledger.completed_simulations],
      ["先验期望份额", ledger.expected_share_from_prior],
      ["实际访问份额", pct(ledger.visit_share)],
      ["含截断的展开", ledger.truncated_expansions],
      ["省略子着法", ledger.omitted_children],
      ["子树选择事件", ledger.selection_events_in_subtree],
    ];
    $("#candidateLedger").innerHTML = `
      <h3>${escapeHtml(ledger.move)} · 分项账目</h3>
      ${ledgerData
        .map(
          ([label, value]) =>
            `<div class="ledger-kv"><span>${escapeHtml(label)}</span><span>${escapeHtml(value)}</span></div>`
        )
        .join("")}
    `;
  }
}

function renderLedger() {
  const ledger = state.response.result.ledger;
  $("#ledgerEquation").textContent = ledger.completion_equation;
  const rows = ledger.candidates
    .map(
      (item) => `
      <tr>
        <td><span class="rank-num">${item.rank}</span></td>
        <td class="move-name">${escapeHtml(item.move)}</td>
        <td class="mono">${item.allocated_simulations}</td>
        <td class="mono">${item.completed_simulations}</td>
        <td class="mono">${item.uncompleted_allocations}</td>
        <td class="mono">${fmt(item.expected_share_from_prior, 2)}</td>
        <td class="mono">${pct(item.visit_share)}</td>
        <td class="mono">${item.truncated_expansions}</td>
        <td class="mono">${item.omitted_children}</td>
        <td>${statusBadge(item.status)}</td>
      </tr>`
    )
    .join("");
  $("#ledgerTable").innerHTML = `
    <table>
      <thead><tr>
        <th>#</th><th>根候选</th><th>分配</th><th>完成</th><th>未完成</th>
        <th>先验期望</th><th>访问份额</th><th>截断展开</th><th>省略子着法</th><th>状态</th>
      </tr></thead>
      <tbody>${rows}</tbody>
    </table>`;

  $("#reconciliation").innerHTML = ledger.reconciliation
    .map((item) => {
      const count =
        item.decision_count ??
        item.expansion_count ??
        item.branch_count ??
        item.budget_units;
      return `
        <div class="recon-item">
          <div class="k">${escapeHtml(item.key)}</div>
          <div class="v">${escapeHtml(count)} <span class="muted">${item.budget_units ? "模拟单位" : ""}</span></div>
          <div class="d">${escapeHtml(item.details)}</div>
        </div>`;
    })
    .join("");
}

function renderStability() {
  const analysis = state.response.review_analysis;
  const repeat = analysis.repeatability;
  const scan = analysis.budget_scan;
  const badge = $("#repeatBadge");
  badge.textContent = repeat.strict_bitwise_equal ? "固定种子逐位一致" : "重复结果不一致";
  badge.className = `status-badge ${repeat.strict_bitwise_equal ? "good" : "bad"}`;

  const checkLabels = {
    visits_bitwise_equal: "访问次数逐位一致",
    value_sum_bitwise_equal: "价值和逐位一致",
    win_rate_bitwise_equal: "胜率逐位一致",
    ranking_equal: "推荐排序一致",
    main_variation_equal: "主要变例一致",
  };
  $("#repeatChecks").innerHTML = `
    ${Object.entries(repeat.checks)
      .map(
        ([key, value]) => `
        <div class="check-item">
          <span>${escapeHtml(checkLabels[key] || key)}</span>
          <span class="status-badge ${value ? "good" : "bad"}">${value ? "PASS" : "FAIL"}</span>
        </div>`
      )
      .join("")}
    <div class="run-digests">
      ${repeat.runs
        .map(
          (run) => `
          <div class="digest-line">
            <span>RUN ${run.run}</span>
            <b>${escapeHtml(shortHash(run.signature_digest))}</b>
          </div>`
        )
        .join("")}
    </div>
    <div class="formula-note">${escapeHtml(repeat.method)}</div>`;

  renderBudgetChart(scan);
  renderTransitions(scan);
}

function renderBudgetChart(scan) {
  const snapshots = scan.snapshots;
  if (!snapshots.length) {
    $("#budgetChart").innerHTML = '<div class="empty-state">没有预算扫描数据</div>';
    return;
  }
  const moves = [];
  for (const snapshot of snapshots) {
    for (const item of snapshot.ranking) {
      if (!moves.includes(item.move)) moves.push(item.move);
    }
  }
  const displayedMoves = moves.slice(0, 8);
  const width = 860;
  const height = 260;
  const margin = { left: 42, right: 18, top: 16, bottom: 30 };
  const plotW = width - margin.left - margin.right;
  const plotH = height - margin.top - margin.bottom;
  const budgets = snapshots.map((item) => item.budget);
  const minBudget = Math.min(...budgets);
  const maxBudget = Math.max(...budgets);
  let maxVisits = 1;
  for (const snapshot of snapshots) {
    for (const item of snapshot.ranking) maxVisits = Math.max(maxVisits, item.visits);
  }
  const x = (budget) =>
    margin.left +
    (maxBudget === minBudget ? plotW / 2 : ((budget - minBudget) / (maxBudget - minBudget)) * plotW);
  const y = (visits) => margin.top + plotH - (visits / maxVisits) * plotH;

  const grid = [];
  for (let index = 0; index <= 4; index += 1) {
    const value = (maxVisits * index) / 4;
    const yy = y(value);
    grid.push(
      `<line class="chart-grid-line" x1="${margin.left}" y1="${yy}" x2="${width - margin.right}" y2="${yy}"></line>`
    );
    grid.push(
      `<text class="chart-axis-text" x="${margin.left - 7}" y="${yy + 3}" text-anchor="end">${Math.round(value)}</text>`
    );
  }

  const paths = displayedMoves.map((move, index) => {
    const color = CHART_COLORS[index % CHART_COLORS.length];
    const points = [];
    const dots = [];
    for (const snapshot of snapshots) {
      const item = snapshot.ranking.find((entry) => entry.move === move);
      if (!item) continue;
      const xx = x(snapshot.budget);
      const yy = y(item.visits);
      points.push(`${xx.toFixed(2)},${yy.toFixed(2)}`);
      dots.push(
        `<circle class="chart-dot" cx="${xx.toFixed(2)}" cy="${yy.toFixed(2)}" r="2.6" fill="${color}">
           <title>${escapeHtml(move)} · 预算 ${snapshot.budget} · 访问 ${item.visits} · 胜率 ${fmt(item.win_rate)} · 先验 ${fmt(item.prior)}</title>
         </circle>`
      );
    }
    return {
      path: `<polyline class="chart-line" stroke="${color}" points="${points.join(" ")}"></polyline>`,
      dots: dots.join(""),
      color,
      move,
    };
  });

  const transitionLines = scan.transitions
    .map(
      (transition) => `
      <line x1="${x(transition.threshold_high)}" y1="${margin.top}" x2="${x(transition.threshold_high)}" y2="${margin.top + plotH}" stroke="#f2b95e" stroke-width="1" stroke-dasharray="3 4" opacity=".65"></line>`
    )
    .join("");
  const xLabels = [minBudget, Math.round((minBudget + maxBudget) / 2), maxBudget]
    .filter((value, index, values) => values.indexOf(value) === index)
    .map(
      (value) =>
        `<text class="chart-axis-text" x="${x(value)}" y="${height - 8}" text-anchor="middle">${value}</text>`
    )
    .join("");

  $("#budgetChart").innerHTML = `
    <svg class="chart-svg" viewBox="0 0 ${width} ${height}" role="img" aria-label="不同预算下各候选访问次数">
      ${grid.join("")}
      ${transitionLines}
      ${paths.map((item) => item.path).join("")}
      ${paths.map((item) => item.dots).join("")}
      ${xLabels}
      <text class="chart-axis-text" x="${margin.left}" y="11" text-anchor="start">VISITS</text>
    </svg>
    <div class="chart-legend">
      ${paths
        .map(
          (item) =>
            `<span class="legend-item"><i class="legend-dot" style="background:${item.color}"></i>${escapeHtml(item.move)}</span>`
        )
        .join("")}
    </div>`;
}

function renderTransitions(scan) {
  if (!scan.transitions.length) {
    $("#transitionList").innerHTML =
      '<div class="empty-state">当前预算范围内没有推荐排序变化</div>';
    return;
  }
  $("#transitionList").innerHTML = scan.transitions
    .map((transition) => {
      const evidence = transition.evidence;
      const newPos = evidence.new_position;
      const oldPos = evidence.previous_position_at_new_budget;
      return `
        <div class="transition-card">
          <div>
            <div class="threshold-range">[${transition.threshold_low} → ${transition.threshold_high}]</div>
            <div class="tree-node-id">${transition.top_changed ? "推荐换位" : `第 ${transition.first_changed_rank} 名换位`}</div>
          </div>
          <div class="transition-main">
            ${escapeHtml(transition.from_move)} → ${escapeHtml(transition.to_move)}
            <small>
              ${escapeHtml(transition.cause_text)}；探索占比 ${pct(evidence.root_exploration_share)}。
              新位置 N=${newPos.visits}, Q=${fmt(newPos.win_rate)}, P=${fmt(newPos.prior)}；
              原位置 N=${oldPos.visits}, Q=${fmt(oldPos.win_rate)}, P=${fmt(oldPos.prior)}。
              当前推荐：${escapeHtml(evidence.current_recommendation)}
            </small>
          </div>
          <div>${causeBadge(transition.cause)}</div>
        </div>`;
    })
    .join("");
}

function traceTabCounts(result) {
  return {
    nodes: result.trace.nodes.length,
    selections: result.trace.selections.length,
    expansions: result.trace.expansions.length,
    evaluations: result.trace.evaluations.length,
  };
}

function filteredTraceData(result, kind) {
  const all = result.trace[kind];
  if (!$("#traceFilter").checked || !state.selectedNodeId) return all;
  const map = nodesById();
  const subtreeIds = new Set(descendantNodes(state.selectedNodeId, map).map((item) => item.node.node_id));
  if (kind === "nodes") return all.filter((node) => subtreeIds.has(node.node_id));
  if (kind === "selections") {
    return all.filter(
      (event) => subtreeIds.has(event.selected_id) && subtreeIds.has(event.parent_id)
    );
  }
  if (kind === "expansions") return all.filter((event) => subtreeIds.has(event.node_id));
  return all.filter((event) => event.path.some((nodeId) => subtreeIds.has(nodeId)));
}

function renderTrace() {
  const result = state.response.result;
  const counts = traceTabCounts(result);
  $("#traceTabs").innerHTML = Object.entries(TRACE_LABELS)
    .map(
      ([key, label]) => `
      <button type="button" class="tab-button ${state.traceTab === key ? "active" : ""}" data-trace="${key}">
        ${label} <span class="mono">${counts[key]}</span>
      </button>`
    )
    .join("");
  $("#traceTabs")
    .querySelectorAll("[data-trace]")
    .forEach((button) => {
      button.addEventListener("click", () => {
        state.traceTab = button.dataset.trace;
        state.traceLimit = 100;
        renderTrace();
      });
    });

  const data = filteredTraceData(result, state.traceTab);
  const visible = data.slice(0, state.traceLimit);
  $("#traceSummary").textContent =
    `显示 ${visible.length} / ${data.length} 条${TRACE_LABELS[state.traceTab]}` +
    ($("#traceFilter").checked ? ` · 范围：${state.selectedNodeId || "全部"}` : " · 全局");

  if (!data.length) {
    $("#traceTable").innerHTML = '<div class="empty-state">当前筛选下没有搜索事件</div>';
    $("#traceMore").hidden = true;
    return;
  }

  if (state.traceTab === "nodes") {
    $("#traceTable").innerHTML = `
      <table>
        <thead><tr>
          <th>节点</th><th>父节点</th><th>展开序</th><th>访问</th><th>胜率</th>
          <th>选择依据</th><th>统计分解</th><th>截断</th>
        </tr></thead>
        <tbody>
          ${visible
            .map((node) => {
              const basis = Object.entries(node.selection_basis_counts || {})
                .map(([key, value]) => `${key}:${value}`)
                .join(" ");
              return `
                <tr data-node-id="${escapeHtml(node.node_id)}">
                  <td><div class="move-name">${escapeHtml(node.move || "root")}</div><div class="tree-node-id">${escapeHtml(node.node_id)}</div></td>
                  <td class="wrap-id">${escapeHtml(node.parent_id || "—")}</td>
                  <td class="mono">${node.expansion_index ?? "—"}</td>
                  <td class="mono">${node.visits}</td>
                  <td class="mono">${fmt(node.win_rate, 5)}</td>
                  <td class="mono">${escapeHtml(basis || "—")}</td>
                  <td class="mono">${escapeHtml(node.decomposition.visits_equation)}</td>
                  <td class="mono">${node.cap_hit ? `省略 ${node.omitted_children}` : "—"}</td>
                </tr>`;
            })
            .join("")}
        </tbody>
      </table>`;
    $("#traceTable")
      .querySelectorAll("tr[data-node-id]")
      .forEach((row) => {
        row.addEventListener("click", () => {
          state.selectedNodeId = row.dataset.nodeId;
          state.traceLimit = 100;
          renderAll();
        });
      });
  } else if (state.traceTab === "selections") {
    $("#traceTable").innerHTML = `
      <table>
        <thead><tr>
          <th>迭代</th><th>父节点</th><th>选中着法</th><th>N before</th><th>Q</th>
          <th>探索项</th><th>UCT</th><th>依据</th><th>平局</th>
        </tr></thead>
        <tbody>
          ${visible
            .map(
              (event) => `
              <tr>
                <td class="mono">${event.iteration}</td>
                <td class="wrap-id">${escapeHtml(event.parent_id)}</td>
                <td><div class="move-name">${escapeHtml(event.selected_move)}</div><div class="tree-node-id">${escapeHtml(event.selected_id)}</div></td>
                <td class="mono">${event.selected_visits_before}</td>
                <td class="mono">${fmt(event.selected_q_before, 5)}</td>
                <td class="mono">${event.selected_exploration === null ? "+inf" : fmt(event.selected_exploration, 5)}</td>
                <td class="mono">${event.selected_score === null ? "+inf" : fmt(event.selected_score, 5)}</td>
                <td class="mono">${escapeHtml(event.selection_basis)}</td>
                <td>${event.tie_break_applied ? '<span class="status-badge warn">YES</span>' : "—"}</td>
              </tr>`
            )
            .join("")}
        </tbody>
      </table>`;
  } else if (state.traceTab === "expansions") {
    $("#traceTable").innerHTML = `
      <table>
        <thead><tr>
          <th>迭代</th><th>节点</th><th>展开序</th><th>源子数</th>
          <th>创建</th><th>省略</th><th>上限</th><th>依据</th>
        </tr></thead>
        <tbody>
          ${visible
            .map(
              (event) => `
              <tr>
                <td class="mono">${event.iteration}</td>
                <td><div class="move-name">${escapeHtml(event.move || "root")}</div><div class="tree-node-id">${escapeHtml(event.node_id)}</div></td>
                <td class="mono">${event.expansion_index}</td>
                <td class="mono">${event.source_child_count}</td>
                <td class="mono">${event.created_count}</td>
                <td class="mono">${event.omitted_count}</td>
                <td class="mono">${event.cap}</td>
                <td class="mono muted">${escapeHtml(event.basis)}</td>
              </tr>`
            )
            .join("")}
        </tbody>
      </table>`;
  } else {
    $("#traceTable").innerHTML = `
      <table>
        <thead><tr>
          <th>迭代</th><th>回传目标</th><th>基础评估</th><th>u</th>
          <th>采样值</th><th>稳定键</th><th>回传路径</th>
        </tr></thead>
        <tbody>
          ${visible
            .map(
              (event) => `
              <tr>
                <td class="mono">${event.iteration}</td>
                <td><div class="move-name">${escapeHtml(event.evaluation_move || "root")}</div><div class="tree-node-id">${escapeHtml(event.evaluation_node_id)}</div></td>
                <td class="mono">${fmt(event.base_evaluation, 4)}</td>
                <td class="mono">${fmt(event.random_u, 8)}</td>
                <td class="mono">${fmt(event.backpropagated_value, 8)}</td>
                <td class="wrap-id">${escapeHtml(shortHash(event.stable_key_hash))}</td>
                <td class="wrap-id">${escapeHtml(event.path.join(" › "))}</td>
              </tr>`
            )
            .join("")}
        </tbody>
      </table>`;
  }
  $("#traceMore").hidden = data.length <= state.traceLimit;
}

async function loadSample(file, shouldRun = true) {
  if (state.loading) return;
  clearError();
  try {
    const data = await api(`/api/samples/${encodeURIComponent(file)}`);
    removeCustomOption();
    state.source = { type: "sample", file };
    state.game = data.game;
    state.selectedNodeId = null;
    $("#gameEditor").value = JSON.stringify(data.game, null, 2);
    $("#editorStatus").textContent = "样本已载入";
    state.editorDirty = false;
    if (shouldRun) await runSearch();
  } catch (error) {
    showError(error.message);
    setRunStatus("failed", "载入失败");
  }
}

function removeCustomOption() {
  const custom = $("#sampleSelect").querySelector('option[value="__custom__"]');
  if (custom) custom.remove();
}

async function applyEditor() {
  if (state.loading) return;
  clearError();
  try {
    const parsed = JSON.parse($("#gameEditor").value);
    state.source = { type: "game", data: parsed };
    state.game = parsed;
    const select = $("#sampleSelect");
    removeCustomOption();
    const option = document.createElement("option");
    option.value = "__custom__";
    option.textContent = "编辑器中的自定义棋局";
    select.append(option);
    select.value = "__custom__";
    state.editorDirty = false;
    $("#editorStatus").textContent = "自定义棋局已应用";
    state.selectedNodeId = null;
    await runSearch();
  } catch (error) {
    showError(`棋局 JSON 解析失败：${error.message}`);
    $("#editorStatus").textContent = "JSON 有误";
  }
}

async function initializeSamples() {
  try {
    const data = await api("/api/samples");
    state.samples = data.samples;
    const valid = state.samples.filter((item) => !item.error);
    if (!valid.length) throw new Error("samples 目录没有可用样本");
    $("#sampleSelect").innerHTML = state.samples
      .map((item) =>
        item.error
          ? `<option disabled>${escapeHtml(item.file)}（错误）</option>`
          : `<option value="${escapeHtml(item.file)}">${escapeHtml(item.title)} · ${item.candidate_count} 候选</option>`
      )
      .join("");
    $("#sampleSelect").value = valid[0].file;
    await loadSample(valid[0].file, true);
  } catch (error) {
    showError(error.message);
    setRunStatus("failed", "初始化失败");
  }
}

function downloadReport() {
  if (!state.response?.report) return;
  const report = state.response.report;
  const blob = new Blob([JSON.stringify(report, null, 2)], {
    type: "application/json;charset=utf-8",
  });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = `${report.game.game_id}-seed-${report.search_parameters.seed}-budget-${report.search_parameters.budget}-report.json`;
  document.body.append(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(url);
}

function bindEvents() {
  $("#searchForm").addEventListener("submit", (event) => {
    event.preventDefault();
    runSearch();
  });
  $("#sampleSelect").addEventListener("change", (event) => {
    if (event.target.value === "__custom__") return;
    loadSample(event.target.value, true);
  });
  $("#applyEditor").addEventListener("click", applyEditor);
  $("#gameEditor").addEventListener("input", () => {
    state.editorDirty = true;
    $("#editorStatus").textContent = "有未应用修改";
  });
  $("#downloadReport").addEventListener("click", downloadReport);
  $("#traceFilter").addEventListener("change", () => {
    state.traceLimit = 100;
    renderTrace();
  });
  $("#traceMore").addEventListener("click", () => {
    state.traceLimit += 100;
    renderTrace();
  });
}

document.addEventListener("DOMContentLoaded", () => {
  bindEvents();
  initializeSamples();
});
