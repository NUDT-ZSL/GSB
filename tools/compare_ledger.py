#!/usr/bin/env python3
"""Streaming comparison of the C++ ledger against the whole-read oracle."""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable, Iterator


MARKER_FIELDS = [
    "ordinal",
    "depth",
    "path",
    "qname",
    "prefix",
    "local_name",
    "namespace_uri",
    "canonical_name",
    "open_range",
    "close_range",
    "whole_range",
    "self_closing",
]

DOCUMENT_FIELDS = [
    "document",
    "range",
    "status",
    "rejection_reason",
    "next_accepted_document",
    "element_count",
    "point_count",
    "edge_count",
    "identity_count",
    "first_element_path",
]


def iter_json_lines(path: str | Path, key: str | None = None) -> Iterator[Any]:
    with open(path, "r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, 1):
            line = line.strip()
            if not line:
                continue
            value = json.loads(line)
            if isinstance(value, dict) and "schema" in value:
                if key is None and set(value) == {"schema"}:
                    continue
                if key is not None:
                    if key not in value:
                        continue
                    value = value[key]
            yield value


def attrs_projection(marker: dict[str, Any]) -> list[tuple[Any, ...]]:
    return [
        (
            attr.get("qname"),
            attr.get("prefix"),
            attr.get("local_name"),
            attr.get("namespace_uri"),
            attr.get("canonical_name"),
            attr.get("value"),
        )
        for attr in marker.get("attributes", [])
    ]


def namespace_projection(marker: dict[str, Any]) -> list[tuple[Any, ...]]:
    return [
        (decl.get("prefix"), decl.get("uri"))
        for decl in marker.get("namespace_declarations", [])
    ]


def add_failure(
    failures: list[dict[str, Any]], kind: str, detail: str, **extra: Any
) -> None:
    if len(failures) >= 30:
        return
    entry = {"kind": kind, "detail": detail}
    entry.update(extra)
    failures.append(entry)


def compare_markers(
    expected_path: str,
    actual_path: str,
    failures: list[dict[str, Any]],
) -> dict[str, Any]:
    expected_iter = iter(iter_json_lines(expected_path, "marker"))
    actual_iter = iter(iter_json_lines(actual_path, "marker"))
    expected_count = 0
    actual_count = 0
    compared = 0
    mismatch_count = 0
    expected_identities: Counter[str] = Counter()
    actual_identities: Counter[str] = Counter()
    expected_prefixes: defaultdict[str, set[str]] = defaultdict(set)
    actual_prefixes: defaultdict[str, set[str]] = defaultdict(set)
    expected = None
    actual = None

    while True:
        try:
            expected = next(expected_iter)
            expected_count += 1
        except StopIteration:
            expected = None
        try:
            actual = next(actual_iter)
            actual_count += 1
        except StopIteration:
            actual = None
        if expected is None and actual is None:
            break
        if expected is None or actual is None:
            mismatch_count += 1
            add_failure(
                failures,
                "marker_count",
                "marker stream ended at a different point",
                expected_count=expected_count,
                actual_count=actual_count,
            )
            break

        expected_identities[expected.get("canonical_name", "")] += 1
        actual_identities[actual.get("canonical_name", "")] += 1
        expected_prefixes[expected.get("prefix", "")].add(
            expected.get("namespace_uri", "")
        )
        actual_prefixes[actual.get("prefix", "")].add(
            actual.get("namespace_uri", "")
        )

        for field in MARKER_FIELDS:
            if expected.get(field) != actual.get(field):
                mismatch_count += 1
                add_failure(
                    failures,
                    "marker_field",
                    f"marker field {field} differs",
                    marker_index=compared,
                    expected=expected.get(field),
                    actual=actual.get(field),
                )
                break
        if attrs_projection(expected) != attrs_projection(actual):
            mismatch_count += 1
            add_failure(
                failures,
                "marker_attributes",
                "attribute identity or decoded value differs",
                marker_index=compared,
            )
        if namespace_projection(expected) != namespace_projection(actual):
            mismatch_count += 1
            add_failure(
                failures,
                "marker_namespaces",
                "namespace declarations differ",
                marker_index=compared,
            )
        compared += 1

    identity_mismatches = sum(
        (expected_identities - actual_identities).values()
    ) + sum((actual_identities - expected_identities).values())
    prefix_mismatches = sum(
        1
        for prefix in set(expected_prefixes) | set(actual_prefixes)
        if expected_prefixes.get(prefix) != actual_prefixes.get(prefix)
    )
    if identity_mismatches:
        add_failure(
            failures,
            "identity_counts",
            "expanded-name identity counts differ",
            expected=identity_mismatches,
        )
    if prefix_mismatches:
        add_failure(
            failures,
            "prefix_bindings",
            "prefix/URI alias bindings differ",
            expected=prefix_mismatches,
        )
    return {
        "expected_markers": expected_count,
        "actual_markers": actual_count,
        "compared_markers": compared,
        "field_mismatches": mismatch_count,
        "identity_count_mismatches": identity_mismatches,
        "prefix_binding_mismatches": prefix_mismatches,
        "distinct_identities": len(expected_identities),
        "prefix_bindings": {
            prefix: sorted(uris)
            for prefix, uris in sorted(expected_prefixes.items())
        },
    }


def compare_documents(
    expected_path: str,
    actual_path: str,
    failures: list[dict[str, Any]],
) -> dict[str, Any]:
    expected_docs = list(iter_json_lines(expected_path))
    actual_docs = list(iter_json_lines(actual_path))
    mismatch_count = 0
    if len(expected_docs) != len(actual_docs):
        add_failure(
            failures,
            "document_count",
            "document count differs",
            expected=len(expected_docs),
            actual=len(actual_docs),
        )
        mismatch_count += 1
    rejected = 0
    rejection_scope_errors = 0
    continuation_errors = 0
    for index, (expected, actual) in enumerate(zip(expected_docs, actual_docs)):
        for field in DOCUMENT_FIELDS:
            if expected.get(field) != actual.get(field):
                mismatch_count += 1
                add_failure(
                    failures,
                    "document_field",
                    f"document field {field} differs",
                    document_index=index,
                    expected=expected.get(field),
                    actual=actual.get(field),
                )
                break
        if expected.get("status") == "rejected":
            rejected += 1
            doc_range = actual.get("range") or [0, 0]
            if index + 1 < len(actual_docs):
                next_begin = actual_docs[index + 1].get("range", [0, 0])[0]
                if doc_range[1] > next_begin:
                    rejection_scope_errors += 1
                    add_failure(
                        failures,
                        "rejection_scope",
                        "rejection range overlaps the next document",
                        document_index=index,
                    )
            error_byte = actual.get("error_byte")
            if not isinstance(error_byte, int) or not (
                doc_range[0] <= error_byte <= doc_range[1]
            ):
                rejection_scope_errors += 1
                add_failure(
                    failures,
                    "rejection_start",
                    "rejection has no source-addressable start byte",
                    document_index=index,
                )
            next_accepted = actual.get("next_accepted_document")
            if index + 1 < len(actual_docs):
                expected_next = None
                for later in actual_docs[index + 1 :]:
                    if later.get("status") == "accepted":
                        expected_next = later.get("document")
                        break
                if next_accepted != expected_next:
                    continuation_errors += 1
                    add_failure(
                        failures,
                        "continuation",
                        "rejection continuation document differs",
                        document_index=index,
                    )
    return {
        "documents": len(expected_docs),
        "rejected_documents": rejected,
        "document_field_mismatches": mismatch_count,
        "rejection_scope_errors": rejection_scope_errors,
        "continuation_errors": continuation_errors,
    }


def read_accepted_points(path: str | Path) -> list[dict[str, Any]]:
    return [
        point
        for point in iter_json_lines(path, "point")
        if point.get("accepted", True)
    ]


def read_edges(path: str | Path) -> list[dict[str, Any]]:
    return list(iter_json_lines(path, "edge"))


def compare_points_and_edges(
    expected_points_path: str,
    actual_points_path: str,
    expected_edges_path: str,
    actual_edges_path: str,
    failures: list[dict[str, Any]],
) -> dict[str, Any]:
    expected_points = read_accepted_points(expected_points_path)
    actual_points = read_accepted_points(actual_points_path)
    expected_edges = read_edges(expected_edges_path)
    actual_edges = read_edges(actual_edges_path)

    point_mismatches = 0
    edge_mismatches = 0
    point_fields = [
        "code",
        "canonical_name",
        "path",
        "range",
        "element_ordinal",
        "source_document",
    ]
    if len(expected_points) != len(actual_points):
        point_mismatches += 1
        add_failure(
            failures,
            "point_count",
            "accepted point count differs",
            expected=len(expected_points),
            actual=len(actual_points),
        )
    for index, (expected, actual) in enumerate(
        zip(expected_points, actual_points)
    ):
        for field in point_fields:
            if expected.get(field) != actual.get(field):
                point_mismatches += 1
                add_failure(
                    failures,
                    "point_field",
                    f"point field {field} differs",
                    point_index=index,
                    expected=expected.get(field),
                    actual=actual.get(field),
                )
                break

    edge_fields = [
        "from",
        "to",
        "observation",
        "weight",
        "canonical_name",
        "path",
        "range",
        "element_ordinal",
        "source_document",
    ]
    if len(expected_edges) != len(actual_edges):
        edge_mismatches += 1
        add_failure(
            failures,
            "edge_count",
            "edge count differs",
            expected=len(expected_edges),
            actual=len(actual_edges),
        )
    for index, (expected, actual) in enumerate(zip(expected_edges, actual_edges)):
        for field in edge_fields:
            if expected.get(field) != actual.get(field):
                edge_mismatches += 1
                add_failure(
                    failures,
                    "edge_field",
                    f"edge field {field} differs",
                    edge_index=index,
                    expected=expected.get(field),
                    actual=actual.get(field),
                )
                break

    def endpoint_mismatches(
        points: list[dict[str, Any]], edges: list[dict[str, Any]]
    ) -> int:
        by_doc: defaultdict[int, set[str]] = defaultdict(set)
        for point in points:
            by_doc[point["source_document"]].add(point["code"])
        mismatches = 0
        for edge in edges:
            codes = by_doc.get(edge["source_document"], set())
            if edge.get("from") not in codes or edge.get("to") not in codes:
                mismatches += 1
        return mismatches

    expected_endpoint = endpoint_mismatches(expected_points, expected_edges)
    actual_endpoint = endpoint_mismatches(actual_points, actual_edges)
    if expected_endpoint != actual_endpoint:
        add_failure(
            failures,
            "endpoint_ownership",
            "edge endpoint ownership differs",
            expected=expected_endpoint,
            actual=actual_endpoint,
        )
    return {
        "accepted_points": len(expected_points),
        "edges": len(expected_edges),
        "point_mismatches": point_mismatches,
        "edge_mismatches": edge_mismatches,
        "expected_endpoint_mismatches": expected_endpoint,
        "actual_endpoint_mismatches": actual_endpoint,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--expected-markers", required=True)
    parser.add_argument("--actual-markers", required=True)
    parser.add_argument("--expected-documents", required=True)
    parser.add_argument("--actual-documents", required=True)
    parser.add_argument("--expected-points", required=True)
    parser.add_argument("--actual-points", required=True)
    parser.add_argument("--expected-edges", required=True)
    parser.add_argument("--actual-edges", required=True)
    parser.add_argument("--report")
    args = parser.parse_args()

    failures: list[dict[str, Any]] = []
    marker_report = compare_markers(
        args.expected_markers, args.actual_markers, failures
    )
    document_report = compare_documents(
        args.expected_documents, args.actual_documents, failures
    )
    ownership_report = compare_points_and_edges(
        args.expected_points,
        args.actual_points,
        args.expected_edges,
        args.actual_edges,
        failures,
    )
    passed = not failures
    report = {
        "schema": "controlnet-comparison-v1",
        "passed": passed,
        "failures": failures,
        "markers": marker_report,
        "documents": document_report,
        "ownership": ownership_report,
    }
    text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.report:
        report_path = Path(args.report)
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(text, encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False))
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
