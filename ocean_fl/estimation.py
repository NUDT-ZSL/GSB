"""阶段 2：逐站点预计完成时刻、预算占用与在线窗口可行性推算。

传输模型（显式、可复核）：
    transfer_seconds = update_size_bytes / link_rate_bps + avg_latency_s
其中速率单位为字节/秒，平均时延作为每次上报的固定附加开销。
最早完成时刻取站点在线窗口起点作为最早开始：
    earliest_complete = window_start_offset + transfer_seconds
在线窗口内可传输量：
    window_capacity_bytes = (window_end - window_start) * link_rate_bps

不可行判定（满足任一即不可行，且不编造完成时刻）：
  1. 更新大小 > 窗口内可传输量（size_exceeds_window_capacity）；
  2. 最早预计完成时刻 > 在线窗口终点（eta_beyond_online_window）。
"""

from __future__ import annotations

from .model import Estimate, StationProfile

REASON_SIZE_CAPACITY = "size_exceeds_window_capacity"
REASON_ETA_BEYOND_WINDOW = "eta_beyond_online_window"


def estimate_report(
    round_idx: int,
    station: StationProfile,
    update_size_bytes: int,
) -> Estimate:
    if update_size_bytes < 0:
        raise ValueError("update_size_bytes 不能为负")
    transfer_seconds = update_size_bytes / station.link_rate_bps + station.avg_latency_s
    earliest_start = station.window_start_offset_s
    earliest_complete = earliest_start + transfer_seconds
    window_length = station.window_end_offset_s - station.window_start_offset_s
    window_capacity = window_length * station.link_rate_bps

    reasons: list[str] = []
    if update_size_bytes > window_capacity + 1e-9:
        reasons.append(REASON_SIZE_CAPACITY)
    if earliest_complete > station.window_end_offset_s + 1e-9:
        reasons.append(REASON_ETA_BEYOND_WINDOW)

    return Estimate(
        round_idx=round_idx,
        station_id=station.station_id,
        update_size_bytes=int(update_size_bytes),
        transfer_seconds=round(transfer_seconds, 3),
        earliest_start_s=round(earliest_start, 2),
        earliest_complete_s=round(earliest_complete, 2),
        window_capacity_bytes=round(window_capacity, 1),
        budget_occupy_bytes=int(update_size_bytes),
        feasible=len(reasons) == 0,
        infeasible_reasons=reasons,
    )


def estimate_round(round_idx: int, stations_by_id: dict[str, StationProfile],
                   sizes_by_station: dict[str, int]) -> dict[str, Estimate]:
    return {
        sid: estimate_report(round_idx, stations_by_id[sid], size)
        for sid, size in sizes_by_station.items()
    }
