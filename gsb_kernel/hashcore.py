"""Deterministic five-tuple hash and weighted hash-interval assignment.

Hash specification (v1), mirrored independently by
``tools/verify_acceptance.py``:

* Canonical string (UTF-8)::

    gsb-five-tuple-v1;seed=<seed>;proto=<PROTO>;src_ip=<ip>;
    src_port=<port>;dst_ip=<ip>;dst_port=<port>

  ``PROTO`` is upper-cased; ports are decimal integers.
* Integer hash is FNV-1a 64-bit of that string, masked to unsigned 64 bit.
* Hash domain is ``[0, 2**64)``. Member weights are converted to exact
  fixed-point integers with ``WEIGHT_SCALE = 1000`` (``round(w*1000)``,
  minimum 1). Boundaries are cumulative fixed weights scaled by integer
  floor::

      end_i = floor(cum_fixed_i * HASH_SPACE / total_fixed)
      end_last = HASH_SPACE

  Segment ``i`` is ``[start_i, end_i)``. The owner of hash ``h`` is the
  first segment with ``h < end_i`` (``bisect_right(ends, h)``).

The construction is process-independent: no ``PYTHONHASHSEED`` involvement.
"""

from __future__ import annotations

import bisect
from dataclasses import dataclass
from typing import Sequence

FNV_OFFSET_64 = 0xCBF29CE484222325
FNV_PRIME_64 = 0x100000001B3
MASK64 = (1 << 64) - 1
HASH_SPACE = 1 << 64
WEIGHT_SCALE = 1000
CANONICAL_VERSION = "gsb-five-tuple-v1"
HASH_ALGORITHM = "fnv1a64-gsb-v1"


def fnv1a64(data: bytes) -> int:
    """FNV-1a 64-bit hash (pure Python, deterministic)."""
    value = FNV_OFFSET_64
    for byte in data:
        value ^= byte
        value = (value * FNV_PRIME_64) & MASK64
    return value


def canonical_five_tuple(
    *,
    seed: int,
    protocol: str,
    src_ip: str,
    src_port: int,
    dst_ip: str,
    dst_port: int,
) -> str:
    """Build the exact canonical string covered by the hash."""
    return (
        f"{CANONICAL_VERSION};seed={int(seed)};"
        f"proto={str(protocol).strip().upper()};"
        f"src_ip={src_ip.strip()};src_port={int(src_port)};"
        f"dst_ip={dst_ip.strip()};dst_port={int(dst_port)}"
    )


def hash_fields(
    seed: int,
    protocol: str,
    src_ip: str,
    src_port: int,
    dst_ip: str,
    dst_port: int,
) -> int:
    """Return the unsigned 64-bit integer hash of a five-tuple + seed."""
    canonical = canonical_five_tuple(
        seed=seed,
        protocol=protocol,
        src_ip=src_ip,
        src_port=src_port,
        dst_ip=dst_ip,
        dst_port=dst_port,
    )
    return fnv1a64(canonical.encode("utf-8"))


def fixed_weights(weights: Sequence[float]) -> list[int]:
    """Convert floating policy weights to deterministic fixed-point ints."""
    fixed: list[int] = []
    for weight in weights:
        scaled = int(round(float(weight) * WEIGHT_SCALE))
        fixed.append(max(1, scaled))
    return fixed


@dataclass(frozen=True)
class IntervalPlan:
    """Weighted partition of the 64-bit hash space."""

    link_ids: tuple[str, ...]
    weights_fixed: tuple[int, ...]
    starts: tuple[int, ...]
    ends: tuple[int, ...]

    def owner_index(self, hash_value: int) -> int:
        return bisect.bisect_right(self.ends, int(hash_value))

    def owner(self, hash_value: int) -> str:
        return self.link_ids[self.owner_index(hash_value)]

    def interval_of(self, link_id: str) -> tuple[int, int]:
        index = self.link_ids.index(link_id)
        return self.starts[index], self.ends[index]

    def width(self, link_id: str) -> int:
        start, end = self.interval_of(link_id)
        return end - start

    def to_dict(self) -> dict[str, object]:
        return {
            "algorithm": HASH_ALGORITHM,
            "hash_space": HASH_SPACE,
            "weight_scale": WEIGHT_SCALE,
            "segments": [
                {
                    "link_id": link_id,
                    "weight": self.weights_fixed[i] / WEIGHT_SCALE,
                    "weight_fixed": self.weights_fixed[i],
                    "start": self.starts[i],
                    "end": self.ends[i],
                    "width": self.ends[i] - self.starts[i],
                    "share": (self.ends[i] - self.starts[i]) / HASH_SPACE,
                }
                for i, link_id in enumerate(self.link_ids)
            ],
        }


def build_intervals(
    link_ids: Sequence[str], weights: Sequence[float]
) -> IntervalPlan:
    """Partition ``[0, HASH_SPACE)`` into weighted half-open intervals."""
    if not link_ids:
        raise ValueError("build_intervals requires at least one member")
    if len(link_ids) != len(weights):
        raise ValueError("link_ids and weights must have equal length")
    fixed = fixed_weights(weights)
    total = sum(fixed)
    ends: list[int] = []
    cumulative = 0
    last = len(fixed) - 1
    for index, weight in enumerate(fixed):
        cumulative += weight
        if index == last:
            ends.append(HASH_SPACE)
        else:
            ends.append((cumulative * HASH_SPACE) // total)
    starts = [0] + ends[:-1]
    return IntervalPlan(
        link_ids=tuple(link_ids),
        weights_fixed=tuple(fixed),
        starts=tuple(starts),
        ends=tuple(ends),
    )
