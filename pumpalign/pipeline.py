"""把逐文件对齐部件汇总为统一台账、对照记录、复核清单与可靠锚点。"""
from __future__ import annotations

import json

from . import paths, store


def load_manifest() -> dict:
    return json.loads(paths.MANIFEST_PATH.read_text(encoding="utf-8"))


def load_parts() -> list[dict]:
    manifest = load_manifest()
    order = [f["stem"] for f in manifest["files"]]
    parts_by_stem = {}
    for part_path in paths.PART_DIR.glob("*.json"):
        part = json.loads(part_path.read_text(encoding="utf-8"))
        parts_by_stem[part["stem"]] = part
    parts = []
    for stem in order:
        if stem in parts_by_stem:
            parts.append(parts_by_stem[stem])
    for stem, part in sorted(parts_by_stem.items()):
        if stem not in order:
            parts.append(part)
    return parts


def aggregate() -> dict:
    paths.ensure_dirs()
    parts = load_parts()
    annotation_index = store.load_annotation_index()
    remarks = store.load_remarks()

    ledger_rows: list[dict] = []
    records: list[dict] = []
    review_rows: list[dict] = []
    anchor_rows: list[dict] = []
    tokenization_check = {"files": []}
    total_rows = 0

    for part in parts:
        stem = part["stem"]
        file_name = f"{stem}.wav"
        coverage = part.get("coverage_check", {})
        tokenization_check["files"].append({
            "stem": stem,
            "tokens": len(part["rows"]),
            "content_chars": coverage.get("content_chars"),
            "covered_chars": coverage.get("covered_chars"),
            "complete": coverage.get("complete", True),
            "spans_ordered_non_overlapping": coverage.get(
                "spans_ordered_non_overlapping", True),
            "perf": part.get("perf", {}),
        })
        for row in part["rows"]:
            key = (file_name, int(row["index"]))
            ann = annotation_index.get(key)
            ann_ref = ann["ref"] if ann else ""
            note = remarks.get(key, "")
            ledger = store.row_to_ledger(row, file_name, ann_ref, note)
            ledger_rows.append(ledger)
            record = dict(row)
            record.update({
                "file": file_name,
                "stem": stem,
                "annotation_ref": ann_ref,
                "annotation": ann or None,
                "field_note": note,
            })
            records.append(record)
            total_rows += 1

            if row["low_conf"] or row["status"] == "failed":
                reason = "；".join(row.get("reasons", [])) or "低置信"
                if row["status"] == "failed":
                    reason = "对齐失败；" + reason
                review_rows.append({
                    "录音文件": file_name,
                    "字词序号": row["index"],
                    "转写字词区间起": row["index"],
                    "转写字词区间止": row["index"],
                    "转写字词": row["surface"],
                    "开始时刻s": f"{row['start_s']:.3f}",
                    "结束时刻s": f"{row['end_s']:.3f}",
                    "关键词组": row.get("keyword_group", ""),
                    "置信度": f"{row['confidence']:.3f}",
                    "判定原因": reason,
                    "所属文件路径": f"data/audio/{file_name}",
                })
            if row["is_keyword"] and not row["low_conf"] and row["status"] == "ok":
                anchor_rows.append({
                    "录音文件": file_name,
                    "字词序号": row["index"],
                    "关键词组": row.get("keyword_group", ""),
                    "转写字词": row["surface"],
                    "实际读法变体": row["spoken_variant"],
                    "开始时刻s": f"{row['start_s']:.3f}",
                    "结束时刻s": f"{row['end_s']:.3f}",
                    "置信度": f"{row['confidence']:.3f}",
                    "对齐代价": f"{row['cost']:.4f}",
                })

    store.write_ledger(ledger_rows)
    store.write_records(records)
    store.write_review_list(review_rows)
    store.write_anchors(anchor_rows)
    store._apply_remarks_to_ledger(remarks)
    roundtrip = store.verify_roundtrip(ledger_rows, records)

    tokenization_check["total_tokens"] = total_rows
    tokenization_check["all_complete"] = all(
        f["complete"] and f["spans_ordered_non_overlapping"] for f in tokenization_check["files"])
    paths.TOKENIZATION_PATH.write_text(
        json.dumps(tokenization_check, ensure_ascii=False, indent=2), encoding="utf-8")

    return {
        "n_files": len(parts),
        "n_rows": total_rows,
        "n_review": len(review_rows),
        "n_anchors": len(anchor_rows),
        "roundtrip": roundtrip,
        "tokenization": tokenization_check,
    }
