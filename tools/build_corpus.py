#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import math
import random
import struct
import zlib
from pathlib import Path

MAGIC = b"WTLTBLK1"
FORMAT_VERSION = 1
FIXED_HEADER_SIZE = 64
DEFAULT_HEADER_LENGTH = 512
TAIL_SIZE = 4
MAX_ENTRY_PAYLOAD = 65536
MAX_BLOCK_SIZE = 8 * 1024 * 1024

CYCLES = [
    ("C2026W47", 202647),
    ("C2026W48", 202648),
    ("C2026W49", 202649),
]

SCENARIO_COUNTS = {
    "valid": 256,
    "tail_checksum_mismatch": 48,
    "entry_length_out_of_range": 40,
    "truncated": 40,
}


def header_bytes(
    *,
    cycle_number: int,
    station_number: int,
    sequence: int,
    entry_count: int,
    header_length: int = DEFAULT_HEADER_LENGTH,
    period_key: int | None = None,
    created_unix: int = 1796803200,
) -> bytes:
    fixed = struct.pack(
        "<8sHHIIIQIIIIQQ",
        MAGIC,
        FORMAT_VERSION,
        header_length,
        0,
        cycle_number,
        station_number,
        period_key if period_key is not None else cycle_number,
        entry_count,
        header_length,
        1,
        0,
        sequence,
        created_unix,
    )
    assert len(fixed) == FIXED_HEADER_SIZE
    assert header_length >= FIXED_HEADER_SIZE
    return fixed + b"\0" * (header_length - FIXED_HEADER_SIZE)


def payload_bytes(seed: int, record_key: int, length: int) -> bytes:
    pattern = struct.pack("<QQ", seed & 0xFFFFFFFFFFFFFFFF, record_key) + b"WET-TILE-RECORD"
    repeats = (length + len(pattern) - 1) // len(pattern)
    return (pattern * repeats)[:length]


