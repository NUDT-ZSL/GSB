"""同步连续性分析（要求 5）。

输入：
  * 高频数据到达事件（每分片 point_index 为分片内单调序号，time 为逻辑时刻）；
  * 同步段台账（每个节点在同步节拍上把一段连续序号范围标记为已同步）；
  * 选举记录与迁移行（用于关联故障转移 episode 与回退位点）；
  * 故障转移窗口边界（由引擎按事件轨迹计算）。

判定规则（与参考状态机共享同一套语义，参考实现另写一份独立计算）：
  * 丢失窗口：到达点序号未被任何同步段区间覆盖，将连续序号分组，
    映射回到达时间区间；
  * 重复同步段：按同步时间顺序扫描，若某同步段与“此前已覆盖区间”相交，
    相交部分即位点回退/重放导致的重复段，记录原始段与重放段、
    回退前后位点及数据时间区间。
"""
from __future__ import annotations
from typing import Any, Dict, List, Optional, Tuple


def _merge_intervals(intervals: List[Tuple[int, int]]) -> List[List[int]]:
    merged: List[List[int]] = []
    for low, high in sorted(intervals):
        if low > high:
            continue
        if not merged or low > merged[-1][1] + 1:
            merged.append([low, high])
        else:
            merged[-1][1] = max(merged[-1][1], high)
    return merged


def _overlap_pieces(segment: Tuple[int, int],
                    prior_union: List[List[int]]) -> List[Tuple[int, int]]:
    low, high = segment
    pieces: List[Tuple[int, int]] = []
    for interval_low, interval_high in prior_union:
        overlap_low = max(low, interval_low)
        overlap_high = min(high, interval_high)
        if overlap_low <= overlap_high:
            pieces.append((overlap_low, overlap_high))
    return _merge_intervals(pieces)


