"""Persist engineer-reviewed grade/type adjustments on the review list."""

import os

from .mask_utils import atomic_write_json, ensure_dir, read_json


VALID_GRADES = {"normal", "minor", "major", "critical"}
VALID_TYPES = {"independent_pit", "cluster", "spall_confusion"}


def apply_review_overrides(output_root, overrides):
    results_root = os.path.join(output_root, "results")
    review_path = os.path.join(results_root, "review_list.json")
    review_payload = read_json(review_path)
    entries_by_id = {
        entry["instance_id"]: entry for entry in review_payload["entries"]
    }
    applied = []
    errors = []
    for instance_id, adjustment in overrides.items():
        entry = entries_by_id.get(instance_id)
        if entry is None:
            errors.append("复核清单中不存在实例: %s" % instance_id)
            continue
        grade = adjustment.get("grade")
        instance_type = adjustment.get("type")
        if grade is not None and grade not in VALID_GRADES:
            errors.append("%s 的等级无效: %s" % (instance_id, grade))
            continue
        if instance_type is not None and instance_type not in VALID_TYPES:
            errors.append("%s 的类型无效: %s" % (instance_id, instance_type))
            continue
        entry["manual_override"] = {
            "grade": grade,
            "type": instance_type,
            "note": adjustment.get("note"),
            "reviewed_by": adjustment.get("reviewed_by"),
            "reviewed_at": adjustment.get("reviewed_at"),
        }
        entry["final_grade"] = grade or entry["auto_grade"]
        entry["review_status"] = "reviewed"
        applied.append(
            {
                "instance_id": instance_id,
                "final_grade": entry["final_grade"],
                "final_type": instance_type or entry["instance_type"],
            }
        )

    atomic_write_json(review_path, review_payload)
    for part_id in sorted({entry["part_id"] for entry in entries_by_id.values()}):
        part_entries = [
            entry
            for entry in entries_by_id.values()
            if entry["part_id"] == part_id
        ]
        part_entries.sort(key=lambda entry: entry["instance_id"])
        part_path = os.path.join(results_root, part_id, "review_list.json")
        if os.path.exists(part_path):
            part_payload = read_json(part_path)
        else:
            part_payload = {
                "part_id": part_id,
                "entry_count": len(part_entries),
            }
        part_payload["entries"] = part_entries
        part_payload["entry_count"] = len(part_entries)
        atomic_write_json(part_path, part_payload)

    report_path = os.path.join(results_root, "review_overrides_applied.json")
    ensure_dir(results_root)
    report = {
        "applied_count": len(applied),
        "applied": applied,
        "errors": errors,
        "passed": not errors,
    }
    atomic_write_json(report_path, report)
    return report
