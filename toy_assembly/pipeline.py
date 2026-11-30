from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
from pathlib import Path
from typing import Any

import numpy as np

from .extraction import (
    build_part_inputs,
    manifest_parts,
    process_view,
    validate_manifest,
)
from .generator import generate_dataset
from .quality import build_quality_report, persist_report
from .utils import load_gray, load_json, load_rgb, load_rgba, write_json


STATE_SCHEMA = "toy-assembly-state-v1"


def _sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _safe_list(value: Any) -> list[Any] | None:
    if isinstance(value, (list, tuple)):
        return list(value)
    return None


def _sha256_file(path: Path) -> str:
    if not path.exists():
        return ""
    return _sha256_bytes(path.read_bytes())


def _descriptor(part: dict[str, Any], placement: dict[str, Any], order_index: int, dataset_dir: Path) -> dict[str, Any]:
    truth_hashes = {
        key: _sha256_file(dataset_dir / relative)
        for key, relative in sorted(placement.get("truth", {}).items())
    }
    return {
        "bbox": _safe_list(placement.get("bbox")),
        "color_hint": _safe_list(part.get("color_hint")),
        "material": part.get("material"),
        "opacity": part.get("opacity"),
        "step": part.get("step"),
        "order_index": order_index,
        "truth_hashes": truth_hashes,
    }


def _descriptor_fields(old: dict[str, Any] | None, new: dict[str, Any]) -> list[str]:
    if old is None:
        return ["new_part"]
    fields: list[str] = []
    if old.get("bbox") != new.get("bbox"):
        fields.append("bbox")
    if old.get("color_hint") != new.get("color_hint"):
        fields.append("color_hint")
    if old.get("material") != new.get("material") or old.get("opacity") != new.get("opacity"):
        fields.append("material")
    if old.get("step") != new.get("step"):
        fields.append("step_number")
    if old.get("order_index") != new.get("order_index"):
        fields.append("step_order")
    if old.get("truth_hashes") != new.get("truth_hashes"):
        fields.append("truth_files")
    return fields


def _bbox_overlap(first: list[Any], second: list[Any]) -> bool:
    if not isinstance(first, list) or not isinstance(second, list) or len(first) != 4 or len(second) != 4:
        return False
    return not (
        first[2] < second[0]
        or second[2] < first[0]
        or first[3] < second[1]
        or second[3] < first[1]
    )


def _collect_state(
    manifest: dict[str, Any],
    dataset_dir: Path,
    results_dir: Path,
    report: dict[str, Any],
) -> dict[str, Any]:
    parts = manifest_parts(manifest)
    order_entries, _ = _effective_order(manifest)
    views: dict[str, Any] = {}
    for view in manifest.get("views", []):
        view_id = str(view["id"])
        view_parts: dict[str, Any] = {}
        for part_id, part in parts.items():
            placement = view.get("parts", {}).get(part_id)
            if not isinstance(placement, dict):
                continue
            layer_dir = results_dir / "views" / view_id / "parts" / part_id
            view_parts[part_id] = {
                "descriptor": _descriptor(part, placement, order_entries.get(part_id, 0), dataset_dir),
                "outputs": {
                    name: _sha256_file(layer_dir / name)
                    for name in ("mask.png", "layer.png", "metrics.json")
                },
            }
        views[view_id] = {
            "sample_sha256": _sha256_file(dataset_dir / view["image"]),
            "background_sha256": _sha256_file(dataset_dir / view["background"]),
            "parts": view_parts,
        }
    return {
        "schema": STATE_SCHEMA,
        "seed": manifest.get("seed"),
        "canvas": manifest.get("canvas"),
        "views": views,
        "quality_digest": report.get("quality_digest"),
    }


def _effective_order(manifest: dict[str, Any]) -> tuple[dict[str, int], dict[str, int]]:
    parts = manifest_parts(manifest)
    order: dict[str, int] = {}
    step_by_part: dict[str, int] = {}
    for index, entry in enumerate(manifest.get("steps", [])):
        part_id = entry.get("part_id")
        if part_id in parts:
            order[part_id] = index
            step = entry.get("step")
            step_by_part[part_id] = step if isinstance(step, int) else index + 1
    for part_id in parts:
        if part_id not in order:
            order[part_id] = len(order)
            step_by_part[part_id] = int(parts[part_id].get("step", len(order)))
    return order, step_by_part


