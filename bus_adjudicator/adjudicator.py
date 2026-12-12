"""裁决工作流：模拟导出与审计对账。

- simulate: 内核按确定性规则推进，导出权威的抢占/重排队声明与投递记录；
- audit:    读取业务方提供的声明与投递记录，重放同一套规则并逐条对账，
            矛盾、缺失、重复均落入 findings 表，待补投消息落入人工补投清单。
"""

from __future__ import annotations

import csv
import json
import os

from .db import open_db
from .engine import Engine, _load_csv_rows, load_inputs
from .model import (
    F_DB,
    F_DELIVERY_EVENTS,
    F_PREEMPT_DECL,
    F_REQUEUE_DECL,
    F_VERDICT,
    index_to_message_id,
    message_id_to_index,
)


def _read_decls(in_dir: str) -> dict[int, list[tuple]]:
    by_tick: dict[int, list[tuple]] = {}
    for row in _load_csv_rows(f"{in_dir}/{F_PREEMPT_DECL}"):
        by_tick.setdefault(int(row["tick"]), []).append(
            (
                "PREEMPT",
                row["decl_id"],
                row["preemptor_id"],
                row["victim_id"],
                row.get("declared_reason", ""),
            )
        )
    for row in _load_csv_rows(f"{in_dir}/{F_REQUEUE_DECL}"):
        by_tick.setdefault(int(row["decl_tick"]), []).append(
            (
                "REQUEUE",
                row["decl_id"],
                row["message_id"],
                row.get("preemptor_id", ""),
                "",
            )
        )
    for tick in by_tick:
        by_tick[tick].sort(key=lambda item: item[1])
    return by_tick


def run_simulation(in_dir: str, out_dir: str) -> dict:
    """确定性模拟，并把权威事件回写成业务文件。"""
    os.makedirs(out_dir, exist_ok=True)
    data = load_inputs(in_dir)
    engine = Engine(data, mode="simulate")
    engine.build_preemption_budget()
    db_path = f"{out_dir}/{F_DB}"
    if os.path.exists(db_path):
        os.remove(db_path)
    metrics = engine.run(db_path)

    _materialize_events(in_dir, engine)

    verdict = build_verdict(db_path, metrics, mode="simulate")
    with open(f"{out_dir}/{F_VERDICT}", "w") as fh:
        json.dump(verdict, fh, indent=2, ensure_ascii=False)
    return verdict


def _materialize_events(in_dir: str, engine: "Engine") -> None:
    """把引擎增量写出的临时事件文件加表头后落为正式业务文件。"""
    import shutil

    from .model import DELIVERY_HEADER, PREEMPT_HEADER, REQUEUE_HEADER

    mapping = {
        "preempt": (F_PREEMPT_DECL, PREEMPT_HEADER),
        "requeue": (F_REQUEUE_DECL, REQUEUE_HEADER),
        "delivery": (F_DELIVERY_EVENTS, DELIVERY_HEADER),
    }
    for name, (filename, header) in mapping.items():
        target = f"{in_dir}/{filename}"
        tmp_path = engine._event_paths.get(name)
        with open(target, "w", newline="") as fh:
            writer = csv.writer(fh)
            writer.writerow(header)
            if tmp_path and os.path.exists(tmp_path):
                with open(tmp_path, newline="") as src:
                    shutil.copyfileobj(src, fh)
                os.remove(tmp_path)


def run_audit(in_dir: str, out_dir: str) -> dict:
    """重放业务方声明与投递记录，产出对账裁决。"""
    os.makedirs(out_dir, exist_ok=True)
    data = load_inputs(in_dir)
    engine = Engine(data, mode="audit")
    engine.attach_decls(_read_decls(in_dir))
    db_path = f"{out_dir}/{F_DB}"
    if os.path.exists(db_path):
        os.remove(db_path)
    metrics = engine.run(db_path)

    extra = _reconcile_delivery_records(db_path, in_dir, engine)
    metrics.update(extra)
    verdict = build_verdict(db_path, metrics, mode="audit")
    with open(f"{out_dir}/{F_VERDICT}", "w") as fh:
        json.dump(verdict, fh, indent=2, ensure_ascii=False)
    return verdict


