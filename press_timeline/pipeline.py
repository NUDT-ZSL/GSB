"""End-to-end command-line workbench pipeline."""

from __future__ import annotations

import json
import platform
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import GRAPH_SCHEMA_VERSION, __version__
from .clustering import build_merge_clusters, build_report_profile, compare_report_pair
from .evaluation import evaluate_gold, load_gold, render_self_check_markdown
from .event_extractor import extract_events
from .graph_builder import build_relation_graph, render_graph_markdown, render_dot
from .input_loader import (
    block_source_coordinates,
    build_anchor,
    classify_block,
    load_issues,
    load_ocr_blocks,
    sha256_file,
)
from .persistence import (
    json_dump,
    verify_written_graph,
    write_csv,
    write_text,
)
from .time_parser import ReadingText, detect_time_mentions, normalize_mention, split_sentences

DEFAULT_OCR = "data/input/ocr_newspaper.txt"
DEFAULT_ISSUES = "data/input/issues.csv"
DEFAULT_GOLD = "data/input/event_time_gold.json"
DEFAULT_OUTPUT = "output"


TIME_CSV_FIELDS = [
    "time_id", "block_id", "issue_id", "issue_no", "source_file", "source_line",
    "source_column", "section", "page", "column", "position", "bbox",
    "surface", "pattern_id", "time_type", "time_category", "conversion_status",
    "date_start", "date_end", "granularity", "anchor_issue_id", "anchor_publish_date",
    "offset_direction", "offset_unit", "offset_amount", "offset_signed",
    "offset_description", "interval_boundary_rule", "time_qualifier",
    "conversion_reason", "char_start", "char_end", "raw_char_start", "raw_char_end",
    "sentence_id", "sentence",
]

EVENT_CSV_FIELDS = [
    "event_id", "block_id", "issue_id", "sentence_id", "segment_index",
    "event_type", "text", "sentence_text", "persons", "locations",
    "action_phrases", "action_verbs", "time_anchor_ids", "primary_time_anchor_id",
    "time_status", "time_start", "time_end", "time_granularity", "anchor_binding",
    "source_file", "raw_line", "raw_column", "char_start", "char_end", "bbox",
]

PAIR_CSV_FIELDS = [
    "pair_key", "a_block_id", "b_block_id", "a_issue_id", "b_issue_id",
    "a_publish_date", "b_publish_date", "decision", "similarity_score",
    "best_event_score", "block_similarity", "best_event_a_id", "best_event_b_id",
    "best_event_a_text", "best_event_b_text", "time_state", "time_overlap",
    "gap_days", "similarity_evidence", "conflict_points",
]


def _time_csv_row(record: dict[str, Any]) -> dict[str, Any]:
    coord = record.get("source_coordinates", {})
    row = {key: record.get(key) for key in TIME_CSV_FIELDS if key not in {"issue_id", "issue_no", "source_file", "source_line", "source_column", "section", "page", "column", "position", "bbox"}}
    row.update(
        {
            "issue_id": coord.get("issue_id"),
            "issue_no": coord.get("issue_no"),
            "source_file": coord.get("source_file"),
            "source_line": record.get("source_file_line") or record.get("source_line"),
            "source_column": record.get("source_file_column") or record.get("source_column"),
            "section": coord.get("section"),
            "page": coord.get("page"),
            "column": coord.get("column"),
            "position": coord.get("position"),
            "bbox": coord.get("bbox"),
        }
    )
    return row


