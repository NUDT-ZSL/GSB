"""统一整理台账与逐字词对照记录的写入、读取与往返校验。"""
from __future__ import annotations

import csv
import json
from pathlib import Path

from . import paths

LEDGER_HEADER = [
    "录音文件", "字词序号", "句子序号", "转写字词", "转写字符区间",
    "规范词", "实际读法变体", "开始时刻s", "结束时刻s", "时长s",
    "对齐代价", "置信度", "对齐状态", "关键词类型", "关键词组",
    "低置信", "低置信原因", "录音真值引用", "人工标注引用", "现场备注",
]

REVIEW_HEADER = [
    "录音文件", "字词序号", "转写字词区间起", "转写字词区间止",
    "转写字词", "开始时刻s", "结束时刻s", "关键词组", "置信度",
    "判定原因", "所属文件路径",
]

ANCHOR_HEADER = [
    "录音文件", "字词序号", "关键词组", "转写字词", "实际读法变体",
    "开始时刻s", "结束时刻s", "置信度", "对齐代价",
]

REMARKS_HEADER = ["录音文件", "字词序号", "现场备注"]


def load_annotation_index() -> dict[tuple[str, int], dict]:
    """读取人工标注片段索引，返回 (音频文件名, token_index) -> 标注引用。"""
    index_path = paths.ANNOTATION_DIR / "index.json"
    mapping: dict[tuple[str, int], dict] = {}
    if not index_path.exists():
        return mapping
    index = json.loads(index_path.read_text(encoding="utf-8"))
    for frag in index.get("fragments", []):
        json_rel = Path(frag["json_file"])
        candidates = [paths.DATA_DIR / json_rel, paths.WORKDIR / json_rel]
        frag_path = next((p for p in candidates if p.exists()), candidates[0])
        data = json.loads(frag_path.read_text(encoding="utf-8"))
        for label in data.get("labels", []):
            key = (data["source_file"], int(label["token_index"]))
            mapping[key] = {
                "ref": f"{frag['json_file']}#{label['label_id']}",
                "fragment_id": data["fragment_id"],
                "label_id": label["label_id"],
                "start_s": label["start_s"],
                "end_s": label["end_s"],
                "spoken": label["spoken"],
                "conditions": label.get("conditions", []),
            }
    return mapping


def _truth_ref(stem: str, index: int) -> str:
    return f"data/truth/schedule.json#{stem}/token_{index:04d}"


def row_to_ledger(row: dict, file_name: str, annotation_ref: str,
                  note: str = "") -> dict:
    span = f"[{row['char_start']},{row['char_end']})"
    return {
        "录音文件": file_name,
        "字词序号": row["index"],
        "句子序号": row["sentence_id"],
        "转写字词": row["surface"],
        "转写字符区间": span,
        "规范词": row["canonical"],
        "实际读法变体": row["spoken_variant"],
        "开始时刻s": f"{row['start_s']:.3f}",
        "结束时刻s": f"{row['end_s']:.3f}",
        "时长s": f"{row['duration_s']:.3f}",
        "对齐代价": f"{row['cost']:.4f}",
        "置信度": f"{row['confidence']:.3f}",
        "对齐状态": row["status"],
        "关键词类型": row.get("keyword_type", ""),
        "关键词组": row.get("keyword_group", ""),
        "低置信": "是" if row["low_conf"] else "否",
        "低置信原因": "；".join(row.get("reasons", [])),
        "录音真值引用": _truth_ref(Path(file_name).stem, row["index"]),
        "人工标注引用": annotation_ref,
        "现场备注": note,
    }


