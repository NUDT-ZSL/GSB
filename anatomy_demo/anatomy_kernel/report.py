"""Machine-readable JSON report and a classroom-friendly Markdown digest."""

import json
from pathlib import Path
from typing import Any

from .engine import Session


def build_report(session: Session, exit_code: int = 0) -> dict[str, Any]:
    hier = session.hier
    return {
        "tool": "anatomy-hierarchy-interactive-kernel",
        "format_version": 1,
        "seed": hier.seed,
        "hierarchy_version": hier.hierarchy_version,
        "hierarchy_source": hier.source_path,
        "config": {
            "viewpoint": list(hier.viewpoint),
            "sample_step": hier.sample_step,
            "conflict_threshold": hier.conflict_threshold,
        },
        "exit_code": exit_code,
        "final_version": session.version,
        "final_selection": session.selection,
        "final_clip": session.clip_result,
        "organ_count": len(hier.organs),
        "step_count": len(session.records),
        "error_count": len(session.errors),
        "errors": session.errors,
        "steps": session.records,
    }


def write_json_report(path: str | Path, report: dict[str, Any]) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False),
        encoding="utf-8",
    )
    return path


def _clip_line(clip: dict[str, Any] | None) -> str:
    if clip is None:
        return "剖切：未启用"
    head = f"剖切 {clip['target']} {clip['target_name']} @ {clip['plane']['equation']}"
    if clip["status"] == "hit":
        return (
            f"{head} => 命中：截面面积 {clip['section_area']:.4f}，"
            f"命中三角形 {clip['hit_triangle_count']} 个，"
            f"截面多边形 {len(clip['sections'])} 组"
        )
    return f"{head} => 未命中：{clip['reason']}（{clip['reason_code']}）"


def format_step_stdout(record: dict[str, Any]) -> str:
    """Compact per-operation summary printed to standard output."""
    version = record.get("version", 0)
    op = record.get("op", "?")
    lines: list[str] = []
    if not record.get("ok", True):
        err = record.get("error") or {}
        lines.append(
            f"[v{version}] 操作被拒绝 {op}: {err.get('code')} {err.get('message')}"
        )
        return "\n".join(lines)
    if op == "help":
        lines.append(f"[v{version}] 帮助:\n{record.get('info')}")
        return "\n".join(lines)
    if op == "snapshots":
        info = record.get("info", {})
        lines.append(
            f"[v{version}] 快照版本链: {info.get('versions')}（当前 v{info.get('current')}）"
        )
        return "\n".join(lines)
    if op == "quit":
        lines.append(f"[v{version}] 退出交互")
        return "\n".join(lines)

    lines.append(f"[v{version}] 操作 {op}")
    state_bits = []
    for state in record.get("states", []):
        if state["visible"]:
            mark = "显"
            source = ""
        else:
            mark = "隐"
            source = f"←{state['hidden_by']}"
        state_bits.append(
            f"{state['id']}:{mark}{source} α={state['opacity_effective']:.2f}"
        )
    lines.append("  状态表 " + "  ".join(state_bits))
    if record.get("selection"):
        lines.append(f"  选中: {record['selection']}")
    lines.append("  " + _clip_line(record.get("clip")))
    conflicts = record.get("conflicts", [])
    if conflicts:
        bits = [
            f"{c['occluder']}→{c['target']} 比={c['ratio']:.2f}({c['blocked']}/{c['sampled']})"
            for c in conflicts
        ]
        lines.append(f"  遮挡冲突 {len(conflicts)} 项: " + "；".join(bits))
    else:
        visible_pairs = [p for p in record.get("pairs", []) if p["ratio"] > 0]
        if visible_pairs:
            top = visible_pairs[0]
            lines.append(
                f"  遮挡对 {len(record.get('pairs', []))} 组，最高 "
                f"{top['occluder']}→{top['target']} ratio={top['ratio']:.2f}（未超阈值）"
            )
        else:
            lines.append("  遮挡对：同屏可见器官间无射线遮挡")
    suggestions = record.get("suggestions", [])
    if suggestions:
        for suggestion in suggestions[:4]:
            lines.append(
                f"  建议 {suggestion['id']} [{suggestion['kind']}] "
                f"(覆盖{suggestion['coverage']}): {suggestion['title']}"
            )
        if len(suggestions) > 4:
            lines.append(f"  …另有 {len(suggestions) - 4} 条建议见报告")
    else:
        lines.append("  调整建议：当前无冲突或剖切未命中，无需调整")
    recompute = record.get("recompute")
    if recompute:
        status = "一致" if recompute["match"] else "不一致"
        lines.append(
            f"  局部重算核对: {status}；受影响器官 {recompute['affected_organs']}；"
            f"受影响遮挡对 {recompute['affected_pairs']}"
        )
        if not recompute["match"]:
            lines.append(
                f"  !! 差异: state={recompute['state_diffs']} pair={recompute['pair_diffs']}"
            )
    return "\n".join(lines)


