"""Fixed-integer-seed sample generator (requirement 8).

Produces, entirely locally and deterministically:
  * ``sample_reachable.json``  - tree of triangular facets with seed-driven
    fold limits / true angles and exactly reachable target endpoints;
  * ``sample_unreachable.json`` - a deliberately constructed over-limit
    target set whose clamped pose forces non-adjacent triangles to penetrate;
  * ``sample_invalid.json``    - schema validation failures (dup ids, reversed
    / degenerate ranges, dangling facet references);
  * ``sample_chain_conflict.json`` - fold/facet-index vs connection-edge
    inconsistency for requirement 2;
  * ``tune_override.json``     - one target micro-adjustment for requirement 7;
  * ``data/reference/*.pgm``   - independent hand-style orthogonal projection
    masks rendered from the ground-truth poses;
  * ``generation_manifest.json`` - SHA-256 of every generated artifact.

Same config + same seed => byte-identical files on rerun.
"""

from __future__ import annotations

import copy
import hashlib
from pathlib import Path
from typing import Any

import numpy as np

from . import SCHEMA_VERSION
from .intersect import detect_intersections
from .io_utils import dump_json, sha256_bytes, write_pgm_mask
from .kinematics import forward_kinematics
from .shadow import ScreenView, fit_screen_center, projected_facet_triangles, rasterize_manual
from .solver import solve_fold_angles
from .topology import build_topology


DEFAULT_SEED = 20261206


def _r9(value: float) -> float:
    return round(float(value), 9)


class NetBuilder:
    """Builds the canonical two-branch triangular tree in the net plane."""

    def __init__(self, side_mm: float):
        self.s = float(side_mm)
        self.h = self.s * np.sqrt(3.0) / 2.0
        self.vertices: list[dict[str, Any]] = []
        self.coord_to_id: dict[tuple[float, float], str] = {}
        self.facets: list[dict[str, Any]] = []
        self.edges: dict[tuple[str, str], dict[str, Any]] = {}
        self.edge_order: list[str] = []
        self.fold_lines: list[dict[str, Any]] = []
        self._vertex_seq = 0
        self._facet_seq = 0
        self._edge_seq = 0
        self._fold_seq = 0

    def add_vertex(self, x: float, y: float, vid: str | None = None) -> str:
        key = (round(float(x), 9), round(float(y), 9))
        if key in self.coord_to_id:
            return self.coord_to_id[key]
        if vid is None:
            vid = f"V{self._vertex_seq:02d}"
            self._vertex_seq += 1
        self.vertices.append({"id": vid, "x": _r9(x), "y": _r9(y)})
        self.coord_to_id[key] = vid
        return vid

    def _edge_key(self, v0: str, v1: str) -> tuple[str, str]:
        return tuple(sorted((v0, v1)))  # type: ignore[return-value]

    def add_facet(self, fid: str, vertex_ids: list[str], role: str = "facet") -> str:
        self.facets.append({"id": fid, "vertices": list(vertex_ids), "role": role})
        self._facet_seq += 1
        for index in range(3):
            v0 = vertex_ids[index]
            v1 = vertex_ids[(index + 1) % 3]
            key = self._edge_key(v0, v1)
            if key not in self.edges:
                self._edge_seq += 1
                eid = f"E{self._edge_seq:02d}"
                p0 = self._coord(v0)
                p1 = self._coord(v1)
                length = float(np.hypot(p1[0] - p0[0], p1[1] - p0[1]))
                edge = {
                    "id": eid,
                    "v0": v0,
                    "v1": v1,
                    "facets": [fid],
                    "orig_length_mm": _r9(length),
                    "kind": "boundary",
                }
                self.edges[key] = edge
                self.edge_order.append(key)
            else:
                edge = self.edges[key]
                if fid not in edge["facets"]:
                    edge["facets"].append(fid)
        return fid

    def _coord(self, vid: str) -> np.ndarray:
        vertex = next(item for item in self.vertices if item["id"] == vid)
        return np.array([vertex["x"], vertex["y"]], dtype=np.float64)

    def add_fold(
        self,
        lid: str,
        v0: str,
        v1: str,
        facet_a: str,
        facet_b: str,
        *,
        min_deg: float,
        max_deg: float,
    ) -> dict[str, Any]:
        key = self._edge_key(v0, v1)
        edge = self.edges[key]
        edge["kind"] = "fold"
        fold = {
            "id": lid,
            "v0": v0,
            "v1": v1,
            "facet_a": facet_a,
            "facet_b": facet_b,
            "edge_id": edge["id"],
            "min_deg": _r9(min_deg),
            "max_deg": _r9(max_deg),
        }
        self.fold_lines.append(fold)
        self._fold_seq += 1
        return fold

    def edge_id_for(self, v0: str, v1: str) -> str:
        return self.edges[self._edge_key(v0, v1)]["id"]

    def build(self) -> dict[str, Any]:
        return {
            "vertices": self.vertices,
            "facets": self.facets,
            "connection_edges": [self.edges[key] for key in self.edge_order],
            "fold_lines": self.fold_lines,
            "root_facet": "F0",
        }


