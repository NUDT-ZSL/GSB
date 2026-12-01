from __future__ import annotations

from typing import Any

from .common import FLOAT_EPS, CapacityDataError, is_number, parse_timestamp, to_cn_iso


def normalize_capacity(document: dict[str, Any]) -> dict[str, Any]:
    raw_regions = document.get("regions")
    if not isinstance(raw_regions, list) or not raw_regions:
        raise CapacityDataError("容量档案缺少非空 regions 数组")

    regions: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    biases: list[dict[str, Any]] = []

    for index, raw in enumerate(raw_regions):
        if not isinstance(raw, dict):
            raise CapacityDataError(f"容量档案第 {index + 1} 个区域不是对象")
        region_id = raw.get("region_id")
        if not isinstance(region_id, str) or not region_id.strip():
            raise CapacityDataError(f"容量档案第 {index + 1} 个区域缺少 region_id")
        region_id = region_id.strip()
        if region_id in regions:
            raise CapacityDataError(f"容量档案存在重复区域标识: {region_id}")

        numeric_fields = {
            "index_entries": {"minimum": 0},
            "query_quota_qps": {"minimum": 0, "strict": True},
            "avg_entries_scanned_per_query": {"minimum": 0, "strict": True},
            "scan_capacity_entries_per_second": {"minimum": 0, "strict": True},
            "expansion_minutes": {"minimum": 0},
            "historical_peak_qps": {"minimum": 0},
        }
        normalized: dict[str, Any] = dict(raw)
        for field, rule in numeric_fields.items():
            if field not in raw or raw[field] is None:
                if field == "historical_peak_qps":
                    normalized[field] = None
                    biases.append(
                        {
                            "code": "HISTORICAL_PEAK_MISSING",
                            "region_id": region_id,
                            "message": f"区域 {region_id} 缺少 historical_peak_qps，事件峰值校验将仅使用事件自带值",
                        }
                    )
                    continue
                raise CapacityDataError(f"区域 {region_id} 缺少容量字段 {field}")
            value = raw[field]
            if not is_number(value):
                raise CapacityDataError(f"区域 {region_id} 字段 {field} 必须是数字")
            value = float(value)
            if value < rule["minimum"] or (rule.get("strict") and value == 0):
                raise CapacityDataError(f"区域 {region_id} 字段 {field} 必须为正数")
            normalized[field] = value

        if not isinstance(raw.get("allows_write"), bool):
            raise CapacityDataError(f"区域 {region_id} 的 allows_write 必须是布尔值")

        physical_quota = normalized["query_quota_qps"]
        avg_scan = normalized["avg_entries_scanned_per_query"]
        scan_capacity = normalized["scan_capacity_entries_per_second"]
        scan_limited_quota = scan_capacity / avg_scan
        effective_quota = min(physical_quota, scan_limited_quota)
        scan_adjusted = scan_limited_quota < physical_quota - FLOAT_EPS
        normalized.update(
            {
                "region_id": region_id,
                "scan_limited_quota_qps": scan_limited_quota,
                "effective_quota_qps": effective_quota,
                "scan_adjusted": scan_adjusted,
                "physical_to_effective_gap_qps": max(0.0, physical_quota - effective_quota),
            }
        )
        regions[region_id] = normalized
        order.append(region_id)

        if scan_adjusted:
            biases.append(
                {
                    "code": "SCAN_EFFECTIVE_QUOTA_BELOW_PHYSICAL",
                    "region_id": region_id,
                    "physical_quota_qps": physical_quota,
                    "avg_entries_scanned_per_query": avg_scan,
                    "scan_capacity_entries_per_second": scan_capacity,
                    "scan_limited_quota_qps": scan_limited_quota,
                    "effective_quota_qps": effective_quota,
                    "downgraded_qps": physical_quota - effective_quota,
                    "message": (
                        f"{region_id} 扫描吞吐折算配额 {scan_limited_quota:.6f} QPS "
                        f"低于物理配额 {physical_quota:.6f} QPS；核算采用有效配额 "
                        f"{effective_quota:.6f} QPS"
                    ),
                }
            )

    manifest = document.get("manifest")
    if not isinstance(manifest, dict):
        manifest = {}

    entries_sum = sum(region["index_entries"] for region in regions.values())
    quota_sum = sum(region["query_quota_qps"] for region in regions.values())
    manifest_entries = manifest.get("total_index_entries")
    manifest_quota = manifest.get("total_query_quota_qps")

    entry_delta: float | None = None
    quota_delta: float | None = None
    entry_conservation_ok = True
    quota_conservation_ok = True

    if is_number(manifest_entries):
        entry_delta = entries_sum - float(manifest_entries)
        entry_conservation_ok = abs(entry_delta) <= FLOAT_EPS
        if not entry_conservation_ok:
            biases.append(
                {
                    "code": "INDEX_ENTRY_TOTAL_MISMATCH",
                    "entries_sum": entries_sum,
                    "manifest_total_index_entries": float(manifest_entries),
                    "delta": entry_delta,
                    "message": (
                        f"三区索引条目之和 {entries_sum:g} 与档案总条目 "
                        f"{float(manifest_entries):g} 不符，偏差 {entry_delta:g}"
                    ),
                }
            )
    else:
        entry_conservation_ok = False
        biases.append(
            {
                "code": "MANIFEST_INDEX_TOTAL_MISSING",
                "message": "容量档案 manifest 缺少 total_index_entries，无法完成条目总数守恒核对",
            }
        )

    if is_number(manifest_quota):
        quota_delta = quota_sum - float(manifest_quota)
        quota_conservation_ok = abs(quota_delta) <= FLOAT_EPS
        if not quota_conservation_ok:
            biases.append(
                {
                    "code": "QUERY_QUOTA_TOTAL_MISMATCH",
                    "quota_sum": quota_sum,
                    "manifest_total_query_quota_qps": float(manifest_quota),
                    "delta": quota_delta,
                    "message": (
                        f"三区物理查询配额之和 {quota_sum:g} 与档案总配额 "
                        f"{float(manifest_quota):g} 不符，偏差 {quota_delta:g}"
                    ),
                }
            )
    else:
        quota_conservation_ok = False
        biases.append(
            {
                "code": "MANIFEST_QUOTA_TOTAL_MISSING",
                "message": "容量档案 manifest 缺少 total_query_quota_qps，无法完成配额总数守恒核对",
            }
        )

    return {
        "profile_id": document.get("profile_id", "unnamed-capacity-profile"),
        "profile_name": document.get("profile_name", ""),
        "regions": [regions[region_id] for region_id in order],
        "regions_by_id": regions,
        "region_order": order,
        "manifest": manifest,
        "entries_sum": entries_sum,
        "quota_sum": quota_sum,
        "entry_delta": entry_delta,
        "quota_delta": quota_delta,
        "entry_conservation_ok": entry_conservation_ok,
        "quota_conservation_ok": quota_conservation_ok,
        "caliber_biases": biases,
        "conservation_ok": entry_conservation_ok and quota_conservation_ok and not any(
            bias["code"] == "INDEX_ENTRY_TOTAL_MISMATCH" for bias in biases
        ),
    }


