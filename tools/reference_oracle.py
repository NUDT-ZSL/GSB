#!/usr/bin/env python3
"""Independent whole-file reference oracle for bird-ringing XML merges."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any


RECORD_NAMES = {"record", "observation-record", "recapture-record", "capture-record",
                "记录", "观测记录", "重捕记录"}
DESCRIPTION_NAMES = {"description", "desc", "free-text", "free_text", "narrative",
                     "remarks", "remark", "note", "notes", "描述", "自由文本", "备注", "说明"}
ID_ATTRS = {"id", "record-id", "record_id", "record-no", "record_no",
            "record-number", "记录编号", "编号"}
STATION_ATTRS = {"station", "station-id", "station_id", "station-code",
                 "observation-point", "observation_point", "site", "site-id",
                 "point", "location", "观测点", "站点", "观测站点"}

ENTITY_RE = re.compile(
    r"&(?:#x([0-9A-Fa-f]+)|#([0-9]+)|(amp|lt|gt|quot|apos));",
    re.UNICODE,
)
ATTR_RE = re.compile(rb"([A-Za-z_:][\w:.-]*)\s*=\s*(?:\"([^\"]*)\"|'([^']*)'|([^\s/>]+))")
TAG_NAME_RE = re.compile(rb"^</?([A-Za-z_:][\w:.-]*)")


def normalize_line_endings(data: bytes) -> bytes:
    return data.replace(b"\r\n", b"\n").replace(b"\r", b"\n")


def decode_xml_entities(text: str) -> str:
    named = {"amp": "&", "lt": "<", "gt": ">", "quot": '"', "apos": "'"}

    def replace(match: re.Match[str]) -> str:
        if match.group(1) is not None:
            return chr(int(match.group(1), 16))
        if match.group(2) is not None:
            return chr(int(match.group(2)))
        return named[match.group(3)]

    return ENTITY_RE.sub(replace, text)


def decode_attribute_value(raw: bytes) -> str:
    return decode_xml_entities(normalize_line_endings(raw).decode("utf-8"))


def parse_attributes(tag_body: bytes) -> list[list[str]]:
    attributes: list[list[str]] = []
    for match in ATTR_RE.finditer(tag_body):
        name = match.group(1).decode("ascii")
        raw_value = match.group(2)
        if raw_value is None:
            raw_value = match.group(3)
        if raw_value is None:
            raw_value = match.group(4) or b""
        attributes.append([name, decode_attribute_value(raw_value)])
    return attributes


def ascii_name_matches(name: str, candidates: set[str]) -> bool:
    if name in candidates:
        return True
    return name.lower() in {item.lower() for item in candidates if item.isascii()}


def pending_id(kind: str, offset: int) -> str:
    return f"PF-{kind}-{offset}"


class WholeReferenceParser:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.n = len(data)
        self.pos = 0
        self.stack: list[dict[str, Any]] = []
        self.records: list[dict[str, Any]] = []
        self.record_seq = 0
        self.current_record: dict[str, Any] | None = None
        self.current_description: dict[str, Any] | None = None

    def parse(self) -> list[dict[str, Any]]:
        while self.pos < self.n:
            lt = self.data.find(b"<", self.pos)
            if lt < 0:
                self.process_text(self.data[self.pos :], self.pos)
                self.pos = self.n
                break
            if lt > self.pos:
                self.process_text(self.data[self.pos : lt], self.pos)
            self.pos = lt
            self.parse_markup_at(lt)
        return self.records

    def process_text(self, text: bytes, start: int) -> None:
        if not text or self.current_description is None or not self.stack:
            return
        top = self.stack[-1]
        if top.get("is_description"):
            self.current_description["sources"].append(
                {
                    "kind": "plain_text",
                    "raw": text,
                    "range": [start, start + len(text)],
                    "token_range": [start, start + len(text)],
                    "path": self.current_description["xpath"],
                    "attributes": [],
                    "pending_id": "",
                }
            )
        else:
            top["text"].extend(text)

    def find_tag_end(self, start: int) -> int:
        if self.data.startswith(b"<!--", start):
            end = self.data.find(b"-->", start + 4)
            return self.n if end < 0 else end + 3
        if self.data.startswith(b"<![CDATA[", start):
            end = self.data.find(b"]]>", start + 9)
            return self.n if end < 0 else end + 3
        if self.data.startswith(b"<?", start):
            end = self.data.find(b"?>", start + 2)
            return self.n if end < 0 else end + 2
        quote = False
        quote_char = 0
        for index in range(start + 1, self.n):
            byte = self.data[index]
            if quote:
                if byte == quote_char:
                    quote = False
            elif byte == 34 or byte == 39:
                quote = True
                quote_char = byte
            elif byte == 62:
                return index + 1
        return self.n

    def parse_markup_at(self, start: int) -> None:
        if self.data.startswith(b"<!--", start):
            close = self.data.find(b"-->", start + 4)
            end = self.n if close < 0 else close + 3
            content_end = self.n if close < 0 else close
            content = self.data[start + 4 : content_end]
            self.add_interruption("comment", content, [start + 4, content_end],
                                  [start, end], pending_id("comment", start))
            self.pos = end
            return

        if self.data.startswith(b"<![CDATA[", start):
            close = self.data.find(b"]]>", start + 9)
            end = self.n if close < 0 else close + 3
            content_end = self.n if close < 0 else close
            content = self.data[start + 9 : content_end]
            self.add_text_source("cdata", content, [start + 9, content_end],
                                 [start, end], pending_id("cdata", start))
            self.pos = end
            return

        if self.data.startswith(b"<?", start):
            close = self.data.find(b"?>", start + 2)
            end = self.n if close < 0 else close + 2
            content_end = self.n if close < 0 else close
            content = self.data[start + 2 : content_end]
            self.add_interruption("processing_instruction", content,
                                  [start + 2, content_end], [start, end],
                                  pending_id("pi", start))
            self.pos = end
            return

        end = self.find_tag_end(start)
        tag = self.data[start:end]
        name_match = TAG_NAME_RE.match(tag)
        if name_match is None:
            self.pos = end
            return
        name = name_match.group(1).decode("utf-8")
        closing = tag.startswith(b"</")
        self_closing = tag.endswith(b"/>")
        attributes = parse_attributes(tag[1:-1] if not closing else tag[2:-1])
        attribute_map = {name: value for name, value in attributes}

        if closing:
            self.handle_end_tag(name, start, end)
        else:
            self.handle_start_tag(name, start, end, self_closing, attributes,
                                  attribute_map)
        self.pos = end

    def add_text_source(self, kind: str, raw: bytes, content_range: list[int],
                        token_range: list[int], pending: str) -> None:
        if self.current_description is None:
            return
        self.current_description["sources"].append(
            {
                "kind": kind,
                "raw": raw,
                "range": content_range,
                "token_range": token_range,
                "path": self.current_description["xpath"],
                "attributes": [],
                "pending_id": pending,
            }
        )

    def add_interruption(self, kind: str, content: bytes,
                         content_range: list[int], token_range: list[int],
                         pending: str) -> None:
        if self.current_description is None:
            return
        self.current_description["sources"].append(
            {
                "kind": kind,
                "content": content,
                "range": content_range,
                "token_range": token_range,
                "path": self.current_description["xpath"],
                "attributes": [],
                "pending_id": pending,
            }
        )

    def path_for(self, parent: dict[str, Any] | None, name: str,
                 occurrence: int) -> tuple[str, str]:
        if parent is None:
            return f"/{name}", f"/{name}[1]"
        indexed = ascii_name_matches(name, RECORD_NAMES) or occurrence > 1
        business = parent["path"] + "/" + name
        if indexed:
            business += f"[{occurrence}]"
        xpath = parent["xpath"] + f"/{name}[{occurrence}]"
        return business, xpath

    def handle_start_tag(self, name: str, start: int, end: int,
                         self_closing: bool, attributes: list[list[str]],
                         attribute_map: dict[str, str]) -> None:
        parent = self.stack[-1] if self.stack else None
        counts = parent.setdefault("child_counts", {}) if parent else {}
        occurrence = counts.get(name, 0) + 1
        if parent is not None:
            counts[name] = occurrence
        path, xpath = self.path_for(parent, name, occurrence)
        frame: dict[str, Any] = {
            "name": name,
            "start": start,
            "open_end": end,
            "occurrence": occurrence,
            "path": path,
            "xpath": xpath,
            "attributes": attributes,
            "child_counts": {},
            "text": bytearray(),
            "is_record": ascii_name_matches(name, RECORD_NAMES),
            "is_description": ascii_name_matches(name, DESCRIPTION_NAMES),
            "source_index": -1,
        }
        self.stack.append(frame)

        if frame["is_record"]:
            self.record_seq += 1
            record_id = next((value for key, value in attribute_map.items()
                              if ascii_name_matches(key, ID_ATTRS)), "")
            station = next((value for key, value in attribute_map.items()
                            if ascii_name_matches(key, STATION_ATTRS)), "")
            self.current_record = {
                "ordinal": self.record_seq,
                "id": record_id,
                "station": station,
                "start": start,
                "end": end,
            }

        if frame["is_description"] and self.current_record is not None:
            self.current_description = {
                "start_begin": start,
                "start_end": end,
                "path": path,
                "xpath": xpath,
                "sources": [],
                "close_end": end,
            }
        elif self.current_description is not None and not frame["is_description"]:
            source = {
                "kind": "inline_element",
                "raw_text": b"",
                "range": [start, end],
                "token_range": [start, end],
                "path": xpath,
                "attributes": attributes,
                "pending_id": pending_id("tag", start),
            }
            self.current_description["sources"].append(source)
            frame["source_index"] = len(self.current_description["sources"]) - 1

        if self_closing:
            if frame["is_description"] and self.current_description is not None:
                self.finalize_description(end)
            elif frame["is_record"] and self.current_record is not None:
                self.current_record["end"] = end
                self.current_record = None
            elif frame["source_index"] >= 0 and self.current_description is not None:
                source = self.current_description["sources"][frame["source_index"]]
                source["range"] = [end, end]
                source["token_range"] = [start, end]
            if self.stack and self.stack[-1] is frame:
                self.stack.pop()

    def handle_end_tag(self, name: str, start: int, end: int) -> None:
        if not self.stack:
            return
        frame = self.stack[-1]
        if frame["name"] != name:
            for index in range(len(self.stack) - 1, -1, -1):
                if self.stack[index]["name"] == name:
                    while len(self.stack) > index:
                        removed = self.stack.pop()
                        if removed.get("is_description"):
                            self.finalize_description(end)
                        if removed.get("is_record"):
                            self.current_record = None
                    return
            self.stack.pop()
            if frame.get("is_description"):
                self.finalize_description(end)
            if frame.get("is_record"):
                self.current_record = None
            return

        if frame["source_index"] >= 0 and self.current_description is not None:
            source = self.current_description["sources"][frame["source_index"]]
            source["token_range"] = [frame["start"], end]
            source["range"] = [frame["open_end"], start]
            source["raw_text"] = bytes(frame["text"])

        closes_description = frame["is_description"]
        closes_record = frame["is_record"]
        self.stack.pop()
        if closes_description:
            self.finalize_description(end)
        elif closes_record and self.current_record is not None:
            self.current_record["end"] = end
            self.current_record = None

    def finalize_description(self, close_end: int) -> None:
        if self.current_description is None or self.current_record is None:
            self.current_description = None
            return
        description = self.current_description
        description["close_end"] = close_end
        record = self.current_record

        sources_json: list[dict[str, Any]] = []
        source_sequence: list[str] = []
        source_ranges: list[list[int]] = []
        merge_sequence: list[str] = []
        merge_ranges: list[list[int]] = []
        resolved_pending: list[str] = []
        merged_parts: list[str] = []

        for source in description["sources"]:
            kind = source["kind"]
            source_sequence.append(kind)
            source_ranges.append(source["range"])
            pending = source.get("pending_id", "")
            if pending:
                resolved_pending.append(pending)

            if kind == "plain_text":
                semantic = decode_xml_entities(
                    normalize_line_endings(source["raw"]).decode("utf-8")
                )
                merged_parts.append(semantic)
                merge_sequence.append(kind)
                merge_ranges.append(source["range"])
                text = semantic
            elif kind == "cdata":
                semantic = normalize_line_endings(source["raw"]).decode("utf-8")
                merged_parts.append(semantic)
                merge_sequence.append(kind)
                merge_ranges.append(source["range"])
                text = semantic
            elif kind == "inline_element":
                semantic = decode_xml_entities(
                    normalize_line_endings(source.get("raw_text", b"")).decode("utf-8")
                )
                merged_parts.append(semantic)
                merge_sequence.append(kind)
                merge_ranges.append(source["range"])
                text = semantic
            else:
                text = source.get("content", b"").decode("utf-8")

            sources_json.append(
                {
                    "kind": kind,
                    "text": text,
                    "range": source["range"],
                    "content_range": source["range"],
                    "token_range": source["token_range"],
                    "path": source.get("path", description["xpath"]),
                    "attributes": source.get("attributes", []),
                    "pending_id": pending,
                }
            )

        merged_text = "".join(merged_parts)
        result = {
            "type": "record",
            "schema": "brm-record/v1",
            "ordinal": record["ordinal"],
            "record_id": record["id"],
            "observation_point": record["station"],
            "path": description["path"],
            "xpath": description["xpath"],
            "record_range": [record["start"], close_end],
            "description_range": [description["start_begin"], close_end],
            "content_range": [description["start_end"], close_end],
            "merged_text": merged_text,
            "source_sequence": source_sequence,
            "source_ranges": source_ranges,
            "merge_source_sequence": merge_sequence,
            "merge_source_ranges": merge_ranges,
            "sources": sources_json,
            "resolved_pending_ids": resolved_pending,
            "status": "READY",
            "verdict": "FINALIZABLE",
            "reason_code": "",
            "reason_category": "",
            "tail_truncated": False,
            "empty_description": merged_text == "",
            "finalize_ns": 0,
            "diagnostics": [],
        }
        self.records.append(result)
        self.current_description = None


def parse_file(path: str | Path) -> list[dict[str, Any]]:
    return WholeReferenceParser(Path(path).read_bytes()).parse()


def write_jsonl(records: list[dict[str, Any]], output: str | Path) -> None:
    with Path(output).open("w", encoding="utf-8", newline="\n") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")))
            handle.write("\n")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    records = parse_file(args.input)
    write_jsonl(records, args.out)
    print(json.dumps({"records": len(records), "out": str(args.out)},
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
