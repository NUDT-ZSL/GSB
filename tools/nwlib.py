#!/usr/bin/env python3
"""Independent NightWatch fixed-width format helpers.

This module deliberately does not import or shell out to the C++ implementation.
It is shared by the deterministic corpus generator and the independent oracle.
"""

from __future__ import annotations

import dataclasses
import hashlib
import re
from pathlib import Path
from typing import Iterable

SCHEMA = "nightwatch-fixed-width-spec/v1"
DECIMAL_RE = re.compile(r"^[+-]?(([0-9]+(\.[0-9]*)?)|(\.[0-9]+))([eE][+-]?[0-9]+)?$")
UINT_RE = re.compile(r"^[0-9]+$")


@dataclasses.dataclass(frozen=True)
class Field:
    name: str
    start: int
    width: int
    kind: str
    style: str
    align: str

    @property
    def end(self) -> int:
        return self.start + self.width - 1

    @property
    def offset(self) -> int:
        return self.start - 1


@dataclasses.dataclass
class Spec:
    path: Path
    content: bytes
    spec_id: str
    platform_version: str
    line_width: int
    allow_crlf: bool
    allow_blank: bool
    fields: list[Field]
    grades: list[tuple[str, str]]

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.content).hexdigest()

    def field(self, name: str) -> Field:
        for field in self.fields:
            if field.name == name:
                return field
        raise ValueError(f"format spec has no field {name!r}")

    def normalized_layout(self) -> str:
        lines = ["nightwatch-column-layout/v1", f"line_width={self.line_width}"]
        for field in self.fields:
            lines.append(
                f"{field.name}|{field.start}|{field.width}|{field.kind}|"
                f"{field.style}|{field.align}"
            )
        for label, upper in self.grades:
            lines.append(f"grade|{label}|{upper}")
        return "\n".join(lines) + "\n"

    @property
    def layout_sha256(self) -> str:
        return hashlib.sha256(self.normalized_layout().encode()).hexdigest()


@dataclasses.dataclass(frozen=True)
class Decimal:
    lexeme: str
    negative: bool
    digits: str
    fraction_digits: int
    exponent: int
    zero: bool


def trim(text: str) -> str:
    return text.strip(" ")


def split_value(text: str) -> list[str]:
    separator = "|" if "|" in text else ","
    return text.split(separator)


def parse_spec(path: str | Path) -> Spec:
    path = Path(path)
    content = path.read_bytes()
    spec_id = ""
    platform_version = ""
    line_width = 0
    allow_crlf = True
    allow_blank = False
    fields: list[Field] = []
    grades: list[tuple[str, str]] = []
    saw_schema = False
    for line_number, raw in enumerate(content.decode("utf-8").splitlines(), 1):
        text = trim(raw)
        if not text or text.startswith("#"):
            continue
        if not saw_schema:
            if text != SCHEMA:
                raise ValueError(f"{path}:{line_number}: expected {SCHEMA}")
            saw_schema = True
            continue
        if "=" not in text:
            raise ValueError(f"{path}:{line_number}: expected key=value")
        key, value = (trim(part) for part in text.split("=", 1))
        if key == "spec_id":
            spec_id = value
        elif key == "platform_version":
            platform_version = value
        elif key == "line_width":
            line_width = int(value)
        elif key == "allow_crlf":
            allow_crlf = value in ("true", "1", "yes")
        elif key == "allow_blank":
            allow_blank = value in ("true", "1", "yes")
        elif key == "field":
            parts = split_value(value)
            if len(parts) < 6:
                raise ValueError(f"{path}:{line_number}: malformed field")
            name = trim(parts[0])
            start = int(trim(parts[1]))
            width = int(trim(parts[2]))
            kind = trim(parts[3]).lower()
            style = trim(parts[4]).lower()
            align = trim(parts[5]).lower()
            if kind not in ("uint", "int", "decimal", "text"):
                raise ValueError(f"unknown field kind {kind}")
            if style not in ("preserve", "plain", "scientific", "auto", "exact"):
                raise ValueError(f"unknown field style {style}")
            if style == "exact":
                style = "preserve"
            if not align:
                align = "left" if kind == "text" else "right"
            fields.append(Field(name, start, width, kind, style, align))
        elif key == "grade":
            parts = split_value(value)
            if len(parts) != 2:
                raise ValueError(f"{path}:{line_number}: malformed grade")
            grades.append((trim(parts[0]), trim(parts[1])))
        else:
            raise ValueError(f"{path}:{line_number}: unknown key {key}")
    if not saw_schema or not spec_id or not platform_version or not line_width:
        raise ValueError("incomplete format spec")
    fields.sort(key=lambda item: item.start)
    previous_end = 0
    names: set[str] = set()
    for field in fields:
        if field.start <= previous_end or field.end > line_width:
            raise ValueError(f"field {field.name!r} overlaps or overflows")
        if field.name in names:
            raise ValueError(f"duplicate field {field.name!r}")
        names.add(field.name)
        previous_end = field.end
    for required, kind, style in (
        ("view_id", "uint", None),
        ("observed_at", "uint", None),
        ("target_brightness", "decimal", None),
        ("sky_background", "decimal", None),
        ("detection_count", "uint", None),
    ):
        field = next((item for item in fields if item.name == required), None)
        if field is None or field.kind != kind:
            raise ValueError(f"required field {required!r} has wrong kind")
        if style is not None and field.style != style:
            raise ValueError(f"required field {required!r} has wrong style")
    if not grades:
        raise ValueError("at least one grade is required")
    return Spec(
        path=path,
        content=content,
        spec_id=spec_id,
        platform_version=platform_version,
        line_width=line_width,
        allow_crlf=allow_crlf,
        allow_blank=allow_blank,
        fields=fields,
        grades=grades,
    )