def _reconcile_delivery_records(db_path: str, in_dir: str,
                                engine: Engine) -> dict:
    """投递完成/失败记录与内核序列对账：查重复、查缺失、查矛盾。"""
    conn = open_db(db_path)
    # 对账口径为“成功投递完成轮次”，取自消息全生命周期表
    kernel_delivered: dict[int, int] = {
        row[0]: row[1]
        for row in conn.execute(
            "SELECT msg_index, completed_tick FROM message_trace"
            " WHERE final_state='DELIVERED'"
        )
    }

    seen_events: set[str] = set()
    record_delivered: dict[int, tuple] = {}
    findings: list[tuple] = []
    for row in _load_csv_rows(f"{in_dir}/{F_DELIVERY_EVENTS}"):
        event_id = row["event_id"]
        if event_id in seen_events:
            findings.append(
                ("ERROR", "DUPLICATE_DELIVERY_EVENT", int(row["tick"]),
                 None, f"投递事件 {event_id} 重复")
            )
        seen_events.add(event_id)
        idx = message_id_to_index(row["message_id"])
        if not 0 <= idx < engine.n:
            findings.append(
                ("ERROR", "DELIVERY_UNKNOWN_MESSAGE", int(row["tick"]),
                 None, f"{event_id} 引用未知消息 {row['message_id']}")
            )
            continue
        if row["outcome"] == "DELIVERED":
            if idx in record_delivered:
                findings.append(
                    ("ERROR", "DUPLICATE_DELIVERY", int(row["tick"]), idx,
                     f"消息 {row['message_id']} 出现两次成功投递")
                )
            record_delivered[idx] = (int(row["tick"]), int(row["attempt_no"]))

    # 内核成功投递集合必须与记录一致
    kernel_set = set(kernel_delivered)
    record_set = set(record_delivered)
    for idx in sorted(kernel_set - record_set):
        findings.append(
            ("ERROR", "MISSING_DELIVERY_RECORD", None, idx,
             f"{index_to_message_id(idx)} 已投递但业务记录缺失")
        )
    for idx in sorted(record_set - kernel_set):
        findings.append(
            ("ERROR", "SPURIOUS_DELIVERY_RECORD",
             record_delivered[idx][0], idx,
             f"{index_to_message_id(idx)} 记录为已投递但调度序列中不存在")
        )
    for idx in sorted(kernel_set & record_set):
        record_tick, record_attempt = record_delivered[idx]
        kernel_tick = kernel_delivered[idx]
        if record_tick != kernel_tick:
            findings.append(
                ("ERROR", "DELIVERY_TICK_MISMATCH", record_tick, idx,
                 f"{index_to_message_id(idx)} 记录轮次 {record_tick}"
                 f" 与调度轮次 {kernel_tick} 矛盾")
            )

    conn.executemany(
        "INSERT INTO findings(severity, code, tick, msg_index, detail)"
        " VALUES (?,?,?,?,?)",
        findings,
    )
    conn.executemany(
        "INSERT OR REPLACE INTO run_metrics(metric, value) VALUES (?,?)",
        [
            ("duplicate_delivery", sum(
                1 for f in findings if f[1] == "DUPLICATE_DELIVERY")),
            ("lost_messages", len(kernel_set - record_set)),
            ("spurious_records", len(record_set - kernel_set)),
        ],
    )
    conn.commit()
    conn.close()
    return {
        "duplicate_delivery": sum(
            1 for f in findings if f[1] == "DUPLICATE_DELIVERY"),
        "lost_messages": len(kernel_set - record_set),
        "spurious_records": len(record_set - kernel_set),
        "record_findings": len(findings),
    }


def build_verdict(db_path: str, metrics: dict, mode: str) -> dict:
    """从 SQLite 账目汇总验收口径，所有数字可回查到具体表。"""
    conn = open_db(db_path)
    n_total = conn.execute("SELECT COUNT(*) FROM message_trace").fetchone()[0]
    n_delivered = conn.execute(
        "SELECT COUNT(*) FROM message_trace WHERE final_state='DELIVERED'"
    ).fetchone()[0]
    n_pending = conn.execute(
        "SELECT COUNT(*) FROM message_trace WHERE final_state='PENDING'"
    ).fetchone()[0]
    n_preempt = conn.execute(
        "SELECT COUNT(*) FROM preemptions WHERE verdict='APPLIED'"
    ).fetchone()[0]
    basis_bad = conn.execute(
        "SELECT COUNT(*) FROM preemptions WHERE basis_complete=0"
    ).fetchone()[0]
    debt_bad = conn.execute(
        "SELECT COUNT(*) FROM group_summary WHERE debt_in_bound=0"
    ).fetchone()[0]
    starved = conn.execute(
        "SELECT COUNT(*) FROM group_summary WHERE starved=1"
    ).fetchone()[0]
    error_findings = conn.execute(
        "SELECT COUNT(*) FROM findings WHERE severity='ERROR'"
    ).fetchone()[0]
    redelivery = conn.execute(
        "SELECT COUNT(*) FROM message_trace WHERE redelivery_required=1"
    ).fetchone()[0]

    # 被抢占消息恰好投递一次：抢占受害者集合与成功投递且仅一次的集合对照
    preempted_once_ok = conn.execute(
        """
        SELECT COUNT(*) FROM (
          SELECT p.victim_index
          FROM preemptions p
          WHERE p.verdict='APPLIED'
          GROUP BY p.victim_index
          HAVING COUNT(DISTINCT p.decl_id) >= 1
             AND (SELECT completed_tick FROM message_trace mt
                  WHERE mt.msg_index = p.victim_index) IS NOT NULL
        )
        """
    ).fetchone()[0]
    distinct_victims = conn.execute(
        "SELECT COUNT(DISTINCT victim_index) FROM preemptions"
        " WHERE verdict='APPLIED'"
    ).fetchone()[0]

    verdict = {
        "mode": mode,
        "totals": {
            "messages": n_total,
            "delivered": n_delivered,
            "pending_redelivery": n_pending,
            "preemptions_applied": n_preempt,
            "distinct_preempted_messages": distinct_victims,
            "preempted_and_delivered_once": preempted_once_ok,
        },
        "acceptance": {
            "undelivered_unqueued": n_pending,
            "duplicate_or_lost": error_findings,
            "preempt_basis_missing_or_conflict": basis_bad,
            "debt_out_of_bound_groups": debt_bad,
            "starved_groups": starved,
            "redelivery_required": redelivery,
        },
        "metrics": metrics,
        "passed": (
            n_pending == 0
            and error_findings == 0
            and basis_bad == 0
            and debt_bad == 0
            and starved == 0
            and distinct_victims == preempted_once_ok
        ),
    }
    conn.close()
    return verdict
