"""以确定性样本与解析真值为依据的逐项验收自检（纯标准库）。

运行：python -m profiler.selftest
全部通过退出码 0；任一断言失败退出码 1 并打印差异。
"""

from __future__ import annotations

import copy
import sys

from .common import BusinessError
from .engine import run, run_full
from .generator import DEFAULT_SEED, generate_project


class CheckFailure(AssertionError):
    pass


def _assert(condition: bool, message: str) -> None:
    if not condition:
        raise CheckFailure(message)


def _check_reproducibility() -> None:
    first = generate_project(DEFAULT_SEED)
    second = generate_project(DEFAULT_SEED)
    _assert(first == second, "固定种子重复生成结果不一致")
    third = generate_project(DEFAULT_SEED + 1)
    _assert(third != first, "不同种子不应生成相同样本")


def _check_tree(project: dict, report: dict) -> None:
    truth = project["ground_truth"]
    anomalies = report["call_tree"]["anomalies"]
    got = sorted((row["code"], row["job_id"], row["stage_id"]) for row in anomalies)
    expected = sorted(
        (row["code"], row["job_id"], row["stage_id"]) for row in truth["expected_anomalies"]
    )
    _assert(got == expected, f"异常事件不一致: got={got} expected={expected}")

    for job_id, expected_payload in truth["expected_tree"].items():
        tree = report["call_tree"]["trees"][job_id]
        _assert(
            tree["total_duration"] == expected_payload["total_duration"],
            f"作业 {job_id} 总耗时不一致",
        )
        root_ids = [node["stage_id"] for node in tree["roots"]]
        _assert(
            root_ids == expected_payload["root_stage_ids"],
            f"作业 {job_id} 调用树根节点不一致: {root_ids}",
        )
        duration_map = {
            row["stage_id"]: row["self_duration"]
            for row in report["call_tree"]["durations"]
            if row["job_id"] == job_id
        }
        for stage_id, expected_self in expected_payload["stage_self_duration"].items():
            _assert(
                duration_map.get(stage_id) == expected_self,
                f"作业 {job_id} 阶段 {stage_id} 自身耗时不一致: "
                f"got={duration_map.get(stage_id)} expected={expected_self}",
            )

    # 父子耗时不重复：所有有效阶段 self_duration 非负，且子阶段不重复扣减
    for row in report["call_tree"]["durations"]:
        if row["self_duration"] is not None:
            _assert(row["self_duration"] >= 0, f"阶段自身耗时为负: {row}")


def _check_accounts(project: dict, report: dict) -> None:
    truth = project["ground_truth"]
    _assert(report["alignment"]["identity_balanced"] is True, "资源守恒校验未通过")
    for node_id, expected_rows in truth["expected_stage_accounts"].items():
        account = report["alignment"]["node_accounts"][node_id]
        got = {row["stage_key"]: row["values"] for row in account["stage_accounts"]}
        for stage_key, expected_values in expected_rows.items():
            _assert(
                got.get(stage_key) == expected_values,
                f"节点 {node_id} 阶段 {stage_key} 资源累计不一致: "
                f"got={got.get(stage_key)} expected={expected_values}",
            )
        missing_truth = truth["expected_missing"][node_id]
        _assert(
            account["missing_sample_total"] == missing_truth["missing_sample_total"],
            f"节点 {node_id} 缺失采样数不一致",
        )
        gap_slots = [slot for window in account["missing_windows"] for slot in window["gap_slots"]]
        _assert(
            gap_slots == truth["sample_gaps"][node_id],
            f"节点 {node_id} 缺失窗槽位不一致: {gap_slots}",
        )
        _assert(
            account["missing_values"] == missing_truth["missing_values"],
            f"节点 {node_id} 缺失窗资源量不一致",
        )
        for check in account["identity_checks"]:
            _assert(check["balanced"], f"节点 {node_id} 资源 {check['resource']} 守恒不成立")


