"""Acceptance metrics for region IoU, table structure, and continuation F1."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Sequence

from .geometry import BBox, iou


def evaluate(
    ground_truth_path: Path,
    output_dir: Path,
) -> dict[str, Any]:
    truth = _load_json(ground_truth_path)
    regions_output = _load_json(output_dir / "regions.json")
    cells_output = _load_json(output_dir / "cells.json")
    merged_output = _load_json(output_dir / "merged_tables.json")
    quality_output = _load_json(output_dir / "quality_consistency.json")

    truth_pages = {page["logical_page_id"]: page for page in truth.get("pages", [])}
    predicted_region_pages = {
        document["logical_page_id"]: document
        for document in regions_output.get("documents", [])
    }
    predicted_cell_pages = {
        document["logical_page_id"]: document
        for document in cells_output.get("documents", [])
    }
    region_metrics = _region_metrics(truth_pages, predicted_region_pages)
    structure_metrics, table_mapping = _structure_metrics(
        truth_pages, predicted_cell_pages
    )
    continuation_metrics = _continuation_metrics(
        truth, merged_output, table_mapping
    )
    consistency = {
        "all_consistent": bool(quality_output.get("all_consistent")),
        "papers": quality_output.get("papers", []),
    }
    passed = (
        region_metrics["mean_iou"] >= 0.85
        and structure_metrics["accuracy"] >= 0.95
        and continuation_metrics["f1"] >= 0.90
        and consistency["all_consistent"]
    )
    return {
        "schema_version": "1.0",
        "ground_truth": str(ground_truth_path),
        "outputs": str(output_dir),
        "regions": region_metrics,
        "table_structure": structure_metrics,
        "continuation_merge": continuation_metrics,
        "quality_consistency": consistency,
        "passed": passed,
    }


def _region_metrics(
    truth_pages: dict[str, dict[str, Any]],
    predicted_pages: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    records = []
    ious = []
    true_positive = false_positive = false_negative = 0
    for page_id, truth_page in sorted(truth_pages.items()):
        truth_regions = truth_page.get("regions", [])
        predicted_document = predicted_pages.get(page_id)
        predicted_regions = predicted_document.get("regions", []) if predicted_document else []
        used: set[int] = set()
        for truth_region in truth_regions:
            options = []
            truth_box = BBox.from_value(truth_region["bbox"])
            for index, predicted in enumerate(predicted_regions):
                if index in used or predicted["kind"] != truth_region["kind"]:
                    continue
                options.append((iou(truth_box, BBox.from_value(predicted["bbox"])), index))
            if not options:
                false_negative += 1
                records.append(
                    {
                        "page_id": page_id,
                        "kind": truth_region["kind"],
                        "truth_bbox": truth_box.as_list(2),
                        "predicted_bbox": None,
                        "iou": 0.0,
                        "matched": False,
                    }
                )
                continue
            best_iou, best_index = max(options)
            used.add(best_index)
            predicted_region = predicted_regions[best_index]
            matched = best_iou >= 0.5
            if matched:
                true_positive += 1
                ious.append(best_iou)
            else:
                false_negative += 1
            records.append(
                {
                    "page_id": page_id,
                    "kind": truth_region["kind"],
                    "truth_bbox": truth_box.as_list(2),
                    "predicted_bbox": predicted_region["bbox"],
                    "region_id": predicted_region["id"],
                    "iou": round(best_iou, 4),
                    "matched": matched,
                }
            )
        false_positive += max(0, len(predicted_regions) - len(used))
    precision = true_positive / (true_positive + false_positive) if true_positive + false_positive else 0.0
    recall = true_positive / (true_positive + false_negative) if true_positive + false_negative else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {
        "true_positive": true_positive,
        "false_positive": false_positive,
        "false_negative": false_negative,
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
        "mean_iou": round(sum(ious) / len(ious), 4) if ious else 0.0,
        "min_iou": round(min(ious), 4) if ious else 0.0,
        "matches": records,
    }


def _structure_metrics(
    truth_pages: dict[str, dict[str, Any]],
    predicted_pages: dict[str, dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, str]]:
    table_mapping: dict[str, str] = {}
    records = []
    exact = 0
    total = 0
    for page_id, truth_page in sorted(truth_pages.items()):
        truth_tables = truth_page.get("tables", [])
        predicted_document = predicted_pages.get(page_id)
        predicted_tables = predicted_document.get("tables", []) if predicted_document else []
        used: set[int] = set()
        for truth_table in truth_tables:
            total += 1
            truth_box = BBox.from_value(truth_table["bbox"])
            options = []
            for index, predicted in enumerate(predicted_tables):
                if index in used:
                    continue
                options.append((iou(truth_box, BBox.from_value(predicted["bbox"])), index))
            if not options:
                records.append(
                    {
                        "page_id": page_id,
                        "truth_table_id": truth_table["table_id"],
                        "predicted_table_id": None,
                        "matched": False,
                        "reason": "no_predicted_table",
                    }
                )
                continue
            best_iou, best_index = max(options)
            used.add(best_index)
            predicted_table = predicted_tables[best_index]
            table_mapping[predicted_table["id"]] = truth_table["table_id"]
            truth_signature = sorted(
                (
                    cell["row"],
                    cell["col"],
                    cell["rowspan"],
                    cell["colspan"],
                )
                for cell in truth_table.get("cells", [])
            )
            predicted_signature = sorted(
                (cell["row"], cell["col"], cell["rowspan"], cell["colspan"])
                for cell in predicted_table.get("cells", [])
            )
            counts_match = (
                truth_table["n_rows"] == predicted_table["n_rows"]
                and truth_table["n_cols"] == predicted_table["n_cols"]
            )
            spans_match = truth_signature == predicted_signature
            matched = counts_match and spans_match and best_iou >= 0.5
            if matched:
                exact += 1
            records.append(
                {
                    "page_id": page_id,
                    "truth_table_id": truth_table["table_id"],
                    "predicted_table_id": predicted_table["id"],
                    "bbox_iou": round(best_iou, 4),
                    "truth_rows": truth_table["n_rows"],
                    "predicted_rows": predicted_table["n_rows"],
                    "truth_cols": truth_table["n_cols"],
                    "predicted_cols": predicted_table["n_cols"],
                    "counts_match": counts_match,
                    "merged_cell_structure_match": spans_match,
                    "matched": matched,
                }
            )
    return {
        "tables": total,
        "exact_matches": exact,
        "accuracy": round(exact / total, 4) if total else 0.0,
        "matches": records,
    }, table_mapping


def _continuation_metrics(
    truth: dict[str, Any],
    merged_output: dict[str, Any],
    table_mapping: dict[str, str],
) -> dict[str, Any]:
    truth_pairs = {
        (item["from_table"], item["to_table"])
        for item in truth.get("truth_continuations", [])
        if item.get("accepted")
    }
    predicted_pairs: set[tuple[str, str]] = set()
    decisions = []
    for paper in merged_output.get("papers", []):
        for decision in paper.get("continuation_decisions", []):
            source = table_mapping.get(decision["source_table_id"], decision["source_table_id"])
            target = table_mapping.get(decision["target_table_id"], decision["target_table_id"])
            decisions.append(
                {
                    "source_table_id": source,
                    "target_table_id": target,
                    "accepted": bool(decision["accepted"]),
                    "header_similarity": decision["header_similarity"],
                    "width_similarity": decision["width_similarity"],
                    "reasons": decision["reasons"],
                }
            )
            if decision["accepted"]:
                predicted_pairs.add((source, target))
    true_positive = len(predicted_pairs & truth_pairs)
    false_positive = len(predicted_pairs - truth_pairs)
    false_negative = len(truth_pairs - predicted_pairs)
    precision = true_positive / (true_positive + false_positive) if true_positive + false_positive else 0.0
    recall = true_positive / (true_positive + false_negative) if true_positive + false_negative else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    truth_rejections = {
        (item["from_table"], item["to_table"])
        for item in truth.get("truth_continuations", [])
        if not item.get("accepted")
    }
    predicted_rejections = {
        (item["source_table_id"], item["target_table_id"])
        for item in decisions
        if not item["accepted"]
    }
    return {
        "truth_pairs": sorted(truth_pairs),
        "predicted_pairs": sorted(predicted_pairs),
        "true_positive": true_positive,
        "false_positive": false_positive,
        "false_negative": false_negative,
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
        "truth_rejections": sorted(truth_rejections),
        "predicted_rejections": sorted(predicted_rejections),
        "rejection_recall": round(
            len(truth_rejections & predicted_rejections) / len(truth_rejections), 4
        ) if truth_rejections else 1.0,
        "decisions": decisions,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="paper-evaluate",
        description="Evaluate region IoU, table structure, continuation F1, and compression consistency.",
    )
    parser.add_argument("--truth", required=True, help="Ground-truth JSON")
    parser.add_argument("--outputs", required=True, help="Pipeline output directory")
    parser.add_argument("--output", help="Write evaluation JSON to this path")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    report = evaluate(Path(args.truth), Path(args.outputs))
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        output_path = Path(args.output)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0 if report["passed"] else 1


def _load_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot read {path}: {exc}") from exc


if __name__ == "__main__":
    raise SystemExit(main())

