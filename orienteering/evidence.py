"""Evidence graph, reachable chains, track replay and reverse attribution."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Any

from .model import Dataset, Point
from .visibility import Blocker, RayVisibility, ScanVisibility, distance


@dataclass
class EvidenceEdge:
    source_id: int
    target_id: int
    source_position: Point
    target_position: Point
    distance: float
    planned_successor: bool
    ray_visible: bool
    scan_visible: bool
    blocker: Blocker | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "from": self.source_id,
            "to": self.target_id,
            "source_position": list(self.source_position),
            "target_position": list(self.target_position),
            "distance": round(self.distance, 4),
            "planned_successor": self.planned_successor,
            "visibility_source": "ray",
            "ray_visible": self.ray_visible,
            "scan_agrees": self.ray_visible == self.scan_visible,
            "scan_visible": self.scan_visible,
            "blocker": self.blocker.to_dict() if self.blocker else None,
        }


@dataclass
class EvidenceGraph:
    edges: list[EvidenceEdge]
    broken_edges: list[EvidenceEdge]
    adjacency: dict[int, list[int]]

    def to_dict(self) -> dict[str, Any]:
        return {
            "node_labels": {0: "START"},
            "edge_count": len(self.edges),
            "edges": [edge.to_dict() for edge in self.edges],
            "broken_planned_edges": [
                edge.to_dict() for edge in self.broken_edges
            ],
            "adjacency": {
                str(source): targets
                for source, targets in sorted(self.adjacency.items())
            },
        }


def _source_visibility(
    node_id: int,
    position: Point,
    radius: float,
    ray_results: dict[int, RayVisibility],
    scan_results: dict[int, ScanVisibility],
) -> tuple[RayVisibility, ScanVisibility] | None:
    return (
        ray_results.get(node_id),
        scan_results.get(node_id),
    ) if node_id in ray_results and node_id in scan_results else None


def build_evidence_graph(
    dataset: Dataset,
    ray_results: dict[int, RayVisibility],
    scan_results: dict[int, ScanVisibility],
    include_start: bool = True,
) -> EvidenceGraph:
    """Build directed edges between course-ordered nodes visible from a source."""
    cps = dataset.checkpoint_map()
    order_index = {cid: index for index, cid in enumerate(dataset.course_order)}
    source_nodes: list[tuple[int, Point, float]] = []
    if include_start:
        source_nodes.append((0, dataset.start.position, dataset.start.radius))
    for cid in dataset.course_order:
        cp = cps[cid]
        source_nodes.append((cid, cp.position, cp.radius))

    edges: list[EvidenceEdge] = []
    broken: list[EvidenceEdge] = []
    adjacency: dict[int, list[int]] = {0: []}
    for cid in dataset.course_order:
        adjacency.setdefault(cid, [])

    for source_id, source_position, _radius in source_nodes:
        vis = _source_visibility(
            source_id, source_position, _radius, ray_results, scan_results
        )
        if vis is None:
            continue
        ray, scan = vis
        source_index = -1 if source_id == 0 else order_index[source_id]
        for target_id in dataset.course_order:
            target_index = order_index[target_id]
            if target_index <= source_index:
                continue
            target = cps[target_id]
            distance_value = distance(source_position, target.position)
            planned = (
                target_id == dataset.course_order[0]
                if source_id == 0
                else target_index == source_index + 1
            )
            ray_visible = ray.sees(target.position)
            scan_visible = scan.sees(target.position)
            blocker = None
            if not ray_visible:
                blocker = ray.blocked.get(target.position)
                if blocker is None:
                    if not ray.origin_in_bounds:
                        blocker = Blocker(
                            None, "bounds", "起点位于地形边界之外"
                        )
                    else:
                        blocker = Blocker(
                            None,
                            "bounds",
                            "目标不在视域半径内或已越出地形格网",
                        )
            edge = EvidenceEdge(
                source_id=source_id,
                target_id=target_id,
                source_position=source_position,
                target_position=target.position,
                distance=distance_value,
                planned_successor=planned,
                ray_visible=ray_visible,
                scan_visible=scan_visible,
                blocker=blocker,
            )
            if ray_visible:
                edges.append(edge)
                adjacency.setdefault(source_id, []).append(target_id)
            elif planned:
                broken.append(edge)

    edges.sort(key=lambda edge: (edge.source_id, order_index[edge.target_id]))
    broken.sort(key=lambda edge: (edge.source_id, order_index[edge.target_id]))
    return EvidenceGraph(edges=edges, broken_edges=broken, adjacency=adjacency)


def shortest_paths(
    dataset: Dataset, graph: EvidenceGraph
) -> dict[int, dict[str, Any]]:
    """Shortest visibility paths from START to every checkpoint."""
    adjacency = {node: list(targets) for node, targets in graph.adjacency.items()}
    previous: dict[int, int | None] = {0: None}
    queue: deque[int] = deque([0])
    while queue:
        node = queue.popleft()
        for target in adjacency.get(node, []):
            if target not in previous:
                previous[target] = node
                queue.append(target)

    cps = dataset.checkpoint_map()
    results: dict[int, dict[str, Any]] = {}
    for cid in dataset.course_order:
        if cid not in previous:
            results[cid] = {
                "reachable": False,
                "path": [],
                "path_label": "无法从 START 到达",
            }
            continue
        path: list[int] = []
        cursor: int | None = cid
        while cursor is not None:
            path.append(cursor)
            cursor = previous.get(cursor)
        path.reverse()
        results[cid] = {
            "reachable": True,
            "path": path,
            "path_label": " -> ".join(
                ["START" if node == 0 else cps[node].name for node in path]
            ),
        }
    return results


def course_chain_analysis(
    dataset: Dataset,
    graph: EvidenceGraph,
    paths: dict[int, dict[str, Any]],
) -> dict[str, Any]:
    """Evaluate strict course-order chains using planned successor edges."""
    # An edge is reusable if it was a visible, planned successor transition.
    visible_planned: dict[tuple[int, int], EvidenceEdge] = {
        (edge.source_id, edge.target_id): edge
        for edge in graph.edges
        if edge.planned_successor
    }
    broken_planned: dict[tuple[int, int], EvidenceEdge] = {
        (edge.source_id, edge.target_id): edge
        for edge in graph.broken_edges
        if edge.planned_successor
    }
    cps = dataset.checkpoint_map()
    per_checkpoint: dict[int, dict[str, Any]] = {}
    legal_sequence: list[int] = []
    sequence_break: dict[str, Any] | None = None
    chain_so_far: list[dict[str, Any]] = []

    previous_id = 0
    previous_reachable = True
    for cid in dataset.course_order:
        key = (previous_id, cid)
        edge = visible_planned.get(key)
        if previous_reachable and edge is not None:
            legal_sequence.append(cid)
            chain_so_far.append(edge.to_dict())
            per_checkpoint[cid] = {
                "course_reachable": True,
                "course_chain": list(chain_so_far),
                "broken_at": None,
            }
            previous_id, previous_reachable = cid, True
            continue

        broken = broken_planned.get(key)
        if sequence_break is None:
            if broken is not None:
                sequence_break = {
                    "from": previous_id,
                    "to": cid,
                    "from_label": "START" if previous_id == 0 else cps[previous_id].name,
                    "to_label": cps[cid].name,
                    "blocker": broken.blocker.to_dict()
                    if broken.blocker is not None
                    else None,
                    "reason": "计划后继检查点不在严格射线视域内",
                }
            else:
                sequence_break = {
                    "from": previous_id,
                    "to": cid,
                    "from_label": "START" if previous_id == 0 else cps[previous_id].name,
                    "to_label": cps[cid].name,
                    "blocker": None,
                    "reason": "前序检查点链已中断或节点不可达",
                }
        per_checkpoint[cid] = {
            "course_reachable": False,
            "course_chain": list(chain_so_far),
            "broken_at": dict(sequence_break),
            "graph_path": paths.get(cid),
        }
        previous_id, previous_reachable = cid, False

    return {
        "shortest_legal_punch_sequence": legal_sequence,
        "sequence_label": " -> ".join(
            ["START"] + [cps[cid].name for cid in legal_sequence]
        ),
        "sequence_break": sequence_break,
        "per_checkpoint": per_checkpoint,
    }


def replay_track(dataset: Dataset) -> dict[str, Any]:
    """Replay chronological punch events against strict course order."""
    cps = dataset.checkpoint_map()
    order_index = {cid: index for index, cid in enumerate(dataset.course_order)}
    punch_events = [event for event in dataset.track_events if event.kind == "punch"]
    punched: list[int] = []
    legal: list[int] = []
    invalid: list[dict[str, Any]] = []
    events: list[dict[str, Any]] = []
    for event in sorted(punch_events, key=lambda item: item.t):
        cid = event.checkpoint
        if cid is None or cid not in cps:
            events.append({"event": event.to_dict(), "legal": False, "reason": "检查点无效"})
            continue
        later_before = [
            other.checkpoint
            for other in sorted(punch_events, key=lambda item: item.t)
            if other.t < event.t
            and other.checkpoint is not None
            and other.checkpoint in order_index
            and order_index[other.checkpoint] > order_index[cid]
        ]
        expected_before = dataset.course_order[: order_index[cid]]
        missing_before = [prior for prior in expected_before if prior not in punched]
        already = cid in punched
        legal_punch = not already and not later_before and not missing_before
        events.append(
            {
                "event": event.to_dict(),
                "legal": legal_punch,
                "missing_prior": missing_before,
                "later_already_punched": later_before,
                "duplicate": already,
            }
        )
        if legal_punch:
            legal.append(cid)
        elif later_before:
            invalid.append(
                {
                    "checkpoint": cid,
                    "pair": [cid, min(later_before, key=lambda item: order_index[item])],
                    "reason": "后序检查点已先打卡，形成顺序互斥",
                    "event_t": event.t,
                }
            )
        elif already:
            invalid.append(
                {"checkpoint": cid, "reason": "重复打卡", "event_t": event.t}
            )
        else:
            invalid.append(
                {
                    "checkpoint": cid,
                    "reason": "前序检查点尚未打卡",
                    "missing_prior": missing_before,
                    "event_t": event.t,
                }
            )
        punched.append(cid)

    punched_ever = {
        event.checkpoint
        for event in punch_events
        if event.checkpoint is not None
    }
    missing = [cid for cid in dataset.course_order if cid not in punched_ever]
    out_of_bounds = [
        event.to_dict()
        for event in dataset.track_events
        if event.kind == "out_of_bounds"
        or (event.kind != "start" and not dataset.terrain.in_bounds(event.x, event.y))
    ]
    return {
        "punched": punched,
        "legal_punches": legal,
        "invalid_punches": invalid,
        "missing_checkpoints": missing,
        "out_of_bounds_events": out_of_bounds,
        "events": events,
    }


def _incoming_planned_break(
    dataset: Dataset, graph: EvidenceGraph, cid: int
) -> EvidenceEdge | None:
    index = dataset.course_order.index(cid)
    previous_id = 0 if index == 0 else dataset.course_order[index - 1]
    for edge in graph.broken_edges:
        if edge.source_id == previous_id and edge.target_id == cid:
            return edge
    return None


def _out_of_bounds_for_checkpoint(
    dataset: Dataset, cid: int
) -> list[dict[str, Any]]:
    cp = dataset.checkpoint(cid)
    evidence: list[dict[str, Any]] = []
    if not dataset.terrain.in_bounds(cp.x, cp.y):
        evidence.append(
            {
                "type": "checkpoint_outside_terrain",
                "checkpoint": cid,
                "position": [cp.x, cp.y],
                "boundary": [
                    min(max(cp.x, 0), dataset.terrain.width - 1),
                    min(max(cp.y, 0), dataset.terrain.height - 1),
                ],
            }
        )
    for event in dataset.track_events:
        if event.kind != "out_of_bounds":
            if dataset.terrain.in_bounds(event.x, event.y):
                continue
        if event.context_checkpoint is None:
            nearest = min(
                dataset.course_order,
                key=lambda other: distance(
                    dataset.checkpoint(other).position, (event.x, event.y)
                ),
            )
            if nearest != cid:
                continue
        elif event.context_checkpoint != cid:
            continue
        boundary = (
            min(max(event.x, 0), dataset.terrain.width - 1),
            min(max(event.y, 0), dataset.terrain.height - 1),
        )
        evidence.append(
            {
                "type": "track_out_of_bounds",
                "t": event.t,
                "position": [event.x, event.y],
                "context_checkpoint": event.context_checkpoint,
                "event_kind": event.kind,
                "boundary": list(boundary),
                "note": event.note,
            }
        )
    return evidence


def diagnose_checkpoint(
    dataset: Dataset,
    cid: int,
    graph: EvidenceGraph,
    reachability: dict[str, Any],
    replay: dict[str, Any],
) -> dict[str, Any]:
    """Attribute a missed/invalid checkpoint along the three rule branches."""
    cps = dataset.checkpoint_map()
    cp = cps[cid]
    order_index = {item: index for index, item in enumerate(dataset.course_order)}

    invalid = [
        item for item in replay["invalid_punches"] if item["checkpoint"] == cid
    ]
    missing = cid in replay["missing_checkpoints"]
    punched_ever = [
        event.checkpoint
        for event in dataset.track_events
        if event.kind == "punch"
        and event.checkpoint is not None
        and event.checkpoint in order_index
    ]
    later_punched = [
        other
        for other in punched_ever
        if order_index.get(other, -1) > order_index[cid]
    ]

    incoming_break = _incoming_planned_break(dataset, graph, cid)
    ridge_evidence: dict[str, Any] | None = None
    if incoming_break is not None and incoming_break.blocker is not None:
        ridge_evidence = {
            "predecessor": incoming_break.source_id,
            "checkpoint": cid,
            "kind": incoming_break.blocker.kind,
            "source": list(incoming_break.blocker.source)
            if incoming_break.blocker.source
            else None,
            "reason": incoming_break.blocker.reason,
        }

    oob_evidence = _out_of_bounds_for_checkpoint(dataset, cid)
    order_evidence: dict[str, Any] | None = None
    if invalid:
        item = invalid[0]
        if "pair" in item:
            order_evidence = dict(item)
        elif item.get("missing_prior"):
            missing_prior = item["missing_prior"]
            order_evidence = {
                "checkpoint": cid,
                "pair": [missing_prior[-1], cid],
                "reason": (
                    "该检查点打卡时前序检查点尚未打卡，"
                    "与前序漏点形成顺序互斥"
                ),
                "event_t": item.get("event_t"),
            }
    elif later_punched and missing:
        later = min(later_punched, key=lambda item: order_index[item])
        order_evidence = {
            "checkpoint": cid,
            "pair": [cid, later],
            "reason": "该检查点漏打后已先打卡后序检查点，形成顺序互斥",
        }

    branches = {
        "ridge": {
            "present": ridge_evidence is not None
            and ridge_evidence.get("kind") == "ridge",
            "evidence": ridge_evidence,
        },
        "out_of_bounds": {
            "present": bool(oob_evidence),
            "evidence": oob_evidence,
        },
        "order_exclusive": {
            "present": order_evidence is not None,
            "evidence": order_evidence,
        },
    }

    # Precedence: an already invalid late punch is a rule conflict; a specific
    # out-of-bounds event explains a missing checkpoint; otherwise the first
    # planned visibility break explains the miss; a pure skip is order conflict.
    selected: str | None = None
    if invalid and order_evidence is not None:
        selected = "order_exclusive"
    elif oob_evidence:
        selected = "out_of_bounds"
    elif ridge_evidence is not None and ridge_evidence.get("kind") == "ridge":
        selected = "ridge"
    elif order_evidence is not None:
        selected = "order_exclusive"

    if selected == "ridge":
        evidence = branches["ridge"]["evidence"]
        conclusion = (
            f"CP{cid} 漏打卡由视线遮挡解释：前序 "
            f"CP{evidence['predecessor']} 至该点的视线被山脊格 "
            f"{evidence['source']} 截断。"
        )
        recommendation = "优先复核检查点位置或山脊另一侧的通视替代点。"
    elif selected == "out_of_bounds":
        evidence = oob_evidence[0]
        conclusion = (
            f"CP{cid} 漏打卡由越界解释：轨迹事件在 {evidence['position']} "
            f"越出地形图廓，边界参考格为 {evidence['boundary']}。"
        )
        recommendation = "复核轨迹是否越过赛事边界，或调整检查点布置到图廓内。"
    elif selected == "order_exclusive":
        evidence = order_evidence
        pair = evidence["pair"]
        if cid == pair[0]:
            conclusion = (
                f"CP{pair[0]} 与 CP{pair[1]} 构成互斥检查点对："
                f"CP{pair[0]} 漏打后后序 CP{pair[1]} 已先打卡，"
                f"再补打 CP{pair[0]} 不再满足顺序规则。"
            )
        elif cid == pair[1]:
            conclusion = (
                f"CP{pair[0]} 与 CP{pair[1]} 构成互斥检查点对："
                f"CP{pair[1]} 打卡时前序 CP{pair[0]} 尚未打卡，"
                f"该次打卡不满足顺序规则。"
            )
        else:
            conclusion = (
                f"CP{pair[0]} 与 CP{pair[1]} 构成互斥检查点对，"
                f"CP{cid} 的打卡顺序不满足规则。"
            )
        recommendation = "复核打卡顺序规则或轨迹事件时间戳；必要时调整检查点顺序。"
    elif not missing and not invalid:
        conclusion = (
            f"CP{cid} 的打卡事件与证据图顺序有效，无需漏打卡归因。"
        )
        recommendation = "保持当前检查点位置与规则。"
    else:
        conclusion = (
            f"CP{cid} 的证据图不可达，但未命中三类明确归因；"
            "需检查轨迹缺事件或检查点说明。"
        )
        recommendation = "补充轨迹事件或人工复核检查点说明。"

    reach = reachability["per_checkpoint"][cid]
    return {
        "checkpoint": cid,
        "name": cp.name,
        "status": "valid" if not missing and not invalid else "issue",
        "position": [cp.x, cp.y],
        "radius": cp.radius,
        "missing": missing,
        "invalid_punches": invalid,
        "branches": branches,
        "selected_branch": selected,
        "conclusion": conclusion,
        "recommendation": recommendation,
        "reachability": reach,
        "incoming_planned_break": incoming_break.to_dict()
        if incoming_break is not None
        else None,
    }


def verify_truths(
    dataset: Dataset,
    diagnoses: dict[int, dict[str, Any]],
    comparisons: dict[int, dict[str, Any]],
) -> dict[str, Any]:
    results: list[dict[str, Any]] = []
    all_ok = True
    for truth in dataset.truths:
        case = truth["case"]
        cid = int(truth["checkpoint"])
        branch = diagnoses[cid]["selected_branch"]
        ok = branch == truth["expected_branch"]
        detail: dict[str, Any] = {"selected_branch": branch}
        if case == "ridge_occlusion" and ok:
            evidence = diagnoses[cid]["branches"]["ridge"]["evidence"]
            expected = truth.get("expected_occluder")
            if expected is not None and evidence["source"] != expected:
                ok = False
                detail["occluder_mismatch"] = {
                    "expected": expected,
                    "actual": evidence["source"],
                }
            else:
                detail["occluder"] = evidence["source"]
        if case == "out_of_bounds" and ok:
            evidence = diagnoses[cid]["branches"]["out_of_bounds"]["evidence"]
            event_t = truth.get("event_t")
            if event_t is not None and not any(
                item.get("t") == event_t for item in evidence
            ):
                ok = False
                detail["event_mismatch"] = {
                    "expected_t": event_t,
                    "actual": evidence,
                }
            else:
                detail["event"] = evidence[0]
        if case == "order_exclusive" and ok:
            evidence = diagnoses[cid]["branches"]["order_exclusive"]["evidence"]
            expected_pair = truth.get("pair")
            if expected_pair is not None and evidence.get("pair") != expected_pair:
                ok = False
                detail["pair_mismatch"] = {
                    "expected": expected_pair,
                    "actual": evidence.get("pair"),
                }
            else:
                detail["pair"] = evidence.get("pair")
        all_ok = all_ok and ok
        results.append(
            {
                "case": case,
                "checkpoint": cid,
                "expected_branch": truth["expected_branch"],
                "ok": ok,
                "detail": detail,
                "note": truth.get("note", ""),
                "visibility_comparison": comparisons[cid],
            }
        )
    return {"ok": all_ok, "cases": results}
