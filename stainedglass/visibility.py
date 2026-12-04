"""后层色片可见性判定与遮挡顺序清单（业务要求 5）。"""

from __future__ import annotations

from .models import PieceVisibility, ViewResult


def evaluate_visibility(view_result: ViewResult, pieces: dict) -> ViewResult:
    """基于合成产物统计每块色片的可见像素占比与前方色片序列。"""
    height, width = view_result.owner.shape
    footprint: dict[str, int] = {pid: 0 for pid in pieces}
    visible: dict[str, int] = {pid: 0 for pid in pieces}
    front_chains: dict[str, list[tuple[str, ...]]] = {pid: [] for pid in pieces}

    for r in range(height):
        for c in range(width):
            ordered = view_result.hit_owners[r, c]
            if not ordered:
                continue
            for depth_index, pid in enumerate(ordered):
                footprint[pid] += 1
                if depth_index == 0:
                    visible[pid] += 1
                else:
                    front_chains[pid].append(tuple(ordered[:depth_index]))

    vis: dict[str, PieceVisibility] = {}
    occlusion_order: list[dict] = []
    for pid in sorted(pieces):
        total = footprint[pid]
        seen = visible[pid]
        ratio = (seen / total) if total else 0.0
        if total == 0:
            state = "not_in_view"
        elif seen == 0:
            state = "occluded"
        elif seen == total:
            state = "visible"
        else:
            state = "partial"
        chains = front_chains[pid]
        unique_chain = tuple(sorted({fid for chain in chains for fid in chain}))
        vis[pid] = PieceVisibility(
            piece_id=pid,
            footprint_px=total,
            visible_px=seen,
            visible_ratio=round(ratio, 9),
            state=state,
            front_chain=unique_chain,
        )
        if state in ("occluded", "partial"):
            occlusion_order.append(
                {
                    "view_id": view_result.spec.view_id,
                    "piece_id": pid,
                    "state": state,
                    "front_pieces": unique_chain,
                    "visible_ratio": round(ratio, 9),
                }
            )

    view_result.visibility = vis
    view_result.occlusion_order = sorted(
        occlusion_order, key=lambda item: (item["piece_id"], item["state"])
    )
    return view_result
