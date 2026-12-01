from __future__ import annotations

import copy
import sqlite3
from pathlib import Path
from typing import Any

from .config import load_plan_config, load_sample_config
from .errors import ConfigError
from .pipeline import PROJECT_ROOT, run_all, run_generation
from .util import read_json, write_json


DEFAULT_SAMPLE = PROJECT_ROOT / "configs" / "default_drill.json"
DEFAULT_PLAN = PROJECT_ROOT / "configs" / "plan_night.json"


def _file_bytes(path: Path) -> bytes:
    return Path(path).read_bytes()


def _check(checks: list[dict[str, Any]], name: str, ok: bool, detail: str = "") -> None:
    checks.append({"name": name, "ok": bool(ok), "detail": detail})


def _write_case_configs(root: Path) -> tuple[Path, Path, Path]:
    cases = root / "cases"
    cases.mkdir(parents=True, exist_ok=True)
    base_sample = read_json(DEFAULT_SAMPLE)
    plan = read_json(DEFAULT_PLAN)
    plan_path = cases / "plan_acceptance.json"
    write_json(plan_path, plan)

    ordered = copy.deepcopy(base_sample)
    ordered.update({
        "sample_id": "selftest_ordered_baseline",
        "seed": 1102,
        "duration_s": 26.0,
    })
    ordered["events"] = [
        {
            "id": "ALARM_OK", "type": "alarm", "start_s": 1.8, "end_s": 5.4,
            "azimuth_deg": 78.0, "range_m": 12.0, "snr_db": 16.0,
            "planned_step_id": "S1", "expected_match": True,
            "params": {"frequency_hz": 920.0, "beep_period_s": 0.85, "duty": 0.52},
        },
        {
            "id": "VOICE_OK", "type": "voice", "start_s": 6.8, "end_s": 10.6,
            "azimuth_deg": 18.0, "range_m": 10.0, "snr_db": 14.0,
            "planned_step_id": "S2", "expected_match": True,
            "params": {"syllable_count": 5, "f0_mean_hz": 126.0},
        },
        {
            "id": "IMPACT_OK", "type": "impact", "start_s": 12.8, "end_s": 14.0,
            "azimuth_deg": -42.0, "range_m": 9.0, "snr_db": 16.0,
            "planned_step_id": "S3", "expected_match": True,
            "params": {"strike_offsets_s": [0.0, 0.42], "frequency_hz": 118.0},
        },
        {
            "id": "WATER_OK", "type": "water", "start_s": 20.2, "end_s": 24.0,
            "azimuth_deg": 168.0, "range_m": 14.0, "snr_db": 16.0,
            "planned_step_id": "S4", "expected_match": True,
            "params": {"low_hz": 280.0, "high_hz": 7800.0},
        },
    ]
    ordered_path = cases / "ordered_sample.json"
    write_json(ordered_path, ordered)

    missing = copy.deepcopy(ordered)
    missing.update({"sample_id": "selftest_missing_breach", "seed": 2203})
    missing["events"] = [event for event in ordered["events"] if event["type"] != "impact"]
    missing_path = cases / "missing_breach_sample.json"
    write_json(missing_path, missing)
    return ordered_path, missing_path, plan_path


def _assert_scenario(checks: list[dict[str, Any]], name: str, result: dict[str, Any], *,
                     expected_events: int, expected_statuses: dict[str, str] | None = None,
                     expected_omission_codes: dict[str, str] | None = None) -> None:
    truth = result["truth_check"]
    _check(checks, f"{name}: truth recall/precision",
           truth["matched_count"] == expected_events and truth["detection_recall"] == 1.0
           and truth["detection_precision"] == 1.0,
           f"matched={truth['matched_count']}/{truth['truth_count']}, precision={truth['detection_precision']}")
    _check(checks, f"{name}: azimuth within 10deg", not truth["azimuth_exceedances"],
           str(truth["azimuth_error_distribution"]))
    _check(checks, f"{name}: expected plan alignment", truth["all_expected_plan_alignment_ok"],
           str(truth["expected_plan_alignment"]))
    _check(checks, f"{name}: consistency", result["consistency"]["ok"],
           "; ".join(item["detail"] for item in result["consistency"]["checks"] if not item["ok"]))
    statuses = {item["step_id"]: item["summary_status"] for item in result["matching"]["step_results"]}
    if expected_statuses:
        _check(checks, f"{name}: step statuses", statuses == expected_statuses, str(statuses))
    if expected_omission_codes:
        codes = {item["step_id"]: item["reason_code"] for item in result["matching"]["step_results"]}
        for step_id, code in expected_omission_codes.items():
            _check(checks, f"{name}: omission code {step_id}", codes.get(step_id) == code, str(codes))
    db_path = Path(result["output_dir"]) / "fire_drill.sqlite3"
    connection = sqlite3.connect(str(db_path))
    try:
        event_count = connection.execute("SELECT COUNT(*) FROM detected_events").fetchone()[0]
        finding_count = connection.execute("SELECT COUNT(*) FROM findings").fetchone()[0]
        view_step_count = connection.execute("SELECT COUNT(*) FROM v_event_step_mapping").fetchone()[0]
        view_mapping_count = connection.execute(
            "SELECT COUNT(*) FROM v_event_step_mapping WHERE event_id IS NOT NULL"
        ).fetchone()[0]
    finally:
        connection.close()
    _check(
        checks,
        f"{name}: sqlite rows",
        event_count == expected_events
        and view_step_count == len(result["matching"]["step_results"])
        and view_mapping_count == len(result["matching"]["mappings"]),
        f"events={event_count}, findings={finding_count}, view_steps={view_step_count}, view_mappings={view_mapping_count}",
    )