def build_template(cfg: dict[str, Any]) -> tuple[NetBuilder, dict[str, str]]:
    """Construct the canonical net and return builder + semantic vertex map."""
    gen = cfg["generation"]
    side = float(gen["triangle_side_mm"])
    builder = NetBuilder(side)
    s = side
    h = s * np.sqrt(3.0) / 2.0

    r0 = builder.add_vertex(0.0, 0.0, "V_R0")
    r1 = builder.add_vertex(s, 0.0, "V_R1")
    r2 = builder.add_vertex(s / 2.0, h, "V_R2")
    builder.add_facet("F0", [r0, r1, r2], role="root")

    a1 = builder.add_vertex(s / 2.0, -h, "V_A1")
    builder.add_facet("F_A1", [r0, r1, a1], role="branch_A")
    builder.add_fold("L_A_0", r0, r1, "F0", "F_A1", min_deg=-1.0, max_deg=1.0)

    a2 = builder.add_vertex(-s / 2.0, -h, "V_A2")
    builder.add_facet("F_A2", [r0, a1, a2], role="branch_A")
    builder.add_fold("L_A_1", r0, a1, "F_A1", "F_A2", min_deg=-1.0, max_deg=1.0)

    a3 = builder.add_vertex(0.0, -2.0 * h, "V_A3")
    builder.add_facet("F_A3", [a1, a2, a3], role="branch_A_terminal")
    builder.add_fold("L_A_2", a1, a2, "F_A2", "F_A3", min_deg=-1.0, max_deg=1.0)

    b1 = builder.add_vertex(-s / 2.0, h, "V_B1")
    builder.add_facet("F_B1", [r0, r2, b1], role="branch_B")
    builder.add_fold("L_B_0", r0, r2, "F0", "F_B1", min_deg=-1.0, max_deg=1.0)

    b2 = builder.add_vertex(0.0, 2.0 * h, "V_B2")
    builder.add_facet("F_B2", [r2, b1, b2], role="branch_B")
    builder.add_fold("L_B_1", r2, b1, "F_B1", "F_B2", min_deg=-1.0, max_deg=1.0)

    b3 = builder.add_vertex(-s, 2.0 * h, "V_B3")
    builder.add_facet("F_B3", [b1, b2, b3], role="branch_B_terminal")
    builder.add_fold("L_B_2", b1, b2, "F_B2", "F_B3", min_deg=-1.0, max_deg=1.0)

    semantic = {
        "R0": r0, "R1": r1, "R2": r2,
        "A1": a1, "A2": a2, "A3": a3,
        "B1": b1, "B2": b2, "B3": b3,
        "A_tip_edge": builder.edge_id_for(a1, a3),
    }
    return builder, semantic


def _screen_config(cfg: dict[str, Any]) -> dict[str, Any]:
    return dict(cfg["generation"]["screen"])