def parse_decimal(text: str) -> Decimal:
    if not DECIMAL_RE.fullmatch(text):
        raise ValueError(f"invalid decimal spelling: {text!r}")
    negative = text.startswith("-")
    unsigned = text[1:] if text[:1] in "+-" else text
    if "e" in unsigned.lower():
        mantissa, exponent_text = re.split("[eE]", unsigned, maxsplit=1)
    else:
        mantissa, exponent_text = unsigned, "0"
    if "." in mantissa:
        before, after = mantissa.split(".", 1)
    else:
        before, after = mantissa, ""
    digits = before + after
    return Decimal(
        lexeme=text,
        negative=negative,
        digits=digits,
        fraction_digits=len(after),
        exponent=int(exponent_text),
        zero=all(char == "0" for char in digits),
    )


def _significant_digits(value: Decimal) -> str:
    return value.digits.lstrip("0")


def _decimal_position(value: Decimal) -> int:
    return len(_significant_digits(value)) + value.exponent - value.fraction_digits


def render_plain(value: Decimal, width: int) -> str | None:
    if value.zero:
        text = "-0" if value.negative else "0"
        return text if len(text) <= width else None
    digits = _significant_digits(value)
    position = _decimal_position(value)
    sign = "-" if value.negative else ""
    if position <= 0:
        text = sign + "0." + ("0" * -position) + digits
    elif position >= len(digits):
        text = sign + digits + ("0" * (position - len(digits)))
    else:
        text = sign + digits[:position] + "." + digits[position:]
    return text if len(text) <= width else None


def render_scientific(value: Decimal, width: int) -> str | None:
    if value.zero:
        text = "-0e+0" if value.negative else "0e+0"
        return text if len(text) <= width else None
    digits = _significant_digits(value)
    exponent = _decimal_position(value) - 1
    sign = "-" if value.negative else ""
    coefficient = digits[0] + (("." + digits[1:]) if len(digits) > 1 else "")
    text = f"{sign}{coefficient}e{'+' if exponent >= 0 else '-'}{abs(exponent)}"
    return text if len(text) <= width else None


def canonical_decimal(value: Decimal, style: str, width: int) -> str:
    if style == "preserve":
        if len(value.lexeme) > width:
            raise ValueError("decimal overflows field width")
        return value.lexeme
    if style == "plain":
        candidate = render_plain(value, width)
    elif style == "scientific":
        candidate = render_scientific(value, width)
    elif style == "auto":
        plain = render_plain(value, width)
        scientific = render_scientific(value, width)
        if plain is not None and (scientific is None or len(plain) <= len(scientific)):
            candidate = plain
        else:
            candidate = scientific
    else:
        raise ValueError(f"unknown decimal style {style}")
    if candidate is not None:
        return candidate
    if len(value.lexeme) <= width:
        return value.lexeme
    raise ValueError("decimal cannot be represented without overflow")


def compare_magnitude(left: Decimal, right: Decimal) -> int:
    if left.zero and right.zero:
        return 0
    if left.zero:
        return -1
    if right.zero:
        return 1
    a = _significant_digits(left)
    b = _significant_digits(right)
    pa = len(a) + left.exponent - left.fraction_digits
    pb = len(b) + right.exponent - right.fraction_digits
    if pa != pb:
        return -1 if pa < pb else 1
    for i in range(max(len(a), len(b))):
        ac = a[i] if i < len(a) else "0"
        bc = b[i] if i < len(b) else "0"
        if ac != bc:
            return -1 if ac < bc else 1
    return 0


def decimal_greater_than(left: Decimal, right: Decimal) -> bool:
    if left.zero and right.zero:
        return False
    if left.zero:
        return right.negative
    if right.zero:
        return not left.negative
    if left.negative != right.negative:
        return not left.negative
    magnitude = compare_magnitude(left, right)
    return magnitude < 0 if left.negative else magnitude > 0


def parse_grade_bounds(spec: Spec) -> list[tuple[str, Decimal | None]]:
    bounds: list[tuple[str, Decimal | None]] = []
    for label, upper in spec.grades:
        if upper in ("+inf", "inf"):
            bounds.append((label, None))
        else:
            bounds.append((label, parse_decimal(upper)))
    return bounds


def classify_grade(value: Decimal, bounds: list[tuple[str, Decimal | None]]) -> str:
    for label, upper in bounds:
        if upper is None or not decimal_greater_than(value, upper):
            return label
    return bounds[-1][0]


