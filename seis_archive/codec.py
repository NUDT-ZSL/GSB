"""块编码：差分编码(delta) 与 位宽打包(bitpack)，逐块选体积更小者。

两种编码均为无损、自描述：
- bitpack: 对原始 int32 采样做偏移(bias)后按最小位宽定长打包，位序 MSB-first，
  与 numpy.packbits/unpackbits 对齐。
- delta:   首采样原样保存(base)，其余存相邻差分，差分再做偏移位宽打包。

块文件容器（.blk）：
    magic b"GSB1" | uint32 LE header_len | header JSON(UTF-8) | 编码载荷
归档清单 archive_manifest.json 同时保存内容摘要(content_sha256，原始采样字节)
与载荷摘要(payload_sha256，编码载荷字节)。
"""
from __future__ import annotations

import hashlib
import json
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .model import BLOCK_MAGIC, SAMPLE_DTYPE


class BlockFormatError(RuntimeError):
    """块容器或编码载荷无法解析。"""


def raw_sample_bytes(samples: np.ndarray) -> bytes:
    """统一以小端 int32 输出原始采样字节（校验摘要的输入）。"""
    return np.asarray(samples, dtype=SAMPLE_DTYPE).tobytes()


def content_digest(samples: np.ndarray) -> str:
    return hashlib.sha256(raw_sample_bytes(samples)).hexdigest()


def bytes_digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def minimal_width(span: int) -> int:
    """无符号偏移值跨度 span=max-min 所需的最小位宽（常量块至少 1 位）。"""
    return max(1, int(span).bit_length())


def pack_unsigned(values: np.ndarray, width: int) -> bytes:
    """把非负整数数组按每值 width 位、MSB-first 打包为字节流。"""
    values = np.asarray(values, dtype=np.uint64)
    if values.size and int(values.max()) >= (1 << width):
        raise ValueError(f"值超出 {width} 位表示范围")
    shifts = np.arange(width - 1, -1, -1, dtype=np.uint64)
    bits = ((values[:, None] >> shifts[None, :]) & np.uint64(1)).astype(np.uint8)
    return np.packbits(bits.reshape(-1)).tobytes()


def unpack_unsigned(payload: bytes, count: int, width: int) -> np.ndarray:
    """pack_unsigned 的逆操作，返回 int64 非负数组。"""
    if count == 0:
        return np.empty(0, dtype=np.int64)
    bits = np.unpackbits(np.frombuffer(payload, dtype=np.uint8))
    needed = count * width
    if bits.size < needed:
        raise BlockFormatError(
            f"载荷位长度不足: 有 {bits.size} 位, 需要 {needed} 位 "
            f"(count={count}, width={width})"
        )
    bits = bits[:needed].reshape(count, width)
    shifts = np.arange(width - 1, -1, -1, dtype=np.int64)
    return (bits.astype(np.int64) << shifts).sum(axis=1, dtype=np.int64)


@dataclass
class CodecResult:
    codec: str
    payload: bytes
    width: int
    bias: int
    base: int | None = None

    @property
    def payload_bytes(self) -> int:
        return len(self.payload)


def encode_bitpack(samples: np.ndarray) -> CodecResult:
    values = np.asarray(samples, dtype=np.int32)
    if values.size == 0:
        return CodecResult("bitpack", b"", width=1, bias=0)
    low = int(values.min())
    high = int(values.max())
    width = minimal_width(high - low)
    unsigned = (values.astype(np.int64) - low).astype(np.uint64)
    return CodecResult("bitpack", pack_unsigned(unsigned, width), width, low)


def encode_delta(samples: np.ndarray) -> CodecResult:
    values = np.asarray(samples, dtype=np.int32)
    if values.size == 0:
        return CodecResult("delta", b"", width=1, bias=0, base=0)
    base = int(values[0])
    if values.size == 1:
        return CodecResult("delta", b"", width=1, bias=0, base=base)
    deltas = np.diff(values.astype(np.int64))
    low = int(deltas.min())
    high = int(deltas.max())
    width = minimal_width(high - low)
    unsigned = (deltas - low).astype(np.uint64)
    return CodecResult("delta", pack_unsigned(unsigned, width), width, low, base)


