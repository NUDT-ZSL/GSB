"""End-to-end verification, reproducibility, and persistence orchestration."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from .common import (
    ROUNDING_MODE,
    canonical_json_sha256,
    json_read,
    json_write,
    sha256_file,
)
from .core import (
    AnalysisResult,
    Dataset,
    analyze_dataset,
    load_dataset,
    write_analysis,
)
from .reference import compare_with_reference, run_reference


CANONICAL_FILES = (
    "frame_aggregates.json",
    "merge_order.json",
    "error_partition.json",
)


def _json_diff(
    left: Any, right: Any, path: str = "$"
) -> list[dict[str, Any]]:
    if type(left) is not type(right):
        return [
            {
                "path": path,
                "reason": "type_mismatch",
                "left_type": type(left).__name__,
                "right_type": type(right).__name__,
            }
        ]
    if isinstance(left, dict):
        differences: list[dict[str, Any]] = []
        for key in sorted(set(left) | set(right)):
            if key not in left or key not in right:
                differences.append(
                    {
                        "path": f"{path}.{key}",
                        "reason": "missing_field",
                        "left_present": key in left,
                        "right_present": key in right,
                    }
                )
            else:
                differences.extend(
                    _json_diff(left[key], right[key], f"{path}.{key}")
                )
        return differences
    if isinstance(left, list):
        differences = []
        if len(left) != len(right):
            differences.append(
                {
                    "path": path,
                    "reason": "length_mismatch",
                    "left": len(left),
                    "right": len(right),
                }
            )
        for position in range(min(len(left), len(right))):
            differences.extend(
                _json_diff(
                    left[position], right[position], f"{path}[{position}]"
                )
            )
        return differences
    if left != right:
        return [
            {
                "path": path,
                "reason": "value_mismatch",
                "left": left,
                "right": right,
            }
        ]
    return []


def run_one(
    manifest_path: str | Path,
    capacity: int,
    output_dir: str | Path,
    *,
    write_outputs: bool = True,
) -> tuple[AnalysisResult, dict[str, Any], dict[str, Any]]:
    dataset = load_dataset(manifest_path)
    analysis = analyze_dataset(dataset, capacity)
    reference = run_reference(manifest_path)
    comparison = compare_with_reference(analysis, reference)
    if write_outputs:
        output_path = Path(output_dir)
        output_path.mkdir(parents=True, exist_ok=True)
        write_analysis(analysis, output_path)
        json_write(output_path / "reference_result.json", reference)
        json_write(output_path / "reference_comparison.json", comparison)
        meta = dict(analysis.meta)
        meta["canonical_sha256"] = {
            filename: sha256_file(output_path / filename)
            for filename in CANONICAL_FILES
        }
        meta["reference_comparison"] = {
            "status": comparison["status"],
            "max_abs_error": comparison["max_abs_error"],
            "max_error_location": comparison["max_error_location"],
            "frame_mismatch_count": len(comparison["frame_mismatches"]),
            "key_mismatch_count": len(comparison["key_mismatches"]),
        }
        json_write(output_path / "run_meta.json", meta)
    return analysis, reference, comparison


def _sample_manifest(
    sample_dir: Path,
    *,
    seed: int,
    table_descriptor: dict[str, Any],
    frames: list[dict[str, Any]],
) -> Path:
    manifest = {
        "schema_version": 1,
        "seed": seed,
        "embedding_table": table_descriptor,
        "frames": frames,
    }
    path = sample_dir / "input_manifest.json"
    json_write(path, manifest)
    return path


def _entries(
    indices: list[int],
    weight_pattern: list[float] | None = None,
) -> list[dict[str, Any]]:
    if weight_pattern is None:
        weight_pattern = [1.0]
    return [
        {
            "index": index,
            "weight": float(weight_pattern[position % len(weight_pattern)]),
        }
        for position, index in enumerate(indices)
    ]


def _tree_leaf_count(analysis: AnalysisResult, frame_id: int, index: int) -> int:
    for frame in analysis.tree_merge["frames"]:
        if int(frame["frame_id"]) != frame_id:
            continue
        for key in frame["keys"]:
            if int(key["index"]) == index:
                return len(key["leaf_blocks"])
    return 0


def _scatter_counts(
    analysis: AnalysisResult, frame_id: int, index: int
) -> list[int]:
    counts: list[int] = []
    for block in analysis.processed_blocks:
        key = block.keys.get((frame_id, index))
        if key is not None:
            counts.append(key.count)
    return counts


def _sample_check(
    dataset: Dataset,
    sample_root: Path,
    name: str,
    frames: list[dict[str, Any]],
    capacity: int,
    checker: Any,
    boundary_note: str,
) -> dict[str, Any]:
    sample_dir = sample_root / name
    sample_dir.mkdir(parents=True, exist_ok=True)
    descriptor = {
        "path": "../embedding_table.npy",
        "rows": dataset.rows,
        "dim": dataset.dim,
        "storage_dtype": dataset.storage_dtype,
        "accumulator_dtype": dataset.accumulator_dtype,
        "output_dtype": dataset.output_dtype,
        "rounding": ROUNDING_MODE,
    }
    manifest_path = _sample_manifest(
        sample_dir,
        seed=int(dataset.manifest.get("seed", 0)),
        table_descriptor=descriptor,
        frames=frames,
    )
    sample_dataset = load_dataset(manifest_path)
    analysis = analyze_dataset(sample_dataset, capacity)
    checks = checker(analysis)
    status = "PASS" if all(bool(check["passed"]) for check in checks) else "FAIL"
    result = {
        "name": name,
        "status": status,
        "chunk_capacity": capacity,
        "manifest": str(manifest_path),
        "checks": checks,
        "boundary_note": boundary_note,
        "frame_count": len(frames),
        "block_count": len(analysis.processed_blocks),
        "frame_aggregates": analysis.frame_aggregates,
        "tree_leaves": {
            f"{frame['frame_id']}:{key['index']}": len(key["leaf_blocks"])
            for frame in analysis.tree_merge["frames"]
            for key in frame["keys"]
        },
    }
    json_write(sample_dir / "sample_result.json", result)
    return result


def _check_all_same(analysis: AnalysisResult) -> list[dict[str, Any]]:
    shared_index = 4
    checks: list[dict[str, Any]] = []
    for frame in analysis.frame_aggregates["frames"]:
        frame_id = int(frame["frame_id"])
        expected_count = len(
            next(
                item["entries"]
                for item in analysis.dataset.manifest["frames"]
                if int(item["frame_id"]) == frame_id
            )
        )
        checks.append(
            {
                "name": f"frame_{frame_id}_final_count",
                "passed": int(frame["index_counts"][str(shared_index)]) == expected_count,
                "actual": int(frame["index_counts"][str(shared_index)]),
                "expected": expected_count,
            }
        )
    within_block_ok = True
    for block in analysis.processed_blocks:
        for frame_id, count in block.report["frame_valid_entry_counts"].items():
            if count <= 0:
                continue
            repetition = block.report["keypoint_repetition"]
            within_block_ok = within_block_ok and set(repetition.keys()) == {
                str(shared_index)
            }
    checks.append(
        {
            "name": "all_repeats_folded_only_within_their_blocks",
            "passed": within_block_ok,
        }
    )
    cross_block_for_frame_1 = _tree_leaf_count(analysis, 1, shared_index)
    checks.append(
        {
            "name": "same_key_uses_cross_block_binary_tree",
            "passed": cross_block_for_frame_1 >= 2,
            "leaf_blocks": cross_block_for_frame_1,
            "expected_at_least": 2,
        }
    )
    return checks


def _check_all_unique(analysis: AnalysisResult) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    scatter_unique = all(
        key.count == 1
        for block in analysis.processed_blocks
        for key in block.keys.values()
    )
    checks.append(
        {
            "name": "every_scatter_add_count_is_one",
            "passed": scatter_unique,
        }
    )
    final_unique = all(
        all(int(count) == 1 for count in frame["index_counts"].values())
        for frame in analysis.frame_aggregates["frames"]
    )
    checks.append(
        {
            "name": "every_final_keypoint_count_is_one",
            "passed": final_unique,
        }
    )
    single_leaf = all(
        len(key["leaf_blocks"]) == 1
        for frame in analysis.tree_merge["frames"]
        for key in frame["keys"]
    )
    checks.append(
        {
            "name": "no_binary_tree_merge_needed",
            "passed": single_leaf,
        }
    )
    return checks


def _check_cross_block(analysis: AnalysisResult) -> list[dict[str, Any]]:
    target = 9
    checks: list[dict[str, Any]] = []
    frame_zero = next(
        frame
        for frame in analysis.frame_aggregates["frames"]
        if int(frame["frame_id"]) == 0
    )
    checks.append(
        {
            "name": "frame_0_total_count_preserved",
            "passed": int(frame_zero["index_counts"][str(target)]) == 10,
            "actual": int(frame_zero["index_counts"][str(target)]),
            "expected": 10,
        }
    )
    block_counts = _scatter_counts(analysis, 0, target)
    checks.append(
        {
            "name": "same_key_not_merged_early_across_blocks",
            "passed": len(block_counts) >= 2
            and all(count > 0 for count in block_counts),
            "block_local_counts": block_counts,
        }
    )
    leaf_blocks = _tree_leaf_count(analysis, 0, target)
    checks.append(
        {
            "name": "cross_block_tree_combines_all_leaves",
            "passed": leaf_blocks >= 2,
            "leaf_blocks": leaf_blocks,
        }
    )
    return checks


def _check_saturation(analysis: AnalysisResult) -> list[dict[str, Any]]:
    target = 0
    final_events = [
        event
        for event in analysis.error_partition["saturations"]
        if event.get("frame_id") == 0
        and event.get("index") == target
        and event.get("stage") in {"final_key_sum", "frame_vector_sum", "block_key_sum"}
    ]
    frame = next(
        frame
        for frame in analysis.frame_aggregates["frames"]
        if int(frame["frame_id"]) == 0
    )
    clipped_values = [
        component
        for component in frame["vector"]
        if abs(float(component)) == 65504.0
    ]
    return [
        {
            "name": "saturation_recorded_with_frame_and_keypoint",
            "passed": bool(final_events),
            "events": final_events,
        },
        {
            "name": "output_is_clamped_to_float16_limit",
            "passed": bool(clipped_values),
            "clipped_values": clipped_values,
        },
    ]


def _write_samples(
    dataset: Dataset, sample_root: Path
) -> dict[str, Any]:
    sample_root.mkdir(parents=True, exist_ok=True)
    np.save(
        sample_root / "embedding_table.npy",
        np.asarray(dataset.table),
        allow_pickle=False,
    )
    sample_a = _sample_check(
        dataset,
        sample_root,
        "all_same_keypoint",
        [
            {
                "frame_id": 0,
                "entries": _entries([4] * 5, [0.5, 1.0, 1.25]),
            },
            {
                "frame_id": 1,
                "entries": _entries([4] * 7, [0.75, 1.5]),
            },
            {
                "frame_id": 2,
                "entries": _entries([4] * 3),
            },
        ],
        capacity=4,
        checker=_check_all_same,
        boundary_note=(
            "Extreme case: every block has one keypoint only. It validates "
            "block-local folding and cross-block count preservation, but gives "
            "the binary tree no opportunity to interleave distinct keys."
        ),
    )
    sample_b = _sample_check(
        dataset,
        sample_root,
        "all_unique_keypoints",
        [
            {"frame_id": 0, "entries": _entries(list(range(0, 5)))},
            {"frame_id": 1, "entries": _entries(list(range(5, 10)))},
            {"frame_id": 2, "entries": _entries(list(range(10, 15)))},
        ],
        capacity=4,
        checker=_check_all_unique,
        boundary_note=(
            "No duplicate keypoint exists, so Scatter-Add degenerates to "
            "identity and the cross-block merge should remain single-leaf."
        ),
    )
    sample_c = _sample_check(
        dataset,
        sample_root,
        "same_key_across_blocks",
        [
            {"frame_id": 0, "entries": _entries([9] * 10)},
            {
                "frame_id": 1,
                "entries": _entries([9, 8, 9, 7, 9, 6, 9], [0.5, 1.0, 1.5]),
            },
        ],
        capacity=3,
        checker=_check_cross_block,
        boundary_note=(
            "The same keypoint is deliberately cut across multiple blocks. "
            "This validates deferred cross-block merging and the fixed binary "
            "reduction tree under the most unbalanced repetition layout."
        ),
    )
    max_table_row = float(np.max(np.abs(dataset.table[0].astype(np.float64))))
    saturation_weight = 70000.0 / max(max_table_row, 1.0)
    sample_d = _sample_check(
        dataset,
        sample_root,
        "saturation_probe",
        [
            {
                "frame_id": 0,
                "entries": _entries([0, 0], [saturation_weight, saturation_weight]),
            }
        ],
        capacity=1,
        checker=_check_saturation,
        boundary_note=(
            "Diagnostic only: a large finite weight forces the final float16 "
            "cast above 65504 so the frame/keypoint/dimension saturation ledger "
            "can be inspected. This is not one of the three merge-distribution "
            "samples."
        ),
    )
    return {
        "status": "PASS"
        if all(
            result["status"] == "PASS"
            for result in (sample_a, sample_b, sample_c, sample_d)
        )
        else "FAIL",
        "merge_samples": [sample_a, sample_b, sample_c],
        "diagnostic_samples": [sample_d],
        "samples": [sample_a, sample_b, sample_c, sample_d],
    }


def _reproducibility(
    run_ledgers: list[dict[str, Any]], run_root: Path
) -> dict[str, Any]:
    if not run_ledgers:
        return {"status": "FAIL", "reason": "no runs"}
    baseline = run_ledgers[0]
    baseline_dir = run_root / baseline["directory"]
    comparisons: list[dict[str, Any]] = []
    all_equal = True
    for filename in CANONICAL_FILES:
        baseline_json = json_read(baseline_dir / filename)
        artifact_checks: list[dict[str, Any]] = []
        for run in run_ledgers[1:]:
            run_dir = run_root / run["directory"]
            candidate = json_read(run_dir / filename)
            differences = _json_diff(baseline_json, candidate)
            equal = not differences
            all_equal = all_equal and equal
            artifact_checks.append(
                {
                    "chunk_capacity": run["chunk_capacity"],
                    "equal": equal,
                    "field_mismatch_count": len(differences),
                    "field_mismatch_paths": differences,
                    "sha256": sha256_file(run_dir / filename),
                }
            )
        comparisons.append(
            {
                "artifact": filename,
                "baseline_capacity": baseline["chunk_capacity"],
                "baseline_sha256": sha256_file(baseline_dir / filename),
                "runs": artifact_checks,
            }
        )
    block_counts = [
        json_read(run_root / run["directory"] / "blocks.json")["blocks"]
        for run in run_ledgers
    ]
    physical_layouts = [
        {
            "chunk_capacity": run["chunk_capacity"],
            "block_count": len(blocks),
            "block_entry_counts": [
                block["entry_count"] for block in blocks
            ],
            "layout_fingerprint": canonical_json_sha256(
                [
                    {
                        "frame_range": block["frame_range"],
                        "entry_count": block["entry_count"],
                    }
                    for block in blocks
                ]
            ),
        }
        for run, blocks in zip(run_ledgers, block_counts, strict=True)
    ]
    changed = len(
        {layout["layout_fingerprint"] for layout in physical_layouts}
    ) > 1
    return {
        "status": "PASS" if all_equal and changed else "FAIL",
        "conclusion": (
            "Canonical frame vectors, merge-order records, and error partition "
            "fields are byte-stable across changed chunk capacities; physical "
            "block layouts differ as expected."
            if all_equal and changed
            else "Canonical artifacts were not fully stable across capacities."
        ),
        "canonical_artifacts": list(CANONICAL_FILES),
        "physical_layout_changed": changed,
        "physical_layouts": physical_layouts,
        "comparisons": comparisons,
        "rule": (
            "Compare only block-invariant canonical artifacts field by field. "
            "Blocks, Gather accounts, block error partitions, and provenance "
            "are intentionally capacity-dependent audit ledgers."
        ),
    }


def _run_ledger(
    input_manifest: Path,
    dataset: Dataset,
    run_ledgers: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "input_manifest": str(input_manifest),
        "input_manifest_sha256": sha256_file(input_manifest),
        "embedding_table": str(dataset.table_path),
        "embedding_table_sha256": sha256_file(dataset.table_path),
        "seed": int(dataset.manifest.get("seed", 0)),
        "runs": run_ledgers,
        "lookup_rule": (
            "Each run persists provenance.json keyed by frame_id:index. "
            "Use `python -m archery_operator lookup` to query all runs."
        ),
    }


def _summary_markdown(
    input_manifest: Path,
    run_ledgers: list[dict[str, Any]],
    samples: dict[str, Any],
    reproducibility: dict[str, Any],
    reference_comparisons: list[dict[str, Any]],
) -> str:
    reference_status = (
        "PASS"
        if all(item["status"] == "PASS" for item in reference_comparisons)
        else "FAIL"
    )
    lines = [
        "# 射箭撒放姿态算子验收报告",
        "",
        f"- 输入清单：`{input_manifest}`",
        f"- 分块容量运行：{', '.join(str(run['chunk_capacity']) for run in run_ledgers)}",
        f"- 独立逐条参考核对：**{reference_status}**",
        f"- 三类极端重复样本：**{samples['status']}**",
        f"- 换分块大小逐字段复现：**{reproducibility['status']}**",
        "",
        "## 样本判定",
        "",
    ]
    for sample in samples["samples"]:
        lines.append(
            f"- `{sample['name']}`：**{sample['status']}**，"
            f"{len(sample['checks'])} 项检查。"
        )
    lines.extend(
        [
            "",
            "## 复现结论",
            "",
            reproducibility["conclusion"],
            "",
            "## 账目位置",
            "",
            "- 帧级聚合：`runs/chunk_*/frame_aggregates.json`",
            "- 合并次序：`runs/chunk_*/merge_order.json`",
            "- 误差分区与饱和记录：`runs/chunk_*/error_partition.json`",
            "- 物理分块与访存账目：`runs/chunk_*/blocks.json`、`gather_ledger.json`",
            "- 关键点来源与误差量级：`runs/chunk_*/provenance.json`",
            "",
        ]
    )
    return "\n".join(lines)


def verify(
    manifest_path: str | Path,
    output_dir: str | Path,
    capacities: list[int],
) -> dict[str, Any]:
    manifest = Path(manifest_path).resolve()
    result_root = Path(output_dir)
    run_root = result_root / "runs"
    verification_root = result_root / "verification"
    run_root.mkdir(parents=True, exist_ok=True)
    verification_root.mkdir(parents=True, exist_ok=True)
    dataset = load_dataset(manifest)

    run_ledgers: list[dict[str, Any]] = []
    reference_comparisons: list[dict[str, Any]] = []
    for capacity in sorted(set(int(value) for value in capacities)):
        if capacity <= 0:
            raise ValueError("chunk capacities must be positive")
        run_dir = run_root / f"chunk_{capacity:04d}"
        analysis, _reference, comparison = run_one(
            manifest, capacity, run_dir, write_outputs=True
        )
        reference_comparisons.append(comparison)
        meta = json_read(run_dir / "run_meta.json")
        run_ledgers.append(
            {
                "chunk_capacity": capacity,
                "directory": str(run_dir.relative_to(result_root)),
                "block_count": len(analysis.processed_blocks),
                "frame_count": len(analysis.frame_aggregates["frames"]),
                "canonical_sha256": meta["canonical_sha256"],
                "reference_status": comparison["status"],
                "reference_max_abs_error": comparison["max_abs_error"],
            }
        )

    samples = _write_samples(dataset, verification_root / "samples")
    reproducibility = _reproducibility(run_ledgers, result_root)
    ledger = _run_ledger(manifest, dataset, run_ledgers)
    json_write(verification_root / "samples.json", samples)
    json_write(
        verification_root / "reproducibility.json", reproducibility
    )
    json_write(result_root / "run_ledger.json", ledger)

    reference_status = (
        "PASS"
        if all(item["status"] == "PASS" for item in reference_comparisons)
        else "FAIL"
    )
    acceptance = {
        "schema_version": 1,
        "status": (
            "PASS"
            if reference_status == "PASS"
            and samples["status"] == "PASS"
            and reproducibility["status"] == "PASS"
            else "FAIL"
        ),
        "reference_check": {
            "status": reference_status,
            "runs": [
                {
                    "chunk_capacity": run["chunk_capacity"],
                    "status": comparison["status"],
                    "max_abs_error": comparison["max_abs_error"],
                    "max_error_location": comparison["max_error_location"],
                    "frame_mismatches": comparison["frame_mismatches"],
                    "key_mismatches": comparison["key_mismatches"],
                }
                for run, comparison in zip(
                    run_ledgers, reference_comparisons, strict=True
                )
            ],
        },
        "constructed_samples": {
            "status": samples["status"],
            "sample_statuses": {
                sample["name"]: sample["status"]
                for sample in samples["samples"]
            },
        },
        "reproducibility": {
            "status": reproducibility["status"],
            "conclusion": reproducibility["conclusion"],
        },
        "criteria": [
            "逐条参考实现对帧级向量和重复索引合并逐元素相等",
            "三类构造索引的块内合并、跨块树合并和计数全部通过",
            "改变分块大小后三个规范化账目逐字段一致",
        ],
    }
    json_write(verification_root / "acceptance.json", acceptance)
    summary = _summary_markdown(
        manifest,
        run_ledgers,
        samples,
        reproducibility,
        reference_comparisons,
    )
    (result_root / "SUMMARY.md").write_text(summary, encoding="utf-8")
    return {
        "status": acceptance["status"],
        "acceptance": acceptance,
        "run_ledger": ledger,
        "samples": samples,
        "reproducibility": reproducibility,
        "summary_path": result_root / "SUMMARY.md",
    }


def all_in_one(
    output_dir: str | Path,
    *,
    capacities: list[int],
    seed: int,
    frame_count: int,
    rows: int,
    dim: int,
) -> dict[str, Any]:
    from .generate import generate_dataset

    output_root = Path(output_dir)
    input_dir = output_root / "input"
    generated = generate_dataset(
        input_dir,
        seed=seed,
        frame_count=frame_count,
        rows=rows,
        dim=dim,
    )
    return verify(
        generated["manifest_path"],
        output_root,
        capacities,
    )


def lookup(
    result_dir: str | Path, frame_id: int, index: int
) -> dict[str, Any]:
    result_root = Path(result_dir)
    ledger_path = result_root / "run_ledger.json"
    if not ledger_path.exists():
        raise FileNotFoundError(f"run ledger not found: {ledger_path}")
    ledger = json_read(ledger_path)
    key = f"{frame_id}:{index}"
    matches: list[dict[str, Any]] = []
    for run in ledger["runs"]:
        provenance_path = result_root / run["directory"] / "provenance.json"
        provenance = json_read(provenance_path)
        record = provenance.get("keys", {}).get(key)
        if record is None:
            continue
        matches.append(
            {
                "chunk_capacity": run["chunk_capacity"],
                "run_directory": run["directory"],
                "provenance_path": str(provenance_path.relative_to(result_root)),
                "record": record,
            }
        )
    return {
        "query": {"frame_id": frame_id, "index": index},
        "input_manifest": ledger.get("input_manifest"),
        "matches": matches,
    }
