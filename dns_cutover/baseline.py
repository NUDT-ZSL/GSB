"""无切换全量基准与连接轨迹比对（业务要求 8）。"""

from __future__ import annotations

from .drain import _snapshot_active_ends, connection_counts_at


def build_baseline_comparison(project: dict, cutover_result, baseline_result) -> dict:
    snapshot_ends = _snapshot_active_ends(project)
    old_backend_ids = [b["backend_id"] for b in project["backends"] if b["version"] == "old"]
    drain_cfg = project["drain"]
    start = drain_cfg["start_time"]
    step = drain_cfg["step_seconds"]
    schedule = drain_cfg["weight_schedule"]

    def old_pool(result, backend_id):
        conns = []
        for pool in result.pools.values():
            conns.extend(conn for conn in pool if conn.backend_id == backend_id)
        return conns

    # 排空窗口前的检查点：只核对快照中已存在的旧连接（此刻尚未发生任何
    # 排空插入），两侧必须天然一致；切换后新建连接的差异属于版本切换的
    # 自然结果，不计入“排空导致的偏离”。
    pre_grid = [start - step, start] if start - step >= 0 else [start]
    drain_grid = [start + index * step for index in range(len(schedule))]
    grid = pre_grid + drain_grid

    rows = []
    first_drain_divergence = None
    pre_window_consistent = True
    for tick in grid:
        in_drain_window = tick >= start
        for backend_id in old_backend_ids:
            if in_drain_window:
                cut_conns = old_pool(cutover_result, backend_id)
                base_conns = old_pool(baseline_result, backend_id)
            else:
                cut_conns = [c for c in old_pool(cutover_result, backend_id) if c.origin == "snapshot"]
                base_conns = [c for c in old_pool(baseline_result, backend_id) if c.origin == "snapshot"]
            cut = connection_counts_at(cut_conns, tick, snapshot_ends)
            base = connection_counts_at(base_conns, tick, snapshot_ends)
            diverged = cut["total"] != base["total"] or cut["active"] != base["active"] or cut["idle"] != base["idle"]
            if diverged and in_drain_window and first_drain_divergence is None:
                first_drain_divergence = {
                    "time": tick,
                    "backend_id": backend_id,
                    "in_drain_window": in_drain_window,
                    "drain_connections": cut,
                    "baseline_connections": base,
                }
            if diverged and not in_drain_window:
                pre_window_consistent = False
            rows.append(
                {
                    "time": tick,
                    "in_drain_window": in_drain_window,
                    "backend_id": backend_id,
                    "drain_active": cut["active"],
                    "drain_idle": cut["idle"],
                    "drain_total": cut["total"],
                    "baseline_active": base["active"],
                    "baseline_idle": base["idle"],
                    "baseline_total": base["total"],
                    "diverged": diverged,
                }
            )

    return {
        "grid": grid,
        "rows": rows,
        "first_divergence": first_drain_divergence,
        "pre_window_snapshot_consistent": pre_window_consistent,
        "divergence_only_in_drain_steps": all(
            not row["diverged"] for row in rows if not row["in_drain_window"]
        ),
        "rule": (
            "基准模式不插入切换，仅按连接 idle_timeout 与请求结束时刻演化；"
            "窗口前只核对快照连接，窗口内比较全部旧后端连接，偏离仅允许出现在排空步骤"
        ),
    }
