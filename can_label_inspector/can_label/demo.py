"""Generate all fixed-seed cases, run inspection+evaluation and verify determinism."""
from __future__ import annotations

import hashlib
import shutil
import tempfile
from pathlib import Path

from .jsonio import write_json
from .pipeline import DEFAULT_INSPECT_CONFIG, run_inspection
from .sample_gen import build_case_spec, generate_all, load_generation_config, render_case


def _sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _hash_tree(root):
    root = Path(root)
    entries = {}
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        entries[str(path.relative_to(root))] = _sha256_file(path)
    return entries


def _check_injected_defects(gt, ano_doc):
    checks = []
    anomaly_by_type_index = {}
    for anomaly in ano_doc["anomalies"]:
        key = (anomaly["type"], anomaly.get("design_char_index"))
        anomaly_by_type_index.setdefault(key, []).append(anomaly)
    for defect in gt.get("injected_defects", []):
        dtype = defect["type"]
        if dtype == "spacing_jump":
            expected_index = int(defect["after_char_index"]) + 1
            found = any(a["type"] == "spacing_jump"
                        and a.get("design_char_index") == expected_index
                        for a in ano_doc["anomalies"])
            detail = f"after char {defect['after_char_index']} -> design index {expected_index}"
        else:
            expected_index = int(defect["char_index"])
            found = any(a["type"] == dtype
                        and a.get("design_char_index") == expected_index
                        for a in ano_doc["anomalies"])
            detail = f"line={defect.get('line_id')} char={defect.get('char')} " \
                     f"design_index={expected_index}"
        checks.append({"check": f"detect_{dtype}_{defect.get('line_id')}",
                       "passed": bool(found), "detail": detail})
    if gt.get("plate_offsets"):
        for plate, offset in gt["plate_offsets"].items():
            target_dx, target_dy = float(offset[0]), float(offset[1])
            match = None
            for anomaly in ano_doc["anomalies"]:
                if anomaly["type"] != "registration_offset" or \
                        anomaly.get("plate") != plate:
                    continue
                meas = anomaly["measurements"]
                if abs(meas["offset_dx_px"] - target_dx) <= 2.0 and \
                        abs(meas["offset_dy_px"] - target_dy) <= 2.0:
                    match = anomaly["anomaly_id"]
                    break
            checks.append({
                "check": f"registration_offset_{plate}",
                "passed": match is not None,
                "detail": f"injected={offset}, matched_anomaly={match}",
            })
    return checks


def run_demo(config_path, out_dir="output", fail_on_check=False):
    config_path = str(config_path)
    out_root = Path(out_dir).resolve()
    samples_root = out_root / "samples"
    runs_root = out_root / "runs"
    out_root.mkdir(parents=True, exist_ok=True)

    cfg, generated = generate_all(config_path=config_path, out_root=samples_root)
    per_case = []
    for item in generated:
        case = item["case"]
        run_dir = runs_root / case
        result = run_inspection(
            image_path=item["image"],
            design_path=item["design"],
            plates_config_path=item["plates_config"],
            config_path=str(DEFAULT_INSPECT_CONFIG),
            ground_truth_path=item["ground_truth"],
            out_dir=run_dir,
        )
        defect_checks = _check_injected_defects(
            _load_gt(item["ground_truth"]), result["anomalies"])
        report = result["report"]
        all_checks = list(report["acceptance_checks"]) + defect_checks
        case_summary = {
            "case": case,
            "sample_dir": item["case_dir"],
            "run_dir": str(run_dir),
            "metrics": report["metrics"],
            "anomaly_types": result["anomalies"]["summary"]["by_type"],
            "anomaly_count": result["anomalies"]["summary"]["total_anomalies"],
            "acceptance_checks": all_checks,
            "all_passed": all(c["passed"] for c in all_checks),
            "missed_chars": report["missed_chars"],
            "line_attributions": report["line_attributions"],
        }
        per_case.append(case_summary)
        write_json(run_dir / "acceptance_checks.json",
                   {"case": case, "checks": all_checks})

    determinism = _determinism_checks(cfg, generated[0], out_root)
    overall_passed = all(case["all_passed"] for case in per_case) \
        and determinism["all_passed"]
    summary = {
        "schema": "can-label-acceptance-summary/v1",
        "config": config_path,
        "seed": cfg["seed"],
        "all_passed": overall_passed,
        "determinism": determinism,
        "cases": [{k: v for k, v in case.items()
                   if k not in {"missed_chars", "line_attributions"}}
                  for case in per_case],
        "details": per_case,
    }
    write_json(out_root / "acceptance_summary.json", summary)
    _print_table(summary, out_root)
    if fail_on_check and not overall_passed:
        raise SystemExit(1)
    return summary


def _load_gt(path):
    from .jsonio import load_json
    return load_json(path)


def _determinism_checks(cfg, base_item, out_root):
    checks = []
    with tempfile.TemporaryDirectory(prefix="canlabel_det_") as tmp:
        tmp = Path(tmp)
        spec_a = build_case_spec("base", cfg)
        dir_a = tmp / "gen_a"
        dir_b = tmp / "gen_b"
        render_case(spec_a, dir_a)
        render_case(build_case_spec("base", cfg), dir_b)
        hash_a = _hash_tree(dir_a)
        hash_b = _hash_tree(dir_b)
        gen_ok = hash_a == hash_b
        checks.append({"check": "generation_byte_identical", "passed": gen_ok,
                       "detail": f"files={len(hash_a)}"})

        run_a = tmp / "run_a"
        run_b = tmp / "run_b"
        run_inspection(base_item["image"], base_item["design"],
                       base_item["plates_config"],
                       config_path=str(DEFAULT_INSPECT_CONFIG), out_dir=run_a)
        run_inspection(base_item["image"], base_item["design"],
                       base_item["plates_config"],
                       config_path=str(DEFAULT_INSPECT_CONFIG), out_dir=run_b)
        compare_files = ["char_localization.json", "print_anomalies.json",
                         "candidate_mask.png"]
        insp_ok = True
        details = {}
        for name in compare_files:
            ha = _sha256_file(run_a / name)
            hb = _sha256_file(run_b / name)
            same = ha == hb
            details[name] = {"identical": same, "sha256": ha}
            insp_ok = insp_ok and same
        checks.append({"check": "inspection_byte_identical", "passed": insp_ok,
                       "detail": details})
    return {"all_passed": all(c["passed"] for c in checks), "checks": checks}


def _print_table(summary, out_root):
    print("\n=== CAN label inspection acceptance ===")
    header = f"{'case':<18}{'lineRec':>9}{'charRec':>9}{'meanErr':>9}" \
             f"{'anom':>6}{'checks':>9}"
    print(header)
    for case in summary["details"]:
        m = case["metrics"]
        total_checks = len(case["acceptance_checks"])
        passed_checks = sum(1 for c in case["acceptance_checks"] if c["passed"])
        print(f"{case['case']:<18}{m['line_recall']:>9.3f}"
              f"{m['char_recall']:>9.3f}"
              f"{(m['char_mean_error_px'] if m['char_mean_error_px'] is not None else -1):>9.2f}"
              f"{case['anomaly_count']:>6}{passed_checks:>5}/{total_checks:<3}")
    det = summary["determinism"]
    print("determinism:", "PASS" if det["all_passed"] else "FAIL")
    for check in det["checks"]:
        print(f"  - {check['check']}: {'PASS' if check['passed'] else 'FAIL'}")
    print("overall:", "PASS" if summary["all_passed"] else "FAIL")
    print(f"summary written to {Path(out_root) / 'acceptance_summary.json'}")
