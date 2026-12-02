from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from .config import validate_se_scale
from .errors import PetroError
from .generator import _paint_polyline, load_generated_sample
from .io_utils import (
    array_fingerprint,
    ensure_dir,
    save_binary_png,
    write_csv,
    write_json,
)
from .masks import closing, label_components, opening
from .report import build_connectivity_report, report_csv_rows
from .skeleton import skeleton_diagnostics, validate_skeleton, zhang_suen_thin
from .snapshot import (
    compare_reports,
    list_rounds,
    next_round,
    read_snapshot,
    read_snapshot_report,
    round_dir_name,
    validate_round,
    write_latest,
)
from .topology import (
    associate_structures,
    build_topology_diff,
    detect_breaks,
    detect_false_connections,
    map_endpoints,
    route_connectivity,
)
from .visualize import render_diagnostic


def _throat_truth_mask(
    shape: tuple[int, int], connections: dict[str, Any]
) -> np.ndarray:
    mask = np.zeros(shape, dtype=bool)
    for throat in connections["throats"]:
        centerline = [
            (float(x), float(y)) for x, y in throat["centerline_px"]
        ]
        radius = (float(throat["width_px"]) - 1.0) / 2.0
        _paint_polyline(mask, centerline, radius, value=True)
    return mask


def _morphology_metrics(
    raw_mask: np.ndarray,
    denoised_mask: np.ndarray,
    opened_mask: np.ndarray,
    noise_mask: np.ndarray,
    structural_truth_mask: np.ndarray,
    throat_truth_mask: np.ndarray,
    se_scale: int,
) -> dict[str, Any]:
    removed_by_opening = raw_mask & ~opened_mask
    removed_noise = removed_by_opening & noise_mask
    residual_noise = denoised_mask & noise_mask & ~structural_truth_mask
    closing_added = denoised_mask & ~opened_mask

    _, raw_components = label_components(raw_mask, connectivity=8)
    _, opened_components = label_components(opened_mask, connectivity=8)
    _, closed_components = label_components(denoised_mask, connectivity=8)
    _, removed_noise_components = label_components(removed_noise, connectivity=8)
    _, residual_noise_components = label_components(residual_noise, connectivity=8)

    retained_linear = int(np.count_nonzero(denoised_mask & throat_truth_mask))
    throat_truth_pixels = int(np.count_nonzero(throat_truth_mask))
    closing_merged = max(
        0, len(opened_components) - len(closed_components)
    )
    return {
        "se_scale": se_scale,
        "se_shape": f"{se_scale}x{se_scale}",
        "operation_order": ["opening", "closing"],
        "raw_foreground_pixels": int(np.count_nonzero(raw_mask)),
        "opened_foreground_pixels": int(np.count_nonzero(opened_mask)),
        "denoised_foreground_pixels": int(np.count_nonzero(denoised_mask)),
        "removed_by_opening_pixels": int(np.count_nonzero(removed_by_opening)),
        "removed_noise_pixels": int(np.count_nonzero(removed_noise)),
        "removed_noise_component_count": len(removed_noise_components),
        "closing_added_pixels": int(np.count_nonzero(closing_added)),
        "residual_noise_pixels": int(np.count_nonzero(residual_noise)),
        "residual_noise_component_count": len(residual_noise_components),
        "retained_linear_structure_pixels": retained_linear,
        "truth_linear_structure_pixels": throat_truth_pixels,
        "linear_structure_retention_ratio": round(
            retained_linear / max(1, throat_truth_pixels), 6
        ),
        "raw_component_count": len(raw_components),
        "opened_component_count": len(opened_components),
        "denoised_component_count": len(closed_components),
        "closing_bridged_component_count": closing_merged,
    }


