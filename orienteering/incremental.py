"""Revision application, dependency closure and incremental/full comparison."""

from __future__ import annotations

import copy
import math
from dataclasses import dataclass, field
from typing import Any

from .analysis import (
    AnalysisSnapshot,
    analyze,
    visibility_fingerprint,
)
from .evidence import (
    build_evidence_graph,
    course_chain_analysis,
    diagnose_checkpoint,
    replay_track,
    shortest_paths,
    verify_truths,
)
from .model import Cell, Dataset, Point
from .visibility import compare_visibility, ray_visibility, scan_visibility


@dataclass(frozen=True)
class TerrainChange:
    x: int
    y: int
    elevation: int | None = None
    passable: bool | None = None
    contour: bool | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"x": self.x, "y": self.y}
        if self.elevation is not None:
            data["elevation"] = self.elevation
        if self.passable is not None:
            data["passable"] = self.passable
        if self.contour is not None:
            data["contour"] = self.contour
        return data


@dataclass
class RevisionSpec:
    checkpoint_id: int | None = None
    x: int | None = None
    y: int | None = None
    radius: int | None = None
    terrain_changes: list[TerrainChange] = field(default_factory=list)

    def changed(self) -> bool:
        return (
            self.x is not None
            or self.y is not None
            or self.radius is not None
            or bool(self.terrain_changes)
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "checkpoint_id": self.checkpoint_id,
            "x": self.x,
            "y": self.y,
            "radius": self.radius,
            "terrain_changes": [
                change.to_dict() for change in self.terrain_changes
            ],
        }


def apply_revision(dataset: Dataset, revision: RevisionSpec) -> Dataset:
    if (revision.x is not None or revision.y is not None or revision.radius is not None) and revision.checkpoint_id is None:
        raise ValueError("checkpoint coordinate/radius revision requires checkpoint_id")
    revised = copy.deepcopy(dataset)
    if revision.checkpoint_id is not None:
        cp = revised.checkpoint(revision.checkpoint_id)
        if revision.x is not None:
            cp.x = revision.x
        if revision.y is not None:
            cp.y = revision.y
        if revision.radius is not None:
            cp.radius = revision.radius
    for change in revision.terrain_changes:
        if not revised.terrain.in_bounds(change.x, change.y):
            raise ValueError(
                f"terrain revision ({change.x},{change.y}) is outside the grid"
            )
        cell = revised.terrain.cell(change.x, change.y)
        elevation = (
            change.elevation if change.elevation is not None else cell.elevation
        )
        passable = (
            change.passable if change.passable is not None else cell.passable
        )
        contour = (
            change.contour
            if change.contour is not None
            else elevation % revised.terrain.contour_interval == 0
        )
        revised.terrain.cells[change.y][change.x] = Cell(
            elevation=elevation, passable=passable, contour=contour
        )
    revised.validate()
    revision_dict = revision.to_dict()
    revised.metadata = dict(revised.metadata)
    revised.metadata["revision"] = revision_dict
    return revised


def _disk_touches_cell(
    center: Point, radius: float, cell: Point
) -> bool:
    # Distance from cell centre to the closest point on the radius disk. The
    # conservative grid-cell half diagonal keeps corner touches in the closure.
    return math.hypot(center[0] - cell[0], center[1] - cell[1]) <= radius + 0.75