def analyze_continuity(arrivals_by_shard: Dict[str, List[Dict[str, Any]]],
                       segments: List[Dict[str, Any]],
                       elections: List[Dict[str, Any]],
                       migrations: List[Dict[str, Any]],
                       failover_windows: List[Dict[str, Any]],
                       config: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """生成连续性报告。"""
    config = config or {}
    loss_windows: List[Dict[str, Any]] = []
    duplicate_segments: List[Dict[str, Any]] = []
    shard_reports: Dict[str, Any] = {}

    migrations_by_shard: Dict[str, List[Dict[str, Any]]] = {}
    for row in migrations:
        migrations_by_shard.setdefault(row["shard"], []).append(row)

    for shard_id, arrival_events in sorted(arrivals_by_shard.items()):
        arrivals = sorted(arrival_events, key=lambda e: e["point_index"])
        index_to_time: Dict[int, int] = {e["point_index"]: e["time"] for e in arrivals}
        arrival_indices = sorted(index_to_time)
        max_arrival_index = max(arrival_indices) if arrival_indices else -1

        shard_segments = sorted(
            [seg for seg in segments if seg["shard"] == shard_id],
            key=lambda seg: (seg["t_sync"], seg.get("seg_id", 0)))

        max_index = max([max_arrival_index] +
                        [seg["end_index"] for seg in shard_segments] + [-1])
        diff = [0] * (max_index + 2)
        for seg in shard_segments:
            diff[seg["start_index"]] += 1
            diff[seg["end_index"] + 1] -= 1
        coverage_count: Dict[int, int] = {}
        running = 0
        for idx in range(max_index + 1):
            running += diff[idx]
            coverage_count[idx] = running

        # ---- 丢失窗口：到达但未被任何同步段覆盖的连续序号 ----
        uncovered_run: List[int] = []

        def flush_loss(run: List[int]) -> None:
            if not run:
                return
            lo_idx, hi_idx = run[0], run[-1]
            related = _find_related_loss_election(
                shard_id, lo_idx, hi_idx, migrations_by_shard.get(shard_id, []))
            loss_windows.append({
                "id": "L%d" % (len(loss_windows) + 1),
                "shard": shard_id,
                "index_start": lo_idx,
                "index_end": hi_idx,
                "start_time": index_to_time.get(lo_idx),
                "end_time": index_to_time.get(hi_idx),
                "point_count": len(run),
                "related_election_id": related,
            })

        for idx in range(0, max_arrival_index + 1):
            if coverage_count.get(idx, 0) == 0:
                uncovered_run.append(idx)
            else:
                flush_loss(uncovered_run)
                uncovered_run = []
        flush_loss(uncovered_run)

        # ---- 重复同步段：扫描每段与既往覆盖区间的交集 ----
        prior_union: List[List[int]] = []
        seg_by_index_time: Dict[Tuple[int, int], Dict[str, Any]] = {}
        for seg in shard_segments:
            seg_by_index_time[(seg["start_index"], seg["end_index"], seg["t_sync"])] = seg

        for seg in shard_segments:
            pieces = _overlap_pieces((seg["start_index"], seg["end_index"]), prior_union)
            for lo_idx, hi_idx in pieces:
                original = _find_original_segment(seg, lo_idx, prior_union, shard_segments)
                rollback_row = _find_rollback_migration(
                    shard_id, seg["node"], migrations_by_shard.get(shard_id, []))
                duplicate_segments.append({
                    "id": "D%d" % (len(duplicate_segments) + 1),
                    "shard": shard_id,
                    "index_start": lo_idx,
                    "index_end": hi_idx,
                    "data_start_time": index_to_time.get(lo_idx),
                    "data_end_time": index_to_time.get(hi_idx),
                    "point_count": hi_idx - lo_idx + 1,
                    "original_node": original.get("node") if original else None,
                    "original_segment_id": original.get("seg_id") if original else None,
                    "replay_node": seg["node"],
                    "replay_segment_id": seg["seg_id"],
                    "resync_time": seg["t_sync"],
                    "rollback_from_position": rollback_row["position_before"] if rollback_row else None,
                    "rollback_to_position": rollback_row["position_after"] if rollback_row else None,
                    "related_election_id": rollback_row["election_id"] if rollback_row else
                    (original.get("election_id") if original else None),
                })
            prior_union = _merge_intervals(
                prior_union + [[seg["start_index"], seg["end_index"]]])

        covered_points = sum(1 for idx in range(max_arrival_index + 1)
                             if coverage_count.get(idx, 0) > 0)
        loss_points = sum(w["point_count"] for w in loss_windows if w["shard"] == shard_id)
        dup_points = sum(d["point_count"] for d in duplicate_segments if d["shard"] == shard_id)
        last_position = max((seg["end_index"] for seg in shard_segments), default=-1)
        shard_reports[shard_id] = {
            "arrival_points": max_arrival_index + 1,
            "arrival_start_time": index_to_time.get(0),
            "arrival_end_time": index_to_time.get(max_arrival_index),
            "covered_points": covered_points,
            "loss_points": loss_points,
            "duplicate_points": dup_points,
            "last_sync_position": last_position,
            "segment_count": len(shard_segments),
        }

    loss_windows.sort(key=lambda w: (w["start_time"] if w["start_time"] is not None else -1,
                                     w["shard"], w["index_start"]))
    duplicate_segments.sort(key=lambda d: (d["resync_time"], d["shard"], d["index_start"]))
    # 重新分配稳定 id（排序后）。
    for i, window in enumerate(loss_windows, start=1):
        window["id"] = "L%d" % i
    for i, dup in enumerate(duplicate_segments, start=1):
        dup["id"] = "D%d" % i

    affected_loss_shards = sorted({w["shard"] for w in loss_windows})
    affected_dup_shards = sorted({d["shard"] for d in duplicate_segments})

    return {
        "horizon": config.get("horizon"),
        "failover_windows": failover_windows,
        "loss_windows": loss_windows,
        "duplicate_segments": duplicate_segments,
        "shard_reports": shard_reports,
        "totals": {
            "loss_windows": len(loss_windows),
            "loss_points": sum(w["point_count"] for w in loss_windows),
            "duplicate_segments": len(duplicate_segments),
            "duplicate_points": sum(d["point_count"] for d in duplicate_segments),
            "affected_loss_shards": affected_loss_shards,
            "affected_duplicate_shards": affected_dup_shards,
            "affected_shards": sorted(set(affected_loss_shards) | set(affected_dup_shards)),
        },
    }


def _find_related_loss_election(shard: str, lo: int, hi: int,
                                rows: List[Dict[str, Any]]) -> Optional[str]:
    """把丢失序号区间关联到产生 skip_head 迁移的选举。"""
    for row in rows:
        if row.get("outcome") == "skip_head":
            skipped_lo = row["position_before"] + 1
            skipped_hi = row["position_after"]
            if lo >= skipped_lo and hi <= skipped_hi:
                return row["election_id"]
    for row in rows:
        if row.get("outcome") == "skip_head" and not (hi < row["position_before"] + 1
                                                      or lo > row["position_after"]):
            return row["election_id"]
    return None


def _find_rollback_migration(shard: str, node: str,
                             rows: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    for row in rows:
        if row["new_node"] == node and row.get("outcome") == "rollback":
            return row
    return None


def _find_original_segment(current_seg: Dict[str, Any], overlap_low: int,
                          prior_union: List[List[int]],
                          shard_segments: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """找到最早覆盖重叠起点的既往同步段作为原始段。"""
    candidates = [seg for seg in shard_segments
                  if seg["t_sync"] < current_seg["t_sync"]
                  and seg["start_index"] <= overlap_low <= seg["end_index"]]
    if not candidates:
        candidates = [seg for seg in shard_segments
                      if seg is not current_seg
                      and seg["start_index"] <= overlap_low <= seg["end_index"]]
    if not candidates:
        return None
    return sorted(candidates, key=lambda s: (s["t_sync"], s.get("seg_id", 0)))[0]
