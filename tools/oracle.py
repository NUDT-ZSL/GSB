"""Independent Python model of the wxarchive input and output semantics.

This module intentionally does not import or invoke any C++ implementation.  It
parses report bodies, validates boundaries, encodes canonical values, and
resolves revision ownership directly from the JSONL interchange records.
"""

from __future__ import annotations

import math
import re
import struct
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

FRAME_HEADER_SIZE = 64
INDEX_HEADER_SIZE = 32
INDEX_RECORD_SIZE = 80

FIELD_TIME = 1 << 0
FIELD_WIND_DIRECTION = 1 << 1
FIELD_WIND_SPEED = 1 << 2
FIELD_WIND_GUST = 1 << 3
FIELD_VISIBILITY = 1 << 4
FIELD_QNH = 1 << 5

VIS_UNIT_MASK = 0x3
VIS_UNIT_M = 0
VIS_UNIT_SM_CENTI = 1
VIS_UNIT_KM_TENTHS = 2
SPEED_UNIT_MASK = 0x3 << 2
SPEED_UNIT_MPS = 1 << 2
QNH_UNIT_INHG = 1 << 4
VIS_GREATER = 1 << 5
VIS_LESS = 1 << 6

DECISION_ARCHIVED = "archived"
DECISION_PENDING = "pending_continuation"
DECISION_REJECTED = "rejected_uncodable"

REASON_RANK = {
    name: index
    for index, name in enumerate(
        [
            "ok",
            "truncated_at_boundary",
            "boundary_length_mismatch",
            "empty_body",
            "invalid_message_type",
            "message_type_mismatch",
            "station_mismatch",
            "nonstandard_time",
            "time_out_of_range",
            "duplicate_time",
            "nonstandard_wind",
            "wind_out_of_range",
            "duplicate_wind",
            "nonstandard_visibility",
            "visibility_out_of_range",
            "duplicate_visibility",
            "nonstandard_qnh",
            "qnh_out_of_range",
            "duplicate_qnh",
            "unit_mismatch",
            "body_too_large",
            "io_error",
            "internal_error",
        ]
    )
}

OWNERSHIP_CODES = [
    "accepted",
    "accepted_missing_revision",
    "accepted_unorderable_revision",
    "duplicate_revision_identical",
    "duplicate_revision_conflict_first_wins",
    "superseded_by_higher_revision",
    "stale_lower_revision_ignored",
    "unorderable_revision_ignored",
    "unversioned_superseded",
    "duplicate_unorderable_revision_identical",
    "duplicate_unorderable_revision_conflict_first_wins",
    "other_unorderable_revision_ignored",
    "duplicate_missing_revision_identical",
    "duplicate_missing_revision_conflict_first_wins",
]


def _upper(text: str) -> str:
    return text.upper()


def _is_digits(text: str) -> bool:
    return bool(text) and text.isascii() and text.isdigit()


def _norm_unit(text: str) -> str:
    return "".join(ch for ch in text.upper() if ch not in "_- ")


def _unit_knots(text: str) -> bool:
    unit = _norm_unit(text)
    return unit in ("", "KT", "KTS", "KNOT", "KNOTS")


def _unit_mps(text: str) -> bool:
    return _norm_unit(text) in ("MPS", "M/S", "MS")


def _unit_meters(text: str) -> bool:
    return _norm_unit(text) in (
        "",
        "M",
        "METER",
        "METERS",
        "METRE",
        "METRES",
    )


def _unit_sm(text: str) -> bool:
    return _norm_unit(text) in ("SM", "STATUTEMILE", "STATUTEMILES", "MI")


def _unit_km(text: str) -> bool:
    return _norm_unit(text) in (
        "KM",
        "KILOMETER",
        "KILOMETERS",
        "KILOMETRE",
        "KILOMETRES",
    )


def _unit_hpa(text: str) -> bool:
    return _norm_unit(text) in (
        "",
        "HPA",
        "HECTOPASCAL",
        "HECTOPASCALS",
    )


def _unit_inhg(text: str) -> bool:
    return _norm_unit(text) in ("INHG", "INCHHG", "INCHESHG")


@dataclass
class Parsed:
    ok: bool
    reason: str
    message_type: str = "UNKNOWN"
    station: str = ""
    values: dict[str, int] = field(default_factory=dict)
    presence: int = 0
    flags: int = 0
    issues: list[dict[str, str]] = field(default_factory=list)

    def set_value(self, name: str, bit: int, value: int) -> None:
        self.values[name] = value
        self.presence |= bit