def parse_uint(text: str, field: Field) -> int:
    if not UINT_RE.fullmatch(text):
        raise ValueError(f"field {field.name!r} is not an unsigned decimal")
    value = int(text, 10)
    if value > (1 << 64) - 1:
        raise ValueError(f"field {field.name!r} exceeds uint64")
    return value


def parse_line(line: bytes | str, spec: Spec) -> dict[str, object]:
    if isinstance(line, bytes):
        text = line.decode("utf-8")
    else:
        text = line
    if text.endswith("\r"):
        if not spec.allow_crlf:
            raise ValueError("carriage return is not allowed")
        text = text[:-1]
    if len(text) != spec.line_width:
        raise ValueError(f"line width {len(text)} != {spec.line_width}")
    result: dict[str, object] = {"_line": text}
    for field in spec.fields:
        raw = text[field.offset : field.offset + field.width]
        value = trim(raw)
        if field.kind == "uint":
            result[field.name] = parse_uint(value, field)
        elif field.kind == "int":
            if not re.fullmatch(r"[+-]?[0-9]+", value):
                raise ValueError(f"field {field.name!r} is not a signed decimal")
            number = int(value, 10)
            if not -(1 << 63) <= number < (1 << 63):
                raise ValueError(f"field {field.name!r} exceeds int64")
            result[field.name] = number
        elif field.kind == "decimal":
            result[field.name] = parse_decimal(value)
        else:
            result[field.name] = value
    return result


def render_record(values: dict[str, str], spec: Spec) -> str:
    pieces: list[str] = []
    cursor = 0
    for field in spec.fields:
        if field.offset < cursor:
            raise ValueError("overlapping field layout")
        pieces.append(" " * (field.offset - cursor))
        text = values[field.name]
        if len(text) > field.width:
            raise ValueError(f"field {field.name!r} overflows")
        padding = " " * (field.width - len(text))
        pieces.append(text + padding if field.align == "left" else padding + text)
        cursor = field.offset + field.width
    pieces.append(" " * (spec.line_width - cursor))
    return "".join(pieces)


def render_expected(parsed: dict[str, object], spec: Spec) -> str:
    values: dict[str, str] = {}
    for field in spec.fields:
        value = parsed[field.name]
        if field.kind == "uint":
            values[field.name] = str(value) if field.style == "plain" else _raw_field(
                parsed["_line"], field
            )
        elif field.kind == "int":
            values[field.name] = str(value) if field.style == "plain" else _raw_field(
                parsed["_line"], field
            )
        elif field.kind == "decimal":
            values[field.name] = canonical_decimal(value, field.style, field.width)
        else:
            values[field.name] = str(value)
    return render_record(values, spec)


def _raw_field(line: str, field: Field) -> str:
    return trim(line[field.offset : field.offset + field.width])


def aggregate_line(
    parsed: dict[str, object],
    spec: Spec,
    bounds: list[tuple[str, Decimal | None]],
    views: dict[int, dict[str, object]],
) -> None:
    view_id = int(parsed["view_id"])
    observed_at = int(parsed["observed_at"])
    detection = int(parsed["detection_count"])
    grade = classify_grade(parsed["target_brightness"], bounds)  # type: ignore[arg-type]
    state = views.setdefault(
        view_id,
        {
            "records": 0,
            "detected_rows": 0,
            "detection_sum": 0,
            "min_observed_at": observed_at,
            "max_observed_at": observed_at,
            "grades": {label: 0 for label, _ in spec.grades},
        },
    )
    state["records"] = int(state["records"]) + 1
    if detection > 0:
        state["detected_rows"] = int(state["detected_rows"]) + 1
    state["detection_sum"] = int(state["detection_sum"]) + detection
    state["min_observed_at"] = min(int(state["min_observed_at"]), observed_at)
    state["max_observed_at"] = max(int(state["max_observed_at"]), observed_at)
    state["grades"][grade] = int(state["grades"][grade]) + 1


def totals_from_views(views: dict[int, dict[str, object]], grades: Iterable[str]) -> dict[str, object]:
    labels = list(grades)
    totals: dict[str, object] = {
        "records": 0,
        "detected_rows": 0,
        "detection_sum": 0,
        "min_observed_at": None,
        "max_observed_at": None,
        "grades": {label: 0 for label in labels},
    }
    for state in views.values():
        totals["records"] = int(totals["records"]) + int(state["records"])
        totals["detected_rows"] = int(totals["detected_rows"]) + int(
            state["detected_rows"]
        )
        totals["detection_sum"] = int(totals["detection_sum"]) + int(
            state["detection_sum"]
        )
        low = int(state["min_observed_at"])
        high = int(state["max_observed_at"])
        totals["min_observed_at"] = (
            low
            if totals["min_observed_at"] is None
            else min(int(totals["min_observed_at"]), low)
        )
        totals["max_observed_at"] = (
            high
            if totals["max_observed_at"] is None
            else max(int(totals["max_observed_at"]), high)
        )
        for label in labels:
            totals["grades"][label] = int(totals["grades"][label]) + int(  # type: ignore[index]
                state["grades"][label]  # type: ignore[index]
            )
    return totals
