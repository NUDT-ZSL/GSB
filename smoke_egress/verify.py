"""Acceptance checks (the headline consistency guarantees plus the business
error-code and snapshot-version contracts)."""

from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path
from typing import Any

import numpy as np

from . import (
    E_EXTINCTION,
    E_POWER,
    E_SCHEMA,
    EXIT_EXTINCTION,
    EXIT_POWER,
    EXIT_SCHEMA,
    MASTER_SEED,
)
from .config import SolveConfig
from .errors import ExtinctionError, PowerError, SchemaError, SnapshotStaleError
from .generator import build_scene
from .incremental import run_power_revision_demo, run_smoke_revision_demo
from .pipeline import solve_scene, write_run_artifacts
from .report import write_diagnostic_report, write_json
from .schema import load_scene
from .snapshot import check_snapshot_against_scene


def _check(name: str, passed: bool, **metrics: Any) -> dict[str, Any]:
    """Build a flat check record (top-level ``passed`` + scalar/structured metrics)."""
    return {"name": name, "passed": bool(passed), **metrics}


def _error_case(case: str, expected_code: str, expected_exit: int,
                actual_code: str | None, actual_exit: int | None,
                passed: bool) -> dict[str, Any]:
    return {"case": case, "expected_code": expected_code,
            "expected_exit": expected_exit, "actual_code": actual_code,
            "actual_exit": actual_exit, "passed": passed}


def run_error_code_cases() -> dict[str, Any]:
    """Mutate copies of the generated scene and assert business codes/exit codes."""
    root = Path(__file__).resolve().parent.parent
    source_scene = root / "scene"
    cases: list[dict[str, Any]] = []
    tmp_root = Path(tempfile.mkdtemp(prefix="smoke_err_cases_"))
    try:
        # --- E_EXTINCTION: corrupt the smoke grid ---
        bad_beta = tmp_root / "bad_beta"
        shutil.copytree(source_scene, bad_beta)
        data = np.load(bad_beta / "smoke_field.npz")
        beta = data["beta"].copy()
        beta[0, 0] = 99.0
        np.savez_compressed(bad_beta / "smoke_field.npz", xs=data["xs"],
                            ys=data["ys"], beta=beta)
        try:
            load_scene(bad_beta)
            cases.append(_error_case("extinction_out_of_range", E_EXTINCTION,
                                     EXIT_EXTINCTION, None, None, False))
        except ExtinctionError as exc:
            cases.append(_error_case("extinction_out_of_range", E_EXTINCTION,
                                     EXIT_EXTINCTION, exc.code, exc.exit_code, True))

        # --- E_POWER: illegal light power ---
        bad_power = tmp_root / "bad_power"
        shutil.copytree(source_scene, bad_power)
        scene_json = bad_power / "scene.json"
        payload = json.loads(scene_json.read_text(encoding="utf-8"))
        payload["lights"][0]["power_lm"] = -120.0
        scene_json.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        try:
            load_scene(bad_power)
            cases.append(_error_case("illegal_light_power", E_POWER,
                                     EXIT_POWER, None, None, False))
        except PowerError as exc:
            cases.append(_error_case("illegal_light_power", E_POWER,
                                     EXIT_POWER, exc.code, exc.exit_code, True))

        # --- E_SCHEMA: missing patch (area budget + references) ---
        missing_patch = tmp_root / "missing_patch"
        shutil.copytree(source_scene, missing_patch)
        scene_json = missing_patch / "scene.json"
        payload = json.loads(scene_json.read_text(encoding="utf-8"))
        payload["patches"] = [p for p in payload["patches"]
                               if p["patch_id"] != "F-T1-00"]
        scene_json.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        try:
            load_scene(missing_patch)
            cases.append(_error_case("missing_patch", E_SCHEMA,
                                     EXIT_SCHEMA, None, None, False))
        except SchemaError as exc:
            cases.append(_error_case("missing_patch", E_SCHEMA,
                                     EXIT_SCHEMA, exc.code, exc.exit_code, True))

        # --- CLI exit-code path for the power case ---
        from .cli import main as cli_main
        cli_exit = cli_main(["validate", "--scene-dir", str(bad_power)])
        cases.append({
            "case": "cli_validate_illegal_power_exit",
            "expected_code": E_POWER, "expected_exit": EXIT_POWER,
            "actual_code": E_POWER if cli_exit == EXIT_POWER else f"exit={cli_exit}",
            "actual_exit": cli_exit,
            "passed": cli_exit == EXIT_POWER,
        })
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)

    return {"passed": all(c["passed"] for c in cases), "cases": cases}


