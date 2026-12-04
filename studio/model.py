"""Unified internal image model and sample loading / validation.

A sample on disk (under a fixed local layout) contains::

    <sample_dir>/
        label.json          # catalog labels, tint anchors, bit-depth claims
        capture.png         # photographed product over the shooting background
        background.png      # known shooting background plate (solid or gradient)
        mask.png            # product outer silhouette (binary)
        truth/              # generator-only ground truth (alpha, transmission)

Validation failures raise :class:`StudioError` with code ``E_INPUT`` and a
list of conflict locations naming the offending field / file.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .errors import E_INPUT, StudioError
from .imageio import load_mask, load_rgb


@dataclass
class CatalogLabel:
    sample_id: str
    product: str
    version: str
    background_type: str               # "solid" | "gradient"
    bit_depth: int                     # declared per-channel bit depth
    tint_anchors: list[list[float]]    # per-object anchor color(s), 3 channels
    catalog_backgrounds: list[list[float]]
    defect_hints: list[str] = field(default_factory=list)


@dataclass
class SampleModel:
    sample_dir: Path
    label: CatalogLabel
    capture: np.ndarray                # HxWx3 float [0,1]
    background: np.ndarray             # HxWx3 float [0,1]
    mask: np.ndarray                   # HxW bool, outer silhouette
    bit_depth: int
    truth_alpha: np.ndarray | None = None
    truth_transmission: np.ndarray | None = None
    truth_residual: np.ndarray | None = None

    @property
    def height(self) -> int:
        return self.capture.shape[0]

    @property
    def width(self) -> int:
        return self.capture.shape[1]


def load_label(sample_dir: str | Path) -> CatalogLabel:
    sample_dir = Path(sample_dir)
    label_path = sample_dir / "label.json"
    if not label_path.exists():
        raise StudioError(E_INPUT, "catalog label missing", [str(label_path)])
    with open(label_path, "r", encoding="utf-8") as fh:
        raw = json.load(fh)
    required = [
        "sample_id",
        "product",
        "version",
        "background_type",
        "bit_depth",
        "tint_anchors",
        "catalog_backgrounds",
    ]
    missing = [f"label.json:{k}" for k in required if k not in raw]
    if missing:
        raise StudioError(E_INPUT, "catalog label missing required fields", missing)
    if raw["background_type"] not in ("solid", "gradient"):
        raise StudioError(
            E_INPUT,
            f"unknown background_type {raw['background_type']!r}",
            ["label.json:background_type"],
        )
    if int(raw["bit_depth"]) not in (8, 16):
        raise StudioError(E_INPUT, "bit_depth must be 8 or 16", ["label.json:bit_depth"])
    anchors = np.asarray(raw["tint_anchors"], dtype=np.float64)
    if anchors.size == 0 or anchors.shape[1] != 3:
        raise StudioError(E_INPUT, "tint_anchors must contain RGB triples", ["label.json:tint_anchors"])
    catalog = np.asarray(raw["catalog_backgrounds"], dtype=np.float64)
    if catalog.size == 0 or catalog.shape[1] != 3:
        raise StudioError(
            E_INPUT,
            "catalog_backgrounds must contain RGB triples",
            ["label.json:catalog_backgrounds"],
        )
    for name, arr in (("tint_anchors", anchors), ("catalog_backgrounds", catalog)):
        if np.any(arr < 0.0) or np.any(arr > 1.0):
            raise StudioError(E_INPUT, f"{name} must lie in [0,1]", [f"label.json:{name}"])
    return CatalogLabel(
        sample_id=str(raw["sample_id"]),
        product=str(raw["product"]),
        version=str(raw["version"]),
        background_type=str(raw["background_type"]),
        bit_depth=int(raw["bit_depth"]),
        tint_anchors=anchors.tolist(),
        catalog_backgrounds=catalog.tolist(),
        defect_hints=list(raw.get("defect_hints", [])),
    )


def load_sample(sample_dir: str | Path) -> SampleModel:
    """Load and cross-validate every input of one sample."""
    sample_dir = Path(sample_dir)
    label = load_label(sample_dir)
    conflicts: list[str] = []

    capture_path = sample_dir / "capture.png"
    background_path = sample_dir / "background.png"
    mask_path = sample_dir / "mask.png"
    for p in (capture_path, background_path, mask_path):
        if not p.exists():
            conflicts.append(str(p))
    if conflicts:
        raise StudioError(E_INPUT, "required sample input missing", conflicts)

    capture, capture_bd = load_rgb(capture_path, expected_bit_depth=label.bit_depth)
    background, bg_bd = load_rgb(background_path)
    if bg_bd != capture_bd:
        conflicts.append(
            f"background.png bit depth {bg_bd} != capture.png bit depth {capture_bd}"
        )
    mask = load_mask(mask_path)

    if capture.shape[:2] != background.shape[:2]:
        conflicts.append(
            f"background.png size {background.shape[:2]} != capture.png size {capture.shape[:2]}"
        )
    if capture.shape[:2] != mask.shape[:2]:
        conflicts.append(
            f"mask.png size {mask.shape[:2]} != capture.png size {capture.shape[:2]}"
        )
    if conflicts:
        raise StudioError(E_INPUT, "sample geometry / encoding conflict", conflicts)

    model = SampleModel(
        sample_dir=sample_dir,
        label=label,
        capture=capture,
        background=background,
        mask=mask,
        bit_depth=capture_bd,
    )

    truth_dir = sample_dir / "truth"
    if truth_dir.exists():
        ta = truth_dir / "alpha.png"
        tt = truth_dir / "transmission.png"
        tr = truth_dir / "residual.png"
        if ta.exists():
            model.truth_alpha = load_rgb(ta)[0][:, :, 0]
        if tt.exists():
            model.truth_transmission = load_rgb(tt)[0]
        if tr.exists():
            model.truth_residual = load_rgb(tr)[0][:, :, 0]
    return model
