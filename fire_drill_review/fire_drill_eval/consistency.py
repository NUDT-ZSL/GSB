from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

from .util import read_json, write_json


def run_consistency_check(output_dir: str | Path) -> dict[str, Any]:
    out = Path(output_dir)
    events = read_json(out / "events.json")
    matching = read_json(out / "step_matching.json")
    findings = read_json(out / "findings.json")
    truth_check = read_json(out / "truth_check.json")
    db_path = out / "fire_drill.sqlite3"
    checks: list[dict[str, Any]] = []

    def add(name: str, ok: bool, detail: str) -> None:
        checks.append({"check": name, "ok": bool(ok), "detail": detail})

    add("events_json_count", len(events) > 0 and len(events) == len({event["event_id"] for event in events}), f"{len(events)} events")
    event_ids = {event["event_id"] for event in events}
    mapping_event_ids = {item["event_id"] for item in matching.get("mappings", [])}
    add("mapping_event_ids_exist", mapping_event_ids <= event_ids, f"{sorted(mapping_event_ids)}")
    finding_ids = {item["finding_id"] for item in findings}
    add("finding_ids_unique", len(finding_ids) == len(findings), f"{len(finding_ids)} findings")
    referenced = {
        item.get("event_id") for item in findings if item.get("event_id")
    } | {
        item.get("related_event_id") for item in findings if item.get("related_event_id")
    }
    add("finding_event_references_exist", referenced <= event_ids, f"{sorted(x for x in referenced if x)}")
    add("truth_matches_have_events", {m["event_id"] for m in truth_check.get("matches", [])} <= event_ids, "")

    if db_path.exists():
        connection = sqlite3.connect(str(db_path))
        try:
            db_event_ids = {row[0] for row in connection.execute("SELECT event_id FROM detected_events")}
            add("sqlite_event_ids_match", db_event_ids == event_ids, f"db={len(db_event_ids)} json={len(event_ids)}")
            db_mappings = {
                row[0] for row in connection.execute(
                    "SELECT matched_event_id FROM step_results WHERE matched_event_id IS NOT NULL"
                )
            }
            add("sqlite_mappings_match", db_mappings == mapping_event_ids, f"db={sorted(db_mappings)} json={sorted(mapping_event_ids)}")
            db_finding_ids = {row[0] for row in connection.execute("SELECT finding_id FROM findings")}
            add("sqlite_findings_match", db_finding_ids == finding_ids, f"db={len(db_finding_ids)} json={len(finding_ids)}")
            view_step_count = int(connection.execute("SELECT COUNT(*) FROM v_event_step_mapping").fetchone()[0])
            view_mapping_count = int(connection.execute(
                "SELECT COUNT(*) FROM v_event_step_mapping WHERE event_id IS NOT NULL"
            ).fetchone()[0])
            add("mapping_view_count",
                view_step_count == len(matching.get("step_results", []))
                and view_mapping_count == len(matching.get("mappings", [])),
                f"view_steps={view_step_count}, view_mappings={view_mapping_count}")
            truth_db = int(connection.execute("SELECT COUNT(*) FROM truth_matches").fetchone()[0])
            add("sqlite_truth_matches", truth_db == len(truth_check.get("matches", [])), f"db={truth_db}")
            step_db = int(connection.execute("SELECT COUNT(*) FROM plan_steps").fetchone()[0])
            add("sqlite_plan_steps", step_db == len(matching.get("step_results", [])), f"db={step_db}")
        finally:
            connection.close()
    else:
        add("sqlite_exists", False, str(db_path))

    ok = all(check["ok"] for check in checks)
    result = {"ok": ok, "checks": checks}
    write_json(out / "consistency_check.json", result)
    return result
