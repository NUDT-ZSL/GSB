"""判定引擎：最小安全重做位点、逐段归因（AR-1）与 CC-1 区间集合对照。"""

from .constants import (
    DECISION_RECLAIM,
    DECISION_RETAIN,
    ERROR_CROSS_CHECK,
    REASON_ARCHIVE_MISSING,
    REASON_CHECKPOINT_REDO,
    REASON_PRIORITY,
    REASON_REPLICA_LAG,
    REASON_WINDOW_NOT_COVERED,
    REPLICA_RULE_EXCLUDED,
    REPLICA_RULE_REPLAY,
    REPLICA_RULE_SLOT,
    REPLICA_RULE_SLOT_FLOOR,
    RP_EXCLUDED,
    RP_PARTICIPATING,
    ValidationError,
)
from .intervals import IntervalSet
from .lsnutil import fingerprint


def resolve_replicas(replicas, earliest_start):
    """按 RP-1..RP-4 决定每只副本是否参与最小值及其保留位点。"""
    resolved = []
    for replica in replicas:
        replay = replica["replay_lsn"]
        if replay is not None:
            resolved.append(
                {
                    "name": replica["name"],
                    "status": RP_PARTICIPATING,
                    "rule": REPLICA_RULE_REPLAY,
                    "hold_lsn": replay,
                    "replay_lsn": replay,
                    "active_slot": replica["active_slot"],
                    "restart_lsn": replica["restart_lsn"],
                }
            )
            continue
        if replica["active_slot"]:
            if replica["restart_lsn"] is not None:
                resolved.append(
                    {
                        "name": replica["name"],
                        "status": RP_PARTICIPATING,
                        "rule": REPLICA_RULE_SLOT,
                        "hold_lsn": replica["restart_lsn"],
                        "replay_lsn": None,
                        "active_slot": True,
                        "restart_lsn": replica["restart_lsn"],
                    }
                )
            else:
                resolved.append(
                    {
                        "name": replica["name"],
                        "status": RP_PARTICIPATING,
                        "rule": REPLICA_RULE_SLOT_FLOOR,
                        "hold_lsn": earliest_start,
                        "replay_lsn": None,
                        "active_slot": True,
                        "restart_lsn": None,
                    }
                )
        else:
            resolved.append(
                {
                    "name": replica["name"],
                    "status": RP_EXCLUDED,
                    "rule": REPLICA_RULE_EXCLUDED,
                    "hold_lsn": None,
                    "replay_lsn": None,
                    "active_slot": False,
                    "restart_lsn": replica["restart_lsn"],
                }
            )
    return resolved


def compute_safe_redo(checkpoints, resolved_replicas, window):
    """计算 M = min(检查点 redo, 参与副本保留位点, 恢复窗口下界)。"""
    latest_checkpoint = max(checkpoints, key=lambda item: item["checkpoint_lsn"])
    contributors = [
        {
            "kind": "checkpoint",
            "name": f"checkpoint@seg{latest_checkpoint['segment']}",
            "lsn": latest_checkpoint["checkpoint_lsn"],
        },
        {
            "kind": "recovery_window",
            "name": "window_lower_bound",
            "lsn": window["window_lower_lsn"],
        },
    ]
    for replica in resolved_replicas:
        if replica["status"] == RP_PARTICIPATING:
            contributors.append(
                {
                    "kind": "replica",
                    "name": replica["name"],
                    "lsn": replica["hold_lsn"],
                    "rule": replica["rule"],
                }
            )

    # 确定性平局：按 (lsn, 来源类别顺序, 名称) 选择，保证同点重复判定稳定
    kind_rank = {"checkpoint": 0, "recovery_window": 1, "replica": 2}
    winner = min(
        contributors,
        key=lambda item: (item["lsn"], kind_rank[item["kind"]], item["name"]),
    )
    safe_redo = winner["lsn"]
    return safe_redo, latest_checkpoint, contributors, winner


def _boundary_rules(seg, safe_redo, latest_checkpoint):
    rules = []
    if safe_redo == seg["start_lsn"]:
        rules.append("BR-1a")
    if (
        latest_checkpoint["checkpoint_lsn"] == seg["start_lsn"]
        and latest_checkpoint["segment"] == seg["segno"]
    ):
        rules.append("BR-2")
    return rules


