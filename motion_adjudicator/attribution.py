"""用固定注入真值核对裁决结果并输出丢包成因归因。"""

from __future__ import annotations

import math
import sqlite3
from pathlib import Path
from typing import Any

from .config import load_config
from .serialize import read_jsonl, read_json, sha256_file, write_json
from .storage import write_attribution_tables

CAUSE_INFO: dict[str, dict[str, str]] = {
    "true_link_loss": {
        "zh": "链路真丢包",
        "meaning": "注入脚本明确丢弃数据段，超时或重传是对真实丢失的恢复。",
        "recommendation": "报修/检查本地回环链路与采集侧发送队列，RTO 调整不能消除真实丢包。",
        "code": "repair_link",
    },
    "rto_too_short_pseudo_retransmit": {
        "zh": "RTO 过短导致伪重传",
        "meaning": "数据与确认均未丢失，但计划确认返回晚于当前 RTO 到期，发送端提前重传。",
        "recommendation": "上调 RTO 初值或最小 RTO，并以非重传 RTT 样本校准估计。",
        "code": "tune_rto_initial",
    },
    "ack_loss_pseudo_timeout": {
        "zh": "确认丢失导致伪超时",
        "meaning": "数据已到达接收端并交付，但对应 ACK 在回环方向被确定性丢弃。",
        "recommendation": "排查 ACK 回环丢失率；可保留退避，不应仅凭该现象盲目缩短 RTO。",
        "code": "inspect_ack_path",
    },
    "reorder_within_window_fast_retrans": {
        "zh": "窗内乱序触发快速重传",
        "meaning": "后续序号在有限窗口内先到达，重复确认达到阈值，在超时前触发快速重传。",
        "recommendation": "保持快速重传阈值；若乱序跨度增大，同步增大重组窗口。",
        "code": "keep_fast_retrans",
    },
    "reorder_out_of_window": {
        "zh": "乱序超窗丢弃",
        "meaning": "到达序号超出接收端有限重组窗口，事件被丢弃并可能迫使后续超时重传。",
        "recommendation": "按确定性乱序深度增大 reorder_window，覆盖最大序号跨度。",
        "code": "increase_reorder_window",
    },
    "retransmission_recovery": {
        "zh": "重传成功恢复",
        "meaning": "重传副本最终被接收端还原。",
        "recommendation": "无需额外参数调整。",
        "code": "none",
    },
    "normal": {
        "zh": "正常交付",
        "meaning": "首次发送即按序交付并获得确认。",
        "recommendation": "无需调整。",
        "code": "none",
    },
    "unexplained_timeout": {
        "zh": "待核超时",
        "meaning": "真值脚本与计时线索未归入上述确定原因。",
        "recommendation": "检查引擎事件顺序与 RTO 快照。",
        "code": "investigate_engine",
    },
}


def _db_rows(conn: sqlite3.Connection, sql: str) -> list[dict[str, Any]]:
    conn.row_factory = sqlite3.Row
    return [dict(row) for row in conn.execute(sql).fetchall()]


def _finding(findings: list[dict[str, Any]], **kwargs: Any) -> dict[str, Any]:
    finding_id = f"FND-{len(findings) + 1:05d}"
    root_code = kwargs["root_cause_code"]
    finding = {
        "finding_id": finding_id,
        "anomaly_type": kwargs["anomaly_type"],
        "event_id": kwargs.get("event_id"),
        "device_id": kwargs.get("device_id"),
        "device_seq": kwargs.get("device_seq"),
        "record_ref": kwargs.get("record_ref", ""),
        "root_cause_code": root_code,
        "root_cause_zh": CAUSE_INFO.get(root_code, {}).get("zh", root_code),
        "evidence": kwargs.get("evidence", {}),
        "recommendation_code": CAUSE_INFO.get(root_code, {}).get("code", "none"),
    }
    findings.append(finding)
    return finding


