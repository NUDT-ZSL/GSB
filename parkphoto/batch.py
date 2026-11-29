"""Batch orchestration, incremental state and full-run consistency checks."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable

import numpy as np

from .constants import (
    PARAMETER_DEPENDENCIES,
    SCHEMA_RUN,
    SCHEMA_STATE,
)
from .imageio import (
    copy_file,
    ensure_dir,
    read_json,
    read_rgb,
    sha256_array,
    sha256_file,
    stable_json_hash,
    truth_fingerprint,
    write_json,
)
from .processing import ProcessingParameters, process_image
from .reports import build_inspection_report


def resolve_dataset_dir(path: str | Path) -> Path:
    candidate = Path(path)
    if (candidate / "manifest.json").exists():
        return candidate
    if (candidate / "data" / "manifest.json").exists():
        return candidate / "data"
    raise FileNotFoundError(
        f"no manifest.json found in {candidate} or {candidate / 'data'}"
    )


def load_manifest(path: str | Path) -> tuple[Path, dict[str, Any]]:
    root = resolve_dataset_dir(path)
    return root, read_json(root / "manifest.json")


def normalise_overrides(
    overrides: dict[str, Any] | None,
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    if not overrides:
        return {}, {}
    global_values: dict[str, Any] = {}
    by_group: dict[str, dict[str, Any]] = {}
    for key, value in overrides.items():
        key = str(key)
        if isinstance(value, dict):
            by_group[key] = {str(name): item for name, item in value.items()}
            continue
        if ":" in key:
            group, parameter = key.split(":", 1)
            by_group.setdefault(group, {})[parameter] = value
        elif "@" in key:
            # image-specific overrides are accepted as dynamic group-level maps
            image_id, parameter = key.split("@", 1)
            by_group.setdefault(image_id, {})[parameter] = value
        else:
            global_values[key] = value
    return global_values, by_group


def _merge_intervals(indices: Iterable[int]) -> list[list[int]]:
    ordered = sorted(int(index) for index in indices)
    if not ordered:
        return []
    intervals = [[ordered[0], ordered[0]]]
    for index in ordered[1:]:
        if index == intervals[-1][1] + 1:
            intervals[-1][1] = index
        else:
            intervals.append([index, index])
    return intervals


def _effective_parameters_for_groups(
    manifest: dict[str, Any],
    state: dict[str, Any],
    selected_groups: list[str],
    global_overrides: dict[str, Any],
    group_overrides: dict[str, dict[str, Any]],
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    previous_group = state.get("group_effective_parameters", {})
    group_parameters: dict[str, dict[str, Any]] = {}
    parameters_by_image: dict[str, dict[str, Any]] = {}
    group_names = sorted(manifest["groups"])
    for group in group_names:
        base = previous_group.get(group, ProcessingParameters.defaults().as_dict())
        if group in selected_groups:
            override = dict(base)
            override.update(global_overrides)
            override.update(group_overrides.get(group, {}))
            params = ProcessingParameters.from_mapping(override)
        else:
            params = ProcessingParameters.from_mapping(base)
        group_parameters[group] = params.as_dict()
    for image in manifest["images"]:
        image_id = image["id"]
        image_overrides = group_overrides.get(image_id)
        if image_overrides:
            params = ProcessingParameters.from_mapping(
                image_overrides,
                base=group_parameters[image["group"]],
            )
        else:
            params = ProcessingParameters.from_mapping(
                group_parameters[image["group"]]
            )
        parameters_by_image[image_id] = params.as_dict()
    return group_parameters, parameters_by_image


def _affected_stages(
    parameters_by_image: dict[str, dict[str, Any]],
    previous_parameters: dict[str, dict[str, Any]],
    image_ids: Iterable[str],
) -> list[str]:
    stages: set[str] = set()
    for image_id in image_ids:
        current = parameters_by_image[image_id]
        previous = previous_parameters.get(image_id)
        if previous is None:
            stages.update({"transmission", "alpha", "completion", "composite"})
            continue
        for key, value in current.items():
            if previous.get(key) != value:
                stages.update(PARAMETER_DEPENDENCIES.get(key, ()))
    return sorted(stages)


def _available_images(output_dir: Path) -> list[str]:
    return sorted(
        path.stem
        for path in (output_dir / "composite").glob("*.png")
        if path.is_file()
    )


def _copy_incremental_composites(
    output_dir: Path,
    incremental_dir: Path,
    image_ids: Iterable[str],
) -> None:
    for image_id in image_ids:
        source = output_dir / "composite" / f"{image_id}.png"
        target = incremental_dir / "images" / f"{image_id}.png"
        copy_file(source, target)


def _compare_runs(
    reference_dir: str | Path,
    incremental_dir: str | Path,
    image_ids: Iterable[str],
) -> dict[str, Any]:
    reference = Path(reference_dir)
    incremental = Path(incremental_dir)
    checked = []
    all_equal = True
    byte_exact = True
    for image_id in image_ids:
        reference_path = reference / "composite" / f"{image_id}.png"
        incremental_path = incremental / "images" / f"{image_id}.png"
        if not reference_path.exists() or not incremental_path.exists():
            all_equal = False
            byte_exact = False
            checked.append(
                {
                    "image_id": image_id,
                    "pixel_equal": False,
                    "byte_equal": False,
                    "error": "missing composite",
                }
            )
            continue
        reference_array = read_rgb(reference_path)
        incremental_array = read_rgb(incremental_path)
        pixel_equal = bool(np.array_equal(reference_array, incremental_array))
        reference_hash = sha256_file(reference_path)
        incremental_hash = sha256_file(incremental_path)
        byte_equal = reference_hash == incremental_hash
        all_equal = all_equal and pixel_equal
        byte_exact = byte_exact and byte_equal
        checked.append(
            {
                "image_id": image_id,
                "pixel_equal": pixel_equal,
                "byte_equal": byte_equal,
                "canonical_sha256": sha256_array(incremental_array),
                "full_reference_sha256": sha256_array(reference_array),
                "incremental_file_sha256": incremental_hash,
                "full_file_sha256": reference_hash,
            }
        )
    return {
        "all_equal": bool(all_equal),
        "pixel_exact": bool(all_equal),
        "byte_exact": bool(byte_exact),
        "checked_images": checked,
    }


def run_batch(
    dataset_dir: str | Path,
    output_dir: str | Path,
    *,
    groups: Iterable[str] | None = None,
    overrides: dict[str, Any] | None = None,
    incremental: bool = True,
    verify_full: bool = True,
) -> dict[str, Any]:
    dataset_root, manifest = load_manifest(dataset_dir)
    output = ensure_dir(output_dir)
    ensure_dir(output / "images")
    ensure_dir(output / "masks")
    ensure_dir(output / "transmission")
    ensure_dir(output / "alpha")
    ensure_dir(output / "completion")
    ensure_dir(output / "composite")
    ensure_dir(output / "checklists")
    ensure_dir(output / "quality")
    ensure_dir(output / "incremental")

    state_path = output / "state.json"
    previous_state = read_json(state_path) if state_path.exists() else {}
    fingerprint_before = truth_fingerprint(dataset_root)

    available_groups = sorted(manifest["groups"])
    if groups is None:
        selected_groups = available_groups
    else:
        selected_groups = list(dict.fromkeys(str(group) for group in groups))
        unknown = sorted(set(selected_groups) - set(available_groups))
        if unknown:
            raise ValueError(
                "unknown group(s): "
                + ", ".join(unknown)
                + "; available: "
                + ", ".join(available_groups)
            )

    global_overrides, group_overrides = normalise_overrides(overrides)
    group_parameters, parameters_by_image = _effective_parameters_for_groups(
        manifest,
        previous_state,
        selected_groups,
        global_overrides,
        group_overrides,
    )
    previous_parameters = previous_state.get("parameters_by_image", {})

    image_index = {
        image["id"]: int(image["global_index"]) for image in manifest["images"]
    }
    if incremental:
        affected_ids = [
            image["id"]
            for image in manifest["images"]
            if image["group"] in selected_groups
        ]
        # A previously unrendered image is always affected even if its
        # effective parameters happen to match the defaults.
        for image in manifest["images"]:
            if image["group"] not in selected_groups:
                continue
            if not (output / "composite" / f"{image['id']}.png").exists():
                if image["id"] not in affected_ids:
                    affected_ids.append(image["id"])
    else:
        affected_ids = [image["id"] for image in manifest["images"]]

    affected_ids = sorted(dict.fromkeys(affected_ids), key=lambda item: image_index[item])
    affected_intervals = _merge_intervals(image_index[item] for item in affected_ids)
    affected_interval = (
        [min(index for interval in affected_intervals for index in interval),
         max(index for interval in affected_intervals for index in interval)]
        if affected_intervals
        else [0, -1]
    )
    affected_stages = _affected_stages(
        parameters_by_image,
        previous_parameters,
        affected_ids,
    )

    run_payload = {
        "dataset_truth_fingerprint": fingerprint_before,
        "groups": selected_groups,
        "overrides": overrides or {},
        "incremental": bool(incremental),
        "affected_image_ids": affected_ids,
        "parameters_by_image": {
            image_id: parameters_by_image[image_id]
            for image_id in affected_ids
        },
    }
    run_id = stable_json_hash(run_payload)[:12]
    incremental_dir = ensure_dir(output / "incremental" / run_id)
    ensure_dir(incremental_dir / "images")

    image_records = {image["id"]: image for image in manifest["images"]}
    for image_id in affected_ids:
        process_image(
            dataset_root,
            image_records[image_id],
            parameters_by_image[image_id],
            output_dir=output,
        )
    for image in manifest["images"]:
        image_id = image["id"]
        target = output / "images" / f"{image_id}.png"
        if not target.exists():
            copy_file(dataset_root / image["image"], target)

    _copy_incremental_composites(output, incremental_dir, affected_ids)

    effective_parameters = {
        "group_effective_parameters": group_parameters,
        "parameters_by_image": parameters_by_image,
    }
    write_json(effective_parameters, output / "effective_params.json")

    verification: dict[str, Any] = {}
    if verify_full and affected_ids:
        full_dir = ensure_dir(output / "verification" / "full")
        for image_id in affected_ids:
            process_image(
                dataset_root,
                image_records[image_id],
                parameters_by_image[image_id],
                output_dir=full_dir,
            )
        verification = _compare_runs(full_dir, incremental_dir, affected_ids)
        verification["reference_root"] = str(full_dir)
        write_json(verification, output / "verification" / "result.json")

    # The canonical batch output remains the incremental output tree.
    available = [
        image_id
        for image_id in _available_images(output)
        if (output / "checklists" / f"{image_id}.json").exists()
    ]
    canonical_images = {}
    for image_id in available:
        composite = output / "composite" / f"{image_id}.png"
        canonical_images[image_id] = {
            "sha256": sha256_file(composite),
            "parameters_fingerprint": ProcessingParameters.from_mapping(
                parameters_by_image[image_id]
            ).fingerprint,
        }

    fingerprint_after = truth_fingerprint(dataset_root)
    truth_unchanged = fingerprint_after == fingerprint_before
    if not truth_unchanged:
        raise RuntimeError("truth files changed during processing")

    summary = {
        "schema": SCHEMA_RUN,
        "run_id": run_id,
        "incremental": bool(incremental),
        "groups": selected_groups,
        "overrides": overrides or {},
        "affected_image_ids": affected_ids,
        "affected_interval": affected_interval,
        "affected_intervals": affected_intervals,
        "affected_stages": affected_stages,
        "checkpoints": {
            "affected_images": len(affected_ids),
            "unaffected_images": len(
                [
                    image
                    for image in manifest["images"]
                    if image["id"] not in affected_ids
                    and (output / "composite" / f"{image['id']}.png").exists()
                ]
            ),
            "all_passed": bool(
                all(
                    read_json(path).get("passed", False)
                    for path in sorted((output / "checklists").glob("*.json"))
                )
            ),
        },
        "truth_fingerprint": fingerprint_before,
        "truth_fingerprint_unchanged": truth_unchanged,
        "verification": verification,
        "checklists": {
            image_id: read_json(output / "checklists" / f"{image_id}.json")
            for image_id in affected_ids
        },
    }
    write_json(summary, output / "batch_summary.json")
    write_json(summary, incremental_dir / "run.json")

    state = {
        "schema": SCHEMA_STATE,
        "truth_fingerprint": fingerprint_before,
        "truth_fingerprint_unchanged": truth_unchanged,
        "selected_groups": selected_groups,
        "group_effective_parameters": group_parameters,
        "parameters_by_image": parameters_by_image,
        "canonical_images": canonical_images,
        "last_run": {
            "run_id": run_id,
            "incremental": bool(incremental),
            "groups": selected_groups,
            "overrides": overrides or {},
            "affected_image_ids": affected_ids,
            "affected_interval": affected_interval,
            "affected_intervals": affected_intervals,
            "verification": verification,
        },
    }
    write_json(state, state_path)
    report = build_inspection_report(output, state=state, groups=selected_groups)
    summary["inspection"] = {
        "checked_images": report["checked_images"],
        "passed_images": report["passed_images"],
        "rework_images": report["rework_images"],
        "checklist_consistency": report["checklist_consistency"],
    }
    write_json(summary, output / "batch_summary.json")
    write_json(summary, incremental_dir / "run.json")
    return summary


def verify_runs(
    full_output_dir: str | Path,
    incremental_output_dir: str | Path,
    image_ids: Iterable[str] | None = None,
) -> dict[str, Any]:
    """Compare canonical composites between a full and incremental run."""

    full = Path(full_output_dir)
    incremental = Path(incremental_output_dir)
    if image_ids is None:
        ids = sorted(
            path.stem
            for path in (incremental / "images").glob("*.png")
            if path.is_file()
        )
    else:
        ids = list(dict.fromkeys(str(item) for item in image_ids))
    result = _compare_runs(full, incremental, ids)
    write_json(result, full.parent / "result.json")
    return result


__all__ = [
    "load_manifest",
    "normalise_overrides",
    "resolve_dataset_dir",
    "run_batch",
    "verify_runs",
]