def _topology_csv_rows(topology_diff: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for item in topology_diff["items"]:
        location = item.get("location_xy") or item.get("position_xy") or [None, None]
        rows.append(
            {
                "item_id": item["item_id"],
                "kind": item["kind"],
                "route_id": item.get("route_id"),
                "component_id": item.get("component_id"),
                "throat_ids": ",".join(item.get("throat_ids", [])),
                "truth_component_ids": ",".join(
                    item.get("truth_component_ids", [])
                ),
                "assigned_throat": item.get("assigned_throat"),
                "declared_end_pores": ",".join(
                    item.get("declared_end_pores", [])
                ),
                "event_id": item.get("event_id"),
                "location_x": location[0],
                "location_y": location[1],
                "reason": item.get("reason"),
            }
        )
    return rows


def _discontinuity_csv_rows(payload: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for event in payload["breaks"]:
        location = event.get("location_xy") or [None, None]
        rows.append(
            {
                "event_id": event["event_id"],
                "kind": event["kind"],
                "route_id": event.get("route_id"),
                "component_ids": ",".join(event.get("component_ids", [])),
                "throat_ids": event.get("throat_id"),
                "location_x": location[0],
                "location_y": location[1],
                "separation_px": event.get("separation_px"),
                "cause_code": event["attribution"]["code"],
                "cause_label_zh": event["attribution"]["label_zh"],
            }
        )
    for event in payload["false_connections"]:
        location = event.get("location_xy") or [None, None]
        rows.append(
            {
                "event_id": event["event_id"],
                "kind": event["kind"],
                "route_id": None,
                "component_ids": event.get("component_id"),
                "throat_ids": ",".join(event.get("throat_ids", [])),
                "location_x": location[0],
                "location_y": location[1],
                "separation_px": event.get("bridge_path_length_px"),
                "cause_code": event["attribution"]["code"],
                "cause_label_zh": event["attribution"]["label_zh"],
            }
        )
    return rows


def _relative_artifact_paths() -> dict[str, str]:
    return {
        "denoised_mask": "denoised_mask.png",
        "skeleton": "skeleton.png",
        "skeleton_stats": "skeleton_stats.json",
        "component_mapping": "component_mapping.json",
        "topology_diff_json": "topology_diff.json",
        "topology_diff_csv": "topology_diff.csv",
        "discontinuities_json": "discontinuities.json",
        "discontinuities_csv": "discontinuities.csv",
        "connectivity_report_json": "connectivity_report.json",
        "connectivity_report_csv": "connectivity_report.csv",
        "morphology_metrics": "metrics.json",
        "diagnostic_overlay": "diagnostic_overlay.png",
        "snapshot": "snapshot.json",
        "comparison_to_previous": "comparison_to_previous.json",
    }


def analyze_sample(
    sample_id: str,
    se_scale: int | None,
    round_number: int | None,
    data_root: Path,
    snapshot_root: Path,
) -> dict[str, Any]:
    data_dir = data_root / sample_id
    required = (
        "mask.png",
        "connections.json",
        "manifest.json",
        "signal_truth.png",
        "noise_only.png",
        "injected_gap.png",
    )
    missing = [name for name in required if not (data_dir / name).is_file()]
    if missing:
        raise PetroError(
            "E_PARAM",
            f"sample {sample_id} has not been generated or is incomplete",
            "sample_id",
            details={"missing_files": missing, "data_dir": str(data_dir)},
        )

    raw_mask, connections, manifest, signal_truth, noise_mask, gap_cut_mask = (
        load_generated_sample(sample_id, data_root)
    )
    if se_scale is None:
        se_scale = int(manifest["config"].get("se_scale", 3))
    se_scale = validate_se_scale(se_scale)
    if round_number is not None:
        round_number = validate_round(round_number)
        existing = list_rounds(snapshot_root, sample_id)
        if round_number in existing:
            raise PetroError(
                "E_SNAPSHOT",
                f"round {round_number} already exists for sample {sample_id}; "
                "use a new round number or omit --round to auto-advance",
                "round",
                details={"existing_rounds": existing},
            )
    else:
        round_number = next_round(snapshot_root, sample_id)
    previous_round = max(
        (value for value in list_rounds(snapshot_root, sample_id) if value < round_number),
        default=None,
    )
    previous_report = None
    previous_snapshot = None
    if previous_round is not None:
        previous_report = read_snapshot_report(
            snapshot_root, sample_id, previous_round
        )
        previous_snapshot = read_snapshot(
            snapshot_root, sample_id, previous_round
        )
        previous_fingerprint = previous_snapshot.get("input_fingerprint")
        current_fingerprint = manifest.get("fingerprint")
        if (
            previous_fingerprint is not None
            and current_fingerprint is not None
            and previous_fingerprint != current_fingerprint
        ):
            raise PetroError(
                "E_SNAPSHOT",
                "sample content fingerprint changed since the previous round; "
                "use a new sample_id instead of overwriting a different thin section",
                "sample_id",
                details={
                    "previous_round": previous_round,
                    "previous_input_fingerprint": previous_fingerprint,
                    "current_input_fingerprint": current_fingerprint,
                },
            )

    manifest_dimensions = manifest.get("dimensions", {})
    expected_shape = (
        int(manifest_dimensions.get("height")),
        int(manifest_dimensions.get("width")),
    )
    if raw_mask.shape != expected_shape:
        raise PetroError(
            "E_PARAM",
            "mask dimensions do not match the sample manifest",
            "mask.png",
            details={
                "mask_shape": list(raw_mask.shape),
                "manifest_shape": list(expected_shape),
            },
        )

    opened_mask = opening(raw_mask, se_scale)
    denoised_mask = closing(opened_mask, se_scale)
    structural_truth_mask = signal_truth | gap_cut_mask
    throat_truth_mask = _throat_truth_mask(raw_mask.shape, connections)
    morphology = _morphology_metrics(
        raw_mask,
        denoised_mask,
        opened_mask,
        noise_mask,
        structural_truth_mask,
        throat_truth_mask,
        se_scale,
    )

    thinning = zhang_suen_thin(denoised_mask)
    skeleton = thinning.skeleton
    validation = validate_skeleton(
        skeleton, denoised_mask, original_mask=raw_mask
    )
    diagnostics = skeleton_diagnostics(skeleton)
    component_structures, _ = associate_structures(
        skeleton, connections, diagnostics
    )
    skeleton_labels, _ = label_components(skeleton, connectivity=8)
    route_results = route_connectivity(
        skeleton,
        skeleton_labels,
        connections,
        component_structures,
    )
    endpoint_maps, ownership_mismatches = map_endpoints(
        skeleton,
        connections,
        component_structures,
        diagnostics,
    )
    breaks = detect_breaks(
        skeleton,
        skeleton_labels,
        connections,
        diagnostics,
        route_results,
        raw_mask,
        signal_truth,
        noise_mask,
        gap_cut_mask,
        se_scale,
    )
    false_connections = detect_false_connections(
        skeleton,
        skeleton_labels,
        connections,
        component_structures,
        raw_mask,
        signal_truth,
        noise_mask,
        gap_cut_mask,
        se_scale,
    )
    topology_diff = build_topology_diff(
        connections,
        route_results,
        breaks,
        false_connections,
        ownership_mismatches,
    )
    skeleton_metrics = {
        "skeleton_pixel_count": int(np.count_nonzero(skeleton)),
        "skeleton_component_count": len(label_components(skeleton, connectivity=8)[1]),
        **validation,
    }
    skeleton_metrics["thinning_iterations"] = thinning.iterations
    skeleton_metrics["cleanup_iterations"] = thinning.cleanup_iterations
    skeleton_metrics["pixels_removed_from_denoised_mask"] = thinning.removed_pixels

    report = build_connectivity_report(
        connections,
        route_results,
        topology_diff,
        breaks,
        false_connections,
        skeleton_metrics,
        se_scale,
    )
    discontinuities = {
        "schema_version": "1.0",
        "sample_id": sample_id,
        "se_scale": se_scale,
        "break_count": len(breaks),
        "false_connection_count": len(false_connections),
        "attribution_code_counts": {
            code: sum(
                1
                for event in breaks + false_connections
                if event["attribution"]["code"] == code
            )
            for code in (
                "NOISE_RESIDUE",
                "SE_SCALE_INAPPROPRIATE",
                "ORIGINAL_MASK_GAP",
            )
        },
        "breaks": breaks,
        "false_connections": false_connections,
    }

    snapshot_dir = ensure_dir(
        snapshot_root / sample_id / round_dir_name(round_number)
    )
    artifact_paths = _relative_artifact_paths()
    save_binary_png(snapshot_dir / artifact_paths["denoised_mask"], denoised_mask)
    save_binary_png(snapshot_dir / artifact_paths["skeleton"], skeleton)
    write_json(
        snapshot_dir / artifact_paths["skeleton_stats"], diagnostics
    )
    write_json(
        snapshot_dir / artifact_paths["component_mapping"],
        {
            "schema_version": "1.0",
            "sample_id": sample_id,
            "components": component_structures,
            "endpoints": endpoint_maps,
        },
    )
    write_json(
        snapshot_dir / artifact_paths["topology_diff_json"], topology_diff
    )
    write_csv(
        snapshot_dir / artifact_paths["topology_diff_csv"],
        _topology_csv_rows(topology_diff),
        [
            "item_id",
            "kind",
            "route_id",
            "component_id",
            "throat_ids",
            "truth_component_ids",
            "assigned_throat",
            "declared_end_pores",
            "event_id",
            "location_x",
            "location_y",
            "reason",
        ],
    )
    write_json(
        snapshot_dir / artifact_paths["discontinuities_json"], discontinuities
    )
    write_csv(
        snapshot_dir / artifact_paths["discontinuities_csv"],
        _discontinuity_csv_rows(discontinuities),
        [
            "event_id",
            "kind",
            "route_id",
            "component_ids",
            "throat_ids",
            "location_x",
            "location_y",
            "separation_px",
            "cause_code",
            "cause_label_zh",
        ],
    )
    write_json(
        snapshot_dir / artifact_paths["connectivity_report_json"], report
    )
    write_csv(
        snapshot_dir / artifact_paths["connectivity_report_csv"],
        report_csv_rows(report),
        [
            "route_id",
            "throat_id",
            "pore_a",
            "pore_b",
            "connected",
            "connectivity_verdict",
            "skeleton_path_length_px",
            "usable_for_permeability_simulation",
            "issue_count",
            "issue_cause_codes",
            "issue_reason_zh",
        ],
    )
    metrics_payload = {
        "schema_version": "1.0",
        "sample_id": sample_id,
        "round": round_number,
        "se_scale": se_scale,
        "input": {
            "data_dir": str(data_dir),
            "manifest_fingerprint": manifest.get("fingerprint"),
            "mask_sha256_expected": manifest.get(
                "component_fingerprints", {}
            ).get("mask_sha256"),
            "mask_sha256_actual": array_fingerprint(raw_mask),
            "mask_fingerprint_match": manifest.get(
                "component_fingerprints", {}
            ).get("mask_sha256")
            == array_fingerprint(raw_mask),
            "declared_route_count": connections["expected_route_count"],
        },
        "morphology": morphology,
        "skeleton": skeleton_metrics,
        "topology": topology_diff["summary"],
        "connectivity_report": report["summary"],
    }
    write_json(snapshot_dir / artifact_paths["morphology_metrics"], metrics_payload)
    render_diagnostic(
        snapshot_dir / artifact_paths["diagnostic_overlay"],
        denoised_mask,
        skeleton,
        connections,
        breaks,
        false_connections,
        se_scale,
    )

    current_snapshot = {
        "schema_version": "1.0",
        "sample_id": sample_id,
        "round": round_number,
        "se_scale": se_scale,
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "input_fingerprint": manifest.get("fingerprint"),
        "mask_fingerprint": array_fingerprint(raw_mask),
        "denoised_mask_fingerprint": array_fingerprint(denoised_mask),
        "skeleton_fingerprint": array_fingerprint(skeleton),
        "snapshot_path": f"{sample_id}/{round_dir_name(round_number)}",
        "artifacts": artifact_paths,
        "previous_round": previous_round,
        "summary": {
            "morphology": morphology,
            "skeleton": skeleton_metrics,
            "topology_diff": topology_diff["summary"],
            "connectivity_report": report["summary"],
        },
        "route_conclusions": [
            {
                "route_id": route["route_id"],
                "connected": route["connected"],
                "connectivity_verdict": route["connectivity_verdict"],
                "skeleton_path_length_px": route["skeleton_path_length_px"],
                "usable_for_permeability_simulation": route[
                    "usable_for_permeability_simulation"
                ],
            }
            for route in report["routes"]
        ],
        "breaks": breaks,
        "false_connections": false_connections,
        "overall_verdict": report["overall_verdict"],
        "usable_for_permeability_simulation": report[
            "usable_for_permeability_simulation"
        ],
    }

    if previous_round is not None and previous_report is not None:
        comparison = compare_reports(
            previous_report,
            report,
            previous_round,
            round_number,
            previous_snapshot,
            current_snapshot,
        )
    else:
        comparison = {
            "schema_version": "1.0",
            "sample_id": sample_id,
            "previous_round": None,
            "current_round": round_number,
            "previous_se_scale": None,
            "current_se_scale": se_scale,
            "changed_connection_count": 0,
            "changed_connections": [],
            "route_comparisons": [],
            "topology_event_changes": {
                "false_connections_removed": [],
                "false_connections_added": [],
                "breaks_removed": [],
                "breaks_added": [],
            },
            "overall_verdict_changed": None,
            "previous_overall_verdict": None,
            "current_overall_verdict": report["overall_verdict"],
            "note_zh": "该薄片尚无上一轮快照，本轮作为首轮基准。",
        }
    comparison_path = snapshot_dir / artifact_paths["comparison_to_previous"]
    write_json(comparison_path, comparison)
    current_snapshot["comparison_path"] = artifact_paths["comparison_to_previous"]
    current_snapshot["changed_connection_count"] = comparison[
        "changed_connection_count"
    ]
    current_snapshot["changed_connections"] = comparison["changed_connections"]
    snapshot_path = snapshot_dir / artifact_paths["snapshot"]
    write_json(snapshot_path, current_snapshot)
    write_latest(snapshot_root, sample_id, current_snapshot)

    return {
        "ok": True,
        "sample_id": sample_id,
        "round": round_number,
        "se_scale": se_scale,
        "snapshot_dir": str(snapshot_dir),
        "previous_round": previous_round,
        "artifacts": {
            key: str(snapshot_dir / value) for key, value in artifact_paths.items()
        },
        "morphology": morphology,
        "skeleton": skeleton_metrics,
        "topology_diff_summary": topology_diff["summary"],
        "connectivity_report": report,
        "breaks": breaks,
        "false_connections": false_connections,
        "comparison_to_previous": comparison,
    }
