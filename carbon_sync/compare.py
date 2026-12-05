"""待测实现 vs 独立参考状态机的逐事件比对（要求 8）。"""
from __future__ import annotations
from typing import Any, Dict, List, Optional


def sut_canonical(result: Dict[str, Any]) -> Dict[str, Any]:
    """把待测引擎完整结果规范化为与参考机 canonical 相同的比对视图。"""
    elections = []
    for election in result["elections"]:
        elections.append({
            "election_id": election["election_id"],
            "time": election["time"],
            "seq": election["seq"],
            "trigger_kind": election["trigger"]["kind"],
            "elected": election["elected"],
            "no_coordinator": election["no_coordinator"],
            "decision_basis": election["decision_basis"],
            "candidate_set": election["candidate_set"],
            "rounds": [
                {"level": round_record["level"],
                 "criterion": round_record["criterion"],
                 "survivors_after": round_record["survivors_after"]}
                for round_record in election["rounds"]
            ],
        })

    migrations = [{
        "election_id": row["election_id"],
        "time": row["time"],
        "seq": row["seq"],
        "order": row["order"],
        "shard": row["shard"],
        "old_node": row["old_node"],
        "new_node": row["new_node"],
        "position_before": row["position_before"],
        "position_after": row["position_after"],
        "resume_next_index": row["resume_next_index"],
        "confirm_method": row["confirm_method"],
        "outcome": row["outcome"],
    } for row in result["migrations"]]

    continuity = result["continuity"]
    loss = [{
        "shard": window["shard"],
        "index_start": window["index_start"],
        "index_end": window["index_end"],
        "start_time": window["start_time"],
        "end_time": window["end_time"],
        "related_election_id": window.get("related_election_id"),
    } for window in continuity["loss_windows"]]
    dups = [{
        "shard": item["shard"],
        "index_start": item["index_start"],
        "index_end": item["index_end"],
        "data_start_time": item["data_start_time"],
        "data_end_time": item["data_end_time"],
        "original_node": item["original_node"],
        "replay_node": item["replay_node"],
        "related_election_id": item.get("related_election_id"),
    } for item in continuity["duplicate_segments"]]

    loss.sort(key=lambda item: (item["shard"], item["index_start"], item["index_end"]))
    dups.sort(key=lambda item: (item["shard"], item["index_start"], item["index_end"]))
    migrations.sort(key=lambda row: (row["time"], row["seq"] if row["seq"] is not None else -1,
                                     row["order"], row["shard"]))
    elections.sort(key=lambda row: (row["time"], row["seq"] if row["seq"] is not None else -1,
                                     row["election_id"]))
    return {"elections": elections, "migrations": migrations,
            "continuity": {"loss_windows": loss, "duplicate_segments": dups}}


def _first_diff(sut_value: Any, ref_value: Any, path: str,
                event_seq: Optional[int], component: str) -> Optional[Dict[str, Any]]:
    if sut_value != ref_value:
        return {
            "event_seq": event_seq,
            "component": component,
            "field": path,
            "sut_value": sut_value,
            "reference_value": ref_value,
        }
    return None


