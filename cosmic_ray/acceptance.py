from __future__ import annotations

import csv
import datetime as dt
import json
import platform
import shutil
import sys
import time
from pathlib import Path
from typing import Any

import torch

from .audit import _segment_ledger_projection, audit_runs, load_checkpoint
from .data import PreparedData, prepare_dataset
from .engine import TrainConfig, run_distributed, run_reference


def _max_process_peak(result: dict[str, Any]) -> float:
    peaks = result.get("process_peak_rss_mib", {})
    return max((float(value) for value in peaks.values()), default=0.0)


def _run_name(scale: str, mode: str, window: int) -> str:
    return f"{scale}_{mode}_w{window}"


def _strict_repeat(
    first: Path, second: Path
) -> tuple[bool, dict[str, Any]]:
    first_accounting = json.loads(
        (first / "accounting.json").read_text(encoding="utf-8")
    )
    second_accounting = json.loads(
        (second / "accounting.json").read_text(encoding="utf-8")
    )
    accounting_equal = (
        first_accounting["windows"] == second_accounting["windows"]
        and first_accounting["totals"] == second_accounting["totals"]
        and first_accounting["invariants"] == second_accounting["invariants"]
    )
    first_untrusted = _segment_ledger_projection(first / "untrusted_segments.csv")
    second_untrusted = _segment_ledger_projection(second / "untrusted_segments.csv")
    first_checkpoint = load_checkpoint(first / "checkpoint.pt")
    second_checkpoint = load_checkpoint(second / "checkpoint.pt")
    state_equal = list(first_checkpoint["model_state_dict"]) == list(
        second_checkpoint["model_state_dict"]
    )
    if state_equal:
        state_equal = all(
            torch.equal(
                first_checkpoint["model_state_dict"][name],
                second_checkpoint["model_state_dict"][name],
            )
            for name in first_checkpoint["model_state_dict"]
        )
    first_result = json.loads((first / "run_result.json").read_text(encoding="utf-8"))
    second_result = json.loads(
        (second / "run_result.json").read_text(encoding="utf-8")
    )
    first_time = float(first_result["train_seconds"])
    second_time = float(second_result["train_seconds"])
    timing_variation = abs(second_time - first_time) / max(first_time, 1e-12)
    detail = {
        "checkpoint_parameters_equal": bool(state_equal),
        "window_accounting_equal": bool(accounting_equal),
        "untrusted_segments_equal": first_untrusted == second_untrusted,
        "first_train_seconds": first_time,
        "second_train_seconds": second_time,
        "timing_relative_variation": timing_variation,
        "timing_within_15_percent": timing_variation <= 0.15,
    }
    passed = (
        detail["checkpoint_parameters_equal"]
        and detail["window_accounting_equal"]
        and detail["untrusted_segments_equal"]
        and detail["timing_within_15_percent"]
    )
    return passed, detail


