from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .config import SOURCE_LABELS
from .displacement import DisplacementResult
from .stitching import StitchedResult
from .util import angle_between_deg, unit_vector


@dataclass
class DiagnosticsResult:
    items: list[dict]
    conflicts: list[dict]
    summary: dict[str, Any]
    thresholds: dict[str, float] = field(default_factory=dict)

    def document(self) -> dict:
        return {
            "format": "continuity-diagnostics-v1",
            "thresholds": self.thresholds,
            "summary": self.summary,
            "items": self.items,
            "report_conflicts": self.conflicts,
            "report_conflict_count": len(self.conflicts),
        }


def compute_diagnostics(
    stitched: StitchedResult,
    displacement: DisplacementResult,
    config: dict,
) -> DiagnosticsResult:
    diagnostic_cfg = config["diagnostics"]
    normal_threshold = float(diagnostic_cfg.get("normal_threshold_deg", 8.0))
    displacement_threshold = float(
        diagnostic_cfg.get("displacement_threshold", 0.0014)
    )
    report_tolerance = float(diagnostic_cfg.get("report_angle_tolerance_deg", 1.0e-7))
    band_sample_count = max(1, int(diagnostic_cfg.get("band_samples", 3)))
    report_by_edge = {record["edge_id"]: record for record in stitched.edge_report}

    items: list[dict] = []
    conflicts: list[dict] = []
    patch_by_region = {patch.region_id: patch for patch in stitched.patches}
    for report in stitched.edge_report:
        region_id = report["region_id"]
        patch = patch_by_region[region_id]
        region_disp = displacement.regions[region_id]
        boundary_global = region_disp.vertex_indices[
            : len(patch.boundary_local_indices)
        ]
        raw_lookup = {
            int(vertex): float(value)
            for vertex, value in zip(region_disp.vertex_indices, region_disp.raw_values)
        }
        original_lookup = {
            int(vertex): float(value)
            for vertex, value in zip(region_disp.vertex_indices, region_disp.original_values)
        }
        edge_vertices = [
            int(report["vertex_a"]),
            int(report["vertex_b"]),
        ]
        if not all(vertex in raw_lookup for vertex in edge_vertices):
            conflicts.append(
                {
                    "conflict_id": f"conflict:{report['edge_id']}:missing-vertex",
                    "edge_id": report["edge_id"],
                    "region_id": region_id,
                    "kind": "missing_vertex_in_displacement_record",
                    "report_value": report["normal_angle_deg"],
                    "diagnostic_value": None,
                }
            )
            continue
        patch_source = patch.source_kind
        displacement_source_kinds = [source["source_kind"] for source in region_disp.sources]
        source_label = SOURCE_LABELS.get(patch_source, patch_source)
        midpoint = np.asarray(report["midpoint"], dtype=np.float64)
        raw_delta = abs(
            np.mean([raw_lookup[vertex] for vertex in edge_vertices])
            - np.mean([original_lookup[vertex] for vertex in edge_vertices])
        )
        final_patch = np.mean(
            [
                float(displacement.final_displacement[vertex])
                for vertex in edge_vertices
            ]
        )
        final_original = np.mean(
            [
                float(displacement.original_displacement[vertex])
                for vertex in edge_vertices
            ]
        )

        seam_item = {
            "diagnostic_id": f"diag:{report['edge_id']}:seam",
            "kind": "boundary_seam",
            "region_id": region_id,
            "hole_id": patch.hole_id,
            "patch_id": patch.patch_id,
            "edge_id": report["edge_id"],
            "source_kind": patch_source,
            "source_label": source_label,
            "patch_source_kind": patch_source,
            "displacement_source_kinds": displacement_source_kinds,
            "position": midpoint.tolist(),
            "sample_fraction_band": 0.0,
            "normal_angle_deg": float(report["normal_angle_deg"]),
            "raw_normal_angle_deg": float(report["raw_normal_angle_deg"]),
            "displacement_delta": float(raw_delta),
            "final_displacement_delta": float(abs(final_patch - final_original)),
            "normal_threshold_deg": normal_threshold,
            "displacement_threshold": displacement_threshold,
            "normal_over_threshold": bool(report["normal_angle_deg"] > normal_threshold),
            "displacement_over_threshold": bool(raw_delta > displacement_threshold),
            "over_threshold": bool(
                report["normal_angle_deg"] > normal_threshold
                or raw_delta > displacement_threshold
            ),
            "stitch_report_angle_deg": float(report["normal_angle_deg"]),
            "stitch_report_consistent": True,
        }

        # The seam comparator is deliberately mechanical: diagnostics must not
        # silently derive a different angle for the same edge.
        report_angle = float(report_by_edge[report["edge_id"]]["normal_angle_deg"])
        angle_error = abs(seam_item["normal_angle_deg"] - report_angle)
        if angle_error > report_tolerance:
            seam_item["stitch_report_consistent"] = False
            conflicts.append(
                {
                    "conflict_id": f"conflict:{report['edge_id']}:angle",
                    "edge_id": report["edge_id"],
                    "region_id": region_id,
                    "kind": "normal_angle_mismatch",
                    "report_value": report_angle,
                    "diagnostic_value": seam_item["normal_angle_deg"],
                    "absolute_difference_deg": angle_error,
                    "tolerance_deg": report_tolerance,
                }
            )
        items.append(seam_item)

        # In-band samples are ring-to-ring finite differences.  This detects an
        # actual jump while remaining insensitive to the legitimate curvature
        # of the patch across its transition band.
        local_index = int(report["local_vertex_a"])
        previous_global = int(report["vertex_a"])
        ring_count = min(band_sample_count, len(patch.ring_vertex_indices))
        global_mapping = stitched.patch_global_indices[patch.patch_id]
        for sample_index in range(1, ring_count + 1):
            ring = patch.ring_vertex_indices[sample_index - 1]
            local_vertex = int(ring[local_index])
            global_vertex = int(global_mapping[local_vertex])
            position = displacement.displaced_mesh.vertices[global_vertex]
            patch_normal = unit_vector(displacement.normals[global_vertex])
            previous_normal = unit_vector(displacement.normals[previous_global])
            in_band_angle = float(angle_between_deg(previous_normal, patch_normal))
            in_band_delta = abs(
                float(displacement.final_displacement[global_vertex])
                - float(displacement.final_displacement[previous_global])
            )
            items.append(
                {
                    "diagnostic_id": f"diag:{report['edge_id']}:band-{sample_index}",
                    "kind": "transition_band_sample",
                    "region_id": region_id,
                    "hole_id": patch.hole_id,
                    "patch_id": patch.patch_id,
                    "edge_id": report["edge_id"],
                    "source_kind": patch_source,
                    "source_label": source_label,
                    "patch_source_kind": patch_source,
                    "displacement_source_kinds": displacement_source_kinds,
                    "position": displacement.displaced_mesh.vertices[global_vertex].tolist(),
                    "sample_fraction_band": float(sample_index / max(ring_count, 1)),
                    "normal_angle_deg": in_band_angle,
                    "raw_normal_angle_deg": in_band_angle,
                    "displacement_delta": in_band_delta,
                    "final_displacement_delta": in_band_delta,
                    "normal_threshold_deg": normal_threshold,
                    "displacement_threshold": displacement_threshold,
                    "normal_over_threshold": bool(in_band_angle > normal_threshold),
                    "displacement_over_threshold": bool(
                        in_band_delta > displacement_threshold
                    ),
                    "over_threshold": bool(
                        in_band_angle > normal_threshold
                        or in_band_delta > displacement_threshold
                    ),
                    "stitch_report_angle_deg": None,
                    "stitch_report_consistent": None,
                }
            )
            previous_global = global_vertex

    per_region: dict[str, dict] = {}
    for item in items:
        region = per_region.setdefault(
            item["region_id"],
            {
                "region_id": item["region_id"],
                "source_kind": item["source_kind"],
                "normal_max_angle_deg": 0.0,
                "displacement_max_delta": 0.0,
                "over_threshold_count": 0,
                "item_count": 0,
            },
        )
        region["normal_max_angle_deg"] = max(
            region["normal_max_angle_deg"], item["normal_angle_deg"]
        )
        region["displacement_max_delta"] = max(
            region["displacement_max_delta"], item["displacement_delta"]
        )
        region["over_threshold_count"] += int(item["over_threshold"])
        region["item_count"] += 1

    summary = {
        "item_count": len(items),
        "seam_item_count": sum(1 for item in items if item["kind"] == "boundary_seam"),
        "transition_band_sample_count": sum(
            1 for item in items if item["kind"] == "transition_band_sample"
        ),
        "over_threshold_count": sum(1 for item in items if item["over_threshold"]),
        "normal_over_threshold_count": sum(
            1 for item in items if item["normal_over_threshold"]
        ),
        "displacement_over_threshold_count": sum(
            1 for item in items if item["displacement_over_threshold"]
        ),
        "report_conflict_count": len(conflicts),
        "regions": [per_region[key] for key in sorted(per_region)],
        "max_normal_angle_deg": float(
            max((item["normal_angle_deg"] for item in items), default=0.0)
        ),
        "max_displacement_delta": float(
            max((item["displacement_delta"] for item in items), default=0.0)
        ),
        "all_seam_reports_consistent": all(
            item["stitch_report_consistent"] is not False
            for item in items
            if item["kind"] == "boundary_seam"
        ),
    }
    return DiagnosticsResult(
        items=items,
        conflicts=conflicts,
        summary=summary,
        thresholds={
            "normal_threshold_deg": normal_threshold,
            "displacement_threshold": displacement_threshold,
            "report_angle_tolerance_deg": report_tolerance,
        },
    )