def evaluate_segments(segments, resolved_replicas, window, latest_checkpoint, safe_redo, input_fingerprints):
    """逐段判定（AR-1 唯一主原因 + 次级原因清单）。"""
    entries = []
    participating = [item for item in resolved_replicas if item["status"] == RP_PARTICIPATING]
    for seg in sorted(segments, key=lambda item: item["segno"]):
        hits = {}
        detail = {}

        if not seg["archived"]:
            hits[REASON_ARCHIVE_MISSING] = "AR-1.1"
            detail[REASON_ARCHIVE_MISSING] = {"archived": False}

        replica_evidence = []
        for replica in participating:
            # BR-4：hold_lsn == end_lsn 不算越过，段仍被该副本挡住
            if replica["hold_lsn"] <= seg["end_lsn"]:
                replica_evidence.append(
                    {
                        "replica": replica["name"],
                        "rule": replica["rule"],
                        "hold_lsn": replica["hold_lsn"],
                    }
                )
        if replica_evidence:
            hits[REASON_REPLICA_LAG] = "AR-1.2"
            detail[REASON_REPLICA_LAG] = {
                "blocked_by": replica_evidence,
                "boundary_rule": "BR-4",
            }

        # BR-5：window == end_lsn 时窗口未覆盖段末尾
        if window["window_lower_lsn"] <= seg["end_lsn"]:
            hits[REASON_WINDOW_NOT_COVERED] = "AR-1.3"
            detail[REASON_WINDOW_NOT_COVERED] = {
                "window_lower_lsn": window["window_lower_lsn"],
                "boundary_rule": "BR-5",
            }

        if latest_checkpoint["checkpoint_lsn"] <= seg["end_lsn"]:
            hits[REASON_CHECKPOINT_REDO] = "AR-1.4"
            detail[REASON_CHECKPOINT_REDO] = {
                "checkpoint_lsn": latest_checkpoint["checkpoint_lsn"],
                "checkpoint_segment": latest_checkpoint["segment"],
            }

        ordered_hits = [reason for reason in REASON_PRIORITY if reason in hits]
        boundary = _boundary_rules(seg, safe_redo, latest_checkpoint)
        if not ordered_hits:
            decision = DECISION_RECLAIM
            primary = None
            secondary = []
            applied_rules = ["BR-1"]
        else:
            decision = DECISION_RETAIN
            primary = ordered_hits[0]
            secondary = [
                {
                    "reason": reason,
                    "priority_ref": hits[reason],
                    "detail": detail[reason],
                }
                for reason in ordered_hits[1:]
            ]
            applied_rules = [hits[primary], "BR-1"] + boundary
            if primary == REASON_REPLICA_LAG:
                applied_rules.append("BR-4")
            if primary == REASON_WINDOW_NOT_COVERED:
                applied_rules.append("BR-5")

        entries.append(
            {
                "segno": seg["segno"],
                "start_lsn": seg["start_lsn"],
                "end_lsn": seg["end_lsn"],
                "archived": seg["archived"],
                "decision": decision,
                "primary_reason": primary,
                "primary_priority_ref": hits[primary] if primary else None,
                "secondary_reasons": secondary,
                "all_hit_reasons": [
                    {
                        "reason": reason,
                        "priority_ref": hits[reason],
                        "detail": detail[reason],
                    }
                    for reason in ordered_hits
                ],
                "boundary_rules": boundary,
                "applied_rules": applied_rules,
                "basis_input_fingerprints": dict(input_fingerprints),
            }
        )
    return entries