def run_selftest(output_root: str | Path = "outputs/selftest") -> dict[str, Any]:
    root = Path(output_root)
    if not root.is_absolute():
        root = Path.cwd() / root
    root.mkdir(parents=True, exist_ok=True)
    checks: list[dict[str, Any]] = []

    generation_a = run_generation(DEFAULT_SAMPLE, root / "determinism_a")
    generation_b = run_generation(DEFAULT_SAMPLE, root / "determinism_b")
    wav_equal = _file_bytes(Path(generation_a["recording"])) == _file_bytes(Path(generation_b["recording"]))
    json_equal = _file_bytes(Path(generation_a["ground_truth"])) == _file_bytes(Path(generation_b["ground_truth"]))
    _check(checks, "fixed-seed WAV byte identical", wav_equal, generation_a["recording_sha256"])
    _check(checks, "fixed-seed annotation byte identical", json_equal, generation_a["ground_truth_sha256"])

    ordered_path, missing_path, plan_path = _write_case_configs(root)

    ordered_result = run_all(ordered_path, plan_path, root / "ordered_baseline")
    _assert_scenario(
        checks, "ordered_baseline", ordered_result, expected_events=4,
        expected_statuses={"S1": "已完成", "S2": "已完成", "S3": "已完成", "S4": "已完成"},
    )
    order_findings = [f for f in ordered_result["findings"] if f["kind"] == "out_of_order"]
    _check(checks, "ordered_baseline no order violations", not order_findings, f"{len(order_findings)} pairs")
    omissions = [f for f in ordered_result["findings"] if f["kind"] == "omission"]
    _check(checks, "ordered_baseline no omissions", not omissions, f"{len(omissions)} findings")

    missing_result = run_all(missing_path, plan_path, root / "missing_breach")
    _assert_scenario(
        checks, "missing_breach", missing_result, expected_events=3,
        expected_statuses={"S1": "已完成", "S2": "已完成", "S3": "遗漏", "S4": "已完成"},
        expected_omission_codes={"S3": "no_matching_type"},
    )
    missing_finding = next((f for f in missing_result["findings"] if f["finding_id"] == "F-OM-S3"), None)
    _check(checks, "missing_breach F-OM-S3 persisted", missing_finding is not None and "无同类事件" in missing_finding["reason"],
           str(missing_finding and missing_finding["reason"]))

    default_result = run_all(DEFAULT_SAMPLE, DEFAULT_PLAN, root / "default_replay")
    _assert_scenario(
        checks, "default_overlap", default_result, expected_events=6,
        expected_statuses={"S1": "已完成", "S2": "已完成", "S3": "遗漏", "S4": "越序"},
        expected_omission_codes={"S3": "out_of_time_tolerance"},
    )
    oo_ids = {f["finding_id"] for f in default_result["findings"] if f["kind"] == "out_of_order"}
    _check(checks, "default has S2->S4 water-before-command evidence",
           any(fid.startswith("F-OO-S2-S4-") for fid in oo_ids), str(sorted(oo_ids)))
    _check(checks, "default has adjacent S3->S4 evidence",
           any(fid.startswith("F-OO-S3-S4-") for fid in oo_ids), str(sorted(oo_ids)))
    unrecognized = [f for f in default_result["findings"] if f["kind"] == "unrecognized"]
    _check(checks, "default device noise remains in review list", len(unrecognized) == 1
           and unrecognized[0]["event_id"] == "EV-006", str([f["event_id"] for f in unrecognized]))
    s4_result = next(item for item in default_result["matching"]["step_results"] if item["step_id"] == "S4")
    _check(checks, "S4 keeps compliant scheduled water mapping", s4_result["matched_event_id"] == "EV-005",
           str(s4_result.get("matched_event_id")))

    bad_plan = copy.deepcopy(read_json(DEFAULT_PLAN))
    del bad_plan["steps"][1]["tolerance_s"]
    bad_plan_path = root / "cases" / "bad_plan_missing_tolerance.json"
    write_json(bad_plan_path, bad_plan)
    try:
        load_plan_config(bad_plan_path)
        plan_error_ok = False
        plan_error_detail = "未抛出错误"
    except ConfigError as exc:
        plan_error_ok = "S2" in str(exc) and "tolerance_s" in str(exc)
        plan_error_detail = str(exc)
    _check(checks, "missing tolerance locates S2", plan_error_ok, plan_error_detail)

    bad_sample = copy.deepcopy(read_json(DEFAULT_SAMPLE))
    del bad_sample["mic_layout"][1]["x"]
    bad_sample_path = root / "cases" / "bad_sample_missing_mic_coord.json"
    write_json(bad_sample_path, bad_sample)
    try:
        load_sample_config(bad_sample_path)
        mic_error_ok = False
        mic_error_detail = "未抛出错误"
    except ConfigError as exc:
        mic_error_ok = "MIC02" in str(exc) and "x/y" in str(exc)
        mic_error_detail = str(exc)
    _check(checks, "missing microphone coordinate locates MIC02", mic_error_ok, mic_error_detail)

    ok = all(check["ok"] for check in checks)
    report = {
        "ok": ok,
        "output_root": str(root),
        "checks": checks,
        "summary": {
            "ok": ok,
            "checks_total": len(checks),
            "checks_passed": sum(1 for check in checks if check["ok"]),
            "failed": [check for check in checks if not check["ok"]],
            "default_report": str(Path(default_result["output_dir"]) / "evaluation_summary.md"),
        },
    }
    write_json(root / "selftest_report.json", report)
    return report
