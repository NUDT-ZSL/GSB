"""模板频次统计、固定长度时间桶序列与频次突变标记。"""

from .config import BUCKET_MS, BURST_MEAN_MULTIPLIER, SEVERITY_LABEL

# 单桶至少达到该计数才允许标记突变，避免稀疏背景噪声误报
BURST_MIN_BUCKET_COUNT = 5


def bucket_index(ts_ms):
    return ts_ms // BUCKET_MS


def compute_statistics(events, templates, merge_evidence):
    """返回 (stats_by_template, bursts)，突变口径随结果一并回显。"""
    event_template = {item["event_id"]: item["template_id"] for item in merge_evidence}
    if not events:
        return [], []

    min_bucket = min(bucket_index(event["ts_ms"]) for event in events)
    max_bucket = max(bucket_index(event["ts_ms"]) for event in events)
    bucket_range = list(range(min_bucket, max_bucket + 1))

    members = {template["template_id"]: [] for template in templates}
    for event in events:
        members[event_template[event["event_id"]]].append(event)

    stats, bursts = [], []
    for template in templates:
        template_events = members[template["template_id"]]
        by_device, by_severity = {}, {}
        bucket_counts = {index: 0 for index in bucket_range}
        for event in template_events:
            by_device[event["device_id"]] = by_device.get(event["device_id"], 0) + 1
            label = SEVERITY_LABEL[event["severity"]]
            by_severity[label] = by_severity.get(label, 0) + 1
            bucket_counts[bucket_index(event["ts_ms"])] += 1

        counts = [bucket_counts[index] for index in bucket_range]
        deltas = [counts[0]] + [counts[i] - counts[i - 1] for i in range(1, len(counts))]
        bucket_series = [
            {
                "bucket_index": index,
                "bucket_start_ms": index * BUCKET_MS,
                "count": count,
                "delta_vs_previous": delta,
            }
            for index, count, delta in zip(bucket_range, counts, deltas)
        ]

        template_bursts = []
        cumulative = 0
        for position, entry in enumerate(bucket_series):
            if position == 0:
                continue
            historical_mean = cumulative / position
            count = entry["count"]
            hit = False
            criterion = ""
            if (count >= BURST_MIN_BUCKET_COUNT and historical_mean > 0
                    and count > historical_mean * BURST_MEAN_MULTIPLIER):
                hit = True
                criterion = (f"桶计数 {count} > 历史桶均值 {historical_mean:.3f} "
                             f"× 倍数 {BURST_MEAN_MULTIPLIER}")
            if hit:
                burst = {
                    "template_id": template["template_id"],
                    "concept_id": template["concept_id"],
                    "bucket_index": entry["bucket_index"],
                    "bucket_start_ms": entry["bucket_start_ms"],
                    "count": count,
                    "historical_mean": round(historical_mean, 6),
                    "multiplier": BURST_MEAN_MULTIPLIER,
                    "criterion": criterion,
                }
                template_bursts.append(burst)
                bursts.append(burst)
            cumulative += entry["count"]

        stats.append({
            "template_id": template["template_id"],
            "concept_id": template["concept_id"],
            "total_count": len(template_events),
            "by_device": dict(sorted(by_device.items())),
            "by_severity": dict(sorted(by_severity.items())),
            "bucket_ms": BUCKET_MS,
            "bucket_series": bucket_series,
            "bursts": template_bursts,
        })

    stats.sort(key=lambda item: item["template_id"])
    bursts.sort(key=lambda item: (item["bucket_start_ms"], item["template_id"]))
    return stats, bursts
