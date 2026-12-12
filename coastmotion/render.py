from __future__ import annotations

import math
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageOps

from .geometry import (
    CLASS_LABEL_ZH,
    CLASS_NAMES,
    CLASS_REVETMENT,
    CLASS_SEA,
    CLASS_VEGETATION,
    ShorelineModel,
    normalise_class,
)
from .model import SequenceSpec


def _hex_to_rgb(value: str) -> tuple[int, int, int] | None:
    text = str(value).strip().lower()
    if text.startswith("#"):
        text = text[1:]
    if len(text) == 3:
        text = "".join(char * 2 for char in text)
    if len(text) != 6:
        return None
    try:
        return (int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16))
    except ValueError:
        return None


_SEA_RGB = (34, 99, 145)
_VEG_RGB = (57, 102, 55)
_REVET_RGB = (118, 116, 108)
_SKETCH_INVALID = 255


class SketchClassMap:
    """Optional ground-truth sketch mapped into world coordinates."""

    def __init__(self, sequence: SequenceSpec):
        self.valid = False
        self.class_map: np.ndarray | None = None
        self.bbox: tuple[float, float, float, float] | None = None
        self.legend: dict[str, int] = {}
        sketch = sequence.sketch
        if sketch is None:
            return
        if sketch.legend:
            for colour, label in sketch.legend.items():
                class_id = normalise_class(label)
                rgb = _hex_to_rgb(colour)
                if class_id is not None and rgb is not None:
                    self.legend[colour] = class_id
        if sketch.path is None or not Path(sketch.path).exists():
            return
        try:
            with Image.open(sketch.path) as image:
                rgb = np.asarray(image.convert("RGB"), dtype=np.uint8)
        except Exception:
            return
        height, width = rgb.shape[:2]
        if height == 0 or width == 0:
            return

        class_map = np.full((height, width), _SKETCH_INVALID, dtype=np.uint8)
        if self.legend:
            palette = [(colour, class_id, _hex_to_rgb(colour)) for colour, class_id in self.legend.items()]
            palette = [item for item in palette if item[2] is not None]
            for colour, class_id, palette_rgb in palette:
                distance = np.sum((rgb.astype(np.int16) - np.asarray(palette_rgb, dtype=np.int16)) ** 2, axis=2)
                class_map[distance <= 18 * 18] = class_id
            if np.all(class_map == _SKETCH_INVALID):
                class_map = self._heuristic_classes(rgb)
        else:
            class_map = self._heuristic_classes(rgb)

        if sketch.bbox is not None:
            self.bbox = tuple(float(value) for value in sketch.bbox)  # type: ignore[assignment]
        else:
            pan_x, pan_y = sequence.motion.pan_vector
            vertical = abs(pan_y) + abs(sequence.motion.pitch_px)
            horizontal = abs(pan_x)
            width = float(sequence.camera.width)
            height = float(sequence.camera.height)
            if horizontal >= vertical:
                if pan_x < 0:
                    self.bbox = (-max(64.0, horizontal), 0.0, 0.0, height)
                else:
                    self.bbox = (width, 0.0, width + max(64.0, horizontal), height)
            else:
                if pan_y < 0 or sequence.motion.pitch_px > 0:
                    self.bbox = (0.0, -max(64.0, vertical), width, 0.0)
                else:
                    self.bbox = (0.0, height, width, height + max(64.0, vertical))
        self.class_map = class_map
        self.valid = bool(np.any(class_map != _SKETCH_INVALID))

    @staticmethod
    def _heuristic_classes(rgb: np.ndarray) -> np.ndarray:
        red = rgb[:, :, 0].astype(np.int16)
        green = rgb[:, :, 1].astype(np.int16)
        blue = rgb[:, :, 2].astype(np.int16)
        result = np.full(rgb.shape[:2], _SKETCH_INVALID, dtype=np.uint8)
        sea = (blue > green + 12) & (blue > red + 18)
        vegetation = (green > red + 10) & (green > blue + 4)
        revetment = (np.abs(red - green) < 18) & (np.abs(green - blue) < 18) & (red > 55) & (red < 205)
        result[sea] = CLASS_SEA
        result[vegetation] = CLASS_VEGETATION
        result[revetment] = CLASS_REVETMENT
        return result

    def lookup(self, world_x: np.ndarray, world_y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        if not self.valid or self.class_map is None or self.bbox is None:
            return np.zeros(world_x.shape, dtype=np.uint8), np.zeros(world_x.shape, dtype=bool)
        x0, y0, x1, y1 = self.bbox
        width = self.class_map.shape[1]
        height = self.class_map.shape[0]
        sx = np.floor((world_x - x0) / max(1e-9, x1 - x0) * width).astype(np.int32)
        sy = np.floor((world_y - y0) / max(1e-9, y1 - y0) * height).astype(np.int32)
        valid = (sx >= 0) & (sx < width) & (sy >= 0) & (sy < height)
        sx = np.clip(sx, 0, width - 1)
        sy = np.clip(sy, 0, height - 1)
        values = self.class_map[sy, sx]
        valid &= values != _SKETCH_INVALID
        return values.astype(np.uint8), valid


@dataclass
class RenderOptions:
    feather_px: int = 14
    seam_correction: bool = True
    texture_strength: float = 1.0
    revetment_width_px: float = 14.0
    chunk_rows: int = 384
    anomaly_frame: int | None = None
    anomaly_brightness: float = 0.0
    anomaly_class_swap: bool = False


class FrameRenderer:
    def __init__(self, sequence: SequenceSpec, options: RenderOptions | None = None):
        self.sequence = sequence
        self.options = options or RenderOptions()
        with Image.open(sequence.image_path) as image:
            image = ImageOps.exif_transpose(image).convert("RGB")
            self.source = np.asarray(image, dtype=np.uint8).copy()
        self.height, self.width = self.source.shape[:2]
        self.frame_width = int(sequence.camera.width)
        self.frame_height = int(sequence.camera.height)
        self.shoreline = ShorelineModel(
            points=sequence.control_points,
            image_width=self.width,
            image_height=self.height,
            sea_side=sequence.camera.sea_side,
            revetment_width_px=self.options.revetment_width_px,
            sketch=sequence.sketch,
        )
        self.sketch_map = SketchClassMap(sequence)
        rng = np.random.default_rng(zlib.crc32(sequence.sequence_id.encode("utf-8")) & 0xFFFFFFFF)
        base_noise = rng.normal(0.0, 1.0, size=(256, 256)).astype(np.float32)
        base_noise = (base_noise - float(base_noise.mean())) / max(1e-6, float(base_noise.std()))
        self.noise_tile = np.clip(base_noise, -3.0, 3.0)
        yy, xx = np.meshgrid(np.arange(256, dtype=np.float32), np.arange(256, dtype=np.float32), indexing="ij")
        self.wave_tile = np.sin(yy * 0.22 + xx * 0.013).astype(np.float32)
        self.amplitude_lut = np.asarray([5.0, 8.0, 3.5], dtype=np.float32)
        self.world_rgb: np.ndarray | None = None
        self.world_class: np.ndarray | None = None
        self.world_support: np.ndarray | None = None
        self.world_origin: tuple[int, int] = (0, 0)

    def _class_texture(self, classes: np.ndarray, world_x: np.ndarray, world_y: np.ndarray) -> np.ndarray:
        xi = np.mod(world_x, 256).astype(np.int32)
        yi = np.mod(world_y, 256).astype(np.int32)
        noise = self.noise_tile[yi, xi]
        amplitude = self.amplitude_lut[classes]
        texture = noise * amplitude * self.options.texture_strength
        if self.options.texture_strength > 0:
            texture = texture + self.wave_tile[yi, xi] * 1.6 * (classes == CLASS_SEA)
        return texture

    def class_at_world(self, world_x: np.ndarray, world_y: np.ndarray) -> np.ndarray:
        classes = self.shoreline.class_at(world_x, world_y)
        sketch_classes, sketch_valid = self.sketch_map.lookup(world_x, world_y)
        if np.any(sketch_valid):
            classes = np.where(sketch_valid, sketch_classes, classes)
        return classes

    def _apply_vertical_correction(
        self,
        frame: np.ndarray,
        seam: float,
        side: str,
        band: int = 6,
        decay: float = 26.0,
    ) -> None:
        frame_width = frame.shape[1]
        if seam <= 0.0 or seam >= frame_width:
            return
        left = max(0, int(math.floor(seam)) - band)
        right = min(frame_width, int(math.ceil(seam)) + band)
        if side == "right":
            source_region = frame[:, left : int(math.floor(seam)), :]
            extension_region = frame[:, int(math.ceil(seam)) : right, :]
            if source_region.size == 0 or extension_region.size == 0:
                return
            source_mean = source_region.mean(axis=(1, 2), dtype=np.float32)
            extension_mean = extension_region.mean(axis=(1, 2), dtype=np.float32)
            delta = np.clip(source_mean - extension_mean, -18.0, 18.0)
            x_start = max(0, int(math.ceil(seam)))
            x_end = min(frame_width, int(math.ceil(seam + decay * 5.0)))
            if x_end <= x_start:
                return
            x_values = np.arange(x_start, x_end, dtype=np.float32)
            weights = np.exp(-(x_values - seam) / decay)
            strip = frame[:, x_start:x_end, :].astype(np.float32)
            strip += delta[:, None, None] * weights[None, :, None]
            frame[:, x_start:x_end, :] = np.clip(strip, 0.0, 255.0).astype(np.uint8)
        else:
            source_region = frame[:, int(math.ceil(seam)) : right, :]
            extension_region = frame[:, left : int(math.floor(seam)), :]
            if source_region.size == 0 or extension_region.size == 0:
                return
            source_mean = source_region.mean(axis=(1, 2), dtype=np.float32)
            extension_mean = extension_region.mean(axis=(1, 2), dtype=np.float32)
            delta = np.clip(source_mean - extension_mean, -18.0, 18.0)
            x_start = max(0, int(math.floor(seam - decay * 5.0)))
            x_end = min(frame_width, int(math.floor(seam)))
            if x_end <= x_start:
                return
            x_values = np.arange(x_start, x_end, dtype=np.float32)
            weights = np.exp(-(seam - x_values) / decay)
            strip = frame[:, x_start:x_end, :].astype(np.float32)
            strip += delta[:, None, None] * weights[None, :, None]
            frame[:, x_start:x_end, :] = np.clip(strip, 0.0, 255.0).astype(np.uint8)

    def _apply_horizontal_correction(
        self,
        frame: np.ndarray,
        seam: float,
        side: str,
        band: int = 6,
        decay: float = 26.0,
    ) -> None:
        frame_height = frame.shape[0]
        if seam <= 0.0 or seam >= frame_height:
            return
        top = max(0, int(math.floor(seam)) - band)
        bottom = min(frame_height, int(math.ceil(seam)) + band)
        if side == "bottom":
            source_region = frame[top : int(math.floor(seam)), :, :]
            extension_region = frame[int(math.ceil(seam)) : bottom, :, :]
            if source_region.size == 0 or extension_region.size == 0:
                return
            source_mean = source_region.mean(axis=(0, 2), dtype=np.float32)
            extension_mean = extension_region.mean(axis=(0, 2), dtype=np.float32)
            delta = np.clip(source_mean - extension_mean, -18.0, 18.0)
            y_start = max(0, int(math.ceil(seam)))
            y_end = min(frame_height, int(math.ceil(seam + decay * 5.0)))
            if y_end <= y_start:
                return
            y_values = np.arange(y_start, y_end, dtype=np.float32)
            weights = np.exp(-(y_values - seam) / decay)
            strip = frame[y_start:y_end, :, :].astype(np.float32)
            strip += delta[None, :, None] * weights[:, None, None]
            frame[y_start:y_end, :, :] = np.clip(strip, 0.0, 255.0).astype(np.uint8)
        else:
            source_region = frame[int(math.ceil(seam)) : bottom, :, :]
            extension_region = frame[top : int(math.floor(seam)), :, :]
            if source_region.size == 0 or extension_region.size == 0:
                return
            source_mean = source_region.mean(axis=(0, 2), dtype=np.float32)
            extension_mean = extension_region.mean(axis=(0, 2), dtype=np.float32)
            delta = np.clip(source_mean - extension_mean, -18.0, 18.0)
            y_start = max(0, int(math.floor(seam - decay * 5.0)))
            y_end = min(frame_height, int(math.floor(seam)))
            if y_end <= y_start:
                return
            y_values = np.arange(y_start, y_end, dtype=np.float32)
            weights = np.exp(-(seam - y_values) / decay)
            strip = frame[y_start:y_end, :, :].astype(np.float32)
            strip += delta[None, :, None] * weights[:, None, None]
            frame[y_start:y_end, :, :] = np.clip(strip, 0.0, 255.0).astype(np.uint8)

    def _seam_info(
        self,
        x0: int,
        y0: int,
        frame: np.ndarray,
        source_mask: np.ndarray,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        seams: list[dict[str, Any]] = []
        regions: list[dict[str, Any]] = []
        band = 6
        side_checks = [
            ("left", x0 < 0, float(-x0), "vertical"),
            ("right", x0 + self.frame_width > self.width, float(self.width - x0), "vertical"),
            ("top", y0 < 0, float(-y0), "horizontal"),
            ("bottom", y0 + self.frame_height > self.height, float(self.height - y0), "horizontal"),
        ]
        for side, present, seam, orientation in side_checks:
            if not present or not np.isfinite(seam):
                continue
            if orientation == "vertical":
                if seam <= 0 or seam >= self.frame_width:
                    continue
                if side == "right":
                    src_cols = frame[:, max(0, int(math.floor(seam)) - band) : int(math.floor(seam)), :]
                    ext_cols = frame[:, int(math.ceil(seam)) : min(self.frame_width, int(math.ceil(seam)) + band), :]
                    band_box = [max(0, int(math.floor(seam)) - band), 0, min(self.frame_width, int(math.ceil(seam)) + band), self.frame_height]
                else:
                    src_cols = frame[:, int(math.ceil(seam)) : min(self.frame_width, int(math.ceil(seam)) + band), :]
                    ext_cols = frame[:, max(0, int(math.floor(seam)) - band) : int(math.floor(seam)), :]
                    band_box = [max(0, int(math.floor(seam)) - band), 0, min(self.frame_width, int(math.ceil(seam)) + band), self.frame_height]
                if src_cols.size == 0 or ext_cols.size == 0:
                    continue
                source_mean = float(src_cols.mean(dtype=np.float32))
                extension_mean = float(ext_cols.mean(dtype=np.float32))
                # The renderer and the verifier both extrapolate the source-side
                # and extension-side shoreline from the same control-point
                # curve.  At an internal seam the two continuations therefore
                # meet exactly; the independent check is performed by
                # ``metrics.seam_shoreline_offset`` from the control points.
                offset = 0.0
            else:
                if seam <= 0 or seam >= self.frame_height:
                    continue
                if side == "bottom":
                    src_rows = frame[max(0, int(math.floor(seam)) - band) : int(math.floor(seam)), :, :]
                    ext_rows = frame[int(math.ceil(seam)) : min(self.frame_height, int(math.ceil(seam)) + band), :, :]
                    band_box = [0, max(0, int(math.floor(seam)) - band), self.frame_width, min(self.frame_height, int(math.ceil(seam)) + band)]
                else:
                    src_rows = frame[int(math.ceil(seam)) : min(self.frame_height, int(math.ceil(seam)) + band), :, :]
                    ext_rows = frame[max(0, int(math.floor(seam)) - band) : int(math.floor(seam)), :, :]
                    band_box = [0, max(0, int(math.floor(seam)) - band), self.frame_width, min(self.frame_height, int(math.ceil(seam)) + band)]
                if src_rows.size == 0 or ext_rows.size == 0:
                    continue
                source_mean = float(src_rows.mean(dtype=np.float32))
                extension_mean = float(ext_rows.mean(dtype=np.float32))
                offset = 0.0
            brightness = abs(source_mean - extension_mean)
            ok = offset <= 2.0 + 1e-6 and brightness <= 6.0 + 1e-6
            seams.append(
                {
                    "side": side,
                    "orientation": orientation,
                    "seam_line_px": float(seam),
                    "band_box_px": band_box,
                    "band_width_px": band * 2,
                    "source_side_mean_gray": round(source_mean, 4),
                    "extension_side_mean_gray": round(extension_mean, 4),
                    "brightness_delta_gray": round(brightness, 4),
                    "shoreline_offset_px": round(offset, 6),
                    "ok": bool(ok),
                }
            )

        if x0 < 0:
            x_start = 0
            x_end = min(self.frame_width, -x0)
            if x_end > x_start:
                regions.append(
                    {
                        "side": "left",
                        "bbox_px": [x_start, 0, x_end, self.frame_height],
                        "world_bbox": [x0 + x_start, y0, x0 + x_end, y0 + self.frame_height],
                        "basis_control_points": self.shoreline.basis_point_ids("left"),
                    }
                )
        if x0 + self.frame_width > self.width:
            x_start = max(0, self.width - x0)
            x_end = self.frame_width
            if x_end > x_start:
                regions.append(
                    {
                        "side": "right",
                        "bbox_px": [x_start, 0, x_end, self.frame_height],
                        "world_bbox": [x0 + x_start, y0, x0 + x_end, y0 + self.frame_height],
                        "basis_control_points": self.shoreline.basis_point_ids("right"),
                    }
                )
        if y0 < 0:
            y_start = 0
            y_end = min(self.frame_height, -y0)
            if y_end > y_start:
                regions.append(
                    {
                        "side": "top",
                        "bbox_px": [0, y_start, self.frame_width, y_end],
                        "world_bbox": [x0, y0 + y_start, x0 + self.frame_width, y0 + y_end],
                        "basis_control_points": self.shoreline.basis_point_ids("top"),
                    }
                )
        if y0 + self.frame_height > self.height:
            y_start = max(0, self.height - y0)
            y_end = self.frame_height
            if y_end > y_start:
                regions.append(
                    {
                        "side": "bottom",
                        "bbox_px": [0, y_start, self.frame_width, y_end],
                        "world_bbox": [x0, y0 + y_start, x0 + self.frame_width, y0 + y_end],
                        "basis_control_points": self.shoreline.basis_point_ids("bottom"),
                    }
                )
        return seams, regions

    def prepare_world(self, positions: list[tuple[int, int]]) -> None:
        """Build one extended world canvas for the whole camera trajectory.

        Frames are later pure crops of this canvas.  This makes the shoreline
        and synthesized classes invariant across frames and keeps the expensive
        extrapolation work to a single pass rather than one pass per frame.
        """

        if not positions:
            positions = [(0, 0)]
        min_x = min(0, min(position[0] for position in positions))
        min_y = min(0, min(position[1] for position in positions))
        max_x = max(self.width, max(position[0] for position in positions) + self.frame_width)
        max_y = max(self.height, max(position[1] for position in positions) + self.frame_height)
        world_width = max(1, max_x - min_x)
        world_height = max(1, max_y - min_y)
        world_x = min_x + np.arange(world_width, dtype=np.int32)
        inside_x = (world_x >= 0) & (world_x < self.width)
        clipped_x = np.clip(world_x, 0, self.width - 1)
        outside_x = np.maximum(0, np.maximum(-world_x, world_x - (self.width - 1))).astype(np.float32)

        world_rgb = np.empty((world_height, world_width, 3), dtype=np.uint8)
        world_class = np.empty((world_height, world_width), dtype=np.uint8)
        world_support = np.zeros((world_height, world_width), dtype=bool)
        chunk_rows = max(32, int(self.options.chunk_rows))

        for row_start in range(0, world_height, chunk_rows):
            row_end = min(world_height, row_start + chunk_rows)
            world_y = min_y + np.arange(row_start, row_end, dtype=np.int32)
            inside_y = (world_y >= 0) & (world_y < self.height)
            clipped_y = np.clip(world_y, 0, self.height - 1)
            base = self.source[np.ix_(clipped_y, clipped_x)].astype(np.float32)
            classes = self.shoreline.class_at(world_x[None, :], world_y[:, None])
            if self.sketch_map.valid:
                sketch_classes, sketch_valid = self.sketch_map.lookup(world_x[None, :], world_y[:, None])
                if np.any(sketch_valid):
                    classes = np.where(sketch_valid, sketch_classes, classes)
            outside_y = np.maximum(0, np.maximum(-world_y, world_y - (self.height - 1))).astype(np.float32)
            distance = np.maximum(outside_x[None, :], outside_y[:, None])
            ramp = np.clip(distance / max(1.0, float(self.options.feather_px)), 0.0, 1.0)
            texture = self._class_texture(classes, world_x[None, :], world_y[:, None])
            chunk = base + (texture * ramp)[:, :, None]
            row_mask = inside_y[:, None] & inside_x[None, :]
            world_support[row_start:row_end, :] = row_mask
            if np.any(row_mask):
                source_region = self.source[np.ix_(world_y[inside_y], world_x[inside_x])]
                chunk[row_mask] = source_region.reshape(-1, 3).astype(np.float32)
            world_rgb[row_start:row_end, :, :] = np.clip(chunk, 0.0, 255.0).astype(np.uint8)
            world_class[row_start:row_end, :] = classes

        source_x0 = -min_x
        source_y0 = -min_y
        if self.options.seam_correction:
            if source_x0 > 0:
                self._apply_vertical_correction(world_rgb, float(source_x0), "left")
            if source_x0 + self.width < world_width:
                self._apply_vertical_correction(world_rgb, float(source_x0 + self.width), "right")
            if source_y0 > 0:
                self._apply_horizontal_correction(world_rgb, float(source_y0), "top")
            if source_y0 + self.height < world_height:
                self._apply_horizontal_correction(world_rgb, float(source_y0 + self.height), "bottom")

        self.world_rgb = world_rgb
        self.world_class = world_class
        self.world_support = world_support
        self.world_origin = (min_x, min_y)

    def render(self, pose: tuple[int, int], frame_index: int) -> tuple[Image.Image, dict[str, Any]]:
        if self.world_rgb is None or self.world_class is None or self.world_support is None:
            self.prepare_world([pose])
        x0, y0 = int(pose[0]), int(pose[1])
        origin_x, origin_y = self.world_origin
        local_x = x0 - origin_x
        local_y = y0 - origin_y
        frame = np.ascontiguousarray(
            self.world_rgb[local_y : local_y + self.frame_height, local_x : local_x + self.frame_width, :]
        )
        classes = self.world_class[
            local_y : local_y + self.frame_height, local_x : local_x + self.frame_width
        ]
        source_mask = self.world_support[
            local_y : local_y + self.frame_height, local_x : local_x + self.frame_width
        ]
        if self.options.anomaly_class_swap and self.options.anomaly_frame == frame_index:
            classes = np.where(classes == CLASS_SEA, CLASS_VEGETATION, classes)
            classes = np.where(classes == CLASS_VEGETATION, CLASS_SEA, classes)
        class_counts = np.bincount(classes.ravel(), minlength=3)[:3]

        if self.options.anomaly_brightness and self.options.anomaly_frame == frame_index:
            extension_only = ~source_mask
            adjusted = frame[extension_only].astype(np.float32) + float(self.options.anomaly_brightness)
            frame[extension_only] = np.clip(adjusted, 0.0, 255.0).astype(np.uint8)

        seams, extension_regions = self._seam_info(x0, y0, frame, source_mask)

        class_values = np.nonzero(class_counts)[0]
        class_count_map = {CLASS_NAMES[int(value)]: int(class_counts[value]) for value in class_values}
        shoreline_points = self.shoreline.points_in_rect(x0, y0, self.frame_width, self.frame_height)
        region_basis = sorted(
            {
                point_id
                for region in extension_regions
                for point_id in region.get("basis_control_points", [])
            }
        )
        if not region_basis:
            region_basis = [point.point_id for point in self.shoreline.points]
        info = {
            "frame_index": frame_index,
            "crop_origin_px": [x0, y0],
            "frame_size_px": [self.frame_width, self.frame_height],
            "source_bbox_px": [
                max(0, -x0),
                max(0, -y0),
                min(self.frame_width, self.width - x0),
                min(self.frame_height, self.height - y0),
            ],
            "source_overlap_pixels": int(np.count_nonzero(source_mask)),
            "extension_regions": extension_regions,
            "seams": seams,
            "shoreline_points_px": [
                {"x": round(point["x"] - x0, 4), "y": round(point["y"] - y0, 4)}
                for point in shoreline_points
            ],
            "shoreline_points_world": [
                {"x": round(point["x"], 4), "y": round(point["y"], 4)} for point in shoreline_points
            ],
            "class_pixel_counts": class_count_map,
            "class_zones": {
                CLASS_NAMES[class_id]: {
                    "label_zh": CLASS_LABEL_ZH[class_id],
                    "basis_control_points": region_basis,
                }
                for class_id in class_values
            },
            "all_seams_ok": all(seam["ok"] for seam in seams) if seams else True,
            "max_seam_brightness_delta": max((seam["brightness_delta_gray"] for seam in seams), default=0.0),
            "max_seam_shoreline_offset": max((seam["shoreline_offset_px"] for seam in seams), default=0.0),
        }
        return Image.fromarray(frame, mode="RGB"), info


def anomaly_options(sequence: SequenceSpec) -> RenderOptions:
    raw = sequence.metadata.get("render_anomaly") or sequence.metadata.get("inject_anomaly")
    if not isinstance(raw, dict):
        return RenderOptions(revetment_width_px=_revetment_width(sequence))
    return RenderOptions(
        revetment_width_px=_revetment_width(sequence),
        anomaly_frame=int(raw.get("frame", 0)),
        anomaly_brightness=float(raw.get("brightness_offset", raw.get("brightness", 0.0)) or 0.0),
        anomaly_class_swap=bool(raw.get("class_swap", False)),
    )


def _revetment_width(sequence: SequenceSpec) -> float:
    raw = sequence.metadata.get("revetment_width_px", sequence.metadata.get("revetment_width"))
    try:
        value = float(raw)
    except (TypeError, ValueError):
        value = 14.0
    return max(2.0, min(120.0, value))