def _assign_limits_and_truth(
    template: dict[str, Any], cfg: dict[str, Any], seed: int, *, rng_stream: int
) -> dict[str, float]:
    """Assign per-fold symmetric limits and seed-driven true angles."""
    gen = cfg["generation"]
    limit_range = gen["angle_limit_half_deg"]
    true_range = gen["true_angle_half_deg"]
    rng = np.random.default_rng(int(seed) + int(rng_stream))
    truth: dict[str, float] = {}
    for line in template["fold_lines"]:
        lid = str(line["id"])
        half_limit = float(rng.uniform(float(limit_range[0]), float(limit_range[1])))
        line["min_deg"] = _r9(-half_limit)
        line["max_deg"] = _r9(half_limit)
        magnitude = float(rng.uniform(float(true_range[0]), float(true_range[1])))
        sign = 1.0 if rng.integers(0, 2) == 1 else -1.0
        truth[lid] = _r9(sign * magnitude)
    return truth


def _make_occluders(cfg: dict[str, Any], screen: dict[str, Any], pose, vertex_a: str, vertex_b: str) -> list[dict[str, Any]]:
    occ_cfg = cfg["generation"]["occluder"]
    midpoint = (pose.vertex_positions[vertex_a] + pose.vertex_positions[vertex_b]) / 2.0
    view = ScreenView.from_dict(screen)
    uv_mid = view.project_uv(midpoint[None, :])[0]
    return [
        {
            "id": occ_cfg["pole_id"],
            "kind": "box",
            "material": "brushed_metal",
            "center_mm": [_r9(uv_mid[0]), _r9(uv_mid[1]), float(occ_cfg["pole_z_center_mm"])],
            "size_mm": [float(x) for x in occ_cfg["pole_size_mm"]],
        },
        {
            "id": occ_cfg["base_id"],
            "kind": "box",
            "material": "brushed_metal",
            "center_mm": [_r9(uv_mid[0]), _r9(uv_mid[1]), float(occ_cfg["base_z_center_mm"])],
            "size_mm": [float(x) for x in occ_cfg["base_size_mm"]],
        },
    ]


def _write_reference_mask(
    reference_dir: Path,
    name: str,
    topology,
    angles: dict[str, float],
    screen: dict[str, Any],
) -> dict[str, Any]:
    pose = forward_kinematics(topology, angles)
    view = ScreenView.from_dict(screen)
    triangles = projected_facet_triangles(topology, pose, view)
    mask = rasterize_manual(triangles, view.width_px, view.height_px)
    path = reference_dir / name
    write_pgm_mask(path, mask)
    return {
        "file": str(path.relative_to(reference_dir.parent.parent)),
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "foreground_pixel_count": int(mask.sum()),
    }


