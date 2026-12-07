from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

import numpy as np
from PIL import Image, PngImagePlugin

from .config import (
    CLASS_NAMES,
    DatasetConfig,
    canonical_json,
    sha256_bytes,
    write_json,
)


SPLIT_CODES = {"train": 0, "val": 1}


@dataclass(frozen=True)
class Sample:
    index: int
    sample_id: str
    class_id: int
    class_name: str
    path: str
    sha256: str


def _ellipse(
    x: np.ndarray,
    y: np.ndarray,
    cx: float,
    cy: float,
    rx: float,
    ry: float,
    angle: float = 0.0,
) -> np.ndarray:
    cos_a = math.cos(angle)
    sin_a = math.sin(angle)
    dx = x - cx
    dy = y - cy
    xr = cos_a * dx + sin_a * dy
    yr = -sin_a * dx + cos_a * dy
    return (xr / max(rx, 1e-6)) ** 2 + (yr / max(ry, 1e-6)) ** 2


def _soft_mask(value: np.ndarray, edge0: float = 0.85, edge1: float = 1.15) -> np.ndarray:
    return np.clip((edge1 - value) / (edge1 - edge0), 0.0, 1.0)


def _render_class(
    class_id: int, height: int, width: int, rng: np.random.Generator
) -> np.ndarray:
    yy, xx = np.mgrid[0:height, 0:width]
    x = (xx - width / 2) / (width / 2)
    y = (yy - height / 2) / (height / 2)
    radius = np.sqrt(x * x + y * y)
    theta = np.arctan2(y, x)

    base = np.full((height, width), 0.18, dtype=np.float32)
    base += 0.06 * x + 0.04 * y
    base += 0.025 * np.sin(x * 3.0 + rng.uniform(0, math.pi))
    img = base.copy()

    def add(mask: np.ndarray, amount: np.ndarray | float) -> None:
        nonlocal img
        img += np.asarray(mask, dtype=np.float32) * amount

    if class_id == 0:  # diatom chain: repeated bright elliptical cells
        angle = rng.uniform(-0.7, 0.7)
        cell_count = int(rng.integers(3, 6))
        for cell in range(cell_count):
            offset = (cell - (cell_count - 1) / 2) * 0.22
            cx = offset * math.cos(angle) + rng.normal(0, 0.025)
            cy = offset * math.sin(angle) + rng.normal(0, 0.025)
            shape = _soft_mask(_ellipse(x, y, cx, cy, rng.uniform(0.12, 0.2), rng.uniform(0.05, 0.09), angle))
            stripes = 0.65 + 0.35 * np.sin((x * 45 + y * 5) + rng.uniform(0, 2 * math.pi))
            add(shape, 0.52 * stripes)
            rim = np.exp(-((np.sqrt(_ellipse(x, y, cx, cy, 0.2, 0.09, angle)) - 0.92) ** 2) / 0.035)
            add(rim, 0.08)
        img += 0.08 * np.exp(-(radius**2) / 0.9)

    elif class_id == 1:  # dinoflagellate: two asymmetric lobes and radial grooves
        cx = rng.uniform(-0.08, 0.08)
        cy = rng.uniform(-0.08, 0.08)
        main = _soft_mask(_ellipse(x, y, cx, cy, 0.34, 0.27, rng.uniform(-0.4, 0.4)))
        lobe = _soft_mask(_ellipse(x, y, cx + 0.15, cy - 0.1, 0.2, 0.15, 0.5))
        grooves = 0.75 + 0.25 * np.cos(theta * 9 + radius * 3)
        add(main, 0.4 * grooves)
        add(lobe, 0.16)
        add(np.exp(-((radius - 0.3) ** 2) / 0.02), 0.12)

    elif class_id == 2:  # copepod: elongated body, tail and antennae
        body_angle = rng.uniform(-0.5, 0.5)
        body = _soft_mask(_ellipse(x, y, -0.02, 0.02, rng.uniform(0.32, 0.4), 0.12, body_angle))
        head = _soft_mask(_ellipse(x, y, -0.28, 0.02, 0.12, 0.1, body_angle))
        tail = np.exp(-(((x + 0.4) * 0.8) ** 2 + (y - 0.05) ** 2) / 0.008)
        add(body, 0.42)
        add(head, 0.24)
        add(tail, 0.25)
        for side in (-1.0, 1.0):
            antenna = np.exp(-((y - side * (0.12 + 0.18 * (x + 0.25))) ** 2) / 0.004)
            antenna *= x < -0.18
            add(antenna, 0.28)
        add(np.exp(-((x + 0.2) ** 2 + (y - 0.03) ** 2) / 0.006), 0.16)

    elif class_id == 3:  # radiolarian: concentric rings and radial spokes
        cx = rng.uniform(-0.1, 0.1)
        cy = rng.uniform(-0.1, 0.1)
        rr = np.sqrt((x - cx) ** 2 + (y - cy) ** 2)
        center = 0.85 + 0.15 * np.cos(theta * 12)
        add(np.exp(-(rr**2) / 0.012), 0.35 * center)
        for ring in (0.18, 0.29, 0.39):
            add(np.exp(-((rr - ring) ** 2) / 0.0025), 0.25)
        spokes = (0.5 + 0.5 * np.cos(theta * 11 + rng.uniform(0, 2 * math.pi))) ** 8
        add(spokes * (rr < 0.43), 0.33)
        add((rr > 0.43) * np.exp(-((rr - 0.47) ** 2) / 0.004), 0.1)

    elif class_id == 4:  # foraminifera: logarithmic-style spiral shell
        cx = rng.uniform(-0.08, 0.08)
        cy = rng.uniform(-0.08, 0.08)
        rr = np.sqrt((x - cx) ** 2 + (y - cy) ** 2)
        _ = rng.uniform(2.3, 3.1)
        spiral_radius = 0.06 + 0.15 * np.mod(theta + math.pi + rr * 1.8, 2 * math.pi) / (2 * math.pi)
        add(np.exp(-((rr - spiral_radius) ** 2) / 0.0035), 0.42)
        add((rr < 0.06), 0.25)
        add(np.exp(-((rr - 0.28) ** 2) / 0.008), 0.12)
        add(0.06 + 0.06 * np.cos(theta * 5), 0.05 * (rr < 0.3))

    elif class_id == 5:  # ciliate: oval body surrounded by cilia
        angle = rng.uniform(-0.4, 0.4)
        body = _soft_mask(_ellipse(x, y, 0.0, 0.0, 0.26, 0.16, angle))
        add(body, 0.35)
        inner = _soft_mask(_ellipse(x, y, 0.02, 0.0, 0.17, 0.09, angle))
        add(inner, 0.15)
        cilia = (0.5 + 0.5 * np.cos(theta * 26 + rng.uniform(0, 2 * math.pi))) ** 5
        ring = np.exp(-((radius - 0.28) ** 2) / 0.006)
        add(ring * cilia, 0.34)
        add(np.exp(-((x + 0.24) ** 2 + (y - 0.02) ** 2) / 0.008), 0.1)

    elif class_id == 6:  # colonial algae: grid of circular colonies
        spacing = rng.uniform(0.24, 0.3)
        phase = rng.uniform(-0.05, 0.05)
        colonies = np.zeros((height, width), dtype=np.float32)
        for gy in (-1, 0, 1):
            for gx in (-1, 0, 1):
                cx = gx * spacing + phase
                cy = gy * spacing + phase
                rr = np.sqrt((x - cx) ** 2 + (y - cy) ** 2)
                colonies += np.exp(-(rr**2) / rng.uniform(0.012, 0.02))
        add(colonies, 0.34)
        add(0.02 * np.cos(x * 35 + y * 7), 0.3)

    elif class_id == 7:  # nauplius: dark oval body with bright eyes and appendages
        body = _soft_mask(_ellipse(x, y, 0.02, 0.06, 0.28, 0.17, rng.uniform(-0.3, 0.3)))
        img -= body * 0.12
        add(body, 0.16)
        add(np.exp(-((x + 0.11) ** 2 + (y + 0.08) ** 2) / 0.0035), 0.55)
        add(np.exp(-((x - 0.08) ** 2 + (y + 0.09) ** 2) / 0.0035), 0.48)
        for side in (-1.0, 1.0):
            leg = np.exp(-((y - 0.17 - side * 0.03 * np.sin(x * 18)) ** 2) / 0.004)
            leg *= x < 0.02
            add(leg, 0.28)
        add(np.exp(-((x + 0.3) ** 2 + (y - 0.22) ** 2) / 0.006), 0.22)

    elif class_id == 8:  # cyanobacteria: long sinusoidal filaments
        for filament in range(int(rng.integers(2, 4))):
            phase_y = rng.uniform(-0.55, 0.55)
            amplitude = rng.uniform(0.06, 0.13)
            frequency = rng.uniform(3.0, 5.5)
            curve = np.exp(
                -((y - phase_y - amplitude * np.sin(frequency * x + filament * 0.7)) ** 2)
                / rng.uniform(0.004, 0.008)
            )
            beads = 0.65 + 0.35 * np.cos(x * 30 + filament)
            add(curve * beads, 0.38)
        add(0.04 * np.sin(x * 5 + y * 3), 0.2)

    else:  # spore: bright central disk with a diffuse halo
        cx = rng.uniform(-0.06, 0.06)
        cy = rng.uniform(-0.06, 0.06)
        rr = np.sqrt((x - cx) ** 2 + (y - cy) ** 2)
        add(np.exp(-(rr**2) / rng.uniform(0.012, 0.02)), 0.65)
        add(np.exp(-((rr - 0.17) ** 2) / 0.003), 0.2)
        add(np.exp(-(rr**2) / 0.28), 0.1)
        add(0.03 * np.cos(theta * 8), 0.03 * (rr < 0.25))

    vignette = 1.0 - 0.12 * np.clip(radius, 0, 1.4) ** 2
    return np.clip(img * vignette, 0.0, 1.0)


