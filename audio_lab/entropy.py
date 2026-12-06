"""Golomb-Rice 熵编码与自定义可解码码流容器（ALAB1）。

码流布局：
    uint32 LE header_json_len | header_json(UTF-8) | Rice 载荷字节

Header 显式记录每帧每带量化步长 ``q_kb`` 与每带 Rice 参数 ``rice_r``、
频带对应的 MDCT bin 范围、符号数等，因此码流自描述、可独立解码。
Rice 码长在编码前用向量化公式精确统计，与位写入器实际写出的比特数一致，
分配账目里的 ``rate_bits`` 即该熵编码载荷比特。
"""
from __future__ import annotations

import json
import struct
from dataclasses import dataclass
from typing import Any, Dict, List, Tuple

import numpy as np

from . import config as C
from .imdct import band_step_map, dequantize_indices, quantize_indices, synthesis_mdct


MAGIC = "ALAB1"


def signed_to_unsigned(idx: np.ndarray) -> np.ndarray:
    """有符号整数 -> 无符号交织表示：u = 2|x| + [x<0]。"""
    idx = np.asarray(idx, dtype=np.int64)
    return (np.abs(idx) * 2 + (idx < 0).astype(np.int64))


def unsigned_to_signed(u: int) -> int:
    if u & 1:
        return -(u >> 1) - 1
    return u >> 1


def rice_code_lengths(u: np.ndarray, r: int) -> np.ndarray:
    u = np.asarray(u, dtype=np.int64)
    return (u >> r) + 1 + r


def choose_rice_param(u: np.ndarray, r_max: int = C.RICE_R_MAX
                      ) -> Tuple[int, int]:
    """选择使总码长最小的 Rice 参数（并列取较小 r），返回 (r, total_bits)。"""
    u = np.asarray(u, dtype=np.int64)
    best_r = 0
    best_bits = int(rice_code_lengths(u, 0).sum())
    for r in range(1, r_max + 1):
        bits = int(rice_code_lengths(u, r).sum())
        if bits < best_bits:
            best_bits = bits
            best_r = r
    return best_r, best_bits


class BitWriter:
    """MSB 优先的位打包器（用大整数累加，按字节落盘）。"""

    def __init__(self) -> None:
        self._acc = 0
        self.nbits = 0

    def write_bits(self, value: int, n: int) -> None:
        if n <= 0:
            return
        self._acc = (self._acc << n) | (int(value) & ((1 << n) - 1))
        self.nbits += n

    def write_rice(self, u: int, r: int) -> None:
        quotient = u >> r
        remainder = u & ((1 << r) - 1)
        if quotient > 0:
            self.write_bits((1 << quotient) - 1, quotient)  # quotient 个 1
        self.write_bits(0, 1)                              # 终止 0
        if r > 0:
            self.write_bits(remainder, r)

    def bytes_and_bits(self) -> Tuple[bytes, int]:
        pad = (-self.nbits) % 8
        aligned = self._acc << pad
        n_bytes = (self.nbits + pad) // 8
        return aligned.to_bytes(n_bytes, byteorder="big"), self.nbits


class BitReader:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.pos = 0  # 已读比特位置

    def read_bits(self, n: int) -> int:
        value = 0
        for _ in range(n):
            byte = self.data[self.pos >> 3]
            bit = (byte >> (7 - (self.pos & 7))) & 1
            value = (value << 1) | bit
            self.pos += 1
        return value

    def read_rice(self, r: int) -> int:
        quotient = 0
        while self.read_bits(1) == 1:
            quotient += 1
        remainder = self.read_bits(r) if r > 0 else 0
        return (quotient << r) | remainder


@dataclass
class StreamResult:
    data: bytes
    header: Dict[str, Any]
    indices: np.ndarray
    payload_bits: int
    band_bits: List[int]
    rice_r: List[int]
    decoded_i16: np.ndarray


def bin_band_from_ranges(band_ranges: List[List[int]], h_bins: int) -> np.ndarray:
    bin_band = np.zeros(h_bins, dtype=np.int64)
    for b, (lo, hi) in enumerate(band_ranges):
        bin_band[lo:hi] = b
    return bin_band


