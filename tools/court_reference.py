#!/usr/bin/env python3
"""Independent whole-read reference for court transcript JSON streams.

This scanner reads the complete byte stream once and emits the same canonical
field-record schema used by the C++ kernel.  String values are decoded with
Python's JSON decoder; numeric lexical adjudication uses an independent,
explicit grammar checker.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


def is_digit(byte: int) -> bool:
    return 48 <= byte <= 57


def is_whitespace(byte: int) -> bool:
    return byte in (32, 9, 10, 13)


def is_number_terminator(byte: int) -> bool:
    return byte in (32, 9, 10, 13, 44, 125, 93)  # space tab LF CR , } ]


def path_to_string(path: list[tuple[bool, str]]) -> str:
    if not path:
        return "$"
    result = ""
    for is_index, value in path:
        if is_index:
            result += f"[{value}]"
            continue
        simple = bool(value) and all(
            ch.isascii() and (ch.isalnum() or ch in "_$") for ch in value
        ) and not (value[0].isdigit())
        if simple:
            result += ("." if result else "") + value
        else:
            result += "[" + json.dumps(value, ensure_ascii=False) + "]"
    return result


def validate_number(raw: str) -> dict[str, Any]:
    i = 0
    n = len(raw)
    if raw and raw[0] == "-":
        i = 1
        if i == n:
            return {
                "valid": False,
                "incomplete": True,
                "code": "incomplete_number",
                "message": "number has a minus sign but no digits",
                "error_start": 0,
                "error_end": n,
            }

    integer_start = i
    if i < n and raw[i].isdigit():
        if raw[i] == "0":
            i += 1
            zero_end = i
            while i < n and raw[i].isdigit():
                i += 1
            if zero_end < i:
                return {
                    "valid": False,
                    "incomplete": False,
                    "code": "leading_zero",
                    "message": "JSON number has an illegal leading zero",
                    "error_start": integer_start,
                    "error_end": i,
                }
        else:
            while i < n and raw[i].isdigit():
                i += 1
    else:
        return {
            "valid": False,
            "incomplete": False,
            "code": "invalid_number",
            "message": "integer part is missing",
            "error_start": i,
            "error_end": min(n, i + 1),
        }

    if i < n and raw[i] == ".":
        dot = i
        i += 1
        if i >= n or not raw[i].isdigit():
            return {
                "valid": False,
                "incomplete": i >= n,
                "code": "invalid_fraction",
                "message": "fraction part requires one or more digits",
                "error_start": dot,
                "error_end": min(n, i + 1),
            }
        while i < n and raw[i].isdigit():
            i += 1

    if i < n and raw[i] in "eE":
        exponent = i
        i += 1
        if i < n and raw[i] in "+-":
            i += 1
        if i >= n or not raw[i].isdigit():
            return {
                "valid": False,
                "incomplete": i >= n,
                "code": "exponent_missing_digits",
                "message": "exponent marker has no exponent digits",
                "error_start": exponent,
                "error_end": i,
            }
        while i < n and raw[i].isdigit():
            i += 1

    if i < n:
        return {
            "valid": False,
            "incomplete": False,
            "code": "trailing_non_separator",
            "message": "number is followed by a non-separator character",
            "error_start": i,
            "error_end": n,
        }

    return {
        "valid": True,
        "incomplete": False,
        "code": "valid_number",
        "message": "number lexical form is complete and valid",
        "error_start": 0,
        "error_end": 0,
    }


class ReferenceScanner:
    def __init__(self, data: bytes):
        self.data = data
        self.n = len(data)
        self.records: list[dict[str, Any]] = []
        self.resends: list[dict[str, Any]] = []
        self.object_index = 0
        self.field_sequence = 0
        self.syntax_errors = 0

    def skip_ws(self, i: int) -> int:
        while i < self.n and is_whitespace(self.data[i]):
            i += 1
        return i

    def emit_field(self, **record: Any) -> dict[str, Any]:
        self.field_sequence += 1
        record.setdefault("schema", "court-field-record/v1")
        record["object_index"] = self.object_index
        record["field_index"] = self.field_sequence
        self.records.append(record)
        return record

    def emit_resend(self, record: dict[str, Any], category: str,
                    reason: str, start: int, end: int,
                    basis_start: int, basis_end: int) -> None:
        item = {
            "schema": "court-resend-item/v1",
            "object_index": self.object_index,
            "field_index": record["field_index"],
            "path": record["path"],
            "category": category,
            "reason": reason,
            "start_byte": start,
            "end_byte": end,
            "basis_start_byte": basis_start,
            "basis_end_byte": basis_end,
        }
        self.resends.append(item)

    def scan_string(self, i: int) -> tuple[int, bytes, Any, dict[str, Any]]:
        start = i
        assert self.data[i] == 34
        i += 1
        state = "normal"
        escape_start = -1
        unicode_count = 0
        unicode_value = 0
        error = None

        while i < self.n:
            byte = self.data[i]
            if state == "unicode":
                value = None
                if 48 <= byte <= 57:
                    value = byte - 48
                elif 97 <= byte <= 102:
                    value = byte - 97 + 10
                elif 65 <= byte <= 70:
                    value = byte - 65 + 10
                if value is None:
                    error = ("invalid_unicode_escape", i, i + 1)
                    state = "normal"
                else:
                    unicode_value = (unicode_value << 4) | value
                    unicode_count += 1
                    if unicode_count == 4:
                        state = "normal"
            elif state == "escape":
                if byte == ord("u"):
                    state = "unicode"
                    unicode_count = 0
                    unicode_value = 0
                elif byte not in b'"\\/bfnrt':
                    error = ("invalid_string_escape", escape_start, i + 1)
                state = "normal" if state == "escape" and byte != ord("u") else state
                if byte != ord("u"):
                    state = "normal"
            else:
                if byte == 34:
                    token = self.data[start:i + 1]
                    try:
                        decoded = json.loads(token.decode("utf-8"))
                    except Exception as exc:  # noqa: BLE001 - oracle records malformed input
                        return i + 1, token, None, {
                            "complete": True,
                            "decode_error": str(exc),
                            "error_start": start,
                            "error_end": i + 1,
                        }
                    return i + 1, token, decoded, {"complete": True}
                if byte == 92:
                    state = "escape"
                    escape_start = i
            i += 1

        if state == "unicode":
            code = "incomplete_unicode_escape"
            basis_start = escape_start if escape_start >= 0 else start
        elif state == "escape":
            code = "incomplete_escape_sequence"
            basis_start = escape_start if escape_start >= 0 else start
        else:
            code = "unterminated_string"
            basis_start = start
        return self.n, self.data[start:], None, {
            "complete": False,
            "code": code,
            "basis_start": basis_start,
            "basis_end": self.n,
            "error": error,
        }

    def parse_stream(self) -> None:
        i = self.skip_ws(0)
        while i < self.n:
            self.object_index += 1
            self.field_sequence = 0
            i = self.parse_value(i, [], None)
            i = self.skip_ws(i)

    def parse_value(self, i: int, path: list[tuple[bool, str]],
                    key_span: tuple[int, int] | None = None) -> int:
        byte = self.data[i]
        if byte == 34:
            return self.parse_string_value(i, path, key_span)
        if byte == 123:
            return self.parse_object(i, path, key_span)
        if byte == 91:
            return self.parse_array(i, path, key_span)
        if byte == 45 or is_digit(byte):
            return self.parse_number(i, path, key_span)
        if byte in (116, 102, 110):
            return self.parse_literal(i, path, key_span)
        self.syntax_errors += 1
        raise ValueError(f"unexpected byte {byte} at offset {i}")

    def key_fields(self, record: dict[str, Any],
                   key_span: tuple[int, int] | None) -> None:
        if key_span is not None:
            record["has_key"] = True
            record["key_start_byte"] = key_span[0]
            record["key_end_byte"] = key_span[1]
        else:
            record["has_key"] = False
            record["key_start_byte"] = None
            record["key_end_byte"] = None

    def parse_string_value(self, i: int, path: list[tuple[bool, str]],
                           key_span: tuple[int, int] | None) -> int:
        start = i
        next_i, token, decoded, info = self.scan_string(i)
        end = next_i
        common = {
            "path": path_to_string(path),
            "value_type": "string",
            "lexical_type": "string",
            "raw_lexeme": token.decode("utf-8", errors="replace"),
            "start_byte": start,
            "end_byte": end,
        }
        self.key_fields_record(common, key_span)
        if not info["complete"]:
            code = info["code"]
            record = self.emit_field(
                **common,
                value=None,
                verdict="resend_required",
                reason_code=code,
                reason=f"{code} at stream boundary",
                evidence_start_byte=info["basis_start"],
                evidence_end_byte=info["basis_end"],
            )
            self.emit_resend(record, code, record["reason"], start, end,
                             info["basis_start"], info["basis_end"])
            return end
        if info.get("decode_error"):
            record = self.emit_field(
                **common,
                value=None,
                verdict="rejected",
                reason_code="invalid_string_escape",
                reason=info["decode_error"],
                evidence_start_byte=info["error_start"],
                evidence_end_byte=info["error_end"],
            )
            return end
        record = self.emit_field(
            **common,
            value=decoded,
            verdict="accepted",
            reason_code="valid_string",
            reason="string closed and all escape sequences resolved",
            evidence_start_byte=start,
            evidence_end_byte=end,
        )
        return end

    def key_fields_record(self, record: dict[str, Any],
                          key_span: tuple[int, int] | None) -> None:
        record.update(self.key_span_fields(key_span))

    def key_span_fields(self, key_span: tuple[int, int] | None) -> dict[str, Any]:
        if key_span is not None:
            return {
                "has_key": True,
                "key_start_byte": key_span[0],
                "key_end_byte": key_span[1],
            }
        return {
            "has_key": False,
            "key_start_byte": None,
            "key_end_byte": None,
        }

    def parse_number(self, i: int, path: list[tuple[bool, str]],
                    key_span: tuple[int, int] | None) -> int:
        start = i
        j = i
        while j < self.n and not is_number_terminator(self.data[j]):
            j += 1
        raw = self.data[start:j].decode("ascii")
        end = j
        check = validate_number(raw)
        terminated = j < self.n
        lexical_type = "integer" if all(ch not in ".eE" for ch in raw) else "float"
        common = {
            "path": path_to_string(path),
            "value_type": "number",
            "lexical_type": lexical_type,
            "raw_lexeme": raw,
            "start_byte": start,
            "end_byte": end,
        }
        self.key_fields_record(common, key_span)
        evidence_start = start + check["error_start"]
        evidence_end = start + check["error_end"]
        if check["valid"]:
            try:
                value: Any = int(raw) if lexical_type == "integer" else float(raw)
            except ValueError:
                value = float(raw)
            self.emit_field(
                **common,
                value=value,
                verdict="accepted",
                reason_code="valid_number",
                reason=check["message"],
                evidence_start_byte=start,
                evidence_end_byte=end,
            )
        elif not terminated and check["incomplete"]:
            record = self.emit_field(
                **common,
                value=None,
                verdict="resend_required",
                reason_code=check["code"],
                reason=check["message"] + " at stream boundary",
                evidence_start_byte=evidence_start,
                evidence_end_byte=evidence_end,
            )
            self.emit_resend(record, check["code"], record["reason"],
                             start, end, evidence_start, evidence_end)
        else:
            self.emit_field(
                **common,
                value=None,
                verdict="rejected",
                reason_code=check["code"],
                reason=check["message"],
                evidence_start_byte=evidence_start,
                evidence_end_byte=evidence_end,
            )
        return end

    def parse_literal(self, i: int, path: list[tuple[bool, str]],
                      key_span: tuple[int, int] | None) -> int:
        start = i
        j = i
        while j < self.n and not is_number_terminator(self.data[j]):
            j += 1
        raw = self.data[start:j].decode("ascii", errors="replace")
        end = j
        common = {
            "path": path_to_string(path),
            "raw_lexeme": raw,
            "start_byte": start,
            "end_byte": end,
        }
        self.key_fields_record(common, key_span)
        if raw in ("true", "false", "null"):
            value_type = "null" if raw == "null" else "boolean"
            value = json.loads(raw)
            self.emit_field(
                **common,
                value_type=value_type,
                lexical_type=value_type,
                value=value,
                verdict="accepted",
                reason_code="valid_literal",
                reason="JSON literal is complete",
                evidence_start_byte=start,
                evidence_end_byte=end,
            )
        else:
            self.emit_field(
                **common,
                value_type="literal",
                lexical_type="literal",
                value=None,
                verdict="rejected",
                reason_code="invalid_literal",
                reason="expected true, false, or null",
                evidence_start_byte=start,
                evidence_end_byte=end,
            )
        return end

    def parse_object(self, i: int, path: list[tuple[bool, str]],
                     key_span: tuple[int, int] | None = None) -> int:
        open_start = i
        assert self.data[i] == 123
        i += 1
        i = self.skip_ws(i)
        member_count = 0
        if i < self.n and self.data[i] == 125:
            end = i + 1
            record = self.emit_field(
                path=path_to_string(path),
                value_type="object",
                lexical_type="empty_object",
                value={},
                raw_lexeme="{}",
                **self.key_span_fields(key_span),
                start_byte=open_start,
                end_byte=end,
                evidence_start_byte=open_start,
                evidence_end_byte=end,
                verdict="resend_required",
                reason_code="empty_object",
                reason="empty object carries no field and must be resent",
            )
            self.emit_resend(record, "empty_object", record["reason"],
                             open_start, end, open_start, end)
            return end

        while True:
            i = self.skip_ws(i)
            if i >= self.n or self.data[i] != 34:
                raise ValueError(f"expected object key at offset {i}")
            key_start = i
            key_next, key_token, key, key_info = self.scan_string(i)
            if not key_info.get("complete") or key is None:
                raise ValueError(f"unterminated object key at offset {key_start}")
            key_end = key_next
            i = key_next
            i = self.skip_ws(i)
            if i >= self.n or self.data[i] != 58:
                raise ValueError(f"expected colon at offset {i}")
            i += 1
            i = self.skip_ws(i)
            child_path = path + [(False, key)]
            i = self.parse_value(i, child_path, (key_start, key_end))
            member_count += 1
            i = self.skip_ws(i)
            if i < self.n and self.data[i] == 44:
                i += 1
                continue
            if i < self.n and self.data[i] == 125:
                return i + 1
            if i >= self.n:
                return i
            raise ValueError(f"expected comma or closing brace at offset {i}")

    def parse_array(self, i: int, path: list[tuple[bool, str]],
                    key_span: tuple[int, int] | None = None) -> int:
        open_start = i
        assert self.data[i] == 91
        i += 1
        i = self.skip_ws(i)
        if i < self.n and self.data[i] == 93:
            end = i + 1
            self.emit_field(
                path=path_to_string(path),
                value_type="array",
                lexical_type="empty_array",
                value=[],
                raw_lexeme="[]",
                **self.key_span_fields(key_span),
                start_byte=open_start,
                end_byte=end,
                evidence_start_byte=open_start,
                evidence_end_byte=end,
                verdict="accepted",
                reason_code="empty_array",
                reason="empty array is complete",
            )
            return end

        index = 0
        while True:
            i = self.skip_ws(i)
            child_path = path + [(True, str(index))]
            i = self.parse_value(i, child_path, None)
            index += 1
            i = self.skip_ws(i)
            if i < self.n and self.data[i] == 44:
                i += 1
                continue
            if i < self.n and self.data[i] == 93:
                return i + 1
            if i >= self.n:
                return i
            raise ValueError(f"expected comma or closing bracket at offset {i}")


def write_jsonl(records: list[dict[str, Any]], output: str | None) -> None:
    text = "".join(json.dumps(record, ensure_ascii=False) + "\n"
                   for record in records)
    if output:
        Path(output).write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", "-i", required=True)
    parser.add_argument("--output", "-o", help="reference JSONL path")
    parser.add_argument("--resend-output", help="optional resend reference JSONL")
    args = parser.parse_args()

    data = Path(args.input).read_bytes()
    scanner = ReferenceScanner(data)
    scanner.parse_stream()
    write_jsonl(scanner.records, args.output)
    if args.resend_output:
        write_jsonl(scanner.resends, args.resend_output)
    summary = {
        "input_bytes": len(data),
        "objects": scanner.object_index,
        "fields": len(scanner.records),
        "resend_items": len(scanner.resends),
        "syntax_errors": scanner.syntax_errors,
    }
    print(json.dumps(summary, ensure_ascii=False), file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
