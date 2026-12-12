from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path
from typing import Any, Iterable

from .calibration import calibrate
from .chains import build_chains
from .extractor import ExtractionContext, Extractor
from .io import load_dataset
from .metrics import (
    AnnotationEvaluator,
    chain_metrics,
    evidence_metrics,
    mode_consistency,
)
from .model import AnnotationEvent, Athlete, Record
from .resources import Timer, peak_rss_mib
from .store import (
    connect,
    initialize,
    write_athlete_day,
    write_athletes,
    write_chains,
    write_events,
    write_mentions,
    write_meta,
    write_records,
    write_unbound,
)


def _j(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _write_jsonl(path: Path, rows: Iterable[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(_j(row))
            fh.write("\n")


def _merge_mentions(record_athletes: list[dict[str, Any]], record: Record) -> list[dict[str, Any]]:
    merged: dict[tuple[str, str], dict[str, Any]] = {}
    for mention in record_athletes:
        aid = mention.get("athlete_id")
        if not aid:
            continue
        key = (aid, str(mention.get("source", "text")))
        if key in merged:
            continue
        item = dict(mention)
        item["record_id"] = record.record_id
        item["date"] = record.date
        merged[key] = item
    return list(merged.values())


def _athlete_day_views(records: list[Record], mentions: list[dict[str, Any]],
                       athletes: list[Athlete], chains: list[dict[str, Any]],
                       unbound: list[dict[str, Any]]) -> list[dict[str, Any]]:
    athlete_names = {a.athlete_id: a.name for a in athletes}
    record_counts: dict[tuple[str, str], int] = defaultdict(int)
    record_ids: dict[tuple[str, str], set[str]] = defaultdict(set)
    for mention in mentions:
        aid = mention.get("athlete_id")
        date = mention.get("date")
        if aid and date:
            record_counts[(aid, date)] += 1
            record_ids[(aid, date)].add(mention["record_id"])

    chains_by_day: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for chain in chains:
        chains_by_day[(chain["athlete_id"], chain["date"])].append(chain)
    unbound_by_day: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for event in unbound:
        if event.get("athlete_id"):
            unbound_by_day[(event["athlete_id"], event.get("date"))].append(event)

    keys = sorted(set(record_counts) | set(chains_by_day) | set(unbound_by_day), key=lambda x: (x[0], x[1]))
    views: list[dict[str, Any]] = []
    for aid, date in keys:
        day_chains = sorted(
            chains_by_day.get((aid, date), []),
            key=lambda c: (c.get("sequence_id", ""), c.get("chain_id", "")),
        )
        windows: list[dict[str, Any]] = []
        bound_count = pending_count = 0
        for chain in day_chains:
            for node in chain.get("nodes", []):
                actions = []
                for event in node.get("events", []):
                    actions.append(
                        {
                            "event_id": event.get("event_id"),
                            "record_id": event.get("record_id"),
                            "mode": event.get("mode"),
                            "action_type": event.get("action_type"),
                            "action_code": event.get("action_code"),
                            "rate_level": event.get("rate_level"),
                            "rate_value": event.get("rate_value"),
                            "speed_response": event.get("speed_response"),
                            "speed_label": event.get("speed_label"),
                            "source_text": event.get("source_text"),
                            "predicate_start": event.get("predicate_start"),
                            "predicate_end": event.get("predicate_end"),
                            "status": event.get("status"),
                            "missing_arguments": event.get("missing_arguments", []),
                        }
                    )
                pending = sum(1 for a in actions if a["status"] == "pending_supplement")
                bound = len(actions) - pending
                windows.append(
                    {
                        "node_id": node.get("node_id"),
                        "sequence_id": chain.get("sequence_id"),
                        "time_window": node.get("time_window"),
                        "time_key": node.get("time_key"),
                        "status": "partial_pending" if pending and bound else ("pending_supplement" if pending else "ready"),
                        "actions": actions,
                        "bound_count": bound,
                        "pending_count": pending,
                    }
                )
                bound_count += bound
                pending_count += pending
        if not day_chains:
            bound_count = 0
            pending_count = 0
        status = "ready"
        message = ""
        if record_counts.get((aid, date), 0) > 0 and bound_count == 0:
            status = "pending_supplement"
            message = "当日有记录，但没有任何论元完整的已绑定事件；需按待补录清单补录。"
        elif pending_count > 0:
            status = "partial_pending"
            message = "当日已有部分事件入链，仍有事件待补录。"
        elif not day_chains:
            status = "pending_supplement"
            message = "当日有记录，但没有抽出可入链的动作事件；请人工复核原句。"
        pending_events = [
            {
                "event_id": e.get("event_id"),
                "record_id": e.get("record_id"),
                "missing_arguments": e.get("missing_arguments"),
                "predicate_start": e.get("predicate_start"),
                "predicate_end": e.get("predicate_end"),
                "source_text": e.get("source_text"),
            }
            for e in unbound_by_day.get((aid, date), [])
        ]
        views.append(
            {
                "athlete_id": aid,
                "athlete_name": athlete_names.get(aid, aid),
                "date": date,
                "status": status,
                "message": message,
                "record_count": len(record_ids.get((aid, date), set())),
                "record_ids": sorted(record_ids.get((aid, date), set())),
                "bound_count": bound_count,
                "pending_count": pending_count,
                "windows": windows,
                "pending_events": pending_events,
                "no_training_shown": False,
            }
        )
    return views


def _validation(records: list[Record], events: list[dict[str, Any]], chains: list[dict[str, Any]],
                unbound: list[dict[str, Any]], annotations: list[AnnotationEvent],
                views: list[dict[str, Any]], context: ExtractionContext, elapsed_s: float,
                rss_mib: float, calibration_report: dict[str, Any] | None) -> dict[str, Any]:
    annotation_metrics = (
        AnnotationEvaluator(events, annotations, context.alias_index).evaluate()
        if annotations else None
    )
    evidence = evidence_metrics(events)
    chain = chain_metrics(events, chains, unbound)
    modes = mode_consistency(records, events)
    view_errors = sum(
        1 for view in views
        if view.get("record_count", 0) > 0
        and view.get("status") in ("NO_RECORD", "NO_TRAINING", "no_training")
    )
    pending_view_ok = all(
        not (view.get("record_count", 0) > 0 and view.get("bound_count", 0) == 0)
        or view.get("status") == "pending_supplement"
        for view in views
    )
    resource_ok = (
        (elapsed_s <= 240 and rss_mib <= 512)
        or (rss_mib <= 320 and elapsed_s <= 360)
    )
    checks = {
        "annotation_metrics": annotation_metrics,
        "evidence": evidence,
        "chains": chain,
        "mode_consistency": modes,
        "athlete_day_view": {
            "views": len(views),
            "silent_no_training_count": view_errors,
            "pending_status_rule_passed": pending_view_ok,
            "passed": view_errors == 0 and pending_view_ok,
        },
        "resources": {
            "elapsed_seconds": round(elapsed_s, 6),
            "peak_rss_mib": round(rss_mib, 3),
            "combination_a": elapsed_s <= 240 and rss_mib <= 512,
            "combination_b": rss_mib <= 320 and elapsed_s <= 360,
            "passed": resource_ok,
        },
    }
    required_ok = (
        evidence["passed"]
        and chain["passed"]
        and modes["passed"]
        and checks["athlete_day_view"]["passed"]
        and resource_ok
        and (annotation_metrics is None or annotation_metrics["passed"])
    )
    checks["all_required_checks_passed"] = bool(required_ok)
    if calibration_report is not None:
        checks["calibration"] = calibration_report
    return checks


def run_pipeline(input_dir: str | Path, output_dir: str | Path,
                 records_paths: Iterable[str] = (), annotation_paths: Iterable[str] = (),
                 roster_paths: Iterable[str] = (), position_paths: Iterable[str] = ()) -> dict[str, Any]:
    timer = Timer()
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    records, annotations, athletes, discovered = load_dataset(
        input_dir, records_paths, annotation_paths, roster_paths, position_paths
    )
    if not athletes:
        athletes = []
    base_context = ExtractionContext.build(athletes)
    calibration = calibrate(records, annotations, base_context) if annotations else None
    labels = calibration.labels if calibration else {}
    context = ExtractionContext.build(athletes, labels)
    extractor = Extractor(context)

    parse_path = out / "parse.jsonl"
    events: list[dict[str, Any]] = []
    mentions_for_store: list[dict[str, Any]] = []
    with parse_path.open("w", encoding="utf-8") as parse_fh:
        for record in records:
            result = extractor.parse_record(record)
            parse_fh.write(_j(result["parse"]))
            parse_fh.write("\n")
            events.extend(result["events"])
            mentions_for_store.extend(_merge_mentions(result["record_athletes"], record))

    chains, unbound = build_chains(events)
    chain_links: dict[str, tuple[str, str, int]] = {}
    for chain in chains:
        for node in chain.get("nodes", []):
            for event in node.get("events", []):
                chain_links[event["event_id"]] = (chain["chain_id"], node["node_id"], node["node_index"])
    for event in events:
        if event["event_id"] in chain_links:
            chain_id, node_id, node_index = chain_links[event["event_id"]]
            event["chain_id"] = chain_id
            event["node_id"] = node_id
            event["node_index"] = node_index

    views = _athlete_day_views(records, mentions_for_store, athletes, chains, unbound)
    _write_jsonl(out / "events.jsonl", events)
    _write_jsonl(out / "unbound.jsonl", unbound)
    _write_jsonl(out / "chains.jsonl", chains)
    _write_jsonl(out / "athlete_day.jsonl", views)
    if calibration:
        (out / "calibration.json").write_text(
            json.dumps(calibration.report, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    db_path = out / "rowing_events.sqlite3"
    if db_path.exists():
        db_path.unlink()
    conn = connect(db_path)
    initialize(conn)
    write_athletes(conn, athletes)
    write_records(conn, records, parse_path)
    write_mentions(conn, mentions_for_store)
    write_events(conn, events)
    write_unbound(conn, unbound)
    write_chains(conn, chains)
    write_athlete_day(conn, views)

    elapsed_before_validation = timer.elapsed()
    rss = peak_rss_mib()
    validation = _validation(
        records, events, chains, unbound, annotations, views, context,
        elapsed_before_validation, rss, calibration.report if calibration else None,
    )
    elapsed = timer.elapsed()
    rss = max(rss, peak_rss_mib())
    # 最终时间也纳入资源组合判定。
    validation["resources"]["elapsed_seconds"] = elapsed
    validation["resources"]["combination_a"] = elapsed <= 240 and rss <= 512
    validation["resources"]["combination_b"] = rss <= 320 and elapsed <= 360
    validation["resources"]["peak_rss_mib"] = rss
    validation["resources"]["passed"] = (
        validation["resources"]["combination_a"] or validation["resources"]["combination_b"]
    )
    if validation["resources"]["passed"]:
        validation["all_required_checks_passed"] = all(
            [
                validation["evidence"]["passed"],
                validation["chains"]["passed"],
                validation["mode_consistency"]["passed"],
                validation["athlete_day_view"]["passed"],
                validation["annotation_metrics"] is None or validation["annotation_metrics"]["passed"],
            ]
        )
    else:
        validation["all_required_checks_passed"] = False

    summary = {
        "records": len(records),
        "annotations": len(annotations),
        "athletes": len(athletes),
        "events": len(events),
        "bound_events": sum(1 for e in events if e.get("complete")),
        "pending_events": sum(1 for e in events if not e.get("complete")),
        "chains": len(chains),
        "unbound": len(unbound),
        "athlete_day_views": len(views),
        "input_files": {k: [str(x) for x in v] for k, v in discovered.items()},
        "outputs": {
            "db": str(db_path),
            "parse": str(parse_path),
            "events": str(out / "events.jsonl"),
            "unbound": str(out / "unbound.jsonl"),
            "chains": str(out / "chains.jsonl"),
            "athlete_day": str(out / "athlete_day.jsonl"),
            "validation": str(out / "validation.json"),
            "summary": str(out / "summary.json"),
        },
        "performance": {
            "elapsed_seconds": elapsed,
            "peak_rss_mib": rss,
            "runtime_limit_seconds": 240 if rss <= 512 else 360,
            "memory_limit_mib": 512 if elapsed <= 240 else 320,
        },
        "validation": validation,
    }
    write_meta(
        conn,
        {
            "summary": summary,
            "validation": validation,
            "calibration": calibration.report if calibration else None,
        },
    )
    conn.commit()
    conn.close()
    (out / "validation.json").write_text(json.dumps(validation, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary
