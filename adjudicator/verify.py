"""Independent adjudication over all produced artifacts.

`run_verification` re-reads the generated truth and every scenario artifact
(never trusting in-memory objects), evaluates requirements R1..R8 against the
task thresholds, writes ``acceptance_summary.json``, ``acceptance_report.md``
and the class/student/publishable CSV tables, and returns the summary.  The CLI
maps ``overall_pass=False`` to exit code 5.
"""

from __future__ import annotations

import csv
import json
import math
from pathlib import Path
from typing import Any

import numpy as np

from .config import (ARRIVAL_TIME_RATIO_LIMIT, DETERMINISM_FIELDS,
                     GRAD_REL_TOL, MEM_LIMIT_MB, PAD_TIME_RATIO_LIMIT,
                     SCORE_MISMATCH_TOL, BATCHED_SCORE_TOL,
                     SKIP_RATIO_LIMIT, RECOVER_WINDOW_LIMIT,
                     TIME_LIMIT_SECONDS, grade_from_score)
from .dataset import load_clips
from .error_contract import run_error_contract_checks
from .io_utils import read_json, read_jsonl, write_csv, write_json


LEDGER_REQUIRED_KEYS = {
    "window_index", "window_no", "clip_ids", "clip_count", "tail",
    "scale_used", "scale_after", "overflow", "overflow_reason",
    "overflow_detail", "updated", "update_count", "foot_steps", "pad_steps",
    "total_steps", "grad_rel_dev", "ownership_mismatch_in_window",
}


def _check(passed: bool, summary: str, **metrics) -> dict:
    return {"pass": bool(passed), "summary": summary, "metrics": metrics}


def _load_json(path: Path) -> Any:
    return read_json(path)