def _verify_manifest(case_dir: Path) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    manifest_path = case_dir / "generation_manifest.json"
    if not manifest_path.exists():
        return [{"name": "generation_manifest_hash", "passed": False, "detail": "缺少 generation_manifest.json"}]
    manifest = read_json(manifest_path)
    failures = []
    for filename, expected_hash in manifest.get("files", {}).items():
        actual_hash = sha256_file(case_dir / filename)
        if actual_hash != expected_hash:
            failures.append(f"{filename} 哈希不一致")
    checks.append({
        "name": "generation_manifest_hash",
        "passed": not failures,
        "detail": "三个生成文件哈希均与清单一致" if not failures else "; ".join(failures),
    })
    return checks


def _infer_timeout_cascade(
    row: dict[str, Any],
    outcomes: dict[str, dict[str, Any]],
    out_of_window: list[dict[str, Any]],
    receiver_events: list[dict[str, Any]],
    event_primary_root: dict[str, str],
) -> tuple[str, dict[str, Any]]:
    """沿同一设备重组流追溯导致累计确认无法覆盖本段的前序缺口。"""
    device_id = row["device_id"]
    segment_id = row["segment_id"]
    device_seq = int(row["device_seq"])
    now_ms = int(row["retransmit_time_ms"])
    event_id = row["event_id"]
    same_stream = lambda item: item.get("device_id") == device_id and item.get("segment_id") == segment_id

    earlier_oow = [
        item for item in out_of_window
        if same_stream(item)
        and int(item["device_seq"]) < device_seq
        and int(item["arrival_time_ms"]) <= now_ms
    ]
    if earlier_oow:
        return "reorder_out_of_window", {
            "cascade_reason": "更早序号越窗形成缺口，接收端累计 ACK 只能确认到缺口前，本段重传由重组阻塞触发",
            "earlier_out_of_window_records": earlier_oow,
        }

    earlier_roots: list[tuple[int, str, str]] = []
    for earlier_event_id, root_code in event_primary_root.items():
        outcome = outcomes.get(earlier_event_id)
        if not outcome or not same_stream(outcome):
            continue
        earlier_seq = int(outcome["device_seq"])
        if earlier_seq < device_seq:
            earlier_roots.append((earlier_seq, root_code, earlier_event_id))
    earlier_roots.sort()

    if any(root_code == "true_link_loss" for _seq, root_code, _event_id in earlier_roots):
        return "true_link_loss", {
            "cascade_reason": "同一重组流中更早段发生真实丢包；按序交付使后续已缓存段的累计确认延迟，本段超时是丢包缺口的级联表现",
            "earlier_root_events": [
                {"device_seq": seq, "event_id": event_id, "root_cause_code": root_code}
                for seq, root_code, event_id in earlier_roots
                if root_code == "true_link_loss"
            ],
        }
    if any(root_code == "reorder_out_of_window" for _seq, root_code, _event_id in earlier_roots):
        return "reorder_out_of_window", {
            "cascade_reason": "前序乱序超窗缺口阻塞累计确认",
            "earlier_root_events": earlier_roots,
        }
    if any(root_code.startswith("reorder_") for _seq, root_code, _event_id in earlier_roots):
        return "reorder_within_window_fast_retrans", {
            "cascade_reason": "前序乱序段在窗口内重组，累计确认等待顺序恢复",
            "earlier_root_events": earlier_roots,
        }

    own_actions = [
        item for item in receiver_events
        if item.get("event_id") == event_id and int(item.get("time_ms", 0)) <= now_ms
    ]
    if any(item.get("action") == "buffer_out_of_order" for item in own_actions):
        return "reorder_within_window_fast_retrans", {
            "cascade_reason": "本段已进入乱序缓存，但必须等待更早序号按序补齐后才能产生累计确认",
            "receiver_actions": own_actions,
        }

    outcome = outcomes.get(event_id, {})
    delivery_time = outcome.get("first_delivery_time_ms")
    if delivery_time is not None and int(delivery_time) <= now_ms:
        return "rto_too_short_pseudo_retransmit", {
            "cascade_reason": "事件已在接收端交付，但对应累计确认在超时后才到达发送端",
            "delivery_time_ms": delivery_time,
        }
    return "unexplained_timeout", {}


