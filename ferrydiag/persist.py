"""本地快照/归因持久化、轮次管理与跨轮版本差异。"""

import hashlib
import json
from pathlib import Path

from .model import SCHEMA_VERSION_DIFF


def canonical_json(obj):
    return json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def write_json(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(canonical_json(obj), encoding="utf-8")
    return path


def write_text(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def sha256_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def list_rounds(rounds_dir):
    rounds_dir = Path(rounds_dir)
    if not rounds_dir.exists():
        return []
    return sorted(
        p for p in rounds_dir.glob("round_*")
        if p.is_dir() and (p / "round_manifest.json").exists()
    )


def next_round_dir(rounds_dir):
    rounds = list_rounds(rounds_dir)
    max_no = 0
    for round_dir in rounds:
        try:
            max_no = max(max_no, int(round_dir.name.split("_")[1]))
        except (IndexError, ValueError):
            continue
    round_id = f"round_{max_no + 1:04d}"
    return Path(rounds_dir) / round_id, round_id, rounds


def sequence_map(snapshots):
    """把快照整理为 {(tick_index, event_seq, entity_id): sequence}。"""
    mapping = {}
    for tick in snapshots["ticks"]:
        for entity_id, entity in tick["entities"].items():
            mapping[(tick["tick_index"], tick.get("event_seq"), entity_id)] = list(
                entity["sequence"]
            )
    return mapping


def diff_versions(previous_round_dir, current_round_id, current_snapshots,
                  current_sha256):
    prev_path = Path(previous_round_dir)
    prev_snapshots = json.loads((prev_path / "snapshots.json").read_text(encoding="utf-8"))
    prev_manifest = json.loads((prev_path / "round_manifest.json").read_text(encoding="utf-8"))
    prev_round_id = prev_manifest["round_id"]
    prev_sha = prev_manifest.get("content_sha256")

    prev_map = sequence_map(prev_snapshots)
    curr_map = sequence_map(current_snapshots)

    changed_by_entity = {}
    all_keys = sorted(set(prev_map) | set(curr_map))
    for key in all_keys:
        tick_index, event_seq, entity_id = key
        if prev_map.get(key) != curr_map.get(key):
            item = changed_by_entity.setdefault(entity_id, {
                "entity_id": entity_id,
                "changed_tick_indexes": [],
                "changed_event_seqs": [],
                "tick_changes": [],
            })
            item["changed_tick_indexes"].append(tick_index)
            if event_seq is not None:
                item["changed_event_seqs"].append(event_seq)
            item["tick_changes"].append({
                "tick_index": tick_index,
                "event_seq": event_seq,
                "previous_sequence": prev_map.get(key, []),
                "current_sequence": curr_map.get(key, []),
            })

    changed_entities = sorted(changed_by_entity.values(), key=lambda item: item["entity_id"])
    return {
        "schema": SCHEMA_VERSION_DIFF,
        "status": "compared",
        "previous_round": prev_round_id,
        "current_round": current_round_id,
        "previous_sha256": prev_sha,
        "current_sha256": current_sha256,
        "changed": bool(changed_entities),
        "changed_entity_count": len(changed_entities),
        "changed_entities": changed_entities,
    }


def no_previous_diff(current_round_id, current_sha256):
    return {
        "schema": SCHEMA_VERSION_DIFF,
        "status": "no_previous",
        "previous_round": None,
        "current_round": current_round_id,
        "previous_sha256": None,
        "current_sha256": current_sha256,
        "changed": False,
        "changed_entity_count": 0,
        "changed_entities": [],
    }
