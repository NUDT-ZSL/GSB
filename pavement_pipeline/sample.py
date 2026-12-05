from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .io_utils import ensure_dir, write_png


E_SAMPLE = "E_SAMPLE"


class SampleError(Exception):
    code = E_SAMPLE

    def __init__(
        self,
        message: str,
        *,
        block_id: int | None = None,
        x: int | None = None,
        y: int | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.block_id = block_id
        self.x = x
        self.y = y
        self.details = details or {}

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "block_id": self.block_id,
            "coordinates": (
                {"x": self.x, "y": self.y} if self.x is not None or self.y is not None else None
            ),
            "details": self.details,
        }


@dataclass
class Sample:
    seed: int
    height: int
    width: int
    overlap: int
    blocks: list[dict[str, Any]]
    seams: list[dict[str, Any]]
    raw_blocks: list[np.ndarray]
    damage_mask: np.ndarray
    damage_regions: list[dict[str, Any]]
    repeat_regions: list[dict[str, Any]]
    target_median: float
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def block_count(self) -> int:
        return len(self.blocks)

    @property
    def seam_count(self) -> int:
        return len(self.seams)

    def block_at_x(self, x: int) -> dict[str, Any] | None:
        for block in self.blocks:
            if int(block["x_start"]) <= x < int(block["x_end"]):
                return block
        if self.blocks and x == int(self.blocks[-1]["x_end"]):
            return self.blocks[-1]
        return None


def _validate_int(value: Any) -> bool:
    return isinstance(value, (int, np.integer)) and not isinstance(value, bool)


