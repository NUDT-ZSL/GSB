#!/usr/bin/env python3
"""Generate deterministic framed print-notification corpora and truth sidecars."""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import struct
import zlib
from pathlib import Path

MAGIC = b"INK1"
HEADER_SIZE = 16
DEFAULT_BUDGETS = {
    "max_depth": 12,
    "max_members_per_object": 24,
    "max_expanded_bytes": 4096,
    "max_frame_bytes": 256 * 1024,
}

PRINT_NAMES = ["印张甲", "胶印乙", "覆膜丙", "烫金丁", "模切戊", "压纹己"]
ORDER_PREFIXES = ["晨", "午", "夜", "加急", "补印"]


def frame(payload: bytes) -> bytes:
    crc = zlib.crc32(payload) & 0xFFFFFFFF
    total = HEADER_SIZE + len(payload)
    return struct.pack("<4sIII", MAGIC, total, len(payload), crc) + payload


def canonical_payload(
    message_id: str,
    sequence: int,
    params: dict,
    declared_depth: int,
    *,
    ref: str | None = None,
    marker: str = "end",
) -> bytes:
    order = f"ORD-{sequence % 257:04d}-{ORDER_PREFIXES[sequence % len(ORDER_PREFIXES)]}"
    document = {
        "msg": message_id,
        "print": f"{PRINT_NAMES[sequence % len(PRINT_NAMES)]}-{sequence:06d}",
        "order": order,
        "declaredDepth": declared_depth,
        "params": params,
        "ref": ref,
        "marker": marker,
    }
    text = json.dumps(document, ensure_ascii=False, separators=(",", ":"))
    text = text.replace("@@UESC@@", "\\u5370\\u5f20")
    payload = text.encode("utf-8")
    if MAGIC in payload:
        raise RuntimeError("generated payload accidentally contains frame magic")
    return payload


def normal_params(rng: random.Random, sequence: int) -> dict:
    batch = f"批次-{sequence // 17:05d}-{PRINT_NAMES[sequence % len(PRINT_NAMES)]}"
    return {
        "批次": batch,
        "色组": {
            "青": f"{rng.randint(1, 100):03d}%",
            "品": f"{rng.randint(1, 100):03d}%",
            "黄": f"{rng.randint(1, 100):03d}%",
            "黑": f"{rng.randint(1, 100):03d}%",
        },
        "套准": {
            "横向": f"{rng.uniform(-0.2, 0.2):.5f}mm",
            "纵向": f"{rng.uniform(-0.2, 0.2):.5f}mm",
        },
        "纸张": ["铜版纸", "哑粉纸", "白卡纸"],
        "备注": f"印张名-{batch}\n复核\t{sequence:06d}",
        "unicode": "@@UESC@@-换行\n与引号\"",
        "安全检查": "含反斜杠\\与制表\t结束",
        "层序": {
            "第二层": {
                "第三层": {
                    "值": rng.randint(0, 1_000_000),
                    "名称": f"中文叶-{sequence:06d}",
                }
            }
        },
        "转义码": f"色差\u0001={rng.randint(0, 99):02d}",
    }


def single_params(sequence: int) -> dict:
    return {"唯一成员": f"单成员-印张-{sequence:06d}"}


def depth_budget_params(sequence: int) -> tuple[dict, int]:
    depth = DEFAULT_BUDGETS["max_depth"] + 2
    node: dict = {"叶值": f"超深-{sequence:06d}"}
    for level in range(depth - 1, 0, -1):
        node = {f"层{level:02d}": node}
    return node, depth


def member_budget_params(sequence: int) -> dict:
    count = DEFAULT_BUDGETS["max_members_per_object"] + 6
    return {
        f"成员{index:02d}": f"值-{sequence:06d}-{index:02d}"
        for index in range(count)
    }


def volume_budget_params(sequence: int) -> dict:
    filler = "体积展开-" + ("印张超限" * 90)
    return {
        f"长字段{index:02d}": f"{filler}-{sequence:06d}-{index:02d}"
        for index in range(12)
    }


