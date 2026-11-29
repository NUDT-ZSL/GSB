"""Local static diagnostic view built from the same kernel result objects."""

from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any

from .incremental import IncrementalRunner
from .kernel import DesignKernel
from .model import Project
from .session import DesignSession
from .util import canonical_json, sha256_json


def build_diagnostic_bundle(project: Project | dict[str, Any]) -> dict[str, Any]:
    parsed = project if isinstance(project, Project) else Project.from_dict(project)
    kernel = DesignKernel(parsed)
    snapshots = kernel.replay()
    runner = IncrementalRunner(parsed)
    revisions = [
        runner.run_revision(revision["id"])
        for revision in parsed.revisions
    ]

    undo_results = []
    for scenario in parsed.undo_scenarios:
        session = DesignSession(parsed)
        session.run_sequence()
        result = None
        for _ in range(scenario["undo_steps"]):
            result = session.undo()
        undo_results.append(
            {
                "scenario": scenario,
                "result": result,
            }
        )

    failure_counts: dict[str, int] = {}
    for snapshot in snapshots:
        for code in snapshot["design_failure_codes"]:
            failure_counts[code] = failure_counts.get(code, 0) + 1
    bundle = {
        "view_version": "1.0",
        "project_id": parsed.data["project_id"],
        "seed": parsed.data["seed"],
        "source_project_sha256": sha256_json(parsed.data),
        "summary": {
            "step_count": len(snapshots),
            "design_pass_count": sum(
                1 for snapshot in snapshots if snapshot["design_status"] == "PASS"
            ),
            "design_fail_count": sum(
                1 for snapshot in snapshots if snapshot["design_status"] == "FAIL"
            ),
            "operation_rejected_count": sum(
                1
                for snapshot in snapshots
                if snapshot["operation_status"] == "REJECTED"
            ),
            "failure_counts": failure_counts,
            "revision_count": len(revisions),
            "revision_consistent_count": sum(
                1 for revision in revisions if revision["consistent"]
            ),
            "undo_count": len(undo_results),
            "undo_consistent_count": sum(
                1
                for item in undo_results
                if item["result"] and item["result"]["consistent"]
            ),
        },
        "steps": snapshots,
        "revisions": revisions,
        "undo": undo_results,
    }
    bundle["bundle_sha256"] = sha256_json(bundle)
    return bundle


def write_diagnostic_html(
    project: Project | dict[str, Any],
    output_path: Path,
) -> Path:
    bundle = build_diagnostic_bundle(project)
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(render_html(bundle), encoding="utf-8")
    return output_path