def validate_sample(sample: Sample) -> None:
    if not _validate_int(sample.seed):
        raise SampleError("seed must be an integer", block_id=None, x=None, y=None)
    if sample.height <= 0 or sample.width <= 0:
        raise SampleError("sample height and width must be positive")
    if sample.overlap <= 0:
        raise SampleError("overlap must be positive")
    if len(sample.blocks) == 0:
        raise SampleError("sample contains no texture blocks")
    if len(sample.raw_blocks) != len(sample.blocks):
        raise SampleError(
            "raw block count does not match block metadata",
            details={
                "raw_block_count": len(sample.raw_blocks),
                "metadata_block_count": len(sample.blocks),
            },
        )
    if len(sample.seams) != max(0, len(sample.blocks) - 1):
        raise SampleError(
            "seam count must equal block count minus one",
            details={
                "seam_count": len(sample.seams),
                "block_count": len(sample.blocks),
            },
        )

    expected_start = 0
    for index, block in enumerate(sample.blocks):
        block_id = int(block.get("block_id", index))
        x_start = int(block.get("x_start", -1))
        x_end = int(block.get("x_end", -1))
        width = int(block.get("width", -1))
        overlap = int(block.get("overlap", sample.overlap))
        if x_start != expected_start:
            raise SampleError(
                "texture block start does not follow the previous block",
                block_id=block_id,
                x=x_start,
                y=0,
                details={"expected_x_start": expected_start, "actual_x_start": x_start},
            )
        if width <= 0 or x_end - x_start != width:
            raise SampleError(
                "texture block width is inconsistent with its seam coordinates",
                block_id=block_id,
                x=x_start,
                y=0,
                details={
                    "x_start": x_start,
                    "x_end": x_end,
                    "declared_width": width,
                    "coordinate_width": x_end - x_start,
                },
            )
        if overlap != sample.overlap:
            raise SampleError(
                "texture block overlap differs from sample overlap",
                block_id=block_id,
                x=x_start,
                y=0,
                details={"expected_overlap": sample.overlap, "actual_overlap": overlap},
            )
        raw = np.asarray(sample.raw_blocks[index])
        expected_shape = (sample.height, width + 2 * overlap)
        if raw.shape != expected_shape:
            raise SampleError(
                "raw texture block shape does not match declared width and overlap",
                block_id=block_id,
                x=x_start,
                y=0,
                details={"expected_shape": list(expected_shape), "actual_shape": list(raw.shape)},
            )
        expected_start = x_end

    if expected_start != sample.width:
        raise SampleError(
            "texture block widths do not span the sample width",
            block_id=len(sample.blocks) - 1,
            x=expected_start,
            y=0,
            details={"declared_width": sample.width, "block_right_edge": expected_start},
        )

    for index, seam in enumerate(sample.seams):
        seam_id = int(seam.get("seam_id", index))
        left_index = int(seam.get("left_block_id", index))
        right_index = int(seam.get("right_block_id", index + 1))
        if left_index < 0 or right_index >= len(sample.blocks) or right_index != left_index + 1:
            raise SampleError(
                "seam block references are not adjacent",
                block_id=right_index if right_index >= 0 else None,
                x=int(seam.get("x", 0)),
                y=0,
                details={"seam_id": seam_id, "left_block_id": left_index, "right_block_id": right_index},
            )
        x = int(seam.get("x", -1))
        left = sample.blocks[left_index]
        right = sample.blocks[right_index]
        if x != int(left["x_end"]) or x != int(right["x_start"]):
            raise SampleError(
                "seam position is inconsistent with adjacent texture block boundaries",
                block_id=right_index,
                x=x,
                y=0,
                details={
                    "seam_id": seam_id,
                    "seam_x": x,
                    "left_block_end": int(left["x_end"]),
                    "right_block_start": int(right["x_start"]),
                },
            )
        if int(seam.get("overlap", sample.overlap)) != sample.overlap:
            raise SampleError(
                "seam overlap differs from sample overlap",
                block_id=right_index,
                x=x,
                y=0,
                details={"seam_id": seam_id},
            )

    damage = np.asarray(sample.damage_mask)
    if damage.shape != (sample.height, sample.width):
        raise SampleError(
            "damage annotation mask shape does not match the image",
            block_id=None,
            x=min(sample.width, 0),
            y=min(sample.height, 0),
            details={
                "expected_shape": [sample.height, sample.width],
                "actual_shape": list(damage.shape),
            },
        )
    if damage.dtype != np.bool_:
        if not np.all((damage == 0) | (damage == 1)):
            raise SampleError("damage annotation mask must be binary")

    for region in sample.damage_regions:
        bbox = region.get("bbox")
        if bbox is None or len(bbox) != 4:
            raise SampleError(
                "damage annotation is missing a valid bounding box",
                details={"region_id": region.get("region_id")},
            )
        x0, y0, x1, y1 = [int(value) for value in bbox]
        if x0 < 0 or y0 < 0 or x1 > sample.width or y1 > sample.height or x1 <= x0 or y1 <= y0:
            block = sample.block_at_x(max(0, min(sample.width - 1, (x0 + x1) // 2)))
            raise SampleError(
                "damage annotation extends outside image bounds",
                block_id=int(block["block_id"]) if block else None,
                x=max(0, x1 - 1),
                y=max(0, y1 - 1),
                details={
                    "region_id": region.get("region_id"),
                    "bbox": [x0, y0, x1, y1],
                    "image_width": sample.width,
                    "image_height": sample.height,
                },
            )
        for point in region.get("points", []):
            px, py = int(point[0]), int(point[1])
            if px < 0 or px >= sample.width or py < 0 or py >= sample.height:
                block = sample.block_at_x(max(0, min(sample.width - 1, px)))
                raise SampleError(
                    "damage annotation point extends outside image bounds",
                    block_id=int(block["block_id"]) if block else None,
                    x=px,
                    y=py,
                    details={"region_id": region.get("region_id")},
                )


def save_sample(sample: Sample, output_dir: str | Path) -> dict[str, str]:
    output = ensure_dir(output_dir)
    validate_sample(sample)
    sequence_dir = ensure_dir(output / "input_sequence")
    arrays: dict[str, np.ndarray] = {
        "damage_mask": np.asarray(sample.damage_mask, dtype=np.uint8),
    }
    block_entries = []
    for index, (block, raw) in enumerate(zip(sample.blocks, sample.raw_blocks)):
        name = f"block_{index:02d}_raw"
        arrays[name] = np.asarray(raw, dtype=np.uint8)
        image_name = f"block_{index:02d}.png"
        write_png(sequence_dir / image_name, raw)
        serialized = dict(block)
        serialized["raw_array"] = name
        serialized["sequence_image"] = f"input_sequence/{image_name}"
        block_entries.append(serialized)

    metadata = {
        "seed": sample.seed,
        "height": sample.height,
        "width": sample.width,
        "overlap": sample.overlap,
        "blocks": block_entries,
        "seams": sample.seams,
        "damage_regions": sample.damage_regions,
        "repeat_regions": sample.repeat_regions,
        "target_median": sample.target_median,
        "metadata": sample.metadata,
    }
    arrays["metadata"] = np.asarray(json.dumps(metadata, ensure_ascii=False, sort_keys=True))
    sample_path = output / "sample.npz"
    np.savez_compressed(sample_path, **arrays)

    manifest = {
        "format": "pavement-sequence-v1",
        "seed": sample.seed,
        "height": sample.height,
        "width": sample.width,
        "overlap": sample.overlap,
        "sample_file": "sample.npz",
        "blocks": [
            {
                "block_id": block["block_id"],
                "x_start": block["x_start"],
                "x_end": block["x_end"],
                "width": block["width"],
                "overlap": block["overlap"],
                "image": entry["sequence_image"],
            }
            for block, entry in zip(sample.blocks, block_entries)
        ],
        "seams": sample.seams,
    }
    from .io_utils import save_json

    save_json(output / "sample_manifest.json", manifest)
    return {
        "sample": str(sample_path),
        "manifest": str(output / "sample_manifest.json"),
        "sequence_dir": str(sequence_dir),
    }


def load_sample(path: str | Path) -> Sample:
    sample_path = Path(path)
    if not sample_path.exists():
        raise SampleError(f"sample file not found: {sample_path}")
    try:
        with np.load(sample_path, allow_pickle=False) as archive:
            metadata = json.loads(str(archive["metadata"].item()))
            raw_blocks = [
                np.asarray(archive[block["raw_array"]], dtype=np.uint8)
                for block in metadata["blocks"]
            ]
            damage_mask = np.asarray(archive["damage_mask"], dtype=np.uint8).astype(bool)
    except SampleError:
        raise
    except Exception as exc:
        raise SampleError(f"unable to load sample: {exc}") from exc

    blocks = []
    for block in metadata["blocks"]:
        item = dict(block)
        item.pop("raw_array", None)
        item.pop("sequence_image", None)
        blocks.append(item)

    sample = Sample(
        seed=int(metadata["seed"]),
        height=int(metadata["height"]),
        width=int(metadata["width"]),
        overlap=int(metadata["overlap"]),
        blocks=blocks,
        seams=list(metadata["seams"]),
        raw_blocks=raw_blocks,
        damage_mask=damage_mask,
        damage_regions=list(metadata["damage_regions"]),
        repeat_regions=list(metadata["repeat_regions"]),
        target_median=float(metadata["target_median"]),
        metadata=dict(metadata.get("metadata", {})),
    )
    validate_sample(sample)
    return sample


def load_sample_checked(path: str | Path) -> tuple[Sample | None, dict[str, Any] | None]:
    try:
        return load_sample(path), None
    except SampleError as exc:
        return None, exc.to_dict()


def validate_sample_status(sample: Sample) -> dict[str, Any] | None:
    try:
        validate_sample(sample)
        return None
    except SampleError as exc:
        return exc.to_dict()