class _State:
    def __init__(self, message_type: str) -> None:
        self.result = Parsed(True, "ok", message_type=message_type)
        self.time_seen = False
        self.wind_seen = False
        self.visibility_seen = False
        self.cavok_seen = False
        self.qnh_seen = False

    def issue(self, field_name: str, raw: str, reason: str, detail: str) -> None:
        if self.result.ok:
            self.result.ok = False
            self.result.reason = reason
        self.result.issues.append(
            {"field": field_name, "raw": raw, "detail": detail}
        )


def _parse_time(token: str, state: _State) -> None:
    if len(token) < 2 or not token.upper().endswith("Z"):
        return
    digits = token[:-1]
    if not _is_digits(digits):
        return
    if state.time_seen:
        state.issue("time", token, "duplicate_time", "multiple time groups")
        return
    state.time_seen = True
    if len(digits) != 6:
        state.issue(
            "time",
            token,
            "nonstandard_time",
            "expected six digits followed by Z",
        )
        return
    day, hour, minute = int(digits[0:2]), int(digits[2:4]), int(digits[4:6])
    if not (1 <= day <= 31 and 0 <= hour <= 23 and 0 <= minute <= 59):
        state.issue(
            "time",
            token,
            "time_out_of_range",
            "day/hour/minute outside 01..31 / 00..23 / 00..59",
        )
        return
    state.result.set_value("time_ddhhmm", FIELD_TIME, day * 10000 + hour * 100 + minute)


def _parse_wind(token: str, state: _State) -> None:
    upper = token.upper()
    if upper.endswith("MPS"):
        unit_size = 3
        knots = False
    elif upper.endswith("KT"):
        unit_size = 2
        knots = True
    elif upper.endswith(("KTS", "M/S", "KMH")):
        if not state.wind_seen:
            state.wind_seen = True
            state.issue(
                "wind",
                token,
                "nonstandard_wind",
                "unsupported wind-speed unit or nonstandard suffix",
            )
        else:
            state.issue("wind", token, "duplicate_wind", "multiple wind groups")
        return
    else:
        return

    if state.wind_seen:
        state.issue("wind", token, "duplicate_wind", "multiple wind groups")
        return
    state.wind_seen = True
    core = token[:-unit_size]
    gust_text = ""
    if "G" in core.upper():
        gust_index = core.upper().find("G")
        gust_text = core[gust_index + 1 :]
        core = core[:gust_index]
        if not gust_text:
            state.issue("wind", token, "nonstandard_wind", "empty gust group")
            return
    if len(core) >= 5 and core.upper().startswith("VRB"):
        has_direction = False
        speed_text = core[3:]
    elif len(core) >= 5:
        has_direction = True
        direction_text = core[:3]
        speed_text = core[3:]
        if not _is_digits(direction_text):
            state.issue(
                "wind",
                token,
                "nonstandard_wind",
                "direction is not three digits or VRB",
            )
            return
        direction = int(direction_text)
        if direction > 360:
            state.issue(
                "wind",
                token,
                "wind_out_of_range",
                "wind direction outside 000..360",
            )
            return
    else:
        state.issue("wind", token, "nonstandard_wind", "wind group is too short")
        return
    if not (2 <= len(speed_text) <= 3) or not _is_digits(speed_text):
        state.issue(
            "wind",
            token,
            "nonstandard_wind",
            "speed is not two or three digits",
        )
        return
    speed = int(speed_text)
    speed_limit = 250 if knots else 75
    if speed > speed_limit:
        state.issue(
            "wind",
            token,
            "wind_out_of_range",
            "speed exceeds 250 KT" if knots else "speed exceeds 75 MPS",
        )
        return
    if gust_text:
        if not (2 <= len(gust_text) <= 3) or not _is_digits(gust_text):
            state.issue(
                "wind",
                token,
                "nonstandard_wind",
                "gust is not two or three digits",
            )
            return
        gust = int(gust_text)
        gust_limit = 300 if knots else 100
        if gust > gust_limit:
            state.issue(
                "wind",
                token,
                "wind_out_of_range",
                "gust exceeds 300 KT" if knots else "gust exceeds 100 MPS",
            )
            return
    if has_direction:
        state.result.set_value("wind_direction_deg", FIELD_WIND_DIRECTION, direction)
    state.result.set_value("wind_speed_x10", FIELD_WIND_SPEED, speed * 10)
    if gust_text:
        state.result.set_value("wind_gust_x10", FIELD_WIND_GUST, int(gust_text) * 10)
    if not knots:
        state.result.flags |= SPEED_UNIT_MPS