def write_markdown_report(path: str | Path, report: dict[str, Any]) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    hier_meta = report["config"]
    lines: list[str] = []
    lines.append("# 解剖层级交互演示报告")
    lines.append("")
    lines.append(
        f"- 固定种子: `{report['seed']}`；层级版本: `{report['hierarchy_version']}`"
    )
    lines.append(
        f"- 采样密度 step={hier_meta['sample_step']}；冲突阈值="
        f"{hier_meta['conflict_threshold']}；视点={hier_meta['viewpoint']}"
    )
    lines.append(
        f"- 操作步数: {report['step_count']}；业务错误: {report['error_count']}；"
        f"结束版本: v{report['final_version']}"
    )
    lines.append("")
    for index, step in enumerate(report["steps"], start=1):
        lines.append(f"## 步骤 {index} · v{step.get('version')} · `{step.get('op')}`")
        lines.append("")
        if not step.get("ok", True):
            err = step.get("error") or {}
            lines.append(f"- **拒绝**: `{err.get('code')}` {err.get('message')}")
            lines.append("")
            continue
        lines.append(f"- 输入: `{step.get('line', '')}`")
        lines.append("")
        lines.append("| 器官 | 名称 | 自身可见 | 有效可见 | 继承来源 | 自身α | 有效α |")
        lines.append("| --- | --- | --- | --- | --- | --- | --- |")
        for state in step.get("states", []):
            lines.append(
                f"| {state['id']} | {state['name']} | "
                f"{'是' if state['own_visible'] else '否'} | "
                f"{'是' if state['visible'] else '否'} | "
                f"{state['hidden_by'] or '—'} | "
                f"{state['opacity_own']:.2f} | {state['opacity_effective']:.3f} |"
            )
        lines.append("")
        clip = step.get("clip")
        if clip:
            if clip["status"] == "hit":
                lines.append(
                    f"- 剖切 `{clip['target']}`: **命中**，面积 "
                    f"{clip['section_area']}，命中三角形 {clip['hit_triangle_count']}"
                )
            else:
                lines.append(
                    f"- 剖切 `{clip['target']}`: **未命中** — {clip['reason']}"
                    f" (`{clip['reason_code']}`)"
                )
        conflicts = step.get("conflicts", [])
        if conflicts:
            lines.append("- 遮挡冲突清单:")
            for conflict in conflicts:
                lines.append(
                    f"  - `{conflict['occluder']}` → `{conflict['target']}` "
                    f"ratio={conflict['ratio']:.4f} "
                    f"({conflict['blocked']}/{conflict['sampled']})"
                )
        else:
            lines.append("- 遮挡冲突清单: 无")
        suggestions = step.get("suggestions", [])
        if suggestions:
            lines.append("- 调整建议:")
            for suggestion in suggestions:
                refs = ", ".join(suggestion["evidence_refs"])
                lines.append(
                    f"  - **{suggestion['id']}** [{suggestion['kind']}] "
                    f"{suggestion['title']}（依据: {refs}，覆盖面 {suggestion['coverage']}）"
                )
        recompute = step.get("recompute")
        if recompute:
            verdict = "全部一致" if recompute["match"] else "存在差异"
            lines.append(
                f"- 局部重算核对: {verdict}；受影响器官 "
                f"{', '.join(recompute['affected_organs']) or '无'}；"
                f"受影响遮挡对 {', '.join(recompute['affected_pairs']) or '无'}"
            )
        lines.append("")
    if report.get("errors"):
        lines.append("## 业务错误")
        lines.append("")
        for error in report["errors"]:
            err = error["error"]
            lines.append(
                f"- v{error['version']} 行 `{error['line']}` → "
                f"`{err['code']}` {err['message']}"
            )
        lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")
    return path
