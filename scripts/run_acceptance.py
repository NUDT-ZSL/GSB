from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.db import Database
from app.engine import ArchiveReviewEngine
from app.sample_loader import SampleLoader
from app.service import ReviewService


def main() -> int:
    payload, annotation = SampleLoader().load("case_a")
    engine = ArchiveReviewEngine()
    analysis_payload = dict(payload)
    analysis_payload["annotation"] = annotation
    first = engine.review(analysis_payload)
    second = engine.review(analysis_payload)

    metrics = first["metrics"]
    failures: list[str] = []
    if metrics["boundary_recall"] < 1.0:
        failures.append(f"boundary recall {metrics['boundary_recall']} < 1.0")
    if metrics["sensitive_recall"] < 1.0:
        failures.append(f"sensitive recall {metrics['sensitive_recall']} < 1.0")
    if first["result_fingerprint"] != second["result_fingerprint"]:
        failures.append("analysis rerun fingerprint differs")

    boundary_p7 = next(
        item
        for item in first["boundaries"]
        if item["after_paragraph_index"] == 6
    )
    if boundary_p7["dependency_link_strength"] < 0.55:
        failures.append("p6/p7 cross-paragraph dependency was not strong")
    if "上述办法" not in boundary_p7["reason"]:
        failures.append("p6/p7 rejection reason lacks cross-reference evidence")

    reasons = {item["reason"] for item in first["review_queue"]}
    for expected_reason in ("主题渐变", "混段", "否定语境", "论元歧义"):
        if expected_reason not in reasons:
            failures.append(f"review branch missing: {expected_reason}")
    negated = [
        item
        for item in first["sensitive_items"]
        if item["sentence_id"] == "p5-s2" and item["status"] == "negated"
    ]
    if not negated:
        failures.append("negated sensitive expression was not preserved")
    quoted = [
        item
        for item in first["sensitive_items"]
        if item["sentence_id"] == "p9-s2" and item["status"] in {"quoted_mention", "negated"}
    ]
    if not quoted:
        failures.append("quoted/polysemous expression was not classified")

    with tempfile.TemporaryDirectory() as temp_dir:
        database = Database(Path(temp_dir) / "acceptance.db")
        database.init()
        service = ReviewService(database, engine)
        v1 = service.review(payload, annotation)
        review_queue = v1["review_queue"]
        sensitive_needs_review = next(
            item
            for item in first["sensitive_items"]
            if item["status"] == "needs_review"
        )
        ruling = {
            "reviewer": "验收员",
            "note": "否定/论元证据复核",
            "rulings": [
                {
                    "target_type": "sensitive",
                    "target_id": sensitive_needs_review["item_id"],
                    "decision": "not_sensitive",
                    "reason": "证据不足且不构成现实敏感事实",
                }
            ],
        }
        v2 = service.rule(v1["case_id"], v1["version_no"], ruling)
        if v2 is None or v2["version_no"] != v1["version_no"] + 1:
            failures.append("ruling did not create a new version")
        elif v2["kind"] != "adjudicated":
            failures.append("ruled version kind is not adjudicated")
        if v2 is not None:
            current = database.get_version(v1["case_id"])
            if current["version_no"] != v2["version_no"]:
                failures.append("current version did not advance")
            old = database.get_version(v1["case_id"], v1["version_no"])
            if old["kind"] != "machine":
                failures.append("old machine version was overwritten")
        v3 = service.rerun(v1["case_id"], v1["version_no"])
        if v3 is None or v3["result_fingerprint"] != v1["result_fingerprint"]:
            failures.append("persisted rerun fingerprint differs from source")
        del review_queue

        with database.connect() as connection:
            tables = {
                row["name"]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
        required_tables = {
            "sentence_structures",
            "paragraph_metrics",
            "boundary_decisions",
            "chapters",
            "sensitive_items",
            "review_items",
            "ruling_events",
            "version_metrics",
        }
        missing = required_tables - tables
        if missing:
            failures.append(f"missing sqlite tables: {sorted(missing)}")

    print(
        json.dumps(
            {
                "boundary_recall": metrics["boundary_recall"],
                "boundary_precision": metrics["boundary_precision"],
                "sensitive_recall": metrics["sensitive_recall"],
                "sensitive_precision": metrics["sensitive_precision"],
                "confirmed_boundaries": metrics["predicted_boundaries"],
                "review_reasons": sorted(reasons),
                "result_fingerprint": first["result_fingerprint"],
                "failures": failures,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
