"""NumPy/Pillow imaging primitives shared by the pyramid, filters and metrics."""

from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image


# ---------------------------------------------------------------------------
# IO
# ---------------------------------------------------------------------------

def load_gray_u8(path: str | Path) -> np.ndarray:
    with Image.open(path) as im:
        return np.asarray(im.convert("L"), dtype=np.uint8)


def save_gray_u8(path: str | Path, arr: np.ndarray) -> None:
    arr = np.clip(np.rint(arr), 0, 255).astype(np.uint8)
    Image.fromarray(arr, mode="L").save(path)


def save_float_view(path: str | Path, arr: np.ndarray, half_range: float | None = None) -> None:
    """Render a signed/float layer as an 8-bit review PNG (mid-gray = 0)."""
    a = np.asarray(arr, dtype=np.float64)
    if half_range is None:
        half_range = float(np.percentile(np.abs(a), 99.0)) or float(np.abs(a).max() or 1.0)
    view = 128.0 + np.clip(a / max(half_range, 1e-12), -1.0, 1.0) * 127.0
    save_gray_u8(path, view)


def save_mask_png(path: str | Path, mask: np.ndarray) -> None:
    Image.fromarray((mask.astype(bool) * 255).astype(np.uint8), mode="L").save(path)


def resize_mask_nearest(mask: np.ndarray, shape: tuple[int, int]) -> np.ndarray:
    """Resize a boolean mask to (H, W) with nearest neighbour."""
    h, w = shape
    img = Image.fromarray((mask.astype(bool) * 255).astype(np.uint8), mode="L")
    return np.asarray(img.resize((w, h), Image.Resampling.NEAREST), dtype=np.uint8) > 127


def sha256_file(path: str | Path) -> str:
    import hashlib

    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_array(arr: np.ndarray) -> str:
    import hashlib

    return hashlib.sha256(np.ascontiguousarray(arr).tobytes()).hexdigest()


# ---------------------------------------------------------------------------
# Filtering / resampling operators
# ---------------------------------------------------------------------------

def gaussian_kernel1d(sigma: float, radius: int | None = None) -> np.ndarray:
    if radius is None:
        radius = int(np.ceil(3.0 * sigma))
    coords = np.arange(-radius, radius + 1, dtype=np.float64)
    kernel = np.exp(-(coords * coords) / (2.0 * sigma * sigma))
    kernel /= kernel.sum()
    return kernel


def _pad_mode(boundary: str) -> str:
    return "edge" if boundary == "edge" else "reflect"


def blur2d(a: np.ndarray, sigma: float, boundary: str = "edge") -> np.ndarray:
    """Separable Gaussian blur via explicit kernel taps (float64)."""
    a = np.asarray(a, dtype=np.float64)
    kernel = gaussian_kernel1d(sigma)
    radius = kernel.size // 2
    mode = _pad_mode(boundary)
    padded = np.pad(a, radius, mode=mode)
    out = np.zeros_like(a)
    h, w = a.shape
    for i, weight in enumerate(kernel):
        out += weight * padded[i:i + h, radius:radius + w]
    padded = np.pad(out, radius, mode=mode)
    blurred = np.zeros_like(out)
    for i, weight in enumerate(kernel):
        blurred += weight * padded[radius:radius + h, i:i + w]
    return blurred