def render_html(bundle: dict[str, Any]) -> str:
    summary = bundle["summary"]
    failure_summary = "、".join(
        f"{html.escape(code)} × {count}"
        for code, count in sorted(summary["failure_counts"].items())
    ) or "无"
    raw_json = json.dumps(bundle, ensure_ascii=False, indent=2).replace(
        "</script>",
        "<\\/script>",
    )
    parts = [
        "<!doctype html>",
        '<html lang="zh-CN">',
        "<head>",
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        "<title>可摘局部义齿设计推演诊断</title>",
        "<style>",
        _CSS,
        "</style>",
        "</head>",
        "<body>",
        '<main class="page">',
        "<header>",
        "<h1>可摘局部义齿设计推演诊断</h1>",
        '<p class="subtitle">固定种子工程 · 逐步骤规则裁决 · 失败归因 · 增量/全量并排核对</p>',
        '<div class="meta">',
        f"<span>工程 <b>{html.escape(bundle['project_id'])}</b></span>",
        f"<span>种子 <b>{bundle['seed']}</b></span>",
        f"<span>内核数据 SHA-256 <code>{html.escape(bundle['source_project_sha256'][:16])}…</code></span>",
        "</div>",
        "</header>",
        '<section class="overview">',
        _metric_card("步骤", str(summary["step_count"]), "原始操作序列"),
        _metric_card("设计通过", str(summary["design_pass_count"]), "PASS"),
        _metric_card("设计失败", str(summary["design_fail_count"]), "FAIL"),
        _metric_card(
            "增量一致",
            f"{summary['revision_consistent_count']}/{summary['revision_count']}",
            "修订结果与全量逐部件比对",
        ),
        _metric_card(
            "撤销一致",
            f"{summary['undo_consistent_count']}/{summary['undo_count']}",
            "恢复快照与全序列回放",
        ),
        "</section>",
        '<p class="failure-summary">失败分布：' + failure_summary + "</p>",
        '<nav class="toc">',
        '<a href="#steps">逐步骤</a>',
        '<a href="#revisions">修订并列</a>',
        '<a href="#undo">撤销复核</a>',
        '<a href="#raw">原始内核数据</a>',
        "</nav>",
        '<section id="steps">',
        "<h2>逐步骤推演</h2>",
    ]
    for snapshot in bundle["steps"]:
        parts.append(_render_step(snapshot))
    parts.extend(["</section>", '<section id="revisions">', "<h2>修订增量 vs 全量重算</h2>"])
    for revision in bundle["revisions"]:
        parts.append(_render_revision(revision))
    parts.extend(["</section>", '<section id="undo">', "<h2>撤销复核</h2>"])
    for item in bundle["undo"]:
        parts.append(_render_undo(item))
    parts.extend(
        [
            "</section>",
            '<section id="raw">',
            "<h2>原始内核数据</h2>",
            '<p class="hint">以下 JSON 与页面表格来自同一 <code>build_diagnostic_bundle</code> 结果，未调用外部服务。</p>',
            '<details><summary>展开 / 收起完整数据</summary>',
            f'<pre class="raw-json">{html.escape(raw_json)}</pre>',
            "</details>",
            "</section>",
            '<footer>本机静态诊断视图 · 数据源 SHA-256 '
            f"<code>{html.escape(bundle['bundle_sha256'])}</code></footer>",
            "</main>",
            "</body>",
            "</html>",
        ]
    )
    return "\n".join(parts) + "\n"


def _metric_card(label: str, value: str, note: str) -> str:
    return (
        '<div class="metric">'
        f'<span class="metric-label">{html.escape(label)}</span>'
        f'<strong>{html.escape(value)}</strong>'
        f'<span class="metric-note">{html.escape(note)}</span>'
        "</div>"
    )


def _badge(status: str, label_zh: str | None = None) -> str:
    css = "pass" if status == "PASS" else "fail"
    if status in {"NOT_APPLICABLE", "OPERATION_REJECTED"}:
        css = "neutral"
    text = label_zh or status
    return (
        f'<span class="badge {css}">{html.escape(status)} · '
        f"{html.escape(text)}</span>"
    )


def _render_step(snapshot: dict[str, Any]) -> str:
    step = snapshot["step"]
    operation = snapshot["operation"]
    design_status = snapshot["design_status"]
    open_attr = " open" if design_status == "FAIL" or snapshot["operation_status"] == "REJECTED" else ""
    parts = [
        f'<details class="step-card"{open_attr}>',
        "<summary>",
        f'<span class="step-no">STEP {step:02d}</span>',
        f"<code>{html.escape(operation['id'])}</code>",
        f"<span>{html.escape(operation['kind'])}</span>",
        _badge(snapshot["status"], snapshot["primary_label_zh"]),
        f'<span class="summary-text">设计：{html.escape(design_status)} · '
        f'规则：{html.escape(snapshot["design_primary_label"])}</span>',
        "</summary>",
        '<div class="card-body">',
        '<div class="grid-two">',
        '<div class="panel">',
        "<h3>操作参数</h3>",
        f"<pre>{html.escape(json.dumps(operation, ensure_ascii=False, indent=2))}</pre>",
        f'<p class="small">状态哈希 <code>{html.escape(snapshot["state_hash"])}</code></p>',
        f'<p class="small">快照哈希 <code>{html.escape(snapshot["snapshot_hash"])}</code></p>',
        "</div>",
        '<div class="panel">',
        "<h3>失败分摊</h3>",
        _render_deviation(snapshot["deviation"]),
    ]
    if snapshot["operation_failure"]:
        parts.append(
            '<div class="alert">'
            "<b>操作被拒绝</b><br>"
            f'<code>{html.escape(snapshot["operation_failure"]["code"])}</code> '
            f'@ <code>{html.escape(snapshot["operation_failure"]["path"])}</code><br>'
            f'{html.escape(snapshot["operation_failure"]["message"])}'
            "</div>"
        )
    parts.extend(
        [
            "</div>",
            "</div>",
            "<h3>逐基牙测量</h3>",
            _render_teeth(snapshot["teeth"]),
            "<h3>逐部件裁决</h3>",
            _render_components(snapshot["components"]),
            "<h3>可调整量与修复区间</h3>",
            _render_feasible(snapshot["feasible_adjustments"]),
            "</div>",
            "</details>",
        ]
    )
    return "\n".join(parts)


