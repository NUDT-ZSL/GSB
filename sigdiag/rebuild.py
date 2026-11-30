"""业务要求4: 依据校正后时间戳与父子关系重建调用链树形拓扑.

诊断类别:
  MISSING_PARENT  span 引用的父 span 在 trace 内不存在 (父 span 缺失)
  ORPHAN_SPAN     无父引用但并非唯一根的游离 span
  CYCLE_DETECTED  父子关系成环
同时生成跨服务调用边 (耗时与状态).
"""

CAT_MISSING_PARENT = "MISSING_PARENT"
CAT_ORPHAN_SPAN = "ORPHAN_SPAN"
CAT_CYCLE = "CYCLE_DETECTED"


def build_trace(spans):
    """输入单条 trace 的已校正 span, 返回 (tree, edges, diagnostics)."""
    by_id = {}
    for span in spans:
        by_id[span["span_id"]] = span

    children = {sid: [] for sid in by_id}
    diagnostics = []
    roots = []

    for span in sorted(spans, key=lambda s: (s["start_ms"], s["span_id"])):
        pid = span.get("parent_id")
        if pid is None:
            roots.append(span["span_id"])
        elif pid not in by_id:
            diagnostics.append(
                {
                    "category": CAT_MISSING_PARENT,
                    "span_id": span["span_id"],
                    "missing_parent_id": pid,
                    "detail": "父 span %s 不在 trace 内, 按缺失父 span 处理并提升为临时根" % pid,
                }
            )
            roots.append(span["span_id"])
        elif pid == span["span_id"]:
            diagnostics.append(
                {
                    "category": CAT_CYCLE,
                    "span_id": span["span_id"],
                    "detail": "span 自引用, 按环处理并提升为临时根",
                }
            )
            roots.append(span["span_id"])
        else:
            children[pid].append(span["span_id"])

    # 成环检测: 从根出发不可达的节点
    reachable = set()
    stack = list(roots)
    while stack:
        sid = stack.pop()
        if sid in reachable:
            continue
        reachable.add(sid)
        stack.extend(children.get(sid, []))
    for span in spans:
        if span["span_id"] not in reachable:
            diagnostics.append(
                {
                    "category": CAT_CYCLE,
                    "span_id": span["span_id"],
                    "detail": "父子关系成环, 节点不可达, 提升为临时根",
                }
            )
            roots.append(span["span_id"])
            children[span["span_id"]] = []

    # 多根时, 除跨度最大的主根外其余无父引用根标记为孤儿
    if len(roots) > 1:
        main_root = max(roots, key=lambda sid: by_id[sid]["end_ms"] - by_id[sid]["start_ms"])
        for sid in roots:
            if sid == main_root:
                continue
            if by_id[sid].get("parent_id") is None:
                diagnostics.append(
                    {
                        "category": CAT_ORPHAN_SPAN,
                        "span_id": sid,
                        "detail": "无父引用且非主根, 归类为孤儿 span",
                    }
                )

    def to_node(sid):
        span = by_id[sid]
        return {
            "span_id": sid,
            "service": span["service"],
            "operation": span["operation"],
            "call_id": span.get("call_id"),
            "start_ms": span["start_ms"],
            "end_ms": span["end_ms"],
            "duration_ms": span["end_ms"] - span["start_ms"],
            "status": span["status"],
            "clock_offset_ms": span.get("clock_offset_ms", 0.0),
            "children": [
                to_node(c)
                for c in sorted(children[sid], key=lambda c: (by_id[c]["start_ms"], c))
            ],
        }

    tree = {
        "trace_id": spans[0]["trace_id"] if spans else None,
        "roots": [to_node(r) for r in roots],
    }

    edges = []
    for span in spans:
        pid = span.get("parent_id")
        if pid is None or pid not in by_id or pid == span["span_id"]:
            continue
        parent = by_id[pid]
        edges.append(
            {
                "parent_span_id": pid,
                "child_span_id": span["span_id"],
                "from_service": parent["service"],
                "to_service": span["service"],
                "cross_service": parent["service"] != span["service"],
                "duration_ms": span["end_ms"] - span["start_ms"],
                "status": span["status"],
            }
        )
    edges.sort(key=lambda e: (e["parent_span_id"], e["child_span_id"]))
    return tree, edges, diagnostics
