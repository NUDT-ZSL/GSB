"""解码、比对与投票结果的确定性 JSON 持久化与按批次回看。"""

import json
import os

from .errors import E_OUTPUT_INVALID, E_RECORD_NOT_FOUND, InkjetQCError


def _write_json(path, payload):
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)


def save_run(output_dir, seed, frame_records, voting_result, comparison_result=None):
    if not isinstance(output_dir, str) or not output_dir:
        raise InkjetQCError(E_OUTPUT_INVALID, "输出目录必须是非空字符串路径")
    os.makedirs(output_dir, exist_ok=True)
    payload = {
        "seed": seed,
        "frame_count": len(frame_records),
        "frames": frame_records,
        "voting": voting_result,
        "comparison": comparison_result,
    }
    run_path = os.path.join(output_dir, "run_report.json")
    _write_json(run_path, payload)

    index = []
    for frame in frame_records:
        for line in frame["lines"]:
            for character in line["decoded"]["characters"]:
                index.append(
                    {
                        "batch_id": frame["batch_id"],
                        "frame_index": frame["frame_index"],
                        "line_key": line["line_key"],
                        "char_index": character["char_index"],
                        "char": character["char"],
                        "confidence": character["confidence"],
                        "second_choice": character["second_choice"],
                        "low_confidence": character["low_confidence"],
                        "original_position": character.get("original_position"),
                        "comparison_type": _comparison_type(comparison_result, line["line_key"], character),
                    }
                )
    _write_json(os.path.join(output_dir, "character_index.json"), {"records": index})
    return run_path


def _comparison_type(comparison_result, line_key, character):
    if comparison_result is None:
        return None
    field_key = "batch_result" if line_key == "line_0" else None
    if field_key is None:
        return None
    for difference in comparison_result[field_key]["differences"]:
        if difference["decoded_char_index"] == character["char_index"]:
            return difference["type"]
    return "match"


def load_run(output_dir):
    path = os.path.join(output_dir, "run_report.json")
    if not os.path.isfile(path):
        raise InkjetQCError(E_RECORD_NOT_FOUND, f"未找到运行报告 {path}")
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def query_character(output_dir, batch_id, char_index=None, line_key="line_0"):
    index_path = os.path.join(output_dir, "character_index.json")
    if not os.path.isfile(index_path):
        raise InkjetQCError(E_RECORD_NOT_FOUND, f"未找到字符索引 {index_path}")
    with open(index_path, "r", encoding="utf-8") as handle:
        records = json.load(handle)["records"]
    matched = [
        record
        for record in records
        if record["batch_id"] == batch_id
        and record["line_key"] == line_key
        and (char_index is None or record["char_index"] == char_index)
    ]
    if not matched:
        raise InkjetQCError(
            E_RECORD_NOT_FOUND,
            f"批次 {batch_id!r} 行 {line_key} 字符序号 {char_index} 无回看记录",
        )
    return matched