def write_ledger(ledger_rows: list[dict]) -> None:
    paths.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    with open(paths.LEDGER_PATH, "w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=LEDGER_HEADER)
        writer.writeheader()
        writer.writerows(ledger_rows)


def write_records(records: list[dict]) -> None:
    with open(paths.RECORDS_PATH, "w", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")


def read_ledger() -> list[dict]:
    with open(paths.LEDGER_PATH, "r", encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def read_records() -> list[dict]:
    if not paths.RECORDS_PATH.exists():
        return []
    with open(paths.RECORDS_PATH, "r", encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def load_remarks() -> dict[tuple[str, int], str]:
    if not paths.REMARKS_PATH.exists():
        return {}
    out: dict[tuple[str, int], str] = {}
    with open(paths.REMARKS_PATH, "r", encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            out[(row["录音文件"], int(row["字词序号"]))] = row["现场备注"]
    return out


def upsert_remark(file_name: str, index: int, note: str) -> None:
    paths.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    remarks = load_remarks()
    remarks[(file_name, index)] = note
    with open(paths.REMARKS_PATH, "w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=REMARKS_HEADER)
        writer.writeheader()
        for (fname, idx), text in sorted(remarks.items()):
            writer.writerow({"录音文件": fname, "字词序号": idx, "现场备注": text})
    _apply_remarks_to_ledger(remarks)


def _apply_remarks_to_ledger(remarks: dict[tuple[str, int], str] | None = None) -> None:
    if not paths.LEDGER_PATH.exists():
        return
    remarks = remarks if remarks is not None else load_remarks()
    rows = read_ledger()
    for row in rows:
        key = (row["录音文件"], int(row["字词序号"]))
        row["现场备注"] = remarks.get(key, "")
    write_ledger(rows)


def write_review_list(review_rows: list[dict]) -> None:
    with open(paths.REVIEW_LIST_PATH, "w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=REVIEW_HEADER)
        writer.writeheader()
        writer.writerows(review_rows)


def write_anchors(anchor_rows: list[dict]) -> None:
    with open(paths.ANCHORS_PATH, "w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=ANCHOR_HEADER)
        writer.writeheader()
        writer.writerows(anchor_rows)


def verify_roundtrip(ledger_rows: list[dict], records: list[dict]) -> dict:
    """重新读取台账/对照记录，逐字段比对保存前结果。"""
    reloaded_ledger = read_ledger()
    reloaded_records = read_records()
    errors: list[str] = []
    if len(reloaded_ledger) != len(ledger_rows):
        errors.append(f"ledger row count {len(reloaded_ledger)} != {len(ledger_rows)}")
    if len(reloaded_records) != len(records):
        errors.append(f"records count {len(reloaded_records)} != {len(records)}")
    record_by_key = {(r["file"], int(r["index"])): r for r in reloaded_records}
    for expected, got in zip(ledger_rows, reloaded_ledger):
        key = (expected["录音文件"], int(expected["字词序号"]))
        for col in LEDGER_HEADER:
            if col == "现场备注":
                continue
            if col in ("开始时刻s", "结束时刻s", "时长s", "对齐代价", "置信度"):
                if abs(float(got[col]) - float(expected[col])) > 5e-4:
                    errors.append(f"{key} {col}: {got[col]} != {expected[col]}")
            elif str(got[col]) != str(expected[col]):
                errors.append(f"{key} {col}: {got[col]!r} != {expected[col]!r}")
        rec = record_by_key.get(key)
        if rec is None:
            errors.append(f"missing record {key}")
        else:
            for field in ("start_s", "end_s", "confidence", "cost", "low_conf",
                          "spoken_variant", "surface"):
                if rec.get(field) != _record_expected(expected, field):
                    errors.append(f"record {key} field {field} mismatch")
    result = {"ok": not errors, "n_rows": len(ledger_rows),
              "n_records": len(records), "errors": errors[:20]}
    paths.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    (paths.ROUNDTRIP_PATH).write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def _record_expected(ledger_row: dict, field: str):
    mapping = {"start_s": "开始时刻s", "end_s": "结束时刻s",
               "confidence": "置信度", "cost": "对齐代价"}
    if field in mapping:
        return round(float(ledger_row[mapping[field]]), 3 if field == "confidence"
                     else 4 if field == "cost" else 3)
    if field == "low_conf":
        return ledger_row["低置信"] == "是"
    return ledger_row.get("转写字词" if field == "surface" else "实际读法变体")