def validate_monitoring(monitoring: dict[str, Any], known_region_ids: set[str]) -> None:
    if not isinstance(monitoring, dict):
        raise CapacityDataError("情境缺少 monitoring 对象")
    interval = monitoring.get("sample_interval_seconds")
    if not is_number(interval) or float(interval) <= 0:
        raise CapacityDataError("monitoring.sample_interval_seconds 必须是正数")
    parse_timestamp(monitoring.get("current_observed_at"), "monitoring.current_observed_at")
    samples = monitoring.get("samples")
    if not isinstance(samples, list):
        raise CapacityDataError("monitoring.samples 必须是数组")

    grouped: dict[str, list[tuple[Any, datetime]]] = {}
    for index, sample in enumerate(samples):
        if not isinstance(sample, dict):
            raise CapacityDataError(f"第 {index + 1} 条采样不是对象")
        region_id = sample.get("region_id")
        if region_id not in known_region_ids:
            raise CapacityDataError(f"采样包含未知区域: {region_id!r}")
        qps = sample.get("qps")
        if not is_number(qps) or float(qps) < 0:
            raise CapacityDataError(f"区域 {region_id} 的采样 QPS 必须是非负数字")
        observed_at = parse_timestamp(sample.get("observed_at"), f"samples[{index}].observed_at")
        grouped.setdefault(region_id, []).append((observed_at, float(qps)))

    for region_id, series in grouped.items():
        for previous, current in zip(series, series[1:]):
            if current[0] < previous[0]:
                raise CapacityDataError(f"区域 {region_id} 的 QPS 采样时刻不是单调递增")