def _impact_analysis(
    manifest: dict[str, Any],
    dataset_dir: Path,
    results_dir: Path,
    previous_state: dict[str, Any] | None,
    validation_errors: list[dict[str, Any]],
) -> tuple[dict[str, set[str]], dict[str, Any]]:
    parts = manifest_parts(manifest)
    order_entries, _ = _effective_order(manifest)
    recompute: dict[str, set[str]] = {str(view["id"]): set() for view in manifest.get("views", [])}
    changed_inputs: list[dict[str, Any]] = []
    reused: list[dict[str, str]] = []
    if previous_state is None:
        for view in manifest.get("views", []):
            view_id = str(view["id"])
            recompute[view_id] = set(parts)
        recomputed = [
            {"view_id": view_id, "part_id": part_id}
            for view_id in sorted(recompute)
            for part_id in sorted(recompute[view_id])
        ]
        return recompute, {
            "mode": "full_rebuild",
            "reason": "no_previous_state",
            "changed_inputs": [],
            "recomputed_parts": recomputed,
            "reused_parts": [],
            "affected_neighbor_pairs": [],
        }

    previous_views = previous_state.get("views", {})
    global_changed = (
        previous_state.get("seed") != manifest.get("seed")
        or previous_state.get("canvas") != manifest.get("canvas")
        or previous_state.get("schema") != STATE_SCHEMA
    )
    for view in manifest.get("views", []):
        view_id = str(view["id"])
        old_view = previous_views.get(view_id, {})
        sample_changed = old_view.get("sample_sha256") != _sha256_file(dataset_dir / view["image"])
        background_changed = old_view.get("background_sha256") != _sha256_file(dataset_dir / view["background"])
        view_all = global_changed or sample_changed or background_changed
        old_parts = old_view.get("parts", {})
        current_descriptors: dict[str, dict[str, Any]] = {}
        for part_id, part in parts.items():
            placement = view.get("parts", {}).get(part_id)
            if not isinstance(placement, dict):
                continue
            descriptor = _descriptor(part, placement, order_entries.get(part_id, 0), dataset_dir)
            current_descriptors[part_id] = descriptor
            old_entry = old_parts.get(part_id)
            old_descriptor = old_entry.get("descriptor") if old_entry else None
            fields = _descriptor_fields(old_descriptor, descriptor)
            outputs_missing = not all(
                (results_dir / "views" / view_id / "parts" / part_id / name).exists()
                for name in ("mask.png", "layer.png")
            )
            if view_all or fields or outputs_missing:
                recompute[view_id].add(part_id)
                if fields or old_descriptor is None or sample_changed or background_changed or global_changed:
                    changed_inputs.append(
                        {
                            "view_id": view_id,
                            "part_id": part_id,
                            "fields": sorted(
                                set(
                                    fields
                                    + (["sample"] if sample_changed else [])
                                    + (["background"] if background_changed else [])
                                    + (["global_state"] if global_changed else [])
                                )
                            ),
                        }
                    )
            else:
                reused.append({"view_id": view_id, "part_id": part_id})

        # A z-order change only affects parts whose relative depth changed and
        # whose coarse regions overlap.  Non-overlapping reorderings remain cached.
        for first_id, first_descriptor in current_descriptors.items():
            old_first = old_parts.get(first_id, {}).get("descriptor")
            if not old_first:
                continue
            for second_id, second_descriptor in current_descriptors.items():
                if first_id >= second_id:
                    continue
                old_second = old_parts.get(second_id, {}).get("descriptor")
                if not old_second:
                    continue
                old_relative = old_first.get("order_index", 0) < old_second.get("order_index", 0)
                new_relative = first_descriptor["order_index"] < second_descriptor["order_index"]
                if old_relative != new_relative and _bbox_overlap(
                    first_descriptor["bbox"], second_descriptor["bbox"]
                ):
                    recompute[view_id].update({first_id, second_id})
                    changed_inputs.append(
                        {
                            "view_id": view_id,
                            "part_id": first_id,
                            "fields": ["step_order_dependency"],
                            "related_part_id": second_id,
                        }
                    )

    # A part rejected for a business error cannot retain stale layer files.
    invalid_ids = {
        error.get("part_id")
        for error in validation_errors
        if error.get("part_id")
        and error["code"] in {"E_MISSING_COLOR_HINT", "E_MISSING_TRUTH", "E_INVALID_MANIFEST"}
    }
    for view_id in recompute:
        recompute[view_id] -= {part_id for part_id in invalid_ids if part_id is not None}

    recomputed_set = {
        (view_id, part_id)
        for view_id, part_ids in recompute.items()
        for part_id in part_ids
    }
    reused = [
        entry for entry in reused if (entry["view_id"], entry["part_id"]) not in recomputed_set
    ]
    report = {
        "mode": "incremental" if any(recompute.values()) else "cached",
        "reason": "input_fingerprint_comparison",
        "changed_inputs": changed_inputs,
        "recomputed_parts": [
            {"view_id": view_id, "part_id": part_id}
            for view_id in sorted(recompute)
            for part_id in sorted(recompute[view_id])
        ],
        "reused_parts": reused,
        "affected_neighbor_pairs": [
            entry for entry in changed_inputs if "related_part_id" in entry
        ],
    }
    return recompute, report