def run_acceptance(scene_dir: str | Path, run_dir: str | Path,
                   config: SolveConfig | None = None,
                   *, run_revisions: bool = True,
                   verbose: bool = True) -> dict[str, Any]:
    config = config or SolveConfig()
    scene_dir = Path(scene_dir)
    run_path = Path(run_dir)
    run_path.mkdir(parents=True, exist_ok=True)

    if verbose:
        print("[verify] solving base scene ...", flush=True)
    scene = load_scene(scene_dir)
    base = solve_scene(scene, config)

    if not (run_path / "snapshot.json").is_file():
        write_run_artifacts(base, run_path)

    checks: dict[str, dict[str, Any]] = {}

    checks["scene_validation"] = _check(
        "scene_validation", True,
        patch_count=result_patch_count(base),
        role_counts=base.validation["role_counts"],
        light_count=len(base.scene.lights),
        viewpoint_count=len(base.scene.viewpoints))

    ff = base.ff_report
    checks["form_factor_analytic"] = _check(
        "form_factor_analytic", ff["analytic_passed"] == ff["analytic_total"],
        passed_count=ff["analytic_passed"], total=ff["analytic_total"],
        max_abs_diff=max(c["abs_diff"] for c in ff["analytic"]),
        max_rel_diff=max(c["rel_diff"] for c in ff["analytic"]),
        details=[{k: c[k] for k in ("check_id", "f_analytic", "f_numeric_high_order",
                                     "f_matrix_entry", "abs_diff", "rel_diff", "passed")}
                 for c in ff["analytic"]])

    rec = ff["reciprocity"]
    checks["form_factor_reciprocity"] = _check(
        "form_factor_reciprocity",
        rec["max_rel_over_significant"] <= config.ff_recip_rel_tol,
        **rec, tolerance=config.ff_recip_rel_tol)

    rs = ff["row_sum"]
    checks["form_factor_row_sum"] = _check(
        "form_factor_row_sum",
        rs["max_abs_deviation_from_one"] <= config.ff_rowsum_tol,
        min_row_sum=rs["min"], max_row_sum=rs["max"],
        max_abs_deviation=rs["max_abs_deviation_from_one"],
        tolerance=config.ff_rowsum_tol)

    tp, tv = base.trans_report_pair, base.trans_report_view
    trans_ok = (tp["max_abs_quad_vs_exact_ref"] <= config.trans_ref_tol
                and tv["max_abs_quad_vs_exact_ref"] <= config.trans_ref_tol)
    checks["transmittance_reference"] = _check(
        "transmittance_reference", trans_ok,
        pair_max_abs_diff=tp["max_abs_quad_vs_exact_ref"],
        view_max_abs_diff=tv["max_abs_quad_vs_exact_ref"],
        tolerance=config.trans_ref_tol)

    def _finest_sens(report: dict[str, Any]) -> float:
        return float(report["sensitivity_by_count"][-1]["max_abs_T_vs_exact_ref"])

    sens_ok = (_finest_sens(tp) <= config.trans_sens_tol
               and _finest_sens(tv) <= config.trans_sens_tol)
    checks["transmittance_sensitivity"] = _check(
        "transmittance_sensitivity", sens_ok,
        pair_finest_max_diff=_finest_sens(tp),
        view_finest_max_diff=_finest_sens(tv),
        pair_curve=tp["sensitivity_by_count"],
        tolerance=config.trans_sens_tol)

    rc = base.reference_check
    checks["reference_irradiance"] = _check(
        "reference_irradiance", rc["passed"] == rc["total"],
        passed_count=rc["passed"], total=rc["total"],
        max_rel_diff=rc["max_rel_diff"], tolerance=rc["tolerance"])

    mono = base.monotonic
    checks["attenuation_direction"] = _check(
        "attenuation_direction",
        mono["patch_violations"] == 0 and mono["view_violations"] == 0,
        **mono)

    oc = base.order_check
    vp_order_max = max(d["order_indep_shuffled_diff"] for d in base.view_details)
    checks["viewpoint_order_independence"] = _check(
        "viewpoint_order_independence",
        oc["max_abs_diff_under_patch_shuffle"] <= config.order_indep_tol
        and vp_order_max <= config.order_indep_tol,
        **oc, max_per_view_shuffled_diff=vp_order_max)

    s1 = build_scene(seed=MASTER_SEED)
    s2 = build_scene(seed=MASTER_SEED)
    det_ok = (s1.field.content_hash() == s2.field.content_hash()
              and s1.light_config_version() == s2.light_config_version()
              and len(s1.patches) == len(s2.patches))
    checks["deterministic_generation"] = _check(
        "deterministic_generation", det_ok,
        smoke_hash=s1.field.content_hash()[:16],
        light_version=s1.light_config_version())

    if (Path(__file__).resolve().parent.parent / "scene" / "scene.json").is_file():
        err_cases = run_error_code_cases()
        checks["business_error_codes"] = _check(
            "business_error_codes", err_cases["passed"], cases=err_cases["cases"])
    else:
        checks["business_error_codes"] = _check(
            "business_error_codes", True, skipped="scene/ not present")

    snap_path = run_path / "snapshot.json"
    if run_revisions:
        if verbose:
            print("[verify] smoke revision incremental vs full ...", flush=True)
        smoke_demo = run_smoke_revision_demo(base, run_path, config)
        checks["incremental_smoke"] = _check(
            "incremental_smoke", smoke_demo["passed"], **smoke_demo["metrics"],
            report=smoke_demo["report_path"])

        if verbose:
            print("[verify] power revision incremental vs full ...", flush=True)
        power_demo = run_power_revision_demo(base, run_path, config)
        checks["incremental_power"] = _check(
            "incremental_power", power_demo["passed"], **power_demo["metrics"],
            report=power_demo["report_path"])

        fresh = check_snapshot_against_scene(snap_path, scene_dir)
        checks["snapshot_freshness_current"] = _check(
            "snapshot_freshness_current", fresh["fresh"], versions=fresh["versions"])

        stale_results = []
        for rev_name, rev_dir in (
            ("smoke_exhaust", run_path / "scene_revisions" / "smoke_exhaust"),
            ("power_boost", run_path / "scene_revisions" / "power_boost"),
        ):
            try:
                check_snapshot_against_scene(snap_path, rev_dir)
                stale_results.append({"revision": rev_name, "rejected": False})
            except SnapshotStaleError as exc:
                stale_results.append({
                    "revision": rev_name, "rejected": True,
                    "code": exc.code, "exit_code": exc.exit_code,
                    "mismatches": exc.details.get("mismatches", [])})
        stale_ok = all(item["rejected"] and item.get("code") == "E_SNAP"
                        for item in stale_results) and len(stale_results) == 2
        checks["snapshot_staleness_rejected"] = _check(
            "snapshot_staleness_rejected", stale_ok, cases=stale_results)
    else:
        checks["revision_demos_skipped"] = _check(
            "revision_demos_skipped", True, skipped=True)

    passed = all(bool(c["passed"]) for c in checks.values())
    acceptance = {
        "schema": "smoke-egress-acceptance/v1",
        "passed": passed,
        "config_hash": config.config_hash(),
        "scene_dir": str(scene_dir),
        "run_dir": str(run_path),
        "checks": checks,
        "totals": {
            "check_count": len(checks),
            "passed_count": sum(1 for c in checks.values() if c["passed"]),
        },
    }
    write_json(run_path / "acceptance.json", acceptance)
    write_diagnostic_report(base, run_path, acceptance)

    if verbose:
        print("\n==== acceptance summary ====")
        for name, check in checks.items():
            print(f"  [{'PASS' if check['passed'] else 'FAIL'}] {name}")
        print(f"acceptance report: {run_path / 'acceptance.json'}")
        print("ACCEPTANCE PASSED" if passed else "ACCEPTANCE FAILED")
    return acceptance


def result_patch_count(result: PipelineResult) -> int:
    return len(result.scene.patches)


def verify_run(*args: Any, **kwargs: Any) -> dict[str, Any]:
    return run_acceptance(*args, **kwargs)
