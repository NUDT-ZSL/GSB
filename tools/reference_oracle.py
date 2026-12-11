#!/usr/bin/env python3
"""Independent whole-stream XML reference for the control-network ledger.

The oracle reads the complete byte stream once, frames documents by the same
XML-declaration boundary rule as the business stream, and parses each document
with Python's Expat binding.  It does not call or import the C++ kernel.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any
from xml.parsers import expat


NAMESPACE_SEPARATOR = "|"
CN_NS = "urn:gsb:control:network"
STATION_NS = "urn:gsb:control:station"


def is_space(ch: int) -> bool:
    return ch in b" \t\r\n\f\v"


def parse_name(value: str) -> tuple[str, str, str, str, str]:
    parts = value.split(NAMESPACE_SEPARATOR)
    if len(parts) >= 3:
        uri, local, prefix = parts[0], parts[1], parts[2]
    elif len(parts) == 2:
        uri, local, prefix = parts[0], parts[1], ""
    else:
        uri, local, prefix = "", parts[0], ""
    if not local:
        local = value
    qname = f"{prefix}:{local}" if prefix else local
    canonical = f"{{{uri}}}{local}" if uri else local
    return qname, prefix, local, uri, canonical


def trim_right(data: bytes, end: int) -> int:
    while end > 0 and is_space(data[end - 1]):
        end -= 1
    return end


def is_declaration_at(data: bytes, pos: int) -> bool:
    if pos + 6 > len(data) or data[pos : pos + 5] != b"<?xml":
        return False
    if pos > 0 and data[pos - 1] not in b"\r\n":
        return False
    return is_space(data[pos + 5]) or data[pos + 5 : pos + 6] == b"?"


def frame_documents(data: bytes) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    start = 0
    while True:
        while start < len(data) and is_space(data[start]):
            start += 1
        if start >= len(data):
            break
        marker = -1
        pos = start + 1
        while pos + 6 <= len(data):
            if data[pos : pos + 5] == b"<?xml" and is_declaration_at(data, pos):
                marker = pos
                break
            pos += 1
        end = trim_right(data, len(data) if marker < 0 else marker)
        if end > start:
            spans.append((start, end))
        if marker < 0:
            break
        start = marker
    return spans


def scan_tag_end(data: bytes, begin: int) -> int:
    if begin >= len(data) or data[begin] != ord("<"):
        return begin
    quote = 0
    for i in range(begin + 1, len(data)):
        ch = data[i]
        if quote:
            if ch == quote:
                quote = 0
            continue
        if ch in (ord('"'), ord("'")):
            quote = ch
        elif ch == ord(">"):
            return i + 1
    return len(data)


def attribute_value(attrs: list[tuple[str, str]], names: list[str]) -> str:
    for qname, value in attrs:
        _, _, local, _, _ = parse_name(qname)
        if local in names or qname in names:
            return value
    return ""


def attr_raw_range(
    source: bytes, open_begin: int, open_end: int, qname: str, cursor: int
) -> tuple[int, int]:
    needle = qname.encode("utf-8")
    found = source.find(needle, cursor, open_end)
    if found < 0:
        return open_begin, open_end
    p = found + len(needle)
    while p < open_end and is_space(source[p]):
        p += 1
    if p >= open_end or source[p] != ord("="):
        return open_begin, open_end
    p += 1
    while p < open_end and is_space(source[p]):
        p += 1
    if p >= open_end or source[p] not in (ord('"'), ord("'")):
        return open_begin, open_end
    quote = source[p]
    q = p + 1
    while q < open_end and source[q] != quote:
        q += 1
    return (p, q + 1) if q < open_end else (open_begin, open_end)


def map_error(code: int) -> str:
    if code in {3, 5, 6, 20}:
        return "truncated_document"
    if code == 7:
        return "end_tag_mismatch"
    if code in {11, 12, 14, 15}:
        return "entity_reference_error"
    if code == 9:
        return "junk_after_document"
    if code in {4, 27}:
        return "invalid_xml_token"
    if code == 35:
        return "parser_aborted"
    return "xml_parse_error"


def parse_document(
    data: bytes,
    document_number: int,
    absolute_start: int,
) -> dict[str, Any]:
    elements: list[dict[str, Any]] = []
    points: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    stack: list[dict[str, Any]] = []
    occurrences: dict[tuple[str, str], int] = {}
    pending_ns: list[dict[str, str]] = []
    ordinal = 0
    root_seen = False
    root_closed = False
    error: expat.ExpatError | None = None
    parser = expat.ParserCreate(namespace_separator=NAMESPACE_SEPARATOR)
    parser.namespace_prefixes = True
    parser.ordered_attributes = True

    def start_ns(prefix: str | None, uri: str | None) -> None:
        pending_ns.append({"prefix": prefix or "", "uri": uri or ""})

    def start(name: str, raw_attrs: list[str]) -> None:
        nonlocal ordinal, root_seen
        index = parser.CurrentByteIndex
        open_end = scan_tag_end(data, index)
        qname, prefix, local, uri, canonical = parse_name(name)
        self_closing = data[max(index, open_end - 2) : open_end] == b"/>"
        parent_path = stack[-1]["element"]["path"] if stack else ""
        key = (parent_path, canonical)
        occurrence = occurrences.get(key, 0) + 1
        occurrences[key] = occurrence
        path = f"{parent_path}/{canonical}[{occurrence}]"
        ordinal += 1

        attrs: list[dict[str, Any]] = []
        attr_cursor = index + 1
        for i in range(0, len(raw_attrs), 2):
            aqname, aprefix, alocal, auri, acanonical = parse_name(raw_attrs[i])
            avalue = raw_attrs[i + 1]
            raw_begin, raw_end = attr_raw_range(
                data, index, open_end, aqname, attr_cursor
            )
            attr_cursor = max(attr_cursor, raw_end)
            attrs.append(
                {
                    "qname": aqname,
                    "prefix": aprefix,
                    "local_name": alocal,
                    "namespace_uri": auri,
                    "canonical_name": acanonical,
                    "value": avalue,
                    "raw_range": [
                        absolute_start + raw_begin,
                        absolute_start + raw_end,
                    ],
                }
            )

        element = {
            "ordinal": ordinal,
            "depth": len(stack) + 1,
            "path": path,
            "qname": qname,
            "prefix": prefix,
            "local_name": local,
            "namespace_uri": uri,
            "canonical_name": canonical,
            "open_range": [absolute_start + index, absolute_start + open_end],
            "close_range": None,
            "whole_range": [absolute_start + index, absolute_start + open_end],
            "self_closing": self_closing,
            "namespace_declarations": list(pending_ns),
            "attributes": attrs,
        }
        pending_ns.clear()
        elements.append(element)
        frame = {
            "element": element,
            "self_closing": self_closing,
            "point_index": None,
            "edge_index": None,
        }

        simple_attrs = [
            (a["qname"], a["value"]) for a in attrs
        ]
        if uri == CN_NS:
            if local in {"controlPoint", "point", "控制点"}:
                code = attribute_value(
                    simple_attrs, ["code", "pointCode", "id", "点号", "编号"]
                )
                if code:
                    point = {
                        "code": code,
                        "canonical_name": canonical,
                        "path": path,
                        "range": [absolute_start + index, absolute_start + open_end],
                        "element_ordinal": ordinal,
                        "source_document": document_number,
                        "accepted": False,
                        "rejection_reason": None,
                        "continued_by_document": None,
                    }
                    frame["point_index"] = len(points)
                    points.append(point)
            elif local in {"edge", "measurementEdge", "连边", "测量连边"}:
                edge = {
                    "from": attribute_value(
                        simple_attrs, ["from", "start", "source", "起点", "始点"]
                    ),
                    "to": attribute_value(
                        simple_attrs, ["to", "end", "target", "终点", "止点"]
                    ),
                    "observation": attribute_value(
                        simple_attrs, ["observation", "value", "观测值", "观测"]
                    ),
                    "weight": attribute_value(
                        simple_attrs, ["weight", "权", "权重"]
                    ),
                    "canonical_name": canonical,
                    "path": path,
                    "range": [absolute_start + index, absolute_start + open_end],
                    "element_ordinal": ordinal,
                    "source_document": document_number,
                    "accepted": False,
                }
                frame["edge_index"] = len(edges)
                edges.append(edge)
        if not root_seen:
            root_seen = True
        stack.append(frame)

    def end(name: str) -> None:
        nonlocal root_closed
        if not stack:
            return
        frame = stack.pop()
        element = frame["element"]
        if frame["self_closing"]:
            element["close_range"] = None
            element["whole_range"] = list(element["open_range"])
        else:
            index = parser.CurrentByteIndex
            close_end = scan_tag_end(data, index)
            element["close_range"] = [
                absolute_start + index,
                absolute_start + close_end,
            ]
            element["whole_range"] = [
                element["open_range"][0],
                absolute_start + close_end,
            ]
        if frame["point_index"] is not None:
            points[frame["point_index"]]["range"] = list(
                element["whole_range"]
            )
        if frame["edge_index"] is not None:
            edges[frame["edge_index"]]["range"] = list(element["whole_range"])
        if not stack:
            root_closed = True

    parser.StartNamespaceDeclHandler = start_ns
    parser.StartElementHandler = start
    parser.EndElementHandler = end
    try:
        parser.Parse(data, True)
    except expat.ExpatError as exc:
        error = exc

    error_byte = 0
    error_range = None
    missing_range = None
    open_fragments: list[dict[str, Any]] = []
    reason = None
    accepted = error is None and root_seen and root_closed
    if not accepted:
        if error is not None:
            offset = getattr(error, "offset", None)
            if offset is None or offset < 0:
                try:
                    offset = parser.CurrentByteIndex
                except Exception:
                    offset = 0
            error_byte = max(0, int(offset))
            reason = map_error(error.code)
            detail = str(error)
        else:
            error_byte = len(data)
            reason = "truncated_document"
            detail = "document did not close its root element"
        error_range = [error_byte, min(len(data), error_byte + 1)]
        missing_range = [error_byte, len(data)]
        for frame in stack:
            element = frame["element"]
            open_fragments.append(
                {
                    "kind": "unclosed_element",
                    "canonical_name": element["canonical_name"],
                    "open_range": list(element["open_range"]),
                    "expected": f"</{element['canonical_name']}>",
                }
            )
        for point in points:
            point["rejection_reason"] = reason
        for point in points:
            point["accepted"] = False
        for edge in edges:
            edge["accepted"] = False
    else:
        detail = None
        for point in points:
            point["accepted"] = True
        for edge in edges:
            edge["accepted"] = True

    first_path = elements[0]["path"] if elements else None
    doc = {
        "document": document_number,
        "range": [absolute_start, absolute_start + len(data)],
        "status": "accepted" if accepted else "rejected",
        "rejection_reason": reason,
        "error_detail": detail,
        "error_byte": absolute_start + error_byte if not accepted else 0,
        "error_range": (
            [absolute_start + v for v in error_range]
            if error_range is not None
            else None
        ),
        "missing_range": (
            [absolute_start + v for v in missing_range]
            if missing_range is not None
            else None
        ),
        "next_accepted_document": None,
        "element_count": len(elements),
        "point_count": len(points),
        "edge_count": len(edges),
        "identity_count": len({e["canonical_name"] for e in elements}),
        "first_element_path": first_path,
        "open_fragments": open_fragments,
        "partial_element_count": 0 if accepted else len(elements),
        "partial_point_count": 0 if accepted else len(points),
        "partial_edge_count": 0 if accepted else len(edges),
    }
    return {"document": doc, "elements": elements, "points": points, "edges": edges}


def write_jsonl(path: str | None, lines: list[dict[str, Any]]) -> None:
    if not path:
        return
    with open(path, "w", encoding="utf-8") as handle:
        for line in lines:
            handle.write(json.dumps(line, ensure_ascii=False, separators=(",", ":")))
            handle.write("\n")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True)
    parser.add_argument("--markers")
    parser.add_argument("--documents")
    parser.add_argument("--points")
    parser.add_argument("--edges")
    parser.add_argument("--rejections")
    parser.add_argument("--summary")
    args = parser.parse_args()

    data = Path(args.input).read_bytes()
    spans = frame_documents(data)
    documents: list[dict[str, Any]] = []
    marker_lines: list[dict[str, Any]] = []
    point_lines: list[dict[str, Any]] = []
    edge_lines: list[dict[str, Any]] = []
    rejection_lines: list[dict[str, Any]] = []

    for number, (start, end) in enumerate(spans, 1):
        outcome = parse_document(data[start:end], number, start)
        doc = outcome["document"]
        documents.append(doc)
        if doc["status"] == "accepted":
            for element in outcome["elements"]:
                marker_lines.append(
                    {
                        "schema": "controlnet-marker-v1",
                        "document": number,
                        "status": "accepted",
                        "marker": element,
                    }
                )
            for point in outcome["points"]:
                point_lines.append(
                    {"schema": "controlnet-point-v1", "point": point}
                )
            for edge in outcome["edges"]:
                edge_lines.append(
                    {"schema": "controlnet-edge-v1", "edge": edge}
                )
        else:
            rejection_lines.append(
                {
                    "schema": "controlnet-rejection-v1",
                    "document": doc,
                    "partial_markers": outcome["elements"],
                    "partial_points": outcome["points"],
                    "partial_edges": outcome["edges"],
                }
            )

    next_accepted = None
    for doc in reversed(documents):
        if doc["status"] == "accepted":
            next_accepted = doc["document"]
        else:
            doc["next_accepted_document"] = next_accepted

    write_jsonl(args.markers, marker_lines)
    write_jsonl(args.documents, documents)
    write_jsonl(args.points, point_lines)
    write_jsonl(args.edges, edge_lines)
    write_jsonl(args.rejections, rejection_lines)
    summary = {
        "schema": "controlnet-reference-v1",
        "input": args.input,
        "bytes": len(data),
        "documents": len(documents),
        "accepted_documents": sum(d["status"] == "accepted" for d in documents),
        "rejected_documents": sum(d["status"] == "rejected" for d in documents),
        "markers": len(marker_lines),
        "points": len(point_lines),
        "edges": len(edge_lines),
    }
    if args.summary:
        Path(args.summary).write_text(
            json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