def _dedupe_errors(errors: list[dict[str, Any]]) -> list[dict[str, Any]]:
    unique: dict[tuple[Any, ...], dict[str, Any]] = {}
    for error in errors:
        key = (
            error.get("code"),
            error.get("view_id"),
            error.get("part_id"),
            json.dumps(error.get("details", {}), sort_keys=True, ensure_ascii=False),
        )
        unique[key] = error
    return list(unique.values())


def process_dataset(
    dataset_dir: str | Path,
    results_dir: str | Path,
    *,
    only_parts: set[str] | None = None,
    previous_layers: str | Path | None = None,
) -> dict[str, Any]:
    dataset_dir = Path(dataset_dir)
    results_dir = Path(results_dir)
    results_dir.mkdir(parents=True, exist_ok=True)
    manifest = load_json(dataset_dir / "dataset.json")
    validation_errors = _dedupe_errors(validate_manifest(manifest, dataset_dir))

    state_path = results_dir / "state.json"
    previous_state = None
    if only_parts is None and state_path.exists():
        try:
            previous_state = load_json(state_path)
        except (json.JSONDecodeError, OSError):
            previous_state = None

    if only_parts is not None:
        recompute = {
            str(view["id"]): set(only_parts) for view in manifest.get("views", [])
        }
        impact = {
            "mode": "forced_partial",
            "reason": "replacement_or_explicit_partial",
            "changed_inputs": [],
            "recomputed_parts": [
                {"view_id": view_id, "part_id": part_id}
                for view_id in sorted(recompute)
                for part_id in sorted(recompute[view_id])
            ],
            "reused_parts": [],
            "affected_neighbor_pairs": [],
        }
        previous_layers_path = Path(previous_layers) if previous_layers is not None else results_dir
    else:
        recompute, impact = _impact_analysis(
            manifest, dataset_dir, results_dir, previous_state, validation_errors
        )
        previous_layers_path = results_dir if previous_state is not None else None

    view_results: list[dict[str, Any]] = []
    part_contexts: dict[str, dict[str, Any]] = {}
    view_errors: list[dict[str, Any]] = []
    parts = manifest_parts(manifest)
    for view in manifest.get("views", []):
        view_id = str(view["id"])
        valid_parts, current_errors = build_part_inputs(manifest, dataset_dir, view)
        view_errors.extend(current_errors)
        valid_ids = {part.part_id for part in valid_parts}
        recompute_ids = recompute.get(view_id, set()) & valid_ids
        if recompute_ids == valid_ids and valid_ids:
            only_for_view: set[str] | None = None
        else:
            only_for_view = recompute_ids
        view_result, errors, context = process_view(
            manifest,
            dataset_dir,
            results_dir,
            view,
            only_parts=only_for_view,
            previous_layers=previous_layers_path if only_for_view is not None else None,
        )
        view_errors.extend(errors)
        view_results.append(view_result)
        part_contexts[view_id] = context

        if only_parts is None:
            impacted = [
                part_id
                for part_id in valid_ids
                if part_id not in recompute_ids
            ]
            existing_reused = {
                (entry["view_id"], entry["part_id"]) for entry in impact["reused_parts"]
            }
            for part_id in impacted:
                if (view_id, part_id) not in existing_reused:
                    impact["reused_parts"].append({"view_id": view_id, "part_id": part_id})
        else:
            for part_id in sorted(valid_ids - recompute_ids):
                impact["reused_parts"].append({"view_id": view_id, "part_id": part_id})

    business_errors = _dedupe_errors(validation_errors + view_errors)
    if only_parts is None:
        skipped = sorted(
            {
                f"{error.get('view_id')}:{error.get('part_id')}"
                for error in business_errors
                if error.get("part_id")
                and error["code"] in {"E_MISSING_COLOR_HINT", "E_MISSING_TRUTH"}
            }
        )
        impact["skipped_or_stale_parts"] = skipped
        impact["skipped_or_stale_parts"] = [
            value for value in impact["skipped_or_stale_parts"] if value.split(":", 1)[1] in parts
        ]

    report = build_quality_report(
        manifest,
        dataset_dir,
        results_dir,
        view_results,
        part_contexts,
        business_errors,
        impact,
    )
    persist_report(report, results_dir)
    state = _collect_state(manifest, dataset_dir, results_dir, report)
    write_json(state_path, state)
    write_json(results_dir / "run_manifest.json", manifest)
    return report