def cross_check(segments, resolved_replicas, window, latest_checkpoint, entries):
    """CC-1：独立按 LSN 区间集合运算核对可回收/保留集合。"""
    universe = IntervalSet()
    for seg in segments:
        universe.add(seg["start_lsn"], seg["end_lsn"])

    hold_set = IntervalSet()
    hold_traces = {
        REASON_ARCHIVE_MISSING: [],
        REASON_REPLICA_LAG: [],
        REASON_WINDOW_NOT_COVERED: [],
        REASON_CHECKPOINT_REDO: [],
    }

    for seg in segments:
        if not seg["archived"]:
            hold_set.add(seg["start_lsn"], seg["end_lsn"])
            hold_traces[REASON_ARCHIVE_MISSING].append(
                {"segno": seg["segno"], "interval": [seg["start_lsn"], seg["end_lsn"]]}
            )

    for replica in resolved_replicas:
        if replica["status"] != RP_PARTICIPATING:
            continue
        tail = IntervalSet([(replica["hold_lsn"], None)]).clip(universe)
        hold_set = hold_set.union(tail)
        hold_traces[REASON_REPLICA_LAG].append(
            {
                "replica": replica["name"],
                "rule": replica["rule"],
                "hold_lsn": replica["hold_lsn"],
                "tail_intervals": tail.intervals,
            }
        )

    window_tail = IntervalSet(
        [(window["window_lower_lsn"], None)]
    ).clip(universe)
    hold_set = hold_set.union(window_tail)
    hold_traces[REASON_WINDOW_NOT_COVERED].append(
        {
            "window_lower_lsn": window["window_lower_lsn"],
            "tail_intervals": window_tail.intervals,
            "boundary_rule": "BR-5",
        }
    )

    checkpoint_tail = IntervalSet(
        [(latest_checkpoint["checkpoint_lsn"], None)]
    ).clip(universe)
    hold_set = hold_set.union(checkpoint_tail)
    hold_traces[REASON_CHECKPOINT_REDO].append(
        {
            "checkpoint_lsn": latest_checkpoint["checkpoint_lsn"],
            "checkpoint_segment": latest_checkpoint["segment"],
            "tail_intervals": checkpoint_tail.intervals,
        }
    )

    reclaim_set = universe.subtract(hold_set)
    hold_flags = hold_set.as_segment_flags(segments)
    reclaim_flags = reclaim_set.as_segment_flags(segments)

    mismatches = []
    for entry in entries:
        engine_reclaim = entry["decision"] == DECISION_RECLAIM
        set_reclaim = reclaim_flags[entry["segno"]] and not hold_flags[entry["segno"]]
        if engine_reclaim != set_reclaim:
            mismatches.append(
                {
                    "segno": entry["segno"],
                    "engine_decision": entry["decision"],
                    "set_hold": hold_flags[entry["segno"]],
                    "set_reclaim": reclaim_flags[entry["segno"]],
                }
            )
    if mismatches:
        raise ValidationError(
            [
                {
                    "code": ERROR_CROSS_CHECK,
                    "message": f"CC-2 区间集合对照不一致: {mismatches}",
                }
            ]
        )

    return {
        "universe_intervals": universe.intervals,
        "hold_intervals": hold_set.intervals,
        "reclaim_intervals": reclaim_set.intervals,
        "hold_traces": hold_traces,
        "segment_hold_flags": hold_flags,
        "segment_reclaim_flags": reclaim_flags,
        "matched": True,
    }


def decide(scenario, raw_text_fingerprints):
    """完整判定流程，返回可直接序列化的判定结果。"""
    segments = scenario["segments"]
    earliest_start = min(seg["start_lsn"] for seg in segments)
    resolved_replicas = resolve_replicas(scenario["replicas"], earliest_start)
    safe_redo, latest_checkpoint, contributors, winner = compute_safe_redo(
        scenario["checkpoints"], resolved_replicas, scenario["window"]
    )

    entries = evaluate_segments(
        segments,
        resolved_replicas,
        scenario["window"],
        latest_checkpoint,
        safe_redo,
        raw_text_fingerprints,
    )
    cross = cross_check(
        segments, resolved_replicas, scenario["window"], latest_checkpoint, entries
    )

    reclaim_segnos = [
        entry["segno"] for entry in entries if entry["decision"] == DECISION_RECLAIM
    ]
    earliest_trunc = min(reclaim_segnos) if reclaim_segnos else None
    redo_segment = next(
        (
            seg["segno"]
            for seg in segments
            if seg["start_lsn"] <= safe_redo <= seg["end_lsn"]
        ),
        None,
    )

    return {
        "safe_redo_lsn": safe_redo,
        "safe_redo_winner": winner,
        "safe_redo_contributors": contributors,
        "latest_checkpoint": latest_checkpoint,
        "resolved_replicas": resolved_replicas,
        "entries": entries,
        "reclaim_segnos": reclaim_segnos,
        "earliest_truncatable_segno": earliest_trunc,
        "redo_owner_segment": redo_segment,
        "cross_check": cross,
        "scenario_fingerprint": fingerprint(
            {
                "segments": segments,
                "checkpoints": scenario["checkpoints"],
                "replicas": scenario["replicas"],
                "window": scenario["window"],
            }
        ),
    }