def _check_hotspots(report: dict) -> None:
    rows = report["hotspots"]["stage_hotspots"]
    for previous, current in zip(rows, rows[1:]):
        _assert(
            previous["hotspot_score"] >= current["hotspot_score"],
            "热点阶段排序未按分数降序",
        )
        if previous["hotspot_score"] == current["hotspot_score"]:
            _assert(
                previous["stage_key"].encode() <= current["stage_key"].encode(),
                "同分热点阶段未按阶段标识字节序定序",
            )
        for key in ("component_a_permille", "component_b_permille", "hotspot_score"):
            _assert(isinstance(current[key], int), f"热点分量 {key} 不是整数")
    node_rows = report["hotspots"]["node_hotspots"]
    for previous, current in zip(node_rows, node_rows[1:]):
        _assert(
            previous["hotspot_score"] >= current["hotspot_score"],
            "热点节点排序未按分数降序",
        )


def _check_contention(project: dict, report: dict) -> None:
    truth = project["ground_truth"]
    intervals = report["contention"]["intervals"]
    got = [
        (
            row["node_id"],
            row["stage_id"],
            tuple(row["job_pair"]),
            row["start"],
            row["end"],
            row["duration"],
        )
        for row in intervals
    ]
    expected = [
        (
            row["node_id"],
            row["stage_id"],
            tuple(row["job_pair"]),
            row["start"],
            row["end"],
            row["duration"],
        )
        for row in truth["expected_contention"]
    ]
    _assert(got == expected, f"争用区间不一致: got={got} expected={expected}")
    for row in intervals:
        _assert(row["duration"] > 0, "争用区间必须为正长度交集")
        _assert(
            row["resource_attribution"] == sorted(row["resource_attribution"]),
            "争用资源归因未按资源类型字节序报告",
        )
        _assert(
            all(isinstance(value, int) for value in row["average_usage"]["average_permille_scaled"].values()),
            "争用区间平均使用量必须为整型输出",
        )


def _check_bottlenecks(project: dict, report: dict) -> None:
    truth = project["ground_truth"]
    rows = report["bottlenecks"]
    for previous, current in zip(rows, rows[1:]):
        _assert(
            (
                previous["contention_total_duration"],
                previous["hotspot_stage_count"],
            )
            >= (
                current["contention_total_duration"],
                current["hotspot_stage_count"],
            ),
            "瓶颈节点未按争用总时长与热点阶段数字典序排序",
        )
    for row in rows:
        expected_status = truth["expected_quota_status"][row["node_id"]]
        _assert(
            row["status"] == expected_status,
            f"节点 {row['node_id']} 配额可解决状态不一致: "
            f"got={row['status']} expected={expected_status}",
        )
        for proposal in row["quota_proposals"]:
            _assert(
                proposal["recommended_cut_permille"] >= 0,
                "配额下调幅度必须为非负整数",
            )
        if row["quota_resolvable"]:
            _assert(
                row["remaining_share_sum_permille"] >= row["allocatable_share_permille"],
                "可解决节点下调后份额不满足可分配份额",
            )


def _check_incremental(project: dict) -> None:
    declaration = copy.deepcopy(project["declaration"])
    base_report = run_full(declaration)

    # 场景一：参数不变、仅重算受影响节点 n0 的时间区间，其余节点沿用上次结果
    changed = copy.deepcopy(declaration)
    changed["incremental"] = {
        "previous_report": base_report,
        "affected_nodes": ["n0"],
        "time_ranges": {"n0": [0, 60]},
    }
    incr_report = run(changed)
    consistency = incr_report["incremental"]["consistency_report"]
    _assert(consistency["consistent"] is True, f"增量/全量不一致: {consistency['mismatches']}")
    _assert(incr_report["incremental"]["reused_nodes"] == ["n1", "n2"], "增量沿用节点集合错误")
    _assert(incr_report["incremental"]["rebuilt_nodes"] == ["n0"], "增量重算节点集合错误")

    # 场景二：下采样步长变化，仅声明 n0 受影响；引擎必须强制重算参数已变化的其余节点
    changed_step = copy.deepcopy(declaration)
    changed_step["downsample_step"] = 2
    changed_step["incremental"] = {
        "previous_report": base_report,
        "affected_nodes": ["n0"],
    }
    step_report = run(changed_step)
    step_consistency = step_report["incremental"]["consistency_report"]
    _assert(step_consistency["consistent"] is True, "步长变化后增量/全量不一致")
    _assert(
        sorted(step_report["incremental"]["rebuilt_nodes"]) == ["n0", "n1", "n2"],
        "参数变化节点未被强制重算",
    )

    # 场景三：窗口宽度变化，全部节点重算，仍需逐节点逐阶段逐资源一致
    changed_width = copy.deepcopy(declaration)
    changed_width["align_window_width"] = 20
    changed_width["incremental"] = {
        "previous_report": base_report,
        "affected_nodes": ["n0", "n1", "n2"],
    }
    width_report = run(changed_width)
    width_consistency = width_report["incremental"]["consistency_report"]
    _assert(width_consistency["consistent"] is True, "窗口变化后增量/全量不一致")

    # 场景四：人为篡改增量结果，一致性报告必须结构化列出不一致而非静默覆盖
    tampered = copy.deepcopy(changed)
    tampered_report = copy.deepcopy(base_report)
    target_node = tampered_report["alignment"]["node_accounts"]["n1"]
    first_key = next(iter(target_node["stage_sums"]))
    target_node["stage_sums"][first_key]["cpu"] += 1
    tampered["incremental"] = {
        "previous_report": tampered_report,
        "affected_nodes": ["n0"],
    }
    tampered_result = run(tampered)
    tampered_consistency = tampered_result["incremental"]["consistency_report"]
    _assert(tampered_consistency["consistent"] is False, "篡改后未检出不一致")
    _assert(tampered_consistency["mismatch_count"] >= 1, "未列出结构化不一致条目")
    _assert(tampered_consistency["mismatches"][0]["level"] == "resource", "不一致条目层级错误")