def run_pipeline(seed: int, output_dir: str | Path) -> dict[str, Any]:
    output = Path(output_dir)
    dataset_dir = output / "generated"
    results_dir = output / "results"
    generate_dataset(dataset_dir, seed=seed)
    return process_dataset(dataset_dir, results_dir)


def reproduce(
    dataset_dir: str | Path,
    results_dir: str | Path,
    *,
    work_dir: str | Path | None = None,
) -> dict[str, Any]:
    dataset_dir = Path(dataset_dir)
    results_dir = Path(results_dir)
    manifest = load_json(dataset_dir / "dataset.json")
    existing_report_path = results_dir / "quality_report.json"
    if not existing_report_path.exists():
        raise FileNotFoundError(f"缺少既有质量报告: {existing_report_path}")
    existing_report = load_json(existing_report_path)

    with tempfile.TemporaryDirectory(prefix="toy_assembly_repro_", dir=str(work_dir) if work_dir else None) as temp:
        temp_path = Path(temp)
        repeat_results = temp_path / "repeat_results"
        repeat_report = process_dataset(dataset_dir, repeat_results)

        generated_dir = temp_path / "generated"
        overrides = manifest.get("generation", {}).get("color_overrides", {})
        generate_dataset(generated_dir, seed=int(manifest["seed"]), color_overrides=overrides)
        regenerated_results = temp_path / "regenerated_results"
        regenerated_report = process_dataset(generated_dir, regenerated_results)

    repeat_match = repeat_report["quality_digest"] == existing_report["quality_digest"]
    seed_match = (
        regenerated_report["quality_digest"] == existing_report["quality_digest"]
        and regenerated_report["dataset"]["digest"] == existing_report["dataset"]["digest"]
    )
    validation = {
        "schema": "toy-assembly-reproducibility-v1",
        "seed": manifest.get("seed"),
        "existing_quality_digest": existing_report["quality_digest"],
        "repeat_quality_digest": repeat_report["quality_digest"],
        "regenerated_quality_digest": regenerated_report["quality_digest"],
        "existing_dataset_digest": existing_report["dataset"]["digest"],
        "regenerated_dataset_digest": regenerated_report["dataset"]["digest"],
        "same_dataset_repeat_matches": bool(repeat_match),
        "fixed_seed_regeneration_matches": bool(seed_match),
        "passed": bool(repeat_match and seed_match),
    }
    write_json(results_dir / "reproducibility.json", validation)
    return validation


def _read_rgba(path: Path) -> np.ndarray:
    return load_rgba(path)


def _compare_part_trees(
    first: Path,
    second: Path,
    *,
    skip_target: str | None = None,
    only_target: str | None = None,
    include_masks: bool = False,
) -> dict[str, Any]:
    mismatches: list[dict[str, Any]] = []
    mask_mismatches: list[dict[str, Any]] = []
    compared = 0
    first_views = first / "views"
    second_views = second / "views"
    for view_dir in sorted(path for path in first_views.iterdir() if path.is_dir()):
        view_id = view_dir.name
        second_parts = second_views / view_id / "parts"
        for part_dir in sorted(path for path in (view_dir / "parts").iterdir() if path.is_dir()):
            part_id = part_dir.name
            if skip_target is not None and part_id == skip_target:
                continue
            if only_target is not None and part_id != only_target:
                continue
            compared += 1
            other = second_parts / part_id
            filenames = ("layer.png", "mask.png") if include_masks else ("layer.png",)
            for filename in filenames:
                first_path = part_dir / filename
                second_path = other / filename
                if not first_path.exists() or not second_path.exists():
                    mismatches.append(
                        {
                            "view_id": view_id,
                            "part_id": part_id,
                            "file": filename,
                            "reason": "missing_file",
                        }
                    )
                    continue
                if filename == "layer.png":
                    same = np.array_equal(_read_rgba(first_path), _read_rgba(second_path))
                else:
                    same = np.array_equal(load_gray(first_path), load_gray(second_path))
                if not same:
                    entry = {
                        "view_id": view_id,
                        "part_id": part_id,
                        "file": filename,
                        "reason": "pixel_difference",
                    }
                    if filename == "mask.png":
                        mask_mismatches.append(entry)
                    else:
                        mismatches.append(entry)
    return {
        "compared_parts": compared,
        "mismatches": mismatches,
        "mask_mismatches": mask_mismatches,
        "pixel_equal": not mismatches,
    }


