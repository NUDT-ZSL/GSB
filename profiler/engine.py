"""工程声明校验与剖析全流程编排。"""

from __future__ import annotations

from .alignment import align_all
from .bottleneck import build_bottlenecks
from .common import (
    RESOURCE_TYPES,
    AlignParams,
    BusinessError,
    E_METRIC_NON_INTEGER,
    E_MISSING_FIELD,
    E_RESOURCE_UNKNOWN,
    Sample,
    Stage,
    byte_key,
    is_plain_int,
)
from .contention import detect_contention
from .hotspots import rank_node_hotspots, rank_stage_hotspots
from .incremental import compare_reports, recompute_incremental
from .tree import build_trees


def _require(payload: dict, field_name: str):
    if field_name not in payload:
        raise BusinessError(E_MISSING_FIELD, f"工程声明缺少必填字段 {field_name}")
    return payload[field_name]


def parse_declaration(declaration: dict) -> dict:
    nodes = _require(declaration, "nodes")
    groups = _require(declaration, "groups")
    jobs = _require(declaration, "jobs")
    series = _require(declaration, "resource_series")
    events = _require(declaration, "stage_events")
    width = _require(declaration, "align_window_width")
    if not is_plain_int(width) or width <= 0:
        from .common import E_WINDOW_INVALID

        raise BusinessError(E_WINDOW_INVALID, f"对齐窗口宽度必须为正整数，实际为 {width!r}")
    step = declaration.get("downsample_step", 1)
    if not is_plain_int(step) or step <= 0:
        from .common import E_DOWNSAMPLE_INVALID

        raise BusinessError(E_DOWNSAMPLE_INVALID, f"下采样步长必须为正整数，实际为 {step!r}")

    node_ids = [node["node_id"] for node in nodes]
    node_set = set(node_ids)
    group_ids = {group["group_id"] for group in groups}
    job_group = {job["job_id"]: job["group_id"] for job in jobs}
    for job_id, group_id in job_group.items():
        if group_id not in group_ids:
            raise BusinessError(E_MISSING_FIELD, f"作业 {job_id} 归属的课题组 {group_id} 未声明")

    samples: list[Sample] = []
    for row in series:
        if row["node_id"] not in node_set:
            raise BusinessError(E_MISSING_FIELD, f"采样节点 {row['node_id']} 不在节点清单中")
        if not is_plain_int(row["t"]):
            raise BusinessError(E_METRIC_NON_INTEGER, f"采样时刻必须为整数: {row}")
        values = row.get("values", {})
        for resource, value in values.items():
            if resource not in RESOURCE_TYPES:
                raise BusinessError(E_RESOURCE_UNKNOWN, f"未知资源类型 {resource}")
            if not is_plain_int(value):
                raise BusinessError(
                    E_METRIC_NON_INTEGER,
                    f"节点 {row['node_id']} 时刻 {row['t']} 资源 {resource} 的度量不是整数: {value!r}",
                )
        samples.append(Sample(row["node_id"], row["t"], dict(values)))

    stages: list[Stage] = []
    for row in events:
        for field_name in ("job_id", "stage_id", "node_id", "start", "end"):
            if field_name not in row:
                from .common import E_EVENT_INVALID

                raise BusinessError(E_EVENT_INVALID, f"阶段事件缺少字段 {field_name}: {row}")
        if row["node_id"] not in node_set:
            from .common import E_EVENT_INVALID

            raise BusinessError(E_EVENT_INVALID, f"阶段事件节点 {row['node_id']} 未声明")
        if row["job_id"] not in job_group:
            from .common import E_EVENT_INVALID

            raise BusinessError(E_EVENT_INVALID, f"阶段事件作业 {row['job_id']} 未声明")
        for field_name in ("start", "end"):
            if not is_plain_int(row[field_name]):
                from .common import E_EVENT_INVALID

                raise BusinessError(E_EVENT_INVALID, f"阶段时刻 {field_name} 必须为整数: {row}")
        stages.append(
            Stage(
                job_id=row["job_id"],
                stage_id=row["stage_id"],
                parent_stage_id=row.get("parent_stage_id"),
                node_id=row["node_id"],
                group_id=job_group[row["job_id"]],
                start=row["start"],
                end=row["end"],
            )
        )

    weight_a = declaration.get("weight_a", 1)
    weight_b = declaration.get("weight_b", 1)
    for name, value in (("weight_a", weight_a), ("weight_b", weight_b)):
        if not is_plain_int(value) or value < 0:
            raise BusinessError(E_METRIC_NON_INTEGER, f"权重 {name} 必须为非负整数，实际为 {value!r}")

    return {
        "node_ids": sorted(node_ids, key=byte_key),
        "group_ids": sorted(group_ids, key=byte_key),
        "job_group": job_group,
        "samples": samples,
        "stages": stages,
        "params": AlignParams(width, step),
        "weight_a": weight_a,
        "weight_b": weight_b,
        "contention_threshold": declaration.get("contention_threshold", 1),
        "quota_step_permille": declaration.get("quota_step_permille", 10),
        "raw": declaration,
    }


