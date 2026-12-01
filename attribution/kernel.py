"""归因内核：把原始输入切分为三段区间并产出全部标记与建议。

切分契约（需求 2）：对每个请求，以其所在批次时间片的开算时刻 ``slice_start_ms``
与结束时刻 ``slice_end_ms`` 为界：

* 排队等待 ``queue_ms = slice_start_ms - arrival_ms``
* 计算       ``compute_ms = slice_end_ms - slice_start_ms``
* 通信等待   ``comm_ms   = completion_ms - slice_end_ms``

三段均为整数毫秒。总延迟取请求流记录的 ``total_latency_ms``（缺失时退化为
``completion_ms - arrival_ms``）。核对不相等时保留原值、写出差额并标记
``consistent=False``，任何阶段都不静默改写段时长。
"""

from __future__ import annotations
import hashlib
import json
import math
from typing import Any

from . import SCHEMA_VERSION

SURGE_RATIO_THRESHOLD = 1.8
MODEL_QC_BOTTLENECK_MS = 80_000
DEVICE_TOTAL_BOTTLENECK_MS = 100_000
QUOTA_REDUCTION_BASE_PCT = 10

DEFAULT_POLICY: dict[str, Any] = {
    "surge_ratio_threshold": SURGE_RATIO_THRESHOLD,
    "model_qc_bottleneck_ms": MODEL_QC_BOTTLENECK_MS,
    "device_total_bottleneck_ms": DEVICE_TOTAL_BOTTLENECK_MS,
}


