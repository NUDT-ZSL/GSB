"""A deterministic, serializable Bloom filter backed by a numpy bit array."""

from __future__ import annotations

import hashlib
import json
import math
import struct
import zlib
from dataclasses import dataclass
from typing import Iterable

import numpy as np

from .errors import BloomFilterError, FilterDeserializationError


_MAGIC = b"RTBF"
_VERSION = 1
_LN2 = math.log(2.0)
_LN2_SQUARED = _LN2 * _LN2


@dataclass(frozen=True)
class BloomSpec:
    """Filter sizing inputs supplied by the query configuration."""

    capacity: int
    target_false_positive_rate: float
    memory_limit_bytes: int
    seed: str = "rtf-v1"

    def validate(self) -> None:
        if self.capacity <= 0:
            raise BloomFilterError(
                "过滤器容量必须大于零", detail={"capacity": self.capacity}
            )
        if not (0.0 < self.target_false_positive_rate < 1.0):
            raise BloomFilterError(
                "目标误判率必须在 (0,1) 之间",
                detail={"target_false_positive_rate": self.target_false_positive_rate},
            )
        if self.memory_limit_bytes <= 0:
            raise BloomFilterError(
                "过滤器内存上限必须大于零",
                detail={"memory_limit_bytes": self.memory_limit_bytes},
            )


@dataclass(frozen=True)
class FalsePositiveAudit:
    fact_key_samples: int
    null_key_samples: int
    distinct_fact_keys: int
    non_member_samples: int
    distinct_non_member_keys: int
    false_positive_samples: int
    distinct_false_positive_keys: int
    false_positive_rate: float
    distinct_false_positive_rate: float


