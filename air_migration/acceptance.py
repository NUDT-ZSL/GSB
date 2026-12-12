from __future__ import annotations

import csv
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import DIRECT, RESOURCE, SPARSE, STRICT, SUFFICIENT


def _read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _add(checks: list[dict[str, Any]], check_id: str, requirement: str, passed: bool, detail: Any) -> None:
    checks.append({"id": check_id, "requirement": requirement, "pass": bool(passed), "detail": detail})


def _csv_rows(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def validate_output_dir(output_dir: Path | str) -> dict[str, Any]:
    out = Path(output_dir).resolve()
    checks: list[dict[str, Any]] = []
    summary_path = out / "summary.json"
    decisions_path = out / "decisions.json"
    if not summary_path.exists() or not decisions_path.exists():
        result = {
            "passed": False,
            "generated_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "checks": [{"id": "artifacts", "requirement": "summary and decisions exist", "pass": False, "detail": str(out)}],
        }
        (out / "acceptance.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        return result

    summary = _read_json(summary_path)
    decisions = _read_json(decisions_path)
    stations = summary.get("stations", [])
    decision_by_station = {item["station_id"]: item for item in decisions.get("decisions", [])}

    required_files = [
        "summary.json",
        "decisions.json",
        "diagnostics.md",
        "source_holdout_record.json",
        "model_versions.json",
        "class_metrics.csv",
        "confusion_matrices.csv",
        "station_cross_tabs.csv",
        "missingness_audit.csv",
        "drift_feature_metrics.csv",
        "calibration_field_differences.csv",
        "sample_size_curves.csv",
        "condition_evaluations.csv",
        "models/model_registry.sqlite3",
    ]
    missing_files = [name for name in required_files if not (out / name).exists()]
    _add(checks, "req8_outputs", "输出模型、指标、混判、诊断、样本量与版本台账", not missing_files, {"missing": missing_files})

    manifest = summary.get("data_loading", {}).get("manifest", {})
    source_total = sum(int(item["n_total"]) for item in manifest.get("source_stations", []))
    source_scale_ok = 60000 <= source_total <= 200000
    target_scale_details = []
    target_scale_ok = True
    for item in manifest.get("target_stations", []):
        labeled = int(item["n_labeled_total"])
        unlabeled = int(item["n_unlabeled"])
        ok = 100 <= labeled <= 800 and 20000 <= unlabeled <= 60000
        target_scale_ok = target_scale_ok and ok
        target_scale_details.append({"station_id": item["station_id"], "labeled": labeled, "unlabeled": unlabeled, "ok": ok})
    _add(checks, "req1_scale", "源站6万-20万、目标标注100-800、无标注2万-6万", source_scale_ok and target_scale_ok,
         {"source_total": source_total, "targets": target_scale_details})

    source_metrics = summary.get("source", {}).get("metrics", {})
    source_f1 = float(source_metrics.get("macro_f1", 0.0))
    _add(checks, "req3_source_f1", "源站留出宏F1不低于0.75", source_f1 >= STRICT["source_macro_f1"], {"macro_f1": source_f1})

    inconsistent_decisions: list[str] = []
    sparse_failures: list[str] = []
    sample_issues: list[str] = []
    accepted_gap_issues: list[str] = []
    strict_issues: list[str] = []
    column_issues: list[str] = []
    eligible_sufficient: list[dict[str, Any]] = []

    for station in stations:
        sid = station["station_id"]
        decision = station["decision"]
        baseline = station.get("baseline_metrics", {})
        selected = station.get("selected_metrics", {})
        estimate = station.get("sample_estimate_strict", {})
        sparse = station.get("conditions", {}).get("sparse", {})
        sufficient = station.get("conditions", {}).get("sufficient", {})
        shift = station.get("shift_report", {})
        annotation_n = int(station.get("annotation", {}).get("n_labeled_total", 0))

        if decision not in {"direct_reuse", "retrain_required", "unavailable"}:
            inconsistent_decisions.append(f"{sid}: invalid decision {decision}")

        if decision == "direct_reuse":
            if not (baseline.get("macro_f1", 0.0) >= DIRECT["macro_f1"] and baseline.get("heavy_recall", 0.0) >= DIRECT["heavy_recall"]):
                inconsistent_decisions.append(f"{sid}: direct thresholds not met")
            if not (selected.get("heavy_recall", 0.0) >= STRICT["heavy_recall"] and selected.get("macro_f1", 0.0) >= STRICT["macro_f1"] and selected.get("min_class_recall", 0.0) >= STRICT["min_class_recall"]):
                strict_issues.append(f"{sid}: direct selected strict thresholds")
            gap = float(station.get("source_target_macro_gap_baseline", 1.0))
            if gap > STRICT["source_target_macro_gap"] + 1e-9:
                accepted_gap_issues.append(f"{sid}: gap {gap:.4f}")
        elif decision == "retrain_required":
            if not (selected.get("heavy_recall", 0.0) >= STRICT["heavy_recall"]
                    and selected.get("macro_f1", 0.0) >= STRICT["macro_f1"]
                    and selected.get("min_class_recall", 0.0) >= STRICT["min_class_recall"]):
                inconsistent_decisions.append(f"{sid}: retrain record does not meet strict limits")
                strict_issues.append(f"{sid}: retrain strict thresholds")
            if selected.get("heavy_recall", 0.0) < STRICT["heavy_recall"]:
                inconsistent_decisions.append(f"{sid}: missing retrain heavy recall 0.78 record")
            for repeat in station.get("repeat_checks", []):
                if float(repeat.get("heavy_recall", 0.0)) < STRICT["heavy_recall"] - 1e-9:
                    strict_issues.append(f"{sid}: repeat seed {repeat.get('seed')} heavy recall {repeat.get('heavy_recall')}")
            gap = float(station.get("source_target_macro_gap_candidate", 1.0))
            if gap > STRICT["source_target_macro_gap"] + 1e-9:
                accepted_gap_issues.append(f"{sid}: gap {gap:.4f}")
        elif decision == "unavailable":
            drift_ok = bool(shift.get("exceeds_hard_cap", False)) and float(shift.get("shift_index", 0.0)) > float(shift.get("declared_hard_cap", 0.25))
            shortage_ok = annotation_n < int(estimate.get("minimum_training_samples_estimate", 10**9)) or int(estimate.get("ci_lower", 0)) > annotation_n
            if not (drift_ok or shortage_ok):
                inconsistent_decisions.append(f"{sid}: unavailable without drift-cap or annotation-shortage evidence")

        if not estimate.get("ci_lower") is None and not estimate.get("ci_upper") is None:
            if float(estimate["ci_lower"]) > float(estimate["ci_upper"]) + 1e-9:
                sample_issues.append(f"{sid}: CI reversed")
        else:
            sample_issues.append(f"{sid}: missing CI")
        if 100 <= annotation_n <= 300 and (estimate.get("ci_lower") is None or estimate.get("ci_upper") is None):
            sample_issues.append(f"{sid}: 100-300 annotations without CI")
        if not bool(estimate.get("bin_alignment_ok", False)) or int(estimate.get("bin_deviation", 99)) > 1:
            sample_issues.append(f"{sid}: bin alignment deviation {estimate.get('bin_deviation')}")

        if not sparse.get("pass", False):
            sparse_failures.append(f"{sid}: sparse metrics {sparse.get('heavy_recall')}/{sparse.get('macro_f1')}")
        if sparse.get("existing_model_direct_use", True):
            sparse_failures.append(f"{sid}: sparse regime used direct existing model")
        if float(sparse.get("heavy_recall", 0.0)) < SPARSE["heavy_recall"] - 1e-9 or float(sparse.get("macro_f1", 0.0)) < SPARSE["macro_f1"] - 1e-9:
            sparse_failures.append(f"{sid}: sparse relaxed limits")

        if sufficient.get("eligible", False):
            eligible_sufficient.append({"station_id": sid, "macro_f1": float(sufficient.get("macro_f1", 0.0)), "gap": float(sufficient.get("source_target_macro_gap", 1.0)), "pass": bool(sufficient.get("pass"))})
            if not sufficient.get("pass", False):
                accepted_gap_issues.append(f"{sid}: sufficient condition failed")
            if float(sufficient.get("source_target_macro_gap", 1.0)) > SUFFICIENT["source_target_macro_gap"] + 1e-9:
                accepted_gap_issues.append(f"{sid}: sufficient gap > 0.07")

        selected_version = station.get("selected_model_version")
        metadata_path = out / "models" / str(selected_version) / "metadata.json"
        if metadata_path.exists():
            metadata = _read_json(metadata_path)
            if list(metadata.get("feature_columns", [])) != list(station.get("feature_columns", [])):
                column_issues.append(f"{sid}: selected model feature set differs from evaluation schema")
            if not (out / "models" / str(selected_version) / "model.npz").exists():
                column_issues.append(f"{sid}: model.npz missing")
        else:
            column_issues.append(f"{sid}: selected model metadata missing {selected_version}")

    _add(checks, "req4_decisions", "三档裁决与依据一致且非全部暂不可用",
         not inconsistent_decisions and any(st["decision"] != "unavailable" for st in stations),
         {"inconsistent": inconsistent_decisions, "decision_counts": {d: sum(1 for st in stations if st["decision"] == d) for d in ["direct_reuse", "retrain_required", "unavailable"]}})
    _add(checks, "req2_accepted_strict", "可沿用/需重训站点满足重度召回0.78、宏F10.72、最低召回0.55", not strict_issues, {"issues": strict_issues})
    _add(checks, "req3_gap", "可上线站点源-目标宏F1差不超过0.10", not accepted_gap_issues, {"issues": accepted_gap_issues})
    pairwise_gap_issue = None
    if len(eligible_sufficient) >= 2:
        macros = [item["macro_f1"] for item in eligible_sufficient]
        pairwise_gap = max(macros) - min(macros)
        if pairwise_gap > SUFFICIENT["source_target_macro_gap"] + 1e-9:
            pairwise_gap_issue = f"eligible target macro gap {pairwise_gap:.4f}"
    _add(checks, "req6_sufficient", "600-800条充分条件沿用严格界限且两站宏F1差≤0.07",
         all(item["pass"] for item in eligible_sufficient) and pairwise_gap_issue is None and len(eligible_sufficient) >= 1,
         {"eligible": eligible_sufficient, "pairwise_issue": pairwise_gap_issue})
    _add(checks, "req5_sample_size", "每站样本量估计、区间与分档一致性", not sample_issues, {"issues": sample_issues})
    _add(checks, "req6_sparse", "100-200条/20%缺失稀疏条件满足放宽界限且无直接沿用", not sparse_failures, {"failures": sparse_failures})
    _add(checks, "req1_schema", "训练与留出特征列集合一致且模型产物可回查", not column_issues, {"issues": column_issues})

    confusion_path = out / "confusion_matrices.csv"
    confusion_rows = _csv_rows(confusion_path) if confusion_path.exists() else []
    grouped: dict[tuple[str, str], list[dict[str, str]]] = {}
    for row in confusion_rows:
        grouped.setdefault((row.get("station_id", ""), row.get("regime", "")), []).append(row)
    cross_issues = []
    for key, rows in grouped.items():
        if len(rows) != 9:
            cross_issues.append(f"{key}: {len(rows)} cross cells")
    if not confusion_rows:
        cross_issues.append("no confusion rows")
    _add(checks, "req7_confusion", "按站点与等级交叉的9格混判统计完整", not cross_issues, {"groups": len(grouped), "issues": cross_issues[:20]})

    diagnostics_text = (out / "diagnostics.md").read_text(encoding="utf-8") if (out / "diagnostics.md").exists() else ""
    diagnostic_terms = ["重污染漏判", "PSI", "校准", "置信区间", "诊断结论"]
    diagnostic_missing = [term for term in diagnostic_terms if term not in diagnostics_text]
    for station in stations:
        if station["station_id"] not in diagnostics_text:
            diagnostic_missing.append(station["station_id"])
    _add(checks, "req7_diagnostics", "每站漏判、偏移与校准差异可读且与裁决一致", not diagnostic_missing, {"missing": diagnostic_missing})

    registry_path = out / "models" / "model_registry.sqlite3"
    registry_ok = False
    registry_detail: dict[str, Any] = {}
    if registry_path.exists():
        conn = sqlite3.connect(f"file:{registry_path}?mode=ro", uri=True)
        try:
            model_count = conn.execute("SELECT COUNT(*) FROM models").fetchone()[0]
            evaluation_count = conn.execute("SELECT COUNT(*) FROM evaluations").fetchone()[0]
            station_count = conn.execute("SELECT COUNT(DISTINCT station_id) FROM models").fetchone()[0]
            registry_ok = model_count >= 9 and evaluation_count >= 9 and station_count >= 4
            registry_detail = {"models": model_count, "evaluations": evaluation_count, "station_ids": station_count}
        finally:
            conn.close()
    versions = _read_json(out / "model_versions.json") if (out / "model_versions.json").exists() else []
    missing_model_files = [item.get("model_path", "") for item in versions if not Path(item.get("model_path", "")).exists()]
    _add(checks, "req8_version_registry", "既有模型与按站模型、指标和版本可按站回查", registry_ok and not missing_model_files,
         {**registry_detail, "missing_model_files": missing_model_files[:10], "version_records": len(versions)})

    resource = summary.get("resource", {})
    elapsed = float(resource.get("elapsed_seconds", 10**9))
    rss = float(resource.get("peak_rss_mib", 10**9))
    resource_ok = elapsed <= RESOURCE["strict_elapsed_seconds"] and rss <= RESOURCE["strict_rss_mib"]
    _add(checks, "req8_resources", "12分钟/700MiB组合内完成", resource_ok, resource)

    passed = all(bool(check["pass"]) for check in checks)
    result = {
        "passed": passed,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "protocol_version": summary.get("protocol_version"),
        "check_count": len(checks),
        "passed_check_count": sum(1 for check in checks if check["pass"]),
        "checks": checks,
        "interpretation": {
            "actionable_stations": [st["station_id"] for st in stations if st["decision"] != "unavailable"],
            "unavailable_stations": [st["station_id"] for st in stations if st["decision"] == "unavailable"],
            "policy": "暂不可用站点按要求4保留偏移/标注不足证据，不进入可上线指标集合；其余站点的严格指标、源站差距、稀疏与充分条件均独立校验。",
        },
    }
    (out / "acceptance.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result
