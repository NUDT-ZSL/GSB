from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .audit import compare_inference
from .engine import validate_inference_invariants
from .model import load_monolithic_checkpoint
from .protocol import read_json, write_json
from .synthetic import default_scenarios, generate_scenario, write_sharded_archive
from .shards import compare_checkpoint_views, load_archive


ROOT = Path(__file__).resolve().parent.parent


def _read_int_file(path: Path) -> list[int]:
    try:
        return [int(part) for part in path.read_text(encoding="utf-8").split()]
    except (FileNotFoundError, PermissionError, ValueError):
        return []


def _descendants(pid: int) -> set[int]:
    found: set[int] = set()
    frontier = {pid}
    while frontier:
        next_frontier: set[int] = set()
        for current in frontier:
            task_dir = Path("/proc") / str(current) / "task"
            if not task_dir.exists():
                continue
            for children_path in task_dir.glob("*/children"):
                for child in _read_int_file(children_path):
                    if child not in found and child != pid:
                        found.add(child)
                        next_frontier.add(child)
        frontier = next_frontier
    return found


def _rss_kib(pid: int) -> int:
    try:
        text = (Path("/proc") / str(pid) / "status").read_text(encoding="utf-8")
    except (FileNotFoundError, PermissionError, ProcessLookupError, OSError):
        return 0
    prefix = "VmRSS:"
    for line in text.splitlines():
        if line.startswith(prefix):
            pieces = line.split()
            if len(pieces) >= 2:
                return int(pieces[1])
    return 0


def _pss_kib(pid: int) -> int:
    try:
        text = (Path("/proc") / str(pid) / "smaps_rollup").read_text(encoding="utf-8")
    except (FileNotFoundError, PermissionError, ProcessLookupError, OSError):
        return 0
    for line in text.splitlines():
        if line.startswith("Pss:"):
            pieces = line.split()
            if len(pieces) >= 2:
                return int(pieces[1])
    return 0


class ProcessTreeMonitor:
    def __init__(self, root_pid: int, interval_seconds: float = 0.002) -> None:
        self.root_pid = root_pid
        self.interval_seconds = interval_seconds
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._sample_loop, daemon=True)
        self.peak_rss_kib = 0
        self.peak_pss_kib = 0
        self.peak_process_count = 0
        self.sample_count = 0

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=2.0)

    def sample_once(self) -> None:
        pids = {self.root_pid} | _descendants(self.root_pid)
        total_rss = sum(_rss_kib(pid) for pid in pids)
        total_pss = sum(_pss_kib(pid) for pid in pids)
        self.peak_rss_kib = max(self.peak_rss_kib, total_rss)
        self.peak_pss_kib = max(self.peak_pss_kib, total_pss)
        self.peak_process_count = max(self.peak_process_count, len(pids))
        self.sample_count += 1

    def _sample_loop(self) -> None:
        while not self._stop.wait(self.interval_seconds):
            self.sample_once()

    def as_dict(self) -> dict[str, Any]:
        return {
            "peak_aggregate_rss_mib": self.peak_rss_kib / 1024.0,
            "peak_aggregate_pss_mib": self.peak_pss_kib / 1024.0,
            "peak_process_count": self.peak_process_count,
            "sample_count": self.sample_count,
        }


def _python_env() -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT)
    env["PYTHONUNBUFFERED"] = "1"
    env["OPENBLAS_NUM_THREADS"] = "1"
    env["OMP_NUM_THREADS"] = "1"
    env["MKL_NUM_THREADS"] = "1"
    return env


def _parse_stdout(stdout: str, stderr: str, command: list[str]) -> dict[str, Any]:
    for line in reversed(stdout.strip().splitlines()):
        if not line.strip():
            continue
        try:
            return json.loads(line)
        except json.JSONDecodeError:
            continue
    raise RuntimeError(
        f"command failed to emit JSON: {' '.join(command)}\n"
        f"stdout={stdout[-2000:]}\nstderr={stderr[-3000:]}"
    )


