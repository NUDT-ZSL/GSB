#!/usr/bin/env python3
"""验收自检脚本（仅标准库）。

覆盖任务验收口径：

1. 固定种子重复生成逐字节一致；
2. 配额归一化修正清单（原值/修正值/约束）与单位、刻度归一；
3. 用独立并查集真值核对条带映射与合并结果（前后条带数、节省块数、
   仪器列表、完全重叠/部分相交/仅相邻区分）及三种区间形态；
4. 保障用尽 / 超上限 / 全重叠三个专项样本的数据驱动期望；
5. 配额账目恒等式与低剩余份额标记；
6. 重启恢复：第 3 轮后暂停再恢复，与从头全量的逐批次时序逐项一致、
   不重复派出；
7. 追加声明/批次后局部重算与全量重算逐项一致；
8. 查询接口业务码 0/2/10/11/13 与 HTTP 接口、CLI 退出码。

用法：python3 acceptance_check.py [--keep-temp]
"""

from __future__ import annotations

import argparse
import filecmp
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.request
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from sample_generator import DEFAULT_SEED, generate_all  # noqa: E402
from scheduler import run_workdir, run_append_comparison, read_json  # noqa: E402
from query_interface import query_instrument_round, make_http_handler, CODE_OK  # noqa: E402
from http.server import ThreadingHTTPServer  # noqa: E402


class Report:
    def __init__(self) -> None:
        self.checks: list[dict[str, Any]] = []
        self.failures: list[str] = []

    def check(self, name: str, condition: bool, detail: str = "") -> bool:
        ok = bool(condition)
        self.checks.append({"name": name, "ok": ok, "detail": detail})
        status = "PASS" if ok else "FAIL"
        print(f"[{status}] {name}" + (f" -- {detail}" if detail and not ok else ""))
        if not ok:
            self.failures.append(f"{name}: {detail}")
        return ok

    def expect_equal(self, name: str, actual: Any, expected: Any) -> bool:
        ok = actual == expected
        return self.check(name, ok, f"actual={actual!r} expected={expected!r}")


# ---------------------------------------------------------------------------
# 独立合并真值（并查集 + 独立映射实现，不走 stripe_planner.merge）
# ---------------------------------------------------------------------------


def independent_merge_truth(batches: list[dict[str, Any]], stripe_width: int) -> dict[int, list[dict[str, Any]]]:
    truth: dict[int, list[dict[str, Any]]] = {}
    for batch in batches:
        rnd = int(batch["arrival_round"])
        start = int(batch["start_block"])
        count = int(batch["block_count"])
        lo = start // stripe_width
        hi = (start + count - 1) // stripe_width
        truth.setdefault(rnd, []).append(
            {"batch_id": batch["batch_id"], "instrument_id": batch["instrument_id"],
             "lo": lo, "hi": hi, "seq": int(batch["sequence"])}
        )
    result: dict[int, list[dict[str, Any]]] = {}
    for rnd, items in truth.items():
        parent = {it["batch_id"]: it["batch_id"] for it in items}

        def find(x: str) -> str:
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def union(a: str, b: str) -> None:
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[rb] = ra

        for i, a in enumerate(items):
            for b in items[i + 1:]:
                if not (a["hi"] < b["lo"] - 1 or b["hi"] < a["lo"] - 1):
                    union(a["batch_id"], b["batch_id"])
        components: dict[str, list[dict[str, Any]]] = {}
        for item in items:
            components.setdefault(find(item["batch_id"]), []).append(item)
        groups = []
        for members in components.values():
            lo = min(m["lo"] for m in members)
            hi = max(m["hi"] for m in members)
            before = sum(m["hi"] - m["lo"] + 1 for m in members)
            after = hi - lo + 1
            intervals = [(m["lo"], m["hi"]) for m in members]
            if len(members) == 1:
                relation = "single"
            elif all(iv == intervals[0] for iv in intervals):
                relation = "full_overlap"
            else:
                def intersects(a: tuple[int, int], b: tuple[int, int]) -> bool:
                    return max(a[0], b[0]) <= min(a[1], b[1])

                has_overlap = any(
                    intersects(intervals[i], intervals[j])
                    for i in range(len(intervals)) for j in range(i + 1, len(intervals))
                )
                relation = "partial_intersection" if has_overlap else "adjacent_only"
            groups.append({
                "member_set": frozenset(m["batch_id"] for m in members),
                "interval": [lo, hi],
                "before": before,
                "after": after,
                "saved_blocks": (before - after) * stripe_width,
                "instruments": sorted({m["instrument_id"] for m in members}),
                "relation": relation,
            })
        result[rnd] = sorted(groups, key=lambda g: (g["interval"][0], sorted(g["member_set"])))
    return result