def estimate_current_qps(
    region_id: str,
    monitoring: dict[str, Any],
    evaluation_at: datetime,
) -> dict[str, Any]:
    interval_seconds = float(monitoring["sample_interval_seconds"])
    samples: list[tuple[datetime, float]] = []
    for sample in monitoring.get("samples", []):
        if sample.get("region_id") != region_id:
            continue
        observed_at = parse_timestamp(sample["observed_at"], "sample.observed_at")
        samples.append((observed_at, float(sample["qps"])))
    samples.sort(key=lambda item: item[0])
    usable = [(at, qps) for at, qps in samples if at <= evaluation_at]
    if not usable:
        raise CapacityDataError(f"区域 {region_id} 在故障核算时刻前没有可用 QPS 采样")

    latest_at, latest_qps = usable[-1]
    if latest_at == evaluation_at:
        return {
            "region_id": region_id,
            "current_qps": latest_qps,
            "corrected": False,
            "source": "current_sample",
            "source_detail": (
                f"采用 {to_cn_iso(latest_at)} 的当前采样 QPS={latest_qps:g}"
            ),
            "latest_sample_at": to_cn_iso(latest_at),
            "elapsed_seconds": 0.0,
            "elapsed_intervals": 0.0,
            "trend_qps_per_interval": None,
        }

    elapsed_seconds = (evaluation_at - latest_at).total_seconds()
    if len(usable) >= 2:
        previous_at, previous_qps = usable[-2]
        trend_per_interval = latest_qps - previous_qps
        elapsed_intervals = elapsed_seconds / interval_seconds
        corrected_qps = max(0.0, latest_qps + trend_per_interval * elapsed_intervals)
        return {
            "region_id": region_id,
            "current_qps": corrected_qps,
            "corrected": True,
            "source": "aged_linear_trend_from_latest_sample",
            "source_detail": (
                f"无 {to_cn_iso(evaluation_at)} 当前采样；最近采样 {to_cn_iso(latest_at)} "
                f"QPS={latest_qps:g}，前一采样 {to_cn_iso(previous_at)} QPS={previous_qps:g}；"
                f"按采样间隔 {interval_seconds:g}s 得到趋势 {trend_per_interval:g} QPS/间隔，"
                f"老化 {elapsed_seconds:g}s（{elapsed_intervals:.3f} 个间隔）后估计 "
                f"QPS={corrected_qps:.6f}"
            ),
            "latest_sample_at": to_cn_iso(latest_at),
            "previous_sample_at": to_cn_iso(previous_at),
            "latest_qps": latest_qps,
            "previous_qps": previous_qps,
            "elapsed_seconds": elapsed_seconds,
            "elapsed_intervals": elapsed_intervals,
            "trend_qps_per_interval": trend_per_interval,
        }

    return {
        "region_id": region_id,
        "current_qps": latest_qps,
        "corrected": False,
        "source": "latest_sample_without_trend",
        "source_detail": (
            f"只有 {to_cn_iso(latest_at)} 的最近采样 QPS={latest_qps:g}，"
            "缺少前序趋势点，未做外推修正"
        ),
        "latest_sample_at": to_cn_iso(latest_at),
        "elapsed_seconds": elapsed_seconds,
        "elapsed_intervals": elapsed_seconds / interval_seconds,
        "trend_qps_per_interval": None,
    }