def classify_kinds(count: int) -> list[str]:
    kinds = ["normal"] * count

    def claim(position: int, kind: str, width: int = 1) -> bool:
        if position < 0 or position + width > count:
            return False
        if any(kinds[position + offset] != "normal" for offset in range(width)):
            return False
        for offset in range(width):
            kinds[position + offset] = kind
        return True

    if count > 0:
        kinds[-1] = "tail_truncated"

    for index in range(count):
        if kinds[index] == "normal" and index % 1231 == 77:
            claim(index, "duplicate_pair", 2)
    for index in range(count):
        if kinds[index] == "normal" and index % 347 == 100:
            claim(index, "cycle_pair", 2)
    for index in range(count):
        if kinds[index] != "normal":
            continue
        if index % 1013 == 11:
            kinds[index] = "depth_budget"
        elif index % 1019 == 13:
            kinds[index] = "member_budget"
        elif index % 1021 == 17:
            kinds[index] = "volume_budget"
        elif index % 1031 == 19:
            kinds[index] = "depth_mismatch"
        elif index % 1511 == 23:
            kinds[index] = "malformed_json"
        elif index % 1621 == 29:
            kinds[index] = "bad_crc"
        elif index % 1777 == 31:
            kinds[index] = "mid_truncated"
        elif index % 2027 == 37:
            kinds[index] = "cancel"
        elif index % 509 == 3:
            kinds[index] = "empty_params"
        elif index % 521 == 5:
            kinds[index] = "single_member"
    return kinds


