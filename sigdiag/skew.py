"""业务要求2: 基于父子 span 往返边界的时钟偏差估计.

对服务对 (父服务 A, 子服务 B) 的每条父子 span 对, 设 d = offset_B - offset_A
(offset_X 为服务 X 本地时钟相对基准时钟的领先量, 校正公式 true = observed - offset).
父 span 在真实时间上必须覆盖子 span, 因此:
    parent.start - off_A <= child.start - off_B  =>  d <= child.start - parent.start
    child.end - off_B <= parent.end - off_A      =>  d >= child.end - parent.end
即 d ∈ [child.end - parent.end, child.start - parent.start].
对同一服务对的所有父子对取交集, 点估计为区间中点, 区间为不确定性范围.
"""

# 可行区间宽度小于该值时, 认为边界过窄, 估计不可靠
MIN_BOUND_WIDTH_MS = 2.0
# 可行区间宽度大于该值时, 认为约束太松, 估计不可靠
MAX_BOUND_WIDTH_MS = 60000.0

REASON_OK = "OK"
REASON_MISSING_PAIR = "MISSING_PAIR"        # 父子缺失: 该服务对没有任何父子 span 对
REASON_BOUND_TOO_NARROW = "BOUND_TOO_NARROW"  # 边界过窄
REASON_BOUND_TOO_WIDE = "BOUND_TOO_WIDE"    # 边界过宽, 约束不足
REASON_INCONSISTENT = "INCONSISTENT_BOUNDS"  # 多对父子边界交集为空
REASON_NO_PATH = "NO_PATH_TO_BASELINE"      # 与基准服务之间无可靠估计路径


def _pair_bound(parent, child):
    """单对父子 span 给出的偏移差可行区间 [low, high]."""
    low = child["end_ms"] - parent["end_ms"]
    high = child["start_ms"] - parent["start_ms"]
    return low, high


def collect_pairs(spans):
    """从 span 集中提取跨服务父子对, 按 (父服务, 子服务) 分组."""
    by_id = {}
    for span in spans:
        by_id[span["span_id"]] = span
    pairs = {}
    for span in spans:
        pid = span.get("parent_id")
        if pid is None or pid not in by_id:
            continue
        parent = by_id[pid]
        if parent["service"] == span["service"]:
            continue
        key = (parent["service"], span["service"])
        pairs.setdefault(key, []).append((parent, span))
    return pairs


def estimate_edge_offsets(spans):
    """对每个出现过的服务对估计偏移差.

    返回 {(parent_service, child_service): estimate}, estimate 含:
      point_ms / low_ms / high_ms / reliable / reason / pair_count
    """
    estimates = {}
    for key, pairs in sorted(collect_pairs(spans).items()):
        low = float("-inf")
        high = float("inf")
        for parent, child in pairs:
            p_low, p_high = _pair_bound(parent, child)
            low = max(low, p_low)
            high = min(high, p_high)
        est = {
            "parent_service": key[0],
            "child_service": key[1],
            "pair_count": len(pairs),
            "low_ms": low,
            "high_ms": high,
            "point_ms": None,
            "reliable": False,
            "reason": REASON_OK,
        }
        if low > high:
            est["reason"] = REASON_INCONSISTENT
            est["low_ms"], est["high_ms"] = None, None
        else:
            width = high - low
            est["point_ms"] = (low + high) / 2.0
            if width < MIN_BOUND_WIDTH_MS:
                est["reason"] = REASON_BOUND_TOO_NARROW
            elif width > MAX_BOUND_WIDTH_MS:
                est["reason"] = REASON_BOUND_TOO_WIDE
            else:
                est["reliable"] = True
        estimates[key] = est
    return estimates


def resolve_service_offsets(edge_estimates, services, baseline):
    """以基准服务为 0, 沿可靠服务对边 BFS 传播, 求每个服务的绝对偏移.

    返回 (offsets, marks). offsets: {service: offset_ms};
    marks: {service: {"reliable": bool, "reason": str}} 标记无法可靠估计的服务.
    """
    adjacency = {}
    for (p_svc, c_svc), est in edge_estimates.items():
        if not est["reliable"]:
            continue
        adjacency.setdefault(p_svc, []).append((c_svc, est["point_ms"]))
        adjacency.setdefault(c_svc, []).append((p_svc, -est["point_ms"]))

    offsets = {baseline: 0.0}
    marks = {baseline: {"reliable": True, "reason": REASON_OK}}
    queue = [baseline]
    while queue:
        current = queue.pop(0)
        for neighbor, delta in adjacency.get(current, []):
            if neighbor in offsets:
                continue
            offsets[neighbor] = offsets[current] + delta
            marks[neighbor] = {"reliable": True, "reason": REASON_OK}
            queue.append(neighbor)

    for service in sorted(services):
        if service not in offsets:
            offsets[service] = 0.0
            marks[service] = {"reliable": False, "reason": REASON_NO_PATH}
    return offsets, marks


def estimate_all(spans, baseline):
    """汇总: 服务对估计 + 各服务绝对偏移 + 基准服务."""
    services = sorted({s["service"] for s in spans})
    if baseline not in services and services:
        services.append(baseline)
    edges = estimate_edge_offsets(spans)
    offsets, marks = resolve_service_offsets(edges, services, baseline)
    return {
        "baseline_service": baseline,
        "edges": [edges[k] for k in sorted(edges)],
        "service_offsets": [
            {
                "service": svc,
                "offset_ms": offsets[svc],
                "reliable": marks[svc]["reliable"],
                "reason": marks[svc]["reason"],
            }
            for svc in sorted(offsets)
        ],
    }
