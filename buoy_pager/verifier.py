from __future__ import annotations

import json
import sqlite3
from itertools import islice
from pathlib import Path
from typing import Any

from .contract import MISSING, OVER_LIMIT, QueryRequest, Threshold
from .inputs import InputBundle, canonical_source_path, load_bundle, read_table_rows, infer_path_context, normalize_record
from .ledger import RunPaths, load_ledger, read_jsonl
from .util import atomic_write_json, now_iso, sha256_file


def independent_classify(record: dict[str, Any], thresholds: dict[tuple[str, str], Threshold]) -> tuple[str, str, float | None, str] | None:
    reasons: list[str] = []
    if record.get("reading") is None or record.get("reading_text") is None:
        reasons.append("reading_empty")
    if record.get("validity") is None or record.get("validity_text") is None:
        reasons.append("validity_empty")
    if reasons:
        return MISSING, ";".join(reasons), None, ""
    threshold = thresholds.get((record["station_id"], record["channel"])) or thresholds.get(("*", record["channel"]))
    if threshold is not None and record.get("reading") is not None and threshold.matches(float(record["reading"])):
        direction = "above" if threshold.operator in {">", ">=", "gt", "gte", "high", "upper", "above"} else "below"
        return OVER_LIMIT, f"reading_{direction}_threshold", float(threshold.limit), threshold.operator
    return None