def _parse_visibility(token: str, previous: str, state: _State) -> None:
    upper = token.upper()
    if upper == "CAVOK":
        if state.cavok_seen or state.visibility_seen:
            state.issue(
                "visibility",
                token,
                "duplicate_visibility",
                "multiple visibility groups",
            )
            return
        state.cavok_seen = True
        return
    if upper.endswith("NDV"):
        token = token[:-3]
        upper = token.upper()
    shaped = False
    ok = False
    out_of_range = False
    has_value = True
    value = 0
    unit = VIS_UNIT_M
    qualifier = 0
    detail = ""

    if _is_digits(token) and len(token) >= 4:
        shaped = True
        if len(token) != 4:
            detail = "metric visibility must be exactly four digits"
        else:
            value = int(token)
            unit = VIS_UNIT_M
            ok = True
    elif upper.endswith("SM"):
        shaped = True
        core = token[:-2]
        if core[:1].upper() == "P":
            qualifier = VIS_GREATER
            core = core[1:]
        elif core[:1].upper() == "M":
            qualifier = VIS_LESS
            core = core[1:]
        whole = 0
        if "/" in core and _is_digits(previous) and len(previous) <= 2:
            whole = int(previous)
        slash = core.find("/")
        if slash >= 0:
            numerator_text = core[:slash]
            denominator_text = core[slash + 1 :]
            if (
                not _is_digits(numerator_text)
                or not _is_digits(denominator_text)
                or int(denominator_text) == 0
                or int(numerator_text) >= int(denominator_text)
            ):
                detail = "invalid fractional statute-mile visibility"
            else:
                numerator = int(numerator_text)
                denominator = int(denominator_text)
                centi = whole * 100 + (numerator * 100) // denominator
                if (numerator * 100) % denominator != 0:
                    out_of_range = True
                    detail = (
                        "fraction is not exactly representable with 0.01 SM resolution"
                    )
                elif centi > 1000:
                    out_of_range = True
                    detail = "visibility exceeds 10.00 SM"
                else:
                    value = centi
                    unit = VIS_UNIT_SM_CENTI
                    ok = True
        else:
            dot = core.find(".")
            if dot >= 0:
                whole_text = core[:dot]
                fraction_text = core[dot + 1 :]
                if (
                    not _is_digits(whole_text)
                    or len(fraction_text) != 2
                    or not _is_digits(fraction_text)
                ):
                    detail = "statute-mile decimal must have exactly two digits"
                else:
                    centi = int(whole_text) * 100 + int(fraction_text)
                    if centi > 1000:
                        out_of_range = True
                        detail = "visibility exceeds 10.00 SM"
                    else:
                        value = centi
                        unit = VIS_UNIT_SM_CENTI
                        ok = True
            elif not _is_digits(core) or len(core) > 2:
                detail = "statute-mile visibility is not numeric"
            else:
                miles = int(core)
                if miles > 10:
                    out_of_range = True
                    detail = "visibility exceeds 10 SM"
                else:
                    value = miles * 100
                    unit = VIS_UNIT_SM_CENTI
                    ok = True
    elif upper.endswith("KM"):
        shaped = True
        core = token[:-2]
        dot = core.find(".")
        if dot < 0:
            if not _is_digits(core) or len(core) > 3:
                detail = "kilometre visibility is not numeric"
            else:
                tenths = int(core) * 10
                if tenths > 1000:
                    out_of_range = True
                    detail = "visibility exceeds 100.0 KM"
                else:
                    value = tenths
                    unit = VIS_UNIT_KM_TENTHS
                    ok = True
        else:
            whole_text = core[:dot]
            fraction_text = core[dot + 1 :]
            if (
                not _is_digits(whole_text)
                or len(fraction_text) != 1
                or not _is_digits(fraction_text)
            ):
                detail = "kilometre decimal must have exactly one digit"
            else:
                tenths = int(whole_text) * 10 + int(fraction_text)
                if tenths > 1000:
                    out_of_range = True
                    detail = "visibility exceeds 100.0 KM"
                else:
                    value = tenths
                    unit = VIS_UNIT_KM_TENTHS
                    ok = True
    if not shaped:
        return
    if state.visibility_seen or state.cavok_seen:
        state.issue(
            "visibility",
            token,
            "duplicate_visibility",
            "multiple visibility groups",
        )
        return
    state.visibility_seen = True
    if not ok:
        state.issue(
            "visibility",
            token,
            "visibility_out_of_range" if out_of_range else "nonstandard_visibility",
            detail or "malformed visibility group",
        )
        return
    if has_value:
        state.result.set_value("visibility_scaled", FIELD_VISIBILITY, value)
    state.result.flags |= unit | qualifier