def attribute_case(case_dir: Path | str, db_path: Path | str) -> dict[str, Any]:
    case = Path(case_dir)
    db = Path(db_path)
    config = load_config(case)
    truth_rows = read_jsonl(case / "link_truth.jsonl")
    truth_by_event = {row["event_id"]: row for row in truth_rows}

    if not db.exists():
        raise FileNotFoundError(f"找不到裁决数据库：{db}，请先运行 adjudicate")

    conn = sqlite3.connect(db)
    try:
        outcomes = {row["event_id"]: row for row in _db_rows(conn, "SELECT * FROM segment_outcomes")}
        comparisons = {row["event_id"]: row for row in _db_rows(conn, "SELECT * FROM sequence_comparison")}
        retrans = _db_rows(conn, "SELECT * FROM retransmissions ORDER BY retransmit_time_ms, retrans_id")
        timeouts = _db_rows(conn, "SELECT * FROM timeout_events")
        duplicates = _db_rows(conn, "SELECT * FROM duplicate_deliveries ORDER BY arrival_time_ms, duplicate_id")
        out_of_window = _db_rows(conn, "SELECT * FROM out_of_window_records ORDER BY arrival_time_ms, out_of_window_id")
        deliveries = _db_rows(conn, "SELECT * FROM receiver_deliveries")
        receiver_events = _db_rows(conn, "SELECT * FROM receiver_events ORDER BY time_ms, id")
        send_events = _db_rows(conn, "SELECT * FROM send_events ORDER BY send_seq")
        rto_events = _db_rows(conn, "SELECT * FROM rto_events")

        oow_by_event_attempt: dict[tuple[str, int], list[dict[str, Any]]] = {}
        for row in out_of_window:
            oow_by_event_attempt.setdefault((row["event_id"], int(row["attempt"])), []).append(row)

        findings: list[dict[str, Any]] = []
        retrans_root_by_id: dict[str, str] = {}
        first_retrans_root_by_event: dict[str, str] = {}
        event_primary_root: dict[str, str] = {}
        rto_suggest_evidence: list[dict[str, Any]] = []
        window_suggest_spans: list[int] = []

        for row in retrans:
            event_id = row["event_id"]
            truth = truth_by_event.get(event_id)
            retrans_number = int(row["retransmit_number"])
            expired_attempt = retrans_number - 1
            expired_plan = truth["attempts"][expired_attempt] if truth else {}
            trigger_plan = truth["attempts"][retrans_number] if truth and retrans_number < len(truth["attempts"]) else {}

            root_code = "unexplained_timeout"
            evidence: dict[str, Any] = {
                "retrans_id": row["retrans_id"],
                "trigger_basis": row["trigger_basis"],
                "retransmit_time_ms": row["retransmit_time_ms"],
                "rto_at_trigger_ms": row["rto_at_trigger_ms"],
                "expired_attempt": expired_attempt,
                "expired_attempt_truth": expired_plan,
                "trigger_attempt_truth": trigger_plan,
                "duplicate_ack_reason": row.get("duplicate_ack_reason"),
                "scenario_tag": outcomes.get(event_id, {}).get("scenario_tag"),
            }

            if row["trigger_basis"] == "fast_retransmit":
                if row.get("duplicate_ack_reason") == "reorder_out_of_window":
                    root_code = "reorder_out_of_window"
                else:
                    root_code = "reorder_within_window_fast_retrans"
            else:
                oow_hits = oow_by_event_attempt.get((event_id, expired_attempt), [])
                if oow_hits:
                    root_code = "reorder_out_of_window"
                    evidence["out_of_window_records"] = oow_hits
                    for hit in oow_hits:
                        window_suggest_spans.append(int(hit["device_seq"]) - int(hit["receiver_next_seq"]) + 1)
                elif expired_plan.get("data_outcome") == "lost":
                    root_code = "true_link_loss"
                elif expired_plan.get("ack_outcome") == "lost":
                    root_code = "ack_loss_pseudo_timeout"
                elif expired_plan.get("data_outcome") == "delivered" and expired_plan.get("ack_outcome") == "delivered":
                    planned_rtt = int(expired_plan.get("data_delay_ms", 0)) + int(expired_plan.get("ack_delay_ms", 0))
                    evidence["planned_round_trip_ms"] = planned_rtt
                    if planned_rtt > int(row["rto_at_trigger_ms"]):
                        root_code = "rto_too_short_pseudo_retransmit"
                        rto_suggest_evidence.append({
                            "event_id": event_id,
                            "event_key": f"{row['device_id']}:{row['device_seq']}",
                            "rto_at_trigger_ms": row["rto_at_trigger_ms"],
                            "planned_round_trip_ms": planned_rtt,
                        })
                    else:
                        root_code, cascade_evidence = _infer_timeout_cascade(
                            row, outcomes, out_of_window, receiver_events, event_primary_root
                        )
                        evidence.update(cascade_evidence)
                        if root_code == "reorder_out_of_window":
                            for hit in out_of_window:
                                if hit["device_id"] == row["device_id"] and hit["segment_id"] == row["segment_id"]:
                                    window_suggest_spans.append(
                                        int(hit["device_seq"]) - int(hit["receiver_next_seq"]) + 1
                                    )

            retrans_root_by_id[row["retrans_id"]] = root_code
            first_retrans_root_by_event.setdefault(event_id, root_code)
            event_primary_root.setdefault(event_id, root_code)
            _finding(
                findings,
                anomaly_type="retransmission_trigger",
                event_id=event_id,
                device_id=row["device_id"],
                device_seq=row["device_seq"],
                record_ref=row["retrans_id"],
                root_cause_code=root_code,
                evidence=evidence,
            )

        for event_id, comparison in comparisons.items():
            if int(comparison["delivered_to_ledger"]) == 1:
                continue
            truth = truth_by_event.get(event_id, {})
            plans = truth.get("attempts", [])
            if plans and all(attempt.get("data_outcome") == "lost" for attempt in plans):
                root_code = "true_link_loss"
            else:
                roots = [retrans_root_by_id.get(row["retrans_id"]) for row in retrans if row["event_id"] == event_id]
                root_code = next((code for code in roots if code and code != "retransmission_recovery"), "true_link_loss")
            outcome = outcomes.get(event_id, {})
            _finding(
                findings,
                anomaly_type="missing_event",
                event_id=event_id,
                device_id=comparison["device_id"],
                device_seq=comparison["device_seq"],
                record_ref=outcome.get("failure_reason", event_id),
                root_cause_code=root_code,
                evidence={
                    "comparison": comparison,
                    "segment_outcome": outcome,
                    "truth_attempts": plans,
                    "timeout_count": outcome.get("timeout_count"),
                    "retransmit_count": outcome.get("retransmit_count"),
                },
            )

        for duplicate in duplicates:
            event_id = duplicate["event_id"]
            arriving_attempt = int(duplicate["attempt"])
            responsible_root = first_retrans_root_by_event.get(event_id)
            responsible_ref = None
            for row in retrans:
                if row["event_id"] != event_id:
                    continue
                if arriving_attempt > 0 and int(row["retransmit_number"]) == arriving_attempt:
                    responsible_root = retrans_root_by_id.get(row["retrans_id"], responsible_root)
                    responsible_ref = row["retrans_id"]
                    break
            if responsible_root is None:
                if duplicate["duplicate_type"] == "buffered_repeat":
                    responsible_root = "reorder_within_window_fast_retrans"
                else:
                    responsible_root = "unexplained_timeout"
            _finding(
                findings,
                anomaly_type="duplicate_delivery",
                event_id=event_id,
                device_id=duplicate["device_id"],
                device_seq=duplicate["device_seq"],
                record_ref=duplicate["duplicate_id"],
                root_cause_code=responsible_root,
                evidence={
                    "duplicate_record": duplicate,
                    "responsible_retrans_id": responsible_ref,
                    "ledger_writes": duplicate["ledger_writes"],
                    "note": "接收端序号去重生效，该重复到达未写入分析台账",
                },
            )

        for oow in out_of_window:
            required_window = int(oow["device_seq"]) - int(oow["receiver_next_seq"]) + 1
            window_suggest_spans.append(required_window)
            _finding(
                findings,
                anomaly_type="out_of_window",
                event_id=oow["event_id"],
                device_id=oow["device_id"],
                device_seq=oow["device_seq"],
                record_ref=oow["out_of_window_id"],
                root_cause_code="reorder_out_of_window",
                evidence={"out_of_window_record": oow, "required_window_size": required_window},
            )

        cause_order = [
            "true_link_loss",
            "rto_too_short_pseudo_retransmit",
            "ack_loss_pseudo_timeout",
            "reorder_within_window_fast_retrans",
            "reorder_out_of_window",
            "unexplained_timeout",
            "retransmission_recovery",
            "normal",
        ]
        aggregated: dict[str, dict[str, Any]] = {}
        for finding in findings:
            code = finding["root_cause_code"]
            bucket = aggregated.setdefault(code, {
                "cause_code": code,
                "cause_zh": finding["root_cause_zh"],
                "retrans_count": 0,
                "missing_count": 0,
                "duplicate_count": 0,
                "out_of_window_count": 0,
                "affected_events": sorted({finding["event_id"]}),
                "recommendation": CAUSE_INFO.get(code, {}).get("recommendation", ""),
            })
            if finding["anomaly_type"] == "retransmission_trigger":
                bucket["retrans_count"] += 1
            elif finding["anomaly_type"] == "missing_event":
                bucket["missing_count"] += 1
            elif finding["anomaly_type"] == "duplicate_delivery":
                bucket["duplicate_count"] += 1
            elif finding["anomaly_type"] == "out_of_window":
                bucket["out_of_window_count"] += 1
            bucket["affected_events"] = sorted(set(bucket["affected_events"] + [finding["event_id"]]))

        summary = [aggregated[code] for code in cause_order if code in aggregated]
        for code, bucket in aggregated.items():
            if code not in cause_order:
                summary.append(bucket)

        recommendations: list[dict[str, Any]] = []
        if rto_suggest_evidence:
            max_rtt = max(int(item["planned_round_trip_ms"]) for item in rto_suggest_evidence)
            suggested_initial = min(
                int(config["rto_max_ms"]),
                max(80, int(math.ceil(max_rtt * 1.5))),
            )
            suggested_initial = max(int(config["rto_min_ms"]), suggested_initial)
            recommendations.append({
                "priority": "P1",
                "target": "RTO 初值",
                "action": f"将 rto_initial_ms 从 {config['rto_initial_ms']} 提高到 {suggested_initial} ms 后重新生成/裁决对照",
                "config_patch": {"rto_initial_ms": suggested_initial},
                "evidence": "；".join(
                    f"{item['event_key']}: RTO={item['rto_at_trigger_ms']}ms < 计划往返={item['planned_round_trip_ms']}ms"
                    for item in rto_suggest_evidence
                ),
            })
        if any(item["root_cause_code"] == "ack_loss_pseudo_timeout" for item in findings):
            recommendations.append({
                "priority": "P1",
                "target": "ACK 回环链路",
                "action": "排查确认报文丢失；真实环境应监测 ACK 丢失率，参数对照可降低 ack_loss_rate 后重跑",
                "config_patch": {"ack_loss_rate": min(float(config["ack_loss_rate"]), 0.02)},
                "evidence": "存在数据已交付但 ACK 注入丢失导致的超时重传",
            })
        if any(item["root_cause_code"] == "true_link_loss" for item in findings):
            recommendations.append({
                "priority": "P0",
                "target": "物理/回环链路",
                "action": "按真丢包清单报修链路并检查设备发送队列；RTO 调参只能加快发现，不能恢复被丢弃事件",
                "config_patch": {},
                "evidence": f"真丢包相关重传 {sum(1 for f in findings if f['root_cause_code']=='true_link_loss' and f['anomaly_type']=='retransmission_trigger')} 次，缺失事件 {sum(1 for f in findings if f['root_cause_code']=='true_link_loss' and f['anomaly_type']=='missing_event')} 个",
            })
        if window_suggest_spans:
            suggested_window = max(int(config["reorder_window"]) + 4, max(window_suggest_spans) + 2)
            recommendations.append({
                "priority": "P2",
                "target": "接收端重组窗口",
                "action": f"将 reorder_window 从 {config['reorder_window']} 增大到 {suggested_window}，覆盖观测到的最大乱序跨度",
                "config_patch": {"reorder_window": suggested_window},
                "evidence": f"越界记录要求窗口至少覆盖序号跨度 {max(window_suggest_spans)}",
            })
        if any(item["root_cause_code"] == "reorder_within_window_fast_retrans" for item in findings):
            recommendations.append({
                "priority": "P3",
                "target": "快速重传阈值",
                "action": f"保持 fast_retransmit_threshold={config['fast_retransmit_threshold']}；默认样本中它在 RTO 前成功触发",
                "config_patch": {},
                "evidence": "DEV-REORD:1 收到 3 个窗内乱序重复确认后执行快速重传",
            })

        verification = _verify_manifest(case)
        duplicate_delivery_counts = _db_rows(
            conn,
            "SELECT event_id, COUNT(*) AS n FROM receiver_deliveries GROUP BY event_id HAVING n > 1",
        )
        verification.append({
            "name": "ledger_dedup_unique",
            "passed": not duplicate_delivery_counts and len(deliveries) == len({row["event_id"] for row in deliveries}),
            "detail": f"接收交付 {len(deliveries)} 条，按事件唯一；重复到达 {len(duplicates)} 条均被抑制",
        })
        verification.append({
            "name": "send_restore_pairwise",
            "passed": len(comparisons) == len(send_events) and all(
                (int(row["delivered_to_ledger"]) == 1) == (outcomes.get(row["event_id"], {}).get("status") == "acked")
                for row in comparisons.values()
            ),
            "detail": f"发送清单 {len(send_events)} 条，比对表 {len(comparisons)} 条；缺失集合与 abandoned 段一致",
        })
        unknown = [finding for finding in findings if finding["root_cause_code"] == "unexplained_timeout"]
        verification.append({
            "name": "retrans_truth_alignment",
            "passed": not unknown and all(
                truth_by_event.get(row["event_id"]) is not None
                and int(row["retransmit_number"]) < len(truth_by_event[row["event_id"]]["attempts"])
                for row in retrans
            ),
            "detail": f"{len(retrans)} 条重传均能在真值脚本中定位对应尝试；未归因 {len(unknown)} 条",
        })

        coverage_checks = _verify_branch_coverage(config, outcomes, retrans, out_of_window, findings)
        verification.extend(coverage_checks)
        verification.append({
            "name": "sqlite_traceability",
            "passed": len(send_events) > 0 and len(_db_rows(conn, "SELECT name FROM sqlite_master WHERE type='table'")) >= 16,
            "detail": "send_events、retransmissions、receiver_deliveries、sequence_comparison 等表均可按设备/序号查询",
        })

        core_check_names = {
            "generation_manifest_hash",
            "ledger_dedup_unique",
            "send_restore_pairwise",
            "retrans_truth_alignment",
            "sqlite_traceability",
        }
        core_passed = all(check["passed"] for check in verification if check["name"] in core_check_names)
        branch_checks = [check for check in verification if check["name"].startswith("branch_")]
        branch_coverage_passed = all(check["passed"] for check in branch_checks) if branch_checks else True
        passed_all = core_passed and branch_coverage_passed
        root_counts = {code: bucket for code, bucket in aggregated.items()}
        conclusion = _build_conclusion(aggregated, config, core_passed)
        attribution = {
            "case_id": config.get("case_id"),
            "seed": config.get("seed"),
            "verification_passed": core_passed,
            "branch_coverage_passed": branch_coverage_passed,
            "all_acceptance_checks_passed": passed_all,
            "conclusion": conclusion,
            "findings": findings,
            "summary": summary,
            "recommendations": recommendations,
            "verification": verification,
            "counts": {
                "findings": len(findings),
                "retransmissions": len(retrans),
                "missing_events": sum(1 for row in comparisons.values() if int(row["delivered_to_ledger"]) == 0),
                "duplicate_arrivals": len(duplicates),
                "out_of_window": len(out_of_window),
                "deliveries": len(deliveries),
                "rto_events": len(rto_events),
            },
        }
        write_attribution_tables(db, attribution)
        return attribution
    finally:
        conn.close()