class BloomFilter:
    """Bloom filter with stable double hashing and byte-stream serialization."""

    def __init__(
        self,
        *,
        capacity: int,
        target_false_positive_rate: float,
        memory_limit_bytes: int,
        seed: str,
        bit_count: int,
        hash_count: int,
        words: np.ndarray | None = None,
    ):
        if bit_count <= 0:
            raise BloomFilterError("位数组长度必须大于零")
        if hash_count <= 0:
            raise BloomFilterError("哈希函数个数必须大于零")
        self.capacity = int(capacity)
        self.target_false_positive_rate = float(target_false_positive_rate)
        self.memory_limit_bytes = int(memory_limit_bytes)
        self.seed = seed
        self.bit_count = int(bit_count)
        self.hash_count = int(hash_count)
        self._byte_count = (self.bit_count + 7) // 8
        if words is None:
            self.words = np.zeros(self._byte_count, dtype=np.uint8)
        else:
            flat = np.asarray(words, dtype=np.uint8).reshape(-1)
            if flat.size != self._byte_count:
                raise BloomFilterError(
                    "位数组字节数与头部声明不一致",
                    detail={"expected": self._byte_count, "actual": int(flat.size)},
                )
            self.words = flat.copy()
        self.inserted_keys = 0

    @classmethod
    def create(cls, spec: BloomSpec, keys: Iterable[str]) -> "BloomFilter":
        spec.validate()
        optimal_bits = math.ceil(
            -spec.capacity * math.log(spec.target_false_positive_rate) / _LN2_SQUARED
        )
        max_bits = spec.memory_limit_bytes * 8
        bit_count = max(1, min(max(optimal_bits, 1), max_bits))
        hash_count = max(
            1,
            min(
                32,
                int(round((bit_count / float(spec.capacity)) * _LN2)),
            ),
        )
        bloom = cls(
            capacity=spec.capacity,
            target_false_positive_rate=spec.target_false_positive_rate,
            memory_limit_bytes=spec.memory_limit_bytes,
            seed=spec.seed,
            bit_count=bit_count,
            hash_count=hash_count,
        )
        for key in keys:
            bloom.add(key)
        return bloom

    @property
    def bit_memory_bytes(self) -> int:
        return self._byte_count

    @property
    def predicted_false_positive_rate(self) -> float:
        exponent = -self.hash_count * float(self.capacity) / float(self.bit_count)
        return (1.0 - math.exp(exponent)) ** self.hash_count

    def _indexes(self, key: str) -> list[int]:
        digest = hashlib.blake2b(
            key.encode("utf-8"),
            digest_size=16,
            key=self.seed.encode("utf-8"),
        ).digest()
        h1 = int.from_bytes(digest[:8], "little", signed=False)
        h2 = int.from_bytes(digest[8:], "little", signed=False)
        if h2 == 0:
            h2 = 0x9E3779B97F4A7C15
        return [
            (h1 + i * h2 + i * i * 0x9E3779B1) % self.bit_count
            for i in range(self.hash_count)
        ]

    def add(self, key: str) -> None:
        for bit in self._indexes(key):
            self.words[bit >> 3] |= np.uint8(1 << (bit & 7))
        self.inserted_keys += 1

    def __contains__(self, key: object) -> bool:
        if not isinstance(key, str):
            return False
        for bit in self._indexes(key):
            if not (int(self.words[bit >> 3]) & (1 << (bit & 7))):
                return False
        return True

    def maybe_contains(self, key: str) -> bool:
        return key in self

    def audit(self, fact_keys: Iterable[str], candidate_keys: set[str]) -> FalsePositiveAudit:
        samples = 0
        null_samples = 0
        non_member_samples = 0
        fp_samples = 0
        fact_distinct: set[str] = set()
        non_member_distinct: set[str] = set()
        fp_distinct: set[str] = set()
        for raw_key in fact_keys:
            if raw_key is None:
                null_samples += 1
                continue
            key = raw_key
            samples += 1
            fact_distinct.add(key)
            if key in candidate_keys:
                continue
            non_member_samples += 1
            non_member_distinct.add(key)
            if key in self:
                fp_samples += 1
                fp_distinct.add(key)
        row_fpr = fp_samples / non_member_samples if non_member_samples else 0.0
        distinct_fpr = (
            len(fp_distinct) / len(non_member_distinct)
            if non_member_distinct
            else 0.0
        )
        return FalsePositiveAudit(
            fact_key_samples=samples,
            null_key_samples=null_samples,
            distinct_fact_keys=len(fact_distinct),
            non_member_samples=non_member_samples,
            distinct_non_member_keys=len(non_member_distinct),
            false_positive_samples=fp_samples,
            distinct_false_positive_keys=len(fp_distinct),
            false_positive_rate=row_fpr,
            distinct_false_positive_rate=distinct_fpr,
        )

    def to_bytes(self) -> bytes:
        header = {
            "format": "runtime-bloom-filter",
            "version": _VERSION,
            "capacity": self.capacity,
            "target_false_positive_rate": self.target_false_positive_rate,
            "memory_limit_bytes": self.memory_limit_bytes,
            "seed": self.seed,
            "bit_count": self.bit_count,
            "hash_count": self.hash_count,
            "inserted_keys": self.inserted_keys,
        }
        header_bytes = json.dumps(
            header, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
        payload = self.words.tobytes()
        checksum = zlib.crc32(payload) & 0xFFFFFFFF
        return b"".join(
            [
                _MAGIC,
                struct.pack(">B", _VERSION),
                struct.pack(">I", len(header_bytes)),
                header_bytes,
                struct.pack(">I", len(payload)),
                payload,
                struct.pack(">I", checksum),
            ]
        )

    @classmethod
    def from_bytes(cls, blob: bytes) -> "BloomFilter":
        try:
            if len(blob) < 17 or blob[:4] != _MAGIC:
                raise FilterDeserializationError("过滤器字节流魔数无效")
            version = struct.unpack(">B", blob[4:5])[0]
            if version != _VERSION:
                raise FilterDeserializationError(f"不支持的过滤器版本: {version}")
            header_len = struct.unpack(">I", blob[5:9])[0]
            header_end = 9 + header_len
            if header_end + 8 > len(blob):
                raise FilterDeserializationError("过滤器头部长度越界")
            header = json.loads(blob[9:header_end].decode("utf-8"))
            payload_len = struct.unpack(">I", blob[header_end : header_end + 4])[0]
            payload_start = header_end + 4
            payload_end = payload_start + payload_len
            if payload_end + 4 != len(blob):
                raise FilterDeserializationError("过滤器负载长度与字节流不一致")
            payload = blob[payload_start:payload_end]
            checksum = struct.unpack(">I", blob[payload_end : payload_end + 4])[0]
            if (zlib.crc32(payload) & 0xFFFFFFFF) != checksum:
                raise FilterDeserializationError("过滤器负载 CRC 校验失败")
            expected_len = (int(header["bit_count"]) + 7) // 8
            if payload_len != expected_len:
                raise FilterDeserializationError("过滤器位数组长度不一致")
            bloom = cls(
                capacity=int(header["capacity"]),
                target_false_positive_rate=float(
                    header["target_false_positive_rate"]
                ),
                memory_limit_bytes=int(header["memory_limit_bytes"]),
                seed=str(header["seed"]),
                bit_count=int(header["bit_count"]),
                hash_count=int(header["hash_count"]),
                words=np.frombuffer(payload, dtype=np.uint8).copy(),
            )
            bloom.inserted_keys = int(header.get("inserted_keys", 0))
            return bloom
        except FilterDeserializationError:
            raise
        except (KeyError, TypeError, ValueError, struct.error, UnicodeDecodeError) as exc:
            raise FilterDeserializationError(
                f"过滤器字节流无法反序列化: {exc}", detail={"error": str(exc)}
            ) from exc

    def version_id(self) -> str:
        return hashlib.sha256(self.to_bytes()).hexdigest()
