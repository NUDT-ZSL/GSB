"""逐段码率分配与质量诊断视图：构建行、条件/达标筛选、CSV/JSON 落盘。

查询 CLI 与验收脚本都通过 ``filter_rows`` / ``build_view_rows`` 取数，
保证查询结果与 ``segment_records.json`` / ``accounts_recommended.json`` 一致。
"""
from __future__ import annotations

import csv
import json
from typing import Any, Dict, List, Optional

from . import config as C


VIEW_COLUMNS = [
    "segment_id", "condition", "duration_s", "budget_total_bits",
    "allocated_bits", "base_allocated_bits", "budget_occupancy_pct",
    "quality_score", "quality_score_base", "quality_floor",
    "passed", "passed_base", "primary_cause_base",
    "perceptual_entropy_bits", "complexity_index", "cap_q",
    "sensitive_delta_bits", "quality_score_after_smooth",
    "quality_score_after_realloc",
]


def build_view_rows(records: Dict[str, Dict[str, Any]],
                    budget: int) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for sid in sorted(records):
        rec = records[sid]
        al = rec["allocation"]
        qb = rec["quality_base"]
        sens = rec["sensitive"]
        q_after = sens["quality_after"]
        q_rec = sens["codec_recommended"]["quality"]
        final = rec["final_view"]
        attr = qb.get("attribution", {}) or {}
        rows.append({
            "segment_id": sid,
            "condition": rec["condition"],
            "condition_original": rec.get("condition_original", rec["condition"]),
            "duration_s": rec["duration_s"],
            "budget_total_bits": int(budget),
            "allocated_bits": int(final["allocated_bits"]),
            "base_allocated_bits": int(al["segment_allocated_bits"]),
            "budget_occupancy_pct": round(100.0 * final["allocated_bits"] / budget, 3),
            "budget_occupancy_base_pct": round(100.0 * al["segment_allocated_bits"] / budget, 3),
            "quality_score": float(final["quality_score"]),
            "quality_score_base": float(qb["quality_score"]),
            "quality_score_after_smooth": float(q_after["quality_score"]),
            "quality_score_after_realloc": float(q_rec["quality_score"]),
            "quality_floor": float(rec["quality_floor"]),
            "passed": bool(final["passed"]),
            "passed_base": bool(qb["passed"]),
            "primary_cause_base": attr.get("primary_cause"),
            "attribution_evidence": attr.get("evidence", {}),
            "perceptual_entropy_bits": rec["psycho"]["perceptual_entropy_bits"],
            "complexity_index": rec["psycho"]["complexity_index"],
            "cap_q": rec["cap_q"],
            "sensitive_delta_bits": int(sens["delta_bits_vs_base"]),
            "reallocation_within_budget": bool(
                sens["reallocation"]["within_segment_budget"]),
            "rationale": sens["reallocation"]["rationale"],
        })
    return rows


def filter_rows(rows: List[Dict[str, Any]],
                condition: Optional[str] = None,
                passed: Optional[bool] = None,
                stage: str = "final") -> List[Dict[str, Any]]:
    """按条件标签与达标状态筛选。stage='final' 用建议后评分，'base' 用基线。"""
    out = rows
    if condition and condition not in ("all", "*", ""):
        out = [r for r in out if r["condition"] == condition]
    if passed is not None:
        key = "passed_base" if stage == "base" else "passed"
        out = [r for r in out if bool(r[key]) == bool(passed)]
    return out


def condition_summary(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    groups: Dict[str, List[Dict[str, Any]]] = {}
    for r in rows:
        groups.setdefault(r["condition"], []).append(r)
    total_bits = sum(r["allocated_bits"] for r in rows) or 1
    summary = {}
    for cond, rs in groups.items():
        bits = sum(r["allocated_bits"] for r in rs)
        base_bits = sum(r["base_allocated_bits"] for r in rs)
        fail_final = sum(1 for r in rs if not r["passed"])
        fail_base = sum(1 for r in rs if not r["passed_base"])
        surcharge = sum(r["sensitive_delta_bits"] for r in rs)
        summary[cond] = {
            "n_segments": len(rs),
            "allocated_bits": int(bits),
            "bits_share_pct": round(100.0 * bits / total_bits, 2),
            "base_allocated_bits": int(base_bits),
            "avg_quality_final": round(float(np_mean([r["quality_score"] for r in rs])), 4),
            "avg_quality_base": round(float(np_mean([r["quality_score_base"] for r in rs])), 4),
            "final_fail_count": int(fail_final),
            "base_fail_count": int(fail_base),
            "sensitive_surcharge_bits": int(surcharge),
            "segments": [r["segment_id"] for r in rs],
            # 预算压力指数：码率占用为主，叠加达标失败与敏感增码负担
            "pressure_index": round(
                100.0 * bits / total_bits
                + 15.0 * fail_base
                + 0.00002 * surcharge, 3),
        }
    pressure_cond = max(summary, key=lambda k: (summary[k]["pressure_index"], k))
    risk_cond = max(summary, key=lambda k: (summary[k]["base_fail_count"],
                                           1 - summary[k]["avg_quality_base"], k))
    return {
        "by_condition": summary,
        "budget_pressure_condition": pressure_cond,
        "quality_risk_condition": risk_cond,
        "total_allocated_bits": int(total_bits),
    }


def np_mean(values: List[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def build_view_payload(records: Dict[str, Dict[str, Any]], budget: int) -> Dict[str, Any]:
    rows = build_view_rows(records, budget)
    return {
        "format": "alab-query-view-v1",
        "budget_total_bits": int(budget),
        "filters_available": {"condition": list(C.CONDITIONS), "passed": [True, False]},
        "rows": rows,
        "condition_summary": condition_summary(rows),
    }


def write_view(records: Dict[str, Dict[str, Any]], budget: int,
               json_path=None, csv_path=None) -> Dict[str, Any]:
    payload = build_view_payload(records, budget)
    json_path = json_path or C.VIEW_JSON_PATH
    csv_path = csv_path or C.VIEW_CSV_PATH
    json_path.parent.mkdir(parents=True, exist_ok=True)
    with open(json_path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
    with open(csv_path, "w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=VIEW_COLUMNS, extrasaction="ignore")
        writer.writeheader()
        for row in payload["rows"]:
            flat = {k: row.get(k) for k in VIEW_COLUMNS}
            writer.writerow(flat)
    return payload


def load_view_payload(path=None) -> Dict[str, Any]:
    path = path or C.VIEW_JSON_PATH
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def print_table(rows: List[Dict[str, Any]], stage: str = "final") -> None:
    hdr = f"{'segment':16s} {'condition':16s} {'bits':>7s} {'occ%':>6s} {'Q':>6s} {'Qbase':>6s} {'floor':>5s} {'pass':>5s} cause"
    print(hdr)
    print("-" * len(hdr))
    for r in rows:
        q = r["quality_score"] if stage == "final" else r["quality_score_base"]
        ok = r["passed"] if stage == "final" else r["passed_base"]
        cause = r["primary_cause_base"] or ""
        print(f"{r['segment_id']:16s} {r['condition']:16s} {r['allocated_bits']:7d} "
              f"{r['budget_occupancy_pct']:6.2f} {q:6.4f} {r['quality_score_base']:6.4f} "
              f"{r['quality_floor']:5.2f} {str(ok):>5s} {cause}")