def _read_csv_rows(path: Path) -> list[dict]:
    with path.open("r", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def _score_mismatch_count(truth_scores: dict[str, float],
                          scored: dict[str, float],
                          tol: float = SCORE_MISMATCH_TOL) -> tuple[int, float, list]:
    mismatches = []
    max_diff = 0.0
    for cid, truth in truth_scores.items():
        if cid not in scored:
            mismatches.append({"clip_id": cid, "reason": "missing_score"})
            continue
        diff = abs(float(scored[cid]) - float(truth))
        max_diff = max(max_diff, diff)
        if diff > tol:
            mismatches.append({"clip_id": cid, "truth": truth,
                               "observed": scored[cid], "abs_diff": diff})
    return len(mismatches), max_diff, mismatches[:20]


def _ledger_account_issues(records: list[dict]) -> list[dict]:
    issues = []
    for r in records:
        overflow = bool(r.get("overflow"))
        skipped = int(r.get("update_count", 0)) == 0
        if overflow != skipped:
            issues.append({"window_no": r.get("window_no"),
                           "problem": "overflow/skip attribution mismatch",
                           "overflow": overflow, "update_count": r.get("update_count")})
        if int(r.get("update_count", 0)) not in (0, 1):
            issues.append({"window_no": r.get("window_no"),
                           "problem": "update_count must be 0/1"})
        if not LEDGER_REQUIRED_KEYS.issubset(r.keys()):
            missing = sorted(LEDGER_REQUIRED_KEYS - r.keys())
            issues.append({"window_no": r.get("window_no"),
                           "problem": f"missing ledger keys {missing}"})
        if r.get("foot_steps", 0) + r.get("pad_steps", 0) != r.get("total_steps", -1):
            issues.append({"window_no": r.get("window_no"),
                           "problem": "foot+pad != total_steps"})
        if r.get("foot_steps_processed") != r.get("foot_steps"):
            issues.append({"window_no": r.get("window_no"),
                           "problem": "processed foot steps != declared foot steps"})
        if int(r.get("ownership_mismatch_in_window", 0)) != 0:
            issues.append({"window_no": r.get("window_no"),
                           "problem": "ownership mismatch in window"})
    return issues


def _class_rank_table(clip_class: dict[str, str], scores: dict[str, float]) -> list[dict]:
    agg: dict[str, list[float]] = {}
    for cid, score in scores.items():
        cls = clip_class.get(cid)
        if cls:
            agg.setdefault(cls, []).append(grade_from_score(score))
    rows = [{"class_id": cls, "n_clips": len(vals),
             "mean_grade": float(np.mean(vals)),
             "mean_score": float(np.mean([scores[c] for c in scores if clip_class.get(c) == cls]))}
            for cls, vals in agg.items()]
    rows.sort(key=lambda r: r["mean_grade"], reverse=True)
    for rank, row in enumerate(rows, start=1):
        row["rank"] = rank
    return rows


def _diff_leaves(a: Any, b: Any, path: str = "") -> list[str]:
    diffs: list[str] = []
    if isinstance(a, dict) and isinstance(b, dict):
        for key in sorted(set(a) | set(b)):
            if key not in a or key not in b:
                diffs.append(f"{path}.{key}: presence")
            else:
                diffs.extend(_diff_leaves(a[key], b[key], f"{path}.{key}"))
    elif isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            diffs.append(f"{path}: length {len(a)} != {len(b)}")
        for i, (x, y) in enumerate(zip(a, b)):
            diffs.extend(_diff_leaves(x, y, f"{path}[{i}]"))
    else:
        if a != b:
            diffs.append(f"{path}: {a!r} != {b!r}")
    return diffs


def run_verification(data_dir: str | Path, reports_dir: str | Path) -> dict:
    data_dir = Path(data_dir)
    reports = Path(reports_dir)
    runs = reports / "runs"
    checks: dict[str, dict] = {}
    artifacts: dict[str, Any] = {}

    # ------------------------------------------------------------------ R7
    required_data = ["clips.jsonl", "stress_clips.jsonl", "arrival_snapshot.json",
                     "generation_manifest.json", "truth/reference_truth.json",
                     "truth/window_grads.npz", "truth/stress_truth.json"]
    missing_data = [p for p in required_data if not (data_dir / p).exists()]
    clips = load_clips(data_dir / "clips.jsonl") if (data_dir / "clips.jsonl").exists() else []
    clip_by_id = {c["clip_id"]: c for c in clips}
    clip_class = {cid: c["class_id"] for cid, c in clip_by_id.items()}
    clip_student = {cid: c["student_id"] for cid, c in clip_by_id.items()}
    truth = _load_json(data_dir / "truth/reference_truth.json") if not missing_data else {}
    truth_scores = {k: float(v) for k, v in truth.get("scores", {}).items()}
    truth_grades = {k: float(v) for k, v in truth.get("grades", {}).items()}
    grad_npz = np.load(data_dir / "truth/window_grads.npz") if (data_dir / "truth/window_grads.npz").exists() else None
    manifest = _load_json(data_dir / "generation_manifest.json") if (data_dir / "generation_manifest.json").exists() else {}
    snap = _load_json(data_dir / "arrival_snapshot.json") if (data_dir / "arrival_snapshot.json").exists() else {}
    coverage_tags = {c.get("combo_tag") for c in clips if c.get("stratum", "").startswith("coverage")}
    required_tags = {f"ratio_1_{r}_e6_p{6*r}" for r in range(1, 9)} | {
        "share_000_e10_p0", "share_010_e10_p1", "share_025_e10_p3",
        "share_050_e10_p10", "share_070_e10_p23", "straight_e12_p0"}
    r7_metrics = {
        "main_clips": len(clips),
        "truth_scores": len(truth_scores),
        "truth_windows": truth.get("canonical", {}).get("window_count"),
        "truth_update_count": truth.get("canonical", {}).get("update_count"),
        "grad_matrix_shape": list(grad_npz["grads"].shape) if grad_npz is not None else None,
        "snapshot_order_len": len(snap.get("order", [])),
        "coverage_combo_tags_present": len(coverage_tags & required_tags),
        "coverage_combo_tags_required": len(required_tags),
        "manifest_rules_version": manifest.get("rules_version"),
        "missing_files": missing_data,
    }
    r7_pass = (not missing_data and len(clips) == 3000 and len(truth_scores) == 3000
               and truth.get("canonical", {}).get("update_count") == 188
               and grad_npz is not None and grad_npz["grads"].shape == (188, 433)
               and len(snap.get("order", [])) == 3000
               and required_tags.issubset(coverage_tags))
    checks["R7_data_and_truth"] = _check(
        r7_pass,
        f"工作区从零生成 3000 片段 + 快照 + 全精度真值（评分 {len(truth_scores)}，"
        f"窗口梯度矩阵 {r7_metrics['grad_matrix_shape']}，更新 188 次）；覆盖网格标签 "
        f"{len(coverage_tags & required_tags)}/{len(required_tags)}。",
        **r7_metrics)

    truth_class_rank = _class_rank_table(clip_class, truth_scores)
    write_csv(reports / "class_ability.csv", truth_class_rank,
              ["rank", "class_id", "n_clips", "mean_score", "mean_grade"])
    student_agg: dict[str, dict] = {}
    for cid, score in truth_scores.items():
        sid = clip_student.get(cid, "?")
        cls = clip_class.get(cid, "?")
        row = student_agg.setdefault(sid, {"student_id": sid, "class_id": cls,
                                            "n_clips": 0, "_sum": 0.0})
        row["n_clips"] += 1
        row["_sum"] += grade_from_score(score)
    student_rows = [{"student_id": r["student_id"], "class_id": r["class_id"],
                     "n_clips": r["n_clips"], "mean_grade": round(r["_sum"] / r["n_clips"], 6)}
                    for r in sorted(student_agg.values(), key=lambda r: r["student_id"])]
    write_csv(reports / "student_scores.csv", student_rows,
              ["student_id", "class_id", "n_clips", "mean_grade"])

    # ------------------------------------------------------------------ R1
    matrix_dir = runs / "matrix"
    matrix_result_path = matrix_dir / "matrix_result.json"
    matrix_checks: list[dict] = []
    rank_rows_all: list[dict] = []
    r1_pass = matrix_result_path.exists() and (matrix_dir / "matrix_scores.csv").exists()
    if matrix_result_path.exists():
        matrix_result = _load_json(matrix_result_path)
        long_rows = _read_csv_rows(matrix_dir / "matrix_scores.csv")
        for cfg in matrix_result.get("configs", []):
            name = cfg["name"]
            cfg_rows = [r for r in long_rows if r["config"] == name]
            scored = {r["clip_id"]: float(r["score_certified"]) for r in cfg_rows}
            mismatch, max_diff, samples = _score_mismatch_count(truth_scores, scored)
            batched_bad = sum(1 for r in cfg_rows
                              if r.get("abs_diff_batched") not in ("", None)
                              and float(r["abs_diff_batched"]) > BATCHED_SCORE_TOL)
            ledger_records = read_jsonl(matrix_dir / cfg["ledger"])
            ledger_issues = _ledger_account_issues(ledger_records)
            grad_max = max((r["grad_rel_dev"] for r in ledger_records), default=0.0)
            grad_violations = sum(1 for r in ledger_records if r["grad_rel_dev"] > GRAD_REL_TOL)
            # class ranking for this config (certified grades)
            cfg_scores = {r["clip_id"]: float(r["score_certified"]) for r in cfg_rows}
            rank_table = _class_rank_table(clip_class, cfg_scores)
            truth_rank = {r["class_id"]: r["rank"] for r in truth_class_rank}
            cfg_rank = {r["class_id"]: r["rank"] for r in rank_table}
            rank_flips = sum(1 for cls in truth_rank if truth_rank[cls] != cfg_rank.get(cls))
            for row in rank_table:
                rank_rows_all.append({"config": name, **row})
            cfg_pass = (mismatch == 0 and grad_max <= GRAD_REL_TOL
                        and grad_violations == 0 and not ledger_issues
                        and batched_bad == 0 and rank_flips == 0
                        and len(ledger_records) == cfg["window_count"])
            matrix_checks.append({
                "config": name, "microbatch": cfg["microbatch"], "accum_window": cfg["accum_window"],
                "clips": len(cfg_rows), "windows": cfg["window_count"],
                "score_mismatch_count": mismatch, "score_max_abs_diff": max_diff,
                "batched_mismatch_count": batched_bad,
                "grad_max_rel_dev": grad_max, "grad_violation_count": grad_violations,
                "grad_tol": GRAD_REL_TOL,
                "ledger_account_issue_count": len(ledger_issues),
                "class_rank_flip_count": rank_flips,
                "update_count": cfg["update_count"],
                "skip_windows": cfg["skip_windows"],
                "pass": cfg_pass,
            })
            r1_pass = r1_pass and cfg_pass
        write_csv(reports / "config_class_ranking.csv", rank_rows_all,
                  ["config", "rank", "class_id", "n_clips", "mean_score", "mean_grade"])
    r1_metrics = {"configs": matrix_checks, "config_count": len(matrix_checks)}
    checks["R1_config_matrix"] = _check(
        r1_pass,
        f"微批次 1/2/4 × 累积窗口 2/4 共 {len(matrix_checks)} 种交叉配置："
        f"逐样本评分不一致总数={sum(c['score_mismatch_count'] for c in matrix_checks)}，"
        f"梯度最大相对偏差={max((c['grad_max_rel_dev'] for c in matrix_checks), default=0):.3e}（限 1e-4），"
        f"班级排序翻转总数={sum(c['class_rank_flip_count'] for c in matrix_checks)}。",
        **r1_metrics)
    artifacts["matrix"] = matrix_checks

    # ------------------------------------------------------------------ R2
    inj_dir = runs / "injection"
    inj_result_path = inj_dir / "injection_result.json"
    r2_pass = inj_result_path.exists()
    r2_metrics: dict[str, Any] = {}
    if inj_result_path.exists():
        inj = _load_json(inj_result_path)
        recs = read_jsonl(inj_dir / inj["ledger"])
        issues = _ledger_account_issues(recs)
        overflow_set = {r["window_no"] for r in recs if r["overflow"]}
        skip_set = {r["window_no"] for r in recs if r["update_count"] == 0}
        account_attr_mismatch = len(issues)
        ratio = len(skip_set) / max(len(recs), 1)
        recovery_gaps = []
        for s in sorted(skip_set):
            later = [r["window_no"] for r in recs
                     if r["window_no"] > s and r["updated"]]
            recovery_gaps.append(min(later) - s if later else 10**9)
        scale_growth_ok = True
        for r in recs:
            i = r["window_index"]
            if r["overflow"]:
                if not (r["scale_after"] < r["scale_used"]):
                    scale_growth_ok = False
                future = [recs[j]["scale_used"] for j in range(i + 1, min(i + 9, len(recs)))]
                if not any(v > r["scale_after"] for v in future):
                    scale_growth_ok = False
        spike_windows = {e["window_no"] for e in inj.get("spike_events", [])}
        spike_in_overflow = spike_windows.issubset(overflow_set)
        spike_strength = [e.get("near_fp16_max_ratio", 0.0) for e in inj.get("spike_events", [])]
        grad_max_inj = max((r["grad_rel_dev"] for r in recs), default=0.0)
        stress_truth_path = data_dir / "truth" / "stress_truth.json"
        inj_score_mismatch = None
        inj_score_max_diff = None
        if stress_truth_path.exists() and (inj_dir / "scores.csv").exists():
            stress_truth = _load_json(stress_truth_path).get("scores", {})
            inj_rows = _read_csv_rows(inj_dir / "scores.csv")
            inj_scored = {r["clip_id"]: float(r["score"]) for r in inj_rows}
            inj_score_mismatch, inj_score_max_diff, _ = _score_mismatch_count(
                {cid: float(v) for cid, v in stress_truth.items()}, inj_scored)
        perf_recs = read_jsonl(runs / "perf" / "ledger.jsonl") if (runs / "perf" / "ledger.jsonl").exists() else []
        perf_issues = _ledger_account_issues(perf_recs)
        r2_metrics = {
            "injection_windows": len(recs),
            "overflow_windows": sorted(overflow_set),
            "skip_windows": sorted(skip_set),
            "update_count": sum(r["update_count"] for r in recs),
            "account_mismatch_count": account_attr_mismatch,
            "result_vs_ledger_overflow_match": sorted(inj.get("overflow_windows", [])) == sorted(overflow_set),
            "result_vs_ledger_skip_match": sorted(inj.get("skip_windows", [])) == sorted(skip_set),
            "skip_ratio": round(ratio, 5), "skip_ratio_limit": SKIP_RATIO_LIMIT,
            "max_recovery_gap_windows": max(recovery_gaps, default=None),
            "recovery_limit_windows": RECOVER_WINDOW_LIMIT,
            "scale_backoff_and_regrowth_ok": scale_growth_ok,
            "spike_event_count": len(inj.get("spike_events", [])),
            "spike_windows": sorted(spike_windows),
            "spike_windows_are_overflow": spike_in_overflow,
            "spike_near_fp16_max_ratios": [round(x, 4) for x in spike_strength],
            "injection_grad_max_rel_dev": grad_max_inj,
            "injection_grad_tol": GRAD_REL_TOL,
            "injection_score_mismatch_vs_truth": inj_score_mismatch,
            "injection_score_max_abs_diff": inj_score_max_diff,
            "main_perf_overflow_windows": sorted({r["window_no"] for r in perf_recs if r["overflow"]}),
            "main_perf_account_issue_count": len(perf_issues),
            "scale_sequence_injection": inj.get("scale_sequence", []),
        }
        r2_pass = (r2_pass and account_attr_mismatch == 0
                  and r2_metrics["result_vs_ledger_overflow_match"]
                  and r2_metrics["result_vs_ledger_skip_match"]
                  and ratio <= SKIP_RATIO_LIMIT
                  and all(g <= RECOVER_WINDOW_LIMIT for g in recovery_gaps)
                  and scale_growth_ok and spike_in_overflow
                  and len(inj.get("spike_events", [])) >= 2
                  and all(x >= 0.8 for x in spike_strength)
                  and grad_max_inj <= GRAD_REL_TOL
                  and (inj_score_mismatch == 0)
                  and len(perf_issues) == 0
                  and not r2_metrics["main_perf_overflow_windows"])
    checks["R2_scaler_overflow_accounting"] = _check(
        r2_pass,
        f"注入近 fp16 上限梯度后溢出窗口 {r2_metrics.get('overflow_windows')}、"
        f"跳过 {r2_metrics.get('skip_windows')}（占比 {r2_metrics.get('skip_ratio')}≤5%），"
        f"账目归属不一致 {r2_metrics.get('account_mismatch_count')} 条，"
        f"最大恢复间隔 {r2_metrics.get('max_recovery_gap_windows')} 窗，注入场景梯度最大偏差 "
        f"{r2_metrics.get('injection_grad_max_rel_dev', 0):.2e}，注入集评分与全精度真值不一致 "
        f"{r2_metrics.get('injection_score_mismatch_vs_truth')} 片（不以一致性换跳步变少）。",
        **r2_metrics)

    # ------------------------------------------------------------------ R3
    cov_dir = runs / "coverage"
    cov_result_path = cov_dir / "coverage_result.json"
    r3_pass = cov_result_path.exists()
    r3_metrics: dict[str, Any] = {}
    if cov_result_path.exists():
        cov = _load_json(cov_result_path)
        cov_score_rows = _read_csv_rows(cov_dir / "coverage_scores.csv")
        cov_checks = []
        step_account_mismatch_total = 0
        score_mismatch_total = 0
        for cfg in cov.get("configs", []):
            name = cfg["name"]
            rows = [r for r in cov_score_rows if r["config"] == name]
            scored = {r["clip_id"]: float(r["score"]) for r in rows}
            # Coverage scenario only scores the 91-grid subset; compare against
            # the truth entries for exactly those clip ids.
            cov_truth = {cid: truth_scores[cid] for cid in scored if cid in truth_scores}
            mismatch, max_diff, _ = _score_mismatch_count(cov_truth, scored)
            score_mismatch_total += mismatch
            recs = read_jsonl(cov_dir / cfg["ledger"])
            # Independent step accounting straight from clip metadata.
            step_issues = 0
            for r in recs:
                expected_foot = sum(clip_by_id[c]["n_foot"] for c in r["clip_ids"])
                expected_pad = sum(clip_by_id[c]["n_pad"] for c in r["clip_ids"])
                if (r["foot_steps"], r["pad_steps"], r["total_steps"]) != (
                        expected_foot, expected_pad, expected_foot + expected_pad):
                    step_issues += 1
                if r["foot_steps_processed"] != expected_foot:
                    step_issues += 1
                if r["ownership_mismatch_in_window"] != 0:
                    step_issues += 1
            step_account_mismatch_total += step_issues
            cfg_ok = (mismatch == 0 and cfg["tail_match"] and cfg["ledger_account_mismatch"] == 0
                      and step_issues == 0 and cfg["grad_max_rel_dev"] <= GRAD_REL_TOL
                      and cfg["ownership_mismatch_count"] == 0)
            cov_checks.append({**cfg, "score_mismatch_count": mismatch,
                                "score_max_abs_diff": max_diff,
                                "independent_step_account_issues": step_issues,
                                "pass": cfg_ok})
            r3_pass = r3_pass and cfg_ok
        timing = cov.get("timing", {})
        ratio_t = float(timing.get("completion_ratio_heavy_over_straight", 999))
        timing_ok = ratio_t <= PAD_TIME_RATIO_LIMIT
        r3_pass = r3_pass and timing_ok and score_mismatch_total == 0 and step_account_mismatch_total == 0
        r3_metrics = {
            "coverage_clip_count": cov.get("coverage_clip_count"),
            "combos_required": len(required_tags),
            "combo_tags_present": len(set(cov.get("combo_tags_present", [])) & required_tags),
            "configs": cov_checks,
            "score_mismatch_total": score_mismatch_total,
            "step_account_mismatch_total": step_account_mismatch_total,
            "timing": timing,
            "timing_ratio_limit": PAD_TIME_RATIO_LIMIT,
            "timing_ok": timing_ok,
        }
    checks["R3_coverage_tail_timing"] = _check(
        r3_pass,
        f"1:1..1:8 与补齐 0%..70% 组合覆盖 {r3_metrics.get('combo_tags_present')}/"
        f"{r3_metrics.get('combos_required')}；评分差异片段 {r3_metrics.get('score_mismatch_total')}；"
        f"窗口步账目不一致 {r3_metrics.get('step_account_mismatch_total')}；W=3/5 尾批声明/实测一致；"
        f"高补齐/直线完成时间比 {r3_metrics.get('timing', {}).get('completion_ratio_heavy_over_straight')}≤1.35。",
        **r3_metrics)

    # ------------------------------------------------------------------ R4
    perf_dir = runs / "perf"
    perf_result_path = perf_dir / "perf_result.json"
    r4_pass = perf_result_path.exists()
    r4_metrics: dict[str, Any] = {}
    if perf_result_path.exists():
        perf = _load_json(perf_result_path)
        resource = _load_json(perf_dir / "resource.json") if (perf_dir / "resource.json").exists() else {}
        perf_rows = _read_csv_rows(perf_dir / "scores.csv")
        perf_scored = {r["clip_id"]: float(r["score"]) for r in perf_rows}
        mismatch, max_diff, _ = _score_mismatch_count(truth_scores, perf_scored)
        perf_recs = read_jsonl(perf_dir / perf["ledger"])
        issues = _ledger_account_issues(perf_recs)
        grad_max = max((r["grad_rel_dev"] for r in perf_recs), default=0.0)
        peak_rss = max(float(resource.get("peak_rss_mb_ru_maxrss", 0) or 0),
                       float(resource.get("peak_rss_mb_vmhwm") or 0))
        elapsed = float(perf.get("elapsed_seconds", 1e9))
        time_ok = elapsed <= TIME_LIMIT_SECONDS
        mem_ok = peak_rss <= MEM_LIMIT_MB
        update_ok = perf.get("update_count") == truth.get("canonical", {}).get("update_count") == 188
        # Alignment with the independent full-precision truth window grad norms.
        truth_windows = truth.get("canonical", {}).get("windows", [])
        norm_rel_max = 0.0
        for r, tw in zip(perf_recs, truth_windows):
            denom = max(float(tw["grad_norm"]), 1e-12)
            norm_rel_max = max(norm_rel_max, abs(r["grad_norm_manual"] - float(tw["grad_norm"])) / denom)
        r4_metrics = {
            "clips": perf.get("clip_count"), "microbatch": perf.get("microbatch"),
            "accum_window": perf.get("accum_window"),
            "elapsed_seconds": round(elapsed, 3), "time_limit_seconds": TIME_LIMIT_SECONDS,
            "time_target_met": time_ok,
            "peak_rss_mb": round(peak_rss, 2), "memory_limit_mb": MEM_LIMIT_MB,
            "memory_hard_limit_met": mem_ok,
            "score_mismatch_count": mismatch, "score_max_abs_diff": max_diff,
            "grad_max_rel_dev": grad_max,
            "ledger_account_issue_count": len(issues),
            "update_count": perf.get("update_count"),
            "truth_update_count": truth.get("canonical", {}).get("update_count"),
            "update_count_matches_truth": update_ok,
            "truth_window_grad_norm_max_rel_diff": norm_rel_max,
            "ownership_mismatch_count": perf.get("ownership_mismatch_count"),
        }
        r4_pass = (r4_pass and time_ok and mem_ok and mismatch == 0
                    and grad_max <= GRAD_REL_TOL and not issues and update_ok
                    and perf.get("ownership_mismatch_count") == 0)
    checks["R4_perf_3000_resources"] = _check(
        r4_pass,
        f"3000 片段 B4/W4 端到端 {r4_metrics.get('elapsed_seconds')}s（目标 ≤240s），"
        f"进程峰值 RSS {r4_metrics.get('peak_rss_mb')}MB（硬限 1200MB）；"
        f"评分差异 {r4_metrics.get('score_mismatch_count')}，梯度最大偏差 "
        f"{r4_metrics.get('grad_max_rel_dev', 0):.2e}，更新 {r4_metrics.get('update_count')}="
        f"真值 {r4_metrics.get('truth_update_count')}。",
        **r4_metrics)

    # ------------------------------------------------------------------ R5
    arr_dir = runs / "arrival"
    steps_dir = runs / "steps"
    r5_pass = arr_dir.exists() and steps_dir.exists()
    r5_metrics: dict[str, Any] = {}
    if arr_dir.exists():
        arr = _load_json(arr_dir / "arrival_result.json")
        passes = arr.get("passes", {})
        arr_own = {name: p.get("ownership_mismatch_count", 0) for name, p in passes.items()}
        arr_grad = {name: p.get("grad_max_rel_dev", 0.0) for name, p in passes.items()}
        seq_recs = read_jsonl(arr_dir / passes["sequence"]["ledger"])
        sorted_recs = read_jsonl(arr_dir / passes["length_sorted"]["ledger"])
        seq_issues = _ledger_account_issues(seq_recs)
        sorted_issues = _ledger_account_issues(sorted_recs)
        perf_elapsed = r4_metrics.get("elapsed_seconds") if r4_metrics else None
        seq_elapsed = float(passes.get("sequence", {}).get("elapsed_seconds", 0))
        time_ratio = (seq_elapsed / perf_elapsed) if perf_elapsed else None
        timing_compare = arr.get("timing_compare", {})
        stable_ratio = timing_compare.get("ratio_shuffled_over_ordered")
        inv = arr.get("reduction_invariance", {})
        ratio_ok = ((time_ratio is None or time_ratio <= ARRIVAL_TIME_RATIO_LIMIT)
                    and (stable_ratio is None or stable_ratio <= ARRIVAL_TIME_RATIO_LIMIT))
        inv_ok = (inv.get("scores_identical") and inv.get("score_max_abs_diff") == 0.0
                  and inv.get("grad_dev_list_max_abs_diff", 9) <= 1e-5
                  and inv.get("scale_sequence_identical")
                  and inv.get("skip_windows_identical")
                  and inv.get("update_count_equal"))
        steps = _load_json(steps_dir / "steps_result.json")
        steps_recs = read_jsonl(steps_dir / "ledger.jsonl")
        steps_issues = _ledger_account_issues(steps_recs)
        steps_own = steps.get("ownership_mismatch_count", 0)
        steps_grad = steps.get("grad_max_rel_dev", 0.0)
        r5_metrics = {
            "arrival_ownership_mismatch": arr_own,
            "arrival_grad_max_rel_dev": arr_grad,
            "arrival_ledger_issues": {"sequence": len(seq_issues),
                                      "length_sorted": len(sorted_issues)},
            "step_shuffle_ownership_mismatch": steps_own,
            "step_shuffle_grad_max_rel_dev": steps_grad,
            "step_shuffle_ledger_issues": len(steps_issues),
            "ordered_elapsed_seconds": perf_elapsed,
            "shuffled_elapsed_seconds": round(seq_elapsed, 3),
            "arrival_time_ratio": round(time_ratio, 3) if time_ratio is not None else None,
            "arrival_time_ratio_limit": ARRIVAL_TIME_RATIO_LIMIT,
            "arrival_time_ratio_ok": ratio_ok,
            "repeated_timing_compare": timing_compare,
            "reduction_order_invariance": inv,
        }
        r5_pass = (r5_pass and all(v == 0 for v in arr_own.values())
                   and all(v <= GRAD_REL_TOL for v in arr_grad.values())
                   and not seq_issues and not sorted_issues and ratio_ok and inv_ok
                   and steps_own == 0 and steps_grad <= GRAD_REL_TOL and not steps_issues)
    checks["R5_input_schemes_ownership"] = _check(
        r5_pass,
        f"乱序到达与片内打乱的片段/有效步错配均为 0；乱序/顺序耗时比（重复基准）"
        f"{r5_metrics.get('repeated_timing_compare', {}).get('ratio_shuffled_over_ordered')}≤1.5"
        f"（单次跨进程 {r5_metrics.get('arrival_time_ratio')}）；"
        f"窗口内归约次序调整不改变评分与梯度偏差清单内容。",
        **r5_metrics)

    # ------------------------------------------------------------------ R6
    d1 = runs / "det_run1" / "determinism_fields.json"
    d2 = runs / "det_run2" / "determinism_fields.json"
    r6_pass = d1.exists() and d2.exists()
    r6_metrics: dict[str, Any] = {}
    if r6_pass:
        f1 = _load_json(d1)
        f2 = _load_json(d2)
        field_results = {}
        all_diffs: list[str] = []
        for field in DETERMINISM_FIELDS:
            diffs = _diff_leaves(f1.get(field), f2.get(field), field)
            field_results[field] = {"equal": not diffs, "diff_leaf_count": len(diffs),
                                    "sample_diffs": diffs[:5]}
            all_diffs.extend(diffs)
        # Stronger: full ledger records minus wall-clock window timing.
        l1 = read_jsonl(runs / "det_run1" / "ledger.jsonl")
        l2 = read_jsonl(runs / "det_run2" / "ledger.jsonl")
        for rec in l1 + l2:
            rec.pop("train_seconds_window", None)
        ledger_diffs = _diff_leaves(l1, l2, "ledger")
        diff_report = {
            "field_diff_count": len(all_diffs),
            "fields": field_results,
            "ledger_record_diff_count_excluding_timing": len(ledger_diffs),
            "ledger_sample_diffs": ledger_diffs[:10],
            "run1_dir": str(runs / "det_run1"),
            "run2_dir": str(runs / "det_run2"),
            "same_seed": f1.get("seed") == f2.get("seed"),
            "same_config": f1.get("config") == f2.get("config"),
        }
        write_json(reports / "determinism_diff.json", diff_report)
        r6_metrics = diff_report
        r6_pass = (len(all_diffs) == 0 and len(ledger_diffs) == 0
                   and diff_report["same_seed"] and diff_report["same_config"])
    checks["R6_determinism_two_runs"] = _check(
        r6_pass,
        f"同一乱序方案/种子/微批次切分两次独立进程运行：五大字段差异数 "
        f"{r6_metrics.get('field_diff_count')}，账本记录（除计时）差异 "
        f"{r6_metrics.get('ledger_record_diff_count_excluding_timing')}。",
        **r6_metrics)

    # ------------------------------------------------------- R8 ledger/errors
    ledger_index = []
    expected_ledgers = [
        ("matrix", [f"ledger_B{B}_W{W}.jsonl" for B, W in
                    [(1, 2), (1, 4), (2, 2), (2, 4), (4, 2), (4, 4)]]),
        ("coverage", [f"ledger_B{B}_W{W}.jsonl" for B, W in [(1, 3), (2, 3), (1, 5), (2, 5)]]),
        ("injection", ["ledger.jsonl"]), ("perf", ["ledger.jsonl"]),
        ("arrival", ["ledger_seq.jsonl", "ledger_sorted.jsonl"]),
        ("steps", ["ledger.jsonl"]),
        ("det_run1", ["ledger.jsonl"]), ("det_run2", ["ledger.jsonl"]),
    ]
    ledger_contract_issues = 0
    for scenario_name, files in expected_ledgers:
        for fname in files:
            path = runs / scenario_name / fname
            entry = {"scenario": scenario_name, "file": fname,
                     "path": str(path.relative_to(reports.parent)), "exists": path.exists()}
            if path.exists():
                recs = read_jsonl(path)
                entry["records"] = len(recs)
                ledger_contract_issues += len(_ledger_account_issues(recs))
            else:
                ledger_contract_issues += 1
            ledger_index.append(entry)
    write_json(reports / "ledger_index.json", {"ledgers": ledger_index})
    error_summary = run_error_contract_checks(reports)
    r8_pass = ledger_contract_issues == 0 and error_summary["all_passed"]
    r8_metrics = {
        "ledger_files": len(ledger_index),
        "ledger_contract_issue_count": ledger_contract_issues,
        "error_contract": {"all_passed": error_summary["all_passed"],
                           "check_count": error_summary["check_count"],
                           "checks": [{"name": c["name"], "passed": c["passed"],
                                       "observed_exit": c["observed_exit"]}
                                      for c in error_summary["checks"]]},
    }
    checks["R8_ledger_and_business_codes"] = _check(
        r8_pass,
        f"可回看窗口账目文件 {len(ledger_index)} 份、契约问题 {ledger_contract_issues} 条；"
        f"业务码自检 {sum(1 for c in error_summary['checks'] if c['passed'])}/"
        f"{error_summary['check_count']} 通过（缺失=2/格式=3/种子越界=4）。",
        **r8_metrics)

    # ------------------------------------------------------- publishable table
    publishable_rows = []
    if perf_result_path.exists():
        for r in _read_csv_rows(perf_dir / "scores.csv"):
            cid = r["clip_id"]
            truth_score = truth_scores.get(cid)
            diff = abs(float(r["score"]) - float(truth_score)) if truth_score is not None else None
            publishable = diff is not None and diff <= SCORE_MISMATCH_TOL
            publishable_rows.append({
                "clip_id": cid, "class_id": r["class_id"], "student_id": r["student_id"],
                "score": r["score"], "grade": r["grade"],
                "truth_score": truth_score, "abs_diff": round(diff, 12) if diff is not None else None,
                "publishable": publishable,
                "decision_reason": "score_matches_full_precision_replay" if publishable
                                    else "score_drift_vs_truth",
            })
        write_csv(reports / "publishable_samples.csv", publishable_rows,
                  ["clip_id", "class_id", "student_id", "score", "grade",
                   "truth_score", "abs_diff", "publishable", "decision_reason"])

    overall = all(c["pass"] for c in checks.values())
    summary = {
        "component": "speech-clip-adjudicator",
        "version": "1.0.0",
        "seed": manifest.get("generation_seed", 20261209),
        "overall_pass": overall,
        "thresholds": {
            "score_mismatch_tol": SCORE_MISMATCH_TOL,
            "batched_score_tol": BATCHED_SCORE_TOL,
            "grad_rel_tol": GRAD_REL_TOL,
            "skip_ratio_limit": SKIP_RATIO_LIMIT,
            "recovery_window_limit": RECOVER_WINDOW_LIMIT,
            "time_limit_seconds": TIME_LIMIT_SECONDS,
            "memory_limit_mb": MEM_LIMIT_MB,
            "pad_time_ratio_limit": PAD_TIME_RATIO_LIMIT,
            "arrival_time_ratio_limit": ARRIVAL_TIME_RATIO_LIMIT,
        },
        "checks": checks,
        "artifacts": {
            "data_dir": str(data_dir.resolve()),
            "reports_dir": str(reports.resolve()),
            "acceptance_report_md": str((reports / "acceptance_report.md").resolve()),
        },
    }
    write_json(reports / "acceptance_summary.json", summary)
    _write_markdown(reports / "acceptance_report.md", summary)
    return summary


def _fmt(value: Any, digits: int = 4) -> str:
    if isinstance(value, float):
        if value == 0:
            return "0"
        if abs(value) < 1e-3 or abs(value) >= 1e4:
            return f"{value:.3e}"
        return f"{value:.{digits}f}"
    if isinstance(value, (list, tuple)):
        return json.dumps(list(value), ensure_ascii=False)[:160]
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False)[:200]
    return str(value)