def downsample_decimate(
    a: np.ndarray,
    scale: int,
    sigma: float,
    boundary: str = "edge",
) -> np.ndarray:
    """Gaussian pre-filter then stride-`scale` decimation at indices j*scale."""
    blurred = blur2d(a, sigma=sigma, boundary=boundary)
    h, w = blurred.shape
    ih = np.minimum(np.arange((h + scale - 1) // scale) * scale, h - 1)
    iw = np.minimum(np.arange((w + scale - 1) // scale) * scale, w - 1)
    return np.ascontiguousarray(blurred[np.ix_(ih, iw)])


def upsample_bilinear(a: np.ndarray, out_shape: tuple[int, int], boundary: str = "edge") -> np.ndarray:
    """Bilinear expand mapping fine coordinate j -> coarse coordinate j/scale."""
    h_out, w_out = out_shape
    h_in, w_in = a.shape
    scale_h = h_out / h_in
    scale_w = w_out / w_in

    def axis_interp(values: np.ndarray, n_out: int, n_in: int, scale: float, axis: int) -> np.ndarray:
        coords = np.arange(n_out, dtype=np.float64) / scale
        i0 = np.floor(coords).astype(np.int64)
        frac = coords - i0
        i1 = np.minimum(i0 + 1, n_in - 1)
        i0 = np.minimum(i0, n_in - 1)
        if axis == 0:
            v0 = values[i0, :]
            v1 = values[i1, :]
            f = frac[:, None]
        else:
            v0 = values[:, i0]
            v1 = values[:, i1]
            f = frac[None, :]
        return (1.0 - f) * v0 + f * v1

    expanded = axis_interp(a, h_out, h_in, scale_h, axis=0)
    expanded = axis_interp(expanded, w_out, w_in, scale_w, axis=1)
    if boundary == "reflect":
        # Bilinear clamp already replicates edge samples; reflect is accepted as
        # an alias of edge replication for the coordinate-mapped expand.
        pass
    return np.ascontiguousarray(expanded)


def sobel_magnitude(a: np.ndarray, boundary: str = "edge") -> np.ndarray:
    a = np.asarray(a, dtype=np.float64)
    p = np.pad(a, 1, mode=_pad_mode(boundary))
    gx = (
        (-p[:-2, :-2] + p[:-2, 2:])
        + 2.0 * (-p[1:-1, :-2] + p[1:-1, 2:])
        + (-p[2:, :-2] + p[2:, 2:])
    )
    gy = (
        (-p[:-2, :-2] - 2.0 * p[:-2, 1:-1] - p[:-2, 2:])
        + (p[2:, :-2] + 2.0 * p[2:, 1:-1] + p[2:, 2:])
    )
    return np.hypot(gx, gy)


def local_mean_var(a: np.ndarray, window: int) -> tuple[np.ndarray, np.ndarray]:
    """Uniform-window local mean and variance via integral images."""
    if window < 3 or window % 2 == 0:
        raise ValueError("window must be odd and >= 3")
    r = window // 2
    padded = np.pad(np.asarray(a, dtype=np.float64), r, mode="edge")
    integral = np.pad(padded.cumsum(axis=0).cumsum(axis=1), ((1, 0), (1, 0)), mode="constant")
    integral_sq = np.pad((padded * padded).cumsum(axis=0).cumsum(axis=1), ((1, 0), (1, 0)), mode="constant")
    h, w = a.shape
    ys = np.arange(h, dtype=np.int64)[:, None]
    xs = np.arange(w, dtype=np.int64)[None, :]
    y_top = ys
    y_bot = ys + 2 * r + 1
    x_left = xs
    x_right = xs + 2 * r + 1

    def window_sum(ii: np.ndarray) -> np.ndarray:
        return (ii[y_bot, x_right] - ii[y_top, x_right]
                - ii[y_bot, x_left] + ii[y_top, x_left])

    count = float(window * window)
    mean = window_sum(integral) / count
    mean_sq = window_sum(integral_sq) / count
    var = np.maximum(mean_sq - mean * mean, 0.0)
    return mean, var


def dilate_mask(mask: np.ndarray, radius: int) -> np.ndarray:
    if radius <= 0:
        return mask.astype(bool)
    out = mask.astype(bool).copy()
    for dy in range(-radius, radius + 1):
        for dx in range(-radius, radius + 1):
            shifted = np.zeros_like(out)
            ys_src0 = max(0, -dy)
            ys_src1 = min(out.shape[0], out.shape[0] - dy)
            ys_dst0 = max(0, dy)
            ys_dst1 = ys_dst0 + (ys_src1 - ys_src0)
            xs_src0 = max(0, -dx)
            xs_src1 = min(out.shape[1], out.shape[1] - dx)
            xs_dst0 = max(0, dx)
            xs_dst1 = xs_dst0 + (xs_src1 - xs_src0)
            if ys_src1 > ys_src0 and xs_src1 > xs_src0:
                shifted[ys_dst0:ys_dst1, xs_dst0:xs_dst1] = out[ys_src0:ys_src1, xs_src0:xs_src1]
            out = out | shifted
    return out


# ---------------------------------------------------------------------------
# Pixel diff + connected-region localization
# ---------------------------------------------------------------------------

@dataclass
class DiffReport:
    count: int
    total: int
    max_abs_diff: int
    mean_abs_diff: float
    pixels_csv: str | None
    regions: list[dict]
    regions_total: int = 0

    def to_dict(self) -> dict:
        return {
            "differing_pixels": self.count,
            "total_pixels": self.total,
            "diff_fraction": self.count / max(self.total, 1),
            "max_abs_diff": self.max_abs_diff,
            "mean_abs_diff": self.mean_abs_diff,
            "pixels_csv": self.pixels_csv,
            "regions_total": self.regions_total,
            "regions": self.regions,
        }


def pixel_diff(a: np.ndarray, b: np.ndarray, csv_path: str | Path | None = None,
               min_region_area: int = 1, group_dilate: int = 0,
               max_regions: int | None = 50) -> DiffReport:
    a = np.asarray(a)
    b = np.asarray(b)
    if a.shape != b.shape:
        raise ValueError(f"shape mismatch: {a.shape} vs {b.shape}")
    diff = a.astype(np.int64) - b.astype(np.int64)
    mask = diff != 0
    ys, xs = np.nonzero(mask)
    count = int(mask.sum())
    abs_diff = np.abs(diff)
    max_abs = int(abs_diff.max()) if count else 0
    mean_abs = float(abs_diff[mask].mean()) if count else 0.0

    csv_name = None
    if csv_path is not None:
        csv_path = Path(csv_path)
        csv_path.parent.mkdir(parents=True, exist_ok=True)
        with open(csv_path, "w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(["x", "y", "old_value", "new_value", "abs_delta"])
            for y, x in zip(ys.tolist(), xs.tolist()):
                writer.writerow([int(x), int(y), int(b[y, x]), int(a[y, x]), int(abs_diff[y, x])])
        csv_name = str(csv_path)

    if not count:
        regions: list[dict] = []
        regions_total = 0
    elif group_dilate > 0:
        all_regions = localize_change_regions(mask, dilate_radius=group_dilate)
        regions_total = len(all_regions)
        regions = all_regions[:max_regions] if max_regions else all_regions
    else:
        all_regions = localize_regions(mask, min_area=min_region_area)
        regions_total = len(all_regions)
        regions = all_regions[:max_regions] if max_regions else all_regions
    return DiffReport(
        count=count,
        total=int(mask.size),
        max_abs_diff=max_abs,
        mean_abs_diff=mean_abs,
        pixels_csv=csv_name,
        regions=regions,
        regions_total=regions_total,
    )


def _label_components(mask: np.ndarray) -> tuple[np.ndarray, list[list[tuple[int, int]]]]:
    h, w = mask.shape
    labels = np.full((h, w), -1, dtype=np.int32)
    components: list[list[tuple[int, int]]] = []
    next_label = 0
    for sy in range(h):
        for sx in range(w):
            if not mask[sy, sx] or labels[sy, sx] != -1:
                continue
            stack = [(sy, sx)]
            labels[sy, sx] = next_label
            coords: list[tuple[int, int]] = []
            while stack:
                y, x = stack.pop()
                coords.append((y, x))
                for ny, nx in ((y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1)):
                    if 0 <= ny < h and 0 <= nx < w and mask[ny, nx] and labels[ny, nx] == -1:
                        labels[ny, nx] = next_label
                        stack.append((ny, nx))
            components.append(coords)
            next_label += 1
    return labels, components


def localize_regions(mask: np.ndarray, min_area: int = 1) -> list[dict]:
    """4-connected components with bounding boxes / centroids (pure NumPy+Python)."""
    _labels, components = _label_components(mask.astype(bool))
    regions: list[dict] = []
    for label, coords in enumerate(components):
        area = len(coords)
        if area < min_area:
            continue
        arr = np.asarray(coords)
        y0, x0 = int(arr[:, 0].min()), int(arr[:, 1].min())
        y1, x1 = int(arr[:, 0].max()), int(arr[:, 1].max())
        regions.append({
            "region_id": len(regions) + 1,
            "label": int(label),
            "area_pixels": int(area),
            "bbox": {"x0": x0, "y0": y0, "x1": x1, "y1": y1,
                     "width": x1 - x0 + 1, "height": y1 - y0 + 1},
            "centroid": {"x": float(arr[:, 1].mean()), "y": float(arr[:, 0].mean())},
        })
    regions.sort(key=lambda r: r["area_pixels"], reverse=True)
    for new_id, region in enumerate(regions, start=1):
        region["region_id"] = new_id
    return regions


def localize_change_regions(mask: np.ndarray, dilate_radius: int = 4,
                           magnitude: np.ndarray | None = None) -> list[dict]:
    """Group nearby changed pixels (via dilation) into semantic change regions.

    Each region reports the grouped bounding box and the exact raw diff-pixel
    count inside the grouped component.
    """
    mask = mask.astype(bool)
    grouped = dilate_mask(mask, dilate_radius) if dilate_radius > 0 else mask
    labels, components = _label_components(grouped)
    regions: list[dict] = []
    for label, coords in enumerate(components):
        arr = np.asarray(coords)
        y0, x0 = int(arr[:, 0].min()), int(arr[:, 1].min())
        y1, x1 = int(arr[:, 0].max()), int(arr[:, 1].max())
        raw_count = int(np.count_nonzero(mask & (labels == label)))
        if raw_count == 0:
            continue
        raw_coords = np.argwhere(mask & (labels == label))
        entry = {
            "region_id": 0,
            "label": int(label),
            "area_pixels": raw_count,
            "grouped_component_pixels": int(len(coords)),
            "dilate_radius": int(dilate_radius),
            "bbox": {"x0": x0, "y0": y0, "x1": x1, "y1": y1,
                     "width": x1 - x0 + 1, "height": y1 - y0 + 1},
            "centroid": {"x": float(raw_coords[:, 1].mean()),
                         "y": float(raw_coords[:, 0].mean())},
        }
        if magnitude is not None and raw_coords.size:
            entry["mean_abs_delta"] = float(
                magnitude[raw_coords[:, 0], raw_coords[:, 1]].mean())
            entry["max_abs_delta"] = int(
                magnitude[raw_coords[:, 0], raw_coords[:, 1]].max())
        regions.append(entry)
    regions.sort(key=lambda r: r["area_pixels"], reverse=True)
    for new_id, region in enumerate(regions, start=1):
        region["region_id"] = new_id
    return regions


def significant_change_regions(old_u8: np.ndarray, new_u8: np.ndarray,
                               threshold: int = 8, dilate_radius: int = 2,
                               max_regions: int = 30) -> dict:
    """Localize pixels with a meaningful integer change into semantic regions."""
    delta = new_u8.astype(np.int16) - old_u8.astype(np.int16)
    magnitude = np.abs(delta).astype(np.int32)
    sig_mask = magnitude >= int(threshold)
    regions = localize_change_regions(sig_mask, dilate_radius=dilate_radius,
                                      magnitude=magnitude)
    return {
        "threshold": int(threshold),
        "significant_pixels": int(sig_mask.sum()),
        "regions_total": len(regions),
        "regions": regions[:max_regions],
        "max_abs_delta": int(magnitude.max()),
        "mean_abs_delta_all": float(magnitude.mean()),
        "sig_mask": sig_mask,
        "magnitude": magnitude,
    }


def draw_diff_overlay(base_u8: np.ndarray, diff_mask: np.ndarray, regions: list[dict],
                      path: str | Path, max_boxes: int = 12) -> None:
    """Render a review overlay: blended red change tint + yellow region boxes."""
    base_rgb = np.dstack([base_u8, base_u8, base_u8]).astype(np.float64)
    tint = base_rgb.copy()
    tint[diff_mask.astype(bool)] = (255.0, 70.0, 70.0)
    rgb = np.clip(0.62 * base_rgb + 0.38 * tint, 0, 255).astype(np.uint8)
    img = Image.fromarray(rgb, mode="RGB")
    from PIL import ImageDraw

    draw = ImageDraw.Draw(img)
    for region in regions[:max_boxes]:
        b = region["bbox"]
        draw.rectangle([b["x0"], b["y0"], b["x1"], b["y1"]], outline=(255, 220, 0), width=2)
        draw.text((b["x0"] + 2, max(0, b["y0"] - 12)),
                  f"R{region['region_id']}:{region['area_pixels']}px",
                  fill=(255, 235, 120))
    img.save(path)
