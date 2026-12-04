"""Local image I/O with explicit per-channel bit-depth handling.

Only NumPy and Pillow are used.  Internally every image is a float64 array
in the linear working range [0, 1]; the declared channel bit depth (8 or 16)
is preserved alongside the data so the internal image model never loses the
provenance of the source encoding.

Pillow 13 exposes no multi-channel 16-bit image mode (only single-channel
``I;16``).  16-bit color images are therefore stored as an 8-bit preview PNG
plus one ``I;16`` PNG per channel under a sibling ``<stem>.channels/`` folder.
The preview keeps the sample human-browsable while the channel files preserve
full declared precision; :func:`load_rgb` reassembles them transparently.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import numpy as np
from PIL import Image

from .errors import E_FORMAT, E_STORAGE, StudioError

SUPPORTED_BITDEPTHS = (8, 16)


def _max_value(bit_depth: int) -> int:
    if bit_depth not in SUPPORTED_BITDEPTHS:
        raise StudioError(E_FORMAT, f"unsupported bit depth {bit_depth}")
    return (1 << bit_depth) - 1


def detect_bit_depth(path: str | Path) -> int:
    """Return the bit depth declared inside an on-disk PNG."""
    path = Path(path)
    try:
        with Image.open(path) as im:
            mode = im.mode
            dtype = np.asarray(im).dtype
    except FileNotFoundError:
        raise StudioError(E_STORAGE, f"image not found: {path}", [str(path)])
    if mode not in ("RGB", "RGBA", "L", "I;16", "I"):
        raise StudioError(E_FORMAT, f"unsupported image mode {mode}", [str(path)])
    if (path.parent / f"{path.stem}.channels").is_dir():
        return 16
    return 16 if dtype == np.uint16 else 8


def load_rgb(path: str | Path, expected_bit_depth: int | None = None) -> tuple[np.ndarray, int]:
    """Load an RGB(A) PNG and return (float array HxWx3 in [0,1], bit depth)."""
    path = Path(path)
    if not path.exists():
        raise StudioError(E_STORAGE, f"image not found: {path}", [str(path)])
    bit_depth = detect_bit_depth(path)
    if expected_bit_depth is not None and bit_depth != expected_bit_depth:
        raise StudioError(
            E_FORMAT,
            f"declared bit depth {expected_bit_depth} != file bit depth {bit_depth}",
            [str(path)],
        )
    channel_dir = path.parent / f"{path.stem}.channels"
    if bit_depth == 16 and channel_dir.is_dir():
        channels = []
        for name in ("r.png", "g.png", "b.png"):
            with Image.open(channel_dir / name) as ch:
                channels.append(np.asarray(ch).astype(np.float64))
        arr = np.dstack(channels)
    else:
        with Image.open(path) as im:
            arr = np.asarray(im)
        if arr.ndim == 2:
            arr = np.repeat(arr[:, :, None], 3, axis=2)
        arr = arr[:, :, :3]
    arr = arr.astype(np.float64) / _max_value(bit_depth)
    return np.clip(arr, 0.0, 1.0), bit_depth


def load_mask(path: str | Path) -> np.ndarray:
    """Load a silhouette mask as a boolean HxW array."""
    path = Path(path)
    if not path.exists():
        raise StudioError(E_STORAGE, f"mask not found: {path}", [str(path)])
    with Image.open(path) as im:
        arr = np.asarray(im.convert("L"))
    return arr > 127


def save_rgb(path: str | Path, rgb: np.ndarray, bit_depth: int = 8) -> None:
    """Save an HxWx3 float [0,1] array as an RGB PNG at the given bit depth."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    quant = np.rint(np.clip(rgb, 0.0, 1.0) * _max_value(bit_depth))
    if bit_depth == 16:
        preview = (np.clip(rgb, 0.0, 1.0) * 255.0).astype(np.uint8)
        Image.fromarray(preview, mode="RGB").save(path, format="PNG")
        channel_dir = path.parent / f"{path.stem}.channels"
        channel_dir.mkdir(parents=True, exist_ok=True)
        for idx, name in enumerate(("r.png", "g.png", "b.png")):
            Image.fromarray(quant[:, :, idx].astype(np.uint16)).save(
                channel_dir / name, format="PNG"
            )
        return
    img = Image.fromarray(quant.astype(np.uint8), mode="RGB")
    img.save(path, format="PNG")


def save_rgba(path: str | Path, rgb: np.ndarray, alpha: np.ndarray, bit_depth: int = 8) -> None:
    """Save a straight (non-premultiplied) RGBA layer.

    ``rgb`` is the transmission color HxWx3 and ``alpha`` the HxW coverage in
    [0, 1]; both are quantized to the requested bit depth.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    maxv = _max_value(bit_depth)
    rgbq = np.rint(np.clip(rgb, 0.0, 1.0) * maxv)
    aq = np.rint(np.clip(alpha, 0.0, 1.0) * maxv)
    if bit_depth == 16:
        preview_rgb = (np.clip(rgb, 0.0, 1.0) * 255.0).astype(np.uint8)
        preview_a = (np.clip(alpha, 0.0, 1.0) * 255.0).astype(np.uint8)
        Image.fromarray(np.dstack([preview_rgb, preview_a]), mode="RGBA").save(
            path, format="PNG"
        )
        channel_dir = path.parent / f"{path.stem}.channels"
        channel_dir.mkdir(parents=True, exist_ok=True)
        for name, plane in (
            ("r.png", rgbq[:, :, 0]),
            ("g.png", rgbq[:, :, 1]),
            ("b.png", rgbq[:, :, 2]),
            ("a.png", aq),
        ):
            Image.fromarray(plane.astype(np.uint16)).save(channel_dir / name, format="PNG")
        return
    stacked = np.dstack([rgbq, aq]).astype(np.uint8)
    Image.fromarray(stacked, mode="RGBA").save(path, format="PNG")


def load_rgba(path: str | Path) -> tuple[np.ndarray, np.ndarray, int]:
    """Load a straight-alpha layer back as (rgb float, alpha float, bit depth)."""
    path = Path(path)
    bit_depth = detect_bit_depth(path)
    channel_dir = path.parent / f"{path.stem}.channels"
    if bit_depth == 16 and channel_dir.is_dir():
        planes = {}
        for name in ("r", "g", "b", "a"):
            with Image.open(channel_dir / f"{name}.png") as ch:
                planes[name] = np.asarray(ch).astype(np.float64)
        maxv = _max_value(16)
        rgb = np.dstack([planes["r"], planes["g"], planes["b"]]) / maxv
        return np.clip(rgb, 0, 1), np.clip(planes["a"] / maxv, 0, 1), 16
    with Image.open(path) as im:
        arr = np.asarray(im.convert("RGBA")).astype(np.float64)
    return (
        np.clip(arr[:, :, :3] / 255.0, 0, 1),
        np.clip(arr[:, :, 3] / 255.0, 0, 1),
        8,
    )


def save_gray(path: str | Path, gray: np.ndarray, bit_depth: int = 16) -> None:
    """Save a single-channel float [0,1] map (alpha / residual heat)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    quant = np.rint(np.clip(gray, 0.0, 1.0) * _max_value(bit_depth))
    if bit_depth == 16:
        img = Image.fromarray(quant.astype(np.uint16))
    else:
        img = Image.fromarray(quant.astype(np.uint8), mode="L")
    img.save(path, format="PNG")


def save_mask(path: str | Path, mask: np.ndarray) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray((mask.astype(bool) * 255).astype(np.uint8), mode="L").save(path, format="PNG")


def sha256_file(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()