def canonical_bytes(obj: Any) -> bytes:
    """确定性 canonical JSON：键排序、紧凑分隔、不转义非 ASCII。"""
    return json.dumps(
        obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def canonical_checksum(obj: Any) -> str:
    return hashlib.sha256(canonical_bytes(obj)).hexdigest()


def _policy(policy: dict[str, Any] | None) -> dict[str, Any]:
    merged = dict(DEFAULT_POLICY)
    if policy:
        merged.update(policy)
    return merged


def attribute_requests(dataset: dict[str, Any]) -> list[dict[str, Any]]:
    """按批次时间片切分每个请求区间，返回按 (完成时刻, 请求标识) 稳定排序的分解记录。"""
    slices_by_id = {s["slice_id"]: s for s in dataset["time_slices"]}
    decomps: list[dict[str, Any]] = []
    for req in dataset["requests"]:
        slice_row = slices_by_id[req["batch_id"]]
        arrival_ms = int(req["arrival_ms"])
        completion_ms = int(req["completion_ms"])
        slice_start = int(slice_row["start_ms"])
        slice_end = int(slice_row["end_ms"])

        queue_ms = slice_start - arrival_ms
        compute_ms = slice_end - slice_start
        comm_ms = completion_ms - slice_end
        segment_sum_ms = queue_ms + compute_ms + comm_ms

        if "total_latency_ms" in req and req["total_latency_ms"] is not None:
            total_latency_ms = int(req["total_latency_ms"])
        else:
            total_latency_ms = completion_ms - arrival_ms
        timestamp_span_ms = completion_ms - arrival_ms
        delta_ms = segment_sum_ms - total_latency_ms

        non_negative = queue_ms >= 0 and compute_ms >= 0 and comm_ms >= 0
        consistent = bool(delta_ms == 0 and non_negative)
        reasons: list[str] = []
        if delta_ms != 0:
            reasons.append(
                f"三段和 {segment_sum_ms} != 记录总延迟 {total_latency_ms}，差额 {delta_ms:+d}ms"
            )
        if not non_negative:
            reasons.append("存在负段时长（到达/批次/完成时刻关系异常）")

        decomps.append({
            "request_id": req["request_id"],
            "model_id": req["model_id"],
            "device_id": req.get("device_id", slice_row["device_id"]),
            "batch_id": req["batch_id"],
            "batch_size": int(req["batch_size"]),
            "arrival_ms": arrival_ms,
            "slice_start_ms": slice_start,
            "slice_end_ms": slice_end,
            "completion_ms": completion_ms,
            "timestamp_span_ms": timestamp_span_ms,
            "total_latency_ms": total_latency_ms,
            "queue_ms": int(queue_ms),
            "compute_ms": int(compute_ms),
            "comm_ms": int(comm_ms),
            "segment_sum_ms": int(segment_sum_ms),
            "delta_ms": int(delta_ms),
            "consistent": consistent,
            "inconsistency_reason": "；".join(reasons),
            "slice_id": slice_row["slice_id"],
            "evidence_id": slice_row["evidence_id"],
            "slice_seq": int(slice_row["slice_seq"]),
            "device_slice_seq": int(slice_row.get("device_slice_seq", slice_row["slice_seq"])),
            "slice_label": slice_row.get("slice_label", slice_row["slice_id"]),
        })

    decomps.sort(key=lambda row: (row["completion_ms"], row["request_id"]))
    for interval_seq, row in enumerate(decomps, start=1):
        row["interval_seq"] = interval_seq
        row["interval_id"] = f"IVL-{interval_seq:05d}"
    return decomps


def inconsistent_records(decomps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """需求 3：输出区间不一致请求的明细与差额（按区间序号稳定）。"""
    return [
        {
            "interval_seq": d["interval_seq"],
            "interval_id": d["interval_id"],
            "request_id": d["request_id"],
            "model_id": d["model_id"],
            "device_id": d["device_id"],
            "slice_id": d["slice_id"],
            "evidence_id": d["evidence_id"],
            "slice_seq": d["slice_seq"],
            "arrival_ms": d["arrival_ms"],
            "slice_start_ms": d["slice_start_ms"],
            "slice_end_ms": d["slice_end_ms"],
            "completion_ms": d["completion_ms"],
            "queue_ms": d["queue_ms"],
            "compute_ms": d["compute_ms"],
            "comm_ms": d["comm_ms"],
            "segment_sum_ms": d["segment_sum_ms"],
            "total_latency_ms": d["total_latency_ms"],
            "delta_ms": d["delta_ms"],
            "detail": d["inconsistency_reason"],
        }
        for d in decomps if not d["consistent"]
    ]


def rank_models(
    decomps: list[dict[str, Any]],
    dataset: dict[str, Any],
    memory_markers: list[dict[str, Any]],
    policy: dict[str, Any],
) -> list[dict[str, Any]]:
    """模型维度汇总：瓶颈键 = 排队 + 通信之和；键降序，模型标识字典序升序兜底。"""
    device_of_model = {m["model_id"]: m["device_id"] for m in dataset["models"]}
    mem_by_model = {m["model_id"]: m for m in memory_markers}
    acc: dict[str, dict[str, int]] = {
        m["model_id"]: {"request_count": 0, "queue_ms": 0, "compute_ms": 0, "comm_ms": 0}
        for m in dataset["models"]
    }
    for d in decomps:
        bucket = acc.setdefault(d["model_id"], {
            "request_count": 0, "queue_ms": 0, "compute_ms": 0, "comm_ms": 0})
        bucket["request_count"] += 1
        bucket["queue_ms"] += d["queue_ms"]
        bucket["compute_ms"] += d["compute_ms"]
        bucket["comm_ms"] += d["comm_ms"]

    rows: list[dict[str, Any]] = []
    for model in dataset["models"]:
        model_id = model["model_id"]
        bucket = acc[model_id]
        qc_ms = bucket["queue_ms"] + bucket["comm_ms"]
        total_ms = bucket["queue_ms"] + bucket["compute_ms"] + bucket["comm_ms"]
        mem = mem_by_model.get(model_id)
        rows.append({
            "rank_key": "model_queue_comm_ms",
            "model_id": model_id,
            "device_id": device_of_model.get(model_id, model.get("device_id")),
            "model_kind": model.get("model_kind", ""),
            "request_count": bucket["request_count"],
            "queue_ms": bucket["queue_ms"],
            "compute_ms": bucket["compute_ms"],
            "comm_ms": bucket["comm_ms"],
            "queue_comm_ms": qc_ms,
            "total_three_segment_ms": total_ms,
            "mem_peak_mb": mem["peak_mb"] if mem else None,
            "mem_peak_time_ms": mem["over_time_ms"] if mem else None,
            "mem_quota_mb": mem["quota_mb"] if mem else None,
            "mem_boundary": mem["boundary"] if mem else "WITHIN",
            "bottleneck": bool(qc_ms >= policy["model_qc_bottleneck_ms"]),
            "bottleneck_threshold_ms": policy["model_qc_bottleneck_ms"],
        })
    rows.sort(key=lambda r: (-r["queue_comm_ms"], r["model_id"]))
    for rank, row in enumerate(rows, start=1):
        row["rank"] = rank
    return rows


def rank_devices(
    decomps: list[dict[str, Any]],
    dataset: dict[str, Any],
    mem_marker_devices: set[str],
    policy: dict[str, Any],
) -> list[dict[str, Any]]:
    """设备维度汇总：瓶颈键 = 承载请求三段时长之和；键降序，设备标识字典序兜底。"""
    node_of_device = {d["device_id"]: d.get("node_id", "") for d in dataset["devices"]}
    quota_of_device = {d["device_id"]: int(d["mem_quota_mb"]) for d in dataset["devices"]}
    acc: dict[str, dict[str, int]] = {
        d["device_id"]: {"request_count": 0, "queue_ms": 0, "compute_ms": 0, "comm_ms": 0}
        for d in dataset["devices"]
    }
    for d in decomps:
        bucket = acc.setdefault(d["device_id"], {
            "request_count": 0, "queue_ms": 0, "compute_ms": 0, "comm_ms": 0})
        bucket["request_count"] += 1
        bucket["queue_ms"] += d["queue_ms"]
        bucket["compute_ms"] += d["compute_ms"]
        bucket["comm_ms"] += d["comm_ms"]

    rows: list[dict[str, Any]] = []
    for device in dataset["devices"]:
        device_id = device["device_id"]
        bucket = acc[device_id]
        total_ms = bucket["queue_ms"] + bucket["compute_ms"] + bucket["comm_ms"]
        load_bottleneck = total_ms >= policy["device_total_bottleneck_ms"]
        memory_host_marker = device_id in mem_marker_devices
        rows.append({
            "rank_key": "device_three_segment_total_ms",
            "device_id": device_id,
            "node_id": node_of_device.get(device_id, ""),
            "gpu_model": device.get("gpu_model", ""),
            "mem_quota_mb": quota_of_device[device_id],
            "request_count": bucket["request_count"],
            "queue_ms": bucket["queue_ms"],
            "compute_ms": bucket["compute_ms"],
            "comm_ms": bucket["comm_ms"],
            "total_three_segment_ms": total_ms,
            "load_bottleneck": bool(load_bottleneck),
            "memory_host_marker": bool(memory_host_marker),
            "bottleneck": bool(load_bottleneck or memory_host_marker),
            "bottleneck_threshold_ms": policy["device_total_bottleneck_ms"],
        })
    rows.sort(key=lambda r: (-r["total_three_segment_ms"], r["device_id"]))
    for rank, row in enumerate(rows, start=1):
        row["rank"] = rank
    return rows


def mark_memory_boundaries(dataset: dict[str, Any]) -> list[dict[str, Any]]:
    """需求 5：每模型峰值对照设备配额，标记恰好相等与严格超过两种边界。"""
    quota_by_device = {d["device_id"]: int(d["mem_quota_mb"]) for d in dataset["devices"]}
    samples_by_model: dict[str, list[dict[str, Any]]] = {}
    for sample in dataset["mem_samples"]:
        samples_by_model.setdefault(sample["model_id"], []).append(sample)

    markers: list[dict[str, Any]] = []
    for model in dataset["models"]:
        model_id = model["model_id"]
        device_id = model["device_id"]
        samples = samples_by_model.get(model_id, [])
        if not samples:
            continue
        peak_sample = sorted(
            samples,
            key=lambda s: (-int(s["mem_mb"]), int(s["logical_ms"]), s["sample_id"]),
        )[0]
        peak_mb = int(peak_sample["mem_mb"])
        quota_mb = quota_by_device[device_id]
        overage_mb = peak_mb - quota_mb
        if overage_mb > 0:
            boundary = "STRICT_EXCEED"
        elif overage_mb == 0:
            boundary = "EQUAL_QUOTA"
        else:
            continue
        markers.append({
            "marker_id": f"MEMMARK-{model_id}",
            "model_id": model_id,
            "device_id": device_id,
            "sample_id": peak_sample["sample_id"],
            "over_time_ms": int(peak_sample["logical_ms"]),
            "peak_mb": peak_mb,
            "quota_mb": quota_mb,
            "overage_mb": int(overage_mb),
            "overage_ratio": round(overage_mb / quota_mb, 4),
            "boundary": boundary,
            "compute_util_pct_at_peak": int(peak_sample.get("compute_util_pct", 0)),
            "evidence_ref": f"MEM:{peak_sample['sample_id']}@{int(peak_sample['logical_ms'])}ms",
        })
    markers.sort(key=lambda m: (m["over_time_ms"], m["model_id"]))
    for seq, marker in enumerate(markers, start=1):
        marker["marker_seq"] = seq
    return markers


def _interval_overlaps_window(decomp: dict[str, Any], window: dict[str, Any]) -> bool:
    """通信等待区间 [slice_end_ms, completion_ms) 与窗 [start, end) 是否相交。"""
    comm_start = int(decomp["slice_end_ms"])
    comm_end = int(decomp["completion_ms"])
    return comm_start < int(window["window_end_ms"]) and comm_end > int(window["window_start_ms"])


def detect_comm_hotspots(
    dataset: dict[str, Any],
    decomps: list[dict[str, Any]],
    threshold: float,
) -> list[dict[str, Any]]:
    """需求 6：相邻窗比值突增检测，并关联窗内处于通信等待的模型。"""
    windows = sorted(dataset["comm_windows"], key=lambda w: int(w["window_seq"]))
    records_by_window: dict[str, list[dict[str, Any]]] = {}
    for record in dataset["comm_records"]:
        records_by_window.setdefault(record["window_id"], []).append(record)

    hotspots: list[dict[str, Any]] = []
    for index, window in enumerate(windows):
        if index == 0:
            continue
        previous = windows[index - 1]
        previous_traffic = int(previous["traffic_mb"])
        traffic = int(window["traffic_mb"])
        if previous_traffic <= 0:
            continue
        ratio = traffic / previous_traffic
        if ratio < threshold:
            continue

        overlapping = [d for d in decomps if _interval_overlaps_window(d, window)]
        associated_models = sorted({d["model_id"] for d in overlapping})
        associated_requests = sorted({d["request_id"] for d in overlapping})
        record_ids = sorted(r["record_id"] for r in records_by_window.get(window["window_id"], []))
        hotspots.append({
            "hotspot_id": f"HOTSPOT-{window['window_id']}",
            "window_id": window["window_id"],
            "window_seq": int(window["window_seq"]),
            "window_start_ms": int(window["window_start_ms"]),
            "window_end_ms": int(window["window_end_ms"]),
            "prev_window_id": previous["window_id"],
            "prev_window_seq": int(previous["window_seq"]),
            "prev_traffic_mb": previous_traffic,
            "traffic_mb": traffic,
            "ratio": round(ratio, 4),
            "threshold": threshold,
            "associated_model_ids": associated_models,
            "associated_request_ids": associated_requests,
            "comm_record_ids": record_ids,
            "evidence_ref": f"COMM:{window['window_id']}",
        })
    hotspots.sort(key=lambda h: (h["window_seq"], h["window_id"]))
    for seq, hotspot in enumerate(hotspots, start=1):
        hotspot["hotspot_seq"] = seq
    return hotspots


def _top_interval_evidence(
    decomps: list[dict[str, Any]],
    key_fn,
    limit: int = 2,
) -> list[dict[str, str]]:
    ordered = sorted(decomps, key=lambda d: (-key_fn(d), d["interval_seq"]))[:limit]
    refs: list[dict[str, str]] = []
    for d in ordered:
        refs.append({"kind": "interval", "ref": f"IVL:{d['interval_id']}",
                     "detail": f"{d['request_id']} 区间序号 {d['interval_id']}"})
        refs.append({"kind": "occupancy_evidence", "ref": f"EVID:{d['evidence_id']}",
                     "detail": f"时间片 {d['slice_label']}（序号 {d['slice_seq']}）"})
    return refs


def _dedupe_evidence(evidence: list[dict[str, str]]) -> list[dict[str, str]]:
    """按证据引用标识去重并保持首次出现顺序（多模型共用设备时窗证据可能重复）。"""
    seen: set[str] = set()
    unique: list[dict[str, str]] = []
    for item in evidence:
        if item["ref"] not in seen:
            seen.add(item["ref"])
            unique.append(item)
    return unique


def build_markers_and_recommendations(
    dataset: dict[str, Any],
    decomps: list[dict[str, Any]],
    model_rows: list[dict[str, Any]],
    device_rows: list[dict[str, Any]],
    memory_markers: list[dict[str, Any]],
    hotspots: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    """生成统一标记、带证据行的建议以及覆盖核对结果。"""
    decomps_by_model: dict[str, list[dict[str, Any]]] = {}
    decomps_by_device: dict[str, list[dict[str, Any]]] = {}
    for d in decomps:
        decomps_by_model.setdefault(d["model_id"], []).append(d)
        decomps_by_device.setdefault(d["device_id"], []).append(d)

    mem_by_model = {m["model_id"]: m for m in memory_markers}
    mem_by_device: dict[str, list[dict[str, Any]]] = {}
    for marker in memory_markers:
        mem_by_device.setdefault(marker["device_id"], []).append(marker)
    hotspots_by_model: dict[str, list[dict[str, Any]]] = {}
    for hotspot in hotspots:
        for model_id in hotspot["associated_model_ids"]:
            hotspots_by_model.setdefault(model_id, []).append(hotspot)
    hotspots_by_device: dict[str, list[dict[str, Any]]] = {}
    for hotspot in hotspots:
        for model_id in hotspot["associated_model_ids"]:
            model_device = next((m["device_id"] for m in dataset["models"]
                                 if m["model_id"] == model_id), None)
            if model_device:
                bucket = hotspots_by_device.setdefault(model_device, [])
                if not any(existing["window_id"] == hotspot["window_id"] for existing in bucket):
                    bucket.append(hotspot)

    markers: list[dict[str, Any]] = []
    for marker in memory_markers:
        markers.append({
            "marker_id": marker["marker_id"],
            "kind": "MEMORY_BOUNDARY",
            "subject_type": "model",
            "subject_id": marker["model_id"],
            "severity": "high" if marker["boundary"] == "STRICT_EXCEED" else "medium",
            "title": f"显存{('严格超配额' if marker['boundary'] == 'STRICT_EXCEED' else '恰好等于配额')}",
            "detail": (f"{marker['model_id']} 在 {marker['over_time_ms']}ms 峰值 "
                       f"{marker['peak_mb']}MB，配额 {marker['quota_mb']}MB，"
                       f"幅度 {marker['overage_mb']:+d}MB"),
            "evidence_refs": [marker["evidence_ref"]],
        })
    for row in model_rows:
        if row["bottleneck"]:
            markers.append({
                "marker_id": f"QCMARK-{row['model_id']}",
                "kind": "MODEL_QUEUE_COMM_BOTTLENECK",
                "subject_type": "model",
                "subject_id": row["model_id"],
                "severity": "high" if row["queue_comm_ms"] >= 2 * row["bottleneck_threshold_ms"] else "medium",
                "title": "模型排队+通信等待时长超阈值",
                "detail": (f"{row['model_id']} 排队 {row['queue_ms']}ms + 通信 "
                           f"{row['comm_ms']}ms = {row['queue_comm_ms']}ms，"
                           f"阈值 {row['bottleneck_threshold_ms']}ms"),
                "evidence_refs": [f"MODEL-SUMMARY:{row['model_id']}"],
            })
    for hotspot in hotspots:
        markers.append({
            "marker_id": f"COMMMARK-{hotspot['window_id']}",
            "kind": "COMM_SURGE",
            "subject_type": "window",
            "subject_id": hotspot["window_id"],
            "severity": "high",
            "title": "跨设备通信量突增窗",
            "detail": (f"{hotspot['window_id']} 流量 {hotspot['traffic_mb']}MB，"
                       f"前窗 {hotspot['prev_window_id']} {hotspot['prev_traffic_mb']}MB，"
                       f"比值 {hotspot['ratio']} >= {hotspot['threshold']}；"
                       f"关联模型 {','.join(hotspot['associated_model_ids']) or '无'}"),
            "evidence_refs": [hotspot["evidence_ref"]] + hotspot["comm_record_ids"][:3],
        })
    for row in device_rows:
        if row["bottleneck"]:
            reasons = []
            if row["load_bottleneck"]:
                reasons.append(f"三段总时长 {row['total_three_segment_ms']}ms >= 阈值 "
                               f"{row['bottleneck_threshold_ms']}ms")
            if row["memory_host_marker"]:
                reasons.append("承载显存边界模型")
            markers.append({
                "marker_id": f"DEVMARK-{row['device_id']}",
                "kind": "DEVICE_LOAD_BOTTLENECK",
                "subject_type": "device",
                "subject_id": row["device_id"],
                "severity": "high" if row["load_bottleneck"] else "medium",
                "title": "设备承载瓶颈",
                "detail": f"{row['device_id']}：" + "；".join(reasons),
                "evidence_refs": [f"DEVICE-SUMMARY:{row['device_id']}"],
            })
    for d in decomps:
        if not d["consistent"]:
            markers.append({
                "marker_id": f"INCONMARK-{d['request_id']}",
                "kind": "INTERVAL_INCONSISTENT",
                "subject_type": "request",
                "subject_id": d["request_id"],
                "severity": "high",
                "title": "请求三区间不一致",
                "detail": d["inconsistency_reason"],
                "evidence_refs": [f"IVL:{d['interval_id']}", f"EVID:{d['evidence_id']}"],
            })

    markers.sort(key=lambda m: (
        {"MEMORY_BOUNDARY": 0, "MODEL_QUEUE_COMM_BOTTLENECK": 1,
         "COMM_SURGE": 2, "DEVICE_LOAD_BOTTLENECK": 3,
         "INTERVAL_INCONSISTENT": 4}[m["kind"]],
        m["subject_id"], m["marker_id"]))
    for seq, marker in enumerate(markers, start=1):
        marker["marker_seq"] = seq

    # ---- 被标记的模型 / 设备集合（建议覆盖口径）----
    marked_model_ids = set()
    for marker in memory_markers:
        marked_model_ids.add(marker["model_id"])
    for row in model_rows:
        if row["bottleneck"]:
            marked_model_ids.add(row["model_id"])
    for hotspot in hotspots:
        marked_model_ids.update(hotspot["associated_model_ids"])

    marked_device_ids = {row["device_id"] for row in device_rows if row["bottleneck"]}

    quota_by_device = {d["device_id"]: int(d["mem_quota_mb"]) for d in dataset["devices"]}
    peak_by_model = {row["model_id"]: row["mem_peak_mb"] for row in model_rows}

    recommendations: list[dict[str, Any]] = []

    # 模型维度：配额缩减建议（每条都带请求区间 / 证据行 / 超限时刻 / 通信窗证据）
    for model_id in sorted(marked_model_ids):
        row = next(r for r in model_rows if r["model_id"] == model_id)
        mem = mem_by_model.get(model_id)
        model_hotspots = hotspots_by_model.get(model_id, [])
        evidence: list[dict[str, str]] = []

        if mem is not None:
            evidence.append({"kind": "memory_over_time", "ref": mem["evidence_ref"],
                             "detail": f"超限逻辑时刻 {mem['over_time_ms']}ms，幅度 {mem['overage_mb']:+d}MB"})
        for hotspot in model_hotspots:
            evidence.append({"kind": "comm_window", "ref": hotspot["evidence_ref"],
                             "detail": f"比值 {hotspot['ratio']}，窗 {hotspot['window_start_ms']}-{hotspot['window_end_ms']}ms"})
        evidence.extend(_top_interval_evidence(
            decomps_by_model.get(model_id, []),
            lambda d: d["queue_ms"] + d["comm_ms"], limit=2))
        evidence = _dedupe_evidence(evidence)

        if mem is not None and mem["boundary"] == "STRICT_EXCEED":
            action = "REDUCE_CONCURRENCY_QUOTA"
            priority = "high"
            reduction_pct = min(
                50, max(QUOTA_REDUCTION_BASE_PCT,
                        math.ceil(mem["overage_mb"] / mem["quota_mb"] * 100) + 5))
            title = f"缩减 {model_id} 并发配额（显存严格超配额）"
            rationale = (f"峰值 {mem['peak_mb']}MB 严格超过 {row['device_id']} 配额 "
                         f"{mem['quota_mb']}MB（+{mem['overage_mb']}MB，时刻 "
                         f"{mem['over_time_ms']}ms）；建议并发配额下调约 {reduction_pct}%，"
                         f"并同步缩小分子批以消除显存争用。")
        elif mem is not None and mem["boundary"] == "EQUAL_QUOTA":
            action = "REDUCE_CONCURRENCY_QUOTA"
            priority = "medium"
            reduction_pct = QUOTA_REDUCTION_BASE_PCT
            title = f"预防性缩减 {model_id} 并发配额（显存恰好顶满）"
            rationale = (f"峰值 {mem['peak_mb']}MB 恰好等于 {row['device_id']} 配额 "
                         f"{mem['quota_mb']}MB（时刻 {mem['over_time_ms']}ms），无余量吸收采样抖动；"
                         f"建议并发配额下调约 {reduction_pct}% 保留安全水位。")
        elif row["bottleneck"]:
            action = "REDUCE_CONCURRENCY_QUOTA"
            priority = "high" if row["queue_comm_ms"] >= 2 * row["bottleneck_threshold_ms"] else "medium"
            reduction_pct = min(40, QUOTA_REDUCTION_BASE_PCT
                                + (row["queue_comm_ms"] // 30_000) * 10)
            title = f"缩减 {model_id} 并发配额（排队+通信瓶颈）"
            rationale = (f"该模型排队 {row['queue_ms']}ms 与通信等待 {row['comm_ms']}ms "
                         f"合计 {row['queue_comm_ms']}ms（阈值 "
                         f"{row['bottleneck_threshold_ms']}ms），排队堆积明显；"
                         f"建议并发配额下调约 {reduction_pct}% 以压低在途请求数。")
        else:
            action = "REDUCE_CONCURRENCY_QUOTA"
            priority = "medium"
            reduction_pct = 15
            window_refs = ",".join(h["window_id"] for h in model_hotspots)
            title = f"缩减 {model_id} 并发配额（关联通信突增窗）"
            rationale = (f"该模型在通信突增窗 {window_refs} 内处于通信等待，"
                         f"跨设备流量突增放大等待；建议并发配额下调约 {reduction_pct}%，"
                         f"降低通信扇出与争用。")

        recommendations.append({
            "rec_id": f"REC-QUOTA-{model_id}",
            "action": action,
            "subject_type": "model",
            "subject_id": model_id,
            "device_id": row["device_id"],
            "priority": priority,
            "title": title,
            "rationale": rationale,
            "suggested_reduction_pct": int(reduction_pct),
            "target_device_id": None,
            "evidence_refs": [e["ref"] for e in evidence],
            "evidence_detail": evidence,
        })

    # 设备维度：迁移建议（源设备 -> 台账内满足主模型显存峰值的最优目标设备）
    for device_id in sorted(marked_device_ids):
        drow = next(r for r in device_rows if r["device_id"] == device_id)
        device_decomps = decomps_by_device.get(device_id, [])
        device_mem = mem_by_device.get(device_id, [])
        device_hotspots = hotspots_by_device.get(device_id, [])

        strict = [m for m in device_mem if m["boundary"] == "STRICT_EXCEED"]
        if strict:
            primary = max(strict, key=lambda m: (m["overage_mb"], m["model_id"]))
            primary_model_id = primary["model_id"]
            primary_peak = primary["peak_mb"]
        else:
            model_qc = {}
            for d in device_decomps:
                model_qc[d["model_id"]] = model_qc.get(d["model_id"], 0) + d["queue_ms"] + d["comm_ms"]
            if model_qc:
                primary_model_id = sorted(model_qc, key=lambda mid: (-model_qc[mid], mid))[0]
                primary_peak = peak_by_model.get(primary_model_id) or 0
            else:
                # 设备被标记但该设备暂无请求段时，以承载的显存边界模型为主因。
                primary_marker = device_mem[0] if device_mem else None
                primary_model_id = primary_marker["model_id"] if primary_marker else ""
                primary_peak = int(primary_marker["peak_mb"]) if primary_marker else 0

        candidates = []
        for dev in dataset["devices"]:
            target_id = dev["device_id"]
            if target_id == device_id:
                continue
            quota = quota_by_device[target_id]
            if quota >= int(primary_peak):
                candidates.append((quota - int(primary_peak), target_id, quota))
        candidates.sort(key=lambda c: (-c[0], c[1]))
        target_device_id = candidates[0][1] if candidates else None

        evidence: list[dict[str, str]] = []
        for marker in device_mem:
            evidence.append({"kind": "memory_over_time", "ref": marker["evidence_ref"],
                             "detail": f"承载模型 {marker['model_id']} 显存边界"})
        for hotspot in device_hotspots:
            evidence.append({"kind": "comm_window", "ref": hotspot["evidence_ref"],
                             "detail": f"突增比值 {hotspot['ratio']}"})
        evidence.extend(_top_interval_evidence(
            device_decomps, lambda d: d["queue_ms"] + d["compute_ms"] + d["comm_ms"], limit=3))
        evidence = _dedupe_evidence(evidence)

        if target_device_id is not None:
            target_quota = quota_by_device[target_device_id]
            target_headroom = target_quota - int(primary_peak)
            title = f"将 {device_id} 上的 {primary_model_id} 迁移至 {target_device_id}"
            rationale = (f"源设备 {device_id} 三段总时长 {drow['total_three_segment_ms']}ms"
                         f"（排队 {drow['queue_ms']}/计算 {drow['compute_ms']}/通信 {drow['comm_ms']}）"
                         + ("，且承载显存边界模型；" if drow["memory_host_marker"] else "；")
                         + f"主因模型 {primary_model_id} 峰值 {primary_peak}MB，"
                         f"候选目标 {target_device_id} 配额 {target_quota}MB、余量 {target_headroom}MB "
                         f"（按余量最大、标识字典序稳定选取）。")
        else:
            title = f"评估迁移 {device_id} 上的 {primary_model_id}（台账内无满足显存的目标）"
            rationale = (f"源设备 {device_id} 达到迁移标记；台账其余设备配额均小于 "
                         f"{primary_model_id} 峰值 {primary_peak}MB，需扩容或引入新设备后再迁移。")

        recommendations.append({
            "rec_id": f"REC-MIGRATE-{device_id}",
            "action": "MIGRATE_DEVICE",
            "subject_type": "device",
            "subject_id": device_id,
            "device_id": device_id,
            "primary_model_id": primary_model_id,
            "priority": "high" if drow["load_bottleneck"] or strict else "medium",
            "title": title,
            "rationale": rationale,
            "suggested_reduction_pct": None,
            "target_device_id": target_device_id,
            "evidence_refs": [e["ref"] for e in evidence],
            "evidence_detail": evidence,
        })

    recommendations.sort(key=lambda r: (
        0 if r["action"] == "REDUCE_CONCURRENCY_QUOTA" else 1, r["subject_id"], r["rec_id"]))
    for seq, rec in enumerate(recommendations, start=1):
        rec["rec_seq"] = seq

    recommended_model_ids = {r["subject_id"] for r in recommendations
                             if r["subject_type"] == "model"}
    recommended_device_ids = {r["subject_id"] for r in recommendations
                              if r["subject_type"] == "device"}
    coverage = {
        "marked_model_ids": sorted(marked_model_ids),
        "recommended_model_ids": sorted(recommended_model_ids),
        "missing_model_ids": sorted(marked_model_ids - recommended_model_ids),
        "marked_device_ids": sorted(marked_device_ids),
        "recommended_device_ids": sorted(recommended_device_ids),
        "missing_device_ids": sorted(marked_device_ids - recommended_device_ids),
        "recommendation_count": len(recommendations),
        "complete": bool(not (marked_model_ids - recommended_model_ids)
                         and not (marked_device_ids - recommended_device_ids)),
    }
    return markers, recommendations, coverage


def build_analysis(dataset: dict[str, Any], policy: dict[str, Any] | None = None) -> dict[str, Any]:
    """执行完整归因，返回可 JSON 序列化、可校验摘要的结果束（bundle）。"""
    pol = _policy(policy)
    decomps = attribute_requests(dataset)
    inconsistent = inconsistent_records(decomps)
    memory_markers = mark_memory_boundaries(dataset)
    mem_marker_devices = {m["device_id"] for m in memory_markers}
    model_rows = rank_models(decomps, dataset, memory_markers, pol)
    device_rows = rank_devices(decomps, dataset, mem_marker_devices, pol)
    hotspots = detect_comm_hotspots(dataset, decomps, float(pol["surge_ratio_threshold"]))
    markers, recommendations, coverage = build_markers_and_recommendations(
        dataset, decomps, model_rows, device_rows, memory_markers, hotspots)

    return {
        "schema_version": SCHEMA_VERSION,
        "generator": dataset.get("generator", "unknown"),
        "seed": int(dataset.get("seed", 0)),
        "window_ms": int(dataset.get("window_ms", 10_000)),
        "policy": pol,
        "counts": {
            "devices": len(dataset["devices"]),
            "models": len(dataset["models"]),
            "time_slices": len(dataset["time_slices"]),
            "requests": len(dataset["requests"]),
            "mem_samples": len(dataset["mem_samples"]),
            "comm_windows": len(dataset["comm_windows"]),
            "comm_records": len(dataset["comm_records"]),
            "decompositions": len(decomps),
            "inconsistent_requests": len(inconsistent),
            "memory_markers": len(memory_markers),
            "comm_hotspots": len(hotspots),
            "markers": len(markers),
            "recommendations": len(recommendations),
        },
        "decompositions": decomps,
        "inconsistent_requests": inconsistent,
        "model_summary": model_rows,
        "device_summary": device_rows,
        "memory_markers": memory_markers,
        "comm_hotspots": hotspots,
        "markers": markers,
        "recommendations": recommendations,
        "coverage": coverage,
    }