def dependency_closure(
    before: Dataset,
    after: Dataset,
    revision: RevisionSpec,
) -> dict[str, Any]:
    changed_points = [(change.x, change.y) for change in revision.terrain_changes]
    moved_ids = (
        [revision.checkpoint_id]
        if revision.checkpoint_id is not None
        and (
            revision.x is not None
            or revision.y is not None
            or revision.radius is not None
        )
        else []
    )
    terrain_affected: list[int] = []
    for cid in after.course_order:
        cp = after.checkpoint(cid)
        if cid in moved_ids or any(
            _disk_touches_cell(cp.position, cp.radius, point)
            for point in changed_points
        ):
            terrain_affected.append(cid)
    start_affected = bool(changed_points) and any(
        _disk_touches_cell(after.start.position, after.start.radius, point)
        for point in changed_points
    )

    visibility_recompute = set(terrain_affected)
    if start_affected:
        visibility_recompute.add(0)
    if moved_ids:
        visibility_recompute.update(moved_ids)

    reachability_affected: set[int] = set()
    if start_affected:
        reachability_affected.update(after.course_order)
    if terrain_affected:
        earliest = min(after.course_order.index(cid) for cid in terrain_affected)
        reachability_affected.update(after.course_order[earliest:])
    if moved_ids:
        earliest = min(after.course_order.index(cid) for cid in moved_ids)
        reachability_affected.update(after.course_order[earliest:])
        # An incoming edge to a moved node may change, so its predecessor's
        # edge can affect everything from the moved node onward. No predecessor
        # visibility recomputation is required because its visible grid set is
        # terrain-only and the target coordinate is checked at edge build time.

    return {
        "revision": revision.to_dict(),
        "changed_terrain_cells": [list(point) for point in changed_points],
        "moved_checkpoints": moved_ids,
        "start_visibility_affected": start_affected,
        "visibility_recompute": sorted(visibility_recompute),
        "reachability_closure": sorted(
            reachability_affected, key=after.course_order.index
        ),
        "closure_rule": (
            "地形变动取视域圆盘相交的检查点；检查点移动取自身；"
            "可达性闭包再向后继节点传播"
        ),
    }


