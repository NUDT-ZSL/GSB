"""内嵌真值核对与验收套件。"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from .generator import generate_dataset
from .pipeline import RunBundle, build_run
from .model import SIGNAL_COMMIT


@dataclass
class CheckResult:
    name: str
    ok: bool
    detail: str = ""

    def line(self) -> str:
        mark = "PASS" if self.ok else "FAIL"
        return f"[{mark}] {self.name}" + (f" — {self.detail}" if self.detail and not self.ok else "")


def _trajectory_tuples(state: Any) -> list[tuple[str, str, int]]:
    return [
        (step.signal_kind, step.event_id, step.logical_time)
        for step in state.trajectory
        if step.signal_kind != "WORKFLOW_INIT"
    ]


def check_bundle(bundle: RunBundle) -> list[CheckResult]:
    checks: list[CheckResult] = []
    truth = bundle.truth
    if not truth:
        checks.append(CheckResult("内嵌真值存在", False, "当前输入未携带 ground_truth，无法逐批次核对"))
        return checks

    full = bundle.repush.full
    ds = bundle.ds

    expected_rej = {
        (item["event_id"], item["reason_code"])
        for item in truth.get("expected_rejections", [])
    }
    actual_rej = {
        (rej.event_id, rej.reason_code)
        for rej in ds.rejections
        if rej.event_id is not None
    }
    if actual_rej == expected_rej:
        checks.append(CheckResult("非法事件拒收逐条核对", True, f"{len(actual_rej)} 条拒收与真值完全一致"))
    else:
        missing = sorted(expected_rej - actual_rej)
        extra = sorted(actual_rej - expected_rej)
        checks.append(
            CheckResult(
                "非法事件拒收逐条核对",
                False,
                f"缺失={missing}; 多出={extra}",
            )
        )

    sample_index: dict[str, dict[str, Any]] = {}
    for expected in truth.get("batches", []):
        uid = expected["batch_uid"]
        state = full.states.get(uid)
        name = f"批次真值核对 {uid}（{expected.get('sample_class')}）"
        if state is None:
            checks.append(CheckResult(name, False, "内核未建立该批次实例"))
            continue
        failures: list[str] = []

        if state.handover.satisfied != expected["handover_confirmed"]:
            failures.append(
                f"交接条件 {state.handover.satisfied}!={expected['handover_confirmed']}"
            )
        if state.commit.satisfied != expected["upload_committed"]:
            failures.append(
                f"提交条件 {state.commit.satisfied}!={expected['upload_committed']}"
            )
        if state.handover.event_id != expected["sign_event_id"]:
            failures.append(
                f"签署证据 {state.handover.event_id}!={expected['sign_event_id']}"
            )
        if state.commit.event_id != expected["receipt_event_id"]:
            failures.append(
                f"回执证据 {state.commit.event_id}!={expected['receipt_event_id']}"
            )
        if state.handover.logical_time != expected["handover_logical_time"]:
            failures.append(
                f"签署时刻 {state.handover.logical_time}!={expected['handover_logical_time']}"
            )
        if state.commit.logical_time != expected["commit_logical_time"]:
            failures.append(
                f"回执时刻 {state.commit.logical_time}!={expected['commit_logical_time']}"
            )
        if state.ready_logical_time != expected["ready_logical_time"]:
            failures.append(
                f"可复核时刻 {state.ready_logical_time}!={expected['ready_logical_time']}"
            )
        if state.first_suspend_logical_time != expected["first_suspend_logical_time"]:
            failures.append("首次挂起时刻不一致")
        if list(state.current_waiting) != list(expected["current_waiting"]):
            failures.append(
                f"当前缺失信号 {state.current_waiting}!={expected['current_waiting']}"
            )
        if state.timeout != expected["timeout"]:
            failures.append(f"超时标记 {state.timeout}!={expected['timeout']}")
        if state.timeout_due_time != expected["timeout_due_time"]:
            failures.append(
                f"超时应判时刻 {state.timeout_due_time}!={expected['timeout_due_time']}"
            )
        if state.timeout_observed_time != expected["timeout_observed_time"]:
            failures.append(
                f"超时观测时刻 {state.timeout_observed_time}!={expected['timeout_observed_time']}"
            )
        if list(state.timeout_missing) != list(expected["timeout_missing"]):
            failures.append(
                f"超时缺失类别 {state.timeout_missing}!={expected['timeout_missing']}"
            )
        if state.tie_adjudicated != expected["tie_adjudicated"]:
            failures.append(
                f"同刻裁决标记 {state.tie_adjudicated}!={expected['tie_adjudicated']}"
            )
        if state.phase != expected["final_phase"]:
            failures.append(f"阶段 {state.phase}!={expected['final_phase']}")
        if state.review_status != expected["final_review_status"]:
            failures.append(
                f"复核状态 {state.review_status}!={expected['final_review_status']}"
            )
        actual_steps = _trajectory_tuples(state)
        expected_steps = [
            (step["signal_kind"], step["event_id"], step["logical_time"])
            for step in expected["expected_steps"]
        ]
        if actual_steps != expected_steps:
            failures.append(
                f"轨迹序列不一致\n      实际={actual_steps}\n      真值={expected_steps}"
            )

        checks.append(CheckResult(name, not failures, "; ".join(failures)))
        sample_index[expected.get("sample_class", "")] = {"expected": expected, "state": state}

    repush_truth = truth.get("repush", {})
    expected_union = set(repush_truth.get("expected_affected_union", []))
    actual_union = set(bundle.repush.closure.affected_uids)
    checks.append(
        CheckResult(
            "补传依赖闭包受影响集合",
            actual_union == expected_union,
            f"实际={sorted(actual_union)} 真值={sorted(expected_union)}",
        )
    )
    expected_unaffected = set(repush_truth.get("expected_unaffected_uids", []))
    actual_unaffected = set(bundle.repush.unaffected_uids)
    checks.append(
        CheckResult(
            "补传未受影响集合",
            actual_unaffected == expected_unaffected,
            f"实际={sorted(actual_unaffected)} 真值={sorted(expected_unaffected)}",
        )
    )
    for wave_expected in repush_truth.get("supplement_closures", []):
        sid = wave_expected["supplement_id"]
        actual_wave = next(
            (w for w in bundle.repush.waves if w["supplement_id"] == sid), None
        )
        if actual_wave is None:
            checks.append(CheckResult(f"补传波次 {sid}", False, "内核未识别该补传记录"))
            continue
        root = actual_wave["root_batch_uid"]
        single = compute_single_closure(bundle, root, actual_wave["updated_resources"])
        expected_members = set(wave_expected["expected_closure_uids"])
        actual_members = set(single.affected_uids)
        checks.append(
            CheckResult(
                f"闭包 {sid} -> {root}",
                actual_members == expected_members,
                f"实际={sorted(actual_members)} 真值={sorted(expected_members)}",
            )
        )

    checks.append(
        CheckResult(
            "局部重推 vs 全量重推逐状态差异集为空",
            not bundle.repush.local_full_diffs,
            json.dumps(bundle.repush.local_full_diffs[:5], ensure_ascii=False),
        )
    )
    checks.append(
        CheckResult(
            "未受影响批次局部重推前后快照完全相同",
            not bundle.repush.unaffected_pre_post_diffs,
            json.dumps(bundle.repush.unaffected_pre_post_diffs[:5], ensure_ascii=False),
        )
    )
    checks.append(
        CheckResult(
            "未受影响批次基线 vs 全量重推一致",
            not bundle.repush.unaffected_full_diffs,
            json.dumps(bundle.repush.unaffected_full_diffs[:5], ensure_ascii=False),
        )
    )
    checks.append(
        CheckResult(
            "补传一致性总结论",
            bundle.repush.consistent and repush_truth.get("expected_consistent", True),
            "局部/全量一致" if bundle.repush.consistent else "存在差异",
        )
    )

    checks.extend(_canonical_sample_assertions(sample_index))
    return checks


def compute_single_closure(bundle: RunBundle, root: str, resources: list[str]):
    from .graph import compute_closure

    return compute_closure(bundle.ds, [root], resources)


def _canonical_sample_assertions(sample_index: dict[str, dict[str, Any]]) -> list[CheckResult]:
    checks: list[CheckResult] = []

    handover_first = sample_index.get("HANDOVER_FIRST")
    if handover_first:
        state = handover_first["state"]
        steps = [s for s in state.trajectory if s.signal_kind in {"SIGN", "RECEIPT"}]
        ok = (
            state.is_ready()
            and state.handover.logical_time < state.commit.logical_time
            and [s.signal_kind for s in steps] == ["SIGN", "RECEIPT"]
            and steps[0].arrival_seq is not None
            and steps[1].arrival_seq is not None
            and steps[0].arrival_seq < steps[1].arrival_seq
        )
        checks.append(CheckResult("样本①交接先到：两次推进按序且到达序号一致", ok))

    missing = sample_index.get("RECEIPT_MISSING_WITHIN_CAP")
    if missing:
        state = missing["state"]
        ok = (
            state.handover.satisfied
            and not state.commit.satisfied
            and state.commit.event_id is None
            and state.current_waiting == [SIGNAL_COMMIT]
            and not state.timeout
            and not state.is_ready()
        )
        checks.append(CheckResult("样本②回执缺失：独立求值且持续等待提交信号", ok))

    same_time = sample_index.get("SAME_TIME_TIE")
    if same_time:
        state = same_time["state"]
        tie_steps = [s for s in state.trajectory if s.tie_group]
        sign_step = next((s for s in tie_steps if s.signal_kind == "SIGN"), None)
        receipt_step = next((s for s in tie_steps if s.signal_kind == "RECEIPT"), None)
        ok = (
            state.is_ready()
            and state.tie_adjudicated
            and state.handover.logical_time == state.commit.logical_time
            and sign_step is not None and receipt_step is not None
            and "交接签署优先" in (sign_step.tie_adjudication or "")
            and sign_step.step_no < receipt_step.step_no
        )
        checks.append(CheckResult("样本③同刻到达：交接签署优先并标注同刻裁决", ok))

    timeout_sup = sample_index.get("TIMEOUT_THEN_SUPPLEMENT")
    if timeout_sup:
        state = timeout_sup["state"]
        kinds = [s.signal_kind for s in state.trajectory]
        ok = (
            state.timeout
            and state.timeout_observed_time == timeout_sup["expected"]["timeout_observed_time"]
            and state.is_ready()
            and state.ready_logical_time == state.commit.logical_time
            and state.timeout_observed_time < state.ready_logical_time
            and "SUPPLEMENT" in kinds
            and kinds.index("TIMEOUT") < kinds.index("SUPPLEMENT")
        )
        checks.append(CheckResult("样本④超时后补传补齐：超时轨迹与最终就绪均可核对", ok))

    reversed_sample = sample_index.get("REVERSED_ARRIVAL_NORMAL")
    if reversed_sample:
        state = reversed_sample["state"]
        sign_step = next(s for s in state.trajectory if s.signal_kind == "SIGN")
        receipt_step = next(s for s in state.trajectory if s.signal_kind == "RECEIPT")
        ok = (
            state.is_ready()
            and state.handover.logical_time < state.commit.logical_time
            and sign_step.arrival_seq is not None
            and receipt_step.arrival_seq is not None
            and receipt_step.arrival_seq < sign_step.arrival_seq
        )
        checks.append(CheckResult("附加样本：逻辑顺序与实际到达顺序相反时仍按逻辑时刻重建", ok))
    return checks


def deterministic_reproducible(seed: int, batch_count: int, timeout_limit: int) -> CheckResult:
    first = generate_dataset(seed, batch_count, timeout_limit)
    second = generate_dataset(seed, batch_count, timeout_limit)
    first_json = json.dumps(first.raw, sort_keys=True, ensure_ascii=False, default=str)
    second_json = json.dumps(second.raw, sort_keys=True, ensure_ascii=False, default=str)
    truth_json = json.dumps(first.truth, sort_keys=True, ensure_ascii=False, default=str)
    truth_json_2 = json.dumps(second.truth, sort_keys=True, ensure_ascii=False, default=str)
    ok = first_json == second_json and truth_json == truth_json_2
    return CheckResult(
        f"确定性复现 seed={seed} batches={batch_count} timeout={timeout_limit}",
        ok,
        "同一配置两次生成的原始序列与真值完全一致" if ok else "生成结果不一致",
    )


def run_acceptance() -> tuple[bool, str]:
    configs = [
        (20261206, 4, 80),
        (20261206, 12, 80),
        (7, 12, 120),
        (101, 6, 60),
    ]
    lines: list[str] = []
    all_ok = True
    total_checks = 0
    for seed, batches, limit in configs:
        lines.append("")
        lines.append(f"========== 验收配置 seed={seed} batches={batches} timeout={limit} ==========")
        bundle = build_run(seed, batches, limit)
        checks = check_bundle(bundle)
        checks.append(deterministic_reproducible(seed, batches, limit))
        for check in checks:
            total_checks += 1
            all_ok = all_ok and check.ok
            lines.append(check.line())
            if not check.ok and check.detail:
                for detail_line in check.detail.splitlines():
                    lines.append(f"        {detail_line}")
    lines.append("")
    lines.append(f"验收检查合计 {total_checks} 项：{'全部通过' if all_ok else '存在失败'}")
    return all_ok, "\n".join(lines)