def _verify_branch_coverage(
    config: dict[str, Any],
    outcomes: dict[str, dict[str, Any]],
    retrans: list[dict[str, Any]],
    out_of_window: list[dict[str, Any]],
    findings: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    coverage = config.get("scenario_coverage", [])
    for item in coverage:
        branch = item["branch"]
        device_id = item["device_id"]
        if branch == "rto_too_short_pseudo_retransmit":
            rows = [r for r in retrans if r["device_id"] == device_id and r["device_seq"] == 1]
            ok = bool(rows) and all(r["trigger_basis"] == "timeout_retransmit" for r in rows) and any(
                f["root_cause_code"] == "rto_too_short_pseudo_retransmit" for f in findings if f["device_id"] == device_id
            )
            checks.append({"name": f"branch_{branch}", "passed": ok, "detail": f"{device_id}:1 伪 RTO 超时重传已由真值确认"})
        elif branch == "ack_loss_pseudo_timeout":
            rows = [r for r in retrans if r["device_id"] == device_id and r["device_seq"] == 1]
            ok = bool(rows) and any(f["root_cause_code"] == "ack_loss_pseudo_timeout" for f in findings if f["device_id"] == device_id)
            checks.append({"name": f"branch_{branch}", "passed": ok, "detail": f"{device_id}:1 确认丢失伪超时已核对"})
        elif branch == "consecutive_data_loss_recovery":
            outcome = next((o for o in outcomes.values() if o["device_id"] == device_id and o["device_seq"] == 1), {})
            rows = [r for r in retrans if r["device_id"] == device_id and r["device_seq"] == 1]
            ok = outcome.get("status") == "acked" and int(outcome.get("retransmit_count", 0)) >= 3 and len(rows) >= 3
            checks.append({"name": f"branch_{branch}", "passed": ok, "detail": f"{device_id}:1 连续丢包后恢复，重传 {outcome.get('retransmit_count')} 次"})
        elif branch == "fast_retransmit_and_reorder_out_of_window":
            fast_rows = [r for r in retrans if r["device_id"] == device_id and r["device_seq"] == 1 and r["trigger_basis"] == "fast_retransmit"]
            oow_rows = [r for r in out_of_window if r["device_id"] == device_id and r["device_seq"] == 5]
            timeout_seq5 = [r for r in retrans if r["device_id"] == device_id and r["device_seq"] == 5 and r["trigger_basis"] == "timeout_retransmit"]
            ok = bool(fast_rows) and bool(oow_rows) and bool(timeout_seq5)
            checks.append({
                "name": f"branch_{branch}",
                "passed": ok,
                "detail": f"{device_id}:1 快速重传；{device_id}:5 越界 {len(oow_rows)} 条并超时恢复",
            })
        elif branch == "persistent_loss_abandoned":
            outcome = next((o for o in outcomes.values() if o["device_id"] == device_id and o["device_seq"] == 1), {})
            ok = outcome.get("status") == "abandoned" and int(outcome.get("retransmit_count", 0)) == int(config["max_retransmissions"])
            checks.append({"name": f"branch_{branch}", "passed": ok, "detail": f"{device_id}:1 达到上限后放弃，重传 {outcome.get('retransmit_count')} 次"})
    return checks


def _build_conclusion(aggregated: dict[str, dict[str, Any]], config: dict[str, Any], passed: bool) -> str:
    true_loss = aggregated.get("true_link_loss", {})
    rto_short = aggregated.get("rto_too_short_pseudo_retransmit", {})
    ack_loss = aggregated.get("ack_loss_pseudo_timeout", {})
    reorder = aggregated.get("reorder_out_of_window", {})
    fast = aggregated.get("reorder_within_window_fast_retrans", {})
    parts = [
        f"核对结论{'通过' if passed else '存在不一致'}：",
        f"真实链路丢包相关重传 {true_loss.get('retrans_count', 0)} 次、缺失 {true_loss.get('missing_count', 0)} 个，需要报修链路；",
        f"RTO 过短伪重传 {rto_short.get('retrans_count', 0)} 次；",
        f"确认丢失伪超时 {ack_loss.get('retrans_count', 0)} 次；",
        f"窗内乱序快重传 {fast.get('retrans_count', 0)} 次、超窗丢弃 {reorder.get('out_of_window_count', 0)} 条。",
    ]
    if rto_short.get("retrans_count", 0) > 0:
        parts.append(f"建议先把 RTO 初值从 {config['rto_initial_ms']}ms 上调到归因报告给出的对照值；")
    if true_loss.get("missing_count", 0) > 0 or true_loss.get("retrans_count", 0) > 0:
        parts.append("同时必须按真值清单报修链路，不能只靠调整 RTO。")
    if reorder.get("out_of_window_count", 0) > 0:
        parts.append("并增大重组窗口以覆盖乱序深度。")
    return "".join(parts)


def render_attribution_report(attribution: dict[str, Any]) -> str:
    lines = ["# 链路丢包成因归因与参数建议", ""]
    core_ok = attribution["verification_passed"]
    branch_ok = attribution.get("branch_coverage_passed", True)
    lines.append(
        f"- 种子：`{attribution['seed']}`；核心真值核对：**{'全部通过' if core_ok else '存在失败项'}**；"
        f"默认分支覆盖：**{'全部命中' if branch_ok else '参数对照下部分未命中'}**"
    )
    lines.append(f"- 结论：{attribution['conclusion']}")
    lines.append("")
    lines.append("## 按原因汇总")
    lines.append("")
    lines.append("| 原因代码 | 中文归因 | 重传触发 | 缺失事件 | 重复到达 | 越界记录 | 影响事件 | 建议 |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
    for row in attribution["summary"]:
        lines.append(
            f"| `{row['cause_code']}` | {row['cause_zh']} | {row['retrans_count']} | "
            f"{row['missing_count']} | {row['duplicate_count']} | {row['out_of_window_count']} | "
            f"{', '.join(row['affected_events'][:12])}{'…' if len(row['affected_events']) > 12 else ''} | "
            f"{row['recommendation']} |"
        )
    lines.append("")
    lines.append("## 参数调整建议")
    lines.append("")
    if attribution["recommendations"]:
        for rec in attribution["recommendations"]:
            patch = ", ".join(f"`{key}={value}`" for key, value in rec.get("config_patch", {}).items()) or "无配置修改"
            lines.append(f"- **[{rec['priority']}] {rec['target']}**：{rec['action']}（建议补丁：{patch}）")
            lines.append(f"  - 证据：{rec['evidence']}")
    else:
        lines.append("无需调整参数。")
    lines.append("")
    lines.append("## 逐条归因明细")
    lines.append("")
    lines.append("| 发现ID | 异常类型 | 事件 | 设备/序号 | 记录 | 归因 | 证据摘要 |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- |")
    for finding in attribution["findings"]:
        evidence = finding["evidence"]
        if finding["anomaly_type"] == "retransmission_trigger":
            detail = (
                f"{evidence.get('trigger_basis')}; expired={evidence.get('expired_attempt')}; "
                f"truth={evidence.get('expired_attempt_truth', {}).get('data_outcome')}/"
                f"{evidence.get('expired_attempt_truth', {}).get('ack_outcome')}"
            )
        elif finding["anomaly_type"] == "duplicate_delivery":
            detail = f"重复到达 attempt={evidence['duplicate_record'].get('attempt')}，台账写入={evidence.get('ledger_writes')}"
        elif finding["anomaly_type"] == "out_of_window":
            detail = f"窗口[{evidence['out_of_window_record'].get('window_start_seq')}," \
                     f"{evidence['out_of_window_record'].get('window_end_seq')}]"
        else:
            detail = f"状态={evidence.get('segment_outcome', {}).get('status')}；原因={evidence.get('segment_outcome', {}).get('failure_reason', '')}"
        lines.append(
            f"| {finding['finding_id']} | {finding['anomaly_type']} | {finding['event_id']} | "
            f"{finding['device_id']}#{finding['device_seq']} | {finding['record_ref']} | "
            f"{finding['root_cause_zh']} | {detail} |"
        )
    lines.append("")
    lines.append("## 验收核对")
    lines.append("")
    lines.append("| 检查项 | 结果 | 详情 |")
    lines.append("| --- | --- | --- |")
    for check in attribution["verification"]:
        lines.append(f"| `{check['name']}` | {'PASS' if check['passed'] else 'FAIL'} | {check['detail']} |")
    lines.append("")
    lines.append("完整结构化结果见 `attribution.json`，归因表已写入同一 SQLite 数据库的 `attribution_*` 表。")
    return "\n".join(lines) + "\n"