def compare_views(sut_view: Dict[str, Any], ref_view: Dict[str, Any]) -> Dict[str, Any]:
    """逐组件比对，返回比对报告（含首个分歧事件序号与双方取值）。"""
    divergences: List[Dict[str, Any]] = []

    sut_elections = sut_view["elections"]
    ref_elections = ref_view["elections"]
    election_fields = ("election_id", "time", "seq", "trigger_kind", "elected",
                       "no_coordinator", "decision_basis", "candidate_set", "rounds")
    for index in range(max(len(sut_elections), len(ref_elections))):
        sut_election = sut_elections[index] if index < len(sut_elections) else None
        ref_election = ref_elections[index] if index < len(ref_elections) else None
        event_seq = (sut_election or ref_election or {}).get("seq")
        if sut_election is None or ref_election is None:
            divergences.append({
                "event_seq": event_seq, "component": "election",
                "field": "election_count",
                "sut_value": len(sut_elections),
                "reference_value": len(ref_elections)})
            break
        for field in election_fields:
            diff = _first_diff(sut_election.get(field), ref_election.get(field),
                               "election[%d].%s" % (index + 1, field),
                               event_seq, "election")
            if diff:
                divergences.append(diff)
                break
        if divergences and divergences[-1]["component"] == "election":
            break

    sut_migrations = sut_view["migrations"]
    ref_migrations = ref_view["migrations"]
    migration_fields = ("election_id", "time", "seq", "order", "shard", "old_node",
                        "new_node", "position_before", "position_after",
                        "resume_next_index", "confirm_method", "outcome")
    for index in range(max(len(sut_migrations), len(ref_migrations))):
        sut_row = sut_migrations[index] if index < len(sut_migrations) else None
        ref_row = ref_migrations[index] if index < len(ref_migrations) else None
        event_seq = (sut_row or ref_row or {}).get("seq")
        if sut_row is None or ref_row is None:
            divergences.append({
                "event_seq": event_seq, "component": "migration",
                "field": "migration_count",
                "sut_value": len(sut_migrations),
                "reference_value": len(ref_migrations)})
            break
        for field in migration_fields:
            diff = _first_diff(sut_row.get(field), ref_row.get(field),
                               "migration[%d].%s" % (index + 1, field),
                               event_seq, "migration")
            if diff:
                divergences.append(diff)
                break
        if divergences and divergences[-1]["component"] == "migration":
            break

    sut_cont = sut_view["continuity"]
    ref_cont = ref_view["continuity"]
    for kind in ("loss_windows", "duplicate_segments"):
        sut_items = sut_cont.get(kind, [])
        ref_items = ref_cont.get(kind, [])
        item_fields = ("shard", "index_start", "index_end", "start_time", "end_time",
                       "data_start_time", "data_end_time", "original_node",
                       "replay_node", "related_election_id")
        for index in range(max(len(sut_items), len(ref_items))):
            sut_item = sut_items[index] if index < len(sut_items) else None
            ref_item = ref_items[index] if index < len(ref_items) else None
            event_seq = None
            if sut_item is None or ref_item is None:
                divergences.append({
                    "event_seq": event_seq, "component": "continuity:%s" % kind,
                    "field": "count",
                    "sut_value": len(sut_items), "reference_value": len(ref_items)})
                break
            for field in item_fields:
                if field not in sut_item and field not in ref_item:
                    continue
                diff = _first_diff(sut_item.get(field), ref_item.get(field),
                                   "%s[%d].%s" % (kind, index + 1, field),
                                   event_seq, "continuity:%s" % kind)
                if diff:
                    divergences.append(diff)
                    break
            if divergences and divergences[-1]["component"].startswith("continuity"):
                break
        if divergences and divergences[-1]["component"].startswith("continuity"):
            break

    first_divergence = divergences[0] if divergences else None
    return {
        "status": "match" if not divergences else "mismatch",
        "checked_components": ["election_trigger", "elected_node", "migration_table",
                               "continuity_conclusion"],
        "counts": {
            "sut_elections": len(sut_elections),
            "reference_elections": len(ref_elections),
            "sut_migrations": len(sut_migrations),
            "reference_migrations": len(ref_migrations),
            "sut_loss_windows": len(sut_cont.get("loss_windows", [])),
            "reference_loss_windows": len(ref_cont.get("loss_windows", [])),
            "sut_duplicate_segments": len(sut_cont.get("duplicate_segments", [])),
            "reference_duplicate_segments": len(ref_cont.get("duplicate_segments", [])),
        },
        "divergence_count": len(divergences),
        "first_divergence": first_divergence,
        "all_divergences": divergences[:20],
    }


def compare_run(sut_result: Dict[str, Any], ref_output: Dict[str, Any]) -> Dict[str, Any]:
    sut_view = sut_canonical(sut_result)
    ref_view = ref_output["canonical"]
    report = compare_views(sut_view, ref_view)
    report["sut_canonical"] = sut_view
    report["reference_canonical"] = ref_view
    return report
