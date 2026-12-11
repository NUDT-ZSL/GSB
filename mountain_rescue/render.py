from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .audit import AuditResult
from .geo import haversine_m, project_to_frame, visibility_state
from .inputs import Direction, Task, angle_delta, wrap_deg
from .terrain import TerrainModel


FONT_CANDIDATES = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSans.ttf",
)


def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = list(FONT_CANDIDATES)
    if bold:
        candidates.insert(0, "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")
    for path in candidates:
        try:
            return ImageFont.truetype(path, size=size)
        except OSError:
            continue
    return ImageFont.load_default()


class FrameRenderer:
    def __init__(self, task: Task, terrain: TerrainModel, output_root: Path) -> None:
        self.task = task
        self.terrain = terrain
        self.output_root = Path(output_root)
        self.frames_dir = self.output_root / "frames" / _safe_name(task.task_id)
        self.frames_dir.mkdir(parents=True, exist_ok=True)

    def render(
        self,
        direction: Direction,
        audit: AuditResult,
        nav_index: int,
        nav_count: int,
        alternative_source: dict[str, Any] | None,
    ) -> dict[str, Any]:
        width = direction.frame.width
        height = direction.frame.height
        fov = direction.frame.horizontal_fov_deg
        sample = self.terrain.sample_profile(direction.azimuth_deg, fov, width)
        y_pixels = np.clip(
            np.rint(sample.ridge_y_norm * (height - 1)).astype(np.int32), 0, height - 1
        )

        image_array = self._background(width, height)
        self._paint_terrain(image_array, y_pixels)
        image = Image.fromarray(image_array, mode="RGB")
        draw = ImageDraw.Draw(image)
        self._draw_sky_and_terrain_guides(draw, direction, sample, y_pixels, width, height)
        self._draw_landmarks(draw, direction, width, height)
        rescue_payload = self._draw_rescue(draw, direction, sample, width, height)
        self._draw_bars(
            draw,
            direction,
            audit,
            nav_index,
            nav_count,
            alternative_source,
            width,
            height,
        )
        fileName = f"{nav_index + 1:03d}_{_safe_name(direction.direction_id)}.png"
        output_path = self.frames_dir / fileName
        image.save(
            output_path,
            format="PNG",
            compress_level=3,
            optimize=False,
        )

        control_points = self.terrain.frame_control_points(
            direction.azimuth_deg, direction.frame.horizontal_fov_deg
        )
        landmark_payload = self._landmark_payload(direction)
        relative_path = output_path.relative_to(self.output_root).as_posix()
        return {
            "direction_id": direction.direction_id,
            "reported_index": direction.reported_index,
            "nav_index": nav_index,
            "azimuth_deg": direction.azimuth_deg,
            "reported_azimuth_deg": direction.raw_azimuth,
            "pitch_deg": direction.pitch_deg,
            "pitch_band": direction.pitch_band,
            "horizontal_fov_deg": direction.frame.horizontal_fov_deg,
            "width_px": width,
            "height_px": height,
            "captured_at": direction.captured_at,
            "crs": direction.crs,
            "frame_declared": direction.frame.declared,
            "environment_text": direction.environment_text,
            "terrain_version": self.terrain.task.terrain_version,
            "landmark_version": self.terrain.task.landmarks_version,
            "terrain_segment_ids": self.terrain.segment_ids_in_frame(
                direction.azimuth_deg, fov
            ),
            "image_path": relative_path,
            "status": audit.status,
            "reason_category": audit.category,
            "reason_category_label": audit.category_label,
            "reason_detail": audit.reason_detail,
            "reason_refs": audit.refs,
            "review_points": audit.review_points,
            "audit_findings": [finding.payload() for finding in audit.findings],
            "text_entries": [entry.payload() for entry in audit.text_entries],
            "sequence_issue": direction.sequence_issue,
            "regenerated": False,
            "substitute_source": alternative_source,
            "control_points": control_points,
            "landmark_projections": landmark_payload,
            "rescue_annotation": rescue_payload,
            "ridge_rendered_fraction": float(np.mean(sample.ridge_rendered)),
            "valley_rendered_as_ridge_fraction": float(
                np.mean((sample.kinds == 2) & sample.ridge_rendered)
            ),
            "max_control_x_error_norm": max(
                (
                    abs(
                        float(point["x_norm"])
                        - (
                            0.5
                            + angle_delta(
                                float(point["azimuth_deg"]), direction.azimuth_deg
                            )
                            / fov
                        )
                    )
                    for point in control_points
                ),
                default=0.0,
            ),
        }

    @staticmethod
    def _background(width: int, height: int) -> np.ndarray:
        top = np.array([35, 66, 92], dtype=np.float32)
        horizon = np.array([232, 226, 198], dtype=np.float32)
        rows = np.linspace(0.0, 1.0, height, dtype=np.float32)[:, None, None]
        sky = top[None, None, :] * (1.0 - rows) + horizon[None, None, :] * rows
        return np.repeat(sky, width, axis=1).astype(np.uint8)

    @staticmethod
    def _paint_terrain(image_array: np.ndarray, y_pixels: np.ndarray) -> None:
        height, width, _ = image_array.shape
        rows = np.arange(height, dtype=np.int32)[:, None]
        mask = rows >= y_pixels[None, :]
        depth = np.clip(
            (rows - y_pixels[None, :]) / np.maximum(1, height - y_pixels[None, :]),
            0.0,
            1.0,
        )
        near = np.array([88, 108, 64], dtype=np.float32)
        far = np.array([26, 43, 34], dtype=np.float32)
        terrain = near[None, None, :] * (1.0 - depth[:, :, None]) + far[None, None, :] * depth[:, :, None]
        expanded = np.broadcast_to(terrain, (height, width, 3))
        image_array[mask] = expanded[mask].astype(np.uint8)

    def _draw_sky_and_terrain_guides(
        self,
        draw: ImageDraw.ImageDraw,
        direction: Direction,
        sample: Any,
        y_pixels: np.ndarray,
        width: int,
        height: int,
    ) -> None:
        fov = direction.frame.horizontal_fov_deg
        small = _load_font(max(11, int(width * 0.0095)))
        grid_color = (228, 231, 218)
        tick_color = (250, 249, 239)

        first_tick = math.ceil((direction.azimuth_deg - fov / 2.0) / 10.0) * 10.0
        tick = first_tick
        while tick <= direction.azimuth_deg + fov / 2.0 + 1e-6:
            x = int((0.5 + (tick - direction.azimuth_deg) / fov) * (width - 1))
            draw.line([(x, int(height * 0.14)), (x, int(height * 0.79))], fill=grid_color, width=1)
            draw.text(
                (x + 3, int(height * 0.145)),
                f"{wrap_deg(tick):.0f}",
                fill=tick_color,
                font=small,
            )
            tick += 10.0

        elevation_step = 100.0
        start_elevation = math.ceil(self.terrain.lo_height / elevation_step) * elevation_step
        elevation = start_elevation
        while elevation <= self.terrain.hi_height:
            norm = (elevation - self.terrain.lo_height) / max(
                1.0, self.terrain.hi_height - self.terrain.lo_height
            )
            y = int((0.70 - 0.44 * norm) * (height - 1))
            draw.line([(0, y), (width, y)], fill=grid_color, width=1)
            draw.text((6, y - 13), f"{elevation:.0f} m", fill=tick_color, font=small)
            elevation += elevation_step

        contour = [(int(x), int(y_pixels[x])) for x in range(width)]
        draw.line(contour, fill=(24, 31, 25), width=max(2, width // 700))
        self._draw_kind_segments(draw, sample, y_pixels, (255, 145, 44), 1, max(3, width // 420))
        self._draw_kind_segments(draw, sample, y_pixels, (75, 190, 230), 2, max(2, width // 700))

        valley_center = self._largest_kind_center(sample, 2)
        ridge_center = self._largest_kind_center(sample, 1)
        if valley_center is not None:
            x = int(valley_center * (width - 1))
            draw.text(
                (max(4, min(width - 90, x - 30)), int(height * 0.745)),
                "VALLEY",
                fill=(105, 222, 248),
                font=small,
                stroke_width=2,
                stroke_fill=(20, 40, 48),
            )
        if ridge_center is not None:
            x = int(ridge_center * (width - 1))
            draw.text(
                (max(4, min(width - 70, x - 25)), int(height * 0.18)),
                "RIDGE",
                fill=(255, 171, 78),
                font=small,
                stroke_width=2,
                stroke_fill=(50, 35, 20),
            )

    @staticmethod
    def _draw_kind_segments(
        draw: ImageDraw.ImageDraw,
        sample: Any,
        y_pixels: np.ndarray,
        color: tuple[int, int, int],
        kind: int,
        line_width: int,
    ) -> None:
        matches = np.flatnonzero(sample.kinds == kind)
        if matches.size == 0:
            return
        breaks = np.flatnonzero(np.diff(matches) > 1)
        starts = np.concatenate([[matches[0]], matches[breaks + 1]])
        ends = np.concatenate([matches[breaks], [matches[-1]]])
        for start, end in zip(starts, ends):
            if end - start < 1:
                continue
            points = [
                (int(index), int(y_pixels[index]))
                for index in range(int(start), int(end) + 1)
            ]
            if len(points) >= 2:
                draw.line(points, fill=color, width=line_width)

    @staticmethod
    def _largest_kind_center(sample: Any, kind: int) -> float | None:
        matches = sample.kinds == kind
        if not np.any(matches):
            return None
        best_start = 0
        best_length = 0
        current_start = None
        for index, value in enumerate(matches):
            if value and current_start is None:
                current_start = index
            if current_start is not None and (not value or index == len(matches) - 1):
                end = index if not value else index + 1
                length = end - current_start
                if length > best_length:
                    best_start = current_start
                    best_length = length
                current_start = None
        return (best_start + best_length / 2.0) / max(1, len(matches) - 1)

    def _landmark_payload(self, direction: Direction) -> list[dict[str, Any]]:
        payload: list[dict[str, Any]] = []
        for landmark in self.task.landmarks:
            bearing = self.terrain.landmark_bearing(landmark)
            projection = (
                project_to_frame(
                    bearing,
                    direction.azimuth_deg,
                    direction.frame.horizontal_fov_deg,
                    direction.frame.width,
                )
                if bearing is not None
                else None
            )
            visibility = landmark.visibility
            if landmark.landmark_id in direction.landmark_visibility:
                visibility = (
                    direction.landmark_visibility[landmark.landmark_id] or visibility
                )
            payload.append(
                {
                    "landmark_id": landmark.landmark_id,
                    "name": landmark.name,
                    "bearing_deg": bearing,
                    "visibility": visibility,
                    "visibility_state": visibility_state(visibility),
                    "projection": projection,
                    "in_frame": bool(projection and projection["inside_frame"]),
                }
            )
        return payload

    def _draw_landmarks(
        self, draw: ImageDraw.ImageDraw, direction: Direction, width: int, height: int
    ) -> None:
        font = _load_font(max(12, int(width * 0.011)))
        for index, item in enumerate(self._landmark_payload(direction)):
            if not item["in_frame"] or not item["projection"]:
                continue
            projection = item["projection"]
            x = int(projection["x_px"])
            norm_height = self.terrain.landmark_height_norm(
                next(
                    landmark
                    for landmark in self.task.landmarks
                    if landmark.landmark_id == item["landmark_id"]
                )
            )
            y = int((0.70 - 0.44 * norm_height) * (height - 1)) - 22 - (index % 3) * 15
            y = max(int(height * 0.17), min(int(height * 0.73), y))
            state = item["visibility_state"]
            color = (118, 240, 222) if state != "hidden" else (174, 180, 182)
            radius = max(5, width // 220)
            if state == "hidden":
                draw.polygon(
                    [(x, y - radius), (x + radius, y), (x, y + radius), (x - radius, y)],
                    outline=color,
                    width=2,
                )
            else:
                draw.polygon(
                    [(x, y - radius), (x + radius, y), (x, y + radius), (x - radius, y)],
                    fill=color,
                    outline=(15, 45, 48),
                )
            marker = "HIDDEN" if state == "hidden" else ("?" if state == "missing" else "LM")
            label = f"{marker} {item['landmark_id']}"
            draw.text(
                (x + radius + 4, y - radius),
                label,
                fill=color,
                font=font,
                stroke_width=2,
                stroke_fill=(8, 20, 23),
            )

    def _draw_rescue(
        self,
        draw: ImageDraw.ImageDraw,
        direction: Direction,
        sample: Any,
        width: int,
        height: int,
    ) -> dict[str, Any]:
        font = _load_font(max(13, int(width * 0.012)), bold=True)
        bearing = self.terrain.rescue_bearing()
        distance = haversine_m(
            self.task.observer.lat,
            self.task.observer.lon,
            self.task.rescue_point.lat,
            self.task.rescue_point.lon,
        )
        if bearing is None:
            x = width // 2
            y = int(height * 0.66)
            draw.line([(x, y - 36), (x, y + 8)], fill=(245, 62, 50), width=4)
            draw.ellipse(
                [(x - 14, y - 50), (x + 14, y - 22)],
                outline=(245, 62, 50),
                width=4,
            )
            draw.text(
                (x + 18, y - 50),
                "RESCUE EST / UNKNOWN BEARING",
                fill=(255, 92, 76),
                font=font,
                stroke_width=2,
                stroke_fill=(35, 8, 8),
            )
            return {
                "bearing_deg": None,
                "distance_m": distance,
                "inside_frame": True,
                "annotation_mode": "center_fallback",
                "relative_deg": 0.0,
                "x_norm": 0.5,
                "measured_bearing_deg": None,
            }
        projection = project_to_frame(
            bearing,
            direction.azimuth_deg,
            direction.frame.horizontal_fov_deg,
            width,
        )
        if projection["inside_frame"]:
            x = int(projection["x_px"])
            x = max(18, min(width - 18, x))
            terrain_y = int(sample.ridge_y_norm[min(width - 1, max(0, x))] * (height - 1))
            y = max(int(height * 0.15), terrain_y - 70)
            draw.line([(x, y - 42), (x, y + 16)], fill=(245, 54, 42), width=5)
            draw.ellipse(
                [(x - 14, y - 58), (x + 14, y - 30)],
                outline=(245, 54, 42),
                width=5,
            )
            draw.line([(x - 10, y - 44), (x + 10, y - 44)], fill=(245, 54, 42), width=3)
            draw.line([(x, y - 54), (x, y - 34)], fill=(245, 54, 42), width=3)
            label = f"RESCUE EST  {bearing:.1f}deg  {distance / 1000.0:.2f}km"
            label_width = int(draw.textlength(label, font=font))
            if x + 18 + label_width <= width - 12:
                label_x = x + 18
            else:
                label_x = max(4, x - 18 - label_width)
            draw.text(
                (label_x, y - 58),
                label,
                fill=(255, 102, 82),
                font=font,
                stroke_width=2,
                stroke_fill=(35, 8, 8),
            )
            mode = "in_frame_marker"
        else:
            side_right = projection["relative_deg"] > 0
            x = width - 12 if side_right else 12
            direction_symbol = ">>" if side_right else "<<"
            draw.polygon(
                [
                    (x, int(height * 0.52)),
                    (x + (-30 if side_right else 30), int(height * 0.49)),
                    (x + (-30 if side_right else 30), int(height * 0.55)),
                ],
                fill=(245, 54, 42),
            )
            text = (
                f"{direction_symbol} RESCUE {bearing:.1f}deg "
                f"delta {projection['relative_deg']:+.1f}deg"
            )
            text_width = int(draw.textlength(text, font=font))
            text_x = width - text_width - 24 if side_right else 42
            draw.text(
                (max(4, text_x), int(height * 0.53)),
                text,
                fill=(255, 102, 82),
                font=font,
                stroke_width=2,
                stroke_fill=(35, 8, 8),
            )
            mode = "edge_bearing"
        return {
            "bearing_deg": bearing,
            "distance_m": distance,
            "inside_frame": bool(projection["inside_frame"]),
            "annotation_mode": mode,
            "relative_deg": projection["relative_deg"],
            "x_norm": projection["x_norm"],
            "measured_bearing_deg": projection["measured_bearing_deg"],
        }

    def _draw_bars(
        self,
        draw: ImageDraw.ImageDraw,
        direction: Direction,
        audit: AuditResult,
        nav_index: int,
        nav_count: int,
        alternative_source: dict[str, Any] | None,
        width: int,
        height: int,
    ) -> None:
        title_font = _load_font(max(15, int(width * 0.014)), bold=True)
        body_font = _load_font(max(12, int(width * 0.0105)))
        top_h = max(46, int(height * 0.056))
        bottom_h = max(68, int(height * 0.082))
        draw.rectangle([(0, 0), (width, top_h)], fill=(12, 23, 31))
        draw.rectangle(
            [(0, height - bottom_h), (width, height)], fill=(10, 19, 24)
        )
        title = _ascii_text(
            f"{self.task.task_id} / {direction.direction_id}   "
            f"AZ {direction.azimuth_deg:06.1f}deg   FOV {direction.frame.horizontal_fov_deg:.1f}deg   "
            f"PITCH {direction.pitch_deg:+.1f}deg   NAV {nav_index + 1}/{nav_count}"
        )
        draw.text((12, 7), title, fill=(245, 241, 222), font=title_font)

        if audit.status == "ok":
            badge = "OK"
            badge_color = (32, 153, 100)
        else:
            badge = f"REVIEW {audit.category}"
            badge_color = (205, 105, 28)
        badge_width = max(110, int(draw.textlength(badge, font=body_font)) + 24)
        draw.rectangle(
            [(width - badge_width - 12, 8), (width - 12, top_h - 8)],
            fill=badge_color,
        )
        draw.text(
            (width - badge_width, max(12, top_h // 2 - 10)),
            badge,
            fill=(255, 255, 245),
            font=body_font,
        )

        line1 = _ascii_text(
            f"TERRAIN {self.task.terrain_version}   LANDMARKS {self.task.landmarks_version}   "
            f"CAPTURE {direction.captured_at or 'not-reported'}   CRS {direction.crs}"
        )
        draw.text(
            (12, height - bottom_h + 7),
            line1[:160],
            fill=(190, 207, 211),
            font=body_font,
        )
        if audit.status == "alternative":
            detail = _ascii_text(
                f"CATEGORY {audit.category}  FINDINGS {len(audit.findings)}  "
                f"REFS {'/'.join(audit.refs[:5])}  ALTERNATIVE SOURCE: NAVIGATION_FRAME"
            )
        else:
            detail = (
                "Ridge=orange Valley=blue Landmark=diamond Rescue=red  "
                "Cross-direction projection uses shared 360deg terrain truth"
            )
        draw.text(
            (12, height - bottom_h + 29),
            detail[:190],
            fill=(245, 220, 165) if audit.status == "alternative" else (187, 218, 188),
            font=body_font,
        )
        conflict_count = sum(1 for entry in audit.text_entries if entry.conflict)
        draw.text(
            (12, height - bottom_h + 50),
            _ascii_text(
                f"ENV ENTRIES {len(audit.text_entries)}  CONTRADICTIONS {conflict_count}  "
                f"RIDGE CONTROLS {len(self.terrain.frame_control_points(direction.azimuth_deg, direction.frame.horizontal_fov_deg))}"
            ),
            fill=(160, 174, 179),
            font=body_font,
        )


def _safe_name(value: str) -> str:
    safe = "".join(character if character.isalnum() or character in "-_." else "_" for character in value)
    return safe[:96] or "item"


def _ascii_text(value: str) -> str:
    return "".join(character if ord(character) < 128 else "?" for character in value)