def incremental_reanalyze(
    old: AnalysisSnapshot,
    revised: Dataset,
    closure: dict[str, Any],
    angle_step_deg: float | None = None,
    radial_step: float | None = None,
) -> AnalysisSnapshot:
    angle_step = (
        old.dataset.scan_angle_step_deg if angle_step_deg is None else angle_step_deg
    )
    radial = (
        old.dataset.scan_radial_step if radial_step is None else radial_step
    )
    ray_results = dict(old.ray_results)
    scan_results = dict(old.scan_results)
    comparisons = dict(old.comparisons)
    cp_map = revised.checkpoint_map()
    for node_id in closure["visibility_recompute"]:
        cp = revised.start if node_id == 0 else cp_map[node_id]
        ray_results[node_id] = ray_visibility(
            revised.terrain,
            node_id,
            cp.position,
            cp.radius,
            revised.observer_height,
        )
        scan_results[node_id] = scan_visibility(
            revised.terrain,
            node_id,
            cp.position,
            cp.radius,
            angle_step,
            radial,
            revised.observer_height,
        )
        if node_id != 0:
            comparisons[node_id] = compare_visibility(
                ray_results[node_id], scan_results[node_id]
            )

    graph = build_evidence_graph(revised, ray_results, scan_results)
    paths = shortest_paths(revised, graph)
    chain = course_chain_analysis(revised, graph, paths)
    per_reachability: dict[int, dict[str, Any]] = {}
    for cid in revised.course_order:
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
    replay = replay_track(revised)
    diagnoses = {
        cid: diagnose_checkpoint(revised, cid, graph, reachability, replay)
        for cid in revised.course_order
    }
    truth_verification = verify_truths(revised, diagnoses, comparisons)
    visibility_truth_verification = {
        "ok": False,
        "skipped": True,
        "reason": "修订后的内嵌原真值不用于增量等价性判定",
        "results": [],
    }
    return AnalysisSnapshot(
        dataset=revised,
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


def _blocked_signature(result: Any) -> dict[str, Any]:
    return {
        f"{target[0]},{target[1]}": {
            "source": list(blocker.source) if blocker.source else None,
            "kind": blocker.kind,
        }
        for target, blocker in sorted(result.blocked.items())
    }


def compare_snapshots(
    incremental: AnalysisSnapshot, full: AnalysisSnapshot
) -> dict[str, Any]:
    differences: list[dict[str, Any]] = []
    for cid in full.dataset.course_order:
        inc_ray = incremental.ray_results[cid]
        full_ray = full.ray_results[cid]
        inc_scan = incremental.scan_results[cid]
        full_scan = full.scan_results[cid]
        inc_edges = sorted(incremental.graph.adjacency.get(cid, []))
        full_edges = sorted(full.graph.adjacency.get(cid, []))
        inc_reach = incremental.reachability["per_checkpoint"][cid]
        full_reach = full.reachability["per_checkpoint"][cid]
        checks = {
            "ray_visible": inc_ray.visible == full_ray.visible,
            "ray_visible_fingerprint": visibility_fingerprint(inc_ray.visible)
            == visibility_fingerprint(full_ray.visible),
            "ray_blockers": _blocked_signature(inc_ray)
            == _blocked_signature(full_ray),
            "scan_visible": inc_scan.visible == full_scan.visible,
            "scan_blockers": _blocked_signature(inc_scan)
            == _blocked_signature(full_scan),
            "outgoing_edges": inc_edges == full_edges,
            "reachable_order": inc_reach == full_reach,
        }
        if not all(checks.values()):
            differences.append(
                {
                    "checkpoint": cid,
                    "failed_checks": [
                        name for name, ok in checks.items() if not ok
                    ],
                    "incremental_summary": {
                        "ray_visible_count": len(inc_ray.visible),
                        "scan_visible_count": len(inc_scan.visible),
                        "outgoing_edges": inc_edges,
                        "reachability": inc_reach,
                    },
                    "full_summary": {
                        "ray_visible_count": len(full_ray.visible),
                        "scan_visible_count": len(full_scan.visible),
                        "outgoing_edges": full_edges,
                        "reachability": full_reach,
                    },
                }
            )
    graph_edges_equal = [
        (
            edge.source_id,
            edge.target_id,
            edge.ray_visible,
            edge.scan_visible,
        )
        for edge in incremental.graph.edges
    ] == [
        (
            edge.source_id,
            edge.target_id,
            edge.ray_visible,
            edge.scan_visible,
        )
        for edge in full.graph.edges
    ]
    broken_edges_equal = [
        (
            edge.source_id,
            edge.target_id,
            edge.ray_visible,
            edge.scan_visible,
            edge.blocker.source if edge.blocker else None,
            edge.blocker.kind if edge.blocker else None,
        )
        for edge in incremental.graph.broken_edges
    ] == [
        (
            edge.source_id,
            edge.target_id,
            edge.ray_visible,
            edge.scan_visible,
            edge.blocker.source if edge.blocker else None,
            edge.blocker.kind if edge.blocker else None,
        )
        for edge in full.graph.broken_edges
    ]
    sequence_equal = (
        incremental.reachability["shortest_legal_punch_sequence"]
        == full.reachability["shortest_legal_punch_sequence"]
    )
    if not graph_edges_equal:
        differences.append(
            {
                "checkpoint": "graph",
                "failed_checks": ["graph_edges"],
            }
        )
    if not broken_edges_equal:
        differences.append(
            {
                "checkpoint": "graph",
                "failed_checks": ["broken_planned_edges"],
            }
        )
    if not sequence_equal:
        differences.append(
            {
                "checkpoint": "sequence",
                "failed_checks": ["shortest_legal_punch_sequence"],
            }
        )
    return {
        "equal": not differences,
        "difference_count": len(differences),
        "differences": differences,
        "checked_checkpoints": list(full.dataset.course_order),
        "checked_fields": [
            "ray_visible",
            "ray_blockers",
            "scan_visible",
            "scan_blockers",
            "outgoing_edges",
            "reachability_order",
            "graph_edges",
            "broken_planned_edges",
            "shortest_legal_punch_sequence",
        ],
        "difference_set": [] if not differences else differences,
    }


def revise_and_compare(
    dataset: Dataset,
    revision: RevisionSpec,
    old_analysis: AnalysisSnapshot | None = None,
    angle_step_deg: float | None = None,
    radial_step: float | None = None,
) -> dict[str, Any]:
    old = old_analysis or analyze(
        dataset,
        angle_step_deg=angle_step_deg,
        radial_step=radial_step,
        include_truth_verification=False,
    )
    revised = apply_revision(dataset, revision)
    closure = dependency_closure(dataset, revised, revision)
    incremental = incremental_reanalyze(
        old,
        revised,
        closure,
        angle_step_deg=angle_step_deg,
        radial_step=radial_step,
    )
    full = analyze(
        revised,
        angle_step_deg=angle_step_deg,
        radial_step=radial_step,
        include_truth_verification=False,
    )
    comparison = compare_snapshots(incremental, full)
    return {
        "revision": revision.to_dict(),
        "dependency_closure": closure,
        "comparison": comparison,
        "incremental": incremental,
        "full": full,
        "revised_dataset": revised,
    }
