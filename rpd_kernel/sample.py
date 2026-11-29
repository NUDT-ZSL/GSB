"""Fixed-seed teaching project generator.

Only the repository-local generator and standard library are used.  The seed
controls crown contour variation; operations, rules and revisions are explicit
so annotations remain reviewer-friendly.
"""

from __future__ import annotations

import argparse
import json
import math
import random
from pathlib import Path
from typing import Any

from .incremental import IncrementalRunner
from .kernel import DesignKernel
from .session import DesignSession

ASPECTS = (
    ("mesial", 0),
    ("mesiobuccal", 45),
    ("buccal", 90),
    ("distobuccal", 135),
    ("distal", 180),
    ("distolingual", 225),
    ("lingual", 270),
    ("mesiolingual", 315),
)


def build_project(seed: int = 424242) -> dict[str, Any]:
    rng = random.Random(seed)
    teeth: list[dict[str, Any]] = []
    definitions = (
        ("T16", "16", "molar", 7000, [0, 0, 0], 4240),
        ("T14", "14", "premolar", 6200, [-8500, 0, 0], 3680),
        ("T24", "24", "premolar", 6200, [8500, 0, 0], 3660),
    )
    for tooth_id, label, tooth_type, crown_height, center, base_radius in definitions:
        profiles = []
        for aspect, angle in ASPECTS:
            jitter = rng.randint(-45, 45)
            undercut = rng.randint(150, 190)
            convergence = rng.uniform(7.2, 9.0)
            base = base_radius + jitter
            contour_height = 1000
            contour_radius = base + undercut
            top_radius = round(base - crown_height * math.tan(math.radians(convergence / 2.0)))
            heights = list(range(0, crown_height + 1, 1000))
            if heights[-1] != crown_height:
                heights.append(crown_height)
            stations = []
            for height in heights:
                if height <= contour_height:
                    ratio = height / contour_height
                    radius = round(base + undercut * ratio)
                else:
                    ratio = (height - contour_height) / (crown_height - contour_height)
                    radius = round(contour_radius + ratio * (top_radius - contour_radius))
                stations.append({"height_um": height, "radius_um": radius})
            profiles.append(
                {
                    "aspect": aspect,
                    "angle_deg": float(angle),
                    "stations": stations,
                }
            )
        teeth.append(
            {
                "id": tooth_id,
                "label": label,
                "tooth_type": tooth_type,
                "center_um": center,
                "crown_height_um": crown_height,
                "surface_profiles": profiles,
                "preparation_limits": {
                    "axial_reduction_um": {"min": 0, "max": 600},
                    "convergence_delta_deg": {"min": 0.0, "max": 9.0},
                },
            }
        )

    tooth_lookup = {tooth["id"]: tooth for tooth in teeth}
    component_aspects = {
        "T16": ("mesial", "buccal"),
        "T14": ("mesiobuccal", "lingual"),
        "T24": ("mesial", "distobuccal"),
    }
    components: list[dict[str, Any]] = []
    for tooth_id in ("T16", "T14", "T24"):
        tooth = tooth_lookup[tooth_id]
        clasp_aspect, base_aspect = component_aspects[tooth_id]
        crown = tooth["crown_height_um"]
        base_radius = _aspect_contour_radius(tooth, base_aspect)
        arm_length = 7200 if tooth["tooth_type"] == "molar" else 6800
        components.extend(
            [
                {
                    "id": f"C{tooth['label']}",
                    "kind": "clasp",
                    "tooth_id": tooth_id,
                    "aspect": clasp_aspect,
                    "state": {"arm_length_um": arm_length, "tip_height_um": 250},
                    "allowed": {
                        "arm_length_um": {"min": 4000, "max": 10000},
                        "tip_height_um": {"min": 200, "max": min(5000, crown)},
                    },
                },
                {
                    "id": f"B{tooth['label']}",
                    "kind": "base",
                    "tooth_id": tooth_id,
                    "aspect": base_aspect,
                    "geometry": {
                        "required_gap_um": 150,
                        "inner_radius_um": int(round(base_radius + 45)),
                        "seat_height_um": 1200,
                    },
                    "state": {"fit_gap_um": 180, "offset_um": [0, 0]},
                    "allowed": {
                        "fit_gap_um": {"min": 0, "max": 500},
                        "offset_um": {"min": [-1200, -1200], "max": [1200, 1200]},
                    },
                },
                {
                    "id": f"A{tooth['label']}",
                    "kind": "artificial_tooth",
                    "tooth_id": tooth_id,
                    "aspect": clasp_aspect,
                    "state": {
                        "position_um": [tooth["center_um"][0], 0, crown - 150],
                        "rotation_deg": 0.0,
                    },
                    "allowed": {
                        "position_um": {
                            "min": [tooth["center_um"][0] - 1000, -1000, crown - 800],
                            "max": [tooth["center_um"][0] + 1000, 1000, crown + 500],
                        },
                        "rotation_deg": {"min": -15.0, "max": 15.0},
                    },
                },
            ]
        )

    edges: list[dict[str, Any]] = []
    for tooth_id in ("T16", "T14", "T24"):
        label = tooth_id[1:]
        edges.extend(
            [
                {
                    "id": f"E{label}-CLASP-TOOTH",
                    "from": f"C{label}",
                    "to": tooth_id,
                    "kind": "supports",
                    "constraint": "卡环臂贴合基牙轴面",
                },
                {
                    "id": f"E{label}-BASE-TOOTH",
                    "from": f"B{label}",
                    "to": tooth_id,
                    "kind": "supports",
                    "constraint": "基托组织面与基牙保持间隙",
                },
                {
                    "id": f"E{label}-ART-TOOTH",
                    "from": f"A{label}",
                    "to": tooth_id,
                    "kind": "supports",
                    "constraint": "人工牙位于缺隙区",
                },
                {
                    "id": f"E{label}-CLASP-BASE",
                    "from": f"C{label}",
                    "to": f"B{label}",
                    "kind": "connects",
                    "constraint": "卡环与基托刚性连接",
                },
                {
                    "id": f"E{label}-BASE-ART",
                    "from": f"B{label}",
                    "to": f"A{label}",
                    "kind": "connects",
                    "constraint": "人工牙由基托支承",
                },
            ]
        )

    operations = [
        {
            "id": "OP01",
            "kind": "place_base",
            "target": "B16",
            "params": {"fit_gap_um": 10},
        },
        {
            "id": "OP02",
            "kind": "place_base",
            "target": "B16",
            "params": {"fit_gap_um": 180},
        },
        {
            "id": "OP03",
            "kind": "place_clasp",
            "target": "C16",
            "params": {"arm_length_um": 9800},
        },
        {
            "id": "OP04",
            "kind": "place_clasp",
            "target": "C16",
            "params": {"arm_length_um": 7200},
        },
        {
            "id": "OP05",
            "kind": "prepare_tooth",
            "target": "T16",
            "params": {
                "axial_reduction_um": 450,
                "convergence_delta_deg": 0.0,
            },
        },
        {
            "id": "OP06",
            "kind": "place_base",
            "target": "B24",
            "params": {"fit_gap_um": 5},
        },
        {
            "id": "OP07",
            "kind": "prepare_tooth",
            "target": "T16",
            "params": {
                "axial_reduction_um": 0,
                "convergence_delta_deg": 0.0,
            },
        },
        {
            "id": "OP08",
            "kind": "place_base",
            "target": "B24",
            "params": {"fit_gap_um": 180},
        },
        {
            "id": "OP09",
            "kind": "place_clasp",
            "target": "C14",
            "params": {"tip_height_um": 2500},
        },
        {
            "id": "OP10",
            "kind": "place_clasp",
            "target": "C14",
            "params": {"tip_height_um": 250},
        },
        {
            "id": "OP11",
            "kind": "place_base",
            "target": "B14",
            "params": {"offset_um": [600, 0]},
        },
        {
            "id": "OP12",
            "kind": "place_base",
            "target": "B14",
            "params": {"offset_um": [0, 0]},
        },
    ]

    rules = [
        {
            "id": "R-CLASP-MOLAR-STRICT",
            "priority": 30,
            "applies_to": "clasp",
            "tooth_types": ["molar"],
            "retention_min_mn": 3200,
            "retention_max_mn": 3800,
            "min_undercut_um": 110,
            "retention_coefficient": 4,
        },
        {
            "id": "R-CLASP-PREMOLAR-STRICT",
            "priority": 26,
            "applies_to": "clasp",
            "tooth_types": ["premolar"],
            "retention_min_mn": 3000,
            "retention_max_mn": 3400,
            "min_undercut_um": 90,
            "retention_coefficient": 4,
        },
        {
            "id": "R-CLASP-GENERAL",
            "priority": 10,
            "applies_to": "clasp",
            "tooth_types": [],
            "retention_min_mn": 2500,
            "retention_max_mn": 8500,
            "min_undercut_um": 70,
            "retention_coefficient": 4,
        },
        {
            "id": "R-BASE-MOLAR-STRICT",
            "priority": 20,
            "applies_to": "base",
            "tooth_types": ["molar"],
            "max_interference_um": 130,
        },
        {
            "id": "R-BASE-PREMOLAR-STRICT",
            "priority": 24,
            "applies_to": "base",
            "tooth_types": ["premolar"],
            "max_interference_um": 110,
        },
        {
            "id": "R-BASE-GENERAL",
            "priority": 5,
            "applies_to": "base",
            "tooth_types": [],
            "max_interference_um": 220,
        },
    ]

    revisions = [
        {
            "id": "REV-01-LIGHTER-PREP",
            "description": "把 T16 预备量从 450µm 改为 120µm，观察闭内部件增量重算",
            "at_step": 5,
            "operation": {
                "id": "OP05R",
                "kind": "prepare_tooth",
                "target": "T16",
                "params": {
                    "axial_reduction_um": 120,
                    "convergence_delta_deg": 0.0,
                },
            },
        },
        {
            "id": "REV-02-CLASP-ARM",
            "description": "把第 3 步 C16 卡环臂长从 9800µm 改为 7600µm",
            "at_step": 3,
            "operation": {
                "id": "OP03R",
                "kind": "place_clasp",
                "target": "C16",
                "params": {"arm_length_um": 7600},
            },
        },
    ]

    return {
        "schema_version": "1.0",
        "project_id": "rpd-teach-fixed-424242",
        "seed": seed,
        "generated_by": "rpd_kernel.sample",
        "units": {"length": "um", "angle": "degree", "force": "mN"},
        "insertion_direction": {
            "vector": [0.012, -0.008, 0.999896],
            "label": "固定种子共同就位道",
        },
        "teeth": teeth,
        "components": components,
        "edges": edges,
        "operations": operations,
        "rules": rules,
        "revisions": revisions,
        "undo_scenarios": [
            {
                "id": "UNDO-01-LAST-STEP",
                "undo_steps": 1,
                "description": "撤销最后一步 B14 复位操作，并回放前 11 步核对快照",
            }
        ],
    }


