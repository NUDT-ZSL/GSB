"""Facet adjacency graph and the fold-line joint chain.

The net is expected to be a tree of triangular facets connected by crease
fold lines.  Each fold line receives exactly one position in the traversal
chain, and every facet gets an ordered list of ancestor fold lines from the
root facet.  Any index/chain inconsistency raises :class:`TopologyError`
with concrete facet and fold-line identifiers instead of being dropped.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .schema import resolve_facet_ref


class TopologyError(RuntimeError):
    def __init__(self, errors: list[dict[str, Any]]):
        self.errors = errors
        super().__init__(f"topology construction failed with {len(errors)} conflict(s)")

    def to_dict(self) -> dict[str, Any]:
        return {"ok": False, "error_count": len(self.errors), "errors": self.errors}


@dataclass
class FoldJoint:
    chain_index: int
    fold_id: str
    edge_id: str
    parent_index: int
    child_index: int
    parent_facet_id: str
    child_facet_id: str
    axis_v0: str
    axis_v1: str
    axis_point: np.ndarray  # 3D net coordinate of v0
    axis_dir: np.ndarray     # unit direction v0 -> v1 in net plane
    min_deg: float
    max_deg: float
    raw: dict[str, Any] = field(repr=False, default_factory=dict)


@dataclass
class Topology:
    dataset: dict[str, Any]
    vertex_xyz: dict[str, np.ndarray]
    facet_ids: list[str]
    facet_index_by_id: dict[str, int]
    edge_by_id: dict[str, dict[str, Any]]
    folds: list[FoldJoint]
    fold_by_id: dict[str, FoldJoint]
    adjacency: list[list[tuple[int, str]]]
    root_index: int
    facet_ancestors: dict[str, list[str]]
    fold_parent: dict[str, str]  # fold id -> parent facet id

    @property
    def chain_order(self) -> list[str]:
        return [fold.fold_id for fold in self.folds]

    def facet_chain_indices(self, facet_id: str) -> list[int]:
        return [self.fold_by_id(lid).chain_index for lid in self.facet_ancestors[facet_id]]

    def report(self) -> dict[str, Any]:
        return {
            "ok": True,
            "root_facet": self.facet_ids[self.root_index],
            "facet_count": len(self.facet_ids),
            "fold_count": len(self.folds),
            "joint_chain": [
                {
                    "chain_index": joint.chain_index,
                    "fold_line_id": joint.fold_id,
                    "connection_edge_id": joint.edge_id,
                    "parent_facet": joint.parent_facet_id,
                    "child_facet": joint.child_facet_id,
                    "axis_v0": joint.axis_v0,
                    "axis_v1": joint.axis_v1,
                    "min_deg": joint.min_deg,
                    "max_deg": joint.max_deg,
                }
                for joint in self.folds
            ],
            "facet_ancestors": {
                fid: list(ancestors) for fid, ancestors in self.facet_ancestors.items()
            },
            "adjacency": [
                {
                    "facet": self.facet_ids[index],
                    "neighbors": [
                        {"facet": self.facet_ids[neighbor], "fold_line_id": fold_id}
                        for neighbor, fold_id in neighbors
                    ],
                }
                for index, neighbors in enumerate(self.adjacency)
            ],
        }


def _vertex_coordinates(dataset: dict[str, Any]) -> dict[str, np.ndarray]:
    coords: dict[str, np.ndarray] = {}
    for vertex in dataset["vertices"]:
        coords[str(vertex["id"])] = np.array(
            [float(vertex["x"]), float(vertex["y"]), 0.0], dtype=np.float64
        )
    return coords


def build_topology(dataset: dict[str, Any]) -> Topology:
    errors: list[dict[str, Any]] = []
    vertex_xyz = _vertex_coordinates(dataset)
    facets = dataset["facets"]
    facet_ids = [str(facet["id"]) for facet in facets]
    facet_index_by_id = {fid: index for index, fid in enumerate(facet_ids)}
    edge_by_id = {str(edge["id"]): edge for edge in dataset["connection_edges"]}

    def conflict(
        code: str,
        fold_id: Any,
        reason: str,
        *,
        facet_id: Any = None,
        **details: Any,
    ) -> None:
        entry: dict[str, Any] = {
            "code": code,
            "stage": "topology",
            "target_kind": "fold_line",
            "fold_line_id": str(fold_id) if fold_id is not None else None,
            "reason": reason,
        }
        if facet_id is not None:
            entry["facet_id"] = str(facet_id)
        entry.update(details)
        errors.append(entry)

    # ---- link each fold line to its connection edge ---------------------
    linked_edge: dict[str, dict[str, Any]] = {}
    for line in dataset["fold_lines"]:
        lid = str(line["id"])
        v0, v1 = str(line["v0"]), str(line["v1"])
        wanted = {v0, v1}
        edge = None
        edge_ref = line.get("edge_id")
        if edge_ref is not None:
            edge = edge_by_id.get(str(edge_ref))
            if edge is None:
                conflict("E_CHAIN_EDGE_MISSING", lid, f"fold line references unknown edge {edge_ref!r}", edge_id=str(edge_ref))
                continue
            if {str(edge["v0"]), str(edge["v1"])} != wanted:
                conflict(
                    "E_CHAIN_EDGE_ENDPOINTS",
                    lid,
                    f"fold axis endpoints {sorted(wanted)} do not match edge {edge['id']} endpoints "
                    f"{sorted({str(edge['v0']), str(edge['v1'])})}",
                    edge_id=str(edge["id"]),
                    fold_endpoints=sorted(wanted),
                    edge_endpoints=sorted({str(edge["v0"]), str(edge["v1"])}),
                )
        else:
            candidates = [
                candidate
                for candidate in dataset["connection_edges"]
                if {str(candidate["v0"]), str(candidate["v1"])} == wanted
            ]
            if len(candidates) == 0:
                conflict("E_CHAIN_NO_EDGE", lid, f"no connection edge has endpoints {sorted(wanted)}")
                continue
            if len(candidates) > 1:
                conflict(
                    "E_CHAIN_EDGE_AMBIGUOUS",
                    lid,
                    f"{len(candidates)} connection edges share the fold endpoints {sorted(wanted)}",
                    edge_ids=[str(candidate["id"]) for candidate in candidates],
                )
                continue
            edge = candidates[0]
        linked_edge[lid] = edge

        # The crease must be an edge of both declared facets.
        for field_name in ("facet_a", "facet_b"):
            ref = line.get(field_name)
            fidx = resolve_facet_ref(ref, facets)
            if fidx is None:
                conflict("E_CHAIN_FACET_MISSING", lid, f"{field_name} references unknown facet {ref!r}", facet_id=ref)
                continue
            facet_vertex_ids = {str(v) for v in facets[fidx]["vertices"]}
            if not wanted.issubset(facet_vertex_ids):
                conflict(
                    "E_CHAIN_CREASE_NOT_FACET_EDGE",
                    lid,
                    f"fold endpoints {sorted(wanted)} are not both vertices of facet {facet_ids[fidx]}",
                    facet_id=facet_ids[fidx],
                    facet_vertices=sorted(facet_vertex_ids),
                )

        # The connection edge must reference both fold facets.  This is the
        # explicit facet-index vs joint-chain consistency check.
        edge_facet_indices = {
            idx
            for ref in edge.get("facets", [])
            if (idx := resolve_facet_ref(ref, facets)) is not None
        }
        declared_indices = {
            idx
            for ref in (line.get("facet_a"), line.get("facet_b"))
            if (idx := resolve_facet_ref(ref, facets)) is not None
        }
        missing = declared_indices - edge_facet_indices
        if missing:
            for missing_index in sorted(missing):
                conflict(
                    "E_CHAIN_FACET_MISMATCH",
                    lid,
                    f"facet index {missing_index} ('{facet_ids[missing_index]}') declared by fold line "
                    f"is not referenced by connection edge '{edge['id']}' (edge facets="
                    f"{[facet_ids[i] for i in sorted(edge_facet_indices)]})",
                    facet_id=facet_ids[missing_index],
                    facet_index=missing_index,
                    edge_id=str(edge["id"]),
                    edge_facet_ids=[facet_ids[i] for i in sorted(edge_facet_indices)],
                    declared_facet_ids=[facet_ids[i] for i in sorted(declared_indices)],
                )

    if errors:
        raise TopologyError(errors)

    # ---- adjacency graph ------------------------------------------------
    adjacency: list[list[tuple[int, str]]] = [[] for _ in facets]
    fold_endpoints: dict[str, tuple[int, int]] = {}
    for line in dataset["fold_lines"]:
        lid = str(line["id"])
        ia = resolve_facet_ref(line["facet_a"], facets)
        ib = resolve_facet_ref(line["facet_b"], facets)
        if ia is None or ib is None:
            continue  # already reported above
        fold_endpoints[lid] = (ia, ib)
        adjacency[ia].append((ib, lid))
        adjacency[ib].append((ia, lid))

    root_ref = dataset.get("root_facet")
    if root_ref is not None:
        root_index = resolve_facet_ref(root_ref, facets)
        if root_index is None:
            raise TopologyError(
                [
                    {
                        "code": "E_CHAIN_ROOT",
                        "stage": "topology",
                        "target_kind": "dataset",
                        "fold_line_id": None,
                        "facet_id": str(root_ref),
                        "reason": f"root_facet {root_ref!r} does not resolve to a facet index/id",
                    }
                ]
            )
    else:
        root_index = 0

    # ---- BFS orientation + unique chain positions -----------------------
    parent_of_facet: dict[int, int | None] = {root_index: None}
    parent_fold_of_facet: dict[int, str | None] = {root_index: None}
    chain_order: list[str] = []
    queue: list[int] = [root_index]
    seen = {root_index}
    while queue:
        current = queue.pop(0)
        for neighbor, lid in sorted(adjacency[current], key=lambda item: item[1]):
            if neighbor in seen:
                continue
            seen.add(neighbor)
            parent_of_facet[neighbor] = current
            parent_fold_of_facet[neighbor] = lid
            chain_order.append(lid)
            queue.append(neighbor)

    unreachable = [facet_ids[i] for i in range(len(facets)) if i not in seen]
    if unreachable:
        raise TopologyError(
            [
                {
                    "code": "E_CHAIN_DISCONNECTED",
                    "stage": "topology",
                    "target_kind": "facet",
                    "fold_line_id": None,
                    "facet_id": fid,
                    "reason": f"facet {fid} is not connected to root '{facet_ids[root_index]}' via fold lines",
                }
                for fid in unreachable
            ]
        )

    if len(chain_order) != len(dataset["fold_lines"]):
        duplicated_or_cyclic = [
            str(line["id"]) for line in dataset["fold_lines"] if str(line["id"]) not in chain_order
        ]
        raise TopologyError(
            [
                {
                    "code": "E_CHAIN_CYCLE",
                    "stage": "topology",
                    "target_kind": "fold_line",
                    "fold_line_id": duplicated_or_cyclic[0] if duplicated_or_cyclic else None,
                    "reason": "fold adjacency graph is not a tree: some fold lines are on cycles or "
                    f"could not be assigned a unique chain position (unplaced={duplicated_or_cyclic})",
                    "unplaced_fold_ids": duplicated_or_cyclic,
                }
            ]
        )

    if len(facets) != len(dataset["fold_lines"]) + 1:
        raise TopologyError(
            [
                {
                    "code": "E_CHAIN_TREE_SIZE",
                    "stage": "topology",
                    "target_kind": "dataset",
                    "fold_line_id": None,
                    "reason": f"tree must have facets = fold_lines + 1, got {len(facets)} facets and "
                    f"{len(dataset['fold_lines'])} fold lines",
                }
            ]
        )

    folds: list[FoldJoint] = []
    fold_by_id: dict[str, FoldJoint] = {}
    fold_parent: dict[str, str] = {}
    for chain_index, lid in enumerate(chain_order):
        line = next(item for item in dataset["fold_lines"] if str(item["id"]) == lid)
        child_index = next(i for i, fid in enumerate(facet_ids) if parent_fold_of_facet[i] == lid)
        parent_index = parent_of_facet[child_index]
        edge = linked_edge[lid]
        p0 = vertex_xyz[str(line["v0"])]
        p1 = vertex_xyz[str(line["v1"])]
        direction = p1 - p0
        direction /= float(np.linalg.norm(direction))
        joint = FoldJoint(
            chain_index=chain_index,
            fold_id=lid,
            edge_id=str(edge["id"]),
            parent_index=parent_index,
            child_index=child_index,
            parent_facet_id=facet_ids[parent_index],
            child_facet_id=facet_ids[child_index],
            axis_v0=str(line["v0"]),
            axis_v1=str(line["v1"]),
            axis_point=p0,
            axis_dir=direction,
            min_deg=float(line["min_deg"]),
            max_deg=float(line["max_deg"]),
            raw=line,
        )
        folds.append(joint)
        fold_by_id[lid] = joint
        fold_parent[lid] = facet_ids[parent_index]

    facet_ancestors: dict[str, list[str]] = {}
    for index, fid in enumerate(facet_ids):
        ancestors: list[str] = []
        cursor = index
        while parent_fold_of_facet[cursor] is not None:
            lid = parent_fold_of_facet[cursor]
            ancestors.append(lid)
            cursor = parent_of_facet[cursor]
        ancestors.reverse()
        facet_ancestors[fid] = ancestors

    return Topology(
        dataset=dataset,
        vertex_xyz=vertex_xyz,
        facet_ids=facet_ids,
        facet_index_by_id=facet_index_by_id,
        edge_by_id=edge_by_id,
        folds=folds,
        fold_by_id=fold_by_id,
        adjacency=adjacency,
        root_index=root_index,
        facet_ancestors=facet_ancestors,
        fold_parent=fold_parent,
    )


def facet_vertex_points(topology: Topology, facet_index: int) -> np.ndarray:
    """Return the flat-net 3D vertices of a facet in stored order."""
    facet = topology.dataset["facets"][facet_index]
    return np.stack([topology.vertex_xyz[str(vid)] for vid in facet["vertices"]])