def build_stream(count: int, seed: int) -> tuple[bytes, list[dict], dict]:
    rng = random.Random(seed)
    kinds = classify_kinds(count)
    stream = bytearray()
    truth: list[dict] = []
    sequence = 0

    while sequence < count:
        kind = kinds[sequence]
        message_id = f"M{sequence + 1:08d}"
        declared = 4
        params = normal_params(rng, sequence)
        ref: str | None = None
        marker = "end"
        expected = "direct_ingest"
        expected_kind = kind
        emit_override: bytes | None = None
        width = 1

        if kind == "duplicate_pair":
            emitted = frame(canonical_payload(message_id, sequence, params, declared))
            start = len(stream)
            stream.extend(emitted)
            truth.append(
                {
                    "sequence": sequence + 1,
                    "kind": kind,
                    "message_id": message_id,
                    "byte_start": start,
                    "byte_end": len(stream),
                    "expected_verdict": "return_for_resend",
                    "expected_reason": "duplicate_message_id",
                }
            )
            sequence += 1
            second_params = normal_params(rng, sequence)
            emitted = frame(
                canonical_payload(message_id, sequence, second_params, declared)
            )
            start = len(stream)
            stream.extend(emitted)
            truth.append(
                {
                    "sequence": sequence + 1,
                    "kind": kind,
                    "message_id": message_id,
                    "byte_start": start,
                    "byte_end": len(stream),
                    "expected_verdict": "return_for_resend",
                    "expected_reason": "duplicate_message_id",
                }
            )
            sequence += 1
            continue

        if kind == "cycle_pair":
            first = message_id
            second = f"M{sequence + 2:08d}"
            emitted = frame(
                canonical_payload(first, sequence, params, declared, ref=second)
            )
            start = len(stream)
            stream.extend(emitted)
            truth.append(
                {
                    "sequence": sequence + 1,
                    "kind": kind,
                    "message_id": first,
                    "byte_start": start,
                    "byte_end": len(stream),
                    "expected_verdict": "return_for_resend",
                    "expected_reason": "cycle_reference",
                    "cycle_path": [first, second, first],
                }
            )
            sequence += 1
            emitted = frame(
                canonical_payload(
                    second, sequence, normal_params(rng, sequence), declared, ref=first
                )
            )
            start = len(stream)
            stream.extend(emitted)
            truth.append(
                {
                    "sequence": sequence + 1,
                    "kind": kind,
                    "message_id": second,
                    "byte_start": start,
                    "byte_end": len(stream),
                    "expected_verdict": "return_for_resend",
                    "expected_reason": "cycle_reference",
                    "cycle_path": [second, first, second],
                }
            )
            sequence += 1
            continue

        if kind == "depth_budget":
            params, actual = depth_budget_params(sequence)
            declared = actual
            expected = "return_for_resend"
        elif kind == "member_budget":
            params = member_budget_params(sequence)
            declared = 1
            expected = "return_for_resend"
        elif kind == "volume_budget":
            params = volume_budget_params(sequence)
            declared = 1
            expected = "return_for_resend"
        elif kind == "depth_mismatch":
            declared = 6
            expected = "return_for_resend"
        elif kind == "cancel":
            marker = "cancel"
            expected = "return_for_resend"
        elif kind == "empty_params":
            params = {}
            declared = 1
        elif kind == "single_member":
            params = single_params(sequence)
            declared = 1

        payload = canonical_payload(
            message_id, sequence, params, declared, ref=ref, marker=marker
        )
        emitted = frame(payload)

        if kind == "malformed_json":
            payload = payload[:-1]
            emitted = frame(payload)
            expected = "return_for_resend"
            expected_kind = "malformed_json"
        elif kind == "bad_crc":
            mutable = bytearray(emitted)
            mutable[-1] ^= 0x5A
            emitted = bytes(mutable)
            expected = "return_for_resend"
        elif kind == "mid_truncated":
            emitted = emitted[: max(HEADER_SIZE + 20, len(emitted) * 3 // 5)]
            expected = "return_for_resend"
        elif kind == "tail_truncated":
            emitted = emitted[: max(HEADER_SIZE + 20, len(emitted) * 7 // 10)]
            expected = "return_for_resend"

        start = len(stream)
        stream.extend(emitted)
        record = {
            "sequence": sequence + 1,
            "kind": expected_kind,
            "message_id": message_id,
            "byte_start": start,
            "byte_end": len(stream),
            "expected_verdict": expected,
        }
        if kind in {"depth_budget", "member_budget", "volume_budget"}:
            record["expected_reason"] = kind
        elif kind == "depth_mismatch":
            record["expected_reason"] = "declared_depth_mismatch"
        elif kind in {"malformed_json", "bad_crc"}:
            record["expected_reason"] = "malformed"
        elif kind in {"mid_truncated", "tail_truncated"}:
            record["expected_reason"] = "truncated"
        elif kind == "cancel":
            record["expected_reason"] = "cancelled"
        elif kind == "empty_params":
            record["expected_shape"] = "empty_params"
        elif kind == "single_member":
            record["expected_shape"] = "single_member"
        truth.append(record)
        sequence += width

    counts: dict[str, int] = {}
    for record in truth:
        counts[record["kind"]] = counts.get(record["kind"], 0) + 1
    metadata = {
        "schema": "inkernel-corpus/v1",
        "seed": seed,
        "notification_target": count,
        "bytes": len(stream),
        "sha256": hashlib.sha256(stream).hexdigest(),
        "counts": dict(sorted(counts.items())),
        "budgets": DEFAULT_BUDGETS,
    }
    return bytes(stream), truth, metadata


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out-dir", type=Path, default=Path("data/generated"))
    parser.add_argument("--base", type=int, default=20_000)
    parser.add_argument("--triple", type=int, default=60_000)
    parser.add_argument("--seed", type=int, default=20261211)
    parser.add_argument("--skip-triple", action="store_true")
    args = parser.parse_args()
    args.out_dir.mkdir(parents=True, exist_ok=True)

    generated = []
    for name, count in (("baseline", args.base), ("triple", args.triple)):
        if name == "triple" and args.skip_triple:
            continue
        stream, truth, metadata = build_stream(count, args.seed + count)
        stream_path = args.out_dir / f"{name}.ink"
        truth_path = args.out_dir / f"{name}.truth.jsonl"
        manifest_path = args.out_dir / f"{name}.manifest.json"
        stream_path.write_bytes(stream)
        with truth_path.open("w", encoding="utf-8") as handle:
            for record in truth:
                handle.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")))
                handle.write("\n")
        manifest_path.write_text(
            json.dumps(metadata, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        generated.append(
            {
                "name": name,
                "stream": str(stream_path),
                "truth": str(truth_path),
                "manifest": str(manifest_path),
                **metadata,
            }
        )
        print(
            f"{name}: notifications={count} bytes={len(stream)} "
            f"truth={len(truth)} counts={metadata['counts']}"
        )

    (args.out_dir / "manifest.json").write_text(
        json.dumps(
            {"schema": "inkernel-generated-set/v1", "files": generated},
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
