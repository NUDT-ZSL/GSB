"""版本化回收账目快照、增量重判与旧快照回读（IS-1..IS-4）。"""

import json
import os

from .constants import ERROR_INCREMENT_STABILITY, ValidationError
from .lsnutil import canonical_json_line, fingerprint_bytes


def scenario_file_fingerprints(scenario_dir):
    """对场景输入文件的原始字节取指纹，作为输入版本标识。"""
    fps = {}
    for name in sorted(os.listdir(scenario_dir)):
        if name.endswith(".json"):
            with open(os.path.join(scenario_dir, name), "rb") as handle:
                fps[name] = fingerprint_bytes(handle.read())
    return fps


def _core(entry):
    """IS-1 影响面口径：只比较判定结论与原因码，不比较证据内的位点数值。

    副本位点前进会改变全部命中段明细里的 hold_lsn，但只要结论与原因码
    不变，该段就不属于受影响段；新证据仍随新快照正文重写。
    """
    return {
        "segno": entry["segno"],
        "start_lsn": entry["start_lsn"],
        "end_lsn": entry["end_lsn"],
        "archived": entry["archived"],
        "decision": entry["decision"],
        "primary_reason": entry["primary_reason"],
        "primary_priority_ref": entry["primary_priority_ref"],
        "secondary_reasons": [item["reason"] for item in entry["secondary_reasons"]],
        "all_hit_reason_codes": [item["reason"] for item in entry["all_hit_reasons"]],
        "boundary_rules": entry["boundary_rules"],
        "applied_rules": entry["applied_rules"],
    }


def _decision_payload(entry):
    """IS-1 复算一致性校验口径，与 _core 保持一致（不含证据位点数值）。"""
    return _core(entry)


def _snapshot_dir(output_dir, version):
    return os.path.join(output_dir, version)