def _render_deviation(deviation: dict[str, Any]) -> str:
    rows = [
        ("倒凹深度缺口", deviation["undercut_shortfall_um"], "µm"),
        ("干涉超出量", deviation["interference_excess_um"], "µm"),
        ("固位力超上限", deviation["retention_above_max_mn"], "mN"),
        ("固位力低于下限", deviation["retention_below_min_mn"], "mN"),
    ]
    return (
        '<table class="compact"><thead><tr><th>项目</th><th>值</th></tr></thead><tbody>'
        + "".join(
            f"<tr><td>{html.escape(label)}</td><td class=\"num\">{value} {unit}</td></tr>"
            for label, value, unit in rows
        )
        + "</tbody></table>"
    )


def _render_teeth(teeth: list[dict[str, Any]]) -> str:
    rows = []
    for tooth in teeth:
        rows.append(
            "<tr>"
            f"<td>{html.escape(tooth['tooth_id'])}</td>"
            f"<td class=\"num\">{tooth['undercut_depth_um']} µm</td>"
            f"<td class=\"num\">{tooth['axial_convergence_deg']}°</td>"
            f"<td>{html.escape(tooth['governing_aspect'])}</td>"
            f"<td class=\"num\">{tooth['height_of_contour_um']} µm</td>"
            f"<td>{tooth['preparation']['axial_reduction_um']} µm / "
            f"{tooth['preparation']['convergence_delta_deg']}°</td>"
            "</tr>"
        )
    return (
        '<div class="table-wrap"><table><thead><tr>'
        "<th>基牙</th><th>倒凹深度</th><th>轴面聚合度</th><th>控制轴面</th>"
        "<th>高度轮廓</th><th>预备量 / 聚合度增量</th>"
        "</tr></thead><tbody>"
        + "".join(rows)
        + "</tbody></table></div>"
    )


def _render_components(components: list[dict[str, Any]]) -> str:
    rows = []
    for component in components:
        retention = (
            f"{component['retention_force_mn']} mN"
            if component["retention_force_mn"] is not None
            else "—"
        )
        interference = (
            f"{component['interference_um']} µm"
            if component["interference_um"] is not None
            else "—"
        )
        rule_id = component["rule"]["selected_rule_id"] if component["rule"] else "—"
        conflict = (
            "是"
            if component["rule"] and len(component["rule"]["matching_rule_ids"]) > 1
            else "否"
        )
        failure = ", ".join(component["failure_codes"]) or "—"
        rows.append(
            "<tr>"
            f"<td><code>{html.escape(component['component_id'])}</code></td>"
            f"<td>{html.escape(component['kind'])}</td>"
            f"<td>{html.escape(component['tooth_id'])}</td>"
            f"<td class=\"num\">{retention}</td>"
            f"<td class=\"num\">{interference}</td>"
            f"<td>{_badge(component['status'], component['primary_label_zh'])}</td>"
            f"<td>{html.escape(failure)}</td>"
            f"<td><code>{html.escape(rule_id)}</code><br><span class=\"small\">冲突：{conflict}</span></td>"
            "</tr>"
        )
    return (
        '<div class="table-wrap"><table><thead><tr>'
        "<th>部件</th><th>类型</th><th>基牙</th><th>固位力</th><th>干涉量</th>"
        "<th>判定</th><th>归因</th><th>采用规则</th>"
        "</tr></thead><tbody>"
        + "".join(rows)
        + "</tbody></table></div>"
    )


