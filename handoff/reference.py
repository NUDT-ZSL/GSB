"""独立参考实现与核对器。

仅读取生成器写出的三个输入文件，按同一业务规则独立重算每个动作的
期望裁决、修复后样本位置与发布事件总量，再与内核产出的实际账目逐项
核对；本模块不 import 内核的执行/恢复模块，只复用纯装载与生成常量。
"""

from __future__ import annotations

import json

from .generator import (
    SLOT_EVENT_CRASH,
    SLOT_INVALID,
    SLOT_STAGE_CRASH,
    SLOT_STAGE_ERROR,
    SLOT_STATE_CRASH,
)
from .loader import build_actions, load_injections, load_ledger
from .models import (
    FAILURE_SEQ_DUP,
    FAILURE_SEQ_GAP,
    PARTIAL_EVENT_ONLY,
    PARTIAL_STAGING_RESIDUAL,
    PARTIAL_STATE_ONLY,
    STAGE_EVENT_PUBLISH,
    STAGE_STAGE,
    STAGE_STATE_COMMIT,
    VERDICT_COMMITTED,
    VERDICT_INVALID,
    VERDICT_ROLLED_BACK,
)


def _load(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def expected_simulation(input_dir: str) -> dict:
    """独立模拟：期望裁决、样本/容器位置、事件数量、部分提交与修复。"""
    actions_path = f"{input_dir}/actions.json"
    ledger_path = f"{input_dir}/ledger.json"
    injections_path = f"{input_dir}/injections.json"

    container_state, sample_loc = load_ledger(ledger_path)
    injections = load_injections(injections_path)
    actions = build_actions(actions_path, set(container_state))

    expected_verdicts: dict[str, str] = {}
    expected_reasons: dict[str, str] = {}
    expected_partials: dict[str, str] = {}
    expected_repair: dict[str, str] = {}
    state_rows = 0
    published_events = 0
    voided_events = 0

    for index, action in enumerate(actions):
        aid = action.action_id
        stage_inj = injections.get((aid, STAGE_STAGE))
        state_inj = injections.get((aid, STAGE_STATE_COMMIT))
        event_inj = injections.get((aid, STAGE_EVENT_PUBLISH))

        # 规则 1：引用未知容器 -> 整动作无效
        if not action.valid:
            expected_verdicts[aid] = VERDICT_INVALID
            expected_reasons[aid] = action.invalid_reason
            continue

        surviving = action.surviving()

        # 暂存阶段硬中断：留下暂存残留，恢复清理后该动作正常提交
        if stage_inj and stage_inj.failure_type == "CRASH":
            expected_partials[aid] = PARTIAL_STAGING_RESIDUAL
            expected_repair[aid] = "CLEAR_STAGING"

        # 暂存校验：样本条码当前归属必须等于声明来源容器
        stale = any(
            decl.barcode is not None
            and sample_loc.get(decl.barcode) != decl.from_container
            for decl in surviving)
        if stale:
            expected_verdicts[aid] = VERDICT_ROLLED_BACK
            expected_reasons[aid] = "目标容器当前归属校验失败"
            continue

        # 状态先行：STATE_ONLY 部分提交 -> 恢复补发事件，动作最终提交
        if state_inj and state_inj.failure_type == "CRASH":
            expected_partials[aid] = PARTIAL_STATE_ONLY
            expected_repair[aid] = "REPUBLISH_EVENT"
            expected_verdicts[aid] = VERDICT_COMMITTED
            expected_reasons[aid] = "补发缺失交接事件后状态与事件一致"
            state_rows += len(surviving)
            published_events += len(surviving)
            for decl in surviving:
                container_state[decl.container_id] = decl.target_state
                if decl.barcode:
                    sample_loc[decl.barcode] = decl.container_id
            continue

        # 事件先行：EVENT_ONLY 部分提交 -> 恢复回退，悬空事件作废
        if event_inj and event_inj.failure_type == "CRASH":
            expected_partials[aid] = PARTIAL_EVENT_ONLY
            expected_repair[aid] = "ROLLBACK_STATE"
            expected_verdicts[aid] = VERDICT_ROLLED_BACK
            expected_reasons[aid] = "状态未提交，回退悬空交接事件"
            voided_events += len(surviving)
            continue

        # 正常原子提交（含序号跳号/重号注入，动作本身仍整体提交）
        expected_verdicts[aid] = VERDICT_COMMITTED
        expected_reasons[aid] = "原子生效"
        state_rows += len(surviving)
        published_events += len(surviving)
        for decl in surviving:
            container_state[decl.container_id] = decl.target_state
            if decl.barcode:
                sample_loc[decl.barcode] = decl.container_id

    return {
        "verdicts": expected_verdicts,
        "reasons": expected_reasons,
        "partials": expected_partials,
        "repairs": expected_repair,
        "sample_loc": sample_loc,
        "container_state": container_state,
        "state_rows": state_rows,
        "published_events": published_events,
        "voided_events": voided_events,
        "sequence_fault_actions": [
            aid for (aid, stage), inj in injections.items()
            if stage == STAGE_EVENT_PUBLISH
            and inj.failure_type in (FAILURE_SEQ_GAP, FAILURE_SEQ_DUP)],
        "injected_crash_slots": {
            STAGE_STAGE: f"A{SLOT_STAGE_CRASH + 1:02d}",
            STAGE_STATE_COMMIT: f"A{SLOT_STATE_CRASH + 1:02d}",
            STAGE_EVENT_PUBLISH: f"A{SLOT_EVENT_CRASH + 1:02d}",
        },
        "error_slot": f"A{SLOT_STAGE_ERROR + 1:02d}",
        "invalid_slot": f"A{SLOT_INVALID + 1:02d}",
    }


def verify(input_dir: str, report_dir: str) -> dict:
    expected = expected_simulation(input_dir)
    action_ledger = _load(f"{report_dir}/action_ledger.json")
    partial_doc = _load(f"{report_dir}/partial_commits.json")
    audit_doc = _load(f"{report_dir}/sequence_audit.json")
    master = _load(f"{report_dir}/master_ledger.json")

    failures: list[str] = []
    actual_verdicts: dict[str, str] = {}
    for row in action_ledger["actions"]:
        aid = row["action_id"]
        actual_verdicts[aid] = row["verdict"]
        if row["verdict"] != expected["verdicts"].get(aid):
            failures.append(
                f"{aid} 裁决不一致: 实际={row['verdict']} "
                f"期望={expected['verdicts'].get(aid)}")

    # 两类部分提交检出 + 暂存残留，且修复动作逐项正确
    found = {item["action_id"]: item for item in partial_doc["findings"]}
    for aid, kind in expected["partials"].items():
        item = found.get(aid)
        if item is None or item["kind"] != kind:
            failures.append(f"{aid} 部分提交检出错误: 期望 {kind}")
            continue
        if item["repair_action"] != expected["repairs"][aid]:
            failures.append(
                f"{aid} 修复动作错误: 实际={item['repair_action']} "
                f"期望={expected['repairs'][aid]}")
    kinds = {item["kind"] for item in partial_doc["findings"]}
    if not {"STATE_ONLY", "EVENT_ONLY"}.issubset(kinds):
        failures.append("未同时检出两类部分提交 STATE_ONLY/EVENT_ONLY")

    # 发布序号：修复前检出跳号/重号，修复后无 OPEN，序号与提交一一对应
    audit_kinds = {item["kind"] for item in audit_doc["findings"]}
    if not {"GAP", "DUP"} & audit_kinds:
        failures.append("序号审计未检出跳号/重号")
    open_items = [item for item in audit_doc["findings"]
                  if item["status"] == "OPEN"]
    if open_items:
        failures.append(f"修复后仍存在 {len(open_items)} 条 OPEN 序号审计项")
    if master["state_commit_total"] != master["published_event_total"]:
        failures.append("状态提交记录与已发布事件数量不一一对应")

    # 恢复后样本位置与来源动作
    actual_positions = {
        row["barcode"]: row["current_container"]
        for row in master["sample_positions"]}
    for barcode, cid in expected["sample_loc"].items():
        if actual_positions.get(barcode) != cid:
            failures.append(
                f"样本 {barcode} 位置不一致: 实际="
                f"{actual_positions.get(barcode)} 期望={cid}")
    for row in master["sample_positions"]:
        if row["current_container"] != row["initial_container"] \
                and not row["source_action"]:
            failures.append(
                f"样本 {row['barcode']} 已迁移但缺少来源动作编号")

    # 容器状态
    actual_container_state = {
        row["container_id"]: row["state"]
        for row in master["containers"]}
    for cid, state in expected["container_state"].items():
        if actual_container_state.get(cid) != state:
            failures.append(
                f"容器 {cid} 状态不一致: 实际="
                f"{actual_container_state.get(cid)} 期望={state}")

    # 总账与逐动作账目加总一致
    if master["state_commit_total"] != expected["state_rows"]:
        failures.append(
            f"状态提交总数不一致: 实际={master['state_commit_total']} "
            f"期望={expected['state_rows']}")
    if master["published_event_total"] != expected["published_events"]:
        failures.append(
            f"已发布事件总数不一致: 实际={master['published_event_total']} "
            f"期望={expected['published_events']}")
    if not master["consistent"]:
        failures.append("总账一致性检查未全部通过")
    if master["partial_commit_open"]:
        failures.append("修复后仍存在未闭环的部分提交")
    if sum(master["verdict_summary"].values()) != len(action_ledger["actions"]):
        failures.append("总账裁决数量与逐动作账目加总不一致")

    return {
        "passed": not failures,
        "failures": failures,
        "checked_actions": len(actual_verdicts),
        "expected_verdicts": expected["verdicts"],
        "actual_verdicts": actual_verdicts,
        "partial_kinds_detected": sorted(kinds),
        "sequence_audit_kinds": sorted(audit_kinds),
        "sequence_fault_actions": expected["sequence_fault_actions"],
    }