def _check_business_codes(project: dict) -> None:
    # 窗口宽度非正
    bad_window = copy.deepcopy(project["declaration"])
    bad_window["align_window_width"] = 0
    try:
        run(bad_window)
    except BusinessError as error:
        _assert(error.code == "E_WINDOW_INVALID", f"业务码错误: {error.code}")
    else:
        raise CheckFailure("窗口宽度非正未报错")

    # 资源度量非整数
    bad_metric = copy.deepcopy(project["declaration"])
    bad_metric["resource_series"][0]["values"]["cpu"] = 1.5
    try:
        run(bad_metric)
    except BusinessError as error:
        _assert(error.code == "E_METRIC_NON_INTEGER", f"业务码错误: {error.code}")
    else:
        raise CheckFailure("非整数资源度量未报错")

    # 布尔值不得被当作整数
    bad_bool = copy.deepcopy(project["declaration"])
    bad_bool["resource_series"][0]["values"]["cpu"] = True
    try:
        run(bad_bool)
    except BusinessError as error:
        _assert(error.code == "E_METRIC_NON_INTEGER", f"布尔值业务码错误: {error.code}")
    else:
        raise CheckFailure("布尔资源度量未报错")

    # 父引用缺失属于可继续剖析异常，而非致命错误
    orphan_report = run(copy.deepcopy(project["declaration"]))
    codes = sorted({item["code"] for item in orphan_report["call_tree"]["anomalies"]})
    for expected_code in ("E_ORPHAN_STAGE", "E_CROSS_JOB_PARENT", "E_NEGATIVE_DURATION"):
        _assert(expected_code in codes, f"缺少异常业务码 {expected_code}")


def run_all_checks() -> tuple[list[str], list[str]]:
    project = generate_project(DEFAULT_SEED)
    report = run(copy.deepcopy(project["declaration"]))
    checks = [
        ("确定性复现", _check_reproducibility),
        ("调用树与异常", lambda: _check_tree(project, report)),
        ("阶段资源账目与守恒", lambda: _check_accounts(project, report)),
        ("热点排序", lambda: _check_hotspots(report)),
        ("争用归因", lambda: _check_contention(project, report)),
        ("瓶颈与配额", lambda: _check_bottlenecks(project, report)),
        ("增量与全量一致性", lambda: _check_incremental(project)),
        ("业务码", lambda: _check_business_codes(project)),
    ]
    passed, failed = [], []
    for name, func in checks:
        try:
            func()
        except CheckFailure as error:
            failed.append(f"{name}: {error}")
        else:
            passed.append(name)
    return passed, failed


def main() -> int:
    passed, failed = run_all_checks()
    for name in passed:
        print(f"[PASS] {name}")
    for item in failed:
        print(f"[FAIL] {item}", file=sys.stderr)
    if failed:
        print(f"\n{len(passed)} 通过 / {len(failed)} 失败", file=sys.stderr)
        return 1
    print(f"\n全部 {len(passed)} 项验收自检通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
