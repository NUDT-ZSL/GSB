"""业务要求7: 全量 / 增量重建编排.

调用链指纹 = trace 内全部 span 与用印事件的规范化哈希;
偏移摘要 = 全局时钟偏差估计结果的哈希.
仅当 指纹变化 或 偏移摘要变化 时重建该 trace, 结果与全量重建一致.
"""

import hashlib
import json

from . import correct, critical, sealassoc, skew
from . import rebuild as trace_rebuild
from .models import build_call_index, group_by_trace

DEFAULT_BASELINE = "gateway"

# 偏移量化网格: 估计值在网格内抖动不触发全量重算, 保证增量重建只覆盖受影响链路.
# 滞回规则: 新估计与上一版本量化偏移之差不超过一个网格时沿用旧值,
# 避免估计值在网格边界附近抖动导致全量重算.
OFFSET_GRID_MS = 5.0


def _canonical(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def trace_fingerprint(spans, events):
    payload = {
        "spans": sorted(
            (
                s["trace_id"], s["span_id"], s.get("parent_id"), s["service"],
                s["operation"], s.get("call_id"), s["start_ms"], s["end_ms"], s["status"],
            )
            for s in spans
        ),
        "events": sorted(
            (e["event_id"], e["trace_id"], e["request_id"], e["ts_ms"], e["action"])
            for e in events
        ),
    }
    return hashlib.sha256(_canonical(payload).encode("utf-8")).hexdigest()


def quantize_offsets(offsets, grid_ms=OFFSET_GRID_MS):
    return {svc: round(off / grid_ms) * grid_ms for svc, off in offsets.items()}


def skew_digest(offsets, baseline):
    payload = {"baseline": baseline, "offsets": offsets}
    return hashlib.sha256(_canonical(payload).encode("utf-8")).hexdigest()


def stabilize_offsets(new_offsets, prev_offsets, grid_ms=OFFSET_GRID_MS):
    """滞回稳定: 漂移不超过一个网格的服务沿用上一版本偏移."""
    stable = {}
    for svc, off in new_offsets.items():
        prev = prev_offsets.get(svc)
        if prev is not None and abs(off - prev) <= grid_ms:
            stable[svc] = prev
        else:
            stable[svc] = off
    return stable


def build_trace_result(trace_id, spans, events, offsets, version, fingerprint, digest):
    """对单条 trace 执行校正、重建、用印关联与关键路径分析."""
    corrected, repairs = correct.correct_trace([dict(s) for s in spans], offsets)
    tree, edges, diagnostics = trace_rebuild.build_trace(corrected)
    associations = sealassoc.associate_events(
        events, corrected, event_offset_ms=offsets.get(sealassoc.SEAL_SERVICE, 0.0)
    )
    analysis = critical.analyze(tree)
    return {
        "trace_id": trace_id,
        "version": version,
        "fingerprint": fingerprint,
        "skew_digest": digest,
        "span_count": len(spans),
        "diagnostics": diagnostics,
        "repairs": repairs,
        "tree": tree,
        "edges": edges,
        "seal_associations": associations,
        "critical_path": analysis["critical_path"],
        "attribution": analysis["attribution"],
        "stage_totals_ms": analysis.get("stage_totals_ms", {}),
        "dominant_stage": analysis["dominant_stage"],
    }


def compute_skew_snapshot(spans, baseline=DEFAULT_BASELINE):
    return skew.estimate_all(spans, baseline)


def offsets_of(skew_snapshot):
    return {e["service"]: e["offset_ms"] for e in skew_snapshot["service_offsets"]}


def rebuild(store, version=None, baseline=DEFAULT_BASELINE, full=False):
    """重建入口. full=True 全量重建; 否则按指纹 + 偏移摘要增量重建.

    返回 {version, skew, rebuilt_trace_ids, skipped_trace_ids, results}.
    """
    version = version if version is not None else store.current_version()
    spans = store.all_spans()
    events = store.all_events()
    snapshot = compute_skew_snapshot(spans, baseline)
    prev_snapshot = store.latest_skew_snapshot() or {}
    prev_offsets = prev_snapshot.get("quantized_offsets", {})
    offsets = stabilize_offsets(quantize_offsets(offsets_of(snapshot)), prev_offsets)
    digest = skew_digest(offsets, baseline)
    snapshot["quantized_offsets"] = offsets

    span_groups = group_by_trace(spans)
    event_groups = group_by_trace(events)
    states = {} if full else store.latest_trace_states()

    rebuilt, skipped, results = [], [], {}
    for trace_id in sorted(span_groups):
        t_spans = span_groups[trace_id]
        t_events = event_groups.get(trace_id, [])
        fingerprint = trace_fingerprint(t_spans, t_events)
        prev = states.get(trace_id)
        if (
            prev is not None
            and prev["fingerprint"] == fingerprint
            and prev["skew_digest"] == digest
        ):
            skipped.append(trace_id)
            cached = store.get_trace_result(trace_id)
            if cached is not None:
                results[trace_id] = cached
            continue
        result = build_trace_result(
            trace_id, t_spans, t_events, offsets, version, fingerprint, digest
        )
        store.save_trace_result(trace_id, version, fingerprint, digest, result)
        rebuilt.append(trace_id)
        results[trace_id] = result

    store.save_skew_snapshot(version, snapshot)
    return {
        "version": version,
        "skew": snapshot,
        "skew_digest": digest,
        "call_index": build_call_index(spans),
        "rebuilt_trace_ids": rebuilt,
        "skipped_trace_ids": skipped,
        "results": results,
    }