def _aspect_contour_radius(tooth: dict[str, Any], aspect: str) -> int:
    for profile in tooth["surface_profiles"]:
        if profile["aspect"] == aspect:
            return max(station["radius_um"] for station in profile["stations"])
    raise KeyError(aspect)


def build_annotations(project_data: dict[str, Any]) -> dict[str, Any]:
    kernel = DesignKernel(project_data)
    snapshots = kernel.replay()
    steps = []
    for snapshot in snapshots:
        steps.append(
            {
                "step": snapshot["step"],
                "operation_id": snapshot["operation"]["id"],
                "operation_status": snapshot["operation_status"],
                "design_status": snapshot["design_status"],
                "primary_label": snapshot["primary_label"],
                "design_primary_label": snapshot["design_primary_label"],
                "failure_codes": snapshot["failure_codes"],
                "deviation": snapshot["deviation"],
                "snapshot_hash": snapshot["snapshot_hash"],
                "teeth": [
                    {
                        "tooth_id": tooth["tooth_id"],
                        "undercut_depth_um": tooth["undercut_depth_um"],
                        "axial_convergence_deg": tooth["axial_convergence_deg"],
                    }
                    for tooth in snapshot["teeth"]
                ],
                "components": [
                    {
                        "component_id": component["component_id"],
                        "retention_force_mn": component["retention_force_mn"],
                        "interference_um": component["interference_um"],
                        "fit_gap_shortfall_um": component["fit_gap_shortfall_um"],
                        "geometric_overlap_um": component["geometric_overlap_um"],
                        "status": component["status"],
                        "primary_label": component["primary_label"],
                        "failure_codes": component["failure_codes"],
                        "selected_rule_id": (
                            component["rule"]["selected_rule_id"]
                            if component["rule"]
                            else None
                        ),
                    }
                    for component in snapshot["components"]
                ],
                "remediation_verified": bool(
                    snapshot["feasible_adjustments"].get("joint_plan")
                    and snapshot["feasible_adjustments"]["joint_plan"].get(
                        "verification_passed"
                    )
                )
                if snapshot["design_status"] == "FAIL"
                else None,
            }
        )

    runner = IncrementalRunner(project_data)
    revisions = []
    for revision in project_data["revisions"]:
        report = runner.run_revision(revision["id"])
        revisions.append(
            {
                "revision_id": revision["id"],
                "at_step": report["at_step"],
                "affected_components": report["affected_components"],
                "affected_teeth": report["affected_teeth"],
                "consistent": report["consistent"],
                "difference_count": report["consistency_report"][
                    "difference_count"
                ],
                "steps_compared": report["consistency_report"]["step_count"],
                "step_truth": [
                    {
                        "step": item["step"],
                        "incremental_status": item["incremental"]["status"],
                        "full_status": item["full"]["status"],
                        "metrics_consistent": item["comparison"][
                            "metrics_consistent"
                        ],
                    }
                    for item in report["steps"]
                ],
            }
        )

    undo_truth = []
    session = DesignSession(project_data)
    session.run_sequence()
    scenario = project_data["undo_scenarios"][0]
    undo_result = session.undo()
    undo_truth.append(
        {
            "scenario_id": scenario["id"],
            "status": undo_result["status"],
            "consistent": undo_result["consistent"],
            "restored_step": undo_result["restored_step"],
            "field_difference_count": len(
                undo_result.get("inconsistent_fields", [])
            ),
            "incremental_recheck_consistent": undo_result[
                "incremental_recheck"
            ]["consistent"],
            "recomputed_component_ids": undo_result["incremental_recheck"][
                "recomputed_component_ids"
            ],
        }
    )

    return {
        "truth_version": "1.0",
        "project_id": project_data["project_id"],
        "seed": project_data["seed"],
        "step_count": len(steps),
        "initial_geometry": [
            {
                "tooth_id": tooth["tooth_id"],
                "undercut_depth_um": tooth["undercut_depth_um"],
                "axial_convergence_deg": tooth["axial_convergence_deg"],
                "governing_aspect": tooth["governing_aspect"],
            }
            for tooth in snapshots[0]["teeth"]
        ],
        "steps": steps,
        "revisions": revisions,
        "undo": undo_truth,
    }


