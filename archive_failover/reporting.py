from __future__ import annotations

import json
from typing import Any

from .common import format_percent, format_qps


def _line(char: str = "=", width: int = 86) -> str:
    return char * width


def print_rejection(result: dict[str, Any]) -> None:
    summary = result.get("input_summary", {})
    print(_line())
    print(f"故障情境不可用：{summary.get('scenario_id')} / {summary.get('scenario_title', '')}")
    print(f"情境文件：{summary.get('scenario_path')}")
    print("校验拒绝原因：")
    for reason in result.get("rejection_reasons", []):
        print(f"  - {reason}")
    for warning in result.get("warnings", []):
        print(f"  [提示] {warning}")
    print("该事件不会进入容量核算、方案比较或切换表生成。")
    print(_line())


def print_capacity_and_estimates(result: dict[str, Any]) -> None:
    capacity = result["capacity"]
    policy = result["policy"]
    print(_line("-"))
    print("一、容量档案与守恒核对")
    print(
        f"档案 {capacity['profile_id']}：三区条目之和 {format_qps(capacity['entries_sum'])}，"
        f"档案总条目 {format_qps(capacity['manifest'].get('total_index_entries', 0))}，"
        f"偏差 {format_qps(capacity['entry_delta'] or 0)}"
    )
    print(
        f"三区物理配额之和 {format_qps(capacity['quota_sum'])} QPS，"
        f"档案总配额 {format_qps(capacity['manifest'].get('total_query_quota_qps', 0))} QPS，"
        f"偏差 {format_qps(capacity['quota_delta'] or 0)}"
    )
    if capacity["caliber_biases"]:
        print("记录的口径偏差与折算：")
        for bias in capacity["caliber_biases"]:
            if bias["code"] == "SCAN_EFFECTIVE_QUOTA_BELOW_PHYSICAL":
                print(
                    f"  - [{bias['region_id']}] 物理配额 {format_qps(bias['physical_quota_qps'])} QPS "
                    f"× 扫描口径：扫描吞吐 {format_qps(bias['scan_capacity_entries_per_second'])} 条/s "
                    f"/ 单查询 {format_qps(bias['avg_entries_scanned_per_query'])} 条 "
                    f"= 扫描折算 {format_qps(bias['scan_limited_quota_qps'])} QPS；"
                    f"有效配额取 {format_qps(bias['effective_quota_qps'])} QPS"
                )
            else:
                print(f"  - [{bias['code']}] {bias.get('message', bias)}")
    else:
        print("  - 未发现条目/配额总数偏差或扫描折算低于物理配额。")

    print("\n当前 QPS 采样与老化修正：")
    for region_id, estimate in result.get("current_estimates", {}).items():
        print(
            f"  - {region_id}: 当前估计 {format_qps(estimate['current_qps'])} QPS；"
            f"来源={estimate['source']}"
        )
        print(f"    {estimate['source_detail']}")

    override = policy.get("_safe_water_override")
    if override:
        print(
            f"\n安全水位临时覆盖：{override['base_safe_load_ratio']:.2f} -> "
            f"{policy['safe_load_ratio']:.2f}（来源：{override['source']}）"
        )
    else:
        print(f"\n安全水位 W={policy['safe_load_ratio']:.2f}，来源：{policy.get('policy_id')}")


def _print_region_state(region_id: str, state: dict[str, Any], indent: str = "  ") -> None:
    print(
        f"{indent}【{state.get('display_name', region_id)} / {region_id}】"
        f" 当前 {format_qps(state['current_qps'])} QPS，"
        f"迁入 {format_qps(state['migrated_qps'])} QPS，"
        f"切换后 {format_qps(state['post_qps'])} QPS"
    )
    categories = state.get("migrated_by_category", {})
    if categories:
        category_text = "；".join(f"{code}={format_qps(qps)}" for code, qps in categories.items())
        print(f"{indent}  迁入类别：{category_text}")
    print(
        f"{indent}  物理配额 {format_qps(state['physical_quota_qps'])}；"
        f"扫描折算配额 {format_qps(state['scan_limited_quota_qps'])}；"
        f"有效配额 {format_qps(state['effective_quota_qps'])}"
        f"（{state['effective_quota_source']}）"
    )
    print(
        f"{indent}  负载率={format_percent(state['load_ratio'])}；"
        f"安全闸值 W×有效配额={format_qps(state['safe_cap_qps'])} QPS；"
        f"安全缺口={format_qps(state['safe_gap_qps'])} QPS；"
        f"余量={format_qps(state['safe_headroom_qps'])} QPS"
    )
    print(
        f"{indent}  结论：{'越过安全水位' if state['over_safe'] else '未越过安全水位'}"
    )


