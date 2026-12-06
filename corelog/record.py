"""编录条目持久化与校验：E_RECORD 指出条目与字段；支持跨钻孔比较。"""

from __future__ import annotations

import json
import os

from .errors import RecordError

REQUIRED_FIELDS = [
    "entry_id",
    "borehole_id",
    "seed",
    "segments",
    "intervals",
    "scores",
    "inconsistent_regions",
    "stitch_record",
    "snapshot",
]
SCORE_FIELDS = ["interval_id", "score", "deviation_deg"]


def validate_entry(entry: dict) -> None:
    """校验编录条目：缺字段或缺失段区间数量与评分字段不一致时抛 E_RECORD。"""
    entry_id = entry.get("entry_id", "<unknown>")
    for field_name in REQUIRED_FIELDS:
        if field_name not in entry:
            raise RecordError(f"编录条目缺少字段 {field_name}", entry=entry_id, field=field_name)
    intervals = entry["intervals"]
    scores = entry["scores"]
    if len(intervals) != len(scores):
        raise RecordError(
            f"缺失段区间数量({len(intervals)})与评分数量({len(scores)})不一致",
            entry=entry_id,
            field="scores",
        )
    for idx, rec in enumerate(scores):
        for sf in SCORE_FIELDS:
            if sf not in rec:
                raise RecordError(
                    f"评分记录缺少字段 {sf}",
                    entry=entry_id,
                    field=f"scores[{idx}].{sf}",
                )


def save_entry(entry: dict, path: str) -> str:
    validate_entry(entry)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(entry, fh, ensure_ascii=False, indent=2)
    return path


def load_entry(path: str) -> dict:
    with open(path, encoding="utf-8") as fh:
        entry = json.load(fh)
    validate_entry(entry)
    return entry


def compare_entries(a: dict, b: dict) -> dict:
    """跨钻孔比较：区分实测岩芯段与生成补全段。"""
    validate_entry(a)
    validate_entry(b)

    def provenance(entry):
        measured = sum(1 for s in entry["segments"] if s["type"] == "measured")
        generated = sum(1 for s in entry["segments"] if s["type"] == "generated")
        generated += sum(1 for it in entry["intervals"] if it.get("type") == "generated")
        return measured, generated

    am, ag = provenance(a)
    bm, bg = provenance(b)
    return {
        "entries": [a["entry_id"], b["entry_id"]],
        "measured_segments": [am, bm],
        "generated_units": [ag, bg],
        "score_delta": [
            round(x["score"] - y["score"], 6)
            for x, y in zip(a["scores"], b["scores"])
        ]
        if len(a["scores"]) == len(b["scores"])
        else None,
    }
