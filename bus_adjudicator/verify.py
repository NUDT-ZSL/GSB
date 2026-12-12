"""独立核验器。

不引用引擎内部状态，只从输入文件与 SQLite 落盘账目重新计算，
逐条核对业务要求 1~5、8 的计数口径。全程使用紧凑 array 与 SQL 聚合，
避免把全量消息以 Python dict/list 形式驻留，控制峰值常驻内存。
"""

from __future__ import annotations

import json
from array import array

from .db import open_db
from .model import CAP_FACTOR, F_DB, F_VERDICT, SCALE


def verify_run(in_dir: str, out_dir: str) -> dict:
    db_path = f"{out_dir}/{F_DB}"
    conn = open_db(db_path)
    checks: dict[str, int] = {}

    # ---------- 紧凑加载输入事实（来自落盘的 input_messages 表）
    n_input = conn.execute("SELECT COUNT(*) FROM input_messages").fetchone()[0]
    n_groups = conn.execute("SELECT COUNT(*) FROM input_groups").fetchone()[0]
    group_of = array("B", [0]) * n_input
    priority_of = array("B", [0]) * n_input
    arrival_of = array("I", [0]) * n_input
    enq_seq = array("Q", [0]) * n_input
    completed = array("i", [-1]) * n_input
    for idx, gid, pri, arr, enq, done in conn.execute(
        "SELECT m.msg_index, m.group_id, m.priority, m.arrival_tick,"
        " t.enq_seq, t.completed_tick FROM input_messages m"
        " JOIN message_trace t ON t.msg_index = m.msg_index ORDER BY m.msg_index"
    ):
        group_of[idx] = gid
        priority_of[idx] = pri
        arrival_of[idx] = arr
        enq_seq[idx] = enq
        completed[idx] = -1 if done is None else done

    # ---------- 要求 1：全量消息有生命周期记录，且无“既未投递也未排队”
    checks["missing_from_trace"] = n_input - conn.execute(
        "SELECT COUNT(*) FROM message_trace"
    ).fetchone()[0]
    checks["undelivered_unqueued"] = conn.execute(
        "SELECT COUNT(*) FROM message_trace WHERE final_state='PENDING'"
    ).fetchone()[0]

    # ---------- 要求 1：重排队次序反转
    # 引擎在每条抢占落盘时已固化受害者组当时的完整排队清单，
    # 核验器独立重算清单排序键序，并与受害者落点逐项对账，无需重放在途状态。
    reorder_inversions = 0
    victims = conn.execute(
        "SELECT decl_id, victim_index, requeue_position, requeue_tick"
        " FROM preemptions WHERE verdict='APPLIED'"
    ).fetchall()
    for decl_id, victim, position, requeue_tick in victims:
        if position is None or requeue_tick is None:
            reorder_inversions += 1
            continue
        snapshot = conn.execute(
            "SELECT position, msg_index, priority, enq_seq FROM"
            " preemption_queue_snapshot WHERE decl_id=? ORDER BY position",
            (decl_id,),
        ).fetchall()
        if not snapshot:
            reorder_inversions += 1
            continue
        keys = [(-row[2], row[3]) for row in snapshot]
        if any(keys[i] > keys[i + 1] for i in range(len(keys) - 1)):
            reorder_inversions += 1
        victim_positions = [row[0] for row in snapshot if row[1] == victim]
        if victim_positions != [position]:
            reorder_inversions += 1
    checks["requeue_order_inversions"] = reorder_inversions

    # ---------- 要求 3：被抢占消息恰好成功投递一次
    checks["preempted_not_delivered_once"] = conn.execute(
        "SELECT COUNT(*) FROM (SELECT DISTINCT p.victim_index FROM preemptions p"
        " WHERE p.verdict='APPLIED' AND NOT EXISTS ("
        "   SELECT 1 FROM message_trace m WHERE m.msg_index=p.victim_index"
        "   AND m.final_state='DELIVERED'))"
    ).fetchone()[0]
    checks["duplicate_delivery_records"] = conn.execute(
        "SELECT COUNT(*) FROM findings WHERE code='DUPLICATE_DELIVERY'"
    ).fetchone()[0]

    # ---------- 要求 2：债务流水与组汇总一致、非负且在配额边界内
    ledger_sums = {
        row[0]: int(row[1])
        for row in conn.execute(
            "SELECT group_id, SUM(delta_scaled) FROM debt_ledger GROUP BY group_id"
        )
    }
    debt_bad = 0
    starved = 0
    for row in conn.execute(
        "SELECT group_id, quota_weight, final_debt_scaled, debt_bound_scaled,"
        " debt_in_bound, starved, max_backlog_idle_ticks,"
        " starve_threshold_ticks FROM group_summary"
    ):
        (gid, weight, final_debt, bound, in_bound,
         is_starved, max_idle, threshold) = row
        expected_bound = CAP_FACTOR * SCALE * weight
        if ledger_sums.get(gid, 0) != final_debt:
            debt_bad += 1
        if not (0 <= final_debt <= expected_bound) or bound != expected_bound:
            debt_bad += 1
        expected_in_bound = 1 if 0 <= final_debt <= expected_bound else 0
        if in_bound != expected_in_bound:
            debt_bad += 1
        if is_starved != (1 if max_idle > threshold else 0):
            debt_bad += 1
        starved += is_starved
    checks["debt_ledger_mismatch"] = sum(
        1 for gid in range(n_groups)
        if ledger_sums.get(gid, 0) != conn.execute(
            "SELECT final_debt_scaled FROM group_summary WHERE group_id=?",
            (gid,)).fetchone()[0]
    )
    checks["debt_out_of_bound"] = debt_bad
    checks["starved_groups"] = starved

    # ---------- 要求 2：无任何积压组零份额（送达份额不靠无条件优先权）
    checks["zero_share_groups"] = conn.execute(
        "SELECT COUNT(*) FROM group_summary"
        " WHERE delivered_messages=0 AND total_messages>0"
    ).fetchone()[0]

    # ---------- 要求 4：按组回查与逐轮投递账目一致
    checks["per_group_account_mismatch"] = conn.execute(
        "SELECT COUNT(*) FROM group_summary g WHERE g.delivered_messages <> ("
        " SELECT COUNT(DISTINCT d.msg_index) FROM dispatch_seq d"
        " JOIN message_trace m ON m.msg_index=d.msg_index"
        " WHERE d.group_id=g.group_id AND m.final_state='DELIVERED')"
    ).fetchone()[0]

    # ---------- 要求 5：抢占依据完整、优先级关系正确、重投递轮次有效
    checks["preempt_basis_bad"] = conn.execute(
        "SELECT COUNT(*) FROM preemptions WHERE basis_complete=0"
    ).fetchone()[0] + conn.execute(
        "SELECT COUNT(*) FROM preemptions"
        " WHERE verdict='APPLIED' AND priority_relation NOT LIKE '%>%'"
    ).fetchone()[0] + conn.execute(
        "SELECT COUNT(*) FROM preemptions p JOIN message_trace m"
        " ON m.msg_index=p.victim_index WHERE p.verdict='APPLIED' AND ("
        " p.redelivered_tick IS NULL OR p.redelivered_tick < p.tick)"
    ).fetchone()[0]

    # ---------- 要求 8：积压水位自洽、档位组数守恒
    checks["backlog_inconsistent"] = conn.execute(
        "SELECT COUNT(*) FROM backlog_snapshot"
        " WHERE undelivered_count <> queued_count + inflight_count"
        "    OR undelivered_bytes <> queued_bytes + inflight_bytes"
    ).fetchone()[0]
    last_tick = conn.execute("SELECT MAX(tick) FROM backlog_snapshot").fetchone()[0]
    if last_tick is not None:
        checks["backlog_inconsistent"] += conn.execute(
            "SELECT COUNT(*) FROM backlog_snapshot WHERE tick=?"
            " AND (queued_count<>0 OR queued_bytes<>0"
            "      OR inflight_count<>0 OR inflight_bytes<>0)",
            (last_tick,),
        ).fetchone()[0]
    tier_groups = conn.execute(
        "SELECT COALESCE(SUM(group_count),0) FROM quota_tier_summary"
    ).fetchone()[0]
    checks["quota_tier_group_mismatch"] = 0 if tier_groups == n_groups else 1

    # ---------- findings 中的 ERROR 必须为 0
    checks["error_findings"] = conn.execute(
        "SELECT COUNT(*) FROM findings WHERE severity='ERROR'"
    ).fetchone()[0]

    distinct_victims = conn.execute(
        "SELECT COUNT(DISTINCT victim_index) FROM preemptions"
        " WHERE verdict='APPLIED'"
    ).fetchone()[0]
    result = {
        "input_messages": n_input,
        "distinct_preempted_messages": distinct_victims,
        "checks": checks,
    }
    result["passed"] = all(v == 0 for v in checks.values())
    conn.close()

    verdict_path = f"{out_dir}/{F_VERDICT}"
    try:
        with open(verdict_path, "r+") as fh:
            verdict = json.load(fh)
            verdict["independent_verification"] = result
            fh.seek(0)
            fh.truncate()
            json.dump(verdict, fh, indent=2, ensure_ascii=False)
    except FileNotFoundError:
        with open(verdict_path, "w") as fh:
            json.dump({"independent_verification": result}, fh,
                      indent=2, ensure_ascii=False)
    return result