def print_baseline(result: dict[str, Any]) -> None:
    baseline = result["baseline"]
    policy = result["policy"]
    print(_line("="))
    print("二、整体切换一次性核算（先不施加降级或限流）")
    print(f"路由规则：{baseline['routing_rule']}；主区故障 QPS={format_qps(baseline['totals']['main_event_qps'])}")
    for region_id, state in baseline["regions"].items():
        _print_region_state(region_id, state)
    total_gap = baseline["totals"]["residual_gap_qps"]
    print(
        f"整体切换汇总：越线区域数={baseline['totals']['over_safe_region_count']}，"
        f"总安全缺口={format_qps(total_gap)} QPS，"
        f"判定={'不得直接整体切换' if not baseline['feasible'] else '可整体切换'}"
    )
    if result["status"] == "ok":
        ratios = {rid: state["load_ratio"] for rid, state in baseline["regions"].items()}
        west_ratio = ratios.get("west")
        ro_plan = result["plans"].get("read_only")
        ro_required = max(
            (state["load_ratio"] for state in ro_plan["regions"].values()), default=None
        ) if ro_plan else None
        hints = []
        if west_ratio is not None:
            hints.append(f"把 W 调到低于 {west_ratio:.4f} 时，西区整体切换结论会翻为越线")
        if ro_required is not None:
            hints.append(
                f"把 W 调到不低于只读方案最高负载率 {ro_required:.4f} 时，"
                "输入优先序会使推荐转为只读降级"
            )
        if hints:
            print("敏感性阈值提示：" + "；".join(hints))
    print(_line("="))


def print_plan_comparison(result: dict[str, Any]) -> None:
    print(_line("-"))
    print("三、四类方案核算中间值")
    for code in result["plan_order"]:
        plan = result["plans"][code]
        print(f"\n[{code}] {plan['plan_name']}")
        for region_id, state in plan["regions"].items():
            print(
                f"  - {state['display_name']}: 最终 {format_qps(state['post_qps'])} QPS / "
                f"负载率 {format_percent(state['load_ratio'])} / "
                f"缺口 {format_qps(state['safe_gap_qps'])} QPS"
            )
        params = plan["parameters"]
        if params.get("read_only_scan_cap_entries") is not None:
            print(
                f"  - 只读扫描上限={format_qps(params['read_only_scan_cap_entries'])} 条/查询；"
                f"迁移扫描量 {format_qps(params['migrated_normal_scan_demand_entries_per_second'])}"
                f" -> {format_qps(params['migrated_read_only_scan_demand_entries_per_second'])} 条/s"
            )
        if plan["rate_control"]:
            print(
                f"  - 东区限流 {format_qps(params['east_migrated_rate_limit_qps'])} QPS"
                f"（{format_percent(params['east_rate_limit_ratio'])}）；"
                f"溢出西区 {format_qps(params['overflow_routed_qps'])} QPS"
                f"（{format_percent(params['overflow_ratio_of_main_qps'])}）；"
                f"规则={params['allocation_rule']}"
            )
        assessment = plan["expansion_assessment"]
        print(
            f"  - 总剩余缺口={format_qps(plan['totals']['residual_gap_qps'])} QPS；"
            f"可行={plan['feasible']}；缺口等级={plan['totals']['gap_severity']}；"
            f"扩容依据：{assessment['note']}"
        )


