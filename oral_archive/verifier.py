"""Independent output verification for an adjudication run."""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from .contract import iter_records
from .discovery import load_clock, write_json
from .engine import (
    ACCOUNTING_FILE,
    ATTRIBUTION_FILE,
    COMPOSITION_FILE,
    DECISION_FILE,
    DISPOSITION_FILE,
    MANIFEST_FILE,
    RECLAIM_FILE,
    query_terminal_view,
)


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [row for _, row in iter_records(path)]


def _check(checks: list[dict[str, Any]], name: str, passed: bool, actual: Any, expected: Any, detail: str = "") -> None:
    checks.append({
        "name": name,
        "passed": bool(passed),
        "actual": actual,
        "expected": expected,
        "detail": detail,
    })


def _reference_events(shards_path: Path, clock: Any) -> tuple[dict[str, list[dict[str, Any]]], int, int]:
    by_session: dict[str, list[dict[str, Any]]] = defaultdict(list)
    total_bytes = 0
    event_count = 0
    for sequence, record in iter_records(shards_path):
        from .engine import normalize_event

        event = normalize_event(record, sequence, clock)
        by_session[event["session_id"]].append(event)
        total_bytes += event["size_bytes"]
        event_count += 1
    return by_session, event_count, total_bytes


def _reference_winners(events: list[dict[str, Any]], start: int, count: int) -> dict[int, dict[str, Any]]:
    valid = [event for event in events if start <= event["shard_no"] < start + count]
    valid.sort(key=lambda event: (event["arrival_time_ms"], event["sequence"]))
    winners: dict[int, dict[str, Any]] = {}
    for event in valid:
        winners[event["shard_no"]] = event
    return winners


