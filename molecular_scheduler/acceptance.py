from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any

from .engine import SchedulerConfig, run_schedule
from .generator import DEFAULT_SEED, generate_dataset, write_dataset
from .normalize import load_dataset, normalize_dataset
from .storage import get_job_account, save_run

REPO_ROOT = Path(__file__).resolve().parent.parent
GOLDEN_DIR = REPO_ROOT / "tests" / "fixtures"


def compact_acceptance_result(result: dict[str, Any]) -> dict[str, Any]:
    return {
        "engine_version": result["engine_version"],
        "run_id": result["run_id"],
        "batch_id": result["batch_id"],
        "seed": result["seed"],
        "input_hash": result["input_hash"],
        "logical_horizon": result["logical_horizon"],
        "initial_assignments": {
            assignment["job_id"]: [
                assignment["node_id"],
                assignment["start_time"],
                assignment["end_time"],
                assignment["reason_code"],
            ]
            for assignment in result["initial_plan"]["assignments"]
        },
        "initial_unassigned": result["initial_plan"]["unassigned"],
        "final_assignments": {
            assignment["job_id"]: [
                assignment["node_id"],
                assignment["start_time"],
                assignment["end_time"],
                assignment["status"],
                assignment["reason_code"],
            ]
            for assignment in result["assignments"]
        },
        "events": [
            [
                event["seq"],
                event["time"],
                event["event_type"],
                event.get("job_id"),
                event.get("node_id"),
                event.get("state_before"),
                event.get("state_after"),
            ]
            for event in result["events"]
        ],
        "node_ledger": [
            {
                "node_id": ledger["node_id"],
                "peak": ledger["peak"],
                "segments": [
                    [
                        segment["interval_start"],
                        segment["interval_end"],
                        segment["cpu_allocated"],
                        segment["cpu_free"],
                        segment["memory_allocated_mb"],
                        segment["memory_free_mb"],
                        segment["gpu_memory_allocated_mb"],
                        segment["gpu_memory_free_mb"],
                        segment["gpu_count_allocated"],
                        segment["gpu_count_free"],
                    ]
                    for segment in ledger["segments"]
                ],
            }
            for ledger in result["node_ledger"]
        ],
        "wait_statistics": {
            row["job_id"]: [
                row["arrival_time"],
                row["first_start_time"],
                row["wait_to_first_start_seconds"],
                row["final_status"],
                row["attempt_count"],
                row["business_failures"],
                row["preempt_count"],
                row["node_failure_restarts"],
                row["requeue_wait_seconds"],
            ]
            for row in result["wait_statistics"]
        },
        "hunger_reports": [
            [
                report["job_id"],
                report["candidate_node_id"],
                report["gap_start_time"],
                report["gap_end_time"],
                report["release_time"],
                report["recommended_action"],
            ]
            for report in result["hunger_reports"]
        ],
        "validation_issues": [
            [issue["code"], issue["severity"], issue.get("job_id"), issue.get("node_id"), issue.get("field")]
            for issue in result["validation_issues"]
        ],
        "capacity_violations": result["capacity_violations"],
        "summary": result["summary"],
    }


def _fail(message: str) -> None:
    raise AssertionError(message)


