"""Human-readable per-cluster traceback and verification report."""

from __future__ import annotations

from typing import Any

from .persistence import SQLiteStore


def _fmt_time(value: float) -> str:
    return f"{value:.3f}s"


def _validation_lines(validation: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    if not validation:
        return lines
    if validation.get("ok"):
        lines.append("  输入核对: OK")
    else:
        lines.append("  输入核对: FAILED")
        for finding in validation.get("findings", []):
            if finding.get("severity") != "error":
                continue
            locator_parts = []
            for key in ("event_id", "edge", "node_id", "gateway_id"):
                if finding.get(key):
                    locator_parts.append(f"{key}={finding[key]}")
            if finding.get("event_ids"):
                locator_parts.append("event_ids=" + ",".join(finding["event_ids"]))
            if finding.get("event_types"):
                locator_parts.append("event_types=" + ",".join(finding["event_types"]))
            locator = " ".join(locator_parts) or "location=unknown"
            lines.append(
                f"    - [{finding.get('code')}] {locator}: {finding.get('detail', '')}"
            )
    return lines


def build_trace_report(
    result: dict[str, Any],
    store: SQLiteStore,
    input_validation: dict[str, Any] | None = None,
    plan_validation: dict[str, Any] | None = None,
    coverage: dict[str, Any] | None = None,
) -> str:
    meta = result["meta"]
    coverage = coverage or store.coverage_report()
    lines: list[str] = []
    lines.append("=" * 78)
    lines.append("高校公共实验平台 · 故障事件压缩与回溯核对报告")
    lines.append("=" * 78)
    lines.append(
        "样本: seed={seed} variant={variant} window_width={window:.1f}s "
        "similarity_threshold={threshold:.3f}".format(
            seed=meta["seed"],
            variant=meta["variant"],
            window=meta["window_width"],
            threshold=meta["similarity_threshold"],
        )
    )
    lines.append(
        "覆盖率: raw_events={raw} clusters={clusters} compression={ratio:.3f}:1 "
        "mapped={mapped} traced={traced}".format(
            raw=coverage["event_count"],
            clusters=meta["cluster_count"],
            ratio=meta["compression_ratio"],
            mapped=coverage["mapping_count"],
            traced=coverage["trace_count"],
        )
    )
    lines.append("")
    lines.extend(_validation_lines(input_validation or {}))
    if coverage.get("complete"):
        lines.append("  归并映射: 全覆盖，无重复、无遗漏")
    else:
        lines.append(
            "  归并映射: FAILED "
            f"missing={coverage.get('missing_event_ids')} "
            f"extra={coverage.get('extra_event_ids')} "
            f"mismatches={coverage.get('cluster_member_mismatches')}"
        )
    if plan_validation:
        if plan_validation.get("ok"):
            lines.append("  运行核对: OK")
        else:
            lines.append("  运行核对: FAILED")
            lines.extend(_validation_lines(plan_validation))
    consistency = result.get("incremental_consistency", {})
    lines.append(
        "  晚到重算: events={count} unaffected_windows_unchanged={unchanged} "
        "batch_equivalent={batch}".format(
            count=len(result.get("late_records", [])),
            unchanged=all(
                item.get("unaffected_clusters_unchanged", True)
                for item in result.get("late_records", [])
            ),
            batch=consistency.get("matches_batch"),
        )
    )
    verification = result.get("verification", {})
    lines.append(
        "  聚合/路径复算: aggregates={aggregates} propagation={propagation}".format(
            aggregates=verification.get("aggregate_consistent"),
            propagation=verification.get("propagation_consistent"),
        )
    )
    lines.append(f"  拆分记录: {len(result.get('splits', []))}")
    lines.append("")

    for cluster in result["clusters"]:
        aggregate = cluster["aggregate"]
        propagation = cluster["propagation"]
        cluster_id = cluster["cluster_id"]
        trace = store.traceback(cluster_id)
        trace_ids = [item["event_id"] for item in trace]
        expected = sorted(
            cluster["members"], key=lambda item: (item["arrival_seq"], item["event_id"])
        )
        expected_ids = [item["event_id"] for item in expected]
        trace_ok = trace_ids == expected_ids
        lines.append("-" * 78)
        lines.append(
            f"[{cluster_id}] window=W{cluster['window_index']:04d} "
            f"origin={cluster.get('origin_cluster_id', cluster_id)} "
            f"start={_fmt_time(aggregate['start_time'])} end={_fmt_time(aggregate['end_time'])} "
            f"members={aggregate['member_count']}"
        )
        lines.append(
            "  聚合: labs={labs} groups={groups} gateways={gateways} instruments={instruments}".format(
                labs=",".join(aggregate["lab_ids"]),
                groups=",".join(aggregate["group_ids"]),
                gateways=",".join(aggregate["gateway_ids"]),
                instruments=",".join(aggregate["instrument_ids"]) or "-",
            )
        )
        type_sequence = " -> ".join(
            f"{item['event_type']}@{item['event_time']:.2f}"
            for item in aggregate["type_sequence"]
        )
        lines.append(f"  类型序列: {type_sequence}")
        peaks = ", ".join(
            f"{event_type}={value['value']:.3f}({value['event_id']})"
            for event_type, value in sorted(aggregate["peak_values"].items())
        )
        lines.append(f"  峰值: {peaks}")
        markers = ", ".join(
            f"{marker['kind']}@{marker['event_time']:.2f}({marker['event_id']})"
            for marker in aggregate["markers"]
        )
        lines.append(f"  时间线节点: {markers or '-'}")
        lines.append(
            "  成员覆盖: trace={trace_ok} raw={count} arrival_order={arrivals}".format(
                trace_ok=trace_ok,
                count=len(trace),
                arrivals=",".join(str(item["arrival_seq"]) for item in trace),
            )
        )
        if not trace_ok:
            lines.append(f"    FAILED expected={expected_ids} actual={trace_ids}")
        lines.append(
            "  回溯成员: " + ", ".join(f"{item['event_id']}#{item['arrival_seq']}" for item in trace)
        )
        candidates = propagation.get("source_candidates", [])
        if candidates:
            lines.append("  源头候选:")
            for candidate in candidates:
                lines.append(
                    "    {rank}. {event_id} node={node} score={score:.3f} "
                    "basis=[{basis}]".format(
                        rank=candidate["rank"],
                        event_id=candidate["event_id"],
                        node=candidate["node_id"],
                        score=candidate["score"],
                        basis="; ".join(candidate["basis"]),
                    )
                )
            if propagation.get("ambiguous_source"):
                lines.append(f"    歧义标记: {propagation.get('ambiguity_reason')}")
        else:
            lines.append("  源头候选: -")
        paths = propagation.get("paths", [])
        if paths:
            lines.append("  扩散路径:")
            for path in paths:
                lines.append(
                    "    {path_id}: {events} ({start:.2f}s -> {end:.2f}s)".format(
                        path_id=path["path_id"],
                        events=" -> ".join(path["event_ids"]),
                        start=path["start_time"],
                        end=path["end_time"],
                    )
                )
        else:
            lines.append("  扩散路径: -")
        if cluster.get("split_records"):
            lines.append("  拆分记录:")
            for record in cluster["split_records"]:
                if "members_removed" in record:
                    lines.append(
                        "    - removed={members} removed_cluster_map={mapping}".format(
                            members=",".join(record["members_removed"]),
                            mapping=record.get("removed_cluster_map", {}),
                        )
                    )
                else:
                    lines.append(
                        "    - origin={origin} member_event_ids={members} isolated={isolated}".format(
                            origin=record.get("origin_cluster_id"),
                            members=",".join(record.get("member_event_ids", [])),
                            isolated=record.get("isolated"),
                        )
                    )
                    for basis in record.get("basis", []):
                        lines.append(f"      * {basis.get('detail', basis.get('criterion'))}")
        else:
            lines.append("  拆分记录: -")
        lines.append("")

    lines.append("=" * 78)
    lines.append("晚到重算明细:")
    if not result.get("late_records"):
        lines.append("  - 无晚到事件")
    for record in result.get("late_records", []):
        diff = record["diff"]
        lines.append(
            "  - {event_id} arrival={arrival} -> window=W{window:04d}; "
            "created={created} dissolved={dissolved} changed={changed} "
            "affected={affected}".format(
                event_id=record["event_id"],
                arrival=record["arrival_seq"],
                window=record["window_index"],
                created=",".join(diff["created_cluster_ids"]) or "-",
                dissolved=",".join(diff["dissolved_cluster_ids"]) or "-",
                changed=",".join(item["cluster_id"] for item in diff["changed_clusters"]) or "-",
                affected=",".join(diff["affected_event_ids"]),
            )
        )
        lines.append(
            "    unaffected_windows_unchanged={unchanged}".format(
                unchanged=record["unaffected_clusters_unchanged"],
            )
        )
        for check in record["unaffected_windows"]:
            lines.append(
                "      W{window:04d}: unchanged={unchanged} clusters={before}->{after} "
                "ids={ids_before}->{ids_after} fingerprint={fingerprint_before}->{fingerprint_after}".format(
                    window=check["window_index"],
                    unchanged=check["unchanged"],
                    before=check["cluster_count_before"],
                    after=check["cluster_count_after"],
                    ids_before=",".join(check["cluster_ids_before"]),
                    ids_after=",".join(check["cluster_ids_after"]),
                    fingerprint_before=check["fingerprint_before"],
                    fingerprint_after=check["fingerprint_after"],
                )
            )
    lines.append("")
    lines.append("拆分明细:")
    if not result.get("splits"):
        lines.append("  - 未发现需要拆分的孤立事件")
    for record in result.get("splits", []):
        lines.append(
            "  - origin={origin} new={cluster} members={members} isolated={isolated}".format(
                origin=record.get("origin_cluster_id"),
                cluster=record.get("cluster_id"),
                members=",".join(record.get("member_event_ids", [])),
                isolated=record.get("isolated"),
            )
        )
        for basis in record.get("basis", []):
            lines.append(f"    * {basis.get('detail')}")
    lines.append("")
    lines.append("报告结束")
    return "\n".join(lines) + "\n"


def report_to_json(report: str) -> dict[str, str]:
    return {"text": report}
