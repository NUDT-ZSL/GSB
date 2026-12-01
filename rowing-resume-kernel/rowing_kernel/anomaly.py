"""桨频异常判定窗口的确定性统计。

仅用标准库。窗口按采集时间对齐到固定秒数桶，输出每窗口桨频统计与
稳健 z 分数/阈值判定，供晚到补传影响分析与续训段指标可比性核对。
"""

from __future__ import annotations

from datetime import datetime, timezone, timedelta
from statistics import median
from typing import Any, Iterable

from .jsonio import canonical_hash

CST = timezone(timedelta(hours=8))


def parse_time(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=CST)
    return parsed


def _spm(sample: dict[str, Any]) -> float:
    channels = sample.get("channels", {})
    return float(channels.get("stroke_rate_spm", sample.get("stroke_rate_spm", 0.0)))


def evaluate_windows(
    samples: Iterable[dict[str, Any]],
    *,
    window_seconds: int = 60,
    min_samples: int = 4,
    rate_low: float = 18.0,
    rate_high: float = 36.0,
    z_threshold: float = 2.5,
) -> list[dict[str, Any]]:
    """按采集时间分桶，返回确定性的窗口统计与异常判定。"""

    buckets: dict[int, list[dict[str, Any]]] = {}
    for sample in samples:
        moment = parse_time(sample["collected_at"])
        bucket = int(moment.timestamp() // window_seconds) * window_seconds
        buckets.setdefault(bucket, []).append(sample)

    windows: list[dict[str, Any]] = []
    for bucket_epoch in sorted(buckets):
        group = sorted(buckets[bucket_epoch], key=lambda item: item["collected_at"])
        rates = [_spm(item) for item in group]
        rolls = [float(item.get("channels", {}).get("roll_deg", 0.0)) for item in group]
        splits = [float(item.get("channels", {}).get("split_500m_sec", 0.0)) for item in group]
        bucket_start = datetime.fromtimestamp(bucket_epoch, tz=CST)
        windows.append(
            {
                "window_id": bucket_start.strftime("%Y%m%dT%H%M"),
                "bucket_start": bucket_start.isoformat(),
                "sample_count": len(group),
                "complete": len(group) >= min_samples,
                "keys": [item["key"] for item in group],
                "mean_spm": round(sum(rates) / len(rates), 3),
                "min_spm": round(min(rates), 3),
                "max_spm": round(max(rates), 3),
                "mean_split_sec": round(sum(splits) / len(splits), 2),
                "max_abs_roll_deg": round(max(abs(value) for value in rolls), 2),
                "robust_z_mean": None,
                "flagged": False,
                "reasons": [],
            }
        )

    complete_means = [w["mean_spm"] for w in windows if w["complete"]]
    if complete_means:
        center = median(complete_means)
        mad = median(abs(value - center) for value in complete_means) or 1e-9
        for window in windows:
            z = 0.6745 * (window["mean_spm"] - center) / mad
            window["robust_z_mean"] = round(z, 3)
            reasons: list[str] = []
            if window["max_spm"] >= rate_high:
                reasons.append(f"桨频峰值 {window['max_spm']:.1f} spm >= 上限 {rate_high:.0f}")
            if window["min_spm"] <= rate_low:
                reasons.append(f"桨频谷值 {window['min_spm']:.1f} spm <= 下限 {rate_low:.0f}")
            if window["complete"] and abs(z) >= z_threshold:
                reasons.append(f"窗口均值稳健 z={z:.2f} 超过阈值 {z_threshold}")
            if not window["complete"]:
                reasons.append(f"窗口样本数 {window['sample_count']} < 最小完整数 {min_samples}")
            window["flagged"] = bool(reasons) and window["complete"] or any(
                "spm" in reason and "上限" in reason for reason in reasons
            )
            window["reasons"] = reasons
    return windows


def evaluate_shard_windows(
    shard_id: str,
    keys: list[str],
    samples_by_key: dict[str, dict[str, Any]],
    config: dict[str, Any],
) -> dict[str, Any]:
    anomaly_cfg = config.get("anomaly", {})
    samples = [samples_by_key[key] for key in keys if key in samples_by_key]
    windows = evaluate_windows(
        samples,
        window_seconds=int(anomaly_cfg.get("window_seconds", 60)),
        min_samples=int(anomaly_cfg.get("min_samples", 4)),
        rate_low=float(anomaly_cfg.get("stroke_rate_low", 18.0)),
        rate_high=float(anomaly_cfg.get("stroke_rate_high", 36.0)),
        z_threshold=float(anomaly_cfg.get("z_threshold", 2.5)),
    )
    return {
        "shard_id": shard_id,
        "key_count": len(keys),
        "window_count": len(windows),
        "flagged_window_ids": [w["window_id"] for w in windows if w["flagged"]],
        "windows": windows,
    }


def compare_backfill_windows(
    shard_id: str,
    pre_keys: list[str],
    post_keys: list[str],
    samples_by_key: dict[str, dict[str, Any]],
    config: dict[str, Any],
) -> dict[str, Any]:
    """对比补传前后该分片的异常判定窗口变化。"""

    pre = evaluate_shard_windows(shard_id, pre_keys, samples_by_key, config)
    post = evaluate_shard_windows(shard_id, post_keys, samples_by_key, config)
    pre_by_id = {w["window_id"]: w for w in pre["windows"]}
    post_by_id = {w["window_id"]: w for w in post["windows"]}

    changes: list[dict[str, Any]] = []
    for window_id in sorted(post_by_id.keys() | pre_by_id.keys()):
        before = pre_by_id.get(window_id)
        after = post_by_id.get(window_id)
        if before is None:
            kind = "new_window"
        elif after is None:
            kind = "removed_window"
        elif (
            before["mean_spm"] != after["mean_spm"]
            or before["max_spm"] != after["max_spm"]
            or before["flagged"] != after["flagged"]
        ):
            kind = "changed_window"
        else:
            continue
        added_keys = [k for k in (after["keys"] if after else []) if k not in pre_keys]
        changes.append(
            {
                "window_id": window_id,
                "kind": kind,
                "added_keys": added_keys,
                "before": None
                if before is None
                else {
                    "sample_count": before["sample_count"],
                    "mean_spm": before["mean_spm"],
                    "max_spm": before["max_spm"],
                    "flagged": before["flagged"],
                    "reasons": before["reasons"],
                },
                "after": None
                if after is None
                else {
                    "sample_count": after["sample_count"],
                    "mean_spm": after["mean_spm"],
                    "max_spm": after["max_spm"],
                    "flagged": after["flagged"],
                    "reasons": after["reasons"],
                },
            }
        )

    newly_flagged = [
        change["window_id"]
        for change in changes
        if change["kind"] in ("new_window", "changed_window")
        and change["after"] is not None
        and change["after"]["flagged"]
        and not (change["before"] and change["before"]["flagged"])
    ]
    return {
        "shard_id": shard_id,
        "pre_flagged_window_ids": pre["flagged_window_ids"],
        "post_flagged_window_ids": post["flagged_window_ids"],
        "changes": changes,
        "newly_flagged_windows": newly_flagged,
    }


def metric_fingerprint(samples: list[dict[str, Any]], config: dict[str, Any]) -> dict[str, Any]:
    """对一段样本计算异常检测指标摘要与稳定指纹（顺序无关）。"""

    anomaly_cfg = config.get("anomaly", {})
    windows = evaluate_windows(
        samples,
        window_seconds=int(anomaly_cfg.get("window_seconds", 60)),
        min_samples=int(anomaly_cfg.get("min_samples", 4)),
        rate_low=float(anomaly_cfg.get("stroke_rate_low", 18.0)),
        rate_high=float(anomaly_cfg.get("stroke_rate_high", 36.0)),
        z_threshold=float(anomaly_cfg.get("z_threshold", 2.5)),
    )
    rates = [_spm(sample) for sample in samples]
    summary = {
        "sample_count": len(samples),
        "mean_spm": round(sum(rates) / len(rates), 3) if rates else 0.0,
        "max_spm": round(max(rates), 3) if rates else 0.0,
        "min_spm": round(min(rates), 3) if rates else 0.0,
        "window_count": len(windows),
        "flagged_window_count": sum(1 for w in windows if w["flagged"]),
        "window_rows": [
            {
                "window_id": w["window_id"],
                "sample_count": w["sample_count"],
                "mean_spm": w["mean_spm"],
                "max_spm": w["max_spm"],
                "robust_z_mean": w["robust_z_mean"],
                "flagged": w["flagged"],
            }
            for w in windows
        ],
    }
    summary["fingerprint"] = canonical_hash(summary["window_rows"])
    return summary
