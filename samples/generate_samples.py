#!/usr/bin/env python3
"""Generate deterministic segment bytes and digest vectors for the service."""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent))

from pondstore.digests import (
    algorithm_for,
    canonical_manifest,
    digest_bytes,
    manifest_digest,
)


def make_segment(category: str, part_number: int) -> bytes:
    prefix = (
        f"pond-archive:{category}:part-{part_number}:"
        f"{'video' if category == 'video' else 'monitoring'}\n"
    ).encode("utf-8")
    seed = hashlib.sha256(prefix).digest()
    repeats = 1800 + part_number * 173
    block = (prefix + seed.hex().encode("ascii") + b"\n") * repeats
    return block + hashlib.sha256(block).digest()


def generate_set(
    category: str,
    content_type: str,
    expected_parts: int,
) -> dict:
    output_dir = ROOT / category
    output_dir.mkdir(parents=True, exist_ok=True)
    parts: list[bytes] = []
    segment_vectors: list[dict] = []
    manifest: list[dict] = []

    for part_number in range(1, expected_parts + 1):
        data = make_segment(category, part_number)
        parts.append(data)
        path = output_dir / f"part-{part_number}.bin"
        path.write_bytes(data)
        algorithm = algorithm_for(category, part_number)
        digest = digest_bytes(data, algorithm)
        vector = {
            "part_number": part_number,
            "algorithm": algorithm,
            "digest": digest,
            "sha256": hashlib.sha256(data).hexdigest(),
            "size_bytes": len(data),
            "file": str(path.relative_to(ROOT)),
        }
        segment_vectors.append(vector)
        manifest.append(
            {
                "part_number": part_number,
                "algorithm": algorithm,
                "digest": digest,
                "size_bytes": len(data),
            }
        )

    merged = b"".join(parts)
    merged_path = output_dir / "merged.bin"
    merged_path.write_bytes(merged)
    return {
        "category": category,
        "content_type": content_type,
        "expected_parts": expected_parts,
        "parts": segment_vectors,
        "merged_file": str(merged_path.relative_to(ROOT)),
        "merged_size_bytes": len(merged),
        "object_sha256": f"sha256:{hashlib.sha256(merged).hexdigest()}",
        "segment_manifest": canonical_manifest(manifest),
        "merge_order_digest": manifest_digest(manifest),
    }


def main() -> None:
    vectors = {
        "description": (
            "Deterministic local vectors. Digest policy: video odd parts use "
            "CRC32C and even parts use SHA-256; log odd parts use SHA-256 and "
            "even parts use CRC32C."
        ),
        "vectors": {
            "video": generate_set("video", "video/mp4", 4),
            "log": generate_set("log", "text/plain", 3),
        },
    }
    (ROOT / "vectors.json").write_text(
        json.dumps(vectors, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(f"wrote {ROOT / 'vectors.json'}")


if __name__ == "__main__":
    main()