def compare_merge_plan(report: Report, merge_report: dict[str, Any], batches: list[dict[str, Any]],
                       stripe_width: int) -> None:
    truth = independent_merge_truth(batches, stripe_width)
    report.check("merge: 轮次数一致",
                 sorted(rp["arrival_round"] for rp in merge_report["round_plans"]) == sorted(truth))
    for round_plan in merge_report["round_plans"]:
        rnd = int(round_plan["arrival_round"])
        actual_groups = sorted(
            (
                frozenset(g["member_batch_ids"]),
                g["stripe_interval"],
                g["before_stripe_count"],
                g["after_stripe_count"],
                g["saved_blocks"],
                g["instrument_ids"],
                g["overlap_relation"],
            )
            for g in round_plan["groups"]
        )
        expected_groups = sorted(
            (g["member_set"], g["interval"], g["before"], g["after"], g["saved_blocks"],
             g["instruments"], g["relation"])
            for g in truth[rnd]
        )
        report.check(
            f"merge: 第 {rnd} 轮合并真值一致（组/区间/前后条带/节省块/仪器/形态）",
            actual_groups == expected_groups,
            detail=f"actual={actual_groups} expected={expected_groups}",
        )


# ---------------------------------------------------------------------------
# 场景期望求值
# ---------------------------------------------------------------------------

