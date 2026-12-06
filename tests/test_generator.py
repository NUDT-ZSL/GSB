from __future__ import annotations

import hashlib
from pathlib import Path

import numpy as np

from nightfusion.generator import generate_dataset


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_generator_is_deterministic_and_embeds_truth(tmp_path: Path) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"
    manifest_a = generate_dataset(
        first, seed=731, frame_count=3, width=320, height=240, block_size=80
    )
    manifest_b = generate_dataset(
        second, seed=731, frame_count=3, width=320, height=240, block_size=80
    )
    assert [frame["id"] for frame in manifest_a["frames"]] == [
        frame["id"] for frame in manifest_b["frames"]
    ]
    for frame_a, frame_b in zip(manifest_a["frames"], manifest_b["frames"]):
        assert frame_a["homography_to_reference"] == frame_b["homography_to_reference"]
        assert frame_a["blur"]["kernel"] == frame_b["blur"]["kernel"]
        assert frame_a["exposure"] == frame_b["exposure"]
        assert _digest(first / frame_a["image"]) == _digest(second / frame_b["image"])
    assert np.allclose(
        np.asarray(manifest_a["frames"][0]["homography_to_reference"]), np.eye(3)
    )
    assert manifest_a["truth"]["lamps"]
    assert {item["level"] for item in manifest_a["truth"]["regions"]} <= {
        "identifiable",
        "critical",
        "unidentifiable",
    }