def sample_seed(master_seed: int, split: str, class_id: int, index: int) -> int:
    seed_sequence = np.random.SeedSequence(
        [int(master_seed), int(SPLIT_CODES[split]), int(class_id), int(index)]
    )
    return int(seed_sequence.generate_state(1, dtype=np.uint32)[0])


def render_sample(
    dataset: DatasetConfig, split: str, class_id: int, index: int
) -> tuple[np.ndarray, int]:
    dataset.validate()
    seed = sample_seed(dataset.seed, split, class_id, index)
    rng = np.random.default_rng(seed)
    pixels = _render_class(class_id, dataset.image_size, dataset.image_size, rng)
    noise_sigma = rng.uniform(0.025, 0.055)
    pixels = pixels + rng.normal(0.0, noise_sigma, pixels.shape)
    pixels = np.clip(pixels, 0.0, 1.0)
    return (np.round(pixels * 255.0).astype(np.uint8), seed)


def _make_png_info(
    dataset: DatasetConfig, split: str, class_id: int, sample_id: str, seed: int
) -> PngImagePlugin.PngInfo:
    info = PngImagePlugin.PngInfo()
    info.add_text("plankton_dataset_version", dataset.generator_version)
    info.add_text("plankton_seed", str(dataset.seed))
    info.add_text("plankton_split", split)
    info.add_text("plankton_sample_id", sample_id)
    info.add_text("plankton_class_id", str(class_id))
    info.add_text("plankton_class_name", CLASS_NAMES[class_id])
    info.add_text("plankton_sample_seed", str(seed))
    info.add_text("plankton_image_size", str(dataset.image_size))
    return info


