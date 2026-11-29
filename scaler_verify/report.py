"""Verification report assembly: annotation alignment and summaries."""

from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Optional

from .engine import ReplayResult
from .model import ScalingPolicy


def load_annotations(path: str) -> List[Dict[str, Any]]:
    if not os.path.exists(path):
        return []
    with open(path, "r", encoding="utf-8") as fh:
        doc = json.load(fh)
    return doc.get("key_ticks", [])


def align_annotations(result: ReplayResult,
                      annotations: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Align key-tick decisions against independent human annotations."""
    decisions = {(d.tick, d.service): d for d in result.decisions}
    aligned: List[Dict[str, Any]] = []
    diffs: List[Dict[str, Any]] = []
    skipped = 0
    for ann in annotations:
        key = (ann["tick"], ann["service"])
        if ann["tick"] > result.last_complete_tick:
            skipped += 1
            continue
        dec = decisions.get(key)
        if dec is None:
            diffs.append({"tick": ann["tick"], "service": ann["service"],
                          "issue": "decision missing from replay",
                          "expected": ann})
            continue
        mismatches = {}
        if "expected_direction" in ann and dec.direction != ann[
                "expected_direction"]:
            mismatches["direction"] = {
                "expected": ann["expected_direction"], "actual": dec.direction}
        if "expected_after" in ann and dec.after != ann["expected_after"]:
            mismatches["after"] = {
                "expected": ann["expected_after"], "actual": dec.after}
        if "expected_suppressed" in ann and dec.suppressed != ann[
                "expected_suppressed"]:
            mismatches["suppressed"] = {
                "expected": ann["expected_suppressed"],
                "actual": dec.suppressed}
        record = {
            "tick": ann["tick"],
            "service": ann["service"],
            "note": ann.get("note", ""),
            "actual": {"direction": dec.direction, "after": dec.after,
                       "suppressed": dec.suppressed},
        }
        if mismatches:
            record["mismatches"] = mismatches
            diffs.append(record)
        else:
            aligned.append(record)
    return {
        "total_annotations": len(annotations),
        "aligned": len(aligned),
        "skipped_beyond_last_complete_tick": skipped,
        "diff_count": len(diffs),
        "aligned_records": aligned,
        "diffs": diffs,
    }


def build_report(policies: Dict[str, ScalingPolicy],
                 result: ReplayResult,
                 comparison: Optional[Dict[str, Any]],
                 annotation_check: Dict[str, Any],
                 snapshot_version: str,
                 service_summary: List[Dict[str, Any]],
                 resume_info: Optional[Dict[str, Any]] = None,
                 metric_inheritance: Optional[List[Dict[str, Any]]] = None
                 ) -> Dict[str, Any]:
    return {
        "report": "autoscaler-verification",
        "snapshot_version": snapshot_version,
        "resume": resume_info,
        "metric_inheritance": metric_inheritance or [],
        "normalization": {
            svc: {
                "source_file": p.source_file,
                "schema_version": p.schema_version,
                "model": {
                    "min_replicas": p.min_replicas,
                    "max_replicas": p.max_replicas,
                    "metric_name": p.metric_name,
                    "threshold": p.threshold,
                    "rounding": p.rounding,
                    "cooldown_up_ticks": p.cooldown_up_ticks,
                    "cooldown_down_ticks": p.cooldown_down_ticks,
                    "max_step_up": p.max_step_up,
                    "max_step_down": p.max_step_down,
                    "protected": p.protected,
                    "min_alive": p.min_alive,
                },
                "provenance": p.provenance_dict(),
            }
            for svc, p in sorted(policies.items())
        },
        "decisions": [d.to_dict() for d in result.decisions],
        "protections": [p.to_dict() for p in result.protections],
        "incremental_comparison": comparison,
        "annotation_alignment": annotation_check,
        "service_summary": service_summary,
        "last_complete_tick": result.last_complete_tick,
    }


def render_summary(report: Dict[str, Any]) -> str:
    lines: List[str] = []
    lines.append(f"核验快照版本: {report['snapshot_version']}")
    lines.append(f"最后完整时刻: {report['last_complete_tick']}")
    if report.get("resume"):
        lines.append(f"续算: 自快照 {report['resume']['from_version']} 的时刻 "
                     f"{report['resume']['from_tick']} 之后继续")
    lines.append("")
    lines.append("归一化模型:")
    for svc, info in report["normalization"].items():
        m = info["model"]
        prot = (f", 库存扣减保护 min_alive={m['min_alive']}"
                if m["protected"] else "")
        lines.append(
            f"  [{svc}] 来源 {info['source_file']} "
            f"(schema {info['schema_version']}): "
            f"副本 [{m['min_replicas']},{m['max_replicas']}], "
            f"指标 {m['metric_name']} 阈值 {m['threshold']}, "
            f"取整 {m['rounding']}, 冷却 上{m['cooldown_up_ticks']}/"
            f"下{m['cooldown_down_ticks']}, 步长 上{m['max_step_up']}/"
            f"下{m['max_step_down']}" + prot)
    lines.append("")
    lines.append("服务汇总 (扩容/收缩/保护抑制):")
    for row in report["service_summary"]:
        lines.append(f"  [{row['service']}] 扩容 {row['scale_ups']} 次, "
                     f"收缩 {row['scale_downs']} 次, "
                     f"保护抑制 {row['protection_suppressions']} 次")
    suppressed = [d for d in report["decisions"] if d["suppressed"]]
    lines.append("")
    lines.append(f"冷却抑制记录: {len(suppressed)} 条")
    for d in suppressed[:10]:
        lines.append(f"  tick {d['tick']} [{d['service']}] "
                     f"{d['direction']}: {d['suppress_reason']}")
    prot = report["protections"]
    if prot:
        bad = [p for p in prot if not p["capacity_satisfied"]]
        lines.append("")
        lines.append(f"库存扣减副本保护清单: {len(prot)} 条, "
                     f"容量不足 {len(bad)} 条")
        for p in bad[:10]:
            lines.append(f"  tick {p['tick']} [{p['service']}] 副本 "
                         f"{p['replicas']} 容量 {p['capacity']} < 需求 "
                         f"{p['demand']}, 缺口 {p['capacity_gap']}")
    comp = report.get("incremental_comparison")
    if comp:
        lines.append("")
        if comp.get("consistent"):
            lines.append(f"增量/全量比对一致: {comp['confirmation']}")
        else:
            lines.append(f"增量/全量比对不一致: 首个差异时刻 "
                         f"{comp['first_mismatch_tick']} "
                         f"服务 {comp['service']}")
    align = report["annotation_alignment"]
    lines.append("")
    lines.append(f"人工标注对齐: {align['aligned']}/"
                 f"{align['total_annotations']} 一致, "
                 f"偏差 {align['diff_count']} 条, "
                 f"跳过(超出最后完整时刻) "
                 f"{align['skipped_beyond_last_complete_tick']} 条")
    for diff in align["diffs"][:10]:
        detail = json.dumps(diff.get("mismatches", diff), ensure_ascii=False)
        lines.append(f"  偏差 tick {diff['tick']} "
                     f"[{diff['service']}]: {detail}")
    return "\n".join(lines) + "\n"
