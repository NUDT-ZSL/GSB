#!/usr/bin/env python3
"""Independent whole-stream reference and deterministic corpus for subtitle-gate.

The C++ implementation is the streaming/chunked implementation.  This module is
the simple one-pass reference used by tools/run_acceptance.py.  It also defines
the small binary protocol documented in docs/protocol.md.
"""

from __future__ import annotations

import hashlib
import json
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Any

MAGIC = b"GSBSUB01"
VERSION = 1
HEADER_SIZE = 18
EVENT_START = 1
TEXT_FRAGMENT = 2
CANCEL_EVENT = 3
LANG_UNKNOWN = 0
LANG_ZH = 1
LANG_EN = 2
LANGUAGE_CODES = {0: "unknown", 1: "zh", 2: "en"}


def frame(frame_type: int, event_seq: int, language: int, payload: bytes | str = b"",
          flags: int = 0) -> bytes:
    if isinstance(payload, str):
        payload = payload.encode("utf-8")
    if len(payload) > 0xFFFF:
        raise ValueError("frame payload too large")
    header = MAGIC + bytes([VERSION, frame_type])
    header += struct.pack(">I", event_seq)
    header += bytes([language, flags])
    header += struct.pack(">H", len(payload))
    assert len(header) == HEADER_SIZE
    return header + payload


def decode_utf8_strict(data: bytes) -> tuple[str, bool, bool, int]:
    """Return (text, ok, incomplete, error_offset)."""
    try:
        return data.decode("utf-8"), True, False, 0
    except UnicodeDecodeError as error:
        incomplete = (
            error.reason.startswith("incomplete")
            or error.reason == "unexpected end of data"
            or "end of data" in error.reason
        )
        return "", False, incomplete, error.start


def _record(**fields: Any) -> dict[str, Any]:
    return fields


@dataclass
class ReferenceResult:
    fragments: list[dict[str, Any]]
    deliveries: list[dict[str, Any]]
    seals: list[dict[str, Any]]
    requests: list[dict[str, Any]]
    stats: dict[str, int]

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": "subtitle-codec-1.0.0",
            "stats": self.stats,
            "fragments": self.fragments,
            "deliveries": self.deliveries,
            "seals": self.seals,
            "requests": self.requests,
        }


def parse_stream(data: bytes, run_id: str = "reference") -> ReferenceResult:
    fragments: list[dict[str, Any]] = []
    deliveries: list[dict[str, Any]] = []
    seals: list[dict[str, Any]] = []
    requests: list[dict[str, Any]] = []
    started: set[tuple[int, int]] = set()
    canceled: set[int] = set()
    delivered_count: dict[int, int] = {}
    last_end: dict[int, int] = {}
    stats = {
        "input_bytes": len(data),
        "frames_seen": 0,
        "fragments": 0,
        "deliveries": 0,
        "seals": 0,
        "requests": 0,
        "empty_fragments": 0,
        "canceled_fragments": 0,
        "unknown_owner_fragments": 0,
        "decode_failed_fragments": 0,
    }

    pos = 0
    while pos + HEADER_SIZE <= len(data):
        if data[pos:pos + len(MAGIC)] != MAGIC:
            raise ValueError(f"invalid magic at byte {pos}")
        version = data[pos + 8]
        frame_type = data[pos + 9]
        event_seq = struct.unpack_from(">I", data, pos + 10)[0]
        language_id = data[pos + 14]
        payload_size = struct.unpack_from(">H", data, pos + 16)[0]
        frame_size = HEADER_SIZE + payload_size
        if version != VERSION:
            raise ValueError(f"unsupported version {version}")
        if pos + frame_size > len(data):
            requests.append(_record(
                record_type="resend_request", run_id=run_id, event_seq=0,
                language="unknown", language_id=0, reason="truncated_frame",
                trigger_byte_position=pos, byte_start=pos, byte_end=len(data),
                detail="incomplete frame at end of stream",
            ))
            stats["requests"] += 1
            pos = len(data)
            break

        frame_start = pos
        payload_start = pos + HEADER_SIZE
        frame_end = pos + frame_size
        payload = data[payload_start:frame_end]
        stats["frames_seen"] += 1
        pos = frame_end

        if frame_type == EVENT_START:
            started.add((event_seq, language_id))
            continue

        if frame_type == CANCEL_EVENT:
            canceled.add(event_seq)
            count = delivered_count.get(event_seq, 0)
            seals.append(_record(
                record_type="event_seal", run_id=run_id, event_seq=event_seq,
                kind="cancel", frame_start=frame_start, frame_end=frame_end,
                seal_boundary=frame_start, delivered_fragment_count=count,
                last_delivered_byte_end=last_end.get(event_seq, 0),
            ))
            stats["seals"] += 1
            continue

        if frame_type != TEXT_FRAGMENT:
            raise ValueError(f"unknown frame type {frame_type}")

        language = LANGUAGE_CODES.get(language_id, "unknown")
        text, decode_ok, incomplete, error_offset = decode_utf8_strict(payload)
        replacement = "\ufffd" in text
        complete = decode_ok and not replacement
        decision = "screen"
        screenable = False
        raw_hex = ""

        if not complete:
            decision = "incomplete_utf8" if incomplete else "invalid_utf8"
            stats["decode_failed_fragments"] += 1
            trigger = payload_start + error_offset
            requests.append(_record(
                record_type="resend_request", run_id=run_id, event_seq=event_seq,
                language=language, language_id=language_id, reason=decision,
                trigger_byte_position=trigger, byte_start=payload_start,
                byte_end=frame_end, detail="UTF-8 character is incomplete or invalid",
            ))
            stats["requests"] += 1
            raw_hex = payload.hex()
            text = ""
        elif event_seq in canceled:
            decision = "suppressed_canceled"
            stats["canceled_fragments"] += 1
        elif (event_seq, language_id) not in started:
            decision = "unknown_owner"
            stats["unknown_owner_fragments"] += 1
            requests.append(_record(
                record_type="resend_request", run_id=run_id, event_seq=event_seq,
                language=language, language_id=language_id, reason="unknown_owner",
                trigger_byte_position=frame_start, byte_start=payload_start,
                byte_end=frame_end,
                detail="no complete event start for this language channel",
            ))
            stats["requests"] += 1
        elif text == "":
            decision = "empty_text"
            stats["empty_fragments"] += 1
        else:
            decision = "screen"
            screenable = True
            stats["deliveries"] += 1
            ledger_index = stats["deliveries"]
            deliveries.append(_record(
                record_type="delivery", ledger_index=ledger_index, run_id=run_id,
                event_seq=event_seq, language=language, language_id=language_id,
                text=text, byte_start=payload_start, byte_end=frame_end,
                decision_offset=frame_end,
            ))
            delivered_count[event_seq] = delivered_count.get(event_seq, 0) + 1
            last_end[event_seq] = frame_end

        fragment_index = stats["fragments"]
        stats["fragments"] += 1
        record = _record(
            record_type="fragment", run_id=run_id, fragment_index=fragment_index,
            event_seq=event_seq, language=language, language_id=language_id,
            text=text, byte_start=payload_start, byte_end=frame_end,
            frame_start=frame_start, frame_end=frame_end,
            utf8_complete=complete, screenable=screenable, decision=decision,
            error_offset=error_offset,
        )
        if raw_hex:
            record["raw_hex"] = raw_hex
        fragments.append(record)

    return ReferenceResult(fragments, deliveries, seals, requests, stats)