def _event_csv_row(event: dict[str, Any]) -> dict[str, Any]:
    coord = event.get("source_coordinates", {})
    interval = event.get("time_interval") or {}
    return {
        "event_id": event["event_id"],
        "block_id": event["block_id"],
        "issue_id": coord.get("issue_id"),
        "sentence_id": event["sentence_id"],
        "segment_index": event["segment_index"],
        "event_type": event["event_type"],
        "text": event["text"],
        "sentence_text": event["sentence_text"],
        "persons": "；".join(event.get("persons", [])),
        "locations": "；".join(event.get("locations", [])),
        "action_phrases": "；".join(event.get("action_phrases", [])),
        "action_verbs": "；".join(event.get("action_verbs", [])),
        "time_anchor_ids": "；".join(event.get("time_anchor_ids", [])),
        "primary_time_anchor_id": event.get("primary_time_anchor_id"),
        "time_status": event.get("time_status"),
        "time_start": interval.get("date_start"),
        "time_end": interval.get("date_end"),
        "time_granularity": interval.get("granularity"),
        "anchor_binding": event.get("anchor_binding"),
        "source_file": coord.get("source_file"),
        "raw_line": coord.get("source_file_line") or coord.get("raw_line"),
        "raw_column": coord.get("source_file_column") or coord.get("raw_column"),
        "char_start": coord.get("char_start"),
        "char_end": coord.get("char_end"),
        "bbox": coord.get("bbox"),
    }


def _pair_csv_row(decision: dict[str, Any]) -> dict[str, Any]:
    best = decision.get("best_event_pair") or {}
    time_relation = decision.get("time_relation") or {}
    return {
        "pair_key": decision["pair_key"],
        "a_block_id": decision["a_block_id"],
        "b_block_id": decision["b_block_id"],
        "a_issue_id": decision.get("a_issue_id"),
        "b_issue_id": decision.get("b_issue_id"),
        "a_publish_date": decision.get("a_publish_date"),
        "b_publish_date": decision.get("b_publish_date"),
        "decision": decision["decision"],
        "similarity_score": decision["similarity_score"],
        "best_event_score": decision["best_event_score"],
        "block_similarity": decision["block_similarity"],
        "best_event_a_id": best.get("event_a_id"),
        "best_event_b_id": best.get("event_b_id"),
        "best_event_a_text": best.get("event_a_text"),
        "best_event_b_text": best.get("event_b_text"),
        "time_state": time_relation.get("state"),
        "time_overlap": time_relation.get("overlap"),
        "gap_days": time_relation.get("gap_days"),
        "similarity_evidence": " / ".join(decision.get("similarity_evidence", [])),
        "conflict_points": " / ".join(decision.get("conflict_points", [])),
    }


def _file_info(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"path": str(path), "exists": False}
    return {
        "path": str(path),
        "bytes": path.stat().st_size,
        "sha256": sha256_file(path),
    }