def write_sample(
    output_dir: Path,
    seed: int = 424242,
    *,
    force: bool = False,
) -> tuple[Path, Path]:
    output_dir = Path(output_dir)
    project_path = output_dir / "project.json"
    annotation_path = output_dir / "annotations.json"
    if not force and (project_path.exists() or annotation_path.exists()):
        raise FileExistsError(
            f"{project_path} 或 {annotation_path} 已存在；使用 --force 覆盖"
        )
    output_dir.mkdir(parents=True, exist_ok=True)
    project_data = build_project(seed)
    annotations = build_annotations(project_data)
    project_path.write_text(
        json.dumps(project_data, ensure_ascii=False, indent=2, sort_keys=False) + "\n",
        encoding="utf-8",
    )
    annotation_path.write_text(
        json.dumps(annotations, ensure_ascii=False, indent=2, sort_keys=False) + "\n",
        encoding="utf-8",
    )
    return project_path, annotation_path


def main() -> int:
    parser = argparse.ArgumentParser(description="生成固定种子 RPD 教学工程")
    parser.add_argument("--seed", type=int, default=424242)
    parser.add_argument("--out", default="data")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    project_path, annotation_path = write_sample(
        Path(args.out),
        args.seed,
        force=args.force,
    )
    print(f"project: {project_path}")
    print(f"annotations: {annotation_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