def _write_png(path: Path, pixels: np.ndarray, info: PngImagePlugin.PngInfo) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    image = Image.fromarray(pixels, mode="L")
    image.save(path, format="PNG", pnginfo=info, compress_level=6, optimize=False)


def dataset_id_for(
    dataset: DatasetConfig, split: str, samples: Iterable[Sample]
) -> str:
    signature = {
        "config": dataset.to_dict(),
        "split": split,
        "samples": [
            [sample.sample_id, sample.class_id, sample.sha256] for sample in samples
        ],
    }
    return sha256_bytes(canonical_json(signature).encode("utf-8"))


def generate_split(
    dataset: DatasetConfig,
    split: str,
    output_dir: str | Path,
    *,
    force: bool = True,
) -> dict[str, Any]:
    if split not in SPLIT_CODES:
        raise ValueError(f"unknown split: {split}")
    dataset.validate()
    root = Path(output_dir)
    if force and root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True, exist_ok=True)

    per_class = dataset.train_per_class if split == "train" else dataset.val_per_class
    samples: list[Sample] = []
    sample_index = 0
    for class_id in range(dataset.num_classes):
        for index in range(per_class):
            pixels, seed = render_sample(dataset, split, class_id, index)
            sample_id = f"s{dataset.seed}-{split}-c{class_id:02d}-n{index:04d}"
            relative_path = f"images/{sample_index:06d}.png"
            target = root / relative_path
            _write_png(
                target,
                pixels,
                _make_png_info(dataset, split, class_id, sample_id, seed),
            )
            samples.append(
                Sample(
                    index=sample_index,
                    sample_id=sample_id,
                    class_id=class_id,
                    class_name=CLASS_NAMES[class_id],
                    path=relative_path,
                    sha256=sha256_bytes(target.read_bytes()),
                )
            )
            sample_index += 1

    dataset_id = dataset_id_for(dataset, split, samples)
    distribution = {
        CLASS_NAMES[class_id]: sum(1 for sample in samples if sample.class_id == class_id)
        for class_id in range(dataset.num_classes)
    }
    manifest = {
        "dataset_id": dataset_id,
        "config": dataset.to_dict(),
        "split": split,
        "num_samples": len(samples),
        "class_names": CLASS_NAMES[: dataset.num_classes],
        "label_distribution": distribution,
        "image_width": dataset.image_size,
        "image_height": dataset.image_size,
        "image_mode": "L",
        "generator_version": dataset.generator_version,
        "samples": [
            {
                "index": sample.index,
                "sample_id": sample.sample_id,
                "class_id": sample.class_id,
                "class_name": sample.class_name,
                "path": sample.path,
                "sha256": sample.sha256,
            }
            for sample in samples
        ],
    }
    manifest_path = root / "manifest.json"
    write_json(manifest_path, manifest)
    manifest["manifest_path"] = str(manifest_path)
    manifest["manifest_sha256"] = sha256_bytes(manifest_path.read_bytes())
    return manifest