def print_recommendation(result: dict[str, Any]) -> None:
    recommendation = result["recommendation"]
    print(_line("="))
    print("四、唯一推荐决策与落选依据")
    print(f"推荐：{recommendation['selected_plan_name']}（{recommendation['selected_plan_code']}）")
    print(f"选择模式：{recommendation['selection_mode']}")
    print("决策阈值来源：")
    thresholds = recommendation["thresholds"]
    print(
        f"  - safe_load_ratio={thresholds['safe_load_ratio']:.2f}；"
        f"critical={thresholds['critical_load_ratio']:.2f}；"
        f"缺口等级阈值={json.dumps(thresholds['gap_severity_qps'], ensure_ascii=False)}"
    )
    print(
        f"  - 决策窗口={thresholds['decision_window_minutes']:g} 分钟；"
        f"扩容快/慢阈值={thresholds['expansion_fast_minutes']:g}/"
        f"{thresholds['expansion_slow_minutes']:g} 分钟；"
        f"方案优先序={'>'.join(thresholds['plan_priority'])}"
    )
    print("推荐方案最终容量账：")
    for region_id, state in recommendation["final_regions"].items():
        _print_region_state(region_id, state)
    params = recommendation["parameters"]
    if params.get("read_only_scan_cap_entries") is not None:
        print(
            f"只读闸值参数：scan_cap={params['read_only_scan_cap_entries']:g} 条/查询；"
            f"来源={params['read_only_scan_cap_source']}"
        )
    if params.get("east_migrated_rate_limit_qps") is not None:
        print(
            "限流/溢出参数："
            f"东区限流比例={format_percent(params['east_rate_limit_ratio'])}，"
            f"东区迁入闸值={format_qps(params['east_migrated_rate_limit_qps'])} QPS，"
            f"溢出比例={format_percent(params['overflow_ratio_of_main_qps'])}，"
            f"溢出路由={format_qps(params['overflow_routed_qps'])} QPS"
        )
    print("受影响请求类别：")
    for category in recommendation["affected_categories"]:
        route_text = "；".join(
            f"{region}={format_qps(qps)}"
            for region, qps in category["routed_qps_by_region"].items()
        )
        print(
            f"  - {category['name']}（{category['code']}）事件量 {format_qps(category['event_qps'])} QPS；"
            f"路由 [{route_text}]；扫描 {category['normal_scan_entries_per_query']:g} -> "
            f"{category['effective_scan_entries_per_query']:g} 条/查询；{category['impact']}"
        )
    print("推荐理由：")
    for reason in recommendation["rationale"]:
        print(f"  - {reason}")
    print("落选方案排除依据：")
    for excluded in recommendation["excluded_plans"]:
        print(f"  - {excluded['plan_code']}（剩余缺口 {format_qps(excluded['residual_gap_qps'])}）")
        for reason in excluded["exclusion_reasons"]:
            print(f"      · {reason}")
    print(_line("="))