def _parse_qnh(token: str, state: _State) -> None:
    if len(token) < 2:
        return
    prefix = token[0].upper()
    if prefix not in ("Q", "A") or not token[1].isdigit():
        return
    shaped = True
    del shaped
    ok = False
    out_of_range = False
    value = 0
    in_hg = prefix == "A"
    detail = ""
    if in_hg:
        digits = token[1:]
        if len(digits) != 4 or not _is_digits(digits):
            detail = "inHg QNH must be A followed by exactly four digits"
        else:
            value = int(digits)
            if value < 2000 or value > 3500:
                out_of_range = True
                detail = "inHg QNH outside 20.00..35.00"
            else:
                ok = True
    else:
        digits = token[1:]
        fraction = ""
        if "." in digits:
            digits, fraction = digits.split(".", 1)
        if (
            len(digits) != 4
            or not _is_digits(digits)
            or (fraction and (len(fraction) != 1 or not _is_digits(fraction)))
        ):
            detail = (
                "hPa QNH must be Q followed by four digits and at most one decimal"
            )
        else:
            scaled = int(digits) * 10 + (int(fraction) if fraction else 0)
            if scaled < 8000 or scaled > 11000:
                out_of_range = True
                detail = "hPa QNH outside 800.0..1100.0"
            else:
                value = scaled
                ok = True
    if state.qnh_seen:
        state.issue("qnh", token, "duplicate_qnh", "multiple QNH groups")
        return
    state.qnh_seen = True
    if not ok:
        state.issue(
            "qnh",
            token,
            "qnh_out_of_range" if out_of_range else "nonstandard_qnh",
            detail or "malformed QNH group",
        )
        return
    state.result.set_value("qnh_scaled", FIELD_QNH, value)
    if in_hg:
        state.result.flags |= QNH_UNIT_INHG


def _tokenize(body: str) -> list[str]:
    result = []
    for token in body.split():
        result.append(token.rstrip("=\r\n"))
    return result


def _is_modifier(token: str) -> bool:
    return token.upper() in ("COR", "AMD", "AUTO", "NIL", "RTD")


def _check_units(
    units: dict[str, str], state: _State
) -> None:
    visibility_hint = units.get("visibility", "")
    wind_hint = units.get("wind_speed", units.get("speed", ""))
    qnh_hint = units.get("qnh", units.get("pressure", ""))
    result = state.result
    if "visibility_scaled" in result.values and visibility_hint:
        vis_unit = result.flags & VIS_UNIT_MASK
        matches = (
            (vis_unit == VIS_UNIT_M and _unit_meters(visibility_hint))
            or (vis_unit == VIS_UNIT_SM_CENTI and _unit_sm(visibility_hint))
            or (vis_unit == VIS_UNIT_KM_TENTHS and _unit_km(visibility_hint))
        )
        if not matches:
            state.issue(
                "visibility",
                "",
                "unit_mismatch",
                "declared visibility unit does not match body token",
            )
    if "wind_speed_x10" in result.values and wind_hint:
        mps = (result.flags & SPEED_UNIT_MASK) == SPEED_UNIT_MPS
        matches = _unit_mps(wind_hint) if mps else _unit_knots(wind_hint)
        if not matches:
            state.issue(
                "wind",
                "",
                "unit_mismatch",
                "declared wind-speed unit does not match body token",
            )
    if "qnh_scaled" in result.values and qnh_hint:
        in_hg = bool(result.flags & QNH_UNIT_INHG)
        matches = _unit_inhg(qnh_hint) if in_hg else _unit_hpa(qnh_hint)
        if not matches:
            state.issue(
                "qnh",
                "",
                "unit_mismatch",
                "declared QNH unit does not match body token",
            )