def _read_index(output_dir):
    index_path = os.path.join(output_dir, "index.json")
    if os.path.isfile(index_path):
        with open(index_path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    return {"current_version": None, "versions": []}


def _write_index(output_dir, index):
    with open(os.path.join(output_dir, "index.json"), "w", encoding="utf-8") as handle:
        json.dump(index, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")


def next_version(output_dir):
    index = _read_index(output_dir)
    return f"v{len(index['versions']) + 1:03d}", index


def _load_previous(output_dir, index):
    if not index["versions"]:
        return None
    prev_version = index["versions"][-1]["version"]
    prev_dir = _snapshot_dir(output_dir, prev_version)
    entries_path = os.path.join(prev_dir, "entries.jsonl")
    old_entries = {}
    old_lines = {}
    with open(entries_path, "rb") as handle:
        for line in handle:
            entry = json.loads(line.decode("utf-8"))
            old_entries[entry["segno"]] = entry
            old_lines[entry["segno"]] = line
    with open(os.path.join(prev_dir, "snapshot_header.json"), "r", encoding="utf-8") as handle:
        header = json.load(handle)
    return {
        "version": prev_version,
        "entries": old_entries,
        "lines": old_lines,
        "header": header,
    }


def _diff_entry(old_entry, new_entry):
    return {
        "segno": new_entry["segno"],
        "old_decision": old_entry["decision"],
        "new_decision": new_entry["decision"],
        "old_primary_reason": old_entry["primary_reason"],
        "new_primary_reason": new_entry["primary_reason"],
        "old_secondary_reasons": [item["reason"] for item in old_entry["secondary_reasons"]],
        "new_secondary_reasons": [item["reason"] for item in new_entry["secondary_reasons"]],
    }


def write_snapshot(output_dir, scenario_name, decision, coverage, input_fingerprints,
                   mode, created_at, index=None):
    """写出快照；mode=full 全量，mode=incremental 仅受影响段重算、其余字节复用。"""
    os.makedirs(output_dir, exist_ok=True)
    if index is None:
        index = _read_index(output_dir)
    version = f"v{len(index['versions']) + 1:03d}"
    snap_dir = _snapshot_dir(output_dir, version)
    os.makedirs(snap_dir, exist_ok=True)

    previous = _load_previous(output_dir, index) if mode == "incremental" else None
    new_entries = {entry["segno"]: entry for entry in decision["entries"]}

    affected = []
    reused = []
    byte_lines = []
    if previous is None:
        for segno in sorted(new_entries):
            byte_lines.append(canonical_json_line(new_entries[segno]))
    else:
        old_entries = previous["entries"]
        old_lines = previous["lines"]
        all_segnos = sorted(set(old_entries) | set(new_entries))
        stability_errors = []
        for segno in all_segnos:
            if segno not in old_entries:
                entry = new_entries[segno]
                affected.append(
                    {
                        "segno": segno,
                        "change": "added",
                        "old_decision": None,
                        "new_decision": entry["decision"],
                        "old_primary_reason": None,
                        "new_primary_reason": entry["primary_reason"],
                        "old_secondary_reasons": [],
                        "new_secondary_reasons": [item["reason"] for item in entry["secondary_reasons"]],
                    }
                )
                byte_lines.append(canonical_json_line(entry))
                continue
            if segno not in new_entries:
                old_entry = old_entries[segno]
                affected.append(
                    {
                        "segno": segno,
                        "change": "removed",
                        "old_decision": old_entry["decision"],
                        "new_decision": None,
                        "old_primary_reason": old_entry["primary_reason"],
                        "new_primary_reason": None,
                        "old_secondary_reasons": [item["reason"] for item in old_entry["secondary_reasons"]],
                        "new_secondary_reasons": [],
                    }
                )
                continue
            old_entry = old_entries[segno]
            new_entry = new_entries[segno]
            if _core(old_entry) == _core(new_entry):
                # IS-1/BR-3：未受影响段逐字节复用，并做复算一致性校验
                if canonical_json_line(_decision_payload(new_entry)) != canonical_json_line(
                    _decision_payload(old_entry)
                ):
                    stability_errors.append(
                        f"段 {segno} 核心一致但序列化字节不一致"
                    )
                reused.append(segno)
                byte_lines.append(old_lines[segno])
            else:
                diff = _diff_entry(old_entry, new_entry)
                diff["change"] = "updated"
                affected.append(diff)
                byte_lines.append(canonical_json_line(new_entry))
        if stability_errors:
            raise ValidationError(
                [{"code": ERROR_INCREMENT_STABILITY, "message": "; ".join(stability_errors)}]
            )

    entries_path = os.path.join(snap_dir, "entries.jsonl")
    with open(entries_path, "wb") as handle:
        for line in byte_lines:
            handle.write(line)

    changed_inputs = []
    if previous is not None:
        old_fps = previous["header"]["input_fingerprints"]
        for name in sorted(set(old_fps) | set(input_fingerprints)):
            if old_fps.get(name) != input_fingerprints.get(name):
                changed_inputs.append(name)

    header = {
        "snapshot_version": version,
        "scenario": scenario_name,
        "mode": mode,
        "created_at": created_at,
        "rulebook_version": "1.0",
        "input_fingerprints": input_fingerprints,
        "scenario_fingerprint": decision["scenario_fingerprint"],
        "safe_redo_lsn": decision["safe_redo_lsn"],
        "safe_redo_winner": decision["safe_redo_winner"],
        "safe_redo_contributors": decision["safe_redo_contributors"],
        "latest_checkpoint": decision["latest_checkpoint"],
        "replica_source_summary": decision["resolved_replicas"],
        "recovery_window_source": decision["cross_check"]["hold_traces"]["WINDOW_NOT_COVERED"],
        "earliest_truncatable_segno": decision["earliest_truncatable_segno"],
        "redo_owner_segment": decision["redo_owner_segment"],
        "reclaim_segnos": decision["reclaim_segnos"],
        "coverage_anomalies": {
            "chain_breaks": coverage["chain_breaks"],
            "lsn_holes": coverage["lsn_holes"],
            "order_swaps": coverage["order_swaps"],
        },
        "cross_check": {
            "matched": decision["cross_check"]["matched"],
            "universe_intervals": decision["cross_check"]["universe_intervals"],
            "hold_intervals": decision["cross_check"]["hold_intervals"],
            "reclaim_intervals": decision["cross_check"]["reclaim_intervals"],
        },
        "affected_segnos": [item["segno"] for item in affected],
        "reused_segnos": reused,
        "changed_inputs": changed_inputs,
    }
    with open(os.path.join(snap_dir, "snapshot_header.json"), "w", encoding="utf-8") as handle:
        json.dump(header, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")

    with open(os.path.join(snap_dir, "incremental_diff.json"), "w", encoding="utf-8") as handle:
        json.dump(
            {
                "snapshot_version": version,
                "mode": mode,
                "based_on": previous["version"] if previous else None,
                "changed_inputs": changed_inputs,
                "affected": affected,
                "reused_segnos": reused,
            },
            handle,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        handle.write("\n")

    index["current_version"] = version
    index.setdefault("scenario", scenario_name)
    index["versions"].append(
        {
            "version": version,
            "mode": mode,
            "created_at": created_at,
            "scenario_fingerprint": decision["scenario_fingerprint"],
            "input_fingerprints": input_fingerprints,
            "affected_segnos": [item["segno"] for item in affected],
        }
    )
    _write_index(output_dir, index)
    return version, header


def readback(output_dir, version, current_fingerprints):
    """IS-4：回读指定版本，标出依据旧位点的条目。"""
    snap_dir = _snapshot_dir(output_dir, version)
    with open(os.path.join(snap_dir, "snapshot_header.json"), "r", encoding="utf-8") as handle:
        header = json.load(handle)
    entry_marks = []
    with open(os.path.join(snap_dir, "entries.jsonl"), "rb") as handle:
        for line in handle:
            entry = json.loads(line.decode("utf-8"))
            basis = entry["basis_input_fingerprints"]
            drifted = sorted(
                name
                for name, fp in basis.items()
                if current_fingerprints.get(name) != fp
            )
            entry_marks.append(
                {
                    "segno": entry["segno"],
                    "decision": entry["decision"],
                    "primary_reason": entry["primary_reason"],
                    "basis_status": "basis_stale" if drifted else "basis_current",
                    "drifted_inputs": drifted,
                }
            )
    header_drifted = sorted(
        name
        for name, fp in header["input_fingerprints"].items()
        if current_fingerprints.get(name) != fp
    )
    return {
        "snapshot_version": version,
        "scenario": header["scenario"],
        "mode": header["mode"],
        "created_at": header["created_at"],
        "safe_redo_lsn": header["safe_redo_lsn"],
        "earliest_truncatable_segno": header["earliest_truncatable_segno"],
        "header_basis_status": "basis_stale" if header_drifted else "basis_current",
        "header_drifted_inputs": header_drifted,
        "entry_marks": entry_marks,
        "is_current_version": _read_index(output_dir)["current_version"] == version,
    }
