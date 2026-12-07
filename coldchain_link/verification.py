from __future__ import annotations

import json
import shutil
import tempfile
from decimal import Decimal
from pathlib import Path
from typing import Any

from .common import D, canonical_hash, read_json, read_jsonl, sha256_file, write_json
from .generator import DEFAULT_SEED, generate_samples
from .pipeline import execute_pipeline
from .storage import query_events, query_table


def _check(checks: list[dict[str, Any]], name: str, condition: bool, detail: Any = None) -> bool:
    checks.append({"name": name, "passed": bool(condition), "detail": detail})
    return bool(condition)


def verify_sample(
    input_dir: str | Path,
    output_dir: str | Path | None = None,
    db_path: str | Path | None = None,
    *,
    regenerate_replay: bool = True,
) -> dict[str, Any]:
    input_path = Path(input_dir)
    truth = read_json(input_path / "ground_truth.json")
    checks: list[dict[str, Any]] = []
    mismatches: list[dict[str, Any]] = []

    def check(name: str, condition: bool, detail: Any = None) -> bool:
        ok = _check(checks, name, condition, detail)
        if not ok:
            mismatches.append({"check": name, "detail": detail})
        return ok

    temporary_dir: tempfile.TemporaryDirectory[str] | None = None
    if output_dir is None or db_path is None:
        temporary_dir = tempfile.TemporaryDirectory(prefix="coldchain-verify-")
        base_temp = Path(temporary_dir.name)
        effective_output = Path(output_dir) if output_dir is not None else base_temp / "output"
        effective_db = Path(db_path) if db_path is not None else base_temp / "coldchain.db"
    else:
        effective_output = Path(output_dir)
        effective_db = Path(db_path)
        if effective_db.exists():
            effective_db.unlink()

    try:
        pipeline = execute_pipeline(
            input_path,
            effective_output,
            effective_db,
            run_id="ACCEPTANCE-RUN",
            created_at="2026-12-08T00:00:00+00:00",
        )
        bundle = pipeline["bundle"]
        result = pipeline["result"]
        advice = pipeline["advice"]

        rejections = [item.to_dict() for item in bundle.rejections]
        actual_reject_ids = [item["event_id"] for item in rejections]
        expected_reject_ids = truth["rejected_event_ids"]
        check(
            "rejection_ids_match_embedded_truth",
            actual_reject_ids == expected_reject_ids,
            {"actual": actual_reject_ids, "expected": expected_reject_ids},
        )
        for event_id, code_prefix in truth["rejection_reason_codes"].items():
            rejection = next((item for item in rejections if item["event_id"] == event_id), None)
            check(
                f"rejection_reason_{event_id}",
                rejection is not None and rejection["reason_code"] == code_prefix,
                rejection,
            )
        check("received_total_is_raw_record_count", result["raw_event_count"] == 91, result["raw_event_count"])
        check(
            "cabin_distribution_contains_all_cabins",
            all(f"C0{index}" in result["cabin_distribution_received"] for index in range(1, 6)),
            result["cabin_distribution_received"],
        )

        actual_skew = [
            account["event_id"]
            for account in result["accounts"]
            if account["clock_skew"]
        ]
        check(
            "clock_skew_events_match_truth",
            actual_skew == truth["clock_skew_event_ids"],
            {"actual": actual_skew, "expected": truth["clock_skew_event_ids"]},
        )

        actual_queue_drops = [d["event_id"] for d in result["drop_records"] if d["reason_code"] == "queue_full"]
        expected_queue_drops = truth["queue_full_drop_event_ids"]
        check(
            "queue_full_drop_order_matches_truth",
            actual_queue_drops == expected_queue_drops,
            {"actual": actual_queue_drops, "expected": expected_queue_drops},
        )
        actual_token_drops = [d["event_id"] for d in result["drop_records"] if d["reason_code"] == "token_insufficient"]
        expected_token_drops = truth["token_insufficient_drop_event_ids"]
        check(
            "token_insufficient_drop_order_matches_truth",
            actual_token_drops == expected_token_drops,
            {"actual": actual_token_drops, "expected": expected_token_drops},
        )
        check(
            "drop_records_have_queue_state",
            all(
                d.get("queue_state_before", {}).get("length") is not None
                and d.get("queue_state_after", {}).get("length") is not None
                for d in result["drop_records"]
            ),
        )
        check(
            "high_priority_not_evicted_by_low_priority",
            all(
                not (
                    account["final_status"] == "DROPPED"
                    and account["priority"] == "HIGH"
                )
                for account in result["accounts"]
            ),
            [a["event_id"] for a in result["accounts"] if a["final_status"] == "DROPPED" and a["priority"] == "HIGH"],
        )

        actual_timeouts = result["timeout_records"]
        actual_timeout_ids = [item["event_id"] for item in actual_timeouts]
        expected_timeout_ids = truth["timeout_event_ids"]
        check(
            "timeout_ids_match_embedded_aging_truth",
            actual_timeout_ids == expected_timeout_ids,
            {"actual": actual_timeout_ids, "expected": expected_timeout_ids},
        )
        for timeout in actual_timeouts:
            expected_deadline = truth["timeout_deadline_at"].get(timeout["event_id"])
            check(
                f"timeout_deadline_{timeout['event_id']}",
                expected_deadline is not None
                and D(timeout["deadline_at"]) == D(expected_deadline)
                and D(timeout["actual_dequeue_at"]) >= D(timeout["deadline_at"])
                and D(timeout["excess_seconds"])
                == D(timeout["actual_dequeue_at"]) - D(timeout["deadline_at"]),
                timeout,
            )
            check(
                f"timeout_marked_manual_followup_{timeout['event_id']}",
                timeout["phase"] in {"clock_advance", "after_arrival_group", "clock_target"},
            )

        window_by_id = {w["window_id"]: w for w in result["window_accounts"]}
        for expected_window in truth["expected_window_accounts"]:
            actual_window = window_by_id.get(expected_window["window_id"])
            ok = (
                actual_window is not None
                and int(actual_window["successful_event_count"]) == expected_window["successful_event_count"]
                and D(actual_window["token_consumed"]) == D(expected_window["token_consumed"])
                and actual_window["verdict"] == expected_window["verdict"]
            )
            check(
                f"window_{expected_window['window_id']}_matches_truth",
                ok,
                {"actual": actual_window, "expected": expected_window},
            )

        # Independent Decimal chain check for every token consumption row.
        token_configs = bundle.configs
        bucket_tokens = token_configs[0].burst_capacity
        bucket_clock = token_configs[0].effective_at
        config_index = 0
        chain_ok = True
        chain_details: list[dict[str, Any]] = []
        for row in result["token_ledger"]:
            moment = D(row["bucket_at"])
            while config_index + 1 < len(token_configs):
                next_config = token_configs[config_index + 1]
                if next_config.effective_at > moment:
                    break
                boundary = next_config.effective_at
                if boundary > bucket_clock:
                    bucket_tokens = min(
                        token_configs[config_index].burst_capacity,
                        bucket_tokens
                        + token_configs[config_index].token_refill_rate * (boundary - bucket_clock),
                    )
                    bucket_clock = boundary
                config_index += 1
            active = token_configs[config_index]
            if moment > bucket_clock:
                accrued = active.token_refill_rate * (moment - bucket_clock)
                if bucket_tokens < active.burst_capacity:
                    bucket_tokens = min(active.burst_capacity, bucket_tokens + accrued)
                bucket_clock = moment
            if D(row["tokens_before"]) != bucket_tokens:
                chain_ok = False
                chain_details.append({"event_id": row["event_id"], "field": "before", "expected": format(bucket_tokens, "f"), "actual": row["tokens_before"]})
            cost = D(row["token_cost"])
            bucket_tokens -= cost
            if D(row["tokens_after"]) != bucket_tokens:
                chain_ok = False
                chain_details.append({"event_id": row["event_id"], "field": "after", "expected": format(bucket_tokens, "f"), "actual": row["tokens_after"]})
        check("decimal_token_ledger_chain", chain_ok, chain_details[:10])

        window_sum_ok = all(
            D(window["token_consumed"])
            == sum(
                (D(row["tokens_consumed"]) for row in result["token_ledger"] if row["window_id"] == window["window_id"]),
                Decimal("0"),
            )
            for window in result["window_accounts"]
        )
        check("window_token_sums_match_ledger", window_sum_ok)
        check(
            "conservation_sent_dropped_timeout_equals_accepted",
            result["conservation_ok"] is True,
            result["counts"],
        )

        # SQLite readback must equal the JSONL/list accounts.
        db_drops = query_table(effective_db, "drop_records", run_id="ACCEPTANCE-RUN")
        db_timeouts = query_table(effective_db, "timeout_records", run_id="ACCEPTANCE-RUN")
        check(
            "sqlite_drop_readback_matches_output",
            [row["event_id"] for row in db_drops] == [d["event_id"] for d in result["drop_records"]],
        )
        check(
            "sqlite_timeout_readback_matches_output",
            [row["event_id"] for row in db_timeouts] == [t["event_id"] for t in result["timeout_records"]],
        )
        db_events = query_events(effective_db, run_id="ACCEPTANCE-RUN")
        jsonl_accounts = read_jsonl(effective_output / "event_accounts.jsonl")
        check("sqlite_event_count_matches_jsonl", len(db_events) == len(jsonl_accounts), {"db": len(db_events), "jsonl": len(jsonl_accounts)})
        jsonl_by_id = {row["event_id"]: row for row in jsonl_accounts}
        readback_ok = True
        readback_details: list[dict[str, Any]] = []
        for row in db_events:
            expected_account = jsonl_by_id.get(row["event_id"])
            if expected_account != row["account"]:
                readback_ok = False
                readback_details.append(row["event_id"])
        check("sqlite_event_account_json_matches_jsonl", readback_ok, readback_details[:10])

        cabin_window_events = query_events(
            effective_db,
            run_id="ACCEPTANCE-RUN",
            cabin_id="C01",
            window_from="W01",
            window_to="W05",
        )
        c01_expected = [
            account["event_id"]
            for account in result["accounts"]
            if account["cabin_id"] == "C01"
            and (account.get("disposition_window_id") or account.get("window_id")) in {
                f"W{number:02d}" for number in range(1, 6)
            }
        ]
        check(
            "sqlite_cabin_window_range_query",
            sorted(row["event_id"] for row in cabin_window_events) == sorted(c01_expected),
            {"db": [row["event_id"] for row in cabin_window_events], "expected": c01_expected},
        )
        timeout_query = query_table(
            effective_db, "timeout_records", run_id="ACCEPTANCE-RUN", cabin_id="C01", window_id="W03"
        )
        check(
            "sqlite_cabin_window_timeout_explanation",
            [row["event_id"] for row in timeout_query] == ["EVT-0811"],
            timeout_query,
        )
        config_rows = query_table(effective_db, "window_accounts", run_id="ACCEPTANCE-RUN")
        config_versions = {row["config_version"] for row in config_rows}
        check(
            "sqlite_keeps_both_config_versions",
            {"LINK-CONTRACT-A-20261208", "LINK-CONTRACT-B-20261208"} <= config_versions,
            config_versions,
        )
        old_a_events = query_events(
            effective_db, run_id="ACCEPTANCE-RUN", final_status="SENT"
        )
        a_count = sum(1 for row in old_a_events if row["config_version"] == "LINK-CONTRACT-A-20261208")
        b_count = sum(1 for row in old_a_events if row["config_version"] == "LINK-CONTRACT-B-20261208")
        check("sqlite_config_version_accounts_readable", a_count > 0 and b_count > 0, {"A": a_count, "B": b_count})

        if regenerate_replay:
            with tempfile.TemporaryDirectory(prefix="coldchain-generate-") as gen_temp:
                regenerated = generate_samples(gen_temp, seed=truth["seed"])
                sample_hashes = {
                    path.name: sha256_file(path)
                    for path in regenerated.values()
                }
                committed_hashes = {
                    name: sha256_file(input_path / name)
                    for name in ["cabins.json", "link_config.json", "events.jsonl", "ground_truth.json", "generator_manifest.json"]
                }
                check(
                    "fixed_seed_generator_byte_reproducible",
                    sample_hashes == committed_hashes,
                    {"regenerated": sample_hashes, "committed": committed_hashes},
                )

            replay_a = Path(tempfile.mkdtemp(prefix="coldchain-replay-a-"))
            replay_b = Path(tempfile.mkdtemp(prefix="coldchain-replay-b-"))
            first = execute_pipeline(input_path, replay_a, None, run_id="REPLAY", write_files=True)
            second = execute_pipeline(input_path, replay_b, None, run_id="REPLAY", write_files=True)
            core_files = [
                "run_report.json",
                "event_accounts.jsonl",
                "token_ledger.jsonl",
                "drop_records.jsonl",
                "timeout_records.jsonl",
                "window_accounts.json",
                "advice_account.json",
            ]
            hash_mismatches = []
            for filename in core_files:
                if sha256_file(replay_a / filename) != sha256_file(replay_b / filename):
                    hash_mismatches.append(filename)
            check("replay_outputs_byte_identical", not hash_mismatches, hash_mismatches)
            check(
                "kernel_result_hash_stable",
                canonical_hash(first["result"]) == canonical_hash(second["result"]),
            )

        report = {
            "status": "PASS" if not mismatches else "FAIL",
            "input_dir": str(input_path),
            "output_dir": str(effective_output),
            "db_path": str(effective_db),
            "check_count": len(checks),
            "passed_count": sum(1 for item in checks if item["passed"]),
            "checks": checks,
            "mismatches": mismatches,
            "summary": result["counts"],
            "window_verdicts": [
                {"window_id": w["window_id"], "verdict": w["verdict"], "count": w["successful_event_count"]}
                for w in result["window_accounts"]
            ],
        }
        if output_dir is not None:
            write_json(effective_output / "acceptance_report.json", report)
        return report
    finally:
        if temporary_dir is not None:
            temporary_dir.cleanup()