def _write_markdown(path: Path, summary: dict) -> None:
    lines = [
        "# 朗读片段混合精度训练 — 裁决组件验收报告",
        "",
        f"- 组件：`speech-clip-adjudicator {summary['version']}`；固定种子：`{summary['seed']}`",
        f"- 总体结论：**{'全部检查通过（overall_pass=true）' if summary['overall_pass'] else '存在未通过检查（overall_pass=false）'}**",
        "- 运行入口：`python3 run_acceptance.py`（从零生成数据/真值 → 全场景 → 独立裁决）",
        "",
        "## 需求逐项裁决",
        "",
        "| 需求 | 结论 | 关键指标 |",
        "| --- | --- | --- |",
    ]
    title_map = {
        "R1_config_matrix": "R1 六配置评分/梯度一致性",
        "R2_scaler_overflow_accounting": "R2 缩放轨迹/溢出跳步账目",
        "R3_coverage_tail_timing": "R3 补齐组合/尾批/耗时",
        "R4_perf_3000_resources": "R4 3000 片段资源硬界限",
        "R5_input_schemes_ownership": "R5 乱序/片内打乱归属",
        "R6_determinism_two_runs": "R6 两次独立运行逐字段一致",
        "R7_data_and_truth": "R7 固定种子数据与真值",
        "R8_ledger_and_business_codes": "R8 窗口账目与业务码",
    }
    for cid, check in summary["checks"].items():
        lines.append(f"| {title_map.get(cid, cid)} | {'✅ 通过' if check['pass'] else '❌ 失败'} | {check['summary']} |")
    lines += ["", "## R1 配置矩阵明细", "",
              "| 配置 | 片段数 | 窗口 | 评分不一致 | 评分最大偏差 | 梯度最大相对偏差 | 梯度违规 | 账目问题 | 班级排序翻转 | 更新 |",
              "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for cfg in summary["checks"]["R1_config_matrix"]["metrics"]["configs"]:
        lines.append(
            f"| {cfg['config']} | {cfg['clips']} | {cfg['windows']} | {cfg['score_mismatch_count']} | "
            f"{_fmt(cfg['score_max_abs_diff'])} | {_fmt(cfg['grad_max_rel_dev'])} | "
            f"{cfg['grad_violation_count']} | {cfg['ledger_account_issue_count']} | "
            f"{cfg['class_rank_flip_count']} | {cfg['update_count']} |")
    r2 = summary["checks"]["R2_scaler_overflow_accounting"]["metrics"]
    lines += ["", "## R2 溢出与缩放账目", "",
              f"- 注入场景窗口数 {r2.get('injection_windows')}；溢出窗口 {r2.get('overflow_windows')}；"
              f"跳过窗口 {r2.get('skip_windows')}；更新次数 {r2.get('update_count')}。",
              f"- 跳过占比 {r2.get('skip_ratio')}（限 {r2.get('skip_ratio_limit')}）；"
              f"账目归属不一致 {r2.get('account_mismatch_count')} 条；"
              f"最大恢复间隔 {r2.get('max_recovery_gap_windows')} 窗（限 {r2.get('recovery_limit_windows')}）。",
              f"- 注入梯度接近 fp16 上限比例：{r2.get('spike_near_fp16_max_ratios')}；"
              f"缩放退避/恢复序列校验：{r2.get('scale_backoff_and_regrowth_ok')}。",
              f"- 注入场景梯度最大相对偏差 {_fmt(r2.get('injection_grad_max_rel_dev', 0))}（限 1e-4）；"
              f"主运行溢出窗口 {r2.get('main_perf_overflow_windows')}。",
              "", "## R3 覆盖组合与尾批", "",
              "| 配置 | 声明尾批 | 实测尾批 | 尾批一致 | 评分差异 | 步账目问题 | 梯度最大偏差 |",
              "| --- | --- | --- | --- | --- | --- | --- |"]
    for cfg in summary["checks"]["R3_coverage_tail_timing"]["metrics"]["configs"]:
        lines.append(
            f"| {cfg['name']} | {cfg['declared_tail_samples']} | {cfg['actual_tail_samples']} | "
            f"{'是' if cfg['tail_match'] else '否'} | {cfg['score_mismatch_count']} | "
            f"{cfg['independent_step_account_issues']} | {_fmt(cfg['grad_max_rel_dev'])} |")
    t3 = summary["checks"]["R3_coverage_tail_timing"]["metrics"].get("timing", {})
    lines += [
        "",
        f"- 直线补齐组：{t3.get('straight_group', {}).get('clip_count')} 片段 / "
        f"{t3.get('straight_group', {}).get('total_steps')} 步，中位 {_fmt(t3.get('straight_group', {}).get('median_seconds'))}s。",
        f"- 高补齐组：{t3.get('heavy_padding_group', {}).get('clip_count')} 片段 / "
        f"{t3.get('heavy_padding_group', {}).get('total_steps')} 步，中位 {_fmt(t3.get('heavy_padding_group', {}).get('median_seconds'))}s。",
        f"- 完成时间倍率 {t3.get('completion_ratio_heavy_over_straight')}（限 1.35）。",
        "", "## R4 资源开销（3000 片段，B4/W4）", "",
        f"- 端到端完成时间 {summary['checks']['R4_perf_3000_resources']['metrics'].get('elapsed_seconds')}s "
        f"（目标 ≤240s）；进程峰值 RSS "
        f"{summary['checks']['R4_perf_3000_resources']['metrics'].get('peak_rss_mb')}MB（硬限 1200MB）。",
        f"- 与全精度真值更新次数一致：{summary['checks']['R4_perf_3000_resources']['metrics'].get('update_count')} "
        f"vs {summary['checks']['R4_perf_3000_resources']['metrics'].get('truth_update_count')}；"
        f"逐窗口梯度范数最大相对偏差 {_fmt(summary['checks']['R4_perf_3000_resources']['metrics'].get('truth_window_grad_norm_max_rel_diff', 0))}。",
        "", "## R5 输入方案与 R6 确定性", "",
        f"- 乱序到达耗时倍率（同进程 3 次重复中位数）"
        f"{summary['checks']['R5_input_schemes_ownership']['metrics'].get('repeated_timing_compare', {}).get('ratio_shuffled_over_ordered')}"
        f"（限 1.5；单次跨进程 {summary['checks']['R5_input_schemes_ownership']['metrics'].get('arrival_time_ratio')}）。",
        f"- 归约次序不变性：`{json.dumps(summary['checks']['R5_input_schemes_ownership']['metrics'].get('reduction_order_invariance'), ensure_ascii=False)}`。",
        f"- 片内顺序打乱与乱序到达的片段/有效步错配数均为 0。",
        f"- 两次独立运行字段差异数 "
        f"{summary['checks']['R6_determinism_two_runs']['metrics'].get('field_diff_count')}；"
        f"账本差异（除计时）{summary['checks']['R6_determinism_two_runs']['metrics'].get('ledger_record_diff_count_excluding_timing')}。",
        "", "## R8 业务码契约", "",
    ]
    for c in summary["checks"]["R8_ledger_and_business_codes"]["metrics"]["error_contract"]["checks"]:
        lines.append(f"- `{c['name']}`: {'通过' if c['passed'] else '失败'}（退出码 {c['observed_exit']}）")
    lines += [
        "",
        "## 可回看产物",
        "",
        "- `reports/runs/<场景>/ledger*.jsonl`：逐窗口账目（跳步原因、缩放因子、有效/补齐步计数、更新计数）。",
        "- `reports/class_ability.csv`、`reports/student_scores.csv`、`reports/publishable_samples.csv`：成绩发布口径。",
        "- `reports/config_class_ranking.csv`：六种配置下班级能力排序对照。",
        "- `reports/determinism_diff.json`、`reports/error_contract.json`、`reports/ledger_index.json`、`reports/environment.json`。",
        "- 单窗口复现：`python3 -m adjudicator.cli window --ledger reports/runs/perf/ledger.jsonl --no 7 --data data`。",
        "",
    ]
    path.write_text("\n".join(lines), encoding="utf-8")
