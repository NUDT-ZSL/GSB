"""End-to-end analysis and embedded-truth verification."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any, Iterable

from .evidence import (
    EvidenceGraph,
    build_evidence_graph,
    course_chain_analysis,
    diagnose_checkpoint,
    replay_track,
    shortest_paths,
    verify_truths,
)
from .model import Dataset, Point, points_to_lists
from .visibility import (
    RayVisibility,
    ScanVisibility,
    compare_visibility,
    ray_visibility,
    scan_visibility,
)


def visibility_fingerprint(points: Iterable[Point]) -> str:
    payload = json.dumps(points_to_lists(points), separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:20]


@dataclass
class AnalysisSnapshot:
    dataset: Dataset
    ray_results: dict[int, RayVisibility]
    scan_results: dict[int, ScanVisibility]
    comparisons: dict[int, dict[str, Any]]
    graph: EvidenceGraph
    paths: dict[int, dict[str, Any]]
    reachability: dict[str, Any]
    replay: dict[str, Any]
    diagnoses: dict[int, dict[str, Any]]
    truth_verification: dict[str, Any]
    visibility_truth_verification: dict[str, Any]

    def checkpoint_summary(self, cid: int) -> dict[str, Any]:
        cp = self.dataset.checkpoint(cid)
        ray = self.ray_results[cid]
        scan = self.scan_results[cid]
        return {
            "id": cid,
            "name": cp.name,
            "position": [cp.x, cp.y],
            "radius": cp.radius,
            "description": cp.description,
            "ray_visible_count": len(ray.visible),
            "ray_blocked_count": len(ray.blocked),
            "scan_visible_count": len(scan.visible),
            "scan_blocked_count": len(scan.blocked),
            "visible_fingerprint": visibility_fingerprint(ray.visible),
            "visibility_difference_count": self.comparisons[cid][
                "difference_count"
            ],
            "outgoing_edges": self.graph.adjacency.get(cid, []),
            "reachability": self.reachability["per_checkpoint"][cid],
            "diagnosis": self.diagnoses[cid],
        }

    def to_dict(self, include_cells: bool = True) -> dict[str, Any]:
        return {
            "seed": self.dataset.seed,
            "scan_parameters": {
                "angle_step_deg": next(iter(self.scan_results.values())).angle_step_deg
                if self.scan_results
                else self.dataset.scan_angle_step_deg,
                "radial_step": next(iter(self.scan_results.values())).radial_step
                if self.scan_results
                else self.dataset.scan_radial_step,
            },
            "visibility": {
                str(cid): {
                    "ray": self.ray_results[cid].to_dict(
                        include_targets=include_cells,
                        max_blocked=None if include_cells else 50,
                    ),
                    "scan": self.scan_results[cid].to_dict(
                        include_steps=include_cells,
                        include_targets=include_cells,
                        max_blocked=None if include_cells else 50,
                    ),
                    "comparison": self.comparisons[cid],
                }
                for cid in self.dataset.course_order
            },
            "evidence_graph": self.graph.to_dict(),
            "reachability": self.reachability,
            "track_replay": self.replay,
            "attribution": {
                str(cid): self.diagnoses[cid]
                for cid in self.dataset.course_order
            },
            "truth_verification": self.truth_verification,
            "visibility_truth_verification": self.visibility_truth_verification,
        }


def terrain_report(dataset: Dataset) -> dict[str, Any]:
    terrain = dataset.terrain
    adjacency = terrain.contour_adjacency()
    contour_cells = {
        (int(key.split(",")[0]), int(key.split(",")[1])): value
        for key, value in adjacency.items()
    }
    checkpoints = [
        {
            **cp.to_dict(),
            "in_bounds": terrain.in_bounds(cp.x, cp.y),
            "cell": (
                terrain.cell(cp.x, cp.y).to_dict()
                if terrain.in_bounds(cp.x, cp.y)
                else None
            ),
        }
        for cp in dataset.checkpoints
    ]
    return {
        "terrain": {
            "width": terrain.width,
            "height": terrain.height,
            "contour_interval": terrain.contour_interval,
            "cell_count": terrain.width * terrain.height,
            "ridge_cell_count": sum(
                1
                for row in terrain.cells
                for cell in row
                if not cell.passable
            ),
        },
        "passability_table": terrain.passability_table(),
        "contour_cells": points_to_lists(contour_cells),
        "contour_adjacency": adjacency,
        "contour_component_count": len(terrain.contour_components()),
        "checkpoints": checkpoints,
        "start": {
            **dataset.start.to_dict(),
            "in_bounds": terrain.in_bounds(dataset.start.x, dataset.start.y),
        },
        "course_order": list(dataset.course_order),
    }


def compute_all_visibility(
    dataset: Dataset,
    angle_step_deg: float | None = None,
    radial_step: float | None = None,
) -> tuple[
    dict[int, RayVisibility],
    dict[int, ScanVisibility],
    dict[int, dict[str, Any]],
]:
    angle_step = (
        dataset.scan_angle_step_deg if angle_step_deg is None else angle_step_deg
    )
    radial = dataset.scan_radial_step if radial_step is None else radial_step
    nodes = [(0, dataset.start)] + [
        (cp.id, cp) for cp in dataset.checkpoints
    ]
    ray_results: dict[int, RayVisibility] = {}
    scan_results: dict[int, ScanVisibility] = {}
    for node_id, cp in nodes:
        ray_results[node_id] = ray_visibility(
            dataset.terrain,
            node_id,
            cp.position,
            cp.radius,
            dataset.observer_height,
        )
        scan_results[node_id] = scan_visibility(
            dataset.terrain,
            node_id,
            cp.position,
            cp.radius,
            angle_step,
            radial,
            dataset.observer_height,
        )
    comparisons = {
        cid: compare_visibility(ray_results[cid], scan_results[cid])
        for cid in dataset.course_order
    }
    return ray_results, scan_results, comparisons


def verify_visibility_truth(
    dataset: Dataset, ray_results: dict[int, RayVisibility]
) -> dict[str, Any]:
    if not dataset.visibility_truth:
        return {
            "ok": False,
            "reason": "数据集未内嵌 visibility_truth",
            "results": [],
        }
    results: list[dict[str, Any]] = []
    all_ok = True
    for cid in dataset.course_order:
        key = str(cid)
        truth = dataset.visibility_truth.get(key)
        if not truth:
            all_ok = False
            results.append(
                {
                    "checkpoint": cid,
                    "ok": False,
                    "reason": "缺少该检查点内嵌视域真值",
                }
            )
            continue
        ray = ray_results[cid]
        actual_count = len(ray.visible)
        actual_fingerprint = visibility_fingerprint(ray.visible)
        expected_count = truth.get("visible_count")
        expected_fingerprint = truth.get("fingerprint")
        checks: dict[str, bool] = {
            "visible_count": expected_count == actual_count,
            "fingerprint": expected_fingerprint == actual_fingerprint,
        }
        must_see = [tuple(point) for point in truth.get("must_see", [])]
        must_not_see = [tuple(point) for point in truth.get("must_not_see", [])]
        checks["must_see"] = all(point in ray.visible for point in must_see)
        checks["must_not_see"] = all(
            point not in ray.visible for point in must_not_see
        )
        ok = all(checks.values())
        all_ok = all_ok and ok
        results.append(
            {
                "checkpoint": cid,
                "ok": ok,
                "checks": checks,
                "expected_visible_count": expected_count,
                "actual_visible_count": actual_count,
                "expected_fingerprint": expected_fingerprint,
                "actual_fingerprint": actual_fingerprint,
                "must_see": points_to_lists(must_see),
                "must_not_see": points_to_lists(must_not_see),
            }
        )
    return {"ok": all_ok, "results": results}


def analyze(
    dataset: Dataset,
    angle_step_deg: float | None = None,
    radial_step: float | None = None,
    include_truth_verification: bool = True,
) -> AnalysisSnapshot:
    ray_results, scan_results, comparisons = compute_all_visibility(
        dataset, angle_step_deg=angle_step_deg, radial_step=radial_step
    )
    graph = build_evidence_graph(dataset, ray_results, scan_results)
    paths = shortest_paths(dataset, graph)
    chain = course_chain_analysis(dataset, graph, paths)
    per_reachability: dict[int, dict[str, Any]] = {}
    for cid in dataset.course_order:
        per_reachability[cid] = {
            "graph_reachable": paths[cid]["reachable"],
            "shortest_visibility_path": paths[cid],
            "course_reachable": chain["per_checkpoint"][cid]["course_reachable"],
            "course_chain": chain["per_checkpoint"][cid]["course_chain"],
            "broken_at": chain["per_checkpoint"][cid]["broken_at"],
        }
    reachability = {
        "shortest_legal_punch_sequence": chain[
            "shortest_legal_punch_sequence"
        ],
        "sequence_label": chain["sequence_label"],
        "sequence_break": chain["sequence_break"],
        "per_checkpoint": per_reachability,
    }
    replay = replay_track(dataset)
    diagnoses = {
        cid: diagnose_checkpoint(dataset, cid, graph, reachability, replay)
        for cid in dataset.course_order
    }
    if include_truth_verification:
        truth_verification = verify_truths(dataset, diagnoses, comparisons)
        visibility_truth_verification = verify_visibility_truth(
            dataset, ray_results
        )
    else:
        truth_verification = {"ok": False, "skipped": True, "cases": []}
        visibility_truth_verification = {
            "ok": False,
            "skipped": True,
            "results": [],
        }
    return AnalysisSnapshot(
        dataset=dataset,
        ray_results=ray_results,
        scan_results=scan_results,
        comparisons=comparisons,
        graph=graph,
        paths=paths,
        reachability=reachability,
        replay=replay,
        diagnoses=diagnoses,
        truth_verification=truth_verification,
        visibility_truth_verification=visibility_truth_verification,
    )