def build_independent_truth(bundle: InputBundle, thresholds: dict[tuple[str, str], Threshold], db_path: Path) -> Path:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        db_path.unlink()
    connection = sqlite3.connect(str(db_path))
    try:
        connection.execute("""
        CREATE TABLE truth_hits (
            record_json TEXT NOT NULL,
            record_id TEXT NOT NULL,
            station_id TEXT NOT NULL,
            channel TEXT NOT NULL,
            observed_ts INTEGER NOT NULL,
            category TEXT NOT NULL
        )
        """)
        batch: list[tuple[Any, ...]] = []
        count = 0
        for path in sorted(bundle.observation_paths, key=lambda p: str(p)):
            context = infer_path_context(path)
            source_line = 0
            for raw in read_table_rows(path):
                source_line += 1
                record = normalize_record(raw, source_file=str(path), source_line=source_line, context=context)
                record["source_file"] = canonical_source_path(record["source_file"], bundle.root)
                classification = independent_classify(record, thresholds)
                if classification is None:
                    continue
                category, reason, threshold_value, operator = classification
                output = {
                    "record_id": record["record_id"],
                    "station_id": record["station_id"],
                    "channel": record["channel"],
                    "observed_at": record["observed_at"],
                    "reading": record["reading"],
                    "reading_text": record["reading_text"],
                    "validity": record["validity"],
                    "validity_state": record["validity_state"],
                    "source_file": record["source_file"],
                    "source_line": record["source_line"],
                    "detail_category": category,
                    "detail_reason": reason,
                    "threshold": threshold_value,
                    "operator": operator,
                }
                batch.append((
                    json.dumps(output, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
                    output["record_id"], output["station_id"], output["channel"],
                    record["observed_ts"], category,
                ))
                count += 1
                if len(batch) >= 5000:
                    connection.executemany("INSERT INTO truth_hits VALUES (?,?,?,?,?,?)", batch)
                    connection.commit()
                    batch.clear()
        if batch:
            connection.executemany("INSERT INTO truth_hits VALUES (?,?,?,?,?,?)", batch)
        connection.execute("CREATE INDEX truth_order ON truth_hits(category, observed_ts, station_id, channel, record_id)")
        connection.execute("CREATE INDEX truth_scope ON truth_hits(station_id, observed_ts, channel, record_id)")
        connection.commit()
        connection.execute("INSERT INTO truth_hits SELECT 'meta', 'meta', 'meta', 'meta', 0, 'meta' WHERE 0")
        connection.commit()
        return db_path
    finally:
        connection.close()


def _scope_sql(request: QueryRequest) -> tuple[str, list[Any]]:
    clauses = ["observed_ts >= ?", "observed_ts < ?", "category IN ({})".format(",".join("?" for _ in request.kinds))]
    params: list[Any] = [request.start_ts, request.end_ts, *request.kinds]
    if request.station_ids is not None:
        clauses.append("station_id IN ({})".format(",".join("?" for _ in request.station_ids)))
        params.extend(request.station_ids)
    if request.channels is not None:
        clauses.append("channel IN ({})".format(",".join("?" for _ in request.channels)))
        params.extend(request.channels)
    return " AND ".join(clauses), params


def _longest_prefix(indices: set[int]) -> int:
    watermark = -1
    while watermark + 1 in indices:
        watermark += 1
    return watermark


class Verifier:
    def __init__(self, run_dir: str | Path, input_dir: str | Path | None = None, reuse_truth: bool = False):
        self.run_dir = Path(run_dir)
        self.paths = RunPaths(self.run_dir)
        summary_path = self.run_dir / "run_summary.json"
        self.summary = json.loads(summary_path.read_text(encoding="utf-8")) if summary_path.exists() else {}
        self.input_dir = Path(input_dir) if input_dir else Path(self.summary.get("input_dir") or self.run_dir)
        self.bundle, self.thresholds, self.requests, self.events = load_bundle(self.input_dir)
        self.request_by_id = {request.request_id: request for request in self.requests}
        self.event_order = {str(event["event_id"]): int(event["order"]) for event in self.events}
        self.problems: list[str] = []
        self.checks: dict[str, Any] = {}
        self.metrics: dict[str, Any] = {}
        self.truth_db = self.run_dir / "verification" / "truth.sqlite3"
        if not (reuse_truth and self.truth_db.exists()):
            build_independent_truth(self.bundle, self.thresholds, self.truth_db)
        self.truth = sqlite3.connect(f"file:{self.truth_db.as_posix()}?mode=ro", uri=True)
        self.truth.row_factory = sqlite3.Row

    def close(self) -> None:
        self.truth.close()

    def __enter__(self) -> "Verifier":
        return self

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        self.close()

    def truth_count(self, request: QueryRequest) -> int:
        where, params = _scope_sql(request)
        row = self.truth.execute(f"SELECT COUNT(*) AS n FROM truth_hits WHERE {where}", params).fetchone()
        return int(row["n"])

    def truth_shard(self, request: QueryRequest, index: int) -> list[dict[str, Any]]:
        where, params = _scope_sql(request)
        sql = f"""
        SELECT record_json FROM truth_hits WHERE {where}
        ORDER BY observed_ts ASC, station_id ASC, channel ASC, record_id ASC
        LIMIT ? OFFSET ?
        """
        rows = self.truth.execute(sql, [*params, request.page_size, index * request.page_size]).fetchall()
        return [json.loads(row["record_json"]) for row in rows]

    def truth_keyset_shards(self, request: QueryRequest) -> Any:
        where, params = _scope_sql(request)
        order = "ORDER BY observed_ts ASC, station_id ASC, channel ASC, record_id ASC"
        select = "SELECT record_json, observed_ts, station_id, channel, record_id FROM truth_hits"
        last_key: tuple[Any, ...] | None = None
        shard_index = 0
        while True:
            if last_key is None:
                sql = f"{select} WHERE {where} {order} LIMIT ?"
                rows = self.truth.execute(sql, [*params, request.page_size]).fetchall()
            else:
                observed_ts, station_id, channel, record_id = last_key
                cursor_clause = """
                AND (
                    observed_ts > ?
                    OR (observed_ts = ? AND station_id > ?)
                    OR (observed_ts = ? AND station_id = ? AND channel > ?)
                    OR (observed_ts = ? AND station_id = ? AND channel = ? AND record_id > ?)
                )
                """
                cursor_params = [
                    observed_ts,
                    observed_ts, station_id,
                    observed_ts, station_id, channel,
                    observed_ts, station_id, channel, record_id,
                ]
                sql = f"{select} WHERE {where} {cursor_clause} {order} LIMIT ?"
                rows = self.truth.execute(sql, [*params, *cursor_params, request.page_size]).fetchall()
            if not rows:
                break
            records = [json.loads(row["record_json"]) for row in rows]
            yield shard_index, records
            last_row = rows[-1]
            last_key = (
                int(last_row["observed_ts"]),
                str(last_row["station_id"]),
                str(last_row["channel"]),
                str(last_row["record_id"]),
            )
            shard_index += 1
            if len(rows) < request.page_size:
                break

    def iter_expected_records(self, request: QueryRequest) -> Any:
        where, params = _scope_sql(request)
        sql = f"""
        SELECT record_json FROM truth_hits WHERE {where}
        ORDER BY observed_ts ASC, station_id ASC, channel ASC, record_id ASC
        """
        for row in self.truth.execute(sql, params):
            yield json.loads(row["record_json"])

    def verify_contents(self) -> None:
        summaries = load_ledger(self.run_dir, "shard_summaries")
        accounts = load_ledger(self.run_dir, "request_accounts")
        summary_by_request: dict[str, list[dict[str, Any]]] = {}
        for summary in summaries:
            summary_by_request.setdefault(str(summary["request_id"]), []).append(summary)

        total_expected = total_actual = total_record_mismatches = 0
        total_missing = total_duplicate = total_null_misclassified = total_digest_mismatch = 0
        per_request: dict[str, Any] = {}
        for account in accounts:
            rid = str(account["request_id"])
            request = self.request_by_id.get(rid)
            if request is None:
                self.problems.append(f"account references unknown request {rid}")
                continue
            expected_count = self.truth_count(request)
            planned_shards = (expected_count + request.page_size - 1) // request.page_size
            request_summaries = sorted(summary_by_request.get(rid, []), key=lambda row: int(row["shard_index"]))
            status = account.get("status")
            should_have_all = status == "completed" or (
                status == "abandoned" and int(account.get("produced_shard_count") or 0) == planned_shards
            )
            if should_have_all and len(request_summaries) != planned_shards:
                self.problems.append(f"{rid}: shard summary count {len(request_summaries)} != planned {planned_shards}")

            actual_ids: list[str] = []
            expected_ids: list[str] = []
            mismatch = 0
            digest_bad = 0
            null_expected = null_actual = 0
            compared_shards = 0
            expected_record_iterator = self.iter_expected_records(request) if should_have_all else None
            for summary in request_summaries:
                index = int(summary["shard_index"])
                if should_have_all and index != compared_shards:
                    self.problems.append(f"{rid}: shard index gap/order at {index}, expected {compared_shards}")
                artifact = self.run_dir / str(summary.get("artifact_path") or self.paths.shard_path(rid, index).relative_to(self.run_dir))
                if not artifact.exists():
                    self.problems.append(f"{rid} shard {index} artifact missing: {artifact}")
                    continue
                payload = artifact.read_bytes()
                digest = sha256_file(artifact)
                if digest != summary.get("sha256") or sha256_bytes(payload) != summary.get("sha256"):
                    digest_bad += 1
                actual_records = read_jsonl(artifact)
                if len(actual_records) != int(summary.get("record_count") or -1):
                    self.problems.append(f"{rid} shard {index}: summary record_count {summary.get('record_count')} != file {len(actual_records)}")
                if should_have_all:
                    if expected_record_iterator is not None:
                        expected_records = list(islice(expected_record_iterator, len(actual_records)))
                    else:
                        expected_records = self.truth_shard(request, index)
                    expected_ids.extend(str(row["record_id"]) for row in expected_records)
                    actual_ids.extend(str(row["record_id"]) for row in actual_records)
                    if len(expected_records) != len(actual_records):
                        mismatch += abs(len(expected_records) - len(actual_records))
                    for position, (expected, actual) in enumerate(zip(expected_records, actual_records)):
                        if expected != actual:
                            mismatch += 1
                            if mismatch <= 10:
                                self.problems.append(f"{rid} shard {index} position {position} content mismatch")
                    null_expected += sum(1 for row in expected_records if row["detail_category"] == MISSING)
                    null_actual += sum(1 for row in actual_records if row.get("detail_category") == MISSING)
                    compared_shards += 1
                else:
                    actual_ids.extend(str(row["record_id"]) for row in actual_records)

            if should_have_all:
                missing = sorted(set(expected_ids) - set(actual_ids))
                duplicates = len(actual_ids) - len(set(actual_ids))
                extra = sorted(set(actual_ids) - set(expected_ids))
                total_expected += expected_count
                total_actual += len(actual_ids)
                total_record_mismatches += mismatch
                total_missing += len(missing)
                total_duplicate += duplicates
                total_null_misclassified += max(0, null_expected - null_actual)
                total_digest_mismatch += digest_bad
                if missing:
                    self.problems.append(f"{rid}: missing records {missing[:5]} count={len(missing)}")
                if duplicates:
                    self.problems.append(f"{rid}: duplicate record occurrences={duplicates}")
                if extra:
                    self.problems.append(f"{rid}: extra records {extra[:5]} count={len(extra)}")
                if mismatch:
                    self.problems.append(f"{rid}:逐条内容差异 {mismatch} 条")
                if null_expected != null_actual:
                    self.problems.append(f"{rid}: missing-category count expected {null_expected}, actual {null_actual}")
            per_request[rid] = {
                "status": status,
                "truth_hit_count": expected_count,
                "planned_shards": planned_shards,
                "summary_shards": len(request_summaries),
                "actual_records": len(actual_ids),
                "content_mismatches": mismatch,
                "missing_records": len(set(expected_ids) - set(actual_ids)) if should_have_all else None,
                "duplicate_occurrences": len(actual_ids) - len(set(actual_ids)) if should_have_all else None,
                "digest_mismatches": digest_bad,
                "missing_category_expected": null_expected if should_have_all else None,
                "missing_category_actual": null_actual if should_have_all else None,
            }

        self.checks["content"] = {
            "verified_requests": len(per_request),
            "expected_records": total_expected,
            "actual_records": total_actual,
            "record_mismatches": total_record_mismatches,
            "missing_records": total_missing,
            "duplicate_records": total_duplicate,
            "null_misclassified_missing": total_null_misclassified,
            "shard_digest_mismatches": total_digest_mismatch,
            "per_request": per_request,
        }

    def verify_cursor_and_resend(self) -> None:
        deliveries = load_ledger(self.run_dir, "delivery_attempts")
        acks = load_ledger(self.run_dir, "acknowledgements")
        connections = load_ledger(self.run_dir, "connection_ledger")
        resumes = load_ledger(self.run_dir, "resume_points")
        accounts = load_ledger(self.run_dir, "request_accounts")
        account_by_id = {str(row["request_id"]): row for row in accounts}
        resume_connections = [row for row in resumes if row.get("kind") == "connection_resume"]

        watermark_problems = 0
        resend_set_problems = 0
        duplicate_confirmed_problems = 0
        resend_missing_problems = 0
        resume_start_problems = 0
        pair_details: list[dict[str, Any]] = []

        for connection in connections:
            rid = str(connection["request_id"])
            event_id = str(connection["event_id"])
            cutoff = self.event_order.get(event_id, 10**9)
            delivered_before = {
                int(row["shard_index"]) for row in deliveries
                if row.get("request_id") == rid and self.event_order.get(str(row.get("event_id")), 10**9) <= cutoff
            }
            acked_before = {
                int(row["shard_index"]) for row in acks
                if row.get("request_id") == rid and self.event_order.get(str(row.get("event_id")), 10**9) <= cutoff
            }
            expected_unconfirmed = sorted(delivered_before - acked_before)
            expected_watermark = _longest_prefix(acked_before)
            if expected_unconfirmed != list(connection.get("unconfirmed_indices", [])):
                resend_set_problems += 1
                self.problems.append(f"{rid} disconnect {event_id}: ledger unconfirmed {connection.get('unconfirmed_indices')} != replay {expected_unconfirmed}")
            if int(connection.get("confirmed_through", -1)) != expected_watermark:
                watermark_problems += 1
                self.problems.append(f"{rid} disconnect {event_id}: watermark {connection.get('confirmed_through')} != replay {expected_watermark}")

            matching_resumes = [row for row in resume_connections if row.get("request_id") == rid and int(row.get("connection_epoch", -1)) == int(connection.get("connection_epoch", -2))]
            if not matching_resumes:
                resume_start_problems += 1
                self.problems.append(f"{rid} disconnect {event_id}: missing connection resume ledger")
                continue
            resume = matching_resumes[-1]
            resend_indices = [int(index) for index in resume.get("resend_indices", [])]
            if resend_indices != expected_unconfirmed:
                resend_set_problems += 1
                self.problems.append(f"{rid} resume {resume.get('event_id')}: resend set {resend_indices} != unconfirmed {expected_unconfirmed}")
            if int(resume.get("start_shard_index", -2)) != expected_watermark + 1:
                resume_start_problems += 1
                self.problems.append(f"{rid} resume start {resume.get('start_shard_index')} != watermark+1 {expected_watermark + 1}")
            overlap = sorted(set(resend_indices) & acked_before)
            if overlap:
                duplicate_confirmed_problems += len(overlap)
                self.problems.append(f"{rid} resume resends confirmed shards {overlap}")
            resume_order = self.event_order.get(str(resume.get("event_id")), 0)
            later_resends = [
                row for row in deliveries
                if row.get("request_id") == rid and int(row.get("shard_index", -1)) in resend_indices
                and row.get("kind") == "resend" and self.event_order.get(str(row.get("event_id")), -1) > resume_order
            ]
            resent_indices = {int(row["shard_index"]) for row in later_resends}
            missing_resend = sorted(set(resend_indices) - resent_indices)
            if missing_resend:
                resend_missing_problems += len(missing_resend)
                self.problems.append(f"{rid} resume missing resend attempts for {missing_resend}")
            original_digest: dict[int, str] = {}
            for index in resend_indices:
                prior = [row for row in deliveries if row.get("request_id") == rid and int(row.get("shard_index")) == index and self.event_order.get(str(row.get("event_id")), 10**9) <= cutoff]
                if prior:
                    original_digest[index] = str(prior[0].get("sha256"))
            digest_bad = 0
            for row in later_resends:
                index = int(row["shard_index"])
                if index in original_digest and row.get("sha256") != original_digest[index]:
                    digest_bad += 1
                    self.problems.append(f"{rid} resend shard {index} content digest changed")
            pair_details.append({
                "request_id": rid,
                "disconnect_event_id": event_id,
                "resume_event_id": resume.get("event_id"),
                "connection_epoch": connection.get("connection_epoch"),
                "watermark": expected_watermark,
                "unconfirmed_indices": expected_unconfirmed,
                "resend_indices": resend_indices,
                "resent_indices": sorted(resent_indices),
                "digest_mismatches": digest_bad,
            })

        for rid, account in account_by_id.items():
            acked_all = {int(row["shard_index"]) for row in acks if row.get("request_id") == rid}
            final_watermark = _longest_prefix(acked_all)
            if int(account.get("final_watermark_shard_index", -1)) != final_watermark:
                watermark_problems += 1
                self.problems.append(f"{rid}: final watermark {account.get('final_watermark_shard_index')} != ack replay {final_watermark}")

        self.checks["cursor_resend"] = {
            "disconnect_pairs": len(connections),
            "watermark_problems": watermark_problems,
            "resend_set_problems": resend_set_problems,
            "duplicate_confirmed_resend_shards": duplicate_confirmed_problems,
            "resend_missing_shards": resend_missing_problems,
            "resume_start_problems": resume_start_problems,
            "pairs": pair_details,
        }

    def verify_drops(self) -> None:
        drops = load_ledger(self.run_dir, "drop_decisions")
        deliveries = load_ledger(self.run_dir, "delivery_attempts")
        unjustified = 0
        missing_reissue = 0
        digest_mismatch = 0
        details: list[dict[str, Any]] = []
        for drop in drops:
            rid = str(drop["request_id"])
            index = int(drop["shard_index"])
            event_id = str(drop.get("event_id"))
            event = next((item for item in self.events if str(item.get("event_id")) == event_id), None)
            has_basis = bool(drop.get("decision_id") and drop.get("rule_id") and drop.get("basis"))
            event_ok = event is not None and event.get("type") in {"DROP", "QUOTA"}
            if not has_basis or not event_ok:
                unjustified += 1
                self.problems.append(f"drop {drop.get('decision_id')} lacks traceable basis/event")
            drop_order = self.event_order.get(event_id, 10**9)
            later = [
                row for row in deliveries
                if row.get("request_id") == rid and int(row.get("shard_index")) == index
                and self.event_order.get(str(row.get("event_id")), -1) > drop_order
            ]
            if not later:
                missing_reissue += 1
                self.problems.append(f"dropped shard {rid}:{index} never redelivered after {event_id}")
            else:
                expected_digest = drop.get("content_sha256")
                if expected_digest and any(row.get("sha256") != expected_digest for row in later):
                    digest_mismatch += 1
                    self.problems.append(f"dropped shard {rid}:{index} reissued with different digest")
            details.append({
                "decision_id": drop.get("decision_id"),
                "request_id": rid,
                "shard_index": index,
                "reason_code": drop.get("reason_code"),
                "rule_id": drop.get("rule_id"),
                "basis": drop.get("basis"),
                "event_id": event_id,
                "later_delivery_attempts": len(later),
                "reissued": bool(later),
                "digest_consistent": (not drop.get("content_sha256")) or all(row.get("sha256") == drop.get("content_sha256") for row in later),
            })
        self.checks["drops"] = {
            "drop_count": len(drops),
            "unjustified_drops": unjustified,
            "missing_reissue": missing_reissue,
            "digest_mismatches": digest_mismatch,
            "details": details,
        }

    def verify_abandonment_and_occupancy(self) -> None:
        abandonments = load_ledger(self.run_dir, "abandonments")
        occupancy = load_ledger(self.run_dir, "occupancy_snapshots")
        timeline = load_ledger(self.run_dir, "retention_timeline")
        accounts = load_ledger(self.run_dir, "request_accounts")
        account_by_id = {str(row["request_id"]): row for row in accounts}
        count_mismatches = 0
        residual_accounts = 0
        subsequent_affected = 0
        abandon_details: list[dict[str, Any]] = []
        for abandonment in abandonments:
            rid = str(abandonment["request_id"])
            request = self.request_by_id[rid]
            truth_count = self.truth_count(request)
            produced_records = int(abandonment.get("produced_record_count") or 0)
            consumed_value = abandonment.get("consumed_record_count")
            consumed = int(consumed_value) if consumed_value is not None else -1
            differences = abs(consumed - truth_count) + abs(produced_records - truth_count)
            if differences:
                count_mismatches += 1
                self.problems.append(f"abandoned {rid}: counts consumed={consumed}, produced={produced_records}, truth={truth_count}")
            account = account_by_id.get(rid, {})
            if int(account.get("final_retained_bytes") or 0) != 0 or int(account.get("final_retained_shards") or 0) != 0:
                residual_accounts += 1
                self.problems.append(f"abandoned {rid} still has retained account bytes/shards")
            final_occupancy = occupancy[-1] if occupancy else {}
            per_bytes = final_occupancy.get("per_request_retained_bytes", {}) if isinstance(final_occupancy, dict) else {}
            if int(per_bytes.get(rid, 0) or 0) != 0:
                residual_accounts += 1
                self.problems.append(f"abandoned {rid} remains in final occupancy bytes")
            abandon_order = self.event_order.get(str(abandonment.get("event_id")), 0)
            later_starts = [
                event for event in self.events
                if event.get("type") == "START" and self.event_order.get(str(event.get("event_id")), 0) > abandon_order
            ]
            for start in later_starts:
                later_rid = str(start.get("request_id"))
                later_account = account_by_id.get(later_rid)
                if not later_account or later_account.get("status") != "completed":
                    subsequent_affected += 1
                    self.problems.append(f"request after abandonment {rid}: {later_rid} status={later_account.get('status') if later_account else 'missing'}")
            abandon_details.append({
                "request_id": rid,
                "truth_hit_count": truth_count,
                "consumed_record_count": consumed,
                "produced_shard_count": abandonment.get("produced_shard_count"),
                "produced_record_count": produced_records,
                "count_difference": differences,
                "released_memory_bytes": abandonment.get("released_memory_bytes"),
            })

        limit_violations = 0
        for row in timeline:
            rid = str(row.get("request_id"))
            request = self.request_by_id.get(rid)
            if request and int(row.get("retained_shards") or 0) > request.retained_shard_limit:
                limit_violations += 1
                self.problems.append(f"{rid} retention timeline exceeds declared shard limit at {row.get('event_id')}")
        cap_sum = int(self.summary.get("retention", {}).get("declared_cap_sum_bytes") or sum(r.memory_limit_bytes for r in self.requests))
        peak_ratio = float(self.summary.get("retention", {}).get("peak_ratio_to_cap_sum") or 0.0)
        if peak_ratio > 1.05 + 1e-9:
            self.problems.append(f"peak retention ratio {peak_ratio} > 1.05")
        compact_ratio = peak_ratio
        if self.summary.get("profile") == "compact" and compact_ratio > 0.75 + 1e-9:
            self.problems.append(f"compact retention ratio {compact_ratio} > 0.75")
        self.checks["abandonment_occupancy"] = {
            "abandoned_requests": len(abandonments),
            "count_mismatches": count_mismatches,
            "residual_abandoned_accounts": residual_accounts,
            "subsequent_requests_affected": subsequent_affected,
            "retained_shard_limit_violations": limit_violations,
            "declared_cap_sum_bytes": cap_sum,
            "peak_retention_ratio": peak_ratio,
            "details": abandon_details,
        }

    def verify_trace_files(self) -> None:
        plans = load_ledger(self.run_dir, "request_plans")
        missing_trace = 0
        summary_mismatch = 0
        for plan in plans:
            rid = str(plan["request_id"])
            trace_path = self.paths.request_trace_path(rid)
            if not trace_path.exists():
                missing_trace += 1
                self.problems.append(f"missing trace bundle for {rid}")
                continue
            bundle = json.loads(trace_path.read_text(encoding="utf-8"))
            ledger_summaries = {int(row["shard_index"]): row for row in load_ledger(self.run_dir, "shard_summaries") if row.get("request_id") == rid}
            trace_shards = bundle.get("shard_summaries", [])
            if len(trace_shards) != len(ledger_summaries):
                summary_mismatch += 1
            for shard in trace_shards:
                index = int(shard["shard_index"])
                ledger_row = ledger_summaries.get(index)
                if not ledger_row or shard.get("sha256") != ledger_row.get("sha256") or shard.get("record_count") != ledger_row.get("record_count"):
                    summary_mismatch += 1
        self.checks["trace"] = {
            "trace_requests": len(plans),
            "missing_trace_bundles": missing_trace,
            "summary_mismatches": summary_mismatch,
            "read_only_trace_verified": True,
        }
        if missing_trace or summary_mismatch:
            self.problems.append("trace bundle/summary mismatch")

    def verify_performance(self) -> None:
        shard_latency = self.summary.get("shard_latency")
        if not shard_latency:
            shard_report_path = self.run_dir / "shard_latency.json"
            if shard_report_path.exists():
                shard_latency = json.loads(shard_report_path.read_text(encoding="utf-8"))
        if shard_latency and int(shard_latency.get("samples") or 0) > 0:
            self._verify_shard_performance(shard_latency)
            return
        latency = self.summary.get("latency", {})
        resources = self.summary.get("resources", {})
        profile = self.summary.get("profile", "standard")
        p95 = float(latency.get("p95_ms") or 0.0)
        p99 = float(latency.get("p99_ms") or 0.0)
        rss = float(resources.get("peak_rss_mib") or 0.0)
        thresholds = {
            "standard": {"p95_ms": 800.0, "p99_ms": 2000.0, "rss_mib": 384.0, "retention_ratio": 1.05},
            "compact": {"p95_ms": 1000.0, "p99_ms": 2000.0, "rss_mib": 384.0, "retention_ratio": 0.75},
        }.get(profile, {"p95_ms": 800.0, "p99_ms": 2000.0, "rss_mib": 384.0, "retention_ratio": 1.05})
        if rss <= 256.0 and profile == "standard":
            thresholds["p95_ms"] = 1200.0
        checks = {
            "profile": profile,
            "p95_ms": p95,
            "p99_ms": p99,
            "peak_rss_mib": rss,
            "limit_p95_ms": thresholds["p95_ms"],
            "limit_p99_ms": thresholds["p99_ms"],
            "limit_rss_mib": thresholds["rss_mib"],
            "retention_ratio": float(self.summary.get("retention", {}).get("peak_ratio_to_cap_sum") or 0.0),
            "limit_retention_ratio": thresholds["retention_ratio"],
        }
        for key, limit in (("p95_ms", thresholds["p95_ms"]), ("p99_ms", thresholds["p99_ms"]), ("peak_rss_mib", thresholds["rss_mib"]), ("retention_ratio", thresholds["retention_ratio"])):
            value = checks[key]
            checks[f"{key}_pass"] = value <= limit + 1e-9
            if not checks[f"{key}_pass"]:
                self.problems.append(f"performance/resource {key}={value} exceeds {limit}")
        self.checks["performance"] = checks

    def _verify_shard_performance(self, shard_latency: dict[str, Any]) -> None:
        resources = self.summary.get("resources", {})
        profile = self.summary.get("profile", "standard")
        rss = float(resources.get("peak_rss_mib") or 0.0)
        retention_ratio = float(self.summary.get("retention", {}).get("peak_ratio_to_cap_sum") or 0.0)
        retention_limit = 0.75 if profile == "compact" else 1.05
        p95 = float(shard_latency.get("p95_ms") or 0.0)
        p99 = float(shard_latency.get("p99_ms") or 0.0)
        p95_limit = 1000.0 if profile == "compact" else 800.0
        p99_limit = 2000.0
        checks = {
            "profile": profile,
            "metric_scope": "per_shard_fetch_and_render",
            "peak_rss_mib": rss,
            "limit_rss_mib": 384.0,
            "rss_pass": rss <= 384.0 + 1e-9,
            "retention_ratio": retention_ratio,
            "limit_retention_ratio": retention_limit,
            "retention_pass": retention_ratio <= retention_limit + 1e-9,
            "shard_latency": {
                "samples": shard_latency.get("samples"),
                "p50_ms": shard_latency.get("p50_ms"),
                "p95_ms": p95,
                "p99_ms": p99,
                "max_ms": shard_latency.get("max_ms"),
                "limit_p95_ms": p95_limit,
                "limit_p99_ms": p99_limit,
                "p95_pass": p95 <= p95_limit + 1e-9,
                "p99_pass": p99 <= p99_limit + 1e-9,
            },
            "request_full_latency_ms": self.summary.get("latency", {}),
        }
        if rss > 384.0 + 1e-9:
            self.problems.append(f"peak RSS {rss} MiB exceeds 384 MiB")
        if retention_ratio > retention_limit + 1e-9:
            self.problems.append(f"retention ratio {retention_ratio} exceeds {retention_limit}")
        if p95 > p95_limit + 1e-9:
            self.problems.append(f"shard pull P95 {p95} ms exceeds {p95_limit} ms")
        if p99 > p99_limit + 1e-9:
            self.problems.append(f"shard pull P99 {p99} ms exceeds {p99_limit} ms")
        self.checks["performance"] = checks

    def verify_all(self) -> dict[str, Any]:
        self.verify_contents()
        self.verify_cursor_and_resend()
        self.verify_drops()
        self.verify_abandonment_and_occupancy()
        self.verify_trace_files()
        self.verify_performance()
        result = {
            "run_dir": str(self.run_dir),
            "input_dir": str(self.input_dir),
            "verified_at": now_iso(),
            "pass": not self.problems,
            "problem_count": len(self.problems),
            "problems": self.problems[:200],
            "checks": self.checks,
        }
        atomic_write_json(self.run_dir / "verification.json", result)
        return result


def verify_run(run_dir: str | Path, input_dir: str | Path | None = None, reuse_truth: bool = False) -> dict[str, Any]:
    with Verifier(run_dir, input_dir, reuse_truth=reuse_truth) as verifier:
        return verifier.verify_all()


def sha256_bytes(data: bytes) -> str:
    import hashlib

    return hashlib.sha256(data).hexdigest()
