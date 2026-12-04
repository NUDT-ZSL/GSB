"""业务要求 2：差值编码、变长压缩、逐块回归与 NumPy 字节/偏移核算。"""

from __future__ import annotations

import pytest

from archive_index.accounting import (
    aggregate_bytes,
    expected_offsets,
    reconcile_offsets,
    byte_totals,
)
from archive_index.codec import (
    build_block_payload,
    decode_block_frame,
    delta_encode_block,
    uvarint_decode,
    uvarint_encode,
)
from archive_index.errors import BlockDecodeError


ROUNDTRIP_CASES = [
    [1],
    [1, 2, 3, 4],
    [100001, 100005, 100009],
    list(range(1, 101)),
    [7, 100, 1000, 10000, 100000, 1000000],
    [10**8, 10**8 + 3, 10**8 + 100, 2_000_000_000],
    [2**31 - 1, 2**31],
]


@pytest.mark.parametrize("docs", ROUNDTRIP_CASES)
def test_block_delta_varint_roundtrip(docs):
    deltas = delta_encode_block(docs)
    assert deltas[0] == docs[0]
    assert all(delta > 0 for delta in deltas[1:])

    payload = build_block_payload(docs)
    assert payload.comp_bytes == len(payload.frame)
    assert payload.raw_bytes == 4 * len(deltas)

    decoded = decode_block_frame(
        payload.frame,
        expected_count=len(deltas),
        expected_raw_crc=payload.raw_crc32,
        expected_frame_crc=payload.frame_crc32,
    )
    assert list(decoded.docs) == docs
    assert decoded.raw == payload.raw


@pytest.mark.parametrize("value", [0, 1, 127, 128, 16383, 16384, 2**32 - 1, 2**64 - 1])
def test_uvarint_boundaries(value):
    encoded = uvarint_encode(value)
    decoded, position = uvarint_decode(encoded, 0)
    assert decoded == value
    assert position == len(encoded)


def test_corrupted_frame_fails_crc():
    payload = build_block_payload(list(range(1, 33)))
    corrupted = bytearray(payload.frame)
    corrupted[0] ^= 0xFF
    with pytest.raises(BlockDecodeError):
        decode_block_frame(
            bytes(corrupted),
            expected_frame_crc=payload.frame_crc32,
        )


def test_truncated_frame_raises():
    payload = build_block_payload(list(range(1, 17)))
    with pytest.raises(BlockDecodeError):
        decode_block_frame(
            payload.frame[: max(1, len(payload.frame) - 2)],
            expected_count=len(payload.deltas),
        )
    # 末字节带延续位但帧已结束 -> ULEB128 截断。
    with pytest.raises(BlockDecodeError):
        decode_block_frame(b"\x80\x80")


def test_numpy_offset_reconcile_detects_drift():
    comp_lengths = [10, 7, 20, 3]
    offsets = expected_offsets(comp_lengths).tolist()
    blocks = [
        {"block_index": index, "offset": offset, "comp_bytes": length}
        for index, (offset, length) in enumerate(zip(offsets, comp_lengths))
    ]
    report = reconcile_offsets(blocks)
    assert report["ok"] is True
    assert report["comp_total"] == 40

    blocks[2]["offset"] += 5
    bad = reconcile_offsets(blocks)
    assert bad["ok"] is False
    assert any(item["kind"] == "offset" and item["block_index"] == 2 for item in bad["mismatches"])


def test_byte_totals_and_aggregate():
    blocks = [
        {"block_index": 0, "offset": 0, "comp_bytes": 10, "raw_bytes": 32},
        {"block_index": 1, "offset": 10, "comp_bytes": 20, "raw_bytes": 64},
    ]
    totals = byte_totals(blocks)
    assert totals["comp_bytes"] == 30
    assert totals["raw_bytes"] == 96
    aggregated = aggregate_bytes(blocks)
    assert aggregated["compressed_bytes_read"] == 30
    assert aggregated["decompressed_raw_bytes"] == 96
    assert aggregated["blocks"] == 2


def test_empty_blocks_accounting():
    assert reconcile_offsets([])["ok"] is True
    assert byte_totals([]) == {"comp_bytes": 0, "raw_bytes": 0, "block_count": 0}
    assert aggregate_bytes([]) == {"compressed_bytes_read": 0, "decompressed_raw_bytes": 0, "blocks": 0}