def parse_body(
    body: str,
    declared_type: str = "",
    declared_station: str = "",
    units: dict[str, str] | None = None,
) -> Parsed:
    units = units or {}
    tokens = _tokenize(body)
    if not tokens:
        return Parsed(False, "empty_body")
    first = tokens[0].upper()
    if first == "METAR":
        message_type = "METAR"
    elif first == "SPECI":
        message_type = "SPECI"
    else:
        return Parsed(
            False,
            "invalid_message_type",
            issues=[
                {
                    "field": "message_type",
                    "raw": tokens[0],
                    "detail": "first body token is not METAR or SPECI",
                }
            ],
        )
    state = _State(message_type)
    if declared_type and declared_type.upper() != message_type:
        state.issue(
            "message_type",
            declared_type,
            "message_type_mismatch",
            "declared type does not match first body token",
        )
    station = ""
    for index, token in enumerate(tokens):
        if index == 0:
            continue
        if not station and index <= 4 and not _is_modifier(token):
            station = token
        previous = tokens[index - 1]
        _parse_time(token, state)
        _parse_wind(token, state)
        _parse_visibility(token, previous, state)
        _parse_qnh(token, state)
    state.result.station = station
    if declared_station and station and declared_station.upper() != station.upper():
        state.issue(
            "station",
            declared_station,
            "station_mismatch",
            "declared station differs from body station",
        )
    _check_units(units, state)
    return state.result


@dataclass
class ExpectedArrival:
    source: dict[str, Any] | None
    sequence: int
    decision: str
    reason: str
    parsed: Parsed | None
    offset: int | None = None
    length: int | None = None
    frame_ordinal: int | None = None
    body: bytes = b""
    payload_crc32: int | None = None
    message_id_value: str = ""
    revision_value: str = ""
    arrival_id_value: str = ""

    @property
    def message_id(self) -> str:
        if self.source is not None:
            return str(self.source.get("message_id", ""))
        return self.message_id_value

    @property
    def revision(self) -> str:
        if self.source is not None:
            value = self.source.get(
                "revision", self.source.get("revision_id", "")
            )
            return str(value) if value is not None else ""
        return self.revision_value

    @property
    def arrival_id(self) -> str:
        if self.source is not None:
            return str(self.source.get("arrival_id", ""))
        return self.arrival_id_value


def expect_one(source: dict[str, Any], sequence: int) -> ExpectedArrival:
    body_text = str(source.get("body", source.get("message", "")))
    body = body_text.encode("utf-8")
    decision = DECISION_ARCHIVED
    reason = "ok"
    parsed: Parsed | None = None
    complete = bool(source.get("complete", True)) and not bool(
        source.get("truncated", False)
    )
    start = source.get("source_start", source.get("start"))
    end = source.get("source_end", source.get("end"))
    if not complete:
        decision, reason = DECISION_PENDING, "truncated_at_boundary"
    elif not body:
        decision, reason = DECISION_REJECTED, "empty_body"
    elif (start is None) != (end is None):
        decision, reason = DECISION_REJECTED, "boundary_length_mismatch"
    elif start is not None and (
        int(end) < int(start) or int(end) - int(start) != len(body)
    ):
        decision, reason = DECISION_REJECTED, "boundary_length_mismatch"
    else:
        parsed = parse_body(
            body_text,
            str(source.get("message_type", source.get("type", ""))),
            str(source.get("station", source.get("station_id", ""))),
            source.get("units") or {},
        )
        if not parsed.ok:
            decision, reason = DECISION_REJECTED, parsed.reason
        elif len(body) > 0xFFFFFFFF - FRAME_HEADER_SIZE:
            decision, reason = DECISION_REJECTED, "body_too_large"
    revision_value = source.get("revision", source.get("revision_id", ""))
    return ExpectedArrival(
        source=source,
        sequence=sequence,
        decision=decision,
        reason=reason,
        parsed=parsed,
        body=body,
        message_id_value=str(source.get("message_id", "")),
        revision_value=str(revision_value) if revision_value is not None else "",
        arrival_id_value=str(source.get("arrival_id", "")),
    )


def expected_arrivals(records: Iterable[dict[str, Any]]) -> list[ExpectedArrival]:
    result: list[ExpectedArrival] = []
    offset = 0
    frame_ordinal = 0
    for sequence, source in enumerate(records):
        expected = expect_one(source, sequence)
        if expected.decision == DECISION_ARCHIVED:
            expected.offset = offset
            expected.length = FRAME_HEADER_SIZE + len(expected.body)
            expected.frame_ordinal = frame_ordinal
            expected.payload_crc32 = zlib.crc32(expected.body) & 0xFFFFFFFF
            offset += expected.length
            frame_ordinal += 1
        result.append(expected)
    return result