def _write_markdown_summary(path: Path, report: dict[str, Any]) -> None:
    lines = [
        "# Acceptance Summary",
        "",
        f"- Overall: **{'PASS' if report['all_pass'] else 'FAIL'}**",
        f"- Runs: {report['summary']['runs']}",
        f"- Aligned runs: {report['summary']['aligned_runs']}",
        (
            "- Max checkpoint relative difference: "
            f"`{report['summary']['max_checkpoint_relative_difference']:.3e}`"
        ),
        (
            "- Max 3x/1x timing ratio: "
            f"`{report['summary']['max_three_x_timing_ratio']:.3f}`"
        ),
        (
            "- 3x peak RSS: "
            f"`{report['summary']['three_x_peak_rss_mib']:.1f} MiB`"
        ),
        (
            "- 3x/original peak RSS ratio: "
            f"`{report['summary']['three_x_memory_ratio']:.3f}`"
        ),
        f"- Repeatability: `{report['repeatability']['passed']}`",
        "",
        "## Checks",
        "",
    ]
    for name, passed in report["checks"].items():
        lines.append(f"- `{name}`: `{passed}`")
    lines.extend(
        [
            "",
            "## Matrix",
            "",
            "| scale | world | micro | window | aligned | diff windows | max param diff | "
            "time ratio | peak RSS MiB |",
            "| --- | ---: | ---: | ---: | --- | ---: | ---: | ---: | ---: |",
        ]
    )
    for row in report["matrix"]:
        lines.append(
            "| "
            + " | ".join(
                (
                    str(row["scale"]),
                    str(row["world_size"]),
                    str(row["micro_batch"]),
                    str(row["accum_window"]),
                    str(row["aligned"]),
                    str(row["differing_window_count"]),
                    f"{row['checkpoint_max_relative_difference']:.3e}",
                    f"{row['timing_ratio']:.3f}",
                    f"{row['max_process_peak_rss_mib']:.1f}",
                )
            )
            + " |"
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def run_acceptance(
    original_path: str | Path,
    three_x_path: str | Path,
    output_dir: str | Path,
    *,
    epochs: int = 16,
    hidden: int = 256,
    threads: int = 1,
    seed: int = 20261211,
    include_repeat: bool = True,
    keep_run_artifacts: bool = False,
) -> dict[str, Any]:
    started = time.perf_counter()
    output_dir = Path(output_dir)
    runs_dir = output_dir / "runs"
    audits_dir = output_dir / "audits"
    if runs_dir.exists():
        shutil.rmtree(runs_dir)
    if audits_dir.exists():
        shutil.rmtree(audits_dir)
    runs_dir.mkdir(parents=True, exist_ok=True)
    audits_dir.mkdir(parents=True, exist_ok=True)
    datasets = {
        "original": Path(original_path),
        "three_x": Path(three_x_path),
    }
    configurations = [
        {"world_size": world, "micro_batch": micro, "accum_window": window}
        for world in (2, 4)
        for micro in (8, 32)
        for window in (512, 2048)
    ]
    prepared: dict[tuple[str, int], PreparedData] = {}
    references: dict[tuple[str, int, int], dict[str, Any]] = {}
    matrix: list[dict[str, Any]] = []

    for scale, path in datasets.items():
        for window in (512, 2048):
            prepared[(scale, window)] = prepare_dataset(path, window)
            for micro in (8, 32):
                reference_dir = runs_dir / (
                    _run_name(scale, "reference", window) + f"_m{micro}"
                )
                reference_config = TrainConfig(
                    accum_window=window,
                    micro_batch=micro,
                    epochs=epochs,
                    hidden=hidden,
                    threads=threads,
                    seed=seed,
                    mode="reference",
                )
                reference_run = run_reference(
                    prepared[(scale, window)], reference_config, reference_dir
                )
                references[(scale, window, micro)] = reference_run.result

        for configuration in configurations:
            window = configuration["accum_window"]
            world = configuration["world_size"]
            micro = configuration["micro_batch"]
            name = (
                f"{scale}_distributed_w{window}_m{micro}_p{world}"
            )
            candidate_dir = runs_dir / name
            config = TrainConfig(
                accum_window=window,
                micro_batch=micro,
                world_size=world,
                epochs=epochs,
                hidden=hidden,
                threads=threads,
                seed=seed,
                mode="distributed",
            )
            candidate_run = run_distributed(
                prepared[(scale, window)], config, candidate_dir
            )
            audit = audit_runs(
                runs_dir
                / (_run_name(scale, "reference", window) + f"_m{micro}"),
                candidate_dir,
                audits_dir / name,
            )
            reference_result = references[(scale, window, micro)]
            timing_ratio = float(candidate_run.result["train_seconds"]) / max(
                float(reference_result["train_seconds"]), 1e-12
            )
            row = {
                "scale": scale,
                "world_size": world,
                "micro_batch": micro,
                "accum_window": window,
                "aligned": audit["aligned"],
                "differing_window_count": audit["window_accounting"][
                    "differing_window_count"
                ],
                "checkpoint_max_relative_difference": audit["checkpoint"][
                    "max_relative_difference"
                ],
                "first_parameter_exceeding": audit["checkpoint"][
                    "first_parameter_exceeding"
                ],
                "train_seconds": candidate_run.result["train_seconds"],
                "reference_train_seconds": reference_result["train_seconds"],
                "timing_ratio": timing_ratio,
                "timing_within_1_3": timing_ratio <= 1.3,
                "max_process_peak_rss_mib": _max_process_peak(
                    candidate_run.result
                ),
                "reference_peak_rss_mib": _max_process_peak(reference_result),
                "candidate_dir": str(candidate_dir),
                "reference_dir": str(reference_dir),
            }
            matrix.append(row)

    original_peak = max(
        (
            row["max_process_peak_rss_mib"]
            for row in matrix
            if row["scale"] == "original"
        ),
        default=0.0,
    )
    three_x_peak = max(
        (
            row["max_process_peak_rss_mib"]
            for row in matrix
            if row["scale"] == "three_x"
        ),
        default=0.0,
    )
    memory_ratio = three_x_peak / max(original_peak, 1e-12)
    for row in matrix:
        row["memory_within_640_mib"] = row["max_process_peak_rss_mib"] <= 640.0
        row["three_x_memory_ratio"] = memory_ratio if row["scale"] == "three_x" else None
        row["three_x_memory_ratio_within_2_5"] = (
            memory_ratio <= 2.5 if row["scale"] == "three_x" else None
        )

    repeat_detail: dict[str, Any] | None = None
    repeat_pass = True
    if include_repeat:
        repeat_config = configurations[-1]
        window = repeat_config["accum_window"]
        world = repeat_config["world_size"]
        micro = repeat_config["micro_batch"]
        first_name = (
            f"three_x_distributed_w{window}_m{micro}_p{world}"
        )
        second_dir = runs_dir / f"{first_name}_repeat"
        repeat_cfg = TrainConfig(
            accum_window=window,
            micro_batch=micro,
            world_size=world,
            epochs=epochs,
            hidden=hidden,
            threads=threads,
            seed=seed,
            mode="distributed",
        )
        run_distributed(prepared[("three_x", window)], repeat_cfg, second_dir)
        repeat_pass, repeat_detail = _strict_repeat(
            runs_dir / first_name, second_dir
        )

    all_rows_aligned = all(row["aligned"] for row in matrix)
    all_windows_equal = all(row["differing_window_count"] == 0 for row in matrix)
    all_checkpoints_equal = all(
        row["first_parameter_exceeding"] is None for row in matrix
    )
    three_x_timing = [
        row["timing_within_1_3"] for row in matrix if row["scale"] == "three_x"
    ]
    all_timing = all(three_x_timing)
    all_memory = three_x_peak <= 640.0 and memory_ratio <= 2.5
    all_pass = (
        all_rows_aligned
        and all_windows_equal
        and all_checkpoints_equal
        and all_timing
        and all_memory
        and repeat_pass
    )
    report = {
        "schema_version": 1,
        "generated_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "environment": {
            "python": sys.version,
            "platform": platform.platform(),
            "torch": torch.__version__,
            "threads_per_process": threads,
        },
        "limits": {
            "checkpoint_relative_tolerance": 1e-5,
            "three_x_timing_ratio": 1.3,
            "peak_rss_mib": 640.0,
            "three_x_peak_ratio": 2.5,
            "repeat_timing_variation": 0.15,
        },
        "inputs": {name: str(path.resolve()) for name, path in datasets.items()},
        "configurations": configurations,
        "matrix": matrix,
        "memory": {
            "original_peak_rss_mib": original_peak,
            "three_x_peak_rss_mib": three_x_peak,
            "three_x_to_original_ratio": memory_ratio,
            "within_640_mib": three_x_peak <= 640.0,
            "within_2_5x": memory_ratio <= 2.5,
        },
        "repeatability": {
            "included": include_repeat,
            "passed": repeat_pass,
            "details": repeat_detail,
        },
        "checks": {
            "all_window_accounting_aligned": all_rows_aligned and all_windows_equal,
            "all_checkpoints_aligned": all_checkpoints_equal,
            "three_x_timing_within_1_3": all_timing,
            "three_x_memory_within_limits": all_memory,
            "repeatability_passed": repeat_pass,
        },
        "all_pass": all_pass,
        "run_artifacts_retained": keep_run_artifacts,
        "run_artifacts_root": str(runs_dir),
        "elapsed_seconds": time.perf_counter() - started,
        "summary": {
            "all_pass": all_pass,
            "runs": len(matrix),
            "aligned_runs": sum(bool(row["aligned"]) for row in matrix),
            "max_checkpoint_relative_difference": max(
                float(row["checkpoint_max_relative_difference"]) for row in matrix
            ),
            "max_three_x_timing_ratio": max(
                (
                    float(row["timing_ratio"])
                    for row in matrix
                    if row["scale"] == "three_x"
                ),
                default=0.0,
            ),
            "three_x_peak_rss_mib": three_x_peak,
            "three_x_memory_ratio": memory_ratio,
            "repeatability_passed": repeat_pass,
        },
    }
    report_path = output_dir / "acceptance_report.json"
    report_path.write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    with (output_dir / "acceptance_matrix.csv").open(
        "w", encoding="utf-8", newline=""
    ) as handle:
        fieldnames = [
            "scale",
            "world_size",
            "micro_batch",
            "accum_window",
            "aligned",
            "differing_window_count",
            "checkpoint_max_relative_difference",
            "timing_ratio",
            "timing_within_1_3",
            "max_process_peak_rss_mib",
            "memory_within_640_mib",
            "three_x_memory_ratio_within_2_5",
        ]
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(matrix)
    _write_markdown_summary(output_dir / "acceptance_summary.md", report)
    if not keep_run_artifacts and runs_dir.exists():
        shutil.rmtree(runs_dir)
    return report
