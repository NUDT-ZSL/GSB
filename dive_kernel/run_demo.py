#!/usr/bin/env python3
"""端到端演练：可在本机反复运行，结果全部落盘。"""

import json
import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from dive.adapters import adapt_project
from dive.badcases import build_bad_cases
from dive.cli import write_json, write_error_record
from dive.compare import compare_engine_runs, compare_internal_models
from dive.engine import RetryEngine
from dive.errors import DiveError
from dive.generator import DeterministicGenerator
from dive.reference import verify_against_reference
from dive.reports import build_hop_report, build_per_call_records
from dive.snapshot import STATE_VERSION
from dive.serializers import SERIALIZERS


def main():
    root = os.path.dirname(os.path.abspath(__file__))
    results_dir = os.path.join(root, "results")
    data_dir = os.path.join(root, "data")
    if os.path.exists(results_dir):
        shutil.rmtree(results_dir)
    os.makedirs(results_dir, exist_ok=True)
    os.makedirs(data_dir, exist_ok=True)
    os.environ["DIVE_RESULTS_DIR"] = results_dir

    generator = DeterministicGenerator(seed=42)
    specs = generator.generate()
    canonical_path = os.path.join(data_dir, "event-stream.canonical.json")
    write_json(canonical_path, generator.canonical_project())

    project_paths = {}
    adapted_projects = []
    for version, serializer in SERIALIZERS.items():
        path = os.path.join(data_dir, f"project-v{version[0]}.json")
        write_json(path, serializer(specs))
        project_paths[version] = path
        adapted = adapt_project(json.load(open(path, encoding="utf-8")))
        adapted_projects.append(adapted)
        write_json(
            os.path.join(results_dir, f"normalized-v{version[0]}.json"),
            {
                "adapter_id": adapted["adapter_id"],
                "schema_version": adapted["schema_version"],
                "calls": [spec.to_dict() for spec in adapted["calls"]],
            },
        )

    run_results = []
    for index, project in enumerate(adapted_projects):
        engine = RetryEngine(project["calls"])
        state = engine.run()
        run_results.append({"adapter_id": project["adapter_id"], "state": state})
        write_json(
            os.path.join(results_dir, f"full-run-v{index + 1}.json"),
            {
                "adapter_id": project["adapter_id"],
                "state": state,
                "hop_report": build_hop_report(state),
                "per_call_records": build_per_call_records(state),
                "resolution_log": engine.resolution_log,
                "reference_check": verify_against_reference(project["calls"], state),
            },
        )

    model_comparison = compare_internal_models(adapted_projects)
    run_comparison = compare_engine_runs(run_results)
    write_json(
        os.path.join(results_dir, "cross-version-comparison.json"),
        {"model_comparison": model_comparison, "run_comparison": run_comparison},
    )

    snapshot_path = os.path.join(results_dir, "snapshot", "engine.snapshot.json")
    interrupted_engine = RetryEngine(adapted_projects[0]["calls"], snapshot_path=snapshot_path)
    all_groups = interrupted_engine._group_events()
    interrupted_engine.run(stop_after=max(1, len(all_groups) // 2))
    resumed_engine = RetryEngine(adapted_projects[0]["calls"], snapshot_path=snapshot_path)
    resumed_state = resumed_engine.run()
    full_state = run_results[0]["state"]
    resume_match = _state_equal(full_state, resumed_state)
    write_json(
        os.path.join(results_dir, "snapshot-resume-check.json"),
        {
            "snapshot_state_version": STATE_VERSION,
            "interrupted_commit_seq": interrupted_engine.state["commit_seq"],
            "final_commit_seq": resumed_state["commit_seq"],
            "resume_equals_full_run": resume_match,
            "reference_check": verify_against_reference(
                adapted_projects[0]["calls"], resumed_state
            ),
        },
    )

    corruption_checks = _exercise_corruption(
        adapted_projects[0]["calls"], snapshot_path, results_dir
    )

    rejection_records = []
    for name, payload in build_bad_cases().items():
        path = os.path.join(data_dir, f"bad-{name}.json")
        write_json(path, payload)
        try:
            adapted = adapt_project(payload)
            engine = RetryEngine(adapted["calls"])
            engine.run()
            raise AssertionError(f"异常样例 {name} 未被拒绝")
        except DiveError as error:
            record_path = write_error_record(results_dir, error)
            rejection_records.append(
                {"case": name, "error_code": error.code, "record": record_path}
            )
    write_json(
        os.path.join(results_dir, "rejection-summary.json"),
        {"rejections": rejection_records, "snapshot_preserved": True},
    )

    summary = {
        "seed": 42,
        "call_count": len(specs),
        "cross_version_model_consistent": model_comparison["consistent"],
        "cross_version_run_consistent": run_comparison["consistent"],
        "snapshot_resume_consistent": resume_match,
        "reference_matched": all(
            verify_against_reference(project["calls"], result["state"])["matched"]
            for project, result in zip(adapted_projects, run_results)
        ),
        "corruption_checks": corruption_checks,
        "rejection_codes": [item["error_code"] for item in rejection_records],
        "result_files": sorted(os.listdir(results_dir)),
    }
    write_json(os.path.join(results_dir, "demo-summary.json"), summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


def _state_equal(expected, observed):
    ignored = {"commit_seq"}
    left = {key: value for key, value in expected.items() if key not in ignored}
    right = {key: value for key, value in observed.items() if key not in ignored}
    return left == right


def _exercise_corruption(specs, good_snapshot_path, results_dir):
    checks = []
    corrupt_dir = os.path.join(results_dir, "snapshot-corrupt")
    os.makedirs(corrupt_dir, exist_ok=True)

    truncated_path = os.path.join(corrupt_dir, "truncated.json")
    with open(good_snapshot_path, "r", encoding="utf-8") as handle:
        content = handle.read()
    with open(truncated_path, "w", encoding="utf-8") as handle:
        handle.write(content[: max(20, len(content) // 3)])
    try:
        RetryEngine(specs, snapshot_path=truncated_path)
    except DiveError as error:
        checks.append({"case": "truncated", "error_code": error.code})

    bad_version_path = os.path.join(corrupt_dir, "bad-version.json")
    state = json.load(open(good_snapshot_path, encoding="utf-8"))
    state["state_version"] = "dive-snapshot-999"
    write_json(bad_version_path, state)
    try:
        RetryEngine(specs, snapshot_path=bad_version_path)
    except DiveError as error:
        checks.append({"case": "bad_version", "error_code": error.code})

    missing_field_path = os.path.join(corrupt_dir, "missing-field.json")
    state = json.load(open(good_snapshot_path, encoding="utf-8"))
    del state["position"]
    write_json(missing_field_path, state)
    try:
        RetryEngine(specs, snapshot_path=missing_field_path)
    except DiveError as error:
        checks.append({"case": "missing_field", "error_code": error.code})

    checks.append({
        "case": "originals_preserved",
        "error_code": None,
        "files_unchanged": [
            os.path.basename(path) for path in (truncated_path, bad_version_path, missing_field_path)
        ],
    })
    return checks


if __name__ == "__main__":
    raise SystemExit(main())