def _run_cli(
    command: list[str],
    *,
    timeout_seconds: float,
    monitor_tree: bool,
) -> dict[str, Any]:
    started = time.perf_counter()
    process = subprocess.Popen(
        command,
        cwd=ROOT,
        env=_python_env(),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    monitor = ProcessTreeMonitor(process.pid) if monitor_tree else None
    if monitor is not None:
        monitor.start()
    try:
        stdout, stderr = process.communicate(timeout=timeout_seconds)
    except subprocess.TimeoutExpired:
        process.kill()
        stdout, stderr = process.communicate()
        if monitor is not None:
            monitor.stop()
        raise TimeoutError(
            f"command exceeded {timeout_seconds}s: {' '.join(command)}"
        )
    elapsed = time.perf_counter() - started
    if monitor is not None:
        monitor.stop()
    if process.returncode != 0:
        raise RuntimeError(
            f"command exited {process.returncode}: {' '.join(command)}\n"
            f"stdout={stdout[-2000:]}\nstderr={stderr[-3000:]}"
        )
    payload = _parse_stdout(stdout, stderr, command)
    return {
        "stdout_payload": payload,
        "elapsed_seconds": elapsed,
        "return_code": process.returncode,
        "monitor": monitor.as_dict() if monitor is not None else None,
    }


def _reference_command(
    scenario: dict[str, Any],
    output: Path,
) -> list[str]:
    return [
        sys.executable,
        "-m",
        "component_quality",
        "reference",
        "--ledger",
        scenario["ledger"],
        "--records",
        scenario["records"],
        "--checkpoint",
        scenario["monolithic_checkpoint"],
        "--out",
        str(output),
    ]


def _infer_command(
    scenario: dict[str, Any],
    output: Path,
    config: dict[str, Any],
) -> list[str]:
    return [
        sys.executable,
        "-m",
        "component_quality",
        "infer",
        "--ledger",
        scenario["ledger"],
        "--records",
        scenario["records"],
        "--archive",
        scenario["archive"],
        "--config",
        scenario["config"],
        "--processes",
        str(config["processes"]),
        "--micro-batch",
        str(config["micro_batch"]),
        "--accum-window",
        str(config["accum_window"]),
        "--backend",
        "process",
        "--out",
        str(output),
    ]


def _run_audited_inference(
    scenario: dict[str, Any],
    reference: dict[str, Any],
    config: dict[str, Any],
    output_path: Path,
    *,
    archive_override: str | None = None,
    monitor_tree: bool = True,
) -> dict[str, Any]:
    command = _infer_command(scenario, output_path, config)
    if archive_override is not None:
        index = command.index("--archive")
        command[index + 1] = archive_override
    run = _run_cli(command, timeout_seconds=150.0, monitor_tree=monitor_tree)
    candidate = read_json(output_path)
    audit = compare_inference(
        candidate,
        reference,
        tolerance=float(candidate["config"]["score_tolerance"]),
        grade_agreement_min=float(candidate["config"]["grade_agreement_min"]),
    )
    invariants = validate_inference_invariants(candidate)
    by_position_ok = (
        sum(int(row["component_count"]) for row in candidate["by_position"])
        == candidate["ledger"]["unique_component_count"]
        and all(
            int(row["verdict_total"]) == int(row["component_count"])
            and int(row["accepted_count"])
            + int(row["manual_review_count"])
            + int(row["rejected_count"])
            == int(row["component_count"])
            for row in candidate["by_position"]
        )
    )
    return {
        "scenario": scenario["scenario"],
        "processes": config["processes"],
        "micro_batch": config["micro_batch"],
        "accum_window": config["accum_window"],
        "backend_used": candidate["execution"]["backend_used"],
        "unique_component_count": candidate["ledger"]["unique_component_count"],
        "output_component_count": candidate["ledger"]["output_component_count"],
        "duplicate_output_component_count": candidate["ledger"][
            "duplicate_output_component_count"
        ],
        "missing_output_component_count": candidate["ledger"][
            "missing_output_component_count"
        ],
        "duplicate_report_count": candidate["ledger"]["duplicate_report_count"],
        "missing_input_component_count": candidate["ledger"][
            "missing_input_component_count"
        ],
        "attribution_error_count": candidate["ledger"]["attribution_error_count"],
        "verdict_counts": candidate["verdict_counts"],
        "verdict_total": candidate["verdict_total"],
        "verdict_total_matches_unique": candidate["verdict_total_matches_unique"],
        "trusted_component_count": candidate["trusted_component_count"],
        "untrusted_component_count": candidate["untrusted_component_count"],
        "untrusted_batches": candidate["untrusted_batches"],
        "duplicate_reports": candidate["ledger"]["duplicate_reports"],
        "missing_input_components": candidate["ledger"]["missing_input_components"],
        "by_position_ok": by_position_ok,
        "boundary_configuration": candidate["boundary_configuration"],
        "edge_batches": candidate["edge_batches"],
        "inference_seconds": float(candidate["inference_seconds"]),
        "subprocess_seconds": float(run["elapsed_seconds"]),
        "monitor": run["monitor"],
        "audit": {
            key: value
            for key, value in audit.items()
            if key not in {"duplicate_reports", "missing_input_components"}
        },
        "invariants": invariants,
        "candidate_path": str(output_path),
    }


def _position_summary(result: dict[str, Any]) -> dict[str, Any]:
    unique = result["ledger"]["unique_component_count"]
    verdicts = result["verdict_counts"]
    positions = result["by_position"]
    return {
        "unique_component_count": unique,
        "position_count": result["position_count"],
        "accepted_count": int(verdicts["accepted"]),
        "manual_review_count": int(verdicts["manual_review"]),
        "rejected_count": int(verdicts["rejected"]),
        "verdict_total": sum(int(value) for value in verdicts.values()),
        "verdict_total_matches_unique": sum(
            int(value) for value in verdicts.values()
        )
        == unique,
        "by_position_component_count": int(
            sum(int(row["component_count"]) for row in positions)
        ),
        "by_position_verdict_total": int(
            sum(int(row["verdict_total"]) for row in positions)
        ),
        "by_position_consistent": (
            sum(int(row["component_count"]) for row in positions) == unique
            and all(
                int(row["verdict_total"]) == int(row["component_count"])
                for row in positions
            )
        ),
        "verdict_labels_zh": result["verdict_labels_zh"],
    }


def _check_all(rows: list[dict[str, Any]], fields: tuple[str, ...]) -> bool:
    return (
        all(
            all(bool(row.get(field_name, False)) for field_name in fields)
            for row in rows
        )
        if rows
        else False
    )


def _max_metric(rows: list[dict[str, Any]], path: tuple[str, ...]) -> float:
    maximum = 0.0
    for row in rows:
        value: Any = row
        for key in path:
            value = value[key]
        maximum = max(maximum, float(value))
    return maximum


def run_acceptance(
    workdir: str | Path,
    *,
    output_json: str | Path,
    output_trace: str | Path,
) -> dict[str, Any]:
    workdir = Path(workdir)
    if workdir.exists():
        shutil.rmtree(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    scenarios_dir = workdir / "scenarios"
    runs_dir = workdir / "runs"
    references_dir = workdir / "references"
    variants_dir = workdir / "shard_variants"
    faults_dir = workdir / "faults"
    for directory in (runs_dir, references_dir, variants_dir, faults_dir):
        directory.mkdir(parents=True, exist_ok=True)

    generated: dict[str, dict[str, Any]] = {}
    for spec in default_scenarios():
        generated[spec.name] = generate_scenario(
            scenarios_dir / spec.name, spec
        )

    references: dict[str, dict[str, Any]] = {}
    reference_runs: dict[str, dict[str, Any]] = {}
    for name, scenario in generated.items():
        output = references_dir / f"{name}.json"
        run = _run_cli(
            _reference_command(scenario, output),
            timeout_seconds=150.0,
            monitor_tree=False,
        )
        references[name] = read_json(output)
        reference_runs[name] = {
            "scenario": name,
            "elapsed_seconds": float(run["elapsed_seconds"]),
            "output": str(output),
        }

    normal_scenarios = (
        "low_validity",
        "high_validity",
        "high_padding_reordered",
    )
    config_tiers = [
        {"processes": processes, "micro_batch": micro, "accum_window": window}
        for processes in (2, 4)
        for micro in (8, 32)
        for window in (256, 2048)
    ]
    run_rows: list[dict[str, Any]] = []
    for scenario_name in normal_scenarios:
        scenario = generated[scenario_name]
        reference = references[scenario_name]
        scenario_dir = runs_dir / scenario_name
        scenario_dir.mkdir(parents=True, exist_ok=True)
        for config in config_tiers:
            name = (
                f"p{config['processes']}_m{config['micro_batch']}"
                f"_w{config['accum_window']}"
            )
            row = _run_audited_inference(
                scenario,
                reference,
                config,
                scenario_dir / f"{name}.json",
            )
            row["scenario_padding_ratio"] = float(scenario["padding_ratio"])
            row["scenario_report_multiplier"] = float(scenario["report_multiplier"])
            row["scenario_duplicate_rate"] = [
                spec for spec in default_scenarios() if spec.name == scenario_name
            ][0].duplicate_rate
            run_rows.append(row)

    boundary_name = "boundary_equal_lengths"
    boundary_scenario = generated[boundary_name]
    boundary_reference = references[boundary_name]
    boundary_rows: list[dict[str, Any]] = []
    for config in (
        {"processes": 2, "micro_batch": 8, "accum_window": 256},
        {"processes": 4, "micro_batch": 32, "accum_window": 2048},
    ):
        boundary_rows.append(
            _run_audited_inference(
                boundary_scenario,
                boundary_reference,
                config,
                workdir / "boundary" / (
                    f"p{config['processes']}_m{config['micro_batch']}"
                    f"_w{config['accum_window']}.json"
                ),
            )
        )

    shard_rows: list[dict[str, Any]] = []
    for scenario_name in normal_scenarios:
        scenario = generated[scenario_name]
        checkpoint = load_monolithic_checkpoint(scenario["monolithic_checkpoint"])
        manifest = read_json(Path(scenario["archive"]) / "manifest.json")
        batches = manifest["component_batches"]
        for shard_count in (1, 2, 5, 9, 13):
            output_dir = variants_dir / scenario_name / f"shards_{shard_count}"
            write_sharded_archive(
                output_dir,
                checkpoint,
                batches,
                shard_count=shard_count,
                group_count=1,
                seed=20261211 + shard_count,
            )
            archive = load_archive(output_dir)
            comparison = compare_checkpoint_views(
                checkpoint,
                archive,
                tolerance=float(
                    read_json(scenario["config"])["shard_tolerance"]
                ),
            )
            shard_rows.append(
                {
                    "scenario": scenario_name,
                    "archive": str(output_dir),
                    "shard_count": shard_count,
                    "group_count": len(archive.groups),
                    "max_abs_difference": float(comparison["max_abs_difference"]),
                    "within_tolerance": bool(comparison["within_tolerance"]),
                    "all_groups_trusted": all(
                        group["trusted"] for group in comparison["groups"]
                    ),
                }
            )

    fault_scenario = generated["high_padding_reordered"]
    fault_checkpoint = load_monolithic_checkpoint(
        fault_scenario["monolithic_checkpoint"]
    )
    fault_manifest = read_json(Path(fault_scenario["archive"]) / "manifest.json")
    fault_batches = fault_manifest["component_batches"]
    fault_rows: list[dict[str, Any]] = []
    for corrupt_mode in ("missing_entry", "missing_file", "duplicate_shard_id"):
        archive_dir = faults_dir / corrupt_mode / "archive"
        write_sharded_archive(
            archive_dir,
            fault_checkpoint,
            fault_batches,
            shard_count=3,
            group_count=4,
            seed=20261219,
            corrupt_mode=corrupt_mode,
            corrupt_group=2,
        )
        row = _run_audited_inference(
            fault_scenario,
            references["high_padding_reordered"],
            {"processes": 4, "micro_batch": 8, "accum_window": 2048},
            faults_dir / corrupt_mode / "candidate.json",
            archive_override=str(archive_dir),
        )
        row["corrupt_mode"] = corrupt_mode
        row["archive_issues"] = [
            issue
            for group in load_archive(archive_dir).groups
            for issue in [issue.as_dict() for issue in group.issues]
        ]
        row["untrusted_batch_count"] = len(row["untrusted_batches"])
        row["untrusted_ranges"] = [
            {
                "group_id": batch["group_id"],
                "batch_ids": batch["batch_ids"],
                "component_start": batch["component_start"],
                "component_end": batch["component_end"],
                "component_count": batch["component_count"],
            }
            for batch in row["untrusted_batches"]
        ]
        row["explicit_untrusted_conclusion"] = (
            row["untrusted_component_count"] > 0
            and bool(row["untrusted_ranges"])
            and all(
                int(batch["component_end"]) > int(batch["component_start"])
                for batch in row["untrusted_ranges"]
            )
        )
        row["scope_count_matches_ledger"] = (
            int(row["trusted_component_count"])
            + int(row["untrusted_component_count"])
            == int(row["unique_component_count"])
        )
        fault_rows.append(row)

    low_rows = [row for row in run_rows if row["scenario"] == "low_validity"]
    high_rows = [row for row in run_rows if row["scenario"] == "high_validity"]
    high_padding_rows = [
        row for row in run_rows if row["scenario"] == "high_padding_reordered"
    ]
    all_runs = run_rows + boundary_rows + fault_rows
    reference_stepwise_available = all(
        reference.get("reference", {}).get("position_stepwise_reducer_available")
        for reference in references.values()
    )

    requirement_results: dict[str, Any] = {
        "unique_attribution": {
            "ok": all(
                row["duplicate_output_component_count"] == 0
                and row["missing_output_component_count"] == 0
                and row["attribution_error_count"] == 0
                and row["output_component_count"] == row["unique_component_count"]
                for row in all_runs
            ),
            "runs_checked": len(all_runs),
        },
        "weighted_alignment": {
            "ok": all(
                row["audit"]["within_tolerance"]
                and row["audit"]["max_abs_difference"] <= 1e-5
                and row["audit"]["grade_agreement_ok"]
                for row in run_rows + boundary_rows
            ),
            "low_tier_max_abs_difference": _max_metric(
                low_rows, ("audit", "max_abs_difference")
            ),
            "high_tier_max_abs_difference": _max_metric(
                high_rows, ("audit", "max_abs_difference")
            ),
            "minimum_grade_agreement": min(
                float(row["audit"]["grade_agreement"])
                for row in run_rows + boundary_rows
            ),
            "position_stepwise_spot_reducer_available": reference_stepwise_available,
        },
        "shard_reconstruction": {
            "ok": _check_all(shard_rows, ("within_tolerance", "all_groups_trusted")),
            "variants_checked": len(shard_rows),
            "shard_counts_checked": sorted(
                {int(row["shard_count"]) for row in shard_rows}
            ),
            "maximum_abs_difference": max(
                (float(row["max_abs_difference"]) for row in shard_rows),
                default=0.0,
            ),
        },
        "high_padding_reordered": {
            "ok": (
                all(
                    row["audit"]["within_tolerance"]
                    and row["audit"]["grade_agreement_ok"]
                    and row["audit"]["grade_agreement"] >= 0.995
                    and row["duplicate_output_component_count"] == 0
                    and row["missing_output_component_count"] == 0
                    and row["attribution_error_count"] == 0
                    and row["verdict_total_matches_unique"]
                    and row["scenario_padding_ratio"] > 0.6
                    for row in high_padding_rows
                )
                and bool(high_padding_rows)
            ),
            "runs_checked": len(high_padding_rows),
            "scenario_padding_ratio": generated["high_padding_reordered"][
                "padding_ratio"
            ],
            "minimum_grade_agreement": min(
                float(row["audit"]["grade_agreement"])
                for row in high_padding_rows
            )
            if high_padding_rows
            else 0.0,
            "maximum_weighted_difference": _max_metric(
                high_padding_rows, ("audit", "max_abs_difference")
            ),
            "duplicate_rate": generated["high_padding_reordered"][
                "report_multiplier"
            ],
        },
        "resources": {
            "ok": all(
                row["subprocess_seconds"] <= 150.0
                and (
                    row["monitor"] is None
                    or float(row["monitor"]["peak_aggregate_rss_mib"]) <= 640.0
                )
                for row in all_runs
            ),
            "maximum_inference_wall_seconds": max(
                (float(row["subprocess_seconds"]) for row in all_runs),
                default=0.0,
            ),
            "maximum_aggregate_peak_rss_mib": max(
                (
                    float(row["monitor"]["peak_aggregate_rss_mib"])
                    for row in all_runs
                    if row["monitor"] is not None
                ),
                default=0.0,
            ),
            "maximum_aggregate_peak_pss_mib": max(
                (
                    float(row["monitor"]["peak_aggregate_pss_mib"])
                    for row in all_runs
                    if row["monitor"] is not None
                ),
                default=0.0,
            ),
            "wall_limit_seconds": 150.0,
            "memory_limit_mib": 640.0,
        },
        "fault_isolation": {
            "ok": all(
                row["explicit_untrusted_conclusion"]
                and row["scope_count_matches_ledger"]
                and row["audit"]["within_tolerance"]
                and row["audit"]["grade_agreement_ok"]
                and row["duplicate_output_component_count"] == 0
                and row["missing_output_component_count"] == 0
                and row["attribution_error_count"] == 0
                and row["verdict_total_matches_unique"]
                for row in fault_rows
            ),
            "cases": [
                {
                    "corrupt_mode": row["corrupt_mode"],
                    "trusted_component_count": row["trusted_component_count"],
                    "untrusted_component_count": row["untrusted_component_count"],
                    "untrusted_ranges": row["untrusted_ranges"],
                    "archive_issue_codes": sorted(
                        {
                            issue["code"]
                            for issue in row["archive_issues"]
                        }
                    ),
                    "trusted_alignment_max_abs_difference": row["audit"][
                        "max_abs_difference"
                    ],
                }
                for row in fault_rows
            ],
        },
        "boundary_cases": {
            "ok": all(
                row["boundary_configuration"]
                and row["invariants"]["ok"]
                and row["audit"]["within_tolerance"]
                and row["verdict_total_matches_unique"]
                and any(
                    batch["edge_flags"]
                    for batch in row["edge_batches"]
                )
                for row in boundary_rows
            ),
            "runs_checked": len(boundary_rows),
            "edge_flags_observed": sorted(
                {
                    flag
                    for row in boundary_rows
                    for batch in row["edge_batches"]
                    for flag in batch["edge_flags"]
                }
            ),
            "all_invalid_present": any(
                "all_invalid" in batch["edge_flags"]
                for row in boundary_rows
                for batch in row["edge_batches"]
            ),
            "single_valid_present": any(
                "single_valid" in batch["edge_flags"]
                for row in boundary_rows
                for batch in row["edge_batches"]
            ),
            "below_microbatch_present": any(
                "component_count_below_micro_batch" in batch["edge_flags"]
                for row in boundary_rows
                for batch in row["edge_batches"]
            ),
            "equal_length_present": any(
                "all_equal_lengths" in batch["edge_flags"]
                for row in boundary_rows
                for batch in row["edge_batches"]
            ),
            "no_nan_or_nonfinite": all(
                row["invariants"]["checks"]["no_nonfinite_trusted_metrics"]
                for row in boundary_rows
            ),
        },
        "disposition_summary": {
            "ok": all(
                row["verdict_total_matches_unique"]
                and row["by_position_ok"]
                for row in run_rows + boundary_rows + fault_rows
            ),
            "three_categories": [
                "accepted",
                "manual_review",
                "rejected",
            ],
            "labels_zh": {
                "accepted": "可入库",
                "manual_review": "需人工复核",
                "rejected": "拒收",
            },
            "sum_equals_unique_in_every_run": all(
                row["verdict_total_matches_unique"]
                for row in run_rows + boundary_rows + fault_rows
            ),
        },
    }

    result = {
        "schema_version": 1,
        "ok": all(
            bool(section["ok"]) for section in requirement_results.values()
        ),
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "environment": {
            "python": sys.version.split()[0],
            "platform": sys.platform,
            "project_root": str(ROOT),
        },
        "config_tiers": {
            "processes": [2, 4],
            "micro_batches": [8, 32],
            "accum_windows": [256, 2048],
            "score_tolerance": 1e-5,
            "shard_tolerance": 1e-6,
            "grade_agreement_min": 0.995,
            "runtime_limit_seconds": 150.0,
            "memory_limit_mib": 640.0,
        },
        "generated_scenarios": generated,
        "reference_runs": reference_runs,
        "requirements": requirement_results,
        "runs": run_rows,
        "boundary_runs": boundary_rows,
        "shard_variants": shard_rows,
        "fault_runs": fault_rows,
        "artifacts": {
            "workdir": str(workdir),
            "result_json": str(Path(output_json)),
            "trace_jsonl": str(Path(output_trace)),
        },
    }
    write_json(output_json, result)
    trace_path = Path(output_trace)
    trace_path.parent.mkdir(parents=True, exist_ok=True)
    with trace_path.open("w", encoding="utf-8") as handle:
        for row in run_rows + boundary_rows + fault_rows:
            handle.write(
                json.dumps(
                    {
                        "scenario": row["scenario"],
                        "processes": row["processes"],
                        "micro_batch": row["micro_batch"],
                        "accum_window": row["accum_window"],
                        "wall_seconds": row["subprocess_seconds"],
                        "aggregate_peak_rss_mib": (
                            row["monitor"]["peak_aggregate_rss_mib"]
                            if row["monitor"] is not None
                            else None
                        ),
                        "max_abs_difference": row["audit"]["max_abs_difference"],
                        "grade_agreement": row["audit"]["grade_agreement"],
                        "verdict_counts": row["verdict_counts"],
                        "boundary_configuration": row["boundary_configuration"],
                        "ok": (
                            row["audit"]["ok"]
                            and row["invariants"]["ok"]
                            and row["verdict_total_matches_unique"]
                        ),
                    },
                    ensure_ascii=False,
                    separators=(",", ":"),
                    allow_nan=False,
                )
                + "\n"
            )
    return result


__all__ = ["run_acceptance"]
