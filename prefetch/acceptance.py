"""验收核对：依赖次序、续传边界、真值集合、回退、凭证重算与种子可复现。"""

from __future__ import annotations

import filecmp
import tempfile
from pathlib import Path
from typing import Any, Dict, List

from .config import REPO_ROOT, dump_json, load_json
from .generate_samples import generate_all
from .scheduler import attempt_ticks


def _check(checks: List[Dict[str, Any]], check_id: str, name: str, ok: bool, detail: Any = "") -> None:
    checks.append({"id": check_id, "name": name, "ok": bool(ok), "detail": detail})


def _independent_tiebreak_check(engine) -> List[str]:
    """独立模拟 Kahn 选择：每一步选出的分片必须是当前可用集合中键最小者。"""
    entries = engine.entries
    schedulable = {sid: e for sid, e in entries.items() if e.schedulable}
    done = set()
    problems: List[str] = []
    for chosen in engine.order:
        available = [
            sid
            for sid, entry in schedulable.items()
            if sid not in done and all(dep in done for dep in entry.shard.dependencies if dep in schedulable)
        ]
        if chosen not in available:
            problems.append(f"{chosen} 在该步不可用")
            done.add(chosen)
            continue
        expected_min = min(available, key=lambda sid: schedulable[sid].priority_key)
        if expected_min != chosen:
            problems.append(f"该步应选 {expected_min}（键最小），实际选 {chosen}")
        done.add(chosen)
    return problems


def check_seed_reproducibility(bundle) -> Dict[str, Any]:
    """用同一 seed 配置在临时目录重新生成全套样本，与仓库内样本逐文件比对。"""
    with tempfile.TemporaryDirectory(prefix="prefetch-seed-") as tmp:
        generated = generate_all(bundle.config, repo_root=Path(tmp))
        gen_dir = Path(generated["sample_dir"])
        cur_dir = bundle.sample_dir
        compared = []
        all_same = True
        for current_file in sorted(p for p in cur_dir.rglob("*") if p.is_file()):
            rel = current_file.relative_to(cur_dir)
            gen_file = gen_dir / rel
            if not gen_file.exists():
                all_same = False
                compared.append({"file": str(rel), "same": False, "problem": "重生成缺失"})
                continue
            same = filecmp.cmp(current_file, gen_file, shallow=False)
            all_same = all_same and same
            compared.append({"file": str(rel), "same": same})
        extra = [
            str(p.relative_to(gen_dir))
            for p in gen_dir.rglob("*")
            if p.is_file() and not (cur_dir / p.relative_to(gen_dir)).exists()
        ]
        if extra:
            all_same = False
        return {"ok": all_same and not extra, "compared_files": len(compared), "files": compared, "extra": extra}


