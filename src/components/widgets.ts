import { h } from "../dom";
import type { ConstraintEntry, WindowRecord, WindowStatus } from "../data/types";

export function statusBadge(status: WindowStatus): HTMLElement {
  const modifier = status === "可排" ? "ok" : status === "窗口临近" ? "near" : "blocked";
  return h("span", { class: `status-badge status-badge--${modifier}`, text: status });
}

export function constraintTags(constraints: ConstraintEntry[]): HTMLElement {
  const wrap = h("div", { class: "constraint-tags" });
  for (const constraint of constraints) {
    const tone = constraint.pass ? "ok" : "bad";
    wrap.append(
      h(
        "span",
        {
          class: `tag tag--${tone}`,
          title: `${constraint.label}：${constraint.requirement}（${constraint.pass ? "满足" : "超限"}）`,
          text: `${constraint.label} ${constraint.requirement}`,
        },
      ),
    );
  }
  return wrap;
}

export function detailGrid(record: WindowRecord | null): HTMLElement {
  if (!record) {
    return h("div", { class: "detail-empty", text: "选择一个观测窗口后，此处显示窗口约束与目标明细。" });
  }
  const grid = h("div", { class: "detail-grid", dataset: { selectedId: record.id } });
  const rows: Array<[string, string, boolean?]> = [
    ["窗口", `${record.id} · ${record.startLabel}–${record.endLabel}（${record.durationMin} 分钟）`, true],
    ["目标", `${record.target.name}（${record.target.catalog}）`],
    ["坐标", `${record.target.ra} / ${record.target.dec}`, true],
    ["星等类型", `${record.target.mag} mag · ${record.target.type} · ${record.target.constellation}`],
    ["仪器", record.instrument],
    ["优先级状态", `${record.priority} · ${record.status}`],
    ["约束", record.constraints.map((c) => `${c.label}${c.requirement}`).join("；")],
  ];
  for (const [label, value, mono] of rows) {
    grid.append(h("dt", { text: label }));
    grid.append(h("dd", { class: mono ? "mono" : undefined, text: value }));
  }
  return grid;
}

export function formatCoords(target: WindowRecord["target"]): string {
  return `${target.ra} ${target.dec}`;
}

export function timeCell(record: WindowRecord): HTMLElement {
  return h(
    "td",
    { dataset: { field: "time" } },
    h("span", { class: "cell-time", text: `${record.startLabel}–${record.endLabel}` }),
    h("small", { text: `${record.durationMin} 分钟 · ${record.date.slice(5)}` }),
  );
}

export function targetCell(record: WindowRecord): HTMLElement {
  return h(
    "td",
    { class: "cell-target", dataset: { field: "target" } },
    h("strong", { text: record.target.name }),
    h("span", { text: `${record.target.id} · ${record.target.catalog} · ${record.target.constellation}` }),
  );
}