def generate_reachable(cfg: dict[str, Any], data_dir: Path, reference_dir: Path, seed: int) -> dict[str, Any]:
    builder, _semantic = build_template(cfg)
    template = builder.build()
    truth = _assign_limits_and_truth(template, cfg, seed, rng_stream=11)

    dataset: dict[str, Any] = {
        "schema": SCHEMA_VERSION,
        "seed": int(seed),
        "scenario": "reachable",
        "units": "mm",
        "coordinate_convention": "net plane z=0; fold angles in degrees about stored v0->v1 axis",
        **template,
        "targets": [
            {"id": "T_A_MID", "facet": "F_A1", "vertex": "V_A1", "position_mm": [0.0, 0.0, 0.0], "weight": 1.0},
            {"id": "T_A_2", "facet": "F_A2", "vertex": "V_A2", "position_mm": [0.0, 0.0, 0.0], "weight": 1.0},
            {"id": "T_A_TIP", "facet": "F_A3", "vertex": "V_A3", "position_mm": [0.0, 0.0, 0.0], "weight": 1.0},
            {"id": "T_B_MID", "facet": "F_B1", "vertex": "V_B1", "position_mm": [0.0, 0.0, 0.0], "weight": 1.0},
            {"id": "T_B_2", "facet": "F_B2", "vertex": "V_B2", "position_mm": [0.0, 0.0, 0.0], "weight": 1.0},
            {"id": "T_B_TIP", "facet": "F_B3", "vertex": "V_B3", "position_mm": [0.0, 0.0, 0.0], "weight": 1.0},
        ],
        "screen": _screen_config(cfg),
        "occluders": [],
        "solver": cfg["solver"],
        "edge_check": cfg["edge_check"],
        "ground_truth": {},
    }
    topology = build_topology(dataset)
    truth_pose = forward_kinematics(topology, truth)
    for target in dataset["targets"]:
        point = truth_pose.vertex_positions[str(target["vertex"])]
        target["position_mm"] = [_r9(float(point[0])), _r9(float(point[1])), _r9(float(point[2]))]

    all_points = np.stack(list(truth_pose.vertex_positions.values()))
    screen = fit_screen_center(_screen_config(cfg), all_points, padding_mm=12.0)
    dataset["screen"] = screen
    dataset["occluders"] = _make_occluders(cfg, screen, truth_pose, "V_A1", "V_A3")

    reference = _write_reference_mask(reference_dir, "reachable_shadow_mask.pgm", topology, truth, screen)
    pole_edge_id = builder.edge_id_for("V_A1", "V_A3")
    pole_id = cfg["generation"]["occluder"]["pole_id"]

    dataset["ground_truth"] = {
        "kind": "reachable_by_construction",
        "angles_deg": {lid: _r9(angle) for lid, angle in truth.items()},
        "edges_analytic_length_mm": {
            str(edge["id"]): _r9(float(edge["orig_length_mm"])) for edge in template["connection_edges"]
        },
        "targets": {
            target["id"]: {"reachable": True, "construction": "forward_kinematics_at_seed_truth_angles"}
            for target in dataset["targets"]
        },
        "expected_intersections": [],
        "expected_occlusion": [{"occluder_id": pole_id, "edge_id": pole_edge_id}],
        "reference_shadow": reference,
    }

    tune_cfg = cfg["generation"]["tune"]
    delta = float(tune_cfg["delta_deg"])
    tuned_angles = dict(truth)
    tuned_angles[str(tune_cfg["joint_id"])] = _r9(tuned_angles[str(tune_cfg["joint_id"])] + delta)
    tuned_pose = forward_kinematics(topology, tuned_angles)
    tuned_position = tuned_pose.vertex_positions["V_A3"]
    tune_override = {
        "schema": SCHEMA_VERSION,
        "seed": int(seed),
        "target_id": str(tune_cfg["target_id"]),
        "new_position_mm": [
            _r9(float(tuned_position[0])),
            _r9(float(tuned_position[1])),
            _r9(float(tuned_position[2])),
        ],
        "delta_joint_id": str(tune_cfg["joint_id"]),
        "delta_deg": _r9(delta),
        "expected_ancestor_fold_ids": topology.facet_ancestors["F_A3"],
        "base_angles_deg": {lid: _r9(angle) for lid, angle in truth.items()},
        "tuned_angles_deg": {lid: _r9(angle) for lid, angle in tuned_angles.items()},
        "note": "Deterministic designer micro-adjustment of T_A_TIP; only F_A3 ancestors are re-solved locally.",
    }

    dump_json(data_dir / "sample_reachable.json", dataset)
    dump_json(data_dir / "tune_override.json", tune_override)
    return dataset


# ---------------------------------------------------------------------------
# Deliberately unreachable craft sample
# ---------------------------------------------------------------------------

def _craft_base_truth(cfg: dict[str, Any], template: dict[str, Any], seed: int) -> dict[str, float]:
    unc = cfg["generation"]["unreachable"]
    rng = np.random.default_rng(int(seed) + 211)
    truth: dict[str, float] = {}
    low, high = cfg["generation"]["true_angle_half_deg"]
    for line in template["fold_lines"]:
        lid = str(line["id"])
        magnitude = float(rng.uniform(float(low) * float(unc["other_angle_scale"]),
                                      float(high) * float(unc["other_angle_scale"])))
        sign = 1.0 if rng.integers(0, 2) == 1 else -1.0
        truth[lid] = _r9(sign * magnitude)
    return truth