def replace_step(
    dataset_dir: str | Path,
    base_results: str | Path,
    step: int,
    color: list[int],
    output_dir: str | Path | None = None,
) -> dict[str, Any]:
    dataset_dir = Path(dataset_dir)
    base_results = Path(base_results)
    manifest = load_json(dataset_dir / "dataset.json")
    matched = [entry for entry in manifest.get("steps", []) if entry.get("step") == step]
    if not matched:
        raise ValueError(f"找不到步骤 {step}")
    target_id = matched[0]["part_id"]
    if not base_results.exists():
        raise FileNotFoundError(f"基础结果目录不存在: {base_results}")

    output = Path(output_dir) if output_dir else base_results.parent / f"replacement_step_{step:02d}"
    if output.exists():
        shutil.rmtree(output)
    output.mkdir(parents=True, exist_ok=True)
    replacement_dataset = output / "dataset"
    full_results = output / "full_results"
    incremental_results = output / "incremental_results"

    overrides = dict(manifest.get("generation", {}).get("color_overrides", {}))
    overrides[target_id] = [int(value) for value in color]
    generate_dataset(replacement_dataset, seed=int(manifest["seed"]), color_overrides=overrides)
    full_report = process_dataset(replacement_dataset, full_results)

    base_views = base_results / "views"
    if not base_views.exists():
        raise FileNotFoundError(f"基础结果缺少 views 目录: {base_views}")
    shutil.copytree(base_views, incremental_results / "views", dirs_exist_ok=True)
    incremental_report = process_dataset(
        replacement_dataset,
        incremental_results,
        only_parts={target_id},
        previous_layers=base_results,
    )

    others_vs_base = _compare_part_trees(
        incremental_results, base_results, skip_target=target_id
    )
    others_vs_full = _compare_part_trees(
        incremental_results, full_results, skip_target=target_id
    )
    target_vs_full = _compare_part_trees(
        incremental_results, full_results, only_target=target_id
    )
    target_changed = _compare_part_trees(base_results, incremental_results, only_target=target_id)
    composite_checks: list[dict[str, Any]] = []
    for view in full_report.get("views", []):
        view_id = view["view_id"]
        inc = incremental_results / "views" / view_id / "composite.png"
        full = full_results / "views" / view_id / "composite.png"
        same = inc.exists() and full.exists() and np.array_equal(load_rgb(inc), load_rgb(full))
        composite_checks.append({"view_id": view_id, "composite_pixel_equal": bool(same)})

    passed = (
        others_vs_base["pixel_equal"]
        and others_vs_full["pixel_equal"]
        and target_vs_full["pixel_equal"]
        and all(check["composite_pixel_equal"] for check in composite_checks)
    )
    recomputed_parts = incremental_report["impact"]["recomputed_parts"]
    incremental_only_target = bool(recomputed_parts) and all(
        entry["part_id"] == target_id for entry in recomputed_parts
    )
    validation = {
        "schema": "toy-assembly-replacement-validation-v1",
        "step": step,
        "part_id": target_id,
        "replacement_color_rgb": [int(value) for value in color],
        "recomputed_parts": recomputed_parts,
        "incremental_only_target": incremental_only_target,
        "other_parts_unchanged_vs_base": others_vs_base,
        "other_parts_unchanged_vs_full_rerun": others_vs_full,
        "target_matches_full_rerun": target_vs_full,
        "target_actually_changed_vs_base": not target_changed["pixel_equal"],
        "composite_checks": composite_checks,
        "incremental_quality_digest": incremental_report["quality_digest"],
        "full_rerun_quality_digest": full_report["quality_digest"],
        "passed": bool(passed),
    }
    write_json(output / "replacement_validation.json", validation)
    write_json(incremental_results / "replacement_validation.json", validation)
    return validation