def expected_header(expected: ExpectedArrival) -> bytes:
    assert expected.decision == DECISION_ARCHIVED
    assert expected.parsed is not None
    parsed = expected.parsed
    values = [
        parsed.values.get("time_ddhhmm", 0),
        parsed.values.get("wind_direction_deg", 0),
        parsed.values.get("wind_speed_x10", 0),
        parsed.values.get("wind_gust_x10", 0),
        parsed.values.get("visibility_scaled", 0),
        parsed.values.get("qnh_scaled", 0),
    ]
    message_type = 1 if parsed.message_type == "METAR" else 2
    header = bytearray(FRAME_HEADER_SIZE)
    struct.pack_into("<I", header, 0, 0x31465857)
    struct.pack_into("<H", header, 4, 1)
    struct.pack_into("<H", header, 6, FRAME_HEADER_SIZE)
    struct.pack_into("<Q", header, 8, expected.sequence)
    struct.pack_into("<I", header, 16, len(expected.body))
    struct.pack_into("<H", header, 20, message_type)
    struct.pack_into("<H", header, 22, 0)
    struct.pack_into("<I", header, 24, parsed.flags)
    struct.pack_into("<I", header, 28, parsed.presence)
    struct.pack_into("<i", header, 32, values[0])
    struct.pack_into("<i", header, 36, values[1])
    struct.pack_into("<i", header, 40, values[2])
    struct.pack_into("<i", header, 44, values[3])
    struct.pack_into("<i", header, 48, values[4])
    struct.pack_into("<i", header, 52, values[5])
    struct.pack_into("<I", header, 56, expected.payload_crc32 or 0)
    struct.pack_into("<I", header, 60, zlib.crc32(header[:60]) & 0xFFFFFFFF)
    return bytes(header)


@dataclass
class IndexRecord:
    status: int
    reason: int
    arrival_seq: int
    frame_ordinal: int
    offset: int
    length: int
    payload_crc32: int
    field_presence: int
    values: tuple[int, int, int, int, int, int]
    flags: int
    message_type: int


def decode_index_record(data: bytes) -> IndexRecord:
    assert len(data) == INDEX_RECORD_SIZE
    status, reason = struct.unpack_from("<II", data, 0)
    arrival_seq, frame_ordinal, offset, length = struct.unpack_from(
        "<QQQQ", data, 8
    )
    payload_crc32, field_presence = struct.unpack_from("<II", data, 40)
    values = struct.unpack_from("<iiiiii", data, 48)
    flags = struct.unpack_from("<I", data, 72)[0]
    message_type = struct.unpack_from("<H", data, 76)[0]
    return IndexRecord(
        status,
        reason,
        arrival_seq,
        frame_ordinal,
        offset,
        length,
        payload_crc32,
        field_presence,
        values,
        flags,
        message_type,
    )


def decode_frame_header(data: bytes) -> dict[str, Any]:
    assert len(data) == FRAME_HEADER_SIZE
    assert struct.unpack_from("<I", data, 0)[0] == 0x31465857
    assert struct.unpack_from("<I", data, 60)[0] == (
        zlib.crc32(data[:60]) & 0xFFFFFFFF
    )
    return {
        "version": struct.unpack_from("<H", data, 4)[0],
        "header_size": struct.unpack_from("<H", data, 6)[0],
        "arrival_seq": struct.unpack_from("<Q", data, 8)[0],
        "payload_length": struct.unpack_from("<I", data, 16)[0],
        "message_type": struct.unpack_from("<H", data, 20)[0],
        "flags": struct.unpack_from("<I", data, 24)[0],
        "field_presence": struct.unpack_from("<I", data, 28)[0],
        "values": struct.unpack_from("<iiiiii", data, 32),
        "payload_crc32": struct.unpack_from("<I", data, 56)[0],
    }


@dataclass
class RevisionChoice:
    message_id: str
    accepted: ExpectedArrival
    ownership: dict[int, str]
    accepted_revision: str | None
    accepted_class: str
    revision_presence: str
    first_arrival_seq: int


def normalize_revision(raw: str) -> tuple[str, str, int]:
    value = raw.strip().upper()
    if not value:
        return "", "missing", 0
    if value.startswith("REV") and len(value) > 3 and value[3:].isdigit():
        value = value[3:]
    elif value.startswith("R") and len(value) > 1 and value[1:].isdigit():
        value = value[1:]
    if value.isdigit():
        value = str(int(value))
        return value, "ordered", int(value)
    if len(value) <= 6 and value.isalpha() and value.isascii():
        rank = 0
        for ch in value:
            rank = rank * 26 + (ord(ch) - ord("A") + 1)
        return value, "ordered", rank
    return value, "unorderable", 0


