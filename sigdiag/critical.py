"""业务要求6: 关键路径计算与端到端延迟归因.

关键路径: 从主根出发, 每级选取校正后结束最晚的子节点, 直到叶子,
即决定父节点完成时间的调用链. 节点贡献 = 自身独占耗时
(节点区间减去子节点区间并集), 占端到端延迟的比例为贡献占比.
阶段映射区分 核验 / 盖章 / 存证 等主要延迟来源.
"""

STAGE_BY_SERVICE = {
    "gateway": "签约网关",
    "contract": "合同服务",
    "identity": "身份核验",
    "seal": "印章盖章",
    "evidence": "存证",
}


def stage_of(service):
    return STAGE_BY_SERVICE.get(service, service)


def _union_length(intervals):
    if not intervals:
        return 0.0
    intervals = sorted(intervals)
    total = 0.0
    cur_start, cur_end = intervals[0]
    for start, end in intervals[1:]:
        if start > cur_end:
            total += cur_end - cur_start
            cur_start, cur_end = start, end
        else:
            cur_end = max(cur_end, end)
    total += cur_end - cur_start
    return total


def analyze(tree):
    """输入 rebuild.build_trace 的 tree, 返回关键路径与归因清单."""
    if not tree["roots"]:
        return {
            "critical_path": {"path": [], "e2e_ms": 0.0},
            "attribution": [],
            "dominant_stage": None,
        }

    root = max(tree["roots"], key=lambda n: n["duration_ms"])
    e2e = root["duration_ms"]

    # 关键路径: 每级取结束最晚的子节点
    path = []
    node = root
    while node is not None:
        path.append(
            {
                "span_id": node["span_id"],
                "service": node["service"],
                "operation": node["operation"],
                "duration_ms": node["duration_ms"],
                "status": node["status"],
            }
        )
        node = max(node["children"], key=lambda c: c["end_ms"], default=None)

    # 节点独占耗时与归因
    attribution = []
    stage_totals = {}

    def visit(n):
        child_intervals = [
            (max(c["start_ms"], n["start_ms"]), min(c["end_ms"], n["end_ms"]))
            for c in n["children"]
        ]
        child_intervals = [(s, e) for s, e in child_intervals if e > s]
        self_ms = n["duration_ms"] - _union_length(child_intervals)
        self_ms = max(self_ms, 0.0)
        share = (self_ms / e2e) if e2e > 0 else 0.0
        attribution.append(
            {
                "span_id": n["span_id"],
                "service": n["service"],
                "stage": stage_of(n["service"]),
                "operation": n["operation"],
                "self_ms": round(self_ms, 3),
                "share": round(share, 6),
                "status": n["status"],
            }
        )
        stage = stage_of(n["service"])
        stage_totals[stage] = stage_totals.get(stage, 0.0) + self_ms
        for c in n["children"]:
            visit(c)

    for r in tree["roots"]:
        visit(r)

    attribution.sort(key=lambda a: (-a["self_ms"], a["span_id"]))
    dominant_stage = None
    if stage_totals:
        dominant_stage = max(stage_totals.items(), key=lambda kv: kv[1])[0]

    return {
        "critical_path": {"path": path, "e2e_ms": e2e},
        "attribution": attribution,
        "stage_totals_ms": {k: round(v, 3) for k, v in sorted(stage_totals.items())},
        "dominant_stage": dominant_stage,
    }