def _render_feasible(feasible: dict[str, Any]) -> str:
    if not feasible.get("required"):
        return '<p class="ok">当前步骤已通过，无需修复区间。</p>'
    parts = ['<div class="grid-two"><div class="panel"><h3>目标区间</h3>']
    targets = feasible.get("target_intervals", {})
    if targets:
        parts.append("<ul>")
        for component_id, values in sorted(targets.items()):
            for metric, intervals in values.items():
                rendered = intervals
                if isinstance(intervals, list) and intervals and isinstance(intervals[0], dict):
                    rendered = ", ".join(
                        f"{item['min']}–{item['max']}" for item in intervals
                    )
                elif isinstance(intervals, list):
                    rendered = "–".join(str(item) for item in intervals)
                parts.append(
                    f"<li><code>{html.escape(component_id)}</code> "
                    f"{html.escape(metric)}: {html.escape(str(rendered))}</li>"
                )
        parts.append("</ul>")
    else:
        parts.append("<p>—</p>")
    parts.append("</div><div class=\"panel\"><h3>联合修复方案</h3>")
    plan = feasible.get("joint_plan")
    if plan:
        parts.append("<ul>")
        for adjustment in plan["adjustments"]:
            parts.append(
                "<li>"
                f"<code>{html.escape(adjustment['parameter'])}</code> "
                f"∈ [{adjustment['interval'][0]}, {adjustment['interval'][1]}] "
                f"{html.escape(adjustment['unit'])} "
                f"（{html.escape(','.join(adjustment['resolves_failure_codes']))}）"
                "</li>"
            )
        parts.append("</ul>")
        verified = "通过" if plan["verification_passed"] else "未通过"
        parts.append(
            f'<p class="{"ok" if plan["verification_passed"] else "bad"}">'
            f"端点/中点复核：{verified}</p>"
        )
        parts.append(f'<p class="hint">{html.escape(plan["guarantee"])}</p>')
    else:
        parts.append('<p class="bad">当前参数轴下不存在经复核的联合修复方案。</p>')
    parts.append("</div></div>")
    if feasible.get("blocked"):
        parts.append("<h3>阻塞项</h3><ul>")
        for item in feasible["blocked"]:
            parts.append(
                f"<li><code>{html.escape(item['component_id'])}</code>: "
                f"{html.escape(item['message'])}</li>"
            )
        parts.append("</ul>")
    return "\n".join(parts)


def _render_revision(revision: dict[str, Any]) -> str:
    open_attr = " open" if not revision["consistent"] else ""
    parts = [
        f'<details class="revision-card"{open_attr}>',
        "<summary>",
        f'<span class="step-no">{html.escape(revision["revision_id"])}</span>',
        _badge(
            "PASS" if revision["consistent"] else "FAIL",
            "增量一致" if revision["consistent"] else "存在差异",
        ),
        f'<span class="summary-text">修订步骤 {revision["at_step"]} · '
        f'复用前缀 {revision["reused_prefix_steps"]} 步</span>',
        "</summary>",
        '<div class="card-body">',
        "<h3>受影响依赖闭包</h3>",
        '<p>部件：'
        + ", ".join(
            f"<code>{html.escape(item)}</code>"
            for item in revision["affected_components"]
        )
        + "</p>",
        '<p>基牙：'
        + ", ".join(
            f"<code>{html.escape(item)}</code>"
            for item in revision["affected_teeth"]
        )
        + "</p>",
        f'<p class="small">{html.escape(revision["consistency_report"]["message"])}；'
        f'差异字段数 {revision["consistency_report"]["difference_count"]}</p>',
    ]
    for item in revision["steps"]:
        comparison = item["comparison"]
        parts.append(
            f'<h3>STEP {item["step"]:02d} 增量 / 全量差异位置 '
            f'<span class="badge {"pass" if comparison["metrics_consistent"] else "fail"}">'
            f'{"一致" if comparison["metrics_consistent"] else "不一致"}</span></h3>'
        )
        parts.append(_render_revision_comparison(comparison))
        if comparison["differences"]:
            parts.append('<div class="alert"><b>差异位置</b><ul>')
            for difference in comparison["differences"]:
                parts.append(
                    f"<li><code>{html.escape(difference['path'])}</code> "
                    f"增量={html.escape(str(difference['incremental']))} / "
                    f"全量={html.escape(str(difference['full']))}</li>"
                )
            parts.append("</ul></div>")
    parts.extend(["</div>", "</details>"])
    return "\n".join(parts)


