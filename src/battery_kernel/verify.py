"""验收核对：独立复算账本、分支断言、重放/续训一致性与检查点业务码拒绝测试。"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

from .accounting import (
    CAUSE_BACKPRESSURE,
    CAUSE_COMM,
    CAUSE_QUEUE,
)
from .workspace import read_json, read_jsonl, write_json

REPO_ROOT = Path(__file__).resolve().parent.parent.parent


def _check(checks: list[dict], check_id: str, name: str, passed: bool,
           detail: Any = None) -> bool:
    checks.append({"id": check_id, "name": name, "passed": bool(passed),
                   "detail": detail if detail is not None else {}})
    return bool(passed)


def reconstruct_ledger(trace: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """从事件流独立重建每步（每个事件后）队列水位与已分配样本字节。

    字节生命周期：level0 ``enqueue`` 时按 order_index 首次计入；
    ``samples_released`` 时按释放事件扣减；stage_move/training_consume 只是
    所有权在队列/搬运/在训之间转移，不改变总量。
    """
    qcount: dict[str, int] = {}
    live_bytes = 0
    seen_enqueued: set[int] = set()
    states: list[dict[str, Any]] = []
    for event in trace:
        kind = event["event"]
        if kind == "enqueue":
            queue = event["queue"]
            qcount[queue] = qcount.get(queue, 0) + 1
            order_index = int(event["order_index"])
            if order_index not in seen_enqueued:
                seen_enqueued.add(order_index)
                live_bytes += int(event["nbytes"])
        elif kind == "dequeue":
            queue = event["queue"]
            qcount[queue] = qcount.get(queue, 0) - 1
        elif kind == "samples_released":
            live_bytes -= int(event["bytes"])
        states.append({
            "t_us": int(event["t_us"]),
            "event": kind,
            "pause_id": event.get("pause_id"),
            "queue_water": dict(qcount),
            "allocated_bytes": live_bytes,
        })
    return states


def _clear_predicate(reason: dict[str, Any], waters: dict[str, int],
                     bytes_total: int, resume_bytes: int) -> bool:
    if reason["kind"] == "water":
        return waters.get(reason["queue"], 0) < int(reason["low_watermark"])
    if reason["kind"] == "memory":
        return bytes_total <= resume_bytes
    return True


def verify_backpressure_ledger(workspace: Path, scenario: str,
                                output_dir: Path) -> tuple[bool, dict]:
    bundle_dir = Path(workspace) / "scenarios" / scenario
    manifest = read_json(bundle_dir / "manifest.json")
    config = read_json(bundle_dir / "config.json")
    trace = read_jsonl(output_dir / "event_trace.jsonl")
    bp_events = read_jsonl(output_dir / "backpressure_events.jsonl")
    states = reconstruct_ledger(trace)
    queue_caps = {q["name"]: int(q["capacity_samples"]) for q in manifest["queues"]}
    queue_names = list(queue_caps)
    queue_lows = {q["name"]: int(q["low_watermark_samples"]) for q in manifest["queues"]}
    budget = int(config["memory"]["budget_bytes"])
    resume_bytes = int(budget * float(config["memory"].get("resume_ratio", 0.5)))

    violations: list[dict] = []
    for state in states:
        for name, water in state["queue_water"].items():
            if water < 0 or water > queue_caps.get(name, water):
                violations.append({"type": "queue_capacity", "state": state,
                                    "capacity": queue_caps.get(name)})
        if state["allocated_bytes"] > budget:
            violations.append({"type": "memory_budget", "state": state, "budget": budget})

    trace_index_by_pause: dict[str, dict[str, int]] = {}
    for index, event in enumerate(trace):
        if event["event"] in ("backpressure_pause", "backpressure_resume"):
            pid = event["pause_id"]
            trace_index_by_pause.setdefault(pid, {})[event["event"]] = index

    pause_checks = []
    all_pause_ok = True
    for record in bp_events:
        pid = record["pause_id"]
        indices = trace_index_by_pause.get(pid, {})
        pi = indices.get("backpressure_pause")
        ri = indices.get("backpressure_resume")
        item: dict[str, Any] = {"pause_id": pid}
        if pi is None:
            item["ok"] = False
            item["problem"] = "trace 中缺少 pause 事件"
            all_pause_ok = False
            pause_checks.append(item)
            continue
        pause_state = states[pi]
        pause_waters = {name: pause_state["queue_water"].get(name, 0) for name in queue_names}
        water_match = pause_waters == record["waters_at_pause"]
        bytes_match = pause_state["allocated_bytes"] == record["allocated_bytes_at_pause"]
        item["pause_t_us"] = record["pause_t_us"]
        item["ledger_waters_at_pause"] = pause_state["queue_water"]
        item["record_waters_at_pause"] = record["waters_at_pause"]
        item["ledger_bytes_at_pause"] = pause_state["allocated_bytes"]
        item["record_bytes_at_pause"] = record["allocated_bytes_at_pause"]
        item["water_match"] = water_match
        item["bytes_match"] = bytes_match

        resume_ok = True
        if ri is not None and record.get("resume_t_us") is not None:
            resume_state = states[ri]
            resume_waters = {name: resume_state["queue_water"].get(name, 0)
                             for name in queue_names}
            rw = resume_waters == record["waters_at_resume"]
            rb = resume_state["allocated_bytes"] == record["allocated_bytes_at_resume"]
            item["resume_t_us"] = record["resume_t_us"]
            item["resume_water_match"] = rw
            item["resume_bytes_match"] = rb
            item["duration_match"] = (
                int(record["pause_duration_us"]) ==
                int(record["resume_t_us"]) - int(record["pause_t_us"])
            )
            # 独立扫描：首个满足全部解除条件的事件时刻必须等于记录的恢复时刻
            first_clear_index = None
            for scan_index in range(pi, ri + 1):
                st = states[scan_index]
                st_waters = {name: st["queue_water"].get(name, 0) for name in queue_names}
                if all(_clear_predicate(r, st_waters, st["allocated_bytes"],
                                        resume_bytes) for r in record["reasons"]):
                    first_clear_index = scan_index
                    break
            clear_time_ok = (
                first_clear_index is not None
                and states[first_clear_index]["t_us"] == int(record["resume_t_us"])
            )
            item["first_clear_t_us"] = (
                states[first_clear_index]["t_us"] if first_clear_index is not None else None
            )
            item["clear_time_matches_resume"] = clear_time_ok
            resume_ok = bool(rw and rb and item["duration_match"] and clear_time_ok)
        else:
            resume_ok = False
            item["problem"] = "暂停记录未配对恢复"
        item["ok"] = bool(water_match and bytes_match and resume_ok)
        all_pause_ok = all_pause_ok and item["ok"]
        pause_checks.append(item)

    return (not violations and all_pause_ok), {
        "ledger_states": len(states),
        "invariant_violations": violations,
        "pause_count": len(bp_events),
        "pause_checks": pause_checks,
        "queue_low_watermarks": queue_lows,
        "memory_resume_bytes": resume_bytes,
    }


def run_checkpoint_refusal_tests(workspace: Path, output_root: Path) -> dict[str, Any]:
    refusal_dir = output_root / "checkpoint_refusal"
    refusal_dir.mkdir(parents=True, exist_ok=True)
    source_checkpoint = output_root / "interrupt_mid_accum" / "checkpoint_at_interrupt.json"
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO_ROOT / "src") + os.pathsep + env.get("PYTHONPATH", "")

    def run_resume(checkpoint: Path, out_dir: Path) -> subprocess.CompletedProcess:
        cmd = [
            sys.executable, "-m", "battery_kernel.cli", "resume",
            "--workspace", str(Path(workspace).resolve()),
            "--scenario", "interrupt_mid_accum",
            "--checkpoint", str(checkpoint),
            "--out", str(out_dir),
        ]
        return subprocess.run(cmd, cwd=str(REPO_ROOT), env=env,
                              capture_output=True, text=True, timeout=300)

    cases: list[dict[str, Any]] = []

    def record_case(name: str, expected_code: str, cp_path: Path, out_name: str) -> None:
        proc = run_resume(cp_path, refusal_dir / out_name)
        combined = proc.stdout + proc.stderr
        match = re.search(r"BUSINESS_CODE=([A-Z_]+)", combined)
        observed = match.group(1) if match else None
        passed = proc.returncode != 0 and observed == expected_code
        cases.append({
            "case": name, "expected_code": expected_code,
            "returncode": proc.returncode, "observed_code": observed,
            "passed": passed,
            "stderr_tail": proc.stderr.strip().splitlines()[-3:],
        })

    if not source_checkpoint.exists():
        return {"available": False, "cases": [],
                "note": f"缺少 {source_checkpoint}，请先运行 all 流程"}

    # 1. 缺失文件
    missing_cp = refusal_dir / "missing_checkpoint.json"
    if missing_cp.exists():
        missing_cp.unlink()
    record_case("检查点文件缺失", "CKPT_NOT_FOUND", missing_cp, "out_missing")

    # 2. 非法 JSON
    bad_json = refusal_dir / "bad_json.json"
    bad_json.write_text("{这不是合法JSON", encoding="utf-8")
    record_case("检查点 JSON 损坏", "CKPT_BAD_JSON", bad_json, "out_bad_json")

    base = read_json(source_checkpoint)
    tamper_specs = [
        ("schema 版本不兼容", "CKPT_SCHEMA_VERSION",
         lambda cp: cp.update(schema="battery-kernel-checkpoint/v0")),
        ("种子与清单不一致", "CKPT_SEED_MISMATCH",
         lambda cp: cp.update(seed=1)),
        ("清单哈希不匹配", "CKPT_MANIFEST_HASH_MISMATCH",
         lambda cp: cp["file_hashes"].update(manifest_sha256="0" * 64)),
        ("配置哈希不匹配", "CKPT_CONFIG_HASH_MISMATCH",
         lambda cp: cp["file_hashes"].update(config_sha256="0" * 64)),
        ("脚本哈希不匹配", "CKPT_SCRIPT_HASH_MISMATCH",
         lambda cp: cp["file_hashes"].update(script_sha256="0" * 64)),
        ("消费位点越界", "CKPT_CURSOR_OUT_OF_RANGE",
         lambda cp: cp.update(consume_cursor=9999)),
        ("队列水位与引用不一致", "CKPT_WATER_MISMATCH",
         lambda cp: cp["queue_water"].update({list(cp["queue_water"])[0]: 999})),
        ("队列样本引用非法", "CKPT_QUEUE_REF_INVALID",
         lambda cp: cp["queues"][list(cp["queues"])[-1]][0].update(order_index=9999)),
        ("梯度桶状态非法", "CKPT_BUCKET_STATE_INVALID",
         lambda cp: cp["buckets"][0].update(params_bytes=int(cp["buckets"][0]["params_bytes"]) + 1)),
    ]
    for name, expected, mutate in tamper_specs:
        cp = json.loads(json.dumps(base, ensure_ascii=False))
        mutate(cp)
        path = refusal_dir / f"tamper_{expected}.json"
        write_json(path, cp)
        record_case(name, expected, path, f"out_{expected}")

    # 合法检查点经 CLI 续训应成功
    valid_out = refusal_dir / "valid_resume_cli"
    proc = run_resume(source_checkpoint, valid_out)
    validation_file = valid_out / "resume_checkpoint_validation.json"
    valid_ok = proc.returncode == 0 and validation_file.exists() and \
        read_json(validation_file).get("business_code") == "OK"
    cases.append({
        "case": "合法检查点 CLI 续训成功", "expected_code": "OK",
        "returncode": proc.returncode,
        "observed_code": "OK" if valid_ok else None,
        "passed": valid_ok,
        "stderr_tail": proc.stderr.strip().splitlines()[-3:],
    })

    report = {"available": True, "cases": cases,
              "all_passed": all(c["passed"] for c in cases)}
    write_json(output_root / "checkpoint_refusal_tests.json", report)
    return report


def verify_all(workspace: Path | str, output_root: Path | str) -> dict[str, Any]:
    workspace = Path(workspace).resolve()
    output_root = Path(output_root).resolve()
    checks: list[dict[str, Any]] = []

    # 1. 生成器同种子逐字节复现
    repro_path = output_root / "generator_byte_repro.json"
    if repro_path.exists():
        repro = read_json(repro_path)
        _check(checks, "GEN_REPRO", "生成器同种子逐字节复现",
               bool(repro.get("match")),
               {"compared_files": repro.get("compared_files"),
                "mismatch_count": len(repro.get("mismatches", []))})
    else:
        _check(checks, "GEN_REPRO", "生成器同种子逐字节复现", False,
               {"missing": str(repro_path)})

    scenario_names = ["normal", "tiny_memory", "empty_queue", "interrupt_mid_accum"]
    scenario_data: dict[str, dict[str, Any]] = {}
    for name in scenario_names:
        out_dir = output_root / name
        accounts_path = out_dir / "step_accounts.jsonl"
        trace_path = out_dir / "event_trace.jsonl"
        bp_path = out_dir / "backpressure_events.jsonl"
        summary_path = out_dir / "run_summary.json"
        if not (accounts_path.exists() and trace_path.exists() and bp_path.exists()
                and summary_path.exists()):
            _check(checks, f"RUN_{name}", f"场景 {name} 产物齐全", False,
                   {"dir": str(out_dir)})
            continue
        records = read_jsonl(accounts_path)
        trace = read_jsonl(trace_path)
        bp_events = read_jsonl(bp_path)
        summary = read_json(summary_path)
        manifest = read_json(workspace / "scenarios" / name / "manifest.json")
        scenario_data[name] = {"records": records, "trace": trace, "bp": bp_events,
                               "summary": summary, "manifest": manifest, "out_dir": out_dir}

        expected_order = manifest["consumption_order"]
        actual_sequence = [ref["sample_id"] for row in records
                           for ref in row["consumed_samples"]]
        _check(checks, f"SEQ_{name}", f"{name} 消费序列不重复不跳过且与清单一致",
               actual_sequence == expected_order and len(set(actual_sequence)) == len(actual_sequence),
               {"steps": len(records), "samples": len(actual_sequence)})

        no_early = all(
            all(item["comm_timeline"][i]["sent_after_ready"]
                for i in range(len(item["comm_timeline"])))
            for item in records
        )
        ratio_ok = all(
            0.0 <= float(r["overlap_ratio_vs_comm"]) <= 1.0
            and 0 <= int(r["overlap_with_backward_us"]) <= int(r["comm_total_us"]) + 1
            for r in records
        )
        _check(checks, f"COMM_{name}", f"{name} 桶通信均在就绪后调度且重叠账目合法",
               no_early and ratio_ok,
               {"steps": len(records),
                "mean_overlap_ratio": summary.get("mean_overlap_ratio_vs_comm")})

        budget_ok = bool(summary.get("memory", {}).get("never_exceed_budget"))
        _check(checks, f"MEM_{name}", f"{name} 已分配字节未突破内存预算", budget_ok,
               summary.get("memory"))

        ledger_ok, ledger_detail = verify_backpressure_ledger(workspace, name, out_dir)
        _check(checks, f"BP_LEDGER_{name}", f"{name} 背压时刻/水位/恢复独立复算一致",
               ledger_ok, ledger_detail)

    # 2. 常规场景应出现通信未重叠归因
    normal = scenario_data.get("normal")
    if normal:
        comm_steps = [r["step_no"] for r in normal["records"]
                      if r["attribution"] == CAUSE_COMM]
        comm_rows_ok = all(
            int(r["sample_wait_us"]) == 0 and int(r["comm_join_wait_us"]) > 0
            for r in normal["records"] if r["attribution"] == CAUSE_COMM
        )
        _check(checks, "ATTR_COMM", "常规节奏产出通信未重叠归因步骤",
               len(comm_steps) > 0 and comm_rows_ok,
               {"step_numbers": comm_steps})

    # 3. 空队列场景分支
    empty = scenario_data.get("empty_queue")
    if empty:
        zero_start_steps = [r["step_no"] for r in empty["records"]
                            if int(r["queue_water_at_start"]["ready_l1"]) == 0]
        queue_steps = [r["step_no"] for r in empty["records"]
                       if r["attribution"] == CAUSE_QUEUE]
        clean_attribution = all(
            int(r.get("bp_overlap_sample_wait_us", 0)) == 0
            for r in empty["records"] if r["attribution"] == CAUSE_QUEUE
        )
        _check(checks, "EMPTY_QUEUE", "连续空队列分支：起步零水位且归因队列不足",
               len(zero_start_steps) >= 2 and len(queue_steps) >= 2 and clean_attribution,
               {"zero_water_start_steps": zero_start_steps,
                "queue_insufficient_steps": queue_steps})

    # 4. 极小内存场景分支
    tiny = scenario_data.get("tiny_memory")
    if tiny:
        mem_pauses = [e for e in tiny["bp"]
                      if any(r["code"] == "MEM_BUDGET" for r in e["reasons"])]
        bp_cause_steps = [r["step_no"] for r in tiny["records"]
                          if r["attribution"] == CAUSE_BACKPRESSURE]
        first_mem = mem_pauses[0] if mem_pauses else None
        _check(checks, "TINY_MEM", "极小预算触发 MEM_BUDGET 背压并产出背压归因",
               len(mem_pauses) >= 1 and len(bp_cause_steps) >= 1,
               {"mem_pause_ids": [e["pause_id"] for e in mem_pauses],
                "first_mem_pause": {
                    "pause_t_us": first_mem["pause_t_us"] if first_mem else None,
                    "waters": first_mem["waters_at_pause"] if first_mem else None,
                    "bytes": first_mem["allocated_bytes_at_pause"] if first_mem else None,
                    "position": first_mem["consume_position_at_pause"] if first_mem else None,
                } if first_mem else None,
                "backpressure_cause_steps": bp_cause_steps})

    # 5. 中断续训一致性
    resume_path = output_root / "interrupt_mid_accum" / "resume_consistency.json"
    if resume_path.exists():
        resume_report = read_json(resume_path)
        _check(checks, "RESUME", "中断续训序列与桶通信顺序和不中断运行逐桶一致",
               bool(resume_report.get("resume_overall_match")),
               {k: resume_report.get(k) for k in (
                   "sequence_contiguous_no_dup_no_skip", "consumed_sequence_match",
                   "bucket_comm_order_match", "merged_step_indices",
                   "interrupt_point")})
    else:
        _check(checks, "RESUME", "中断续训一致性报告存在", False, {"missing": str(resume_path)})

    # 6. 重放逐训练步一致
    replay_matches = {}
    for name in scenario_names:
        report_path = output_root / f"{name}_replay" / "replay_comparison.json"
        if report_path.exists():
            report = read_json(report_path)
            replay_matches[name] = bool(report.get("match"))
            _check(checks, f"REPLAY_{name}", f"{name} 固定输入重放事件逐训练步一致",
                   bool(report.get("match")),
                   report.get("comparison", {}).get("first_deviation"))
        else:
            replay_matches[name] = False
            _check(checks, f"REPLAY_{name}", f"{name} 重放报告存在", False,
                   {"missing": str(report_path)})

    # 7. 检查点拒绝业务码
    refusal = run_checkpoint_refusal_tests(workspace, output_root)
    if refusal.get("available"):
        failed_cases = [c for c in refusal["cases"] if not c["passed"]]
        _check(checks, "CKPT_REFUSAL", "检查点缺失/不匹配均返回明确业务码并拒绝续训",
               bool(refusal["all_passed"]),
               {"cases": [{"case": c["case"], "expected": c["expected_code"],
                           "observed": c["observed_code"], "passed": c["passed"]}
                          for c in refusal["cases"]]})
    else:
        _check(checks, "CKPT_REFUSAL", "检查点拒绝测试可运行", False, refusal)

    overall = all(c["passed"] for c in checks)
    report = {
        "passed": overall,
        "check_count": len(checks),
        "passed_count": sum(1 for c in checks if c["passed"]),
        "failed_count": sum(1 for c in checks if not c["passed"]),
        "checks": checks,
        "replay_matches": replay_matches,
    }
    write_json(output_root / "verification_results.json", report)
    write_verification_markdown(output_root / "VERIFICATION_REPORT.md", report, scenario_data)
    return report


def write_verification_markdown(path: Path, report: dict[str, Any],
                                scenario_data: dict[str, dict[str, Any]]) -> None:
    lines = [
        "# 预取与通信重叠内核 — 验收核对报告",
        "",
        f"- 总体结论：**{'全部通过' if report['passed'] else '存在失败项'}**"
        f"（{report['passed_count']}/{report['check_count']} 项检查通过）",
        f"- 核对时间基准：虚拟微秒（确定性，无墙钟随机）",
        "",
        "## 检查项",
        "",
        "| 检查 ID | 检查内容 | 结果 | 关键明细 |",
        "| --- | --- | --- | --- |",
    ]
    for check in report["checks"]:
        detail = json.dumps(check.get("detail", {}), ensure_ascii=False, sort_keys=True)
        if len(detail) > 240:
            detail = detail[:237] + "..."
        lines.append(
            f"| `{check['id']}` | {check['name']} | {'PASS' if check['passed'] else 'FAIL'} "
            f"| {detail.replace('|', '/')} |"
        )
    lines += ["", "## 逐场景瓶颈归因（训练步编号从 1 开始）", ""]
    for name, data in scenario_data.items():
        summary = data["summary"]
        bottleneck_path = data["out_dir"] / "bottleneck_summary.json"
        bottleneck = read_json(bottleneck_path) if bottleneck_path.exists() else {}
        lines.append(f"### 场景 `{name}`")
        lines.append("")
        lines.append(f"- 种子 `{summary.get('seed')}`，训练步 {summary.get('step_count')}，"
                     f"样本 {summary.get('total_samples')}，"
                     f"平均预取命中率 `{summary.get('mean_prefetch_hit_rate', 0):.4f}`，"
                     f"平均通信重叠占比 `{summary.get('mean_overlap_ratio_vs_comm', 0):.4f}`")
        by_cause = bottleneck.get("step_numbers_by_cause", {})
        lines.append(f"- 队列不足步骤：{by_cause.get(CAUSE_QUEUE, [])}")
        lines.append(f"- 背压未及时恢复步骤：{by_cause.get(CAUSE_BACKPRESSURE, [])}")
        lines.append(f"- 通信未重叠步骤：{by_cause.get(CAUSE_COMM, [])}")
        bp_events = data["bp"]
        if bp_events:
            lines.append("- 背压记录：")
            for event in bp_events:
                reasons = ",".join(r["code"] for r in event["reasons"])
                lines.append(
                    f"  - `{event['pause_id']}` 暂停 t={event['pause_t_us']}us "
                    f"依据=[{reasons}] 水位={event['waters_at_pause']} "
                    f"字节={event['allocated_bytes_at_pause']} "
                    f"消费位点={event['consume_position_at_pause']['consume_cursor']} "
                    f"恢复 t={event.get('resume_t_us')}us "
                    f"暂停时长={event.get('pause_duration_us')}us"
                )
        lines.append("")
    lines += [
        "## 复现方式",
        "",
        "```bash",
        "bash run/run_all.sh",
        "```",
        "",
        "生成器逐字节复现、重放逐训练步比对、中断续训序列核对与检查点业务码拒绝测试",
        "的机器可读结果分别见 `generator_byte_repro.json`、`*_replay/replay_comparison.json`、",
        "`interrupt_mid_accum/resume_consistency.json` 与 `checkpoint_refusal_tests.json`。",
        "",
    ]
    path.write_text("\n".join(lines), encoding="utf-8")
