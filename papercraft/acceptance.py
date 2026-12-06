from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from .generator import DEFAULT_SEED, generate_samples
from .io_utils import dump_json, sha256_file
from .pipeline import run_plan_file
from .storage import PapercraftDatabase


def _check(checks: list[dict[str, Any]], condition: bool, name: str, detail: str = "") -> None:
    checks.append({"name": name, "ok": bool(condition), "detail": detail})
    if not condition:
        print(f"[ACCEPTANCE FAIL] {name}: {detail}")


def _artifact_hashes(outcome: Any) -> dict[str, str]:
    keys = ["geometry", "report_json", "relation_json", "texture_mapping", "summary"]
    hashes = {key: sha256_file(outcome.paths[key]) for key in keys}
    texture_dir = outcome.output_dir / "textures"
    if texture_dir.exists():
        for image_path in sorted(texture_dir.glob("face_*.png")):
            hashes[f"texture:{image_path.name}"] = sha256_file(image_path)
    return hashes


def run_acceptance(workdir: str | Path = ".", seed: int = DEFAULT_SEED) -> dict[str, Any]:
    workdir = Path(workdir).resolve()
    sample_dir = workdir / "samples"
    generate_samples(sample_dir, seed=seed)

    acceptance_dir = workdir / "output" / "acceptance"
    if acceptance_dir.exists():
        shutil.rmtree(acceptance_dir)
    acceptance_dir.mkdir(parents=True, exist_ok=True)
    db_path = acceptance_dir / "acceptance.sqlite"
    runs_root = acceptance_dir / "runs"

    checks: list[dict[str, Any]] = []
    outcomes: dict[str, Any] = {}
    samples: dict[str, dict[str, Any]] = {}

    for sample_path in sorted(sample_dir.glob("*.plan.json")):
        data = json.loads(sample_path.read_text(encoding="utf-8"))
        plan_id = data["plan_id"]
        samples[plan_id] = data
        outcomes[plan_id] = run_plan_file(
            sample_path,
            db_path=db_path,
            output_root=runs_root,
        )

    for plan_id, data in samples.items():
        ground_truth = data.get("ground_truth", {})
        outcome = outcomes[plan_id]
        prefix = f"{plan_id}/{ground_truth.get('category', 'unknown')}"

        if not ground_truth.get("expected_valid", True):
            _check(checks, not outcome.ok, f"{prefix}/validation-rejected", f"ok={outcome.ok}")
            actual_error_ids = [
                issue.element_id for issue in outcome.validation_issues if issue.severity == "error"
            ]
            actual_error_codes = [issue.code for issue in outcome.validation_issues if issue.severity == "error"]
            for expected_id in ground_truth.get("expected_error_element_ids", []):
                _check(
                    checks,
                    expected_id in actual_error_ids,
                    f"{prefix}/error-element/{expected_id}",
                    f"actual={actual_error_ids}",
                )
            for expected_code in ground_truth.get("expected_error_codes", []):
                _check(
                    checks,
                    expected_code in actual_error_codes,
                    f"{prefix}/error-code/{expected_code}",
                    f"actual={actual_error_codes}",
                )
            error_report = outcome.paths.get("validation_json")
            _check(checks, error_report is not None and error_report.exists(), f"{prefix}/error-report-file")
            continue

        _check(checks, outcome.ok and outcome.report is not None, f"{prefix}/pipeline-completed")
        if not outcome.ok or outcome.report is None:
            continue
        report = outcome.report
        geometry = json.loads(outcome.paths["geometry"].read_text(encoding="utf-8"))
        geometry_by_connection = {item["connection_id"]: item for item in geometry["connections"]}
        actual_angles = {
            item["connection_id"]: item["actual_angle_deg"] for item in report["angle_measurements"]
        }

        for connection_id, expected_angle in ground_truth.get("true_fold_angles", {}).items():
            actual = actual_angles.get(connection_id)
            _check(
                checks,
                actual is not None and abs(float(actual) - float(expected_angle)) < 1e-6,
                f"{prefix}/truth-angle/{connection_id}",
                f"expected={expected_angle}, actual={actual}",
            )

        expected_closure = ground_truth.get("expected_closure_failures", [])
        closure_by_id = {item["connection_id"]: item for item in report["closure_failures"]}
        for expected in expected_closure:
            connection_id = expected["connection_id"]
            geometry_record = geometry_by_connection.get(connection_id)
            _check(checks, geometry_record is not None, f"{prefix}/closure-record/{connection_id}")
            if geometry_record is None:
                continue
            tolerance = float(expected.get("tolerance_mm", 1e-4))
            _check(
                checks,
                geometry_record["raw_max_error_mm"] > tolerance,
                f"{prefix}/closure-exceeds-tolerance/{connection_id}",
                f"raw={geometry_record['raw_max_error_mm']}, tol={tolerance}",
            )
            _check(checks, connection_id in closure_by_id, f"{prefix}/closure-report-locates/{connection_id}")
            if "raw_max_error_mm" in expected:
                _check(
                    checks,
                    abs(geometry_record["raw_max_error_mm"] - float(expected["raw_max_error_mm"])) < 1e-6,
                    f"{prefix}/closure-truth-value/{connection_id}",
                    f"expected={expected['raw_max_error_mm']}, actual={geometry_record['raw_max_error_mm']}",
                )
            _check(
                checks,
                "ls_adjusted_max_error_mm" in geometry_record,
                f"{prefix}/ls-adjustment-record/{connection_id}",
            )

        if not expected_closure:
            _check(
                checks,
                report["summary"]["closure_failure_count"] == 0,
                f"{prefix}/no-unexpected-closure-failure",
                f"count={report['summary']['closure_failure_count']}",
            )
            _check(
                checks,
                all(record["raw_closed"] for record in geometry["connections"]),
                f"{prefix}/all-connections-closed",
                f"max errors={[record['raw_max_error_mm'] for record in geometry['connections']]}",
            )

        angle_by_id = {item["connection_id"]: item for item in report["angle_violations"]}
        expected_angle_violations = ground_truth.get("expected_angle_violations", [])
        for expected in expected_angle_violations:
            connection_id = expected["connection_id"]
            violation = angle_by_id.get(connection_id)
            _check(checks, violation is not None, f"{prefix}/angle-report-locates/{connection_id}")
            if violation is None:
                continue
            _check(
                checks,
                abs(violation["actual_angle_deg"] - float(expected["actual_angle"])) < 1e-6,
                f"{prefix}/angle-actual-truth/{connection_id}",
                f"expected={expected['actual_angle']}, actual={violation['actual_angle_deg']}",
            )
            _check(
                checks,
                abs(violation["deviation_deg"] - float(expected["deviation"])) < 1e-6,
                f"{prefix}/angle-deviation/{connection_id}",
                f"expected={expected['deviation']}, actual={violation['deviation_deg']}",
            )
            _check(
                checks,
                violation["allowed_range_deg"] == expected["angle_range"],
                f"{prefix}/angle-range/{connection_id}",
                f"expected={expected['angle_range']}, actual={violation['allowed_range_deg']}",
            )

        if not expected_angle_violations:
            _check(
                checks,
                report["summary"]["angle_violation_count"] == 0,
                f"{prefix}/no-unexpected-angle-violation",
                f"count={report['summary']['angle_violation_count']}",
            )

        texture_by_id = {item["connection_id"]: item for item in report["texture_breaks"]}
        expected_texture_breaks = ground_truth.get("expected_texture_breaks", [])
        for expected in expected_texture_breaks:
            connection_id = expected["connection_id"]
            break_record = texture_by_id.get(connection_id)
            _check(checks, break_record is not None, f"{prefix}/texture-report-locates/{connection_id}")
            if break_record is None:
                continue
            affected = set(break_record.get("face_ids", []))
            required_faces = set(expected.get("affected_face_ids", []))
            _check(
                checks,
                required_faces.issubset(affected),
                f"{prefix}/texture-affected-faces/{connection_id}",
                f"required={sorted(required_faces)}, actual={sorted(affected)}",
            )
            _check(
                checks,
                break_record["raw_combined_score"] > report["texture_break_threshold"],
                f"{prefix}/texture-score-threshold/{connection_id}",
                f"score={break_record['raw_combined_score']}",
            )

        if not expected_texture_breaks:
            _check(
                checks,
                report["summary"]["texture_break_count"] == 0,
                f"{prefix}/no-unexpected-texture-break",
                f"count={report['summary']['texture_break_count']}",
            )

    normal_path = sample_dir / "PC-NORMAL-001.plan.json"
    consistency_a = acceptance_dir / "consistency_a"
    consistency_b = acceptance_dir / "consistency_b"
    rerun_a = run_plan_file(normal_path, db_path=db_path, output_root=consistency_a)
    rerun_b = run_plan_file(normal_path, db_path=db_path, output_root=consistency_b)
    hashes_a = _artifact_hashes(rerun_a)
    hashes_b = _artifact_hashes(rerun_b)
    _check(checks, hashes_a == hashes_b, "rerun/deterministic-artifact-hashes", f"keys={sorted(hashes_a)}")

    variant_data = json.loads(normal_path.read_text(encoding="utf-8"))
    variant_data["title"] = "版本变化探针：修改底色与纹理相位"
    variant_data["faces"][0]["color"] = "#c81d25"
    variant_data["faces"][0]["texture"]["phase"] = 0.25
    variant_path = acceptance_dir / "PC-NORMAL-001-version-variant.plan.json"
    dump_json(variant_path, variant_data)
    version_root = acceptance_dir / "version_history"
    version_base = run_plan_file(normal_path, db_path=db_path, output_root=version_root)
    version_variant = run_plan_file(variant_path, db_path=db_path, output_root=version_root)

    with PapercraftDatabase(db_path) as db:
        versions = db.list_versions("PC-NORMAL-001")
        version_numbers = [int(row["version"]) for row in versions]
        _check(checks, version_numbers == [1, 2], "version/numbering", f"versions={version_numbers}")
        if len(versions) == 2:
            _check(
                checks,
                versions[0]["content_hash"] != versions[1]["content_hash"],
                "version/content-hash-changed",
            )
        runs = db.list_runs("PC-NORMAL-001")
        run_versions = {int(row["plan_version"]) for row in runs}
        _check(checks, {1, 2}.issubset(run_versions), "version/run-history-retained", f"run_versions={sorted(run_versions)}")
        stored_a = db.get_run(rerun_a.run_id)
        stored_b = db.get_run(rerun_b.run_id)
        _check(
            checks,
            stored_a is not None and stored_b is not None and stored_a["report_json"] == stored_b["report_json"],
            "rerun/database-report-consistent",
        )
        old_version_run = db.get_run(version_base.run_id)
        new_version_run = db.get_run(version_variant.run_id)
        _check(checks, old_version_run is not None and old_version_run["plan_version"] == 1, "version/old-run-kept")
        _check(checks, new_version_run is not None and new_version_run["plan_version"] == 2, "version/new-run-recorded")

    root_v1 = version_root / "PC-NORMAL-001" / "v1"
    root_v2 = version_root / "PC-NORMAL-001" / "v2"
    _check(checks, (root_v1 / "geometry.json").exists(), "version/old-artifact-directory")
    _check(checks, (root_v2 / "geometry.json").exists(), "version/new-artifact-directory")
    if (root_v1 / "geometry.json").exists() and (root_v2 / "geometry.json").exists():
        _check(
            checks,
            sha256_file(root_v1 / "geometry.json") != sha256_file(root_v2 / "geometry.json"),
            "version/artifacts-differ-after-content-change",
        )

    package_root = str(Path(__file__).resolve().parent.parent)
    env = dict(os.environ)
    env["PYTHONPATH"] = package_root + os.pathsep + env.get("PYTHONPATH", "")
    query_proc = subprocess.run(
        [sys.executable, "-m", "papercraft.cli", "query", "--plan-id", "PC-NORMAL-001", "--db", str(db_path)],
        cwd=workdir,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    _check(
        checks,
        query_proc.returncode == 0 and "v1" in query_proc.stdout and "v2" in query_proc.stdout,
        "cli/query-history",
        query_proc.stderr[-1000:],
    )
    validate_proc = subprocess.run(
        [sys.executable, "-m", "papercraft.cli", "validate", str(sample_dir / "PC-SCHEMA-006.plan.json")],
        cwd=workdir,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    _check(
        checks,
        validate_proc.returncode == 2
        and "CONNECTION_ID_DUPLICATE" in validate_proc.stdout
        and "ANGLE_RANGE_REVERSED" in validate_proc.stdout,
        "cli/validate-error-list",
        validate_proc.stderr[-1000:],
    )

    passed = all(check["ok"] for check in checks)
    report_dir = workdir / "output"
    report_json_path = dump_json(
        report_dir / "acceptance_report.json",
        {
            "ok": passed,
            "seed": seed,
            "total_checks": len(checks),
            "passed_checks": sum(1 for check in checks if check["ok"]),
            "checks": checks,
        },
    )
    report_md_path = report_dir / "acceptance_report.md"
    lines = [
        "# 内置验收报告",
        "",
        f"结果：{'PASS' if passed else 'FAIL'}；检查 {sum(1 for c in checks if c['ok'])}/{len(checks)} 通过；固定种子 `{seed}`。",
        "",
        "| 检查项 | 结果 | 细节 |",
        "| --- | --- | --- |",
    ]
    for check in checks:
        detail = str(check.get("detail", "")).replace("|", "\\|").replace("\n", " ")
        lines.append(f"| `{check['name']}` | {'✅' if check['ok'] else '❌'} | {detail} |")
    lines.append("")
    report_md_path.write_text("\n".join(lines), encoding="utf-8")

    return {
        "ok": passed,
        "seed": seed,
        "checks": checks,
        "report_json": report_json_path,
        "report_markdown": report_md_path,
        "database": db_path,
    }
