"""验收核对：以合成真值核对掩膜 IoU、文字笔画保留率与三类场景，并自检 E_DECODE/E_SCHEMA。"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from .config import (
    ACCEPTANCE_JSON,
    ACCEPTANCE_MD,
    BAD_FIXTURES_DIR,
    ERROR_LIST_JSON,
    SEARCH_MANIFEST,
    VERDICTS_SORTED_JSON,
    ensure_dirs,
)
from .errors import E_DECODE, E_SCHEMA, WorkbenchError, require_fields, require_page_ref
from .imaging import dilate, load_gray, load_mask, load_rgb, read_json, write_json
from .pipeline import load_manifest, sample_dir_of
from .review import read_verdicts, sorted_verdicts
from .store import current_version, page_dir


SCENARIO_GATES: dict[str, dict[str, float]] = {
    "seal_covers_stroke": {
        "seal_iou_min": 0.90, "text_recall_min": 0.90, "covered_recall_min": 0.80,
    },
    "seal_blank_only": {
        "seal_iou_min": 0.90, "text_recall_min": 0.97,
        "false_text_in_seal_max": 500.0,
    },
    "crease_through_seal": {
        "seal_iou_min": 0.90, "text_recall_min": 0.97,
        "crease_reduction_min": 0.50, "bg_red_residual_max": 12.0,
    },
    "two_strokes_under_seal": {
        "seal_iou_min": 0.90, "text_recall_min": 0.90, "covered_recall_min": 0.78,
    },
    "whole_stroke_covered_review": {},
}

REQUIRED_SCENARIOS = ["seal_covers_stroke", "seal_blank_only", "crease_through_seal"]


def _iou(a: np.ndarray, b: np.ndarray) -> float:
    inter = float(np.logical_and(a, b).sum())
    union = float(np.logical_or(a, b).sum())
    return inter / union if union else 1.0


def _prf(pred: np.ndarray, gt: np.ndarray) -> dict[str, float]:
    tp = float(np.logical_and(pred, gt).sum())
    return {
        "iou": round(_iou(pred, gt), 4),
        "precision": round(tp / max(float(pred.sum()), 1), 4),
        "recall": round(tp / max(float(gt.sum()), 1), 4),
        "dice": round(2 * tp / max(float(pred.sum() + gt.sum()), 1), 4),
    }


def _error_selftest(checks: list[dict[str, Any]]) -> None:
    # E_DECODE：损坏图像
    try:
        load_rgb(BAD_FIXTURES_DIR / "corrupt_scan.png", page_id="BAD_DECODE", field_path="scan")
        checks.append({"check": "E_DECODE_corrupt_image", "passed": False,
                       "detail": "损坏 PNG 未触发 E_DECODE"})
    except WorkbenchError as exc:
        ok = exc.code == E_DECODE and exc.page_id == "BAD_DECODE" and exc.field_path == "scan"
        checks.append({"check": "E_DECODE_corrupt_image", "passed": bool(ok),
                       "detail": f"{exc.code}: {exc}"})
    # E_SCHEMA：清单缺 page_id
    try:
        bad = read_json(BAD_FIXTURES_DIR / "bad_manifest_schema.json")
        require_page_ref(bad["pages"][0], index=0,
                         source=BAD_FIXTURES_DIR / "bad_manifest_schema.json")
        checks.append({"check": "E_SCHEMA_missing_page_id", "passed": False,
                       "detail": "缺少 page_id 未触发 E_SCHEMA"})
    except WorkbenchError as exc:
        ok = exc.code == E_SCHEMA and "page_id" in (exc.field_path or "")
        checks.append({"check": "E_SCHEMA_missing_page_id", "passed": bool(ok),
                       "detail": f"{exc.code} field={exc.field_path} page={exc.page_id}"})
    # E_SCHEMA：meta 缺字段并指出页面标识与字段路径
    try:
        bad_meta = read_json(BAD_FIXTURES_DIR / "bad_meta_schema.json")
        require_fields(bad_meta, ["page_id", "seed"], page_id="BAD_META",
                       path_prefix="meta", source=BAD_FIXTURES_DIR / "bad_meta_schema.json")
        checks.append({"check": "E_SCHEMA_missing_meta_field", "passed": False,
                       "detail": "meta 缺字段未触发 E_SCHEMA"})
    except WorkbenchError as exc:
        ok = exc.code == E_SCHEMA and exc.page_id == "BAD_META" and exc.field_path == "meta.page_id"
        checks.append({"check": "E_SCHEMA_missing_meta_field", "passed": bool(ok),
                       "detail": f"{exc.code} page={exc.page_id} field={exc.field_path}"})


def _workflow_checks(checks: list[dict[str, Any]], page_metrics: dict[str, dict[str, Any]]) -> None:
    # 误差清单按页面标识稳定排序
    if ERROR_LIST_JSON.exists():
        lst = read_json(ERROR_LIST_JSON)
        order = lst.get("page_order", [])
        checks.append({"check": "error_list_sorted_by_page_id",
                       "passed": order == sorted(order), "detail": str(order)})
    else:
        checks.append({"check": "error_list_sorted_by_page_id", "passed": False, "detail": "误差清单不存在"})

    p04 = page_metrics.get("P04_whole_stroke_hidden")
    if p04:
        checks.append({"check": "P04_flagged_for_review",
                       "passed": bool(p04["report_review_required"]),
                       "detail": ";".join(p04["trigger_codes"]) or "无触发"})

    verdicts = read_verdicts()
    if verdicts:
        ordered = sorted_verdicts()
        stable = [v["verdict_id"] for v in ordered] == [v["verdict_id"] for v in sorted(
            verdicts, key=lambda v: (v.get("page_id", ""), v.get("created_at", ""), v.get("verdict_seq", 0)))]
        checks.append({"check": "verdicts_stable_sorted", "passed": bool(stable),
                       "detail": f"{len(verdicts)} 条裁决，台账 {VERDICTS_SORTED_JSON.name}"})
        p04_vs = [v for v in verdicts if v["page_id"] == "P04_whole_stroke_hidden"]
        cur04 = current_version("P04_whole_stroke_hidden")
        p04_reject_bound = any(v["decision"] == "reject"
                               and int(v.get("mask_version_num", -1)) == cur04 for v in p04_vs)
        checks.append({"check": "P04_reject_bound_to_current_version",
                       "passed": bool(p04_reject_bound),
                       "detail": f"current=v{cur04}, verdicts={[(v['decision'], v['mask_version']) for v in p04_vs]}"})
        if SEARCH_MANIFEST.exists():
            sm = read_json(SEARCH_MANIFEST)
            admitted = set(sm.get("admitted_page_ids", []))
            p04_excluded = "P04_whole_stroke_hidden" not in admitted
            core_admitted = all(p in admitted for p in
                                ["P01_seal_on_stroke", "P02_seal_blank", "P03_crease_through_seal",
                                 "P05_two_stroke_crossing"])
            checks.append({"check": "search_library_excludes_rejected_P04",
                           "passed": bool(p04_excluded and core_admitted),
                           "detail": f"admitted={sorted(admitted)}"})
        else:
            checks.append({"check": "search_library_excludes_rejected_P04", "passed": False,
                           "detail": "search_manifest 不存在"})
    else:
        checks.append({"check": "verdicts_present", "passed": False,
                       "detail": "尚无复核裁决记录（运行 review 命令后重跑 verify）"})


def run_acceptance(*, core_only: bool = False) -> dict[str, Any]:
    ensure_dirs()
    manifest = load_manifest()
    checks: list[dict[str, Any]] = []
    page_metrics: dict[str, dict[str, Any]] = {}

    for entry in manifest["pages"]:
        pid = entry["page_id"]
        sdir = sample_dir_of(entry)
        n = current_version(pid)
        if n == 0:
            checks.append({"check": f"{pid}_processed", "passed": False, "detail": "未找到处理产物"})
            continue
        pdir = page_dir(pid)
        pred_seal = load_mask(pdir / "masks" / f"seal_mask_v{n}.png", page_id=pid, field_path="seal_mask")
        pred_text = load_mask(pdir / "masks" / f"text_mask_v{n}.png", page_id=pid, field_path="text_mask")
        gt_seal = load_mask(sdir / "seal_gt.png", page_id=pid, field_path="seal_gt")
        gt_text = load_mask(sdir / "text_gt.png", page_id=pid, field_path="text_gt")
        gt_crease = load_mask(sdir / "crease_gt.png", page_id=pid, field_path="crease_gt")
        assign = load_gray(pdir / "masks" / f"cross_assignment_v{n}.png",
                           page_id=pid, field_path="cross_assignment")
        bg_out = load_rgb(pdir / "layers" / f"background_v{n}.png", page_id=pid, field_path="background")
        bg_gt = load_rgb(sdir / "background_gt.png", page_id=pid, field_path="background_gt")
        report = read_json(pdir / "reports" / f"error_report_v{n}.json")
        m = report["metrics"]

        seal_prf = _prf(pred_seal, gt_seal)
        text_prf = _prf(pred_text, gt_text)
        covered_gt = gt_text & gt_seal
        covered_recall = round(float((pred_text & covered_gt).sum()) / max(int(covered_gt.sum()), 1), 4)
        outside_gt = gt_text & ~gt_seal
        outside_recall = round(float((pred_text & outside_gt).sum()) / max(int(outside_gt.sum()), 1), 4)
        assign_text = assign == 1
        assign_prf = _prf(assign_text, gt_text & gt_seal)
        region = dilate(pred_seal, 3) | dilate(gt_crease, 2)
        bg_mae = round(float(np.abs(bg_out.astype(np.int16) - bg_gt.astype(np.int16))[region].mean()), 3)
        false_text_in_seal = int((pred_text & gt_seal & ~gt_text).sum())

        pm = {
            "page_id": pid, "scenario": report.get("scenario"), "version": f"v{n}",
            "seal_vs_gt": seal_prf, "text_vs_gt": text_prf,
            "covered_stroke_recall": covered_recall,
            "outside_stroke_recall": outside_recall,
            "cross_assignment_vs_overlap_gt": assign_prf,
            "false_text_pixels_in_seal": false_text_in_seal,
            "background_mae_over_repair_region_vs_gt": bg_mae,
            "report_review_required": bool(report.get("review_required")),
            "trigger_codes": [t["code"] for t in report.get("review_triggers", [])],
            "self_metrics": {k: m[k] for k in (
                "reconstructed_break_count", "suspected_deleted_strokes",
                "crossing_text_ratio", "crossing_assignment_conf_mean",
                "bg_red_residual_mean", "bg_crease_edge_after",
                "bg_crease_reduction_ratio") if k in m},
        }
        page_metrics[pid] = pm

        gates = SCENARIO_GATES.get(report.get("scenario", ""), {})
        for metric, threshold in gates.items():
            if metric == "seal_iou_min":
                value, ok = seal_prf["iou"], seal_prf["iou"] >= threshold
            elif metric == "text_recall_min":
                value, ok = text_prf["recall"], text_prf["recall"] >= threshold
            elif metric == "covered_recall_min":
                value, ok = covered_recall, covered_recall >= threshold
            elif metric == "false_text_in_seal_max":
                value, ok = false_text_in_seal, false_text_in_seal <= threshold
            elif metric == "crease_reduction_min":
                value, ok = m.get("bg_crease_reduction_ratio", 0), m.get("bg_crease_reduction_ratio", 0) >= threshold
            elif metric == "bg_red_residual_max":
                value, ok = m.get("bg_red_residual_mean", 999), m.get("bg_red_residual_mean", 999) <= threshold
            else:
                continue
            checks.append({"check": f"{pid}:{metric}", "page_id": pid,
                           "value": round(float(value), 4), "threshold": threshold,
                           "passed": bool(ok), "detail": f"{metric}={value:.4f} gate {metric} {threshold}"})

    _error_selftest(checks)
    if not core_only:
        _workflow_checks(checks, page_metrics)

    metric_checks = [c for c in checks if c["check"].endswith(("min", "max")) or ":seal_iou" in c["check"]]
    core_scenario_pages = [pid for pid, pm in page_metrics.items()
                           if pm["scenario"] in REQUIRED_SCENARIOS]
    core_pass = all(c["passed"] for c in checks if c.get("page_id") in
                    ["P01_seal_on_stroke", "P02_seal_blank", "P03_crease_through_seal",
                     "P05_two_stroke_crossing"]) and all(
        c["passed"] for c in checks if c["check"].startswith("E_"))
    workflow_check_names = ("error_list_sorted_by_page_id", "P04_flagged_for_review",
                           "verdicts_stable_sorted",
                           "P04_reject_bound_to_current_version",
                           "search_library_excludes_rejected_P04")
    workflow_pass = all(c["passed"] for c in checks if c["check"] in workflow_check_names)
    if core_only:
        workflow_pass = True
    passed = core_pass and workflow_pass

    report = {
        "schema": "acceptance_report/v1",
        "passed": passed,
        "core_metric_gates_passed": core_pass,
        "workflow_gates_passed": workflow_pass,
        "required_scenarios_present": core_scenario_pages,
        "page_metrics": page_metrics,
        "checks": checks,
    }
    write_json(ACCEPTANCE_JSON, report)
    ACCEPTANCE_MD.write_text(_render_md(report), encoding="utf-8")
    report["summary_md"] = _render_console(report)
    return report


def _render_md(report: dict[str, Any]) -> str:
    lines = ["# 验收核对报告（合成真值）", "",
             f"总体结论：{'✅ 通过' if report['passed'] else '❌ 未通过'}",
             f"核心指标/错误码门禁：{'通过' if report['core_metric_gates_passed'] else '未通过'}；"
             f"复核工作流门禁：{'通过' if report['workflow_gates_passed'] else '未通过'}", "",
             "## 逐页真值核对", "",
             "| 页面 | 场景 | 版本 | 印章IoU | 印章Prec | 印章Rec | 文字Recall | 覆盖笔画Recall | 章外笔画Recall | 交叉归属Recall | 章内误判文字px | 背景MAE | 复核 |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for pid, pm in report["page_metrics"].items():
        s, t, a = pm["seal_vs_gt"], pm["text_vs_gt"], pm["cross_assignment_vs_overlap_gt"]
        lines.append(
            f"| {pid} | {pm['scenario']} | {pm['version']} | {s['iou']:.4f} | {s['precision']:.4f} | "
            f"{s['recall']:.4f} | {t['recall']:.4f} | {pm['covered_stroke_recall']:.4f} | "
            f"{pm['outside_stroke_recall']:.4f} | {a['recall']:.4f} | "
            f"{pm['false_text_pixels_in_seal']} | {pm['background_mae_over_repair_region_vs_gt']} | "
            f"{'是' if pm['report_review_required'] else '否'} |"
        )
    lines += ["", "## 检查项", "", "| 检查 | 结果 | 明细 |", "|---|---|---|"]
    for c in report["checks"]:
        lines.append(f"| {c['check']} | {'PASS' if c['passed'] else 'FAIL'} | {str(c.get('detail',''))[:160]} |")
    return "\n".join(lines) + "\n"


def _render_console(report: dict[str, Any]) -> str:
    out = ["", "=" * 78, "验收核对", "=" * 78]
    for pid, pm in report["page_metrics"].items():
        s, t = pm["seal_vs_gt"], pm["text_vs_gt"]
        out.append(
            f"{pid:<28} {pm['scenario']:<28} sealIoU={s['iou']:.3f} textRec={t['recall']:.3f} "
            f"coveredRec={pm['covered_stroke_recall']:.3f} outsideRec={pm['outside_stroke_recall']:.3f} "
            f"bgMAE={pm['background_mae_over_repair_region_vs_gt']:.2f} "
            f"review={'Y' if pm['report_review_required'] else 'N'}")
    fails = [c for c in report["checks"] if not c["passed"]]
    out.append("-" * 78)
    for c in report["checks"]:
        mark = "PASS" if c["passed"] else "FAIL"
        out.append(f"[{mark}] {c['check']} :: {str(c.get('detail',''))[:120]}")
    out.append("=" * 78)
    out.append("ACCEPTANCE " + ("PASSED ✅" if report["passed"] else f"FAILED ({len(fails)} checks) ❌"))
    return "\n".join(out)
