"""验收套件：把任务验收口径固化为可重复执行的检查。

覆盖：
- 固定种子重复运行一致（纯计算报告 canonical 哈希 + 二次落盘替换）；
- 主运行真值核对：预算不超限、段长与内嵌真值一致、位置重置、块对角掩码、
  两份清单互不重叠且覆盖全部未入批样本、逐样本比对全匹配；
- 边界场景：恰好填满预算、单样本超长+重试、剩余不足+重试/终态、
  相邻段边界、零/负/过小预算、非法输入统计；
- 故障注入：篡改位置/掩码后由比对器定位首个分歧的批次/段/段内位置/字段，
  并返回 E_DIFF_POS=4101 / E_DIFF_MASK=4102；
- SQLite：同配置重跑整体替换、版本共存、旧版本回读还原丢弃原因与段编号。
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np

from . import errors as ec
from .config import Config
from .packing import BatchBudget, Sample, pack_samples
from .pipeline import canonical_dumps, execute_pipeline, run_to_disk, write_json
from .reference import compare_packed_batches, standalone_forward
from .samples import generate_manifest, validate_entries
from .snapshot import list_versions, readback_version, write_snapshot

TASK_TYPES = ("appearance_diff", "handover_qa")
TARGET_RATIO = {"appearance_diff": 0.42, "handover_qa": 0.58}


def _scenario_config(**overrides: Any) -> Config:
    base = Config(
        seed=20261202,
        n_source_batches=4,
        task_types=TASK_TYPES,
        target_ratio=dict(TARGET_RATIO),
        tiers=(),
        budget_plan=(),
        shuffle_budget_order=False,
        max_retries=3,
        include_illegal_probes=False,
    )
    return replace(base, **overrides)


def _sample(sid: str, length: int, task: str = "appearance_diff",
            source: str = "LOAN-01", tier: str = "scenario", ordinal: int = 0) -> Sample:
    return Sample(
        sample_id=sid, length=length, task_type=task, source_batch_id=source,
        tier=tier, entry_index=ordinal, ordinal=ordinal,
    )


class CheckBoard:
    def __init__(self) -> None:
        self.checks: list[dict[str, Any]] = []

    def add(self, name: str, ok: bool, detail: Any = None) -> bool:
        self.checks.append({"name": name, "ok": bool(ok), "detail": detail})
        return bool(ok)

    @property
    def passed(self) -> int:
        return sum(1 for check in self.checks if check["ok"])

    @property
    def failed(self) -> int:
        return sum(1 for check in self.checks if not check["ok"])

    @property
    def ok(self) -> bool:
        return self.failed == 0

    def as_list(self) -> list[dict[str, Any]]:
        return self.checks


# ---------------------------------------------------------------------------
# 边界场景
# ---------------------------------------------------------------------------

def scenario_exact_fill() -> dict[str, Any]:
    config = _scenario_config(seed=101, max_retries=3)
    samples = [
        _sample("EX-FILL-1", 10, "appearance_diff", "LOAN-01", "short", 0),
        _sample("EX-FILL-2", 20, "handover_qa", "LOAN-02", "medium", 1),
        _sample("EX-FILL-3", 30, "handover_qa", "LOAN-03", "long", 2),
    ]
    budgets = [BatchBudget("B-EXACT", 0, 60, "exact_fill")]
    bundle = execute_pipeline(config, samples, budgets)
    board = CheckBoard()
    batch = bundle.packing.batches[0]
    data = bundle.batch_arrays["B-EXACT"]
    expected_pos = np.concatenate([np.arange(10), np.arange(20), np.arange(30)])
    board.add("exact_fill: 段长之和恰好等于预算", batch.used_tokens == 60 == batch.budget.budget,
              {"used": batch.used_tokens, "budget": batch.budget.budget})
    board.add("exact_fill: 段起止下标连续且逐项正确",
              [(s.start, s.end, s.length) for s in batch.segments] ==
              [(0, 10, 10), (10, 30, 20), (30, 60, 30)],
              [s.to_dict() for s in batch.segments])
    board.add("exact_fill: 位置序列三段归零连续",
              np.array_equal(data.position_ids, expected_pos)
              and data.position_ids[10] == 0 and data.position_ids[30] == 0,
              {"position_ids": data.position_ids.tolist()})
    board.add("exact_fill: 不是跨段连续编号(旧bug)",
              not np.array_equal(data.position_ids, np.arange(60)),
              {"naive_continuous_head_at_10": int(np.arange(60)[10])})
    board.add("exact_fill: 块对角掩码真值一致且块外不可见",
              data.mask_check["full_matrix_matches_truth"]
              and data.mask_check["all_off_block_invisible"],
              data.mask_check)
    board.add("exact_fill: 逐样本前向比对全匹配",
              bundle.consistency_summary["all_match"],
              bundle.consistency_summary)
    return {"name": "exact_fill", "ok": board.ok, "checks": board.as_list()}


def scenario_oversize_and_retry() -> dict[str, Any]:
    config = _scenario_config(seed=202, max_retries=1)  # 首次 + 1 次重试
    samples = [
        _sample("OS-BIG", 120, "handover_qa", "LOAN-01", "long", 0),
        _sample("OS-SMALL", 8, "appearance_diff", "LOAN-02", "short", 1),
        _sample("OS-HUGE", 500, "handover_qa", "LOAN-03", "ultra", 2),
    ]
    budgets = [
        BatchBudget("B-OS-0", 0, 64, "small"),
        BatchBudget("B-OS-1", 1, 256, "large"),
        BatchBudget("B-OS-2", 2, 128, "medium"),
    ]
    bundle = execute_pipeline(config, samples, budgets)
    packing = bundle.packing
    board = CheckBoard()
    big_events = [e for e in packing.events if e.sample_id == "OS-BIG"]
    huge_drop = next((r for r in packing.dropped if r.sample_id == "OS-HUGE"), None)
    big_placed_batch = next(
        (b.budget.batch_id for b in packing.batches for s in b.segments if s.sample_id == "OS-BIG"),
        None,
    )
    small_placed_batch = next(
        (b.budget.batch_id for b in packing.batches for s in b.segments if s.sample_id == "OS-SMALL"),
        None,
    )
    board.add("oversize: 超长样本在64预算批触发 E_OVERSIZE(3001) 且记录剩余64",
              any(e.reason_code == ec.E_OVERSIZE and e.batch_id == "B-OS-0"
                  and e.remaining_budget == 64 and e.sample_length == 120
                  and e.outcome == ec.OUTCOME_DEFERRED for e in big_events),
              [e.to_dict() for e in big_events])
    board.add("oversize: 延后样本在后续256预算批重试成功",
              big_placed_batch == "B-OS-1" and small_placed_batch == "B-OS-0",
              {"big_placed_batch": big_placed_batch, "small_placed_batch": small_placed_batch})
    board.add("oversize: 超过计划最大预算(500>256)的样本终态丢弃且原因可追溯",
              huge_drop is not None and huge_drop.reason_code == ec.E_OVERSIZE
              and huge_drop.terminal_kind == "PERMANENT_OVERSIZE"
              and huge_drop.last_batch_id == "B-OS-0"
              and huge_drop.last_remaining_budget == 56
              and huge_drop.sample_length == 500,
              huge_drop.to_dict() if huge_drop else None)
    board.add("oversize: 清单覆盖且互不重叠",
              packing.coverage_check()["covers_all_valid"]
              and packing.coverage_check()["lists_disjoint"],
              packing.coverage_check())
    board.add("oversize: 比对全匹配", bundle.consistency_summary["all_match"],
              bundle.consistency_summary)
    return {"name": "oversize_retry_terminal", "ok": board.ok, "checks": board.as_list()}


def scenario_remaining_insufficient() -> dict[str, Any]:
    board = CheckBoard()
    # 子场景 1：剩余不足且 max_retries=0 -> 当批终态丢弃，原因类别 B。
    config_drop = _scenario_config(seed=303, max_retries=0)
    samples = [
        _sample("RM-A", 12, "appearance_diff", "LOAN-01", "short", 0),
        _sample("RM-B", 12, "handover_qa", "LOAN-02", "medium", 1),
    ]
    budgets = [BatchBudget("B-RM-0", 0, 20, "tight")]
    bundle_drop = execute_pipeline(config_drop, samples, budgets)
    packing_drop = bundle_drop.packing
    dropped_b = next((r for r in packing_drop.dropped if r.sample_id == "RM-B"), None)
    event_b = next((e for e in packing_drop.events if e.sample_id == "RM-B"), None)
    board.add("remaining: 首段占用12后剩余8，第二段12触发 E_REMAINING_INSUFFICIENT(3002)",
              event_b is not None and event_b.reason_code == ec.E_REMAINING_INSUFFICIENT
              and event_b.batch_budget == 20 and event_b.remaining_budget == 8
              and event_b.sample_length == 12,
              event_b.to_dict() if event_b else None)
    board.add("remaining: 重试额度为0时标记终态丢弃并记录批次/剩余/长度",
              dropped_b is not None and dropped_b.reason_code == ec.E_REMAINING_INSUFFICIENT
              and dropped_b.last_batch_id == "B-RM-0"
              and dropped_b.last_remaining_budget == 8,
              dropped_b.to_dict() if dropped_b else None)
    board.add("remaining: 先到样本正常落段 start=0 length=12",
              packing_drop.batches[0].segments[0].sample_id == "RM-A"
              and packing_drop.batches[0].used_tokens == 12,
              packing_drop.batches[0].to_dict(config_drop))

    # 子场景 2：给后续批次更大预算 -> 延后重试成功，事件链可回溯。
    config_retry = _scenario_config(seed=304, max_retries=2)
    budgets_retry = [
        BatchBudget("B-RR-0", 0, 20, "tight"),
        BatchBudget("B-RR-1", 1, 24, "roomy"),
    ]
    bundle_retry = execute_pipeline(config_retry, samples, budgets_retry)
    packing_retry = bundle_retry.packing
    b_events = [e for e in packing_retry.events if e.sample_id == "RM-B"]
    b_batch = next(
        (b.budget.batch_id for b in packing_retry.batches for s in b.segments if s.sample_id == "RM-B"),
        None,
    )
    board.add("remaining-retry: 首次剩余不足记 DEFERRED_RETRY，下一批重试装入",
              len(b_events) == 1 and b_events[0].outcome == ec.OUTCOME_DEFERRED
              and b_events[0].reason_code == ec.E_REMAINING_INSUFFICIENT
              and b_batch == "B-RR-1"
              and not packing_retry.dropped
              and not packing_retry.deferred,
              {"events": [e.to_dict() for e in b_events], "placed_batch": b_batch})
    board.add("remaining-retry: 比对全匹配",
              bundle_retry.consistency_summary["all_match"],
              bundle_retry.consistency_summary)
    return {"name": "remaining_insufficient_retry", "ok": board.ok, "checks": board.as_list()}


def scenario_adjacent_boundary() -> dict[str, Any]:
    config = _scenario_config(seed=404, max_retries=3)
    lengths = [8, 12, 5]
    samples = [
        _sample("ADJ-1", 8, "appearance_diff", "LOAN-01", "short", 0),
        _sample("ADJ-2", 12, "handover_qa", "LOAN-02", "medium", 1),
        _sample("ADJ-3", 5, "appearance_diff", "LOAN-03", "short", 2),
    ]
    budgets = [BatchBudget("B-ADJ", 0, 100, "adjacent")]
    bundle = execute_pipeline(config, samples, budgets)
    data = bundle.batch_arrays["B-ADJ"]
    mask = data.mask
    board = CheckBoard()
    expected_pos = np.concatenate([np.arange(8), np.arange(12), np.arange(5)])
    board.add("adjacent: 三段相邻位置在 8/20 边界归零",
              np.array_equal(data.position_ids, expected_pos)
              and data.position_ids[8] == 0 and data.position_ids[20] == 0
              and data.position_ids[24] == 4,
              {"position_ids": data.position_ids.tolist()})
    board.add("adjacent: 边界跨段掩码全部不可见",
              not mask[8, 0] and not mask[0, 8] and not mask[20, 19]
              and not mask[19, 20] and not mask[20, 8],
              {"mask[8,0]": bool(mask[8, 0]), "mask[0,8]": bool(mask[0, 8]),
               "mask[20,19]": bool(mask[20, 19])})
    board.add("adjacent: 段内下三角(含对角)可见",
              bool(mask[7, 0]) and bool(mask[8, 8]) and bool(mask[19, 8])
              and bool(mask[20, 20]) and bool(mask[24, 24]),
              {"mask[7,0]": bool(mask[7, 0]), "mask[19,8]": bool(mask[19, 8])})
    naive_causal = np.tril(np.ones((25, 25), dtype=bool))
    board.add("adjacent: 块对角掩码不同于旧的全序列因果掩码(越界关注被消除)",
              bool(naive_causal[8, 0]) and not bool(mask[8, 0])
              and data.mask_check["full_matrix_matches_truth"],
              {"naive[8,0]": bool(naive_causal[8, 0]), "block[8,0]": bool(mask[8, 0])})
    board.add("adjacent: 比对全匹配", bundle.consistency_summary["all_match"],
              bundle.consistency_summary)
    return {"name": "adjacent_boundary", "ok": board.ok, "checks": board.as_list()}


def scenario_budget_starved() -> dict[str, Any]:
    board = CheckBoard()
    config = _scenario_config(seed=505, max_retries=5)
    entries = [
        {"sample_id": "ST-1", "token_length": 10, "task_type": "appearance_diff",
         "source_loan_batch": "LOAN-01"},
        {"sample_id": "ST-2", "token_length": 20, "task_type": "handover_qa",
         "source_loan_batch": "LOAN-02"},
    ]
    validation = validate_entries(entries, config)

    # 子场景 1：零预算批给出 E_BUDGET_EMPTY_CAPACITY，样本延后并在后续正常批重试成功。
    budgets_recover = [
        BatchBudget("B-ZERO", 0, 0, "zero"),
        BatchBudget("B-OK", 1, 100, "normal"),
    ]
    bundle_recover = execute_pipeline(
        config, validation.samples, budgets_recover, validation=validation
    )
    packing_recover = bundle_recover.packing
    cap_zero = packing_recover.capacity_events[0]
    zero_events = [e for e in packing_recover.events if e.batch_id == "B-ZERO"]
    placed_ok_batch = {
        s.sample_id for b in packing_recover.batches if b.budget.batch_id == "B-OK"
        for s in b.segments
    }
    board.add("starved-zero: 预算0不足以容纳任何非空样本 -> E_BUDGET_EMPTY_CAPACITY(3003)",
              len(packing_recover.capacity_events) == 1
              and cap_zero.code == ec.E_BUDGET_EMPTY_CAPACITY
              and cap_zero.batch_id == "B-ZERO" and cap_zero.budget == 0
              and cap_zero.min_pending_length == 10,
              cap_zero.to_dict())
    board.add("starved-zero: 零预算批的失败记录 E_OVERSIZE 且剩余为0、 outcome=DEFERRED_RETRY",
              len(zero_events) == 2
              and all(e.reason_code == ec.E_OVERSIZE and e.remaining_budget == 0
                      and e.outcome == ec.OUTCOME_DEFERRED for e in zero_events),
              [e.to_dict() for e in zero_events])
    board.add("starved-zero: 延后样本在后续100预算批全部重试装入且比对全匹配",
              placed_ok_batch == {"ST-1", "ST-2"}
              and not packing_recover.dropped and not packing_recover.deferred
              and bundle_recover.consistency_summary["all_match"],
              {"placed_in_B_OK": sorted(placed_ok_batch)})

    # 子场景 2：整个计划的预算都装不下任何样本 -> 确定的终态丢弃与覆盖，不崩溃。
    budgets_all_starved = [
        BatchBudget("B-Z0", 0, 0, "zero"),
        BatchBudget("B-TINY", 1, 5, "too_small"),
    ]
    bundle_starved = execute_pipeline(
        config, validation.samples, budgets_all_starved, validation=validation
    )
    packing_starved = bundle_starved.packing
    board.add("starved-all: 全计划无可行预算时样本终态丢弃(3001/PERMANENT)且两清单覆盖",
              {r.sample_id for r in packing_starved.dropped} == {"ST-1", "ST-2"}
              and all(r.reason_code == ec.E_OVERSIZE
                      and r.terminal_kind == "PERMANENT_OVERSIZE"
                      and r.last_batch_id == "B-Z0"
                      and r.last_remaining_budget == 0 for r in packing_starved.dropped)
              and not packing_starved.deferred
              and packing_starved.coverage_check()["covers_all_valid"],
              packing_starved.coverage_check())

    # 子场景 3：负预算作为非法边界给出 E_BUDGET_INVALID(3004) 且流程不崩溃。
    neg_packing = pack_samples(
        [_sample("NEG-1", 10, ordinal=0)],
        [BatchBudget("B-NEG", 0, -3, "negative")],
        config,
    )
    board.add("starved-neg: 负预算给出 E_BUDGET_INVALID(3004) 的确定结果",
              neg_packing.capacity_events[0].code == ec.E_BUDGET_INVALID
              and neg_packing.events[0].reason_code == ec.E_BUDGET_INVALID
              and neg_packing.dropped[0].sample_id == "NEG-1",
              {"capacity": neg_packing.capacity_events[0].to_dict(),
               "event": neg_packing.events[0].to_dict()})
    board.add("starved-serializable: 边界结果可 canonical 序列化",
              bool(canonical_dumps(bundle_recover.report)), None)
    return {"name": "budget_starved_boundary", "ok": board.ok, "checks": board.as_list()}


def scenario_illegal_inputs() -> dict[str, Any]:
    config = _scenario_config(seed=606, max_retries=3)
    entries = [
        {"sample_id": "OK-1", "token_length": 10, "task_type": "appearance_diff",
         "source_loan_batch": "LOAN-01"},
        {"sample_id": "BAD-ZERO", "token_length": 0, "task_type": "appearance_diff"},
        {"sample_id": "BAD-NEG", "token_length": -5, "task_type": "handover_qa"},
        {"sample_id": "BAD-TASK", "token_length": 10, "task_type": "not_a_task"},
        {"sample_id": "DUP-X", "token_length": 10, "task_type": "appearance_diff"},
        {"sample_id": "DUP-X", "token_length": 11, "task_type": "handover_qa"},
        {"sample_id": "BAD-STRLEN", "token_length": "abc", "task_type": "appearance_diff"},
        {"sample_id": "BAD-BOOL", "token_length": True, "task_type": "appearance_diff"},
        {"token_length": 25, "task_type": "appearance_diff"},
    ]
    validation = validate_entries(entries, config)
    budgets = [BatchBudget("B-ILLEGAL", 0, 100, "ok")]
    bundle = execute_pipeline(config, validation.samples, budgets, validation=validation)
    board = CheckBoard()
    stats = validation.stats
    board.add("illegal: 9 条输入中 2 条合法、7 条非法被跳过",
              validation.total_entries == 9 and len(validation.samples) == 2
              and validation.illegal_count == 7,
              validation.to_report_dict())
    board.add("illegal: 跳过原因统计覆盖零/负长度、未知任务、重复ID、类型错误、缺ID",
              stats.get(ec.code_name(ec.E_LEN_NON_POSITIVE)) == 2
              and stats.get(ec.code_name(ec.E_TASK_TYPE_UNKNOWN)) == 1
              and stats.get(ec.code_name(ec.E_DUPLICATE_SAMPLE_ID)) == 1
              and stats.get(ec.code_name(ec.E_LENGTH_MALFORMED)) == 2
              and stats.get(ec.code_name(ec.E_ID_MISSING)) == 1,
              stats)
    board.add("illegal: 合法样本继续装箱且比对全匹配(处理不中断)",
              bundle.packing.placed_sample_ids == ["OK-1", "DUP-X"]
              and bundle.consistency_summary["all_match"],
              {"placed": bundle.packing.placed_sample_ids,
               "consistency": bundle.consistency_summary})
    return {"name": "illegal_inputs", "ok": board.ok, "checks": board.as_list()}


def scenario_fault_injection() -> dict[str, Any]:
    config = _scenario_config(seed=707, max_retries=3)
    samples = [
        _sample("FI-1", 10, "appearance_diff", "LOAN-01", "short", 0),
        _sample("FI-2", 12, "handover_qa", "LOAN-02", "medium", 1),
    ]
    budgets = [BatchBudget("B-FI", 0, 100, "fault")]
    bundle = execute_pipeline(config, samples, budgets)
    data = bundle.batch_arrays["B-FI"]
    refs = {s.sample_id: standalone_forward(s, config) for s in samples}
    board = CheckBoard()

    # 1) 位置编号篡改 -> 直接比较段切片。
    pos_bad = data.position_ids.copy()
    pos_bad[2] = 99
    seg0 = bundle.packing.batches[0].segments[0]
    from .reference import compare_segment
    pos_cmp = compare_segment(
        seg0, pos_bad[0:10], data.mask[0:10, 0:10],
        bundle.batch_outputs["B-FI"][0:10], refs["FI-1"], config.output_tol,
    )
    board.add("fault-pos: 篡改位置后定位 E_DIFF_POS(4101)/字段 position_ids/段内位置2",
              pos_cmp.first_diff is not None
              and pos_cmp.first_diff["code"] == ec.E_DIFF_POS
              and pos_cmp.first_diff["field"] == "position_ids"
              and pos_cmp.first_diff["local_position"] == 2
              and pos_cmp.first_diff["expected"] == 2
              and pos_cmp.first_diff["actual"] == 99,
              pos_cmp.first_diff)

    # 2) 掩码取值篡改（下三角可见项翻为不可见）。
    mask_bad = data.mask.copy()
    mask_bad[1, 0] = False
    mask_cmp = compare_segment(
        seg0, data.position_ids[0:10], mask_bad[0:10, 0:10],
        bundle.batch_outputs["B-FI"][0:10], refs["FI-1"], config.output_tol,
    )
    board.add("fault-mask: 篡改掩码后定位 E_DIFF_MASK(4102)/字段 mask/块内(1,0)",
              mask_cmp.first_diff is not None
              and mask_cmp.first_diff["code"] == ec.E_DIFF_MASK
              and mask_cmp.first_diff["field"] == "mask"
              and mask_cmp.first_diff["block_row"] == 1
              and mask_cmp.first_diff["block_col"] == 0
              and mask_cmp.first_diff["expected"] is True
              and mask_cmp.first_diff["actual"] is False,
              mask_cmp.first_diff)

    # 3) 全局比对路径：位置污染应定位到全局首个分歧批次/段。
    bad_positions = {bid: arr.copy() for bid, arr in
                     ((bid, d.position_ids) for bid, d in bundle.batch_arrays.items())}
    bad_positions["B-FI"][2] = 99
    _records, summary_pos = compare_packed_batches(
        bundle.packing, bad_positions,
        {bid: d.mask for bid, d in bundle.batch_arrays.items()},
        bundle.batch_outputs, refs, config,
    )
    fd = summary_pos["first_divergence"]
    board.add("fault-global-pos: 全局首分歧定位 B-FI/段0/FI-1/位置2",
              fd is not None and fd["code"] == ec.E_DIFF_POS
              and fd["batch_id"] == "B-FI" and fd["segment_index"] == 0
              and fd["sample_id"] == "FI-1" and fd["local_position"] == 2,
              fd)

    bad_masks = {bid: d.mask.copy() for bid, d in bundle.batch_arrays.items()}
    bad_masks["B-FI"][1, 0] = False
    _records2, summary_mask = compare_packed_batches(
        bundle.packing,
        {bid: d.position_ids for bid, d in bundle.batch_arrays.items()},
        bad_masks, bundle.batch_outputs, refs, config,
    )
    fd2 = summary_mask["first_divergence"]
    board.add("fault-global-mask: 全局首分歧定位 B-FI/段0/掩码(行1,列0)",
              fd2 is not None and fd2["code"] == ec.E_DIFF_MASK
              and fd2["batch_id"] == "B-FI" and fd2["segment_index"] == 0
              and fd2["block_row"] == 1 and fd2["block_col"] == 0,
              fd2)

    # 4) 干净基线必须全匹配（证明告警来自注入而非管线错误）。
    board.add("fault-baseline: 未污染的打包结果逐段全匹配",
              bundle.consistency_summary["all_match"],
              bundle.consistency_summary)
    return {"name": "fault_injection_localization", "ok": board.ok, "checks": board.as_list(),
            "position_fault": pos_cmp.first_diff, "mask_fault": mask_cmp.first_diff}


ALL_SCENARIOS = [
    scenario_exact_fill,
    scenario_oversize_and_retry,
    scenario_remaining_insufficient,
    scenario_adjacent_boundary,
    scenario_budget_starved,
    scenario_illegal_inputs,
    scenario_fault_injection,
]


def run_scenarios(out_dir: Path) -> dict[str, Any]:
    results = [fn() for fn in ALL_SCENARIOS]
    report = {
        "schema": "loanpack.scenario_report/v1",
        "scenario_count": len(results),
        "passed": sum(1 for r in results if r["ok"]),
        "failed": sum(1 for r in results if not r["ok"]),
        "all_ok": all(r["ok"] for r in results),
        "scenarios": results,
    }
    write_json(out_dir / "edge_scenarios_report.json", report)
    fault = next((r for r in results if r["name"] == "fault_injection_localization"), None)
    if fault is not None:
        write_json(out_dir / "fault_injection_report.json", fault)
    return report


# ---------------------------------------------------------------------------
# 主运行真值核对 + 确定性 + 快照
# ---------------------------------------------------------------------------

def check_main_bundle(bundle: Any, board: CheckBoard) -> None:
    report = bundle.report
    packing = bundle.packing
    config = bundle.config

    board.add("main: 结果业务码为 OK(0)", report["outcome_code"] == ec.OK,
              {"outcome_code": report["outcome_code"], "outcome_name": report["outcome_name"]})

    manifest = bundle.manifest
    # 真值以进入装箱的合法输入为准：生成清单样本 + 校验后保留的合法探针。
    truth_source = bundle.validation.samples if bundle.validation is not None and manifest else (
        manifest.samples if manifest else []
    )
    truth_by_id = {s.sample_id: s for s in truth_source}
    budget_by_id = {b.batch_id: b for b in manifest.budgets} if manifest else {}

    budget_ok = True
    truth_ok = True
    truth_details: list[dict[str, Any]] = []
    contiguous_ok = True
    for batch in packing.batches:
        if batch.used_tokens > batch.budget.budget:
            budget_ok = False
        cursor = 0
        for seg in batch.segments:
            if seg.start != cursor or seg.end != cursor + seg.length:
                contiguous_ok = False
            cursor = seg.end
            truth = truth_by_id.get(seg.sample_id)
            if truth is None or seg.length != truth.length \
                    or seg.task_type != truth.task_type \
                    or seg.source_batch_id != truth.source_batch_id:
                truth_ok = False
                truth_details.append({
                    "segment": seg.to_dict(),
                    "truth": truth.to_dict() if truth else None,
                })
        if cursor != batch.sequence_length:
            contiguous_ok = False
        # 与清单预算真值一致
        mb = budget_by_id.get(batch.budget.batch_id)
        if mb is None or mb.budget != batch.budget.budget:
            budget_ok = False

    board.add("main: 每批段长之和不超过该批预算且预算与清单真值一致", budget_ok,
              {"batches": [
                  {"batch_id": b.budget.batch_id, "budget": b.budget.budget,
                   "used": b.used_tokens} for b in packing.batches]})
    board.add("main: 段起止下标连续、与内嵌长度真值逐项一致",
              truth_ok and contiguous_ok, truth_details[:5] or "all segments match truth")

    pos_ok = all(c["all_reset_contiguous"] for c in report["position_checks"].values())
    mask_ok = all(
        c["full_matrix_matches_truth"] and c["all_off_block_invisible"]
        and c["all_blocks_lower_triangular"]
        for c in report["mask_checks"].values()
    )
    board.add("main: 所有批次位置编号逐段归零连续", pos_ok,
              {bid: c["all_reset_contiguous"] for bid, c in report["position_checks"].items()})
    board.add("main: 所有批次块对角掩码逐块下三角且块外不可见", mask_ok,
              {bid: {"full": c["full_matrix_matches_truth"],
                     "off": c["all_off_block_invisible"]}
               for bid, c in report["mask_checks"].items()})

    coverage = packing.coverage_check()
    board.add("main: 丢弃/延后清单互不重叠且覆盖全部未入批样本",
              coverage["lists_disjoint"] and coverage["covers_all_unpacked"]
              and coverage["covers_all_valid"], coverage)

    cs = bundle.consistency_summary
    board.add("main: 逐样本前向比对全部一致(无 E_DIFF)",
              cs["all_match"] and cs["mismatched_segments"] == 0,
              {k: cs[k] for k in ("total_segments_compared", "matched_segments",
                                  "mismatched_segments", "reference_samples_computed",
                                  "first_divergence")})

    validation = bundle.validation
    board.add("main: 非法探针条目被统计并跳过(标准运行即覆盖要求8)",
              validation is not None and validation.illegal_count >= 7
              and validation.total_entries == len(manifest.samples) + 8,
              validation.to_report_dict() if validation else None)

    ratio = report["ratio_overview"]
    board.add("main: 已装样本任务类型比例接近配置目标(计数偏差<=0.18)",
              all(abs(ratio["achieved_count_ratio"][tt] - ratio["target_ratio"][tt]) <= 0.18
                  for tt in TASK_TYPES),
              ratio)


def determinism_check(config: Config, board: CheckBoard) -> dict[str, Any]:
    manifest = generate_manifest(config)
    b1 = execute_pipeline(config, manifest.samples, manifest.budgets)
    b2 = execute_pipeline(config, manifest.samples, manifest.budgets)
    h1 = __import__("hashlib").sha256(canonical_dumps(b1.report).encode("utf-8")).hexdigest()
    h2 = __import__("hashlib").sha256(canonical_dumps(b2.report).encode("utf-8")).hexdigest()
    manifest_h1 = __import__("hashlib").sha256(
        canonical_dumps(manifest.to_manifest_dict()).encode("utf-8")
    ).hexdigest()
    arrays_same = all(
        np.array_equal(b1.batch_arrays[bid].position_ids, b2.batch_arrays[bid].position_ids)
        and np.array_equal(b1.batch_arrays[bid].mask, b2.batch_arrays[bid].mask)
        for bid in b1.batch_arrays
    )
    ok = h1 == h2 and arrays_same
    board.add("determinism: 同一配置两次纯计算报告/位置/掩码完全一致", ok,
              {"report_sha256": h1, "repeat_report_sha256": h2,
               "manifest_sha256": manifest_h1, "arrays_identical": arrays_same})
    return {"report_sha256": h1, "manifest_sha256": manifest_h1}


def _version_row_counts(db_path: Path, version_id: str) -> dict[str, int]:
    conn = sqlite3.connect(str(db_path))
    try:
        tables = ["batches", "segments", "positions", "masks", "attempt_events",
                  "unpacked_samples", "illegal_samples", "consistency_results",
                  "consistency_summary", "snapshot_meta"]
        return {table: conn.execute(
            f"SELECT COUNT(*) FROM {table} WHERE version_id=?", (version_id,)
        ).fetchone()[0] for table in tables}
    finally:
        conn.close()


def snapshot_checks(config: Config, out_dir: Path, board: CheckBoard,
                    first_bundle: Any) -> dict[str, Any]:
    db_path = out_dir / "loanpack_snapshot.db"
    version_id = config.version_id
    versions_before = list_versions(db_path)
    counts_before = _version_row_counts(db_path, version_id)

    # 同配置重跑：整体替换而非追加。
    second = run_to_disk(config, out_dir, db_path, write_sqlite=True)
    versions_after = list_versions(db_path)
    counts_after = _version_row_counts(db_path, version_id)
    same_version_rows = [v for v in versions_after if v["version_id"] == version_id]
    replace_ok = (
        counts_before == counts_after
        and len(same_version_rows) == 1
        and len(versions_after) == len(versions_before)
        and second.config.version_id == version_id
    )
    board.add("snapshot: 同一配置重跑识别同一版本并事务内整体替换(行数不变)",
              replace_ok, {"counts_before": counts_before, "counts_after": counts_after,
                           "versions": [v["version_id"] for v in versions_after]})

    # 回读当前版本，还原段编号与丢弃原因。
    readback = readback_version(db_path, version_id)
    rb_pos_ok = True
    for rb_batch in readback["batches"]:
        bid = rb_batch["batch"]["batch_id"]
        original = second.batch_arrays[bid]
        if not np.array_equal(np.asarray(rb_batch["position_ids"]), original.position_ids):
            rb_pos_ok = False
        if not np.array_equal(rb_batch["mask"], original.mask):
            rb_pos_ok = False
    drop_restore_ok = True
    drop_details = []
    report_dropped = {r.sample_id: r for r in second.packing.dropped}
    for row in readback["dropped_samples"]:
        original = report_dropped.get(row["sample_id"])
        if original is None or row["reason_code"] != original.reason_code \
                or row["last_remaining_budget"] != original.last_remaining_budget \
                or row["sample_length"] != original.sample_length:
            drop_restore_ok = False
        drop_details.append({
            "sample_id": row["sample_id"], "list_kind": row["list_kind"],
            "reason_code": row["reason_code"], "reason_name": row["reason_name"],
            "last_batch_id": row["last_batch_id"],
            "last_remaining_budget": row["last_remaining_budget"],
            "sample_length": row["sample_length"],
        })
    deferred_restore = {r["sample_id"] for r in readback["deferred_samples"]}
    deferred_match = deferred_restore == {r.sample_id for r in second.packing.deferred}
    board.add("snapshot: 回读版本还原位置编号/掩码/丢弃原因/延后清单并通过复核",
              readback["readback_all_ok"] and rb_pos_ok and drop_restore_ok
              and deferred_match,
              {"readback_all_ok": readback["readback_all_ok"],
               "drop_records": drop_details,
               "deferred_ids": sorted(deferred_restore),
               "readback_checks": readback["readback_checks"]})

    # 不同配置版本共存：旧版本仍可独立回读。
    alt_config = replace(config, seed=config.seed + 7, max_retries=7)
    alt_manifest = generate_manifest(alt_config)
    alt_validation = validate_entries(alt_manifest.samples_as_raw_entries(), alt_config)
    alt_bundle = execute_pipeline(
        alt_config, alt_validation.samples, alt_manifest.budgets,
        validation=alt_validation, manifest=alt_manifest,
    )
    alt_db = out_dir / "snapshot_versions_demo.db"
    write_snapshot(
        alt_db, config=config, manifest=first_bundle.manifest,
        validation=first_bundle.validation, packing=first_bundle.packing,
        comparisons=first_bundle.comparisons,
        consistency_summary=first_bundle.consistency_summary,
        batch_arrays=first_bundle.batch_arrays,
        created_at_utc="2026-12-02T00:00:00+00:00", run_id="demo-v1",
    )
    write_snapshot(
        alt_db, config=alt_config, manifest=alt_manifest,
        validation=alt_validation, packing=alt_bundle.packing,
        comparisons=alt_bundle.comparisons,
        consistency_summary=alt_bundle.consistency_summary,
        batch_arrays=alt_bundle.batch_arrays,
        created_at_utc="2026-12-02T01:00:00+00:00", run_id="demo-v2",
    )
    demo_versions = list_versions(alt_db)
    rb_old = readback_version(alt_db, config.version_id)
    old_drop_ok = (
        rb_old["readback_all_ok"]
        and {r["sample_id"] for r in rb_old["dropped_samples"]}
        == {r.sample_id for r in first_bundle.packing.dropped}
    )
    rb_new = readback_version(alt_db, alt_config.version_id)
    board.add("snapshot: 不同配置摘要版本共存且旧版本可回读还原",
              len(demo_versions) == 2 and old_drop_ok and rb_new["readback_all_ok"],
              {"versions": [v["version_id"] for v in demo_versions],
               "old_version_readback_ok": rb_old["readback_all_ok"],
               "old_dropped_restored": [r["sample_id"] for r in rb_old["dropped_samples"]],
               "new_version_readback_ok": rb_new["readback_all_ok"]})

    readback_path = out_dir / f"readback_{version_id}.json"
    write_json(readback_path, {
        "version_id": version_id,
        "readback_all_ok": readback["readback_all_ok"],
        "readback_checks": readback["readback_checks"],
        "dropped_samples": readback["dropped_samples"],
        "deferred_samples": readback["deferred_samples"],
        "attempt_events": readback["attempt_events"],
    })
    return {"db_path": str(db_path), "version_id": version_id,
            "readback_path": str(readback_path)}


def run_acceptance(out_dir: str | Path, config: Config | None = None) -> dict[str, Any]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    config = config or Config.load(
        Path(__file__).resolve().parent.parent / "configs" / "default_config.json"
    )

    board = CheckBoard()
    # 1) 标准全管线运行（生成产物 + 主快照）。
    bundle = run_to_disk(config, out, out / "loanpack_snapshot.db", write_sqlite=True)
    check_main_bundle(bundle, board)

    # 2) 重复运行确定性。
    determinism_info = determinism_check(config, board)

    # 3) 边界/异常/故障注入场景。
    scenarios = run_scenarios(out)
    for scenario in scenarios["scenarios"]:
        board.add(f"scenario[{scenario['name']}]", scenario["ok"],
                 {"failed_checks": [c["name"] for c in scenario["checks"] if not c["ok"]]})

    # 4) SQLite 替换/共存/回读。
    snapshot_info = snapshot_checks(config, out, board, bundle)

    report = {
        "schema": "loanpack.acceptance_report/v1",
        "ok": board.ok and scenarios["all_ok"],
        "config_digest": config.digest(),
        "version_id": config.version_id,
        "checks_passed": board.passed,
        "checks_failed": board.failed,
        "determinism": determinism_info,
        "scenarios_summary": {
            "passed": scenarios["passed"], "failed": scenarios["failed"],
            "all_ok": scenarios["all_ok"],
        },
        "snapshot": snapshot_info,
        "main_run_summary": bundle.packing.summary(config),
        "checks": board.as_list(),
    }
    write_json(out / "acceptance_report.json", report)
    return report