def _craft_candidates(cfg: dict[str, Any], template: dict[str, Any], seed: int) -> list[dict[str, Any]]:
    unc = cfg["generation"]["unreachable"]
    base_truth = _craft_base_truth(cfg, template, seed)
    probe_dataset = {
        **template,
        "targets": [],
        "screen": _screen_config(cfg),
        "root_facet": "F0",
    }
    topology = build_topology(probe_dataset)

    push_pairs = [tuple(unc["push_joints"]), ("L_A_2", "L_B_2"), ("L_A_1", "L_B_1")]
    limits = [float(value) for value in unc.get("limit_search_deg", [unc["limit_deg"]])]
    sign_combos = [tuple(pair) for pair in unc["search_signs"]]
    min_depth = float(unc["min_collision_depth_mm"])
    margin = float(unc.get("required_margin_deg", 22.0))
    required_floor = float(unc.get("required_angle_deg", 118.0))

    candidates: list[dict[str, Any]] = []
    search_order = 0
    for pair in push_pairs:
        for limit in limits:
            for signs in sign_combos:
                boundary_angles = dict(base_truth)
                boundary_angles[pair[0]] = _r9(signs[0] * limit)
                boundary_angles[pair[1]] = _r9(signs[1] * limit)
                pose = forward_kinematics(topology, boundary_angles)
                collision_report = detect_intersections(topology, pose)
                strong = [
                    item for item in collision_report["intersections"]
                    if item["penetration_depth_mm"] >= min_depth
                ]
                if strong:
                    required = max(required_floor, limit + margin)
                    requested_angles = dict(base_truth)
                    requested_angles[pair[0]] = _r9(signs[0] * required)
                    requested_angles[pair[1]] = _r9(signs[1] * required)
                    candidates.append(
                        {
                            "search_order": search_order,
                            "push_pair": [pair[0], pair[1]],
                            "limit_deg": float(limit),
                            "signs": [float(signs[0]), float(signs[1])],
                            "required_angle_deg": float(required),
                            "base_truth": dict(base_truth),
                            "requested_angles": requested_angles,
                            "boundary_angles": boundary_angles,
                            "design_collisions": strong,
                        }
                    )
                search_order += 1

    def rank(candidate: dict[str, Any]) -> tuple[Any, ...]:
        pair_ids = {item["pair_id"] for item in candidate["design_collisions"]}
        terminal = 0 if "F_A3__F_B3" in pair_ids else 1
        max_depth = max(item["penetration_depth_mm"] for item in candidate["design_collisions"])
        return (terminal, -max_depth, candidate["search_order"])

    candidates.sort(key=rank)
    return candidates


def _assign_unreachable_limits(
    template: dict[str, Any], cfg: dict[str, Any], seed: int, push_pair: list[str], limit: float
) -> None:
    rng = np.random.default_rng(int(seed) + 313)
    low, high = cfg["generation"]["angle_limit_half_deg"]
    for line in template["fold_lines"]:
        lid = str(line["id"])
        if lid in push_pair:
            line["min_deg"] = _r9(-limit)
            line["max_deg"] = _r9(limit)
        else:
            half = float(rng.uniform(float(low), float(high)))
            line["min_deg"] = _r9(-half)
            line["max_deg"] = _r9(half)


_UNREACHABLE_TARGET_SPECS = [
    ("T_A_MID", "F_A1", "V_A1"),
    ("T_A_2", "F_A2", "V_A2"),
    ("T_A_TIP", "F_A3", "V_A3"),
    ("T_B_MID", "F_B1", "V_B1"),
    ("T_B_2", "F_B2", "V_B2"),
    ("T_B_TIP", "F_B3", "V_B3"),
]


def _assemble_unreachable_dataset(
    cfg: dict[str, Any], template: dict[str, Any], seed: int, candidate: dict[str, Any]
) -> dict[str, Any]:
    _assign_unreachable_limits(
        template, cfg, seed, candidate["push_pair"], float(candidate["limit_deg"])
    )
    dataset: dict[str, Any] = {
        "schema": SCHEMA_VERSION,
        "seed": int(seed),
        "scenario": "unreachable",
        "units": "mm",
        "coordinate_convention": "net plane z=0; fold angles in degrees about stored v0->v1 axis",
        **template,
        "targets": [
            {"id": tid, "facet": fid, "vertex": vid, "position_mm": [0.0, 0.0, 0.0], "weight": 1.0}
            for tid, fid, vid in _UNREACHABLE_TARGET_SPECS
        ],
        "screen": _screen_config(cfg),
        "occluders": [],
        "solver": cfg["solver"],
        "edge_check": cfg["edge_check"],
        "ground_truth": {},
    }
    topology = build_topology(dataset)
    intended_pose = forward_kinematics(topology, candidate["requested_angles"])
    for target in dataset["targets"]:
        point = intended_pose.vertex_positions[str(target["vertex"])]
        target["position_mm"] = [_r9(float(point[0])), _r9(float(point[1])), _r9(float(point[2]))]

    all_points = np.stack(list(intended_pose.vertex_positions.values()))
    screen = fit_screen_center(_screen_config(cfg), all_points, padding_mm=12.0)
    dataset["screen"] = screen

    boundary_pose = forward_kinematics(topology, candidate["boundary_angles"])
    dataset["occluders"] = _make_occluders(cfg, screen, boundary_pose, "V_A1", "V_A3")
    return dataset