def verify_run(output_dir: str | Path, *, write_report: bool = True) -> dict[str, Any]:
    output = Path(output_dir)
    checks: list[dict[str, Any]] = []
    manifest_path = output / MANIFEST_FILE
    if not manifest_path.exists():
        raise FileNotFoundError(f"missing {MANIFEST_FILE} under {output}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    paths = manifest["input_paths"]
    sessions_path = Path(paths["sessions"])
    shards_path = Path(paths["shards"])
    config_path = Path(paths["config"]) if paths.get("config") else None
    clock, _ = load_clock(config_path)

    decisions = _read_jsonl(output / DECISION_FILE)
    composition = _read_jsonl(output / COMPOSITION_FILE)
    reclaim = _read_jsonl(output / RECLAIM_FILE)
    disposition = _read_jsonl(output / DISPOSITION_FILE)
    accounting = _read_jsonl(output / ACCOUNTING_FILE)
    attribution_path = output / ATTRIBUTION_FILE
    attribution = json.loads(attribution_path.read_text(encoding="utf-8")) if attribution_path.exists() else {}

    catalog = _read_jsonl(sessions_path)
    catalog_ids = [str(row.get("session_id")) for row in catalog]
    decision_ids = [str(row.get("session_id")) for row in decisions]
    _check(checks, "decision_count_matches_catalog", len(decisions) == len(catalog_ids), len(decisions), len(catalog_ids))
    _check(checks, "decision_ids_unique", len(set(decision_ids)) == len(decision_ids), len(set(decision_ids)), len(decision_ids))
    _check(checks, "decision_set_matches_catalog", set(decision_ids) == set(catalog_ids),
           sorted(set(decision_ids) ^ set(catalog_ids)), [])
    _check(checks, "one_decision_per_session", all(decision.get("final_status") in {"merged", "aborted", "reclaimed", "in_progress"} for decision in decisions),
           Counter(decision.get("final_status") for decision in decisions), "allowed statuses")

    events_by_session, raw_event_count, raw_total_bytes = _reference_events(shards_path, clock)
    composition_by_session: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in composition:
        composition_by_session[str(row["session_id"])].append(row)
    reclaim_by_session: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in reclaim:
        reclaim_by_session[str(row["session_id"])].append(row)
    disposition_by_session: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in disposition:
        disposition_by_session[str(row["session_id"])].append(row)

    expected_status_from_truth: dict[str, str] = {}
    truth: dict[str, Any] | None = None
    input_dir = Path(paths["input_dir"]) if paths.get("input_dir") else sessions_path.parent
    truth_path = input_dir / "truth.json"
    if truth_path.exists():
        truth = json.loads(truth_path.read_text(encoding="utf-8"))
        expected_status_from_truth = {sid: item["expected_status"] for sid, item in truth.get("sessions", {}).items()}

    merged_zero_issues = 0
    reclaim_zero_issues = 0
    disposition_mismatches: list[str] = []
    reclaim_mismatches: list[str] = []
    truth_mismatches: list[str] = []
    expected_disposition_count = 0

    for decision in decisions:
        sid = str(decision["session_id"])
        status = decision["final_status"]
        start = int(decision["shard_start"])
        count = int(decision["declared_shard_count"])
        declared_bytes = int(decision["declared_target_bytes"])
        raw_events = events_by_session.get(sid, [])
        winners = _reference_winners(raw_events, start, count)
        expected_range = set(range(start, start + count))

        if truth and sid in truth.get("sessions", {}):
            expected = truth["sessions"][sid]
            if status != expected["expected_status"]:
                truth_mismatches.append(f"{sid}: status {status} != {expected['expected_status']}")
            expected_request = expected.get("expected_decisive_request_id")
            actual_request = (decision.get("decisive_request") or {}).get("request_id")
            if expected_request and actual_request != expected_request:
                truth_mismatches.append(f"{sid}: request {actual_request} != {expected_request}")
            expected_winner_ids = set(expected.get("expected_winner_event_ids", {}).values())
            actual_winner_ids = {str(row["event_id"]) for row in composition_by_session.get(sid, [])}
            if status == "merged" and actual_winner_ids != expected_winner_ids:
                truth_mismatches.append(f"{sid}: winners mismatch {sorted(actual_winner_ids)} != {sorted(expected_winner_ids)}")
            expected_disp = set(expected.get("expected_disposition_event_ids", []))
            actual_disp = {str(row["event_id"]) for row in disposition_by_session.get(sid, [])}
            if actual_disp != expected_disp:
                truth_mismatches.append(f"{sid}: disposition mismatch")
            expected_reclaim = set(expected.get("expected_reclaim_event_ids", []))
            actual_reclaim = {str(row["event_id"]) for row in reclaim_by_session.get(sid, [])}
            if status == "reclaimed" and actual_reclaim != expected_reclaim:
                truth_mismatches.append(f"{sid}: reclaim mismatch")

        if status == "merged":
            comp_rows = composition_by_session.get(sid, [])
            comp_shards = {int(row["shard_no"]) for row in comp_rows}
            comp_ids = {str(row["event_id"]) for row in comp_rows}
            reference_winner_ids = {str(event["event_id"]) for event in winners.values()}
            comp_bytes = sum(int(row["size_bytes"]) for row in comp_rows)
            issue = (
                len(comp_rows) != count
                or comp_shards != expected_range
                or comp_ids != reference_winner_ids
                or comp_bytes != declared_bytes
                or not bool(decision.get("composition_matches_declared_bytes"))
            )
            if issue:
                merged_zero_issues += 1
                checks.append({
                    "name": f"merged_composition_{sid}", "passed": False,
                    "actual": {"rows": len(comp_rows), "shards": sorted(comp_shards), "bytes": comp_bytes},
                    "expected": {"rows": count, "shards": sorted(expected_range), "bytes": declared_bytes},
                    "detail": "composition set, last-arrival winner or declared bytes mismatch",
                })
            for row in comp_rows:
                winner = winners.get(int(row["shard_no"]))
                if winner is None or str(row["event_id"]) != str(winner["event_id"]):
                    merged_zero_issues += 1
                if row.get("content_hash") != winner.get("content_hash") if winner else True:
                    merged_zero_issues += 1

        if status == "reclaimed":
            reclaim_rows = reclaim_by_session.get(sid, [])
            reclaim_ids = {str(row["event_id"]) for row in reclaim_rows}
            raw_ids = {str(event["event_id"]) for event in raw_events}
            reclaim_bytes = sum(int(row["size_bytes"]) for row in reclaim_rows)
            raw_bytes = sum(event["size_bytes"] for event in raw_events)
            latest = decision.get("latest_arrival_time_ms")
            if (
                reclaim_ids != raw_ids
                or reclaim_bytes != raw_bytes
                or not clock.is_expired(latest)
                or int(decision.get("reclaim_bytes") or 0) != raw_bytes
            ):
                reclaim_zero_issues += 1
                reclaim_mismatches.append(sid)

        if status == "in_progress" and clock.cutoff_ms is not None and clock.timeout_ms is not None:
            if clock.is_expired(decision.get("latest_arrival_time_ms")):
                reclaim_zero_issues += 1
                reclaim_mismatches.append(f"{sid}:active-but-expired")

        expected_disp_ids: set[str] = set()
        for event in raw_events:
            shard_no = event["shard_no"]
            valid = start <= shard_no < start + count
            winner = winners.get(shard_no) if valid else None
            is_winner = winner is not None and str(event["event_id"]) == str(winner["event_id"])
            if not valid or not is_winner:
                expected_disp_ids.add(str(event["event_id"]))
        actual_disp_ids = {str(row["event_id"]) for row in disposition_by_session.get(sid, [])}
        if actual_disp_ids != expected_disp_ids:
            disposition_mismatches.append(sid)
        expected_disposition_count += len(expected_disp_ids)

    _check(checks, "merged_composition_exact", merged_zero_issues == 0, merged_zero_issues, 0)
    _check(checks, "reclaim_and_expiry_exact", reclaim_zero_issues == 0, reclaim_mismatches, [])
    _check(checks, "disposition_event_sets_exact", not disposition_mismatches,
           disposition_mismatches[:20], [])
    _check(checks, "truth_oracle_matches", not truth_mismatches, truth_mismatches[:50], [])
    _check(checks, "accounting_row_count_equals_events", len(accounting) == raw_event_count,
           len(accounting), raw_event_count)
    accounting_sum = sum(int(row.get("bucket_bytes") or row.get("size_bytes") or 0) for row in accounting)
    _check(checks, "accounting_bytes_equal_input", accounting_sum == raw_total_bytes,
           accounting_sum, raw_total_bytes)
    accounting_keys = [(str(row.get("session_id")), str(row.get("event_id")), row.get("sequence")) for row in accounting]
    _check(checks, "accounting_keys_unique", len(set(accounting_keys)) == len(accounting_keys),
           len(set(accounting_keys)), len(accounting_keys))

    disposition_counter = Counter(str(row.get("disposition_type")) for row in disposition)
    _check(checks, "disposition_rows_match_recomputed_count",
           len(disposition) == expected_disposition_count,
           len(disposition), expected_disposition_count)
    _check(checks, "disposition_type_counts_present",
           disposition_counter.get("duplicate_same_shard_loser", 0) > 0
           and disposition_counter.get("out_of_range_shard", 0) > 0,
           dict(disposition_counter), {"duplicate_same_shard_loser": ">0", "out_of_range_shard": ">0"})

    conservation = attribution.get("byte_conservation", {}).get("full_event_identity", {})
    _check(checks, "attribution_partition_zero_difference",
           conservation.get("difference") == 0, conservation.get("difference"), 0)
    _check(checks, "composition_list_bytes_matches_summary",
           sum(int(row["size_bytes"]) for row in composition) == int(attribution.get("bytes", {}).get("finished_object_bytes_total", -1)),
           sum(int(row["size_bytes"]) for row in composition),
           attribution.get("bytes", {}).get("finished_object_bytes_total"))
    _check(checks, "reclaim_list_bytes_matches_summary",
           sum(int(row["size_bytes"]) for row in reclaim) == int(attribution.get("bytes", {}).get("reclaimed_release_bytes_total", -1)),
           sum(int(row["size_bytes"]) for row in reclaim),
           attribution.get("bytes", {}).get("reclaimed_release_bytes_total"))

    query_results: list[dict[str, Any]] = []
    if truth and truth.get("query_fixtures"):
        for fixture in truth["query_fixtures"]:
            result = query_terminal_view(
                output,
                fixture["terminal_id"],
                fixture.get("start"),
                fixture.get("end"),
                fixture.get("time_field", "created_at"),
            )
            expected = fixture["expected"]
            ok = all(result.get(key) == value for key, value in expected.items())
            query_results.append({"fixture": fixture["name"], "passed": ok, "actual": result, "expected": expected})
            _check(checks, f"query_{fixture['name']}", ok, {k: result.get(k) for k in expected}, expected)

    failed = [check for check in checks if not check["passed"]]
    report = {
        "ok": not failed,
        "output_dir": str(output),
        "check_count": len(checks),
        "failed_count": len(failed),
        "failed_checks": failed,
        "disposition_type_counts": dict(disposition_counter),
        "query_results": query_results,
        "checks": checks,
    }
    if write_report:
        write_json(output / "verification_report.json", report)
    return report