def edge_basic_stream() -> bytes:
    """Compact deterministic scenario covering all cancellation timings."""
    out = bytearray()
    out += frame(EVENT_START, 1, LANG_ZH)
    out += frame(TEXT_FRAGMENT, 1, LANG_ZH, "导播：请把镜头切到主席台·直播")
    out += frame(EVENT_START, 1, LANG_EN)
    out += frame(TEXT_FRAGMENT, 1, LANG_EN, "Remote booth: cafe\u0301 is ready")
    out += frame(TEXT_FRAGMENT, 1, LANG_ZH, "")

    out += frame(EVENT_START, 3, LANG_ZH)
    out += frame(TEXT_FRAGMENT, 3, LANG_ZH, "单字：好")

    # Event 2: cancel arrives before its first text fragment.
    out += frame(EVENT_START, 2, LANG_ZH)
    out += frame(CANCEL_EVENT, 2, LANG_UNKNOWN)
    out += frame(TEXT_FRAGMENT, 2, LANG_ZH, "after-before-first-must-not-deliver")

    # Event 4: cancel arrives after two delivered channel fragments.
    out += frame(EVENT_START, 4, LANG_ZH)
    out += frame(TEXT_FRAGMENT, 4, LANG_ZH, "middle-before-cancel-zh")
    out += frame(EVENT_START, 4, LANG_EN)
    out += frame(TEXT_FRAGMENT, 4, LANG_EN, "middle-before-cancel-en")
    out += frame(CANCEL_EVENT, 4, LANG_UNKNOWN)
    out += frame(TEXT_FRAGMENT, 4, LANG_ZH, "middle-after-cancel")

    # Event 6: cancel arrives after all event fragments.
    out += frame(EVENT_START, 6, LANG_ZH)
    out += frame(TEXT_FRAGMENT, 6, LANG_ZH, "after-last-fragment-zh")
    out += frame(EVENT_START, 6, LANG_EN)
    out += frame(TEXT_FRAGMENT, 6, LANG_EN, "after-last-fragment-en")
    out += frame(CANCEL_EVENT, 6, LANG_UNKNOWN)

    # Next event must remain attached to event 7, not event 6.
    out += frame(EVENT_START, 7, LANG_ZH)
    out += frame(TEXT_FRAGMENT, 7, LANG_ZH, "下一条事件开头归属事件七")
    out += frame(EVENT_START, 7, LANG_EN)
    out += frame(TEXT_FRAGMENT, 7, LANG_EN, "next event belongs to seven")
    return bytes(out)


def edge_unknown_owner_stream() -> bytes:
    return frame(TEXT_FRAGMENT, 99, LANG_EN, "no event start")