def check_branch_invariants(result: dict[str, Any], seed: int) -> list[str]:
    checks: list[str] = []
    initial = {item["job_id"]: item for item in result["initial_plan"]["assignments"]}
    history_by_job: dict[str, list[dict[str, Any]]] = {}
    for assignment in result["assignment_history"]:
        history_by_job.setdefault(assignment["job_id"], []).append(assignment)
    events = result["events"]
    event_types = {(event["event_type"], event.get("job_id"), event.get("node_id")) for event in events}

    big = initial.get("J-BIGMEM-CANDIDATE-001")
    if not big or big["node_id"] != "NODE-MEM-GAMMA" or big["start_time"] != 0:
        _fail(f"大内存作业初始落点错误: {big}")
    checks.append("大内存作业稳定落在 NODE-MEM-GAMMA 且 0 时刻启动")

    rtx = initial.get("J-GPU-RTX-A-FAIL-001")
    if not rtx or rtx["node_id"] != "NODE-GPU-RTX-A" or rtx["start_time"] != 0:
        _fail(f"RTX 故障样本初始落点错误: {rtx}")
    if not any(event["event_type"] == "node_failure" and event.get("node_id") == "NODE-GPU-RTX-A" and event["time"] == 240 for event in events):
        _fail("缺少 NODE-GPU-RTX-A 在 240 的节点故障事件")
    if not any(event["event_type"] == "job_node_failure_interrupted" and event.get("job_id") == "J-GPU-RTX-A-FAIL-001" for event in events):
        _fail("缺少 RTX-A 作业被故障中断的状态流转")
    rtx_final = result["assignments"].get("J-GPU-RTX-A-FAIL-001") if isinstance(result["assignments"], dict) else next((a for a in result["assignments"] if a["job_id"] == "J-GPU-RTX-A-FAIL-001"), None)
    if not rtx_final or rtx_final["node_id"] != "NODE-GPU-RTX-B" or rtx_final["status"] != "completed":
        _fail(f"RTX-A 故障后未重调度到备用 RTX-B 并完成: {rtx_final}")
    checks.append("节点故障中断后，RTX 作业重调度到 NODE-GPU-RTX-B 并完成")

    if not any(event["event_type"] == "priority_preempt" and event.get("job_id") == "J-CAND-JUMP-001" for event in events):
        _fail("缺少高优先级插队事件")
    if not any(event["event_type"] == "job_preempted" for event in events) or not any(event["event_type"] == "preemption_allocation" for event in events):
        _fail("缺少抢占受害者与接管空隙记录")
    named_victim = next(
        (event for event in events if event["event_type"] == "job_preempted" and event.get("job_id") == "J-PREEMPT-VICTIM-001"),
        None,
    )
    if named_victim is None or named_victim["time"] != 120:
        _fail("事件指定受害者 J-PREEMPT-VICTIM-001 未在逻辑时刻 120 被抢占")
    jump_history = history_by_job.get("J-CAND-JUMP-001", [])
    if not any(item["reason_code"] == "PREEMPTION_FILLS_FEASIBLE_GAP" for item in jump_history):
        _fail("插队作业没有抢占式分配记录")
    jump_final = next((a for a in result["assignments"] if a["job_id"] == "J-CAND-JUMP-001"), None)
    if not jump_final or jump_final["start_time"] != 120 or jump_final["status"] != "completed":
        _fail(f"插队作业未在事件时刻 120 启动并完成: {jump_final}")
    if jump_final["node_id"] != named_victim["node_id"]:
        _fail(f"插队作业未接管被抢占节点: target={jump_final['node_id']} victim={named_victim['node_id']}")
    checks.append(
        f"优先级插队在逻辑时刻 120 抢占命名受害者 {named_victim['job_id']} 所在节点 {named_victim['node_id']}，并产生重分配"
    )

    retry_ok = history_by_job.get("J-FAIL-RETRY-OK-001", [])
    retry_wait = next(row for row in result["wait_statistics"] if row["job_id"] == "J-FAIL-RETRY-OK-001")
    if len(retry_ok) < 2 or retry_wait["final_status"] != "completed" or retry_wait["business_failures"] != 1:
        _fail(f"重试成功分支错误: {retry_wait}, {retry_ok}")
    checks.append("执行失败作业按上限回到队列，第二次尝试成功")

    exhausted_wait = next(row for row in result["wait_statistics"] if row["job_id"] == "J-FAIL-EXHAUSTED-001")
    if exhausted_wait["final_status"] != "failed_terminal" or exhausted_wait["business_failures"] != 2:
        _fail(f"重试耗尽分支错误: {exhausted_wait}")
    if not any(event["event_type"] == "job_terminated" and event.get("job_id") == "J-FAIL-EXHAUSTED-001" for event in events):
        _fail("缺少重试耗尽终止事件")
    checks.append("失败次数超过重试上限后标记 failed_terminal")

    event_fail_wait = next(row for row in result["wait_statistics"] if row["job_id"] == "J-EVENT-FAIL-001")
    if event_fail_wait["business_failures"] < 1 or event_fail_wait["final_status"] != "completed":
        _fail(f"外部事件失败重试分支错误: {event_fail_wait}")
    checks.append("事件样本 job_failure 触发失败并重新调度")

    issue_keys = {(issue["code"], issue.get("job_id"), issue.get("node_id"), issue.get("field")) for issue in result["validation_issues"]}
    required_issues = {
        ("SIZE_VALUE_UNPARSEABLE", "J-ERR-BAD-UNIT-001", None, "memory"),
        ("JOB_CPU_EXCEEDS_NODE_TOTAL", "J-ERR-OVERSIZE-001", None, "cpu_cores"),
        ("CPU_VALUE_UNPARSEABLE", None, "NODE-ERR-BAD", "cpu"),
    }
    for required in required_issues:
        if required not in issue_keys:
            _fail(f"缺少定位错误码 {required}; 实际 {sorted(issue_keys)}")
    checks.append("非法单位、超节点总量和非法节点声明均返回定位错误码")

    if result["capacity_violations"]:
        _fail(f"存在容量超卖: {result['capacity_violations'][:3]}")
    for ledger in result["node_ledger"]:
        for segment in ledger["segments"]:
            if segment["cpu_allocated"] > ledger["capacity"]["cpu_cores"] + 1e-6:
                _fail("CPU 账目超容量")
            if segment["memory_allocated_mb"] > ledger["capacity"]["memory_mb"] + 1e-6:
                _fail("内存账目超容量")
            if segment["gpu_memory_allocated_mb"] > ledger["capacity"]["gpu_memory_mb"] + 1e-6:
                _fail("GPU 显存账目超容量")
    checks.append("全部节点时间区间账目满足声明容量且 NumPy 累计无违规")

    if not result["hunger_reports"]:
        _fail("未识别任何带可行空隙证据的饥饿作业")
    for report in result["hunger_reports"]:
        if not report["candidate_node_id"] or report["gap_start_time"] is None or report["release_time"] is None or not report["recommendation"]:
            _fail(f"饥饿建议缺少空隙/释放时刻证据: {report}")
    checks.append(f"识别 {len(result['hunger_reports'])} 个饥饿作业并给出空隙位置与释放时刻")
    return checks