def make_lengths(rng: random.Random, profile: str, count: int) -> list[int]:
    budget = MAX_BLOCK_SIZE - DEFAULT_HEADER_LENGTH - 4 * count - TAIL_SIZE
    if profile == "equal":
        maximum = max(1, min(MAX_ENTRY_PAYLOAD, budget // max(1, count)))
        length = rng.randint(1, maximum)
        return [length] * count

    if profile == "decade":
        low = rng.randint(1, max(1, min(256, max(1, budget // (count * 12)))))
        high = min(MAX_ENTRY_PAYLOAD, max(low * 10, budget // max(1, count)))
        high = max(low * 10, high)
        lengths = [rng.randint(low, high) for _ in range(count)]
        lengths[0] = low
        lengths[-1] = high
        return fit_budget(lengths, budget)

    if profile == "large_count":
        lengths = [1]
        for _ in range(count - 2):
            upper = min(1024, max(2, budget // max(1, count * 4)))
            if rng.random() < 0.75:
                lengths.append(max(1, int(10 ** rng.uniform(0, 3))))
            else:
                lengths.append(rng.randint(1, upper))
        lengths.append(MAX_ENTRY_PAYLOAD)
        return fit_budget(lengths, budget)

    high = min(MAX_ENTRY_PAYLOAD, max(1024, (budget * 2) // max(1, count * 10)))
    lengths = [1]
    for _ in range(count - 2):
        lengths.append(max(1, int(10 ** rng.uniform(0, min(5.0, math.log10(max(2, high)))))))
    lengths.append(high)
    return fit_budget(lengths, budget)

def fit_budget(lengths: list[int], budget: int) -> list[int]:
    total = sum(lengths)
    if total <= budget:
        return lengths
    scale = budget / total
    fitted = [max(1, int(length * scale)) for length in lengths]
    for index in range(len(fitted)):
        if sum(fitted) <= budget:
            break
        excess = sum(fitted) - budget
        reducible = min(fitted[index] - 1, excess)
        fitted[index] -= reducible
    return fitted


def build_valid_block(
    seed: int,
    sequence: int,
    cycle_number: int,
    station_number: int,
    lengths: list[int],
    header_length: int = DEFAULT_HEADER_LENGTH,
) -> tuple[bytes, list[int], int]:
    count = len(lengths)
    header = header_bytes(
        cycle_number=cycle_number,
        station_number=station_number,
        sequence=sequence,
        entry_count=count,
        header_length=header_length,
    )
    body = bytearray()
    prefix_offsets: list[int] = []
    for record_index, length in enumerate(lengths, start=1):
        assert 1 <= length <= MAX_ENTRY_PAYLOAD
        prefix_offsets.append(len(header) + len(body))
        body.extend(struct.pack("<I", length))
        body.extend(payload_bytes(seed, sequence * 100000 + record_index, length))
    covered = bytes(header) + bytes(body)
    checksum = zlib.crc32(covered) & 0xFFFFFFFF
    block = covered + struct.pack("<I", checksum)
    assert len(block) <= MAX_BLOCK_SIZE
    return block, prefix_offsets, checksum


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


def write_block(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def build_main_corpus(root: Path, seed: int, block_count: int) -> list[dict]:
    rng = random.Random(seed)
    scenario_names = [
        scenario
        for scenario, count in SCENARIO_COUNTS.items()
        for _ in range(count)
    ]
    if block_count != len(scenario_names):
        scenario_names = [
            scenario_names[i % len(scenario_names)] for i in range(block_count)
        ]
    rng.shuffle(scenario_names)

    profiles = ["wide"] * 220 + ["equal"] * 70 + ["decade"] * 54 + ["large_count"] * 40
    rng.shuffle(profiles)
    count_choices = [1, 2, 4, 8, 16, 32, 64, 128, 256, 512]
    count_weights = [8, 10, 12, 14, 16, 18, 16, 12, 8, 4]

    rows: list[dict] = []
    summary_blocks: list[dict] = []
    main_dir = root / "corpus" / "blocks" / "main"

    for index, scenario in enumerate(scenario_names, start=1):
        block_id = f"M{index:04d}"
        cycle_label, cycle_number = CYCLES[(index - 1) % len(CYCLES)]
        station_number = (index - 1) % 8 + 1
        station_label = f"WET-{station_number:02d}"
        profile = profiles[(index - 1) % len(profiles)]
        if profile == "large_count":
            count = rng.choice([1024, 2048, 4096])
        else:
            count = rng.choices(count_choices, weights=count_weights, k=1)[0]
        lengths = make_lengths(rng, profile, count)
        block, prefix_offsets, _ = build_valid_block(
            seed, index, cycle_number, station_number, lengths
        )

        mutation_detail = None
        if scenario == "tail_checksum_mismatch":
            mutated = bytearray(block)
            tail_offset = len(mutated) - TAIL_SIZE
            stored = struct.unpack_from("<I", mutated, tail_offset)[0]
            struct.pack_into("<I", mutated, tail_offset, stored ^ 0xFFFFFFFF)
            block = bytes(mutated)
        elif scenario == "entry_length_out_of_range":
            record_position = rng.randrange(len(prefix_offsets))
            invalid_length = rng.choice([0, 65537, 0x10000 + 1, 0x80000000, 0xFFFFFFFF])
            mutated = bytearray(block)
            struct.pack_into("<I", mutated, prefix_offsets[record_position], invalid_length)
            block = bytes(mutated)
            mutation_detail = {
                "record_index": record_position + 1,
                "prefix_offset": prefix_offsets[record_position],
                "invalid_length": invalid_length,
            }
        elif scenario == "truncated":
            cut = rng.randint(DEFAULT_HEADER_LENGTH, len(block) - 1)
            block = block[:cut]
            mutation_detail = {"cut_offset": cut}

        relative_path = (
            Path("corpus") / "blocks" / "main" / cycle_label / station_label / f"{block_id}.blk"
        )
        write_block(root / relative_path, block)
        row = {
            "block_id": block_id,
            "path": str(relative_path).replace("\\", "/"),
            "cycle_id": cycle_label,
            "cycle_number": cycle_number,
            "station_id": station_label,
            "station_number": station_number,
            "period": f"2026-W{cycle_label[-2:]}",
            "scenario": scenario,
            "profile": profile,
            "entry_count_declared": count,
            "entry_length_min": min(lengths),
            "entry_length_max": max(lengths),
            "file_size": len(block),
            "seed": seed,
        }
        if mutation_detail is not None:
            row["generator_mutation"] = mutation_detail
        rows.append(row)
        summary_blocks.append(dict(row))

    manifests_dir = root / "corpus" / "manifests"
    write_jsonl(manifests_dir / "main-sorted.jsonl", rows)
    shuffled = rows[:]
    rng.shuffle(shuffled)
    write_jsonl(manifests_dir / "main-shuffled.jsonl", shuffled)
    reversed_rows = list(reversed(rows))
    write_jsonl(manifests_dir / "main-reversed.jsonl", reversed_rows)

    split_size = 96
    split_paths: list[str] = []
    for start in range(0, len(rows), split_size):
        part = rows[start : start + split_size]
        name = f"split-96-{start // split_size:03d}.jsonl"
        write_jsonl(manifests_dir / name, part)
        split_paths.append(str(Path("corpus") / "manifests" / name))

    write_jsonl(manifests_dir / "split-half-0.jsonl", rows[: block_count // 2])
    write_jsonl(manifests_dir / "split-half-1.jsonl", rows[block_count // 2 :])

    stats = {
        "block_count": len(rows),
        "scenario_counts": {
            scenario: sum(1 for row in rows if row["scenario"] == scenario)
            for scenario in SCENARIO_COUNTS
        },
        "file_size_range": [min(row["file_size"] for row in rows), max(row["file_size"] for row in rows)],
        "entry_count_range": [
            min(row["entry_count_declared"] for row in rows),
            max(row["entry_count_declared"] for row in rows),
        ],
        "entry_length_range": [
            min(row["entry_length_min"] for row in rows),
            max(row["entry_length_max"] for row in rows),
        ],
        "cycles": sorted({row["cycle_id"] for row in rows}),
        "manifests": [
            "corpus/manifests/main-sorted.jsonl",
            "corpus/manifests/main-shuffled.jsonl",
            "corpus/manifests/main-reversed.jsonl",
            *split_paths,
            "corpus/manifests/split-half-0.jsonl",
            "corpus/manifests/split-half-1.jsonl",
        ],
    }
    return rows, stats


def boundary_case(
    root: Path,
    case_id: str,
    filename: str,
    data: bytes,
    description: str,
    entry_count: int = 0,
    length_min: int | None = None,
    length_max: int | None = None,
) -> dict:
    relative_path = Path("corpus") / "blocks" / "boundary" / filename
    write_block(root / relative_path, data)
    return {
        "block_id": case_id,
        "path": str(relative_path).replace("\\", "/"),
        "cycle_id": "C2026-BND",
        "cycle_number": 202699,
        "station_id": "WET-BND",
        "station_number": 99,
        "period": "2026-BOUNDARY",
        "scenario": "boundary",
        "description": description,
        "entry_count_declared": entry_count,
        "entry_length_min": length_min,
        "entry_length_max": length_max,
        "file_size": len(data),
    }


def build_boundary_corpus(root: Path, seed: int) -> tuple[list[dict], dict]:
    rng = random.Random(seed + 1)
    rows: list[dict] = []
    boundary_dir = Path("corpus") / "blocks" / "boundary"

    rows.append(boundary_case(root, "BND-001", "empty.blk", b"", "zero-byte empty block", 0))
    rows.append(boundary_case(root, "BND-002", "one-byte.blk", b"X", "one-byte header fragment", 0))

    header_only = header_bytes(
        cycle_number=202699, station_number=99, sequence=101, entry_count=1,
        header_length=DEFAULT_HEADER_LENGTH,
    )
    rows.append(boundary_case(
        root, "BND-003", "header-only-512.blk", header_only,
        "complete 512-byte header with no entry or tail", 1,
    ))

    single, _, _ = build_valid_block(seed + 2, 102, 202699, 99, [1])
    rows.append(boundary_case(
        root, "BND-004", "single-record-1byte.blk", single,
        "one record with one payload byte", 1, 1, 1,
    ))

    max_single, _, _ = build_valid_block(
        seed + 3, 103, 202699, 99, [MAX_ENTRY_PAYLOAD], header_length=64
    )
    rows.append(boundary_case(
        root, "BND-005", "single-record-64k.blk", max_single,
        "one record with maximum 64 KiB payload", 1, MAX_ENTRY_PAYLOAD, MAX_ENTRY_PAYLOAD,
    ))

    equal_lengths = [128] * 64
    equal_block, _, _ = build_valid_block(
        seed + 4, 104, 202699, 99, equal_lengths, header_length=128
    )
    rows.append(boundary_case(
        root, "BND-006", "all-equal-lengths.blk", equal_block,
        "64 records with identical 128-byte lengths", 64, 128, 128,
    ))

    decade_lengths = [16 if index % 2 == 0 else 160 for index in range(32)]
    decade_block, _, _ = build_valid_block(
        seed + 5, 105, 202699, 99, decade_lengths
    )
    rows.append(boundary_case(
        root, "BND-007", "length-span-decade.blk", decade_block,
        "record lengths span exactly one order of magnitude", 32, 16, 160,
    ))

    huge_span_lengths = [1, 65536] + [rng.randint(2, 4096) for _ in range(14)]
    huge_span_block, _, _ = build_valid_block(
        seed + 6, 106, 202699, 99, huge_span_lengths
    )
    rows.append(boundary_case(
        root, "BND-008", "length-span-huge.blk", huge_span_block,
        "record lengths span more than four orders of magnitude", 16, 1, 65536,
    ))

    two_records, prefixes, _ = build_valid_block(
        seed + 7, 107, 202699, 99, [10, 20]
    )
    rows.append(boundary_case(
        root, "BND-009", "truncated-length-prefix.blk",
        two_records[: DEFAULT_HEADER_LENGTH + 2],
        "cut inside the first four-byte length prefix", 2, 10, 20,
    ))

    payload_records, _, _ = build_valid_block(
        seed + 8, 108, 202699, 99, [1000, 1000]
    )
    rows.append(boundary_case(
        root, "BND-010", "truncated-payload.blk",
        payload_records[: DEFAULT_HEADER_LENGTH + 4 + 500],
        "cut inside the first record payload", 2, 1000, 1000,
    ))

    tail_record, _, _ = build_valid_block(
        seed + 9, 109, 202699, 99, [100]
    )
    rows.append(boundary_case(
        root, "BND-011", "truncated-tail-partial.blk",
        tail_record[: len(tail_record) - 2],
        "only two of four tail checksum bytes remain", 1, 100, 100,
    ))

    bad_tail = bytearray(tail_record)
    tail_offset = len(bad_tail) - 4
    stored = struct.unpack_from("<I", bad_tail, tail_offset)[0]
    struct.pack_into("<I", bad_tail, tail_offset, stored ^ 0xFFFFFFFF)
    rows.append(boundary_case(
        root, "BND-012", "bad-tail-checksum.blk", bytes(bad_tail),
        "tail CRC value is inverted while covered bytes are intact", 1, 100, 100,
    ))

    zero_length_block = bytearray(two_records)
    struct.pack_into("<I", zero_length_block, prefixes[0], 0)
    rows.append(boundary_case(
        root, "BND-013", "invalid-length-zero.blk", bytes(zero_length_block),
        "first record length is zero", 2, 10, 20,
    ))

    large_length_block = bytearray(two_records)
    struct.pack_into("<I", large_length_block, prefixes[1], 65537)
    rows.append(boundary_case(
        root, "BND-014", "invalid-length-over-max.blk", bytes(large_length_block),
        "second record length is 65537, one byte above maximum", 2, 10, 20,
    ))

    bad_magic = bytearray(single)
    bad_magic[0:8] = b"BADMAGIC"
    rows.append(boundary_case(
        root, "BND-015", "bad-magic.blk", bytes(bad_magic),
        "unsupported magic causes adaptation rejection", 1, 1, 1,
    ))

    bad_version = bytearray(single)
    struct.pack_into("<H", bad_version, 8, 99)
    rows.append(boundary_case(
        root, "BND-016", "bad-version.blk", bytes(bad_version),
        "unsupported format version causes adaptation rejection", 1, 1, 1,
    ))

    header_mismatch = bytearray(single)
    struct.pack_into("<H", header_mismatch, 10, 128)
    rows.append(boundary_case(
        root, "BND-017", "header-offset-mismatch.blk", bytes(header_mismatch),
        "declared header length disagrees with entry offset field", 1, 1, 1,
    ))

    count_zero = bytearray(single)
    struct.pack_into("<I", count_zero, 32, 0)
    rows.append(boundary_case(
        root, "BND-018", "count-zero.blk", bytes(count_zero),
        "entry count is outside the required 1..4096 envelope", 0, None, None,
    ))

    count_too_large = bytearray(single)
    struct.pack_into("<I", count_too_large, 32, 4097)
    rows.append(boundary_case(
        root, "BND-019", "count-too-large.blk", bytes(count_too_large),
        "entry count is above the required 4096 envelope", 4097, None, None,
    ))

    extra_bytes = single + b"EXTRA"
    rows.append(boundary_case(
        root, "BND-020", "unexpected-extra-bytes.blk", extra_bytes,
        "five bytes are appended after the apparent tail", 1, 1, 1,
    ))

    rows.append(boundary_case(
        root, "BND-021", "tail-fragment-only.blk", b"\x01\x02\x03\x04",
        "four-byte fragment without a block header", 0, None, None,
    ))

    write_jsonl(root / "corpus" / "manifests" / "boundary.jsonl", rows)
    stats = {
        "block_count": len(rows),
        "file_size_range": [min(row["file_size"] for row in rows), max(row["file_size"] for row in rows)],
        "manifest": "corpus/manifests/boundary.jsonl",
    }
    return rows, stats


def build_memory_corpus(root: Path, seed: int) -> tuple[dict, dict]:
    large_lengths = [MAX_ENTRY_PAYLOAD] * 127 + [64508]
    large_block, _, _ = build_valid_block(seed + 20, 9001, 202649, 8, large_lengths)
    assert len(large_block) == MAX_BLOCK_SIZE, len(large_block)
    large_path = Path("corpus") / "blocks" / "memory" / "large-8m.blk"
    write_block(root / large_path, large_block)

    rng = random.Random(seed + 21)
    small_rows: list[dict] = []
    for index in range(511):
        length = rng.randint(1, 64)
        block, _, _ = build_valid_block(
            seed + 100 + index, 10000 + index, 202649, (index % 8) + 1, [length]
        )
        relative = Path("corpus") / "blocks" / "memory" / f"small-{index:03d}.blk"
        write_block(root / relative, block)
        small_rows.append({
            "block_id": f"MEM-SMALL-{index:003d}",
            "path": str(relative).replace("\\", "/"),
            "cycle_id": "C2026W49",
            "cycle_number": 202649,
            "station_id": f"WET-{(index % 8) + 1:02d}",
            "station_number": (index % 8) + 1,
            "period": "2026-W49",
            "scenario": "memory-scale-small",
            "entry_count_declared": 1,
            "entry_length_min": length,
            "entry_length_max": length,
            "file_size": len(block),
            "seed": seed,
        })

    large_row = {
        "block_id": "MEM-LARGE-8M",
        "path": str(large_path).replace("\\", "/"),
        "cycle_id": "C2026W49",
        "cycle_number": 202649,
        "station_id": "WET-08",
        "station_number": 8,
        "period": "2026-W49",
        "scenario": "memory-scale-large",
        "entry_count_declared": len(large_lengths),
        "entry_length_min": min(large_lengths),
        "entry_length_max": max(large_lengths),
        "file_size": len(large_block),
        "seed": seed,
    }

    manifest_dir = root / "corpus" / "manifests"
    rows_128 = [dict(large_row, block_id="MEM128-LARGE")] + [
        dict(row, block_id=f"MEM128-{row['block_id']}") for row in small_rows[:127]
    ]
    rows_512 = [dict(large_row, block_id="MEM512-LARGE")] + [
        dict(row, block_id=f"MEM512-{row['block_id']}") for row in small_rows
    ]
    write_jsonl(manifest_dir / "memory-128.jsonl", rows_128)
    write_jsonl(manifest_dir / "memory-512.jsonl", rows_512)

    stats = {
        "memory_128": {"manifest": "corpus/manifests/memory-128.jsonl", "block_count": 128},
        "memory_512": {"manifest": "corpus/manifests/memory-512.jsonl", "block_count": 512},
        "largest_block_bytes": len(large_block),
    }
    return rows_128 + rows_512, stats


def write_corpus_documentation(root: Path, seed: int, main_stats: dict, boundary_stats: dict, memory_stats: dict) -> None:
    all_manifest_blocks = []
    for manifest in [
        "corpus/manifests/main-sorted.jsonl",
        "corpus/manifests/boundary.jsonl",
        "corpus/manifests/memory-128.jsonl",
        "corpus/manifests/memory-512.jsonl",
    ]:
        path = root / manifest
        if path.exists():
            for line in path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    all_manifest_blocks.append(json.loads(line))

    metadata = {
        "format": "wetland-tile-block-v1",
        "generator": "tools/build_corpus.py",
        "independent_reference": "tools/reference_check.py",
        "seed": seed,
        "endianness": "little-endian",
        "checksum": "CRC32-IEEE over header and entry bytes excluding final four tail bytes",
        "main": main_stats,
        "boundary": boundary_stats,
        "memory_scale": memory_stats,
        "blocks": all_manifest_blocks,
    }
    (root / "corpus" / "corpus-manifest.json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    doc = f"""# 湿地瓦片记录语料说明\n\n本目录由 `tools/build_corpus.py` 确定性生成，种子为 `{seed}`。所有块均使用仓库内定义的 `wetland-tile-block-v1` 小端格式；`tools/reference_check.py` 不调用校验内核，独立解析同一批文件并生成参考结论。\n\n## 格式口径\n\n- 块头固定字段 64 字节，`header_len` 给出包含可选填充的完整块头长度，条目区从 `header_len` 开始。\n- 每个变长条目为 `u32le length` + `length` 字节负载，合法 `length` 范围为 1..65536。\n- 块尾为 `u32le CRC32-IEEE`，校验范围是块尾前的全部块头与条目字节。\n- 零基 `error_offset` 表示首个被拒绝或缺失的结构位置；截断时等于观测到的文件长度。\n- `error_record_index` 从 1 开始；块头或块尾级问题使用 0，完好块为 `null`。\n\n## 主验收批次\n\n- 清单：`corpus/manifests/main-sorted.jsonl`，块数：{main_stats['block_count']}。\n- 巡检周期：{', '.join(main_stats['cycles'])}。\n- 块规模范围：{main_stats['file_size_range'][0]}..{main_stats['file_size_range'][1]} 字节。\n- 单块条目数范围：{main_stats['entry_count_range'][0]}..{main_stats['entry_count_range'][1]}。\n- 单条长度范围：{main_stats['entry_length_range'][0]}..{main_stats['entry_length_range'][1]} 字节；宽幅语料覆盖 1 到 65536，极差超过两个数量级。\n- 场景计数：{json.dumps(main_stats['scenario_counts'], ensure_ascii=False, sort_keys=True)}。\n- 顺序与切分：`main-shuffled.jsonl`、`main-reversed.jsonl`、`split-96-*.jsonl`、`split-half-0.jsonl`、`split-half-1.jsonl` 均指向同一组块文件。\n\n## 边界与内存扩展\n\n- 边界清单：`corpus/manifests/boundary.jsonl`，{boundary_stats['block_count']} 个用例，覆盖空文件、单记录、等长记录、十倍/超大变长、各类截断、坏校验、长度越界和不适配块头。\n- 内存 128 块清单：`corpus/manifests/memory-128.jsonl`。\n- 内存 512 块清单：`corpus/manifests/memory-512.jsonl`。\n- 两份内存清单共享一个恰好 {memory_stats['largest_block_bytes']} 字节（8 MiB）的最大块，并分别包含 127/511 个小块。\n\n## 复现\n\n```bash\npython3 tools/build_corpus.py --root . --seed {seed}\npython3 tools/reference_check.py --manifest corpus/manifests/main-sorted.jsonl --output corpus/reference/main-sorted.jsonl\n./scripts/run_acceptance.sh\n```\n"""
    (root / "corpus" / "CORPUS.md").write_text(doc, encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Build deterministic wetland tile block corpus")
    parser.add_argument("--root", default=".")
    parser.add_argument("--seed", type=int, default=20261210)
    parser.add_argument("--main-blocks", type=int, default=384)
    args = parser.parse_args()
    root = Path(args.root).resolve()
    root.mkdir(parents=True, exist_ok=True)

    _, main_stats = build_main_corpus(root, args.seed, args.main_blocks)
    _, boundary_stats = build_boundary_corpus(root, args.seed)
    _, memory_stats = build_memory_corpus(root, args.seed)
    write_corpus_documentation(root, args.seed, main_stats, boundary_stats, memory_stats)
    print(json.dumps({
        "status": "ok",
        "root": str(root),
        "main_blocks": main_stats["block_count"],
        "boundary_blocks": boundary_stats["block_count"],
        "memory_128": memory_stats["memory_128"]["block_count"],
        "memory_512": memory_stats["memory_512"]["block_count"],
    }, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