def edge_truncated_char_stream() -> bytes:
    # Complete framing, but the UTF-8 payload ends inside a three-byte sequence.
    return frame(TEXT_FRAGMENT, 101, LANG_ZH, b"\xe4\xb8")


def edge_invalid_utf8_stream() -> bytes:
    out = bytearray(frame(EVENT_START, 100, LANG_ZH))
    out += frame(TEXT_FRAGMENT, 100, LANG_ZH, b"\xff\xfe")
    return bytes(out)


def perf_stream(target_bytes: int = 9_437_250, event_count: int = 9_000) -> bytes:
    zh_templates = [
        "导播提示：{i}号机位准备，双语字幕节奏保持稳定，组合附加符 café\u0301 与间隔点·完整。",
        "远端翻译席：事件{i} 的中文通道按到达块汇入，字节起止位置与参考逐字段核对。",
        "现场解说：第{c}轮直播现场信号正常，含全角标点：，。以及双字节间隔符·。",
        "技术核对：事件序号 {i}、语言通道 zh、还原文本和偏移不得随分块节奏变化。",
    ]
    en_templates = [
        "Director cue: camera {i} stands by; bilingual captions remain ordered.",
        "Remote translation booth: event {i} channel en; combining mark cafe\u0301 is complete.",
        "Live broadcast round {c}: punctuation \u00b7, em dash \u2014, and UTF-8 boundaries checked.",
        "Gate audit: event {i}, language en, byte range and restored text match reference.",
    ]
    out = bytearray()
    for event in range(1, event_count + 1):
        cycle = (event % 97) + 1
        out += frame(EVENT_START, event, LANG_ZH)
        out += frame(EVENT_START, event, LANG_EN)
        for index, template in enumerate(zh_templates):
            text = template.format(i=event * 4 + index, c=cycle)
            out += frame(TEXT_FRAGMENT, event, LANG_ZH, text)
        for index, template in enumerate(en_templates):
            text = template.format(i=event * 4 + index, c=cycle)
            out += frame(TEXT_FRAGMENT, event, LANG_EN, text)
        if len(out) >= target_bytes:
            break
    # Add deterministic ASCII audit padding frames if the generated content is short.
    pad_index = 0
    while len(out) < target_bytes:
        remaining = target_bytes - len(out)
        payload_length = min(4096, remaining - HEADER_SIZE)
        if payload_length <= 0:
            break
        payload = (f"PADDING {pad_index:06d} " + "0123456789ABCDEF " * 24).encode("ascii")
        payload = payload[:payload_length]
        out += frame(TEXT_FRAGMENT, 900_000 + pad_index, LANG_UNKNOWN, payload)
        pad_index += 1
    return bytes(out)


def scale_text_stream(repeat: int) -> bytes:
    out = bytearray()
    base_zh = "直播字幕压测：组合附加符 café\u0301、双字节标点·与全角标点，。" * repeat
    base_en = "Caption scale check: combining cafe\u0301, punctuation \u00b7 and byte offsets." * repeat
    for event in range(1, 1025):
        out += frame(EVENT_START, event, LANG_ZH)
        out += frame(TEXT_FRAGMENT, event, LANG_ZH, f"{event:04d} {base_zh}")
        out += frame(EVENT_START, event, LANG_EN)
        out += frame(TEXT_FRAGMENT, event, LANG_EN, f"{event:04d} {base_en}")
    return bytes(out)


def write_json(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=False) + "\n",
                    encoding="utf-8")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def generate_corpus(root: Path) -> dict[str, Path]:
    root.mkdir(parents=True, exist_ok=True)
    cases = {
        "edge_basic": edge_basic_stream(),
        "edge_unknown_owner": edge_unknown_owner_stream(),
        "edge_truncated_char": edge_truncated_char_stream(),
        "edge_invalid_utf8": edge_invalid_utf8_stream(),
        "perf": perf_stream(),
        "scale_text_base": scale_text_stream(1),
        "scale_text_4x": scale_text_stream(4),
    }
    paths: dict[str, Path] = {}
    for name, data in cases.items():
        stream_path = root / f"{name}.stream"
        truth_path = root / f"{name}.truth.json"
        stream_path.write_bytes(data)
        result = parse_stream(data, run_id=f"{name}-whole-reference")
        truth = result.to_dict()
        truth["stream_sha256"] = hashlib.sha256(data).hexdigest()
        truth["stream_bytes"] = len(data)
        write_json(truth_path, truth)
        paths[name] = stream_path
    manifest = {
        "version": "subtitle-gate-corpus-1.0.0",
        "protocol": "GSBSUB01 18-byte header",
        "cases": {name: {"stream": str(paths[name].relative_to(root.parent.parent)),
                         "bytes": len(cases[name]),
                         "sha256": hashlib.sha256(cases[name]).hexdigest()}
                  for name in cases},
    }
    write_json(root / "manifest.json", manifest)
    return paths


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Generate deterministic subtitle-gate corpus")
    parser.add_argument("--out", default="workloads/generated")
    args = parser.parse_args()
    generated = generate_corpus(Path(args.out))
    for name, path in generated.items():
        print(f"{name}: {path} ({path.stat().st_size} bytes)")