def evaluate_acceptance(bundle, engine, result, credential, cred_check) -> Dict[str, Any]:
    truth = engine.truth or {}
    checks: List[Dict[str, Any]] = []
    records = result["records"]

    _check(
        checks,
        "order_dependency",
        "预取顺序满足全部前驱先行",
        not result["dep_violations"],
        result["dep_violations"] or f"次序共 {len(result['order'])} 个可调度分片",
    )
    tie_problems = _independent_tiebreak_check(engine)
    _check(
        checks,
        "order_tiebreak_unique",
        "可用集合内按键 (卷延迟升序, 字节降序, 标识升序) 得到唯一次序",
        not tie_problems,
        tie_problems or "每一步均为当前可用集合最小键",
    )

    plan_ok = True
    plan_detail = []
    previous_end = 0
    for step in result["plan"]:
        if step["planned_start_tick"] != previous_end:
            plan_ok = False
            plan_detail.append(f"{step['shard_id']} 开始时刻 {step['planned_start_tick']} 未衔接 {previous_end}")
        if step["planned_complete_tick"] <= step["planned_start_tick"]:
            plan_ok = False
        previous_end = step["planned_complete_tick"]
    _check(checks, "plan_time_advancement", "名义开始/完成逻辑时刻单调衔接且为正耗时", plan_ok, plan_detail or f"时钟 0 -> {previous_end} tick")

    repro = check_seed_reproducibility(bundle)
    _check(
        checks,
        "seed_reproducibility",
        "固定种子重跑生成完全相同的依赖、中断位置与事件序号（逐文件比对）",
        repro["ok"],
        f"比对 {repro['compared_files']} 个样本文件" + ("" if repro["ok"] else "，存在差异"),
    )

    truth_ready = set(truth.get("ready_shard_ids", []))
    cred_ready = set(credential["ready_shard_ids"])
    _check(
        checks,
        "truth_ready_set",
        "最终就绪集合与真值就绪集合一致",
        truth_ready == cred_ready and credential["ready_count"] == truth.get("ready_count"),
        {
            "truth": sorted(truth_ready),
            "credential": sorted(cred_ready),
            "missing_in_credential": sorted(truth_ready - cred_ready),
            "extra_in_credential": sorted(cred_ready - truth_ready),
        },
    )

    resume = result.get("resume") or {}
    resume_ids = resume.get("resume_shard_ids", [])
    truth_interrupt = truth.get("interrupt", {})
    checkpoint = resume.get("checkpoint") or {}
    boundary_ok = (
        resume_ids == truth.get("resume_shard_ids", [])
        and checkpoint.get("after_shard_id") == truth_interrupt.get("resume_after_shard_id")
        and resume.get("interrupt_event_seq") == truth_interrupt.get("event_seq")
        and result["interrupt"] is not None
        and result["interrupt"]["order_index"] == truth_interrupt.get("order_index")
    )
    _check(
        checks,
        "truth_resume_boundary",
        "续传起点（完整分片边界与中断事件序号）与真值一致",
        boundary_ok,
        {
            "checkpoint_after": checkpoint.get("after_shard_id"),
            "truth_after": truth_interrupt.get("resume_after_shard_id"),
            "interrupt_seq": resume.get("interrupt_event_seq"),
            "truth_interrupt_seq": truth_interrupt.get("event_seq"),
            "resume_ids": resume_ids,
        },
    )

    decision_ready = [
        item["shard_id"]
        for item in resume.get("resume_list", [])
        if item.get("state_at_decision") == "ready"
    ]
    pre_checkpoint_ready = [
        sid for sid in result["order"][: truth_interrupt.get("resume_from_order_index", 0)]
        if records.get(sid, {}).get("status") == "ready"
    ]
    overlap_with_first_pass = sorted(
        set(resume_ids)
        & set(result["order"][: truth_interrupt.get("resume_from_order_index", 0)])
    )
    _check(
        checks,
        "resume_no_ready_dup",
        "断点续传清单不含任何已就绪且未失效分片，前缀就绪分片不重复拉取",
        not decision_ready
        and not overlap_with_first_pass
        and len(pre_checkpoint_ready) == truth_interrupt.get("resume_from_order_index", 0),
        {
            "决策时刻清单中已就绪分片": decision_ready,
            "续传清单与首趟前缀重叠": overlap_with_first_pass,
            "续传点前已就绪分片数": len(pre_checkpoint_ready),
            "各条目决策状态": {item["shard_id"]: item.get("state_at_decision") for item in resume.get("resume_list", [])},
        },
    )

    _check(
        checks,
        "credential_independent_recompute",
        "按凭证独立重算本地分片摘要与汇总值，就绪集合与声明一致",
        cred_check.get("ok"),
        {
            "summary_match": cred_check.get("summary_match"),
            "ready_set_consistent": cred_check.get("ready_set_map_consistent"),
            "not_ready_consistent": cred_check.get("not_ready_set_consistent"),
            "failed_shard_checks": [c["shard_id"] for c in cred_check.get("per_shard_checks", []) if not c.get("ok")],
        },
    )

    _check(
        checks,
        "summary_matches_truth",
        "凭证摘要汇总值与固定种子真值汇总值一致",
        credential.get("digest_summary") == truth.get("expected_digest_summary"),
        {
            "credential_summary": credential.get("digest_summary"),
            "truth_summary": truth.get("expected_digest_summary"),
        },
    )

    fb_expected = set(truth.get("fallback_recovered_shard_ids", []))
    fb_actual = {item["shard_id"]: item for item in result["fallbacks"]}
    fb_ok = True
    fb_detail = []
    for sid in sorted(fb_expected):
        item = fb_actual.get(sid)
        rec = records.get(sid, {})
        good = (
            item is not None
            and item.get("backup_volume") == bundle.config.get("backup_volume_id")
            and item.get("post_switch_verification") == "verified_ok"
            and item.get("backup_digest_match") is True
            and rec.get("status") == "ready"
            and rec.get("ready_via_volume") == item.get("backup_volume")
        )
        fb_ok = fb_ok and good
        fb_detail.append({"shard_id": sid, "ok": good, "fallback": item})
    _check(checks, "fallback_records", "缺失/校验耗尽分片按声明切换备用卷且切换后校验通过", fb_ok, fb_detail)

    retry_expected = set(truth.get("retry_recovered_shard_ids", []))
    retry_ok = True
    retry_detail = []
    for sid in sorted(retry_expected):
        rec = records.get(sid, {})
        plan_entries = rec.get("retry_plan", [])
        executed_verified = [e for e in rec.get("retry_executed", []) if e.get("result") == "verified"]
        plan_fields = all(
            {"retry_seq", "depends_on_volume", "estimated_start_tick"} <= set(entry) for entry in plan_entries
        )
        good = rec.get("status") == "ready" and bool(executed_verified) and plan_fields and len(plan_entries) >= 1
        retry_ok = retry_ok and good
        retry_detail.append(
            {
                "shard_id": sid,
                "ok": good,
                "retry_plan": plan_entries,
                "retry_executed": rec.get("retry_executed", []),
                "ready_at_tick": rec.get("ready_at"),
            }
        )
    _check(checks, "retry_queue_plan", "校验失败分片进入重试队列，重试序号/依赖卷/预计开始时刻齐全且重试成功", retry_ok, retry_detail)

    hard_expected = set(truth.get("final_failed_shard_ids", []))
    failed_ids = {item["shard_id"] for item in result["final_failures"]}
    blocked_expected = set(truth.get("blocked_downstream_ids", []))
    blocked_actual = {
        item["affected_shard"]
        for item in result["downstream_affected"]
        if records.get(item["affected_shard"], {}).get("status") == "blocked"
    }
    downstream_ok = hard_expected <= failed_ids and blocked_expected <= blocked_actual
    _check(
        checks,
        "hard_failure_and_downstream",
        "无备用卷硬失败上报且受影响下游分片被正确阻断",
        downstream_ok,
        {
            "truth_hard_failed": sorted(hard_expected),
            "reported_failed": sorted(failed_ids),
            "truth_blocked_downstream": sorted(blocked_expected),
            "actual_blocked": sorted(blocked_actual),
            "downstream_records": result["downstream_affected"],
        },
    )

    unsched_expected = set(truth.get("unschedulable_shard_ids", []))
    unsched_actual = {sid for sid, rec in records.items() if rec.get("status") == "unschedulable"}
    unsched_ok = unsched_expected <= unsched_actual and not (unsched_expected & set(result["order"]))
    _check(
        checks,
        "unschedulable_marking",
        "引用不存在卷与成环分片被标记不可调度并说明原因，且不进入预取次序",
        unsched_ok,
        {
            "expected": sorted(unsched_expected),
            "actual": sorted(unsched_actual),
            "reasons": {sid: records[sid].get("unschedulable_reasons") for sid in sorted(unsched_expected)},
        },
    )

    overall = all(check["ok"] for check in checks)
    return {"overall_pass": overall, "check_count": len(checks), "passed_count": sum(1 for c in checks if c["ok"]), "checks": checks}
