"""JSONL/CSV account and cross-scheme comparison export."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any, Iterable

from .schemes import EVENT_FIELDS


def write_jsonl(path: str | Path, rows: Iterable[dict[str, Any]]) -> int:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=False) + "\n")
            count += 1
    return count


def write_json(path: str | Path, payload: Any) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=False) + "\n",
        encoding="utf-8",
    )


def write_event_csv(path: str | Path, events: list[dict[str, Any]]) -> int:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=EVENT_FIELDS, extrasaction="ignore")
        writer.writeheader()
        for event in events:
            row = dict(event)
            if isinstance(row.get("attrs"), (dict, list)):
                row["attrs"] = json.dumps(row["attrs"], ensure_ascii=False, sort_keys=True)
            writer.writerow(row)
    return len(events)


def write_cross_scheme_csv(
    path: str | Path,
    reference_events: list[dict[str, Any]],
    scheme_events: dict[str, list[dict[str, Any]]],
    scheme_names: tuple[str, ...] | list[str],
) -> int:
    """Write one row per report event with every scheme's coordinates."""

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    indexed = {
        scheme: {int(event["seq"]): event for event in events}
        for scheme, events in scheme_events.items()
    }
    base_fields = [
        "seq",
        "doc_index",
        "kind",
        "path",
        "ref_byte_start",
        "ref_byte_end",
        "ref_char_start",
        "ref_char_end",
        "error_code",
        "error_name",
    ]
    scheme_fields: list[str] = []
    for scheme in scheme_names:
        scheme_fields.extend(
            [
                f"{scheme}_doc_index",
                f"{scheme}_byte_start",
                f"{scheme}_char_start",
                f"{scheme}_error_code",
                f"{scheme}_match",
            ]
        )
    fields = base_fields + scheme_fields + ["all_schemes_match"]

    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for reference in reference_events:
            seq = int(reference["seq"])
            row = {
                "seq": seq,
                "doc_index": reference.get("doc_index"),
                "kind": reference.get("kind"),
                "path": reference.get("path"),
                "ref_byte_start": reference.get("byte_start"),
                "ref_byte_end": reference.get("byte_end"),
                "ref_char_start": reference.get("char_start"),
                "ref_char_end": reference.get("char_end"),
                "error_code": reference.get("error_code"),
                "error_name": reference.get("error_name"),
            }
            all_match = True
            for scheme in scheme_names:
                event = indexed.get(scheme, {}).get(seq)
                if event is None:
                    all_match = False
                    row[f"{scheme}_doc_index"] = ""
                    row[f"{scheme}_byte_start"] = ""
                    row[f"{scheme}_char_start"] = ""
                    row[f"{scheme}_error_code"] = ""
                    row[f"{scheme}_match"] = False
                    continue
                match = (
                    event.get("doc_index") == reference.get("doc_index")
                    and event.get("path") == reference.get("path")
                    and event.get("byte_start") == reference.get("byte_start")
                    and event.get("byte_end") == reference.get("byte_end")
                    and event.get("char_start") == reference.get("char_start")
                    and event.get("char_end") == reference.get("char_end")
                    and event.get("error_code") == reference.get("error_code")
                )
                all_match = all_match and bool(match)
                row[f"{scheme}_doc_index"] = event.get("doc_index")
                row[f"{scheme}_byte_start"] = event.get("byte_start")
                row[f"{scheme}_char_start"] = event.get("char_start")
                row[f"{scheme}_error_code"] = event.get("error_code")
                row[f"{scheme}_match"] = match
            row["all_schemes_match"] = all_match
            writer.writerow(row)
    return len(reference_events)