def revision_choices(arrivals: list[ExpectedArrival]) -> dict[str, RevisionChoice]:
    archived = [a for a in arrivals if a.decision == DECISION_ARCHIVED]
    groups: dict[str, list[ExpectedArrival]] = {}
    for arrival in archived:
        groups.setdefault(arrival.message_id, []).append(arrival)
    result: dict[str, RevisionChoice] = {}
    class_order = {"ordered": 0, "unorderable": 1, "missing": 2}
    for message_id, group in groups.items():
        details = {}
        for arrival in group:
            normalized, kind, rank = normalize_revision(arrival.revision)
            details[arrival.sequence] = (normalized, kind, rank)

        def sort_key(arrival: ExpectedArrival) -> tuple[Any, ...]:
            normalized, kind, rank = details[arrival.sequence]
            del normalized
            return (
                class_order[kind],
                -rank if kind == "ordered" else 0,
                arrival.sequence,
            )

        ordered = sorted(group, key=sort_key)
        accepted = ordered[0]
        accepted_normalized, accepted_class, accepted_rank = details[
            accepted.sequence
        ]
        ownership: dict[int, str] = {}
        same_payload = lambda other: other.body == accepted.body
        for arrival in group:
            normalized, kind, rank = details[arrival.sequence]
            if arrival.sequence == accepted.sequence:
                ownership[arrival.sequence] = {
                    "ordered": "accepted",
                    "unorderable": "accepted_unorderable_revision",
                    "missing": "accepted_missing_revision",
                }[accepted_class]
                continue
            identical = same_payload(arrival)
            if accepted_class == "ordered":
                if kind == "ordered" and rank == accepted_rank:
                    ownership[arrival.sequence] = (
                        "duplicate_revision_identical"
                        if identical
                        else "duplicate_revision_conflict_first_wins"
                    )
                elif kind == "ordered":
                    ownership[arrival.sequence] = (
                        "superseded_by_higher_revision"
                        if arrival.sequence < accepted.sequence
                        else "stale_lower_revision_ignored"
                    )
                elif kind == "unorderable":
                    ownership[arrival.sequence] = "unorderable_revision_ignored"
                else:
                    ownership[arrival.sequence] = "unversioned_superseded"
            elif accepted_class == "unorderable":
                if kind == "unorderable":
                    if normalized == accepted_normalized:
                        ownership[arrival.sequence] = (
                            "duplicate_unorderable_revision_identical"
                            if identical
                            else "duplicate_unorderable_revision_conflict_first_wins"
                        )
                    else:
                        ownership[arrival.sequence] = (
                            "other_unorderable_revision_ignored"
                        )
                else:
                    ownership[arrival.sequence] = "unversioned_superseded"
            else:
                ownership[arrival.sequence] = (
                    "duplicate_missing_revision_identical"
                    if identical
                    else "duplicate_missing_revision_conflict_first_wins"
                )
        kinds = {details[arrival.sequence][1] for arrival in group}
        presence = (
            "mixed"
            if "missing" in kinds and len(kinds) > 1
            else ("missing" if kinds == {"missing"} else "present")
        )
        result[message_id] = RevisionChoice(
            message_id=message_id,
            accepted=accepted,
            ownership=ownership,
            accepted_revision=(
                None if accepted_class == "missing" else accepted_normalized
            ),
            accepted_class=accepted_class,
            revision_presence=presence,
            first_arrival_seq=min(a.sequence for a in group),
        )
    return result