def decode_payload(header: dict[str, Any], payload: bytes) -> np.ndarray:
    """按块头解码载荷，返回 int32 采样数组。"""
    codec = header.get("codec")
    count = int(header["sample_count"])
    width = int(header["width"])
    if codec == "bitpack":
        unsigned = unpack_unsigned(payload, count, width)
        return (unsigned.astype(np.int64) + int(header["bias"])).astype(np.int32)
    if codec == "delta":
        if count == 0:
            return np.empty(0, dtype=np.int32)
        base = int(header["base"])
        if count == 1:
            return np.array([base], dtype=np.int32)
        unsigned = unpack_unsigned(payload, count - 1, width)
        deltas = unsigned.astype(np.int64) + int(header["bias"])
        reconstructed = base + np.cumsum(deltas, dtype=np.int64)
        return np.concatenate(
            [np.array([base], dtype=np.int64), reconstructed]
        ).astype(np.int32)
    raise BlockFormatError(f"未知编码方式: {codec!r}")


def encode_block(samples: np.ndarray) -> tuple[CodecResult, dict[str, int]]:
    """分别编码两种方案并选择载荷更小者；返回(选中结果, 两种载荷字节数)。"""
    bitpack_result = encode_bitpack(samples)
    delta_result = encode_delta(samples)
    candidate_bytes = {
        "bitpack": bitpack_result.payload_bytes,
        "delta": delta_result.payload_bytes,
    }
    # 体积相同时确定性地优先差分编码（差分对波形数据通常更自然）。
    chosen = delta_result if delta_result.payload_bytes <= bitpack_result.payload_bytes else bitpack_result
    return chosen, candidate_bytes


def build_block_header(
    *,
    block_id: str,
    station: str,
    channel: str,
    block_index: int,
    seq_start: int,
    seq_end: int,
    samples: np.ndarray,
    codec_result: CodecResult,
    content_sha: str,
) -> dict[str, Any]:
    return {
        "format": "gsb-block-v1",
        "block_id": block_id,
        "station": station,
        "channel": channel,
        "block_index": block_index,
        "seq_start": seq_start,
        "seq_end": seq_end,
        "sample_count": int(samples.size),
        "dtype": "int32",
        "codec": codec_result.codec,
        "width": codec_result.width,
        "bias": codec_result.bias,
        "base": codec_result.base,
        "payload_len": codec_result.payload_bytes,
        "raw_bytes": int(samples.size) * 4,
        "content_sha256": content_sha,
        "payload_sha256": bytes_digest(codec_result.payload),
    }


def write_block_file(path: Path | str, header: dict[str, Any], payload: bytes) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    header_bytes = json.dumps(header, ensure_ascii=False, sort_keys=True).encode("utf-8")
    with open(path, "wb") as handle:
        handle.write(BLOCK_MAGIC)
        handle.write(struct.pack("<I", len(header_bytes)))
        handle.write(header_bytes)
        handle.write(payload)


def read_block_file(path: Path | str) -> tuple[dict[str, Any], bytes]:
    """读取块容器，返回(头JSON, 载荷)；不做摘要校验。"""
    data = Path(path).read_bytes()
    if len(data) < 8 or data[:4] != BLOCK_MAGIC:
        raise BlockFormatError(f"块文件魔数错误或文件过短: {path}")
    (header_len,) = struct.unpack_from("<I", data, 4)
    header_end = 8 + header_len
    if len(data) < header_end:
        raise BlockFormatError(f"块头长度越界: {path}")
    try:
        header = json.loads(data[8:header_end].decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise BlockFormatError(f"块头 JSON 无法解析: {path}: {exc}") from exc
    payload = data[header_end:]
    if header.get("payload_len") is not None and len(payload) != int(header["payload_len"]):
        # 注入损坏只改载荷字节内容、不改长度；长度不一致说明容器被截断/追加。
        raise BlockFormatError(
            f"载荷长度与块头不符: {path}: 实际 {len(payload)} / 头声明 {header['payload_len']}"
        )
    return header, payload
