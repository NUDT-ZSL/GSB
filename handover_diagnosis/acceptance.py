from __future__ import annotations

from typing import Any

from .generator import build_scenario
from .jsonutils import canonical_json


def _check(checks: list[dict[str, Any]], check_id: str, name: str, passed: bool, detail: str) -> None:
    checks.append({
        "id": check_id,
        "name": name,
        "passed": bool(passed),
        "detail": detail,
    })


def run_acceptance_checks(result: dict[str, Any]) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    reads = {read["request_id"]: read for read in result["read_results"]}
    reconciliations = {item["request_id"]: item for item in result["reconciliations"]}
    lock = result["lock_graph"]
    decisions = {decision["txn_id"]: decision for decision in lock["decisions"]}
    chains_by_blocked = {chain["blocked_txn_id"]: chain for chain in lock["wait_chains"]}

    replay_ok = all(item["snapshot_replay_match"] for item in result["reconciliations"])
    _check(
        checks, "ACC-REPLAY-SNAPSHOT", "提交序前缀重放与快照可见行完全一致",
        replay_ok,
        f"{sum(item['snapshot_replay_match'] for item in result['reconciliations'])}/{len(result['reconciliations'])} 个读请求一致",
    )

    def reason_for(request_id: str, barcode: str) -> str | None:
        read = reads.get(request_id)
        if not read:
            return None
        check = next((item for item in read["row_checks"] if item["barcode"] == barcode), None)
        return check["reason_code"] if check else None

    _check(
        checks, "ACC-UNCOMMITTED", "未提交写入分类可定位到两次汇总前读",
        reason_for("Q-SUMMARY-BEFORE", "BC-HO-001") == "uncommitted_write",
        f"Q-SUMMARY-BEFORE/BC-HO-001={reason_for('Q-SUMMARY-BEFORE', 'BC-HO-001')}",
    )
    _check(
        checks, "ACC-ROLLED-BACK-INSERT", "已回滚插入写入被正确分类",
        reason_for("Q-ROLLBACK-INSERT", "BC-HO-003") == "rolled_back_write",
        f"Q-ROLLBACK-INSERT/BC-HO-003={reason_for('Q-ROLLBACK-INSERT', 'BC-HO-003')}",
    )
    _check(
        checks, "ACC-ROLLED-BACK-UPDATE", "已回滚更新写入被正确分类",
        reason_for("Q-ROLLBACK-UPDATE", "BC-HO-002") == "rolled_back_write",
        f"Q-ROLLBACK-UPDATE/BC-HO-002={reason_for('Q-ROLLBACK-UPDATE', 'BC-HO-002')}",
    )
    _check(
        checks, "ACC-SNAPSHOT-OLD", "可重复读旧快照将新提交归为版本过旧",
        reason_for("Q-RR-STALE-SV2", "BC-HO-002") == "snapshot_too_old",
        f"Q-RR-STALE-SV2/BC-HO-002={reason_for('Q-RR-STALE-SV2', 'BC-HO-002')}",
    )

    investigation = result.get("duplicate_investigation", {})
    _check(
        checks, "ACC-DUPLICATE-ROOT", "两次汇总差异定位到 BC-HO-001 与 SV3→SV4",
        investigation.get("available") is True
        and investigation.get("before_value") == 1
        and investigation.get("after_value") == 2
        and investigation.get("first_diff_barcode") == "BC-HO-001"
        and investigation.get("before_snapshot_version") == 3
        and investigation.get("after_snapshot_version") == 4,
        f"values={investigation.get('before_value')}→{investigation.get('after_value')}, "
        f"barcode={investigation.get('first_diff_barcode')}, "
        f"snapshots=SV{investigation.get('before_snapshot_version')}→SV{investigation.get('after_snapshot_version')}",
    )

    cycle = next((cycle for cycle in lock["cycles"] if set(cycle["member_ids"]) == {"T-CYC-A", "T-CYC-B", "T-CYC-C"}), None)
    _check(
        checks, "ACC-CYCLE-DETECT", "检测到 T-CYC-A/B/C 行锁等待环",
        cycle is not None and cycle["path"][:4] == ["T-CYC-A", "T-CYC-B", "T-CYC-C", "T-CYC-A"],
        f"cycles={[item['cycle_id'] + ':' + '->'.join(item['path']) for item in lock['cycles']]}",
    )
    _check(
        checks, "ACC-CYCLE-VICTIM", "环裁决选择低优先级 T-CYC-B 回滚",
        cycle is not None and cycle["victim_txn_id"] == "T-CYC-B"
        and decisions.get("T-CYC-B", {}).get("action") == "rollback_transaction",
        f"victim={cycle and cycle.get('victim_txn_id')}, decision={decisions.get('T-CYC-B', {}).get('action')}",
    )

    leaf_chain = chains_by_blocked.get("T-CHAIN-LEAF")
    _check(
        checks, "ACC-ACYC-CHAIN", "无环链输出 LEAF→MID→ROOT、直接/根持有者和持锁时长",
        leaf_chain is not None
        and leaf_chain["path"] == ["T-CHAIN-LEAF", "T-CHAIN-MID", "T-CHAIN-ROOT"]
        and leaf_chain["first_holder_id"] == "T-CHAIN-MID"
        and leaf_chain["root_holder_id"] == "T-CHAIN-ROOT"
        and all(holder["hold_duration"] is not None and holder["hold_duration"] > 0 for holder in leaf_chain["holders"]),
        leaf_chain["chain_text"] if leaf_chain else "missing chain",
    )

    _check(
        checks, "ACC-DECISIONS", "裁决覆盖继续等待、中止语句与回滚事务",
        decisions.get("T-SHORT-WAITER", {}).get("action") == "continue_wait"
        and decisions.get("T-CHAIN-MID", {}).get("action") == "abort_statement"
        and decisions.get("T-CHAIN-LEAF", {}).get("action") == "rollback_transaction"
        and decisions.get("T-CYC-A", {}).get("action") == "continue_wait",
        ", ".join(f"{txn}={item['action']}" for txn, item in sorted(decisions.items())),
    )

    before_reconcile = reconciliations.get("Q-SUMMARY-BEFORE", {})
    _check(
        checks, "ACC-FIRST-DIFF-POSITION", "提交序全量基准给出首个差异行位置",
        before_reconcile.get("first_diff_position") == 1
        and before_reconcile.get("mismatches", [{}])[0].get("barcode") == "BC-HO-001",
        f"position={before_reconcile.get('first_diff_position')}, "
        f"barcode={before_reconcile.get('mismatches', [{}])[0].get('barcode')}",
    )

    return checks


def generator_reproducibility_check(seed: int = 20261208) -> dict[str, Any]:
    first = build_scenario(seed=seed)
    second = build_scenario(seed=seed)
    first_text = canonical_json(first)
    second_text = canonical_json(second)
    return {
        "id": "ACC-GENERATOR-SEED",
        "name": "相同种子生成完全相同事务序列",
        "passed": first_text == second_text,
        "detail": f"seed={seed}, events={len(first['events'])}, bytes={len(first_text)}",
    }


def all_checks_passed(checks: list[dict[str, Any]]) -> bool:
    return all(bool(check["passed"]) for check in checks)
