"""把运行结果渲染为可阅读的夜间预取报告（同时落盘 report.txt）。"""

from __future__ import annotations
from typing import Any, Dict, List


def _short(digest: str | None, length: int = 16) -> str:
    return (digest or "-")[:length]


def _line(char: str = "=", width: int = 78) -> str:
    return char * width


def render_report(bundle, engine, result, credential, cred_check, acceptance, restore_check) -> str:
    cfg = bundle.config
    version = credential["param_version"]
    records = result["records"]
    truth = engine.truth or {}
    out: List[str] = []
    push = out.append

    push(_line())
    push("林区点云资料库 · 冠层扫描模型参数分片夜间预取报告")
    push(_line())
    push(f"参数版本: {version}")
    push(f"固定种子: {cfg.get('seed')}    逻辑时间单位: {cfg.get('logical_time_unit', 'tick')}")
    push(f"样本目录: {bundle.sample_dir}")
    push(f"清单分片数: {credential['manifest_shard_count']}（可调度 {len(result['order'])} / 不可调度 "
         f"{credential['manifest_shard_count'] - len(result['order'])}）")
    push("")

    # 1. 映射表与优先级依据
    push(_line("-"))
    push("一、分片映射表与预取优先级依据（要求 1）")
    push(_line("-"))
    header = f"{'分片':<12}{'主卷':<14}{'备用卷':<14}{'字节':>8}  {'前驱':<18}{'状态'}"
    push(header)
    for entry in result["mapping"]:
        deps = ",".join(entry["dependencies"]) or "-"
        backup = entry["backup_volume_id"] or "-"
        status = "可调度" if entry["schedulable"] else "不可调度"
        push(
            f"{entry['shard_id']:<12}{entry['volume_id']:<14}{backup:<14}{entry['size_bytes']:>8}  "
            f"{deps:<18}{status}"
        )
    push("")
    for entry in result["mapping"]:
        push(f"· {entry['shard_id']} [{entry['volume_id']}]")
        push(f"  声明摘要: {entry['declared_digest']}")
        push(f"  优先级依据: {entry['priority_rationale']}")
        if not entry["schedulable"]:
            for reason in entry["unschedulable_reasons"]:
                push(f"  不可调度原因: {reason}")
    push("")

    # 2. 唯一预取次序与逻辑时刻
    push(_line("-"))
    push("二、唯一预取次序与开始/完成逻辑时刻（要求 2）")
    push(_line("-"))
    push(f"{'序':>2} {'分片':<12}{'卷':<14}{'延迟':>6}{'传输':>6}{'校验':>5}{'开始':>8}{'完成':>8}")
    for step in result["plan"]:
        tb = step["time_breakdown"]
        push(
            f"{step['order_index'] + 1:>2} {step['shard_id']:<12}{step['volume_id']:<14}"
            f"{tb['access_latency_ticks']:>6}{tb['transfer_ticks']:>6}{tb['verify_ticks']:>5}"
            f"{step['planned_start_tick']:>8}{step['planned_complete_tick']:>8}"
        )
    push(f"唯一次序: {' -> '.join(result['order'])}")
    push(f"依赖复核: {'全部前驱均排在前面，通过' if not result['dep_violations'] else result['dep_violations']}")
    push("")

    # 3. 逐分片校验与重试
    push(_line("-"))
    push("三、逐分片字节重算校验与重试队列（要求 3）")
    push(_line("-"))
    for sid in result["order"]:
        rec = records[sid]
        if rec["status"] in ("unschedulable",):
            continue
        conclusions = []
        for attempt in rec["attempts"]:
            if attempt.get("kind") == "transfer_interrupted":
                conclusions.append(f"第{attempt['attempt_no']}次[中断@{attempt.get('interrupt_at_tick')}t]")
            else:
                mark = "PASS" if attempt.get("digest_match") else ("MISS" if attempt.get("status") == "missing" else "FAIL")
                conclusions.append(
                    f"第{attempt['attempt_no']}次@{attempt['volume_id']} {mark} "
                    f"({attempt.get('clock_start_tick')}~{attempt.get('clock_end_tick')}t)"
                )
        final = {
            "ready": "校验通过并就绪",
            "failed": "校验/拉取最终失败",
            "blocked": "下游阻断",
            "interrupted": "传输中断（待续传）",
            "pending": "待处理",
        }.get(rec["status"], rec["status"])
        push(f"· {sid}: 最终状态={final}；" + "；".join(conclusions))
        if rec.get("retry_plan"):
            for item in rec["retry_plan"]:
                push(
                    f"    重试计划 序号#{item['retry_seq']} 依赖卷={item['depends_on_volume']} "
                    f"预计开始={item['estimated_start_tick']}t 预计完成={item['estimated_complete_tick']}t "
                    f"状态={item['status']}"
                )
            for executed in rec.get("retry_executed", []):
                push(
                    f"    重试执行 #{executed['retry_seq']} 实际 "
                    f"{executed['actual_start_tick']}~{executed['actual_end_tick']}t 结果={executed['result']}"
                )
        if rec["status"] == "failed":
            push(f"    失败原因: [{rec.get('failure_code')}] {rec.get('failure_reason')}")
    push("")

    # 4. 中断与续传
    push(_line("-"))
    push("四、传输中断注入与断点续传清单（要求 4）")
    push(_line("-"))
    interrupt = result.get("interrupt")
    resume = result.get("resume")
    if interrupt:
        push(
            f"中断事件序号 seq={interrupt['event_seq']}，发生于次序位置 {interrupt['order_index']} "
            f"分片 {interrupt['shard_id']} 传输途中（中断时刻 {interrupt['interrupt_at_tick']}t，"
            f"已传前缀 {interrupt['partial_bytes']}B）"
        )
    if resume:
        cp = resume["checkpoint"] or {}
        push(
            f"续传点: 最近完整预取且校验通过分片 = {cp.get('after_shard_id')}，"
            f"完成逻辑时刻 = {cp.get('checkpoint_time_tick')}t"
        )
        push(f"续传起点真值边界: {truth.get('interrupt', {}).get('resume_after_shard_id')} "
             f"（事件序号 {truth.get('interrupt', {}).get('event_seq')}）")
        push(f"断点续传清单（共 {len(resume['resume_list'])} 个，均为续传点之后未完成分片）:")
        for item in resume["resume_list"]:
            push(
                f"  #{item['resume_sequence']} 次序{item['order_index'] + 1:>2} {item['shard_id']} "
                f"主卷={item['primary_volume_id']} 决策时状态={item['state_at_decision']} "
                f"预计开始={item['estimated_start_tick']}t 执行结果={item.get('execution_result', '—')}"
            )
        ready_in_list = [sid for sid in resume["resume_shard_ids"] if records[sid]["status"] == "ready"
                         and records[sid].get("ready_phase") == "first_pass"]
        push(f"清单中属于首趟已就绪分片的数量: {len(ready_in_list)}（必须为 0）")
    push("")

    # 5. 回退与最终失败
    push(_line("-"))
    push("五、跨卷回退记录与最终失败上报（要求 5）")
    push(_line("-"))
    if result["fallbacks"]:
        for fb in result["fallbacks"]:
            push(
                f"· 回退 {fb['shard_id']}: 原卷 {fb['original_volume']} -> 备用卷 {fb['backup_volume']}；"
                f"触发={fb['reason_code']}（主卷尝试 {fb['primary_attempts']} 次，切换时刻 {fb['switched_at_tick']}t）"
            )
            push(
                f"  切换后校验: {fb['post_switch_verification']} "
                f"（备用卷实算 {_short(fb.get('backup_actual_digest'), 24)}，"
                f"声明 {_short(fb.get('backup_declared_digest'), 24)}，"
                f"摘要匹配={fb['backup_digest_match']}）"
            )
    else:
        push("· 本次运行无跨卷回退。")
    if result["final_failures"]:
        for failure in result["final_failures"]:
            push(
                f"· 最终失败上报: {failure['shard_id']} [{failure['failure_code']}] "
                f"于 {failure['failed_at_tick']}t；{failure['reason']}"
            )
    else:
        push("· 无最终失败分片。")
    if result["downstream_affected"]:
        push("受影响下游分片:")
        for item in result["downstream_affected"]:
            push(f"  - 根失败 {item['root_failed_shard']} -> 下游 {item['affected_shard']}（状态={item['status']}）：{item['reason']}")
    push("")

    # 6. 完整性凭证
    push(_line("-"))
    push("六、模型参数加载完整性凭证（要求 6）")
    push(_line("-"))
    push(f"凭证类型: {credential['credential_type']}")
    push(f"参数版本: {credential['param_version']}")
    push(f"就绪分片数: {credential['ready_count']} / 清单 {credential['manifest_shard_count']}")
    push(f"就绪集合: {', '.join(credential['ready_shard_ids'])}")
    push("未就绪分片:")
    for item in credential["not_ready"]:
        push(f"  - {item['shard_id']} [{item['status']}] {item['reason']}")
    push(f"摘要汇总值 digest_summary: {credential['digest_summary']}")
    push(f"汇总规则: {credential['summary_rule']}")
    push(
        f"凭证独立重算: {'通过' if cred_check.get('ok') else '不通过'}；"
        f"摘要重算匹配={cred_check.get('summary_match')}，"
        f"就绪集合一致={cred_check.get('ready_set_map_consistent')}，"
        f"未就绪集合一致={cred_check.get('not_ready_set_consistent')}"
    )
    push(f"重算汇总值: {cred_check.get('recomputed_digest_summary')}")
    push("")

    # 7. 真值比对
    push(_line("-"))
    push("七、固定种子真值比对（要求 7，仅供比对）")
    push(_line("-"))
    push(f"种子: {cfg.get('seed')}    真值就绪集合: {', '.join(truth.get('ready_shard_ids', []))}")
    push(f"真值续传起点: {truth.get('interrupt', {}).get('resume_after_shard_id')} "
         f"之后（次序位置 {truth.get('interrupt', {}).get('resume_from_order_index')}，"
         f"中断事件 seq={truth.get('interrupt', {}).get('event_seq')}）")
    push(f"真值摘要汇总: {truth.get('expected_digest_summary')}")
    push(f"注入角色: {truth.get('injection_roles')}")
    push("")

    # 8. 账目与验收
    push(_line("-"))
    push("八、持久化账目与验收结论（要求 8）")
    push(_line("-"))
    push(f"账目文件: {bundle.ledger_path}")
    push(f"账目回读逐项恢复: {'一致' if restore_check.get('ok') else '不一致'} "
         f"（分片记录 {restore_check.get('shard_record_count')} 条，事件日志 {restore_check.get('event_log_count')} 条）")
    passed = acceptance["passed_count"]
    total = acceptance["check_count"]
    push(f"验收核对: {passed}/{total} 项通过")
    for check in acceptance["checks"]:
        mark = "PASS" if check["ok"] else "FAIL"
        push(f"  [{mark}] {check['id']}: {check['name']}")
    push("")
    push(_line())
    push(f"总体结论: {'ACCEPTANCE PASS — 预取、续传、回退、凭证与账目全部核对正确' if acceptance['overall_pass'] else 'ACCEPTANCE FAIL — 存在未通过核对项'}")
    push(_line())
    return "\n".join(out) + "\n"
