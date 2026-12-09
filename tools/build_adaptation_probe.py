#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import random
import struct
import sys
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS_DIR))

import build_corpus as corpus  # noqa: E402


def probe_case(
    root: Path,
    case_id: str,
    filename: str,
    data: bytes,
    description: str,
    entry_count: int = 0,
    length_min: int | None = None,
    length_max: int | None = None,
) -> dict:
    relative_path = Path("corpus") / "blocks" / "adaptation-probe" / filename
    corpus.write_block(root / relative_path, data)
    return {
        "block_id": case_id,
        "path": str(relative_path).replace("\\", "/"),
        "cycle_id": "C2026W50",
        "cycle_number": 202650,
        "station_id": "WET-PROBE",
        "station_number": 50,
        "period": "2026-W50",
        "scenario": "adaptation-probe",
        "description": description,
        "entry_count_declared": entry_count,
        "entry_length_min": length_min,
        "entry_length_max": length_max,
        "file_size": len(data),
    }


def build(root: Path, seed: int) -> dict:
    rows: list[dict] = []

    minimal_header, _, _ = corpus.build_valid_block(
        seed + 30, 9101, 202650, 50, [1, corpus.MAX_ENTRY_PAYLOAD], header_length=64
    )
    rows.append(probe_case(
        root, "ADP-001", "compatible-header64.blk", minimal_header,
        "new cycle block with minimum 64-byte header and extreme entry span", 2, 1, 65536,
    ))

    equal_header128, _, _ = corpus.build_valid_block(
        seed + 31, 9102, 202650, 50, [64] * 8, header_length=128
    )
    rows.append(probe_case(
        root, "ADP-002", "compatible-header128-equal.blk", equal_header128,
        "new cycle block with 128-byte header and equal records", 8, 64, 64,
    ))

    wide_header512, _, _ = corpus.build_valid_block(
        seed + 32, 9103, 202650, 50,
        [1, 17, 256, 4096, 65536] + [123] * 11,
        header_length=corpus.DEFAULT_HEADER_LENGTH,
    )
    rows.append(probe_case(
        root, "ADP-003", "compatible-header512-wide.blk", wide_header512,
        "new cycle block with 512-byte header and wide length variation", 16, 1, 65536,
    ))

    bad_tail = bytearray(wide_header512)
    tail_offset = len(bad_tail) - corpus.TAIL_SIZE
    stored = struct.unpack_from("<I", bad_tail, tail_offset)[0]
    struct.pack_into("<I", bad_tail, tail_offset, stored ^ 0x5A5A5A5A)
    rows.append(probe_case(
        root, "ADP-004", "tail-checksum-inconsistent.blk", bytes(bad_tail),
        "header and count geometry are usable but tail checksum is inconsistent",
        16, 1, 65536,
    ))

    bad_magic = bytearray(minimal_header)
    bad_magic[0:8] = b"NEWCYCLE"
    rows.append(probe_case(
        root, "ADP-005", "bad-magic.blk", bytes(bad_magic),
        "new cycle probe with unsupported magic", 2, 1, 65536,
    ))

    bad_version = bytearray(equal_header128)
    struct.pack_into("<H", bad_version, 8, 2)
    rows.append(probe_case(
        root, "ADP-006", "unsupported-version.blk", bytes(bad_version),
        "new cycle probe with unsupported format version", 8, 64, 64,
    ))

    bad_alignment = bytearray(wide_header512)
    struct.pack_into("<H", bad_alignment, 10, 100)
    rows.append(probe_case(
        root, "ADP-007", "header-len-alignment-mismatch.blk", bytes(bad_alignment),
        "header_len 100 is not four-byte aligned and disagrees with entry offset",
        16, 1, 65536,
    ))

    offset_mismatch = bytearray(wide_header512)
    struct.pack_into("<I", offset_mismatch, 36, 64)
    rows.append(probe_case(
        root, "ADP-008", "entry-offset-mismatch.blk", bytes(offset_mismatch),
        "header_len is 512 but entry_offset field declares 64", 16, 1, 65536,
    ))

    count_zero = bytearray(equal_header128)
    struct.pack_into("<I", count_zero, 32, 0)
    rows.append(probe_case(
        root, "ADP-009", "count-zero.blk", bytes(count_zero),
        "new cycle probe with zero entry count outside envelope", 0, None, None,
    ))

    count_too_large = bytearray(equal_header128)
    struct.pack_into("<I", count_too_large, 32, 4097)
    rows.append(probe_case(
        root, "ADP-010", "count-too-large.blk", bytes(count_too_large),
        "new cycle probe with 4097 entries outside envelope", 4097, None, None,
    ))

    truncated_new_cycle = wide_header512[: corpus.DEFAULT_HEADER_LENGTH + 13]
    rows.append(probe_case(
        root, "ADP-011", "truncated-new-cycle.blk", truncated_new_cycle,
        "new cycle block cut shortly after the 512-byte header", 16, 1, 65536,
    ))

    header_fragment = corpus.MAGIC + struct.pack(
        "<HH", corpus.FORMAT_VERSION, 64
    )
    rows.append(probe_case(
        root, "ADP-012", "header-fragment.blk", header_fragment,
        "only 12 header bytes are present on first contact with the cycle", 0, None, None,
    ))

    manifest_dir = root / "corpus" / "manifests"
    corpus.write_jsonl(manifest_dir / "adaptation-probe.jsonl", rows)
    shuffled = rows[:]
    random.Random(seed + 33).shuffle(shuffled)
    corpus.write_jsonl(manifest_dir / "adaptation-probe-shuffled.jsonl", shuffled)

    documentation = """# 新周期适配探针\n\n本探针属于首次接触的巡检周期 `C2026W50`，由 `tools/build_adaptation_probe.py` 确定性生成。\n\n- `corpus/manifests/adaptation-probe.jsonl`：固定提交顺序。\n- `corpus/manifests/adaptation-probe-shuffled.jsonl`：同一组块的确定性乱序提交。\n- 每个块的 `adaptation` 对象包含 magic、version、`header_len`、`entry_offset`、`entry_count`、算法、文件长度、CRC 字段和有序 `reasons`。\n- 验收使用 `tilecheck adapt` 与独立 `tools/reference_check.py` 逐字段比较；乱序清单由同一正确性流水线复核。\n"""
    (root / "corpus" / "ADAPTATION_PROBE.md").write_text(documentation, encoding="utf-8")

    metadata_path = root / "corpus" / "corpus-manifest.json"
    if metadata_path.exists():
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        metadata["adaptation_probe"] = {
            "cycle_id": "C2026W50",
            "block_count": len(rows),
            "manifests": [
                "corpus/manifests/adaptation-probe.jsonl",
                "corpus/manifests/adaptation-probe-shuffled.jsonl",
            ],
            "documentation": "corpus/ADAPTATION_PROBE.md",
        }
        metadata_path.write_text(
            json.dumps(metadata, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )

    return {
        "status": "ok",
        "cycle_id": "C2026W50",
        "block_count": len(rows),
        "manifests": [
            "corpus/manifests/adaptation-probe.jsonl",
            "corpus/manifests/adaptation-probe-shuffled.jsonl",
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Build first-contact adaptation probe corpus")
    parser.add_argument("--root", default=".")
    parser.add_argument("--seed", type=int, default=20261210)
    args = parser.parse_args()
    report = build(Path(args.root).resolve(), args.seed)
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