def write_anchor_records(
    path: str | Path,
    data: bytes,
    events: list[dict[str, Any]],
    context_radius: int = 48,
) -> int:
    """Write byte-context anchors that let a designer inspect raw records."""

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for event in events:
            start = int(event["byte_start"])
            end = int(event["byte_end"])
            context_start = max(0, start - context_radius)
            context_end = min(len(data), max(end, start + 1) + context_radius)
            context = data[context_start:context_end]
            record = {
                "seq": event.get("seq"),
                "doc_index": event.get("doc_index"),
                "kind": event.get("kind"),
                "path": event.get("path"),
                "byte_start": start,
                "byte_end": end,
                "char_start": event.get("char_start"),
                "char_end": event.get("char_end"),
                "error_name": event.get("error_name"),
                "snippet_byte_start": context_start,
                "snippet_hex": context.hex(),
                "snippet_text": context.decode("utf-8", errors="replace"),
                "event_hex": data[start:min(end, len(data))].hex(),
            }
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
            count += 1
    return count


def write_document_account_markdown(
    path: str | Path,
    corpus_documents: list[dict[str, Any]],
    reference_documents: list[dict[str, Any]],
) -> int:
    """Write a per-document account with ranges, status and error category."""

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    by_index = {int(doc["doc_index"]): doc for doc in reference_documents}
    lines = [
        "# 逐文档事件归属与位置映射账目",
        "",
        "坐标均为原始连续字节流坐标；字符坐标由独立 UTF-8 解码映射复核。",
        "",
        "| 文档序号 | 织物名称 | 档案号 | 字节范围 | 字符范围 | 状态 | 事件数 | 错误类别 |",
        "|---:|---|---|---|---|---|---:|---|",
    ]
    for meta in corpus_documents:
        index = int(meta["doc_index"])
        doc = by_index.get(index, {})
        error = doc.get("error") or {}
        error_label = ""
        if error:
            error_label = f"{error.get('error_code')} {error.get('error_name')} @byte {error.get('byte_start')}"
        byte_range = f"{doc.get('byte_start', meta.get('byte_start'))}–{doc.get('byte_end', meta.get('document_byte_end'))}"
        char_range = f"{doc.get('char_start', '—')}–{doc.get('char_end', '—')}"
        name = str(meta.get("fabric_name", "")).replace("|", "/")
        doc_no = str(meta.get("doc_no", ""))
        lines.append(
            f"| {index} | {name} | {doc_no} | {byte_range} | {char_range} | "
            f"{doc.get('status', 'unknown')} | {doc.get('event_count', 0)} | {error_label} |"
        )

    error_rows = [
        doc.get("error")
        for doc in reference_documents
        if doc.get("error")
    ]
    lines.extend(["", "## 语法错误锚点", "", "| 文档 | 类别码 | 类别 | 字节锚点 | 字符锚点 | 路径 |", "|---:|---:|---|---:|---:|---|"])
    for error in error_rows:
        lines.append(
            f"| {error.get('doc_index')} | {error.get('error_code')} | {error.get('error_name')} | "
            f"{error.get('byte_start')}–{error.get('byte_end')} | {error.get('char_start')}–{error.get('char_end')} | "
            f"{str(error.get('path', '')).replace('|', '/')} |"
        )
    lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")
    return len(corpus_documents)


def write_parameter_index_csv(path: str | Path, events: list[dict[str, Any]]) -> int:
    """Extract designer-facing weave parameter start events into a CSV index."""

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = [
        "seq",
        "doc_index",
        "path",
        "byte_start",
        "byte_end",
        "char_start",
        "char_end",
        "element",
        "attrs_json",
    ]
    count = 0
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for event in events:
            if event.get("kind") != "start":
                continue
            path_value = str(event.get("path", ""))
            element = path_value.rsplit("/", 1)[-1].split("|")[-1]
            if element not in {"weave", "item", "warp", "weft", "twist", "fiber", "note", "fault"}:
                continue
            attrs = event.get("attrs") or {}
            writer.writerow(
                {
                    "seq": event.get("seq"),
                    "doc_index": event.get("doc_index"),
                    "path": path_value,
                    "byte_start": event.get("byte_start"),
                    "byte_end": event.get("byte_end"),
                    "char_start": event.get("char_start"),
                    "char_end": event.get("char_end"),
                    "element": element,
                    "attrs_json": json.dumps(attrs, ensure_ascii=False, sort_keys=True),
                }
            )
            count += 1
    return count