def _render_revision_comparison(comparison: dict[str, Any]) -> str:
    rows = []
    for component in comparison["components"]:
        fields = component["fields"]
        retention = fields["retention_force_mn"]
        interference = fields["interference_um"]
        status = fields["status"]
        label = fields["primary_label"]
        diff_mark = (
            '<span class="badge pass">一致</span>'
            if component["consistent"]
            else '<span class="badge fail">差异</span>'
        )
        rows.append(
            "<tr>"
            f"<td><code>{html.escape(component['component_id'])}</code></td>"
            f"<td class=\"num\">{html.escape(str(retention['incremental']))}</td>"
            f"<td class=\"num\">{html.escape(str(retention['full']))}</td>"
            f"<td class=\"num\">{html.escape(str(interference['incremental']))}</td>"
            f"<td class=\"num\">{html.escape(str(interference['full']))}</td>"
            f"<td>{html.escape(str(status['incremental']))} / "
            f"{html.escape(str(status['full']))}</td>"
            f"<td>{html.escape(str(label['incremental']))} / "
            f"{html.escape(str(label['full']))}</td>"
            f"<td>{diff_mark}</td>"
            "</tr>"
        )
    return (
        '<div class="table-wrap"><table><thead><tr>'
        "<th>部件</th><th>增量固位力</th><th>全量固位力</th>"
        "<th>增量干涉</th><th>全量干涉</th><th>增量/全量判定</th>"
        "<th>增量/全量归因</th><th>比对</th>"
        "</tr></thead><tbody>"
        + "".join(rows)
        + "</tbody></table></div>"
    )


def _render_undo(item: dict[str, Any]) -> str:
    scenario = item["scenario"]
    result = item["result"] or {}
    parts = [
        '<article class="undo-card">',
        f'<h3>{html.escape(scenario["id"])}</h3>',
        f'<p>{html.escape(scenario.get("description", ""))}</p>',
        '<div class="meta">',
        _badge(
            "PASS" if result.get("consistent") else "FAIL",
            "撤销复核一致" if result.get("consistent") else "撤销复核异常",
        ),
        f'<span>状态：<code>{html.escape(str(result.get("status")))}</code></span>',
        f'<span>恢复步骤：<b>{result.get("restored_step", "—")}</b></span>',
        "</div>",
    ]
    if result.get("inconsistent_fields"):
        parts.append('<div class="alert"><b>不一致字段（未静默覆盖）</b><ul>')
        for difference in result["inconsistent_fields"]:
            parts.append(
                f"<li><code>{html.escape(difference['path'])}</code> "
                f"left={html.escape(str(difference.get('left')))} "
                f"right={html.escape(str(difference.get('right')))}</li>"
            )
        parts.append("</ul></div>")
    recheck = result.get("incremental_recheck") or {}
    parts.append(
        f'<p>增量复核：{html.escape(str(recheck.get("consistent")))}；'
        "重算部件："
        + ", ".join(
            f"<code>{html.escape(component_id)}</code>"
            for component_id in recheck.get("recomputed_component_ids", [])
        )
        + "</p>"
    )
    parts.append("</article>")
    return "\n".join(parts)