def run_workbench(
    ocr_path: str | Path = DEFAULT_OCR,
    issues_path: str | Path = DEFAULT_ISSUES,
    gold_path: str | Path | None = DEFAULT_GOLD,
    output_dir: str | Path = DEFAULT_OUTPUT,
    tolerance_days: int = 0,
) -> dict[str, Any]:
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)

    issues = load_issues(issues_path)
    blocks = load_ocr_blocks(ocr_path)
    gold = load_gold(gold_path) if gold_path and Path(gold_path).exists() else None

    source_fingerprint: dict[str, str] = {
        "ocr_newspaper": sha256_file(ocr_path),
        "issues_csv": sha256_file(issues_path),
    }
    if gold_path and Path(gold_path).exists():
        source_fingerprint["gold_sample"] = sha256_file(gold_path)

    source_by_block: dict[str, dict[str, Any]] = {}
    excluded_blocks: list[dict[str, Any]] = []
    time_records: list[dict[str, Any]] = []
    events: list[dict[str, Any]] = []
    runtime_blocks: list[dict[str, Any]] = []

    time_counter = 0
    event_counter = 0

    for block in blocks:
        anchor = build_anchor(block, issues)
        source = block_source_coordinates(block, anchor)
        source_by_block[block["block_id"]] = source
        is_news, exclusion_reason = classify_block(block, anchor)
        if not is_news:
            excluded_blocks.append(
                {
                    "block_id": block["block_id"],
                    "decision": "isolated_non_news",
                    "reason": exclusion_reason,
                    "source_coordinates": source,
                }
            )
            continue

        runtime_block = dict(block)
        runtime_block.update(
            {
                "issue_id": anchor.get("issue_id"),
                "publish_date": anchor.get("publish_date"),
                "anchor_status": anchor.get("status"),
                "anchor_reason": anchor.get("reason"),
                "source_coordinates": source,
            }
        )

        reading = ReadingText.from_raw(block.get("text", ""))
        sentences = split_sentences(reading.text)
        mentions = detect_time_mentions(block, reading, sentences)

        for mention in mentions:
            time_counter += 1
            time_id = f"TIME-{time_counter:04d}"
            mention["time_id"] = time_id
            normalization = normalize_mention(mention, anchor)
            mention.update(normalization)
            sentence_id = (
                f"{block['block_id']}#S{mention['sentence_index'] + 1:02d}"
                if mention["sentence_index"] >= 0
                else None
            )
            time_record = {
                "time_id": time_id,
                "block_id": block["block_id"],
                "source_coordinates": source,
                "surface": mention["surface"],
                "pattern_id": mention["pattern_id"],
                "char_start": mention["start"],
                "char_end": mention["end"],
                "raw_char_start": mention["raw_start"],
                "raw_char_end": mention["raw_end"],
                "source_line": mention["raw_line"],
                "source_column": mention["raw_column"],
                "source_block_line": mention["raw_line"],
                "source_block_column": mention["raw_column"],
                "source_file_line": (
                    int(source["header_line"]) + mention["raw_line"]
                    if source.get("header_line") is not None
                    else None
                ),
                "source_file_column": mention["raw_column"],
                "sentence_index": mention["sentence_index"],
                "sentence_id": sentence_id,
                "sentence": mention["sentence"],
                "parsed_groups": mention["groups"],
                **normalization,
            }
            time_records.append(time_record)

        block_events = extract_events(block, reading, sentences, mentions)
        for event in block_events:
            event_counter += 1
            event["event_id"] = f"EVT-{event_counter:04d}"
            event["source_coordinates"].update(
                {
                    "issue_id": source.get("issue_id"),
                    "issue_no": source.get("issue_no"),
                    "section": source.get("section"),
                    "page": source.get("page"),
                    "column": source.get("column"),
                    "position": source.get("position"),
                    "header_line": source.get("header_line"),
                    "source_file_line": (
                        int(source["header_line"]) + event["source_coordinates"].get("raw_line", 0)
                        if source.get("header_line") is not None
                        else None
                    ),
                    "source_file_column": event["source_coordinates"].get("raw_column"),
                }
            )
            events.append(event)

        runtime_blocks.append(
            {"block": runtime_block, "reading": reading, "events": block_events, "profile": None}
        )

    anchor_to_event_ids: dict[str, list[str]] = {}
    for event in events:
        for anchor_id in event.get("time_anchor_ids", []):
            anchor_to_event_ids.setdefault(anchor_id, []).append(event["event_id"])
    for record in time_records:
        record["bound_event_ids"] = anchor_to_event_ids.get(record["time_id"], [])

    events_by_block = {item["block"]["block_id"]: item["events"] for item in runtime_blocks}
    for item in runtime_blocks:
        item["profile"] = build_report_profile(
            item["block"], item["events"], item["reading"].text
        )

    decisions: list[dict[str, Any]] = []
    for index, left in enumerate(runtime_blocks):
        for right in runtime_blocks[index + 1:]:
            block_a = left["block"]
            block_b = right["block"]
            if block_a.get("issue_id") == block_b.get("issue_id"):
                continue
            decisions.append(
                compare_report_pair(
                    block_a,
                    block_b,
                    left["events"],
                    right["events"],
                    left["profile"],
                    right["profile"],
                )
            )

    clusters = build_merge_clusters(
        [item["block"] for item in runtime_blocks], decisions, events_by_block
    )
    ambiguous_pairs = [decision for decision in decisions if decision["decision"] == "ambiguous"]
    unresolved_time_records = [
        record for record in time_records if record.get("conversion_status") != "converted"
    ]

    graph = build_relation_graph(
        events, decisions, clusters, ambiguous_pairs, source_fingerprint
    )

    evaluation = None
    if gold is not None:
        evaluation = evaluate_gold(
            gold,
            time_records,
            decisions,
            source_by_block,
            default_tolerance_days=tolerance_days,
        )

    time_json_path = output / "time_normalization.json"
    events_json_path = output / "events.json"
    graph_path = output / "relation_graph.json"
    decisions_json_path = output / "merge_decisions.json"
    clusters_json_path = output / "report_merge_clusters.json"
    unresolved_json_path = output / "unresolved_time_expressions.json"
    ambiguous_json_path = output / "ambiguous_reports.json"
    excluded_json_path = output / "excluded_blocks.json"
    blocks_csv_path = output / "news_blocks.csv"

    json_dump(
        time_json_path,
        {
            "format": "press-timeline-time-normalization",
            "schema_version": GRAPH_SCHEMA_VERSION,
            "record_count": len(time_records),
            "anchor_policy": "issue_publication_date_is_unique_conversion_anchor",
            "records": time_records,
        },
    )
    write_csv(output / "time_normalization.csv", [_time_csv_row(r) for r in time_records], TIME_CSV_FIELDS)

    json_dump(
        events_json_path,
        {
            "format": "press-timeline-events",
            "schema_version": GRAPH_SCHEMA_VERSION,
            "event_count": len(events),
            "events": events,
        },
    )
    write_csv(output / "events.csv", [_event_csv_row(event) for event in events], EVENT_CSV_FIELDS)

    json_dump(graph_path, graph)
    write_text(output / "relation_graph.dot", render_dot(graph))
    write_text(output / "relation_graph.md", render_graph_markdown(graph))

    json_dump(
        decisions_json_path,
        {
            "format": "press-timeline-pair-decisions",
            "schema_version": GRAPH_SCHEMA_VERSION,
            "pair_count": len(decisions),
            "decisions": decisions,
        },
    )
    write_csv(output / "merge_decisions.csv", [_pair_csv_row(d) for d in decisions], PAIR_CSV_FIELDS)
    json_dump(
        clusters_json_path,
        {
            "format": "press-timeline-merge-clusters",
            "schema_version": GRAPH_SCHEMA_VERSION,
            "cluster_count": len(clusters),
            "clusters": clusters,
        },
    )

    json_dump(
        unresolved_json_path,
        {
            "format": "press-timeline-unresolved-times",
            "schema_version": GRAPH_SCHEMA_VERSION,
            "count": len(unresolved_time_records),
            "records": unresolved_time_records,
        },
    )
    write_csv(
        output / "unresolved_time_expressions.csv",
        [_time_csv_row(record) for record in unresolved_time_records],
        TIME_CSV_FIELDS,
    )

    json_dump(
        ambiguous_json_path,
        {
            "format": "press-timeline-ambiguous-reports",
            "schema_version": GRAPH_SCHEMA_VERSION,
            "count": len(ambiguous_pairs),
            "pairs": ambiguous_pairs,
        },
    )
    write_csv(
        output / "ambiguous_reports.csv",
        [_pair_csv_row(pair) for pair in ambiguous_pairs],
        PAIR_CSV_FIELDS,
    )

    json_dump(
        excluded_json_path,
        {
            "format": "press-timeline-excluded-blocks",
            "schema_version": GRAPH_SCHEMA_VERSION,
            "count": len(excluded_blocks),
            "blocks": excluded_blocks,
        },
    )
    write_csv(
        output / "excluded_blocks.csv",
        [
            {
                "block_id": item["block_id"],
                "decision": item["decision"],
                "reason": item["reason"],
                "source_file": item["source_coordinates"].get("source_file"),
                "section": item["source_coordinates"].get("section"),
                "page": item["source_coordinates"].get("page"),
                "column": item["source_coordinates"].get("column"),
                "position": item["source_coordinates"].get("position"),
                "header_line": item["source_coordinates"].get("header_line"),
            }
            for item in excluded_blocks
        ],
        ["block_id", "decision", "reason", "source_file", "section", "page", "column", "position", "header_line"],
    )

    block_rows = []
    time_count_by_block = {record["block_id"]: 0 for record in time_records}
    for record in time_records:
        time_count_by_block[record["block_id"]] = time_count_by_block.get(record["block_id"], 0) + 1
    for item in runtime_blocks:
        block = item["block"]
        coord = block["source_coordinates"]
        block_rows.append(
            {
                "block_id": block["block_id"],
                "issue_id": block.get("issue_id"),
                "issue_no": coord.get("issue_no"),
                "publish_date": block.get("publish_date"),
                "anchor_status": block.get("anchor_status"),
                "section": coord.get("section"),
                "page": coord.get("page"),
                "column": coord.get("column"),
                "position": coord.get("position"),
                "bbox": coord.get("bbox"),
                "source_file": coord.get("source_file"),
                "header_line": coord.get("header_line"),
                "text_line_start": coord.get("text_line_start"),
                "text_line_end": coord.get("text_line_end"),
                "text_chars": len(block.get("text", "")),
                "time_expression_count": time_count_by_block.get(block["block_id"], 0),
                "event_count": len(item["events"]),
            }
        )
    write_csv(
        blocks_csv_path,
        block_rows,
        [
            "block_id", "issue_id", "issue_no", "publish_date", "anchor_status",
            "section", "page", "column", "position", "bbox", "source_file",
            "header_line", "text_line_start", "text_line_end", "text_chars",
            "time_expression_count", "event_count",
        ],
    )

    replay_check = verify_written_graph(graph, graph_path)
    json_dump(output / "replay_check.json", replay_check)

    if evaluation is not None:
        self_check_report: dict[str, Any] = {
            "format": "press-timeline-self-check",
            "schema_version": GRAPH_SCHEMA_VERSION,
            "workbench_version": __version__,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "inputs": source_fingerprint,
            "tolerance_days": tolerance_days,
            **evaluation,
            "unresolved_time_expressions": [
                {
                    "time_id": record["time_id"],
                    "block_id": record["block_id"],
                    "surface": record["surface"],
                    "pattern_id": record["pattern_id"],
                    "conversion_reason": record.get("conversion_reason"),
                    "source_coordinates": record.get("source_coordinates"),
                    "source_line": record.get("source_line"),
                    "source_column": record.get("source_column"),
                    "source_file_line": record.get("source_file_line"),
                    "source_file_column": record.get("source_file_column"),
                }
                for record in unresolved_time_records
            ],
            "ambiguous_reports": ambiguous_pairs,
            "replay_verification": replay_check,
        }
        json_dump(output / "self_check_report.json", self_check_report)
        write_text(output / "self_check_report.md", render_self_check_markdown(self_check_report))
    else:
        simple_report = {
            "format": "press-timeline-self-check",
            "schema_version": GRAPH_SCHEMA_VERSION,
            "gold_provided": False,
            "counts": graph["counts"],
            "replay_verification": replay_check,
        }
        json_dump(output / "self_check_report.json", simple_report)
        write_text(
            output / "self_check_report.md",
            "# 自检报告\n\n未提供金标样本，已完成管线运行与图谱重读校验。\n",
        )

    output_files = [
        "time_normalization.json", "time_normalization.csv",
        "events.json", "events.csv", "relation_graph.json", "relation_graph.dot",
        "relation_graph.md", "merge_decisions.json", "merge_decisions.csv",
        "report_merge_clusters.json", "unresolved_time_expressions.json",
        "unresolved_time_expressions.csv", "ambiguous_reports.json",
        "ambiguous_reports.csv", "excluded_blocks.json", "excluded_blocks.csv",
        "news_blocks.csv", "replay_check.json", "self_check_report.json",
        "self_check_report.md",
    ]
    manifest = {
        "workbench_version": __version__,
        "schema_versions": {
            "relation_graph": GRAPH_SCHEMA_VERSION,
            "output_bundle": GRAPH_SCHEMA_VERSION,
        },
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "python_version": sys.version.split()[0],
        "platform": platform.platform(),
        "command_arguments": sys.argv[1:],
        "inputs": source_fingerprint,
        "counts": graph["counts"],
        "excluded_block_count": len(excluded_blocks),
        "replay_check": replay_check,
        "output_files": {name: _file_info(output / name) for name in output_files},
    }
    json_dump(output / "run_manifest.json", manifest)

    return {
        "output_dir": str(output),
        "counts": graph["counts"],
        "evaluation": evaluation,
        "replay_check": replay_check,
        "time_records": time_records,
        "events": events,
        "decisions": decisions,
        "clusters": clusters,
    }