def evaluate_expectations(report: Report, scenario_dir: str) -> int:
    expectations_doc = read_json(os.path.join(scenario_dir, "expectations.json"))
    timeline = read_json(os.path.join(scenario_dir, "reports", "dispatch_timeline.json"))
    ledger = read_json(os.path.join(scenario_dir, "reports", "quota_ledger.json"))
    merge_plan = read_json(os.path.join(scenario_dir, "reports", "merge_plan.json"))
    deferred = read_json(os.path.join(scenario_dir, "reports", "deferred_queue.json"))
    scenario_name = expectations_doc["scenario"]
    passed = 0
    for index, exp in enumerate(expectations_doc["expectations"]):
        kind = exp["type"]
        ok = False
        detail = ""
        if kind == "batch_round":
            outcome = timeline["batch_outcomes"][exp["batch"]]
            actual = outcome.get("dispatch_round")
            ok = actual == exp["round"]
            detail = f"{exp['batch']} dispatch_round={actual}"
        elif kind == "batch_outcome":
            actual = timeline["batch_outcomes"][exp["batch"]]["outcome"]
            ok = actual == exp["outcome"]
            detail = f"{exp['batch']} outcome={actual}"
        elif kind == "batch_reason":
            outcome = timeline["batch_outcomes"][exp["batch"]]
            actual = outcome.get("last_reason")
            ok = outcome["outcome"] == "deferred" and actual == exp["reason"]
            detail = f"{exp['batch']} reason={actual}"
        elif kind == "deferred_count":
            actual = deferred["count"]
            ok = actual == exp["value"]
            detail = f"deferred_count={actual}"
        elif kind == "round_dispatched_blocks":
            record = next(r for r in timeline["rounds"] if r["round"] == exp["round"])
            actual = sum(d["block_count"] for d in record["dispatched"])
            ok = actual == exp["value"]
            detail = f"R{exp['round']} dispatched_blocks={actual}"
        elif kind == "round_allocation":
            record = next(r for r in timeline["rounds"] if r["round"] == exp["round"])
            alloc = next(a for a in record["allocations"] if a["instrument_id"] == exp["instrument"])
            actual = alloc[exp["field"]]
            ok = actual == exp["value"]
            detail = f"R{exp['round']} {exp['instrument']}.{exp['field']}={actual}"
        elif kind == "ledger_field":
            entry = ledger["tenants"][exp["instrument"]]
            actual = entry[exp["field"]]
            ok = actual == exp["value"]
            detail = f"{exp['instrument']}.{exp['field']}={actual!r}"
        elif kind == "merge_group_by_batch":
            group = None
            for rp in merge_plan["round_plans"]:
                for g in rp["groups"]:
                    if exp["batch"] in g["member_batch_ids"]:
                        group = g
                        break
            actual = group[exp["field"]] if group else None
            ok = actual == exp["value"]
            detail = f"merge group of {exp['batch']}.{exp['field']}={actual!r}"
        elif kind == "identity_ok":
            ident = ledger["identity"]
            ok = ident["round_sum_equals_dispatched_batch_sum"] and ident[
                "tenant_used_sum_equals_round_dispatched_sum"]
            detail = json.dumps(ident, ensure_ascii=False)
        elif kind == "all_within_cap":
            ok = ledger["identity"]["all_within_cap"]
            detail = json.dumps(ledger["identity"], ensure_ascii=False)
        else:
            detail = f"unknown expectation type {kind}"
        if report.check(f"场景[{scenario_name}]#{index+1} {kind} {exp.get('batch') or exp.get('instrument') or exp.get('round') or ''}",
                        ok, detail):
            passed += 1
    return passed


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--keep-temp", action="store_true")
    args = parser.parse_args(argv)
    report = Report()
    temp_root = tempfile.mkdtemp(prefix="calib_accept_")
    print(f"[accept] temp root: {temp_root}")
    try:
        # 1) 确定性：两次独立生成逐字节一致
        dir_a = os.path.join(temp_root, "gen_a")
        dir_b = os.path.join(temp_root, "gen_b")
        files_a = generate_all(dir_a, DEFAULT_SEED)
        files_b = generate_all(dir_b, DEFAULT_SEED)
        rel_a = sorted(os.path.relpath(p, dir_a) for p in files_a)
        rel_b = sorted(os.path.relpath(p, dir_b) for p in files_b)
        report.expect_equal("确定性: 文件清单一致", rel_a, rel_b)
        byte_mismatches = []
        for rel in rel_a:
            pa, pb = os.path.join(dir_a, rel), os.path.join(dir_b, rel)
            if not os.path.exists(pb) or not filecmp.cmp(pa, pb, shallow=False):
                byte_mismatches.append(rel)
        report.check("确定性: 重复生成逐字节一致（含场景与追加事件）",
                     not byte_mismatches, f"mismatches={byte_mismatches}")

        # 2) 主样本全量运行
        main_dir = os.path.join(temp_root, "main")
        generate_all(main_dir, DEFAULT_SEED)
        scheduler, ledger = run_workdir(main_dir, fresh=True)
        timeline = read_json(os.path.join(main_dir, "reports", "dispatch_timeline.json"))
        merge_report = read_json(os.path.join(main_dir, "reports", "merge_plan.json"))
        corrections_doc = read_json(os.path.join(main_dir, "reports", "corrections.json"))
        tenant_model = read_json(os.path.join(main_dir, "reports", "tenant_model.json"))
        batches = read_json(os.path.join(main_dir, "batch_arrivals.json"))["batches"]
        stripe_width = int(read_json(os.path.join(main_dir, "platform_config.json"))["stripe_width_blocks"])

        # 3) 归一化与修正清单
        corrections = corrections_doc["corrections"]

        def find_corr(instrument: str, field: str, original_value: Any = None,
                      corrected_value: Any = None) -> dict[str, Any] | None:
            for correction in corrections:
                if correction["instrument_id"] != instrument or correction["field"] != field:
                    continue
                if original_value is not None and correction["original"].get("value") != original_value:
                    continue
                if corrected_value is not None and correction["corrected"] != corrected_value:
                    continue
                return correction
            return None

        report.check("归一: 共 3 条修正记录", len(corrections) == 3, f"count={len(corrections)}")
        w3 = find_corr("INS-03", "weight", original_value=0, corrected_value=1)
        report.check("归一: INS-03 权重 0 修正为 1 且标注约束",
                     w3 is not None and "正整数" in w3["constraint"] and w3["rule"] == "clamp_positive_integer",
                     json.dumps(w3, ensure_ascii=False))
        g3 = find_corr("INS-03", "guarantee", original_value=200,
                       corrected_value={"value": 120, "unit": "blocks"})
        report.check("归一: INS-03 保障 200>上限120 裁剪为 120",
                     g3 is not None and "120" in g3["constraint"] and g3["rule"] == "clamp_guarantee_to_cap",
                     json.dumps(g3, ensure_ascii=False))
        w4 = find_corr("INS-04", "weight", original_value=-2, corrected_value=1)
        report.check("归一: INS-04 负权重 -2 修正为 1", w4 is not None, json.dumps(w4, ensure_ascii=False))
        tenants = {iid: versions[-1] for iid, versions in tenant_model["tenants"].items()}
        report.expect_equal("归一: INS-02 权重刻度 20/10 -> 2", tenants["INS-02"]["normalized_weight"], 2)
        report.expect_equal("归一: INS-02 保障 3 条带 -> 48 块", tenants["INS-02"]["guarantee_blocks"], 48)
        report.expect_equal("归一: INS-02 上限 15 条带 -> 240 块", tenants["INS-02"]["cap_blocks"], 240)
        report.expect_equal("归一: INS-04 保障 256 KiB -> 64 块", tenants["INS-04"]["guarantee_blocks"], 64)
        report.expect_equal("归一: INS-04 上限 768 KiB -> 192 块", tenants["INS-04"]["cap_blocks"], 192)
        report.check("归一: 未修正声明原样保留（INS-01/05/06 无修正字段）",
                     all(tenants[i]["corrected_fields"] == [] for i in ("INS-01", "INS-05", "INS-06"))
                     and tenants["INS-01"]["weight_raw"] == 3)

        # 4) 合并真值核对
        compare_merge_plan(report, merge_report, batches, stripe_width)
        rels = {(g["round"], tuple(g["member_batch_ids"])): g["overlap_relation"]
                for rp in merge_report["round_plans"] for g in rp["groups"]}
        r1_groups = [g for rp in merge_report["round_plans"] if rp["arrival_round"] == 1 for g in rp["groups"]]
        report.expect_equal("合并: 第 1 轮重叠+相邻链合成单个组", len(r1_groups), 1)
        r1_group = r1_groups[0]
        report.check("合并: 第 1 轮组 [0,3] 前后条带 5->4、节省 16 块、覆盖三家仪器、形态 partial_intersection",
                     r1_group["stripe_interval"] == [0, 3]
                     and r1_group["before_stripe_count"] == 5
                     and r1_group["after_stripe_count"] == 4
                     and r1_group["saved_blocks"] == 16
                     and r1_group["instrument_ids"] == ["INS-01", "INS-02", "INS-03"]
                     and r1_group["overlap_relation"] == "partial_intersection",
                     json.dumps(r1_group, ensure_ascii=False))
        full_pair_rec = next(
            (p for p in r1_group["pair_relations"]
             if {p["batch_a"], p["batch_b"]} == {"B001", "B002"}),
            None,
        )
        report.check("合并: 组内 B001/B002 完全重叠在成对关系中记录为 full",
                     full_pair_rec is not None and full_pair_rec["relation"] == "full",
                     json.dumps(r1_group["pair_relations"], ensure_ascii=False))
        r2_groups = [g for rp in merge_report["round_plans"] if rp["arrival_round"] == 2 for g in rp["groups"]]
        partial_group = next(g for g in r2_groups if "B004" in g["member_batch_ids"])
        report.check("合并: 第2轮 B004/B005 部分相交（含相邻链 B006）记录为 partial_intersection",
                     partial_group["overlap_relation"] == "partial_intersection"
                     and partial_group["stripe_interval"] == [4, 7]
                     and partial_group["saved_blocks"] == 16
                     and set(partial_group["instrument_ids"]) == {"INS-01", "INS-02", "INS-04"},
                     json.dumps(partial_group, ensure_ascii=False))
        disjoint_group = next(g for g in r2_groups if g["member_batch_ids"] == ["B007"])
        report.check("合并: B007 完全不重叠独立成组 [10,10]",
                     disjoint_group["stripe_interval"] == [10, 10]
                     and disjoint_group["overlap_relation"] == "single")
        tags = {b["batch_id"]: b["shape_tag"] for b in batches}
        report.check("样本: 三种区间形态标签齐全",
                     {"exact_whole_stripe", "cross_stripe_partial", "disjoint"} <= set(tags.values()))

        # 5) 账目恒等式与主样本关键时序
        ident = ledger["identity"]
        report.check("账目: 每轮派出量之和 == 实际派出批次块数之和",
                     ident["round_sum_equals_dispatched_batch_sum"])
        report.check("账目: 租户累计 == 各轮派出之和 且全部不超上限",
                     ident["tenant_used_sum_equals_round_dispatched_sum"] and ident["all_within_cap"],
                     json.dumps(ident, ensure_ascii=False))
        report.expect_equal("账目: 主样本总派出块数 524", ident["total_dispatched_blocks"], 524)
        low = {i for i, e in ledger["tenants"].items() if e["low_remaining_guarantee"]}
        report.expect_equal("账目: 低剩余保障标记集合", low,
                            {"INS-02", "INS-03", "INS-04", "INS-05", "INS-06"})
        report.expect_equal("账目: INS-03 超上限申请块数 128",
                            ledger["tenants"]["INS-03"]["over_cap_blocks"], 128)
        expected_rounds = {
            "B001": 1, "B002": 1, "B003": 1, "B004": 2, "B005": 2, "B006": 2, "B007": 2,
            "B008": 3, "B011": 3, "B009": 4, "B010": 4, "B012": 4, "B013": 4,
            "B014": 5, "B015": 5, "B016": 5, "B017": 5, "B018": 5, "B019": 5,
            "B021": 6, "B022": 6, "B023": 6, "B024": 6,
        }
        actual_rounds = {bid: o.get("dispatch_round") for bid, o in timeline["batch_outcomes"].items()
                         if o["outcome"] == "dispatched"}
        report.expect_equal("主时序: 23 个批次派出轮次与规则推演一致", actual_rounds, expected_rounds)
        b020 = timeline["batch_outcomes"]["B020"]
        report.check("主时序: B020 因 cap_exceeded 延后且为终态",
                     b020["outcome"] == "deferred" and b020["last_reason"] == "cap_exceeded")
        state = read_json(os.path.join(main_dir, "dispatch_state.json"))
        dispatched_ids = list(state["dispatched"].keys())
        appear_rounds = [bid for r in state["rounds"] for bid in r["dispatched_order"]]
        report.check("状态: 已派出批次无重复（状态表与轮次顺序一致）",
                     len(dispatched_ids) == len(set(dispatched_ids)) == 23
                     and sorted(appear_rounds) == sorted(dispatched_ids))

        # 6) 三个专项场景（生成器产出 + 期望真值）
        scenario_root = os.path.join(main_dir, "scenarios")
        scenario_pass = 0
        scenario_total = 0
        for name in ["guarantee_exhausted", "over_cap", "full_overlap"]:
            scn_dir = os.path.join(scenario_root, name)
            run_workdir(scn_dir, fresh=True)
            doc = read_json(os.path.join(scn_dir, "expectations.json"))
            scenario_total += len(doc["expectations"])
            scenario_pass += evaluate_expectations(report, scn_dir)
        report.check(f"场景: 三个专项样本期望全部满足（{scenario_pass}/{scenario_total}）",
                     scenario_pass == scenario_total, f"{scenario_pass}/{scenario_total}")

        # 7) 重启恢复：第 3 轮暂停 -> 恢复，对比全新全量
        restart_dir = os.path.join(temp_root, "restart")
        generate_all(restart_dir, DEFAULT_SEED)
        run_workdir(restart_dir, fresh=True, stop_after_round=3)
        paused_state = read_json(os.path.join(restart_dir, "dispatch_state.json"))
        report.expect_equal("重启: 暂停点 next_round=4 且状态 paused",
                            (paused_state["next_round"], paused_state["status"]), (4, "paused"))
        paused_dispatched = {bid: rec["dispatch_round"] for bid, rec in paused_state["dispatched"].items()}
        report.expect_equal("重启: 暂停前已派出 9 批且轮次为 1-3",
                            paused_dispatched,
                            {"B001": 1, "B002": 1, "B003": 1, "B004": 2, "B005": 2,
                             "B006": 2, "B007": 2, "B008": 3, "B011": 3})
        run_workdir(restart_dir, resume=True)
        restart_timeline = read_json(os.path.join(restart_dir, "reports", "dispatch_timeline.json"))
        restart_state = read_json(os.path.join(restart_dir, "dispatch_state.json"))

        full_dir = os.path.join(temp_root, "full")
        generate_all(full_dir, DEFAULT_SEED)
        run_workdir(full_dir, fresh=True)
        full_timeline = read_json(os.path.join(full_dir, "reports", "dispatch_timeline.json"))
        full_state = read_json(os.path.join(full_dir, "dispatch_state.json"))

        report.expect_equal("重启恢复: 逐批次派出时序/延后清单与全量一致",
                            restart_timeline["batch_outcomes"], full_timeline["batch_outcomes"])
        report.expect_equal("重启恢复: 逐轮记录（分配/顺序/合并/快照）完全一致",
                            restart_timeline["rounds"], full_timeline["rounds"])
        report.expect_equal("重启恢复: 最终租户占用状态一致",
                            restart_state["tenants"], full_state["tenants"])
        restart_appear = [bid for r in restart_state["rounds"] for bid in r["dispatched_order"]]
        report.check("重启恢复: 无同一批次重复派出",
                     len(restart_appear) == len(set(restart_appear)) == 23)
        # 恢复后前 3 轮的批次派出轮次不得改变
        first_three = {bid: o["dispatch_round"] for bid, o in restart_timeline["batch_outcomes"].items()
                       if o["outcome"] == "dispatched" and o["dispatch_round"] <= 3}
        report.expect_equal("重启恢复: 恢复前后第 1-3 轮批次轮次不变", first_three, paused_dispatched)

        # 8) 追加事件：局部重算 vs 全量重算
        append_report = run_append_comparison(main_dir)
        report.check("追加: 局部重算与全量重算逐项一致",
                     append_report["matched"] and all(append_report["checks"].values()),
                     json.dumps(append_report["differences"][:5], ensure_ascii=False))
        report.expect_equal("追加: 冻结轮次为 1-3、重算自第 4 轮起",
                            (append_report["frozen_rounds"], append_report["effective_round"]),
                            ([1, 2, 3], 4))
        report.check("追加: 受影响仪器识别为 INS-01/INS-06/INS-07",
                     set(append_report["affected_instruments"]) == {"INS-01", "INS-06", "INS-07"},
                     str(append_report["affected_instruments"]))

        # 9) 查询接口业务码（直接函数调用）
        ok_resp = query_instrument_round("INS-01", 2, workdir=main_dir)
        report.check("查询: INS-01 第2轮 code=0 且返回合并区间/派出量/剩余份额",
                     ok_resp["code"] == CODE_OK
                     and ok_resp["data"]["dispatched_blocks"] == 16
                     and ok_resp["data"]["remaining"]["guarantee_blocks_after_round"] == 64
                     and any(g["stripe_interval"] == [4, 7] for g in ok_resp["data"]["merged_stripe_intervals"]),
                     json.dumps(ok_resp, ensure_ascii=False)[:500])
        unknown = query_instrument_round("NOPE-9", 1, workdir=main_dir)
        report.expect_equal("查询: 不存在仪器返回业务码 10", unknown["code"], 10)
        future = query_instrument_round("INS-01", 99, workdir=main_dir)
        report.expect_equal("查询: 超出已推进轮次返回业务码 11", future["code"], 11)
        future7 = query_instrument_round("INS-01", 7, workdir=main_dir)
        report.expect_equal("查询: 第7轮（仅推进到6轮）返回业务码 11", future7["code"], 11)
        bad = query_instrument_round("INS-01", 0, workdir=main_dir)
        report.expect_equal("查询: 非法轮次返回业务码 2", bad["code"], 2)
        missing = query_instrument_round("INS-01", 1, workdir=os.path.join(temp_root, "empty"))
        report.expect_equal("查询: 状态缺失返回业务码 13", missing["code"], 13)

        # HTTP 接口冒烟
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_http_handler(main_dir, None))
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/query?instrument=INS-03&round=6", timeout=5) as resp:
                http_ok = json.loads(resp.read().decode("utf-8"))
            with urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/query?instrument=GHOST&round=1", timeout=5) as resp:
                http_unknown = json.loads(resp.read().decode("utf-8"))
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=5) as resp:
                health = json.loads(resp.read().decode("utf-8"))
        finally:
            server.shutdown()
            server.server_close()
        report.check("查询(HTTP): /query 正常返回 code=0", http_ok["code"] == 0
                     and http_ok["data"]["instrument_id"] == "INS-03", json.dumps(http_ok)[:300])
        report.check("查询(HTTP): 未知仪器返回 code=10 且 HTTP 不抛错", http_unknown["code"] == 10)
        report.check("查询(HTTP): /health 存活", health["code"] == 0)

        # CLI 子进程与退出码
        cli_ok = subprocess.run(
            [sys.executable, os.path.join(HERE, "query_interface.py"), "query",
             "--instrument", "INS-02", "--round", "1", "--workdir", main_dir],
            capture_output=True, text=True, timeout=30)
        cli_payload = json.loads(cli_ok.stdout)
        report.check("查询(CLI): 正常查询退出码 0 且 JSON code=0",
                     cli_ok.returncode == 0 and cli_payload["code"] == 0
                     and cli_payload["data"]["dispatched_blocks"] == 16,
                     cli_ok.stderr[-300:])
        cli_bad = subprocess.run(
            [sys.executable, os.path.join(HERE, "query_interface.py"), "query",
             "--instrument", "GHOST", "--round", "1", "--workdir", main_dir],
            capture_output=True, text=True, timeout=30)
        cli_bad_payload = json.loads(cli_bad.stdout)
        report.check("查询(CLI): 未知仪器退出码 10 且 JSON code=10",
                     cli_bad.returncode == 10 and cli_bad_payload["code"] == 10)

        # 10) 幂等重复运行：已完成状态下再跑一次，报告字节不变
        timeline_bytes_before = open(os.path.join(main_dir, "reports", "dispatch_timeline.json"), "rb").read()
        run_workdir(main_dir, fresh=False)
        timeline_bytes_after = open(os.path.join(main_dir, "reports", "dispatch_timeline.json"), "rb").read()
        report.check("幂等: 已完成状态重复运行不改变时序报告", timeline_bytes_before == timeline_bytes_after)

    except Exception as exc:  # 验收脚本自身的异常也要落成失败项
        import traceback
        traceback.print_exc()
        report.check("验收脚本执行无异常", False, f"{type(exc).__name__}: {exc}")
    finally:
        report_path = os.path.join(HERE, "acceptance_report.json")
        summary = {
            "total": len(report.checks),
            "passed": sum(1 for c in report.checks if c["ok"]),
            "failed": len(report.failures),
            "failures": report.failures,
            "checks": report.checks,
            "temp_root": temp_root,
        }
        with open(report_path, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(summary, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")
        if args.keep_temp or report.failures:
            print(f"[accept] temp dir kept: {temp_root}")
        else:
            shutil.rmtree(temp_root, ignore_errors=True)

    print(f"\n[accept] {sum(1 for c in report.checks if c['ok'])}/{len(report.checks)} checks passed; "
          f"report={os.path.join(HERE, 'acceptance_report.json')}")
    if report.failures:
        print("[accept] FAILURES:")
        for failure in report.failures:
            print(f"  - {failure}")
        return 1
    print("[accept] ACCEPTANCE PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