def generate_dataset(
    dataset: DatasetConfig,
    output_dir: str | Path = "artifacts/dataset",
    *,
    force: bool = True,
) -> dict[str, dict[str, Any]]:
    root = Path(output_dir)
    return {
        split: generate_split(dataset, split, root / split, force=force)
        for split in ("train", "val")
    }


def load_manifest(split_dir: str | Path) -> dict[str, Any]:
    with open(Path(split_dir) / "manifest.json", "r", encoding="utf-8") as handle:
        return json.load(handle)


def manifest_samples(manifest: dict[str, Any], split_dir: str | Path) -> list[dict[str, Any]]:
    root = Path(split_dir)
    samples = []
    for item in manifest["samples"]:
        enriched = dict(item)
        enriched["absolute_path"] = str(root / item["path"])
        samples.append(enriched)
    return samples


def load_image_array(path: str | Path) -> np.ndarray:
    with Image.open(path) as image:
        return np.asarray(image.convert("L"), dtype=np.uint8)


def image_paths(manifest: dict[str, Any], split_dir: str | Path) -> list[str]:
    root = Path(split_dir)
    return [str(root / item["path"]) for item in manifest["samples"]]


def read_png_label(path: str | Path) -> dict[str, str]:
    with Image.open(path) as image:
        return {
            key: str(value)
            for key, value in image.info.items()
            if key.startswith("plankton_") and isinstance(value, str)
        }


def describe_manifest(manifest: dict[str, Any]) -> dict[str, Any]:
    return {
        "dataset_id": manifest["dataset_id"],
        "split": manifest["split"],
        "num_samples": manifest["num_samples"],
        "class_names": manifest["class_names"],
        "label_distribution": manifest["label_distribution"],
        "image_size": [manifest["image_width"], manifest["image_height"]],
        "manifest_sha256": manifest.get("manifest_sha256"),
    }