def verify_hex_archive(
    archive_path: Path,
    arrival_index_path: Path,
    frame_index_path: Path,
    expected: Iterable[ExpectedArrival],
) -> list[str]:
    errors: list[str] = []
    archive = archive_path.read_bytes()
    index_data = arrival_index_path.read_bytes()
    frame_data = frame_index_path.read_bytes() if frame_index_path.exists() else None
    if index_data[:4] != b"WIX1":
        errors.append("arrival index magic mismatch")
    if frame_data is not None and frame_data[:4] != b"FXF1":
        errors.append("frame index magic mismatch")
    arrival_count = struct.unpack_from("<Q", index_data, 8)[0]
    frame_count = (
        struct.unpack_from("<Q", frame_data, 8)[0]
        if frame_data is not None
        else None
    )
    expected_reason_rank = {v: k for k, v in REASON_RANK.items()}
    frame_ordinal = 0
    previous_end = 0
    processed = 0
    for sequence, item in enumerate(expected):
        processed += 1
        record_offset = INDEX_HEADER_SIZE + sequence * INDEX_RECORD_SIZE
        record = decode_index_record(
            index_data[record_offset : record_offset + INDEX_RECORD_SIZE]
        )
        if record.arrival_seq != sequence:
            errors.append(f"seq {sequence}: index sequence mismatch")
        expected_status = {
            DECISION_ARCHIVED: 0,
            DECISION_PENDING: 1,
            DECISION_REJECTED: 2,
        }[item.decision]
        if record.status != expected_status:
            errors.append(
                f"seq {sequence}: status {record.status} != {expected_status}"
            )
        expected_reason = REASON_RANK[item.reason]
        if record.reason != expected_reason:
            errors.append(
                f"seq {sequence}: reason {expected_reason_rank.get(record.reason)} "
                f"!= {item.reason}"
            )
        if item.decision != DECISION_ARCHIVED:
            if record.offset != 0xFFFFFFFFFFFFFFFF:
                errors.append(f"seq {sequence}: non-archived offset not sentinel")
            continue
        assert item.parsed is not None
        if record.offset != item.offset or record.length != item.length:
            errors.append(
                f"seq {sequence}: interval {record.offset}/{record.length} "
                f"!= {item.offset}/{item.length}"
            )
        if record.frame_ordinal != frame_ordinal:
            errors.append(f"seq {sequence}: frame ordinal mismatch")
        if record.offset is not None and record.offset < previous_end:
            errors.append(f"seq {sequence}: frame overlaps previous interval")
        previous_end = record.offset + record.length
        if record.field_presence != item.parsed.presence:
            errors.append(f"seq {sequence}: field presence mismatch")
        expected_values = (
            item.parsed.values.get("time_ddhhmm", 0),
            item.parsed.values.get("wind_direction_deg", 0),
            item.parsed.values.get("wind_speed_x10", 0),
            item.parsed.values.get("wind_gust_x10", 0),
            item.parsed.values.get("visibility_scaled", 0),
            item.parsed.values.get("qnh_scaled", 0),
        )
        if record.values != expected_values:
            errors.append(
                f"seq {sequence}: index fields {record.values} != {expected_values}"
            )
        if record.flags != item.parsed.flags:
            errors.append(f"seq {sequence}: flags mismatch")
        expected_message_type = 1 if item.parsed.message_type == "METAR" else 2
        if record.message_type != expected_message_type:
            errors.append(f"seq {sequence}: message type mismatch")
        if record.payload_crc32 != item.payload_crc32:
            errors.append(f"seq {sequence}: payload CRC mismatch")

        frame_offset = record.offset
        header_bytes = archive[
            frame_offset : frame_offset + FRAME_HEADER_SIZE
        ]
        body_bytes = archive[
            frame_offset + FRAME_HEADER_SIZE : frame_offset + record.length
        ]
        if header_bytes != expected_header(item):
            errors.append(f"seq {sequence}: canonical frame header mismatch")
        if body_bytes != item.body:
            errors.append(f"seq {sequence}: body bytes mismatch")
        frame_header = decode_frame_header(header_bytes)
        if frame_header["values"] != expected_values:
            errors.append(f"seq {sequence}: frame fields differ")
        if frame_header["field_presence"] != item.parsed.presence:
            errors.append(f"seq {sequence}: frame presence differs")
        if frame_header["flags"] != item.parsed.flags:
            errors.append(f"seq {sequence}: frame flags differ")
        if zlib.crc32(body_bytes) & 0xFFFFFFFF != frame_header["payload_crc32"]:
            errors.append(f"seq {sequence}: frame body CRC mismatch")

        if frame_data is not None:
            frame_record_offset = (
                INDEX_HEADER_SIZE + frame_ordinal * INDEX_RECORD_SIZE
            )
            frame_record = decode_index_record(
                frame_data[
                    frame_record_offset : frame_record_offset
                    + INDEX_RECORD_SIZE
                ]
            )
            if (
                frame_record.arrival_seq != sequence
                or frame_record.offset != record.offset
                or frame_record.length != record.length
            ):
                errors.append(f"seq {sequence}: frame index mismatch")
        frame_ordinal += 1
    if arrival_count != processed:
        errors.append(f"arrival index count {arrival_count} != {processed}")
    if frame_count is not None and frame_count != frame_ordinal:
        errors.append(f"frame index count {frame_count} != {frame_ordinal}")
    if previous_end != len(archive):
        errors.append(f"archive size {len(archive)} != last frame end {previous_end}")
    return errors
