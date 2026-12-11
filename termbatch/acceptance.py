"""End-to-end acceptance matrix and resource accounting."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import numpy as np

from .compare import compare_directory, compare_run, load_saved_run
from .generate import generate_all
from .schema import (
    discover_file,
    load_labels,
    load_params,
    load_reference,
    load_requests,
)


def _dataset_paths(root: Path, scale: str) -> Dict[str, Path]:
    directory = root / scale
    params_path = discover_file(directory, ("matcher_params.npz", "params.npz", "weights.npz"))
    labels_path = discover_file(directory, ("labels.tsv", "labels.csv", "vocab.tsv", "labels.json"))
    requests_path = discover_file(directory, ("requests.tsv", "requests.csv", "requests.jsonl", "samples.tsv"))
    reference_path = discover_file(directory / "reference", ("reference_outputs.npz", "reference.npz", "reference.jsonl"))
    if reference_path is None:
        reference_path = discover_file(directory, ("reference_outputs.npz", "reference.npz"))
    if params_path is None or requests_path is None:
        raise FileNotFoundError(f"dataset {directory} is missing requests or matcher parameters")
    return {
        "directory": directory,
        "params": params_path,
        "labels": labels_path,
        "requests": requests_path,
        "reference": reference_path,
        "shards": discover_file(directory, ("shards.tsv", "shards.csv", "shards.json")),
    }


def _load_dataset(root: Path, scale: str):
    paths = _dataset_paths(root, scale)
    params = load_params(paths["params"])
    labels, token_map = load_labels(paths["labels"], params.n_labels)
    if params.fragment_vocab:
        for index, token in enumerate(params.fragment_vocab):
            token_map.setdefault(str(token), index)
    table = load_requests(
        paths["requests"], vocab_size=params.vocab_size,
        token_map=token_map, max_fragments=256,
    )
    reference = load_reference(paths["reference"]) if paths["reference"] is not None else None
    return paths, params, labels, table, reference


def _run_cli(
    *,
    project_root: Path,
    requests: Path,
    params: Path,
    labels: Optional[Path],
    out_dir: Path,
    microbatch: int,
    order: str,
    shards: int,
    reference: Optional[Path],
    shard_file: Optional[Path] = None,
) -> Dict[str, Any]:
    if out_dir.exists():
        shutil.rmtree(out_dir)
    command = [
        sys.executable, "-m", "termbatch", "run",
        "--requests", str(requests),
        "--params", str(params),
        "--out", str(out_dir),
        "--microbatch-size", str(microbatch),
        "--order", order,
        "--shards", str(shards),
    ]
    if labels is not None:
        command.extend(["--labels", str(labels)])
    if reference is not None:
        command.extend(["--reference", str(reference)])
    if shard_file is not None and order == "shards":
        command.extend(["--shard-file", str(shard_file)])
    env = dict(os.environ)
    env["PYTHONPATH"] = str(project_root) + os.pathsep + env.get("PYTHONPATH", "")
    start = time.perf_counter()
    completed = subprocess.run(
        command, cwd=project_root, env=env, text=True,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    wall = time.perf_counter() - start
    if completed.returncode != 0:
        raise RuntimeError(
            f"run failed ({completed.returncode}) for {order}/w{microbatch}:\n"
            f"stdout:\n{completed.stdout}\nstderr:\n{completed.stderr}"
        )
    summary = json.loads((out_dir / "summary.json").read_text(encoding="utf-8"))
    summary["wall_seconds"] = wall
    summary["command"] = command
    return summary


def _invariance(reference_run, run, *, probability_limit: float = 2e-5) -> Dict[str, Any]:
    rank_diff = 0
    for i in range(reference_run.request_seq.shape[0]):
        if reference_run.status[i] == "empty" and run.status[i] == "empty":
            continue
        if not np.array_equal(reference_run.rankings[i], run.rankings[i]):
            rank_diff += 1
    max_prob = 0.0
    for i in range(reference_run.request_seq.shape[0]):
        if reference_run.status[i] == "empty" and run.status[i] == "empty":
            continue
        max_prob = max(
            max_prob,
            float(np.max(np.abs(
                np.asarray(reference_run.probabilities[i]) - np.asarray(run.probabilities[i])
            ))),
        )
    return {
        "rank_mismatch_requests": rank_diff,
        "probability_max_abs_diff": max_prob,
        "probability_limit": probability_limit,
        "passed": rank_diff == 0 and max_prob <= probability_limit,
    }


def run_acceptance(
    root: str | Path = "data",
    out_root: str | Path = "artifacts/acceptance",
    *,
    widths: Sequence[int] = (1, 8, 32),
    orders: Sequence[str] = ("source", "ascending", "descending", "shards"),
    scales: Sequence[str] = ("base", "triple"),
    shards: int = 4,
    regenerate: bool = False,
    keep_runs: bool = True,
) -> Dict[str, Any]:
    project_root = Path(__file__).resolve().parent.parent
    data_root = Path(root)
    if regenerate or not (data_root / "manifest.json").exists():
        generate_all(data_root)
    out_root = Path(out_root)
    out_root.mkdir(parents=True, exist_ok=True)

    loaded = {}
    for scale in scales:
        loaded[scale] = _load_dataset(data_root, scale)

    runs: Dict[str, List[Dict[str, Any]]] = {}
    for scale in scales:
        paths, params, labels, table, reference = loaded[scale]
        scale_runs: List[Dict[str, Any]] = []
        for order in orders:
            for width in widths:
                run_dir = out_root / "runs" / scale / f"{order}-w{width:03d}"
                summary = _run_cli(
                    project_root=project_root,
                    requests=paths["requests"],
                    params=paths["params"],
                    labels=paths["labels"],
                    out_dir=run_dir,
                    microbatch=width,
                    order=order,
                    shards=shards,
                    reference=None,
                    shard_file=paths.get("shards") if order == "shards" else None,
                )
                comparison = compare_directory(run_dir, reference, table)
                saved = load_saved_run(run_dir)
                entry = {
                    "scale": scale,
                    "order": order,
                    "microbatch": int(width),
                    "directory": str(run_dir),
                    "summary": summary,
                    "comparison": comparison,
                    "run": saved,
                }
                scale_runs.append(entry)
                if not keep_runs and not comparison["passed"]:
                    # Keep failing runs for inspection even with keep_runs=False.
                    pass
        runs[scale] = scale_runs

    invariance: Dict[str, Any] = {}
    for scale in scales:
        baseline = next(
            (entry for entry in runs[scale] if entry["order"] == orders[0] and entry["microbatch"] == widths[0]),
            runs[scale][0],
        )
        entries = []
        for entry in runs[scale]:
            metrics = _invariance(baseline["run"], entry["run"])
            metrics.update({
                "order": entry["order"],
                "microbatch": entry["microbatch"],
            })
            entries.append(metrics)
        invariance[scale] = {
            "baseline": {"order": baseline["order"], "microbatch": baseline["microbatch"]},
            "runs": entries,
            "passed": all(item["passed"] for item in entries),
            "rank_diff_total": int(sum(item["rank_mismatch_requests"] for item in entries)),
            "probability_max_abs_diff": float(max(item["probability_max_abs_diff"] for item in entries)),
        }

    resource: Dict[str, Any] = {}
    for scale in scales:
        elapsed = [float(entry["summary"]["elapsed_seconds"]) for entry in runs[scale]]
        wall = [float(entry["summary"]["wall_seconds"]) for entry in runs[scale]]
        rss = [float(entry["summary"]["peak_rss_mib"]) for entry in runs[scale]]
        resource[scale] = {
            "runs": len(runs[scale]),
            "elapsed_seconds_max": max(elapsed),
            "elapsed_seconds_median": float(np.median(elapsed)),
            "wall_seconds_max": max(wall),
            "wall_seconds_median": float(np.median(wall)),
            "peak_rss_mib_max": max(rss),
        }
    base = resource.get("base", {})
    triple = resource.get("triple", {})
    resource_checks = {
        "base_256mib_9s": (
            base.get("peak_rss_mib_max", float("inf")) <= 256.0
            and base.get("elapsed_seconds_max", float("inf")) <= 9.0
        ),
        "base_512mib_5_5s": (
            base.get("peak_rss_mib_max", float("inf")) <= 512.0
            and base.get("elapsed_seconds_max", float("inf")) <= 5.5
        ),
        "triple_memory_640mib": triple.get("peak_rss_mib_max", float("inf")) <= 640.0,
        "triple_time_4_5x_base": (
            triple.get("elapsed_seconds_max", float("inf"))
            <= 4.5 * base.get("elapsed_seconds_max", 1.0)
        ),
    }
    resource_checks["passed"] = all(resource_checks.values())

    correctness = {
        scale: {
            "all_runs_passed": all(entry["comparison"]["passed"] for entry in runs[scale]),
            "rank_mismatch_total": int(sum(
                entry["comparison"]["rank_mismatch_requests"] for entry in runs[scale]
            )),
            "probability_max_abs_diff": float(max(
                entry["comparison"]["probability_max_abs_diff"] for entry in runs[scale]
            )),
            "contribution_relative_max": float(max(
                entry["comparison"]["contribution_relative_max"] for entry in runs[scale]
            )),
            "position_error_total": int(sum(
                entry["comparison"]["position_error_count"] for entry in runs[scale]
            )),
            "duplicate_error_total": int(sum(
                entry["comparison"]["duplicate_attribution_error_count"] for entry in runs[scale]
            )),
            "empty_error_total": int(sum(
                entry["comparison"]["empty_candidate_error_count"]
                + entry["comparison"]["empty_ranked_shape_error_count"]
                for entry in runs[scale]
            )),
        }
        for scale in scales
    }
    passed = (
        all(item["all_runs_passed"] for item in correctness.values())
        and all(item["passed"] for item in invariance.values())
        and resource_checks["passed"]
    )
    report = {
        "format": "termbatch-acceptance/v1",
        "passed": passed,
        "data_root": str(data_root),
        "matrix": {
            "scales": list(scales),
            "widths": [int(value) for value in widths],
            "orders": list(orders),
            "shards": int(shards),
        },
        "correctness": correctness,
        "invariance": {
            key: {k: v for k, v in value.items() if k != "runs"}
            for key, value in invariance.items()
        },
        "invariance_runs": invariance,
        "resource": resource,
        "resource_checks": resource_checks,
        "runs": {
            scale: [
                {
                    "order": entry["order"],
                    "microbatch": entry["microbatch"],
                    "directory": entry["directory"],
                    "passed": entry["comparison"]["passed"],
                    "summary": {
                        "n_requests": entry["summary"]["n_requests"],
                        "elapsed_seconds": entry["summary"]["elapsed_seconds"],
                        "score_seconds": entry["summary"].get("score_seconds"),
                        "write_seconds": entry["summary"].get("write_seconds"),
                        "peak_rss_mib": entry["summary"]["peak_rss_mib"],
                        "wall_seconds": entry["summary"]["wall_seconds"],
                    },
                    "comparison": {
                        "rank_mismatch_requests": entry["comparison"]["rank_mismatch_requests"],
                        "probability_mean_abs_diff": entry["comparison"]["probability_mean_abs_diff"],
                        "probability_max_abs_diff": entry["comparison"]["probability_max_abs_diff"],
                        "contribution_relative_max": entry["comparison"]["contribution_relative_max"],
                        "position_error_count": entry["comparison"]["position_error_count"],
                        "duplicate_attribution_error_count": entry["comparison"]["duplicate_attribution_error_count"],
                        "empty_candidate_error_count": entry["comparison"]["empty_candidate_error_count"],
                        "issue_count": entry["comparison"]["issue_count"],
                    },
                }
                for entry in runs[scale]
            ]
            for scale in scales
        },
    }
    (out_root.parent / "acceptance_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (out_root.parent / "result.json").write_text(
        json.dumps({
            "passed": passed,
            "correctness": correctness,
            "invariance": report["invariance"],
            "resource_checks": resource_checks,
            "resource": resource,
        }, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return report

