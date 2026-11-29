"""独立验收脚本：显式断言精确失效、基准核对、淘汰与持久化要求。"""

from run import load_config, run_pipeline


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def main():
    cfg = load_config()
    summary = run_pipeline(cfg, "ticket_cache_acceptance.db")

    require(
        summary["loaded"]["ticket_count"] == cfg["ticket_count"],
        "工单装载条数与配置不一致",
    )
    require(
        sum(summary["loaded"]["building_counts"].values())
        == cfg["ticket_count"],
        "按楼栋计数之和不等于工单总数",
    )
    require(summary["phase1"]["hit"] > 0, "重复查询未产生缓存命中")
    require(summary["phase1"]["source"] > 0, "首次查询未产生回源")

    for report in summary["event_reports"]:
        require(report["affected_keys"], f"事件 {report['event_id']} 未失效任何条目")
        require(
            report["unaffected_hit_keys"],
            f"事件 {report['event_id']} 未保留未受影响命中",
        )
        require(
            report["first_difference"] is not None,
            f"事件 {report['event_id']} 未发现失效前后字段差异",
        )
        expected_field = (
            "status"
            if report["reason"] == "ticket_status"
            else "ledger_version"
        )
        require(
            report["first_difference"]["field"] == expected_field,
            f"事件 {report['event_id']} 首个差异字段不正确",
        )

    require(
        summary["invalidation_summary"].get("ticket_status")
        == cfg["status_event_count"],
        "状态回填失效事件数不匹配",
    )
    require(
        summary["invalidation_summary"].get("facility_ledger")
        == cfg["facility_event_count"],
        "设施台账失效事件数不匹配",
    )
    require(summary["eviction_count"] > 0, "容量淘汰未发生")
    require(
        summary["restart"]["entry_count"] <= cfg["cache_capacity"],
        "重启后缓存条目超过容量",
    )
    require(summary["restart"]["all_hit"], "重启后缓存条目未全部命中")
    require(summary["restart"]["stats_persisted"], "重启后统计未持久化")
    require(
        summary["integrity"]["entry_count"] <= cfg["cache_capacity"],
        "最终缓存条目超过容量",
    )

    total_requests = sum(row["request_count"] for row in summary["stats_dimension"])
    require(
        total_requests
        == summary["totals"]["hit"] + summary["totals"]["source"],
        "分维度统计之和与总计不一致",
    )
    print("== 验收结论 ==")
    print(
        "装载:",
        f"{summary['loaded']['facility_count']} 设施 /",
        f"{summary['loaded']['ticket_count']} 工单",
    )
    print(
        "首轮:",
        f"回源 {summary['phase1']['source']} 次,",
        f"命中 {summary['phase1']['hit']} 次",
    )
    print(
        "失效:",
        f"状态事件 {summary['invalidation_summary']['ticket_status']} 条,",
        f"台账事件 {summary['invalidation_summary']['facility_ledger']} 条",
    )
    print(
        "总计:",
        f"回源 {summary['totals']['source']} 次,",
        f"命中 {summary['totals']['hit']} 次,",
        f"淘汰 {summary['eviction_count']} 次",
    )
    print(
        "重启:",
        f"载入 {summary['restart']['entry_count']} 条,",
        f"全部命中={summary['restart']['all_hit']},",
        f"统计持久化={summary['restart']['stats_persisted']}",
    )
    print("全部验收断言通过")


if __name__ == "__main__":
    main()