_CSS = """
:root { color-scheme: light; --ink:#18212b; --muted:#5d6a78; --line:#d9e1e8;
  --bg:#f4f7f9; --panel:#fff; --accent:#0e7490; --fail:#b42318; --pass:#18794e; }
* { box-sizing:border-box; }
body { margin:0; background:var(--bg); color:var(--ink);
  font:14px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI","Noto Sans SC",sans-serif; }
.page { max-width:1440px; margin:0 auto; padding:30px 22px 60px; }
header { padding:10px 0 22px; border-bottom:2px solid var(--ink); }
h1 { font-size:30px; margin:0 0 6px; letter-spacing:.02em; }
h2 { font-size:22px; margin:34px 0 14px; }
h3 { font-size:15px; margin:18px 0 8px; }
.subtitle, .hint, .small { color:var(--muted); }
.meta { display:flex; flex-wrap:wrap; gap:10px 22px; color:var(--muted); margin-top:10px; }
code { background:#eef3f6; border-radius:4px; padding:1px 5px; overflow-wrap:anywhere; }
.overview { display:grid; grid-template-columns:repeat(5,minmax(140px,1fr)); gap:12px; margin:20px 0; }
.metric { background:var(--panel); border:1px solid var(--line); padding:14px; border-radius:10px;
  box-shadow:0 1px 2px #00000008; }
.metric-label,.metric-note { display:block; color:var(--muted); font-size:12px; }
.metric strong { display:block; font-size:25px; margin:5px 0; }
.failure-summary { background:#fff7ed; border-left:4px solid #d97706; padding:9px 12px; }
.toc { display:flex; gap:10px; flex-wrap:wrap; margin:18px 0; }
.toc a { color:var(--accent); text-decoration:none; background:#fff; border:1px solid var(--line);
  padding:6px 10px; border-radius:99px; }
.step-card,.revision-card,.undo-card { background:var(--panel); border:1px solid var(--line);
  border-radius:10px; margin:12px 0; box-shadow:0 1px 3px #00000008; }
.step-card>summary,.revision-card>summary { cursor:pointer; padding:13px 16px; display:flex;
  align-items:center; gap:10px; flex-wrap:wrap; list-style:none; }
.step-card>summary::-webkit-details-marker,.revision-card>summary::-webkit-details-marker { display:none; }
.step-no { font-weight:800; color:var(--accent); letter-spacing:.05em; }
.summary-text { color:var(--muted); margin-left:auto; }
.card-body { border-top:1px solid var(--line); padding:4px 16px 18px; }
.badge { display:inline-block; border-radius:99px; padding:2px 8px; font-size:12px; font-weight:700; }
.badge.pass { color:var(--pass); background:#e8f5ee; }
.badge.fail { color:var(--fail); background:#fdecea; }
.badge.neutral { color:#475467; background:#eef2f5; }
.grid-two { display:grid; grid-template-columns:1fr 1fr; gap:14px; }
.panel { border:1px solid var(--line); border-radius:8px; padding:2px 12px 10px; background:#fbfcfd; }
pre { background:#111827; color:#e5e7eb; padding:12px; border-radius:8px; overflow:auto;
  font-size:12px; }
pre.raw-json { max-height:620px; }
.table-wrap { overflow:auto; border:1px solid var(--line); border-radius:8px; }
table { width:100%; border-collapse:collapse; background:#fff; }
th,td { text-align:left; padding:7px 9px; border-bottom:1px solid var(--line); vertical-align:top; }
th { background:#eef3f6; font-size:12px; white-space:nowrap; }
tr:last-child td { border-bottom:0; }
.num { text-align:right; font-variant-numeric:tabular-nums; white-space:nowrap; }
.compact { max-width:420px; }
.alert { background:#fff1f0; border-left:4px solid var(--fail); padding:8px 12px; margin:10px 0; }
.ok { color:var(--pass); }
.bad { color:var(--fail); }
.undo-card { padding:12px 16px; }
footer { margin-top:36px; padding-top:14px; border-top:1px solid var(--line); color:var(--muted);
  font-size:12px; overflow-wrap:anywhere; }
@media (max-width:900px) {
  .overview { grid-template-columns:repeat(2,minmax(130px,1fr)); }
  .grid-two { grid-template-columns:1fr; }
  .summary-text { margin-left:0; width:100%; }
}
"""
