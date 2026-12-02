#!/usr/bin/env python3
from __future__ import annotations

import hashlib
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "samples"
BLOCKS = SAMPLES / "blocks"
STRIPE_WIDTH = 256
DATA_BLOCKS_PER_STRIPE = 4
PARITY_BLOCKS = 1
STRIPE_COUNT = 4
DATA_BLOCK_COUNT = DATA_BLOCKS_PER_STRIPE * STRIPE_COUNT
DATA_LENGTH = STRIPE_WIDTH * DATA_BLOCK_COUNT
CORRUPTED_BLOCK = "D5"


def payload(global_index: int) -> bytes:
    chunks = []
    counter = 0
    while len(b"".join(chunks)) < STRIPE_WIDTH:
        chunks.append(
            hashlib.sha256(f"tree-inspection-block-{global_index}-{counter}".encode("ascii")).digest()
        )
        counter += 1
    return b"".join(chunks)[:STRIPE_WIDTH]


def xor_blocks(contents: list[bytes]) -> bytes:
    parity = bytearray(len(contents[0]))
    for content in contents:
        for index, byte in enumerate(content):
            parity[index] ^= byte
    return bytes(parity)


def main() -> None:
    SAMPLES.mkdir(parents=True, exist_ok=True)
    BLOCKS.mkdir(parents=True, exist_ok=True)

    original: dict[int, bytes] = {}
    blocks: list[dict[str, object]] = []
    for stripe in range(STRIPE_COUNT):
        stripe_data = []
        for slot in range(DATA_BLOCKS_PER_STRIPE):
            global_index = stripe * DATA_BLOCKS_PER_STRIPE + slot
            content = payload(global_index)
            original[global_index] = content
            stripe_data.append(content)
            block_id = f"D{global_index}"
            stored = content
            corrupted = block_id == CORRUPTED_BLOCK
            if corrupted:
                stored = bytes(byte ^ 0xA5 for byte in content)
            (BLOCKS / f"{block_id}.bin").write_bytes(stored)
            blocks.append(
                {
                    "id": block_id,
                    "kind": "data",
                    "stripe": stripe,
                    "index": slot,
                    "length": STRIPE_WIDTH,
                    "content_file": f"blocks/{block_id}.bin",
                    "corrupted": corrupted,
                }
            )

        parity = xor_blocks(stripe_data)
        parity_id = f"P{stripe}"
        (BLOCKS / f"{parity_id}.bin").write_bytes(parity)
        blocks.append(
            {
                "id": parity_id,
                "kind": "parity",
                "stripe": stripe,
                "index": 0,
                "length": STRIPE_WIDTH,
                "content_file": f"blocks/{parity_id}.bin",
                "corrupted": False,
            }
        )

    declaration = {
        "stripe_width": STRIPE_WIDTH,
        "data_blocks_per_stripe": DATA_BLOCKS_PER_STRIPE,
        "parity_blocks": PARITY_BLOCKS,
        "data_length": DATA_LENGTH,
        "blocks": blocks,
    }
    (SAMPLES / "volume.json").write_text(
        json.dumps(declaration, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    requests = {
        "requests": [
            {"id": "R1-prefix", "offset": 0, "length": 100},
            {"id": "R2-single-stripe", "offset": 700, "length": 180},
            {"id": "R3-cross-stripe", "offset": 900, "length": 600},
            {"id": "R4-volume-end", "offset": 4000, "length": 96},
            {"id": "R5-repeat-recovery", "offset": 1280, "length": 300},
        ]
    }
    (SAMPLES / "requests.json").write_text(
        json.dumps(requests, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    reference = b"".join(original[index] for index in range(DATA_BLOCK_COUNT))
    (SAMPLES / "reference.bin").write_bytes(reference)
    print(
        f"generated {len(blocks)} blocks, {DATA_LENGTH} data bytes, "
        f"{CORRUPTED_BLOCK} marked corrupted"
    )


if __name__ == "__main__":
    main()