def print_checklist(result: dict[str, Any]) -> None:
    checklist = result.get("checklist")
    if not checklist:
        print("当前结果没有分步核对表（事件被拒绝或核算未完成）。")
        return
    print(_line("="))
    print("五、分步切换核对表（执行前后负载与累计迁移账目）")
    for step in checklist["steps"]:
        print(f"\n{step['step_id']} [{step['kind']}] {step['title']}")
        print(f"  动作：{step['action']}")
        if step["controls"]:
            control_text = json.dumps(step["controls"], ensure_ascii=False, sort_keys=True, default=str)
            if len(control_text) <= 500:
                print(f"  控制参数：{control_text}")
            else:
                print(f"  控制参数：{control_text[:497]}...")
        print(f"  迁移量：{format_qps(step['migrated_qps'])} QPS；{step['account_check']}")
        before = step["before_regions"]
        after = step["after_regions"]
        for region_id in after:
            old = before[region_id]
            new = after[region_id]
            print(
                f"  {new.get('display_name', region_id)} 负载："
                f"{format_qps(old['qps'])} QPS / {format_percent(old['load_ratio'])} "
                f"-> {format_qps(new['qps'])} QPS / {format_percent(new['load_ratio'])}"
                f"（缺口 {format_qps(old['safe_gap_qps'])} -> {format_qps(new['safe_gap_qps'])}）"
            )
        if step.get("category_breakdown"):
            category_text = "；".join(
                f"{code}={format_qps(qps)}"
                for code, qps in step["category_breakdown"].items()
            )
            print(f"  类别拆分：{category_text}")
    conservation = checklist["conservation"]
    print("\n账目守恒核对：")
    for check in conservation["checks"]:
        if "details" in check:
            detail_text = json.dumps(check["details"], ensure_ascii=False, default=str)
            print(f"  - {'PASS' if check['passed'] else 'FAIL'} {check['check']}: {detail_text}")
        else:
            print(
                f"  - {'PASS' if check['passed'] else 'FAIL'} {check['check']}: "
                f"expected={format_qps(check.get('expected', 0))} actual={format_qps(check.get('actual', 0))}"
            )
    print(f"  总判定：{'全部守恒通过' if conservation['passed'] else '守恒失败'}")
    print(_line("="))


def print_full_report(result: dict[str, Any], include_checklist: bool = True) -> None:
    if result.get("status") != "ok":
        print_rejection(result)
        return
    print_capacity_and_estimates(result)
    print_baseline(result)
    print_plan_comparison(result)
    print_recommendation(result)
    if include_checklist:
        print_checklist(result)


def print_run_saved(saved: dict[str, Any], db_path: str) -> None:
    comparison = saved["comparison"]
    print(
        f"\nSQLite 已追加运行记录：run_id={saved['run_id']}，db={db_path}"
    )
    print(
        f"重复运行比对：{comparison['status']}；"
        f"上一运行={comparison.get('previous_run_id') or '无'}"
    )
    if comparison.get("note"):
        print(f"  {comparison['note']}")
    for difference in comparison.get("differences", []):
        print(
            f"  差异 {difference['field']}: {difference.get('previous')} -> {difference.get('current')}"
        )


def region_conclusion_view(result: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        region_id: {
            "over_safe": state["over_safe"],
            "load_ratio": state["load_ratio"],
            "safe_gap_qps": state["safe_gap_qps"],
            "post_qps": state["post_qps"],
            "display_name": state["display_name"],
        }
        for region_id, state in result["baseline"]["regions"].items()
    }


def print_flip_report(old_result: dict[str, Any], new_result: dict[str, Any]) -> None:
    old_view = region_conclusion_view(old_result)
    new_view = region_conclusion_view(new_result)
    print("\n水位调整后的结论翻转提示（按整体切换口径）：")
    flipped = False
    for region_id in new_view:
        old = old_view[region_id]
        new = new_view[region_id]
        if old["over_safe"] != new["over_safe"]:
            flipped = True
            direction = "安全 -> 越线" if new["over_safe"] else "越线 -> 安全"
            print(
                f"  - {new['display_name']}({region_id}) 结论翻转：{direction}；"
                f"负载率 {format_percent(old['load_ratio'])} -> {format_percent(new['load_ratio'])}，"
                f"缺口 {format_qps(old['safe_gap_qps'])} -> {format_qps(new['safe_gap_qps'])} QPS"
            )
        else:
            print(
                f"  - {new['display_name']}({region_id}) 结论未翻转："
                f"{'越线' if new['over_safe'] else '安全'}；"
                f"负载率 {format_percent(new['load_ratio'])}，缺口 {format_qps(new['safe_gap_qps'])} QPS"
            )
    old_code = old_result.get("recommendation", {}).get("selected_plan_code")
    new_code = new_result.get("recommendation", {}).get("selected_plan_code")
    if old_code != new_code:
        print(f"  - 推荐决策翻转：{old_code} -> {new_code}")
    else:
        print(f"  - 推荐决策未翻转：{new_code}")