def generate_unreachable(cfg: dict[str, Any], data_dir: Path, reference_dir: Path, seed: int) -> dict[str, Any]:
    builder, _ = build_template(cfg)
    template = builder.build()
    candidates = _craft_candidates(cfg, template, seed)
    if not candidates:
        raise RuntimeError("unreachable craft search found no penetrating boundary pose")

    chosen: dict[str, Any] | None = None
    dataset: dict[str, Any] | None = None
    solved_collision_report: dict[str, Any] | None = None
    craft_solution = None
    solver_tol = float(cfg["solver"]["tol_distance_mm"])

    for candidate in candidates[:12]:
        # Fresh template state for every validation attempt.
        attempt_builder, _ = build_template(cfg)
        attempt_template = attempt_builder.build()
        attempt_dataset = _assemble_unreachable_dataset(cfg, attempt_template, seed, candidate)
        topology = build_topology(attempt_dataset)
        solution = solve_fold_angles(topology, attempt_dataset["targets"], cfg["solver"])
        pose = forward_kinematics(topology, solution.angles_deg)
        collision_report = detect_intersections(topology, pose)

        design_ids = {item["pair_id"] for item in candidate["design_collisions"]}
        solved_ids = {item["pair_id"] for item in collision_report["intersections"]}
        record_by_id = {joint["fold_line_id"]: joint for joint in solution.joint_records}
        push_clamped = all(
            record_by_id[lid]["clamp_count"] > 0 for lid in candidate["push_pair"]
        )
        residual_by_target = {item["target_id"]: item["distance_error_mm"] for item in solution.target_errors}
        tips_unreachable = (
            residual_by_target["T_A_TIP"] > solver_tol
            and residual_by_target["T_B_TIP"] > solver_tol
        )
        if design_ids.issubset(solved_ids) and push_clamped and tips_unreachable:
            chosen = candidate
            dataset = attempt_dataset
            template = attempt_template
            solved_collision_report = collision_report
            craft_solution = solution
            break

    if chosen is None or dataset is None or solved_collision_report is None or craft_solution is None:
        raise RuntimeError(
            "no craft candidate survived solver validation; "
            f"tried {min(12, len(candidates))} ranked candidates"
        )

    topology = build_topology(dataset)
    intended_ref = _write_reference_mask(
        reference_dir, "unreachable_intended_mask.pgm", topology, chosen["requested_angles"], dataset["screen"]
    )
    clamped_ref = _write_reference_mask(
        reference_dir, "unreachable_clamped_design_mask.pgm", topology, chosen["boundary_angles"], dataset["screen"]
    )

    dataset["ground_truth"] = {
        "kind": "crafted_unreachable",
        "reachable": False,
        "push_joint_ids": chosen["push_pair"],
        "crafted_limit_deg": chosen["limit_deg"],
        "required_angle_deg": chosen["required_angle_deg"],
        "signs": chosen["signs"],
        "search_order": chosen["search_order"],
        "requested_angles_deg": {lid: _r9(a) for lid, a in chosen["requested_angles"].items()},
        "clamped_design_angles_deg": {lid: _r9(a) for lid, a in chosen["boundary_angles"].items()},
        "targets": {tid: {"reachable": False, "reason": "target generated from angles outside joint limits"}
                    for tid, _, _ in _UNREACHABLE_TARGET_SPECS},
        "edges_analytic_length_mm": {
            str(edge["id"]): _r9(float(edge["orig_length_mm"])) for edge in template["connection_edges"]
        },
        "design_expected_intersections": [
            {
                "pair_id": item["pair_id"],
                "triangle_a": item["triangle_a"],
                "triangle_b": item["triangle_b"],
                "penetration_depth_mm": _r9(item["penetration_depth_mm"]),
                "depth_kind": item["depth_kind"],
            }
            for item in chosen["design_collisions"]
        ],
        "expected_solved_intersections": solved_collision_report["intersections"],
        "craft_solver_summary": {
            "converged": craft_solution.converged,
            "stop_reason": craft_solution.stop_reason,
            "sweeps": craft_solution.sweeps,
            "max_target_error_mm": craft_solution.max_error_mm,
            "clamp_counts": {
                joint["fold_line_id"]: joint["clamp_count"] for joint in craft_solution.joint_records
            },
            "final_angles_deg": {lid: _r9(a) for lid, a in craft_solution.angles_deg.items()},
        },
        "reference_shadow_intended": intended_ref,
        "reference_shadow_clamped_design": clamped_ref,
    }

    dump_json(data_dir / "sample_unreachable.json", dataset)
    return dataset