def run_acceptance_check(seed: int = DEFAULT_SEED, update_golden: bool = False) -> int:
    with tempfile.TemporaryDirectory(prefix="mol-sched-accept-") as tmp_name:
        tmp = Path(tmp_name)
        first_dir = tmp / "input-a"
        second_dir = tmp / "input-b"
        write_dataset(first_dir, seed)
        write_dataset(second_dir, seed)
        first_files = {path.name: path.read_bytes() for path in first_dir.glob("*.json")}
        second_files = {path.name: path.read_bytes() for path in second_dir.glob("*.json")}
        if first_files != second_files:
            _fail("同种子两次生成的输入文件字节不一致")
        checks = ["固定种子两次生成的 jobs/nodes/events/manifest 逐字节一致"]

        dataset_a = load_dataset(first_dir)
        dataset_b = load_dataset(second_dir)
        result_a = run_schedule(dataset_a, SchedulerConfig(300.0))
        result_b = run_schedule(dataset_b, SchedulerConfig(300.0))
        compact_a = compact_acceptance_result(result_a)
        compact_b = compact_acceptance_result(result_b)
        if compact_a != compact_b:
            _fail("同输入两次调度的逐作业分配、事件时刻与负载账目不一致")
        checks.append("同种子两次调度的完整验收快照逐字段一致")
        checks.extend(check_branch_invariants(result_a, seed))

        db_path = tmp / "acceptance.sqlite3"
        save_run(db_path, result_a)
        account = get_job_account(db_path, result_a["batch_id"], "J-GPU-RTX-A-FAIL-001")
        if account is None or len(account["assignments"]) < 2 or not account["events"]:
            _fail("SQLite 回查作业分配原因/事件失败")
        checks.append("SQLite 已持久化分配、状态流转、账目并支持批次作业回查")

    golden_path = GOLDEN_DIR / f"golden_seed_{seed}.json"
    golden_payload = {"seed": seed, "compact_result": compact_a}
    if update_golden:
        GOLDEN_DIR.mkdir(parents=True, exist_ok=True)
        golden_path.write_text(json.dumps(golden_payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
        print(f"已写入 Golden 验收快照: {golden_path}")
    elif golden_path.exists():
        golden = json.loads(golden_path.read_text(encoding="utf-8"))
        if golden.get("compact_result") != compact_a:
            _fail(f"当前结果与 Golden 快照不一致: {golden_path}（使用 --update-golden 可在确认后更新）")
        checks.append(f"与 Golden 逐作业/账目快照一致: {golden_path.name}")
    else:
        print(f"提示: 未找到 {golden_path}，跳过 Golden 比对；可运行 `python -m molecular_scheduler.cli verify --update-golden` 生成")

    print("验收通过:")
    for index, check in enumerate(checks, 1):
        print(f"  {index:02d}. {check}")
    print(f"seed={seed} batch={result_a['batch_id']} events={len(result_a['events'])} segments={result_a['summary']['ledger_segment_total']} hunger={len(result_a['hunger_reports'])}")
    return 0
