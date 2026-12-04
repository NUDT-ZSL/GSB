"""整数序号（nearest-rank）分位选择，避免插值歧义。"""

import math


def nearest_rank_order(n: int, percentile: float) -> int:
    """返回 1 基整数序号：``ceil(p/100 * n)``，结果夹在 [1, n]。"""
    if n <= 0:
        raise ValueError("样本数必须为正")
    order = math.ceil(percentile / 100.0 * n)
    return max(1, min(n, order))


def sort_requests(items, value_key="end_to_end_ms", id_key="request_id"):
    """按取值升序、请求标识字典序做确定性排序。"""
    return sorted(items, key=lambda item: (item[value_key], item[id_key]))


def select_tail(items, percentile, value_key="end_to_end_ms", id_key="request_id"):
    """筛出尾请求集合并给出可独立复算的边界信息。"""
    ordered = sort_requests(items, value_key, id_key)
    n = len(ordered)
    if n == 0:
        return {
            "rule": "nearest_rank_integer_order",
            "percentile": percentile,
            "sample_count": 0,
            "boundary_order": None,
            "boundary_value": None,
            "boundary_request_id": None,
            "neighbors": [],
            "tail_request_ids": [],
            "tail_count": 0,
        }
    order = nearest_rank_order(n, percentile)
    boundary = ordered[order - 1]
    neighbors = []
    for position in (order - 1, order, order + 1):
        if 1 <= position <= n:
            target = ordered[position - 1]
            neighbors.append(
                {
                    "order": position,
                    "request_id": target[id_key],
                    "value": target[value_key],
                    "relation": "boundary" if position == order else (
                        "boundary_lower_neighbor" if position < order else "boundary_upper_neighbor"
                    ),
                }
            )
    tail = ordered[order - 1:]
    return {
        "rule": "nearest_rank_integer_order",
        "percentile": percentile,
        "sample_count": n,
        "boundary_order": order,
        "boundary_value": boundary[value_key],
        "boundary_request_id": boundary[id_key],
        "neighbors": neighbors,
        "tail_request_ids": [item[id_key] for item in tail],
        "tail_count": len(tail),
        "ordered_series": [
            {"order": idx + 1, "request_id": item[id_key], "value": item[value_key]}
            for idx, item in enumerate(ordered)
        ],
    }


def quantile_value(items, percentile, value_key="end_to_end_ms", id_key="request_id"):
    """仅取某分位的取值与边界样本，用于 SLO 判定。"""
    ordered = sort_requests(items, value_key, id_key)
    n = len(ordered)
    if n == 0:
        return None
    order = nearest_rank_order(n, percentile)
    boundary = ordered[order - 1]
    inside = [item for item in ordered if item[value_key] <= boundary[value_key]]
    outside = [item for item in ordered if item[value_key] > boundary[value_key]]
    return {
        "percentile": percentile,
        "sample_count": n,
        "order": order,
        "quantile_value": boundary[value_key],
        "boundary_request_id": boundary[id_key],
        "at_or_below_count": len(inside),
        "above_count": len(outside),
    }