def run_full(declaration: dict) -> dict:
    parsed = parse_declaration(declaration)
    tree_result = build_trees(parsed["stages"])
    node_accounts = align_all(
        parsed["samples"], parsed["stages"], parsed["params"], parsed["node_ids"]
    )
    stage_hotspots = rank_stage_hotspots(
        tree_result, node_accounts, parsed["weight_a"], parsed["weight_b"]
    )
    node_hotspots = rank_node_hotspots(node_accounts, stage_hotspots, parsed["weight_a"], parsed["weight_b"])
    contention_result = detect_contention(parsed["stages"], parsed["samples"])
    bottlenecks = build_bottlenecks(
        parsed["raw"],
        contention_result,
        node_hotspots,
        stage_hotspots,
        parsed["contention_threshold"],
    )
    identity_ok = all(
        payload["value_balanced"] and payload["count_balanced"]
        for payload in node_accounts.values()
    )
    return {
        "parameters": {
            "align_window_width": parsed["params"].window_width,
            "downsample_step": parsed["params"].downsample_step,
            "weight_a": parsed["weight_a"],
            "weight_b": parsed["weight_b"],
            "contention_threshold": parsed["contention_threshold"],
        },
        "call_tree": tree_result,
        "alignment": {
            "node_accounts": node_accounts,
            "identity_balanced": identity_ok,
        },
        "hotspots": {
            "stage_hotspots": stage_hotspots,
            "node_hotspots": node_hotspots,
        },
        "contention": contention_result,
        "bottlenecks": bottlenecks,
        "incremental": None,
        "errors": [],
    }


def run_incremental(declaration: dict) -> dict:
    incremental_config = declaration.get("incremental")
    if not incremental_config:
        return run_full(declaration)

    previous_report = incremental_config["previous_report"]
    affected_nodes = incremental_config.get("affected_nodes", [])
    time_ranges = incremental_config.get("time_ranges") or {}

    full_report = run_full(declaration)
    parsed = parse_declaration(declaration)
    rebuilt = recompute_incremental(
        previous_report,
        parsed["samples"],
        parsed["stages"],
        parsed["params"],
        affected_nodes,
        time_ranges,
    )
    consistency = compare_reports(full_report["alignment"]["node_accounts"], rebuilt["node_accounts"])

    # 增量报告：未受影响节点沿用旧结果，受影响节点采用新结果，再按新参数重算排序类视图
    merged_accounts = rebuilt["node_accounts"]
    tree_result = full_report["call_tree"]
    stage_hotspots = rank_stage_hotspots(
        tree_result, merged_accounts, parsed["weight_a"], parsed["weight_b"]
    )
    node_hotspots = rank_node_hotspots(merged_accounts, stage_hotspots, parsed["weight_a"], parsed["weight_b"])
    contention_result = full_report["contention"]
    bottlenecks = build_bottlenecks(
        parsed["raw"], contention_result, node_hotspots, stage_hotspots,
        parsed["contention_threshold"],
    )
    full_report["alignment"]["node_accounts"] = merged_accounts
    full_report["hotspots"] = {
        "stage_hotspots": stage_hotspots,
        "node_hotspots": node_hotspots,
    }
    full_report["bottlenecks"] = bottlenecks
    full_report["incremental"] = {
        "mode": "incremental",
        "reused_nodes": rebuilt["reused_nodes"],
        "rebuilt_nodes": rebuilt["rebuilt_nodes"],
        "time_ranges": time_ranges,
        "consistency_report": consistency,
    }
    return full_report


def run(declaration: dict) -> dict:
    if declaration.get("incremental"):
        return run_incremental(declaration)
    report = run_full(declaration)
    report["incremental"] = {"mode": "full", "consistency_report": None}
    return report