def build_invalid_sample(cfg: dict[str, Any], valid_reachable: dict[str, Any]) -> dict[str, Any]:
    """A schema-invalid dataset carrying deliberate, coded defects."""
    bad = copy.deepcopy(valid_reachable)
    bad["scenario"] = "invalid_fixture"
    bad["ground_truth"] = {"purpose": "requirement-1 validation rejection fixture"}

    duplicate = copy.deepcopy(bad["fold_lines"][0])
    duplicate["min_deg"] = 10.0
    duplicate["max_deg"] = -10.0
    bad["fold_lines"].append(duplicate)

    for line in bad["fold_lines"]:
        if line["id"] == "L_B_2":
            line["min_deg"] = 25.0
            line["max_deg"] = 25.0

    ghost_edge = copy.deepcopy(bad["connection_edges"][0])
    ghost_edge["id"] = "E_GHOST_FACET"
    ghost_edge["facets"] = [99, "F_GHOST"]
    bad["connection_edges"].append(ghost_edge)

    bad["fold_lines"][1]["v1"] = "V_DOES_NOT_EXIST"

    dup_edge = copy.deepcopy(bad["connection_edges"][0])
    dup_edge["id"] = bad["connection_edges"][0]["id"]
    bad["connection_edges"].append(dup_edge)

    return bad


def build_chain_conflict_sample(valid_reachable: dict[str, Any]) -> dict[str, Any]:
    """Schema-valid but topology-inconsistent fold/facet index fixture."""
    conflict = copy.deepcopy(valid_reachable)
    conflict["scenario"] = "chain_conflict_fixture"
    conflict["ground_truth"] = {"purpose": "requirement-2 chain consistency fixture"}
    for line in conflict["fold_lines"]:
        if line["id"] == "L_A_0":
            line["facet_b"] = "F_B1"
    return conflict


def generate_all(cfg: dict[str, Any], project_root: Path) -> dict[str, Any]:
    seed = int(cfg.get("seed", DEFAULT_SEED))
    data_dir = project_root / cfg["paths"].get("data_dir", "data")
    reference_dir = project_root / cfg["paths"].get("reference_dir", "data/reference")
    data_dir.mkdir(parents=True, exist_ok=True)
    reference_dir.mkdir(parents=True, exist_ok=True)

    reachable = generate_reachable(cfg, data_dir, reference_dir, seed)
    unreachable = generate_unreachable(cfg, data_dir, reference_dir, seed)
    invalid = build_invalid_sample(cfg, reachable)
    chain_conflict = build_chain_conflict_sample(reachable)

    dump_json(data_dir / "sample_invalid.json", invalid)
    dump_json(data_dir / "sample_chain_conflict.json", chain_conflict)

    manifest: dict[str, Any] = {"seed": seed, "files": {}}
    for path in sorted(data_dir.rglob("*")):
        if path.is_file() and path.name != "generation_manifest.json":
            relative = str(path.relative_to(project_root))
            manifest["files"][relative] = sha256_bytes(path.read_bytes())
    dump_json(data_dir / "generation_manifest.json", manifest)
    return {"reachable": reachable, "unreachable": unreachable, "manifest": manifest}