def encode_stream(segment_id: str, coeffs_int: np.ndarray, q_kb: np.ndarray,
                  band_ranges: List[Tuple[int, int]], mode: str,
                  n_samples: int = C.SEGMENT_N_SAMPLES) -> StreamResult:
    """量化 + Rice 熵编码，生成可解码码流并立即解码得到重建 PCM。"""
    k_frames, h_bins = coeffs_int.shape
    n_bands = len(band_ranges)
    bin_band = bin_band_from_ranges([list(r) for r in band_ranges], h_bins)
    q_kj = band_step_map(q_kb, bin_band)
    indices = quantize_indices(coeffs_int, q_kj)

    writer = BitWriter()
    rice_r: List[int] = []
    band_bits: List[int] = []
    symbol_counts: List[int] = []
    for b, (lo, hi) in enumerate(band_ranges):
        block = indices[:, lo:hi].reshape(-1)
        u = signed_to_unsigned(block)
        r, model_bits = choose_rice_param(u)
        rice_r.append(r)
        band_bits.append(model_bits)
        symbol_counts.append(int(u.size))
        for sym in u.tolist():
            writer.write_rice(int(sym), r)

    payload, payload_bits = writer.bytes_and_bits()
    if payload_bits != sum(band_bits):
        raise RuntimeError(
            f"码流比特统计不一致 {segment_id}: writer={payload_bits} "
            f"model={sum(band_bits)}"
        )

    header: Dict[str, Any] = {
        "magic": MAGIC,
        "format": "alab-bitstream-v1",
        "segment_id": segment_id,
        "sample_rate": C.SAMPLE_RATE,
        "bit_depth": C.BIT_DEPTH,
        "n_samples": int(n_samples),
        "H": int(h_bins),
        "K": int(k_frames),
        "n_bands": int(n_bands),
        "mode": mode,
        "band_ranges": [[int(lo), int(hi)] for lo, hi in band_ranges],
        "q_kb": q_kb.astype(np.int64).tolist(),
        "rice_r": [int(r) for r in rice_r],
        "symbol_counts": symbol_counts,
        "payload_bits": int(payload_bits),
        "payload_bytes": int(len(payload)),
    }
    header_bytes = json.dumps(header, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    data = struct.pack("<I", len(header_bytes)) + header_bytes + payload

    # 立即自解码，得到重建波形（也供流水线评分）
    decoded = decode_stream(data)["decoded_i16"]
    return StreamResult(
        data=data, header=header, indices=indices,
        payload_bits=payload_bits, band_bits=band_bits,
        rice_r=rice_r, decoded_i16=decoded,
    )


def decode_stream(data: bytes) -> Dict[str, Any]:
    """解码 ALAB1 码流，返回 header / 量化索引 / 重建 int16 PCM。"""
    if len(data) < 4:
        raise ValueError("码流过短")
    header_len = struct.unpack("<I", data[:4])[0]
    header_start = 4
    header_end = header_start + header_len
    header = json.loads(data[header_start:header_end].decode("utf-8"))
    if header.get("magic") != MAGIC:
        raise ValueError("非法码流魔数")
    payload = data[header_end:]
    reader = BitReader(payload)

    k_frames = int(header["K"])
    h_bins = int(header["H"])
    band_ranges = [tuple(r) for r in header["band_ranges"]]
    indices = np.zeros((k_frames, h_bins), dtype=np.int64)
    for b, (lo, hi) in enumerate(band_ranges):
        r = int(header["rice_r"][b])
        count = int(header["symbol_counts"][b])
        values = np.empty(count, dtype=np.int64)
        for i in range(count):
            u = reader.read_rice(r)
            values[i] = unsigned_to_signed(u)
        indices[:, lo:hi] = values.reshape(k_frames, hi - lo)

    q_kb = np.asarray(header["q_kb"], dtype=np.int64)
    bin_band = bin_band_from_ranges([list(r) for r in band_ranges], h_bins)
    q_kj = band_step_map(q_kb, bin_band)
    coeff_hat = dequantize_indices(indices, q_kj)
    decoded_i16 = synthesis_mdct(coeff_hat, int(header["n_samples"]), H=h_bins)
    return {"header": header, "indices": indices, "decoded_i16": decoded_i16}


def write_bitstream(data: bytes, path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data)


def read_bitstream(path) -> bytes:
    with open(path, "rb") as fh:
        return fh.read()
