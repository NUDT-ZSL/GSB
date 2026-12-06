"""Off-screen diagnostic views rendered with Pillow.

The renderer consumes exactly the arrays produced by the diagnostic pipeline
(skinned vertices, topology/weights attribution, IK skeleton positions, smoothed
marker tracks and defect lists) and the single camera record from the dataset,
so the image localises the same anomalies the reports quantify.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .defects import DefectReport
from .ik import IKResult, fk_positions_per_frame
from .ingest import MarkerMapData, SkeletonData
from .topology import MeshTopology, face_normals
from .trajectory import TrajectoryResult

BACKGROUND = (16, 20, 28)
MESH_BASE = np.array([64, 76, 102], dtype=np.float64)
MESH_EDGE = (34, 42, 60)
SKELETON_COLOR = (72, 206, 255)
JOINT_COLOR = (150, 235, 255)
MARKER_SMOOTH_COLOR = (120, 255, 176)
MARKER_RAW_COLOR = (255, 222, 96)
RESIDUAL_COLOR = (255, 168, 54)
STRETCH_COLOR = (255, 84, 48)
PENETRATION_COLOR = (255, 44, 64)
TEXT_COLOR = (232, 240, 255)
DIM_TEXT = (150, 164, 188)


def load_font(size: int = 18) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for candidate in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/TTF/DejaVuSans.ttf",
    ):
        if Path(candidate).exists():
            try:
                return ImageFont.truetype(candidate, size)
            except OSError:
                continue
    return ImageFont.load_default()


class CameraProjector:
    def __init__(self, camera: dict[str, Any]) -> None:
        self.width = int(camera["image_width"])
        self.height = int(camera["image_height"])
        self.eye = np.asarray(camera["eye_m"], dtype=np.float64)
        target = np.asarray(camera["target_m"], dtype=np.float64)
        up = np.asarray(camera.get("up", [0.0, 1.0, 0.0]), dtype=np.float64)
        self.forward = target - self.eye
        self.forward /= np.linalg.norm(self.forward)
        self.right = np.cross(self.forward, up)
        self.right /= np.linalg.norm(self.right)
        self.cam_up = np.cross(self.right, self.forward)
        fov_y = float(camera.get("fov_y_deg", 35.0)) * np.pi / 180.0
        self.focal = (self.height * 0.5) / np.tan(fov_y * 0.5)

    def project(self, points: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Return pixel coordinates ``(..., 2)`` and camera depth ``(...)``."""
        points = np.asarray(points, dtype=np.float64)
        relative = points - self.eye
        depth = relative @ self.forward
        x_cam = relative @ self.right
        y_cam = relative @ self.cam_up
        safe_depth = np.maximum(depth, 1e-6)
        pixel_x = self.width * 0.5 + self.focal * x_cam / safe_depth
        pixel_y = self.height * 0.5 - self.focal * y_cam / safe_depth
        return np.stack([pixel_x, pixel_y], axis=-1), depth


def _draw_text_with_shadow(draw: ImageDraw.ImageDraw, position: tuple[int, int],
                           text: str, font: Any, fill: tuple[int, int, int] = TEXT_COLOR) -> None:
    x, y = position
    draw.text((x + 1, y + 1), text, font=font, fill=(0, 0, 0))
    draw.text((x, y), text, font=font, fill=fill)


def render_frame_image(
    *,
    segment_id: str,
    frame: int,
    time_s: float,
    skinned_positions: np.ndarray,
    skeleton_positions: np.ndarray,
    skeleton: SkeletonData,
    trajectory: TrajectoryResult,
    marker_map: MarkerMapData,
    defects: DefectReport,
    topology: MeshTopology,
    projector: CameraProjector,
    diagnosis_verdict: str,
) -> Image.Image:
    image = Image.new("RGB", (projector.width, projector.height), BACKGROUND)
    draw = ImageDraw.Draw(image)
    font = load_font(17)
    small_font = load_font(14)

    # --- Mesh (painter-sorted shaded triangles from skinned positions) ---
    faces = topology.faces
    normals = face_normals(skinned_positions, faces)
    light = np.array([-0.35, 0.85, 0.55])
    light /= np.linalg.norm(light)
    shade = 0.32 + 0.68 * np.clip(normals @ light, 0.0, 1.0)
    face_centers = skinned_positions[faces].mean(axis=1)
    _, face_depth = projector.project(face_centers)
    order = np.argsort(-face_depth)
    projected_vertices, _ = projector.project(skinned_positions)
    for face_id in order:
        face = faces[face_id]
        polygon = [tuple(projected_vertices[int(vertex)]) for vertex in face]
        color = tuple(int(np.clip(MESH_BASE[channel] * shade[face_id] + 12, 0, 255))
                      for channel in range(3))
        draw.polygon(polygon, fill=color, outline=MESH_EDGE)

    frame_stretch_edges = set(defects.stretch_by_frame.get(frame, []))
    frame_penetration_vertices = set(defects.penetration_by_frame.get(frame, []))

    # --- Stretch edges (same edge ids / endpoints as the report) ---
    for edge_id in sorted(frame_stretch_edges):
        vertex_a, vertex_b = (int(x) for x in topology.edges[edge_id])
        pa = tuple(projected_vertices[vertex_a])
        pb = tuple(projected_vertices[vertex_b])
        draw.line([pa, pb], fill=(60, 12, 8), width=7)
        draw.line([pa, pb], fill=STRETCH_COLOR, width=3)

    # --- Skeleton overlay from the IK FK positions ---
    projected_joints, joint_depth = projector.project(skeleton_positions)
    for joint_index, parent in enumerate(skeleton.parent_indices):
        if int(parent) < 0:
            continue
        if joint_depth[joint_index] <= 0 or joint_depth[int(parent)] <= 0:
            continue
        draw.line([tuple(projected_joints[int(parent)]), tuple(projected_joints[joint_index])],
                  fill=(12, 40, 56), width=8)
        draw.line([tuple(projected_joints[int(parent)]), tuple(projected_joints[joint_index])],
                  fill=SKELETON_COLOR, width=4)
    for joint_index in range(skeleton_positions.shape[0]):
        if joint_depth[joint_index] <= 0:
            continue
        center_x, center_y = projected_joints[joint_index]
        draw.ellipse([center_x - 5, center_y - 5, center_x + 5, center_y + 5],
                     fill=JOINT_COLOR, outline=(10, 40, 60), width=1)

    # --- Marker residuals: smoothed dot + raw dot + residual segment ---
    smoothed_proj, _ = projector.project(trajectory.smoothed[frame])
    raw_proj, _ = projector.project(trajectory.raw[frame])
    for marker_index in range(len(trajectory.marker_ids)):
        sx, sy = smoothed_proj[marker_index]
        draw.ellipse([sx - 2, sy - 2, sx + 2, sy + 2], fill=MARKER_SMOOTH_COLOR)
        if trajectory.observed[frame, marker_index]:
            rx, ry = raw_proj[marker_index]
            residual_norm = float(trajectory.residual_norm[frame, marker_index])
            if residual_norm > 0.004:
                draw.line([(rx, ry), (sx, sy)], fill=RESIDUAL_COLOR, width=1)
            draw.ellipse([rx - 2.5, ry - 2.5, rx + 2.5, ry + 2.5], fill=MARKER_RAW_COLOR)

    # --- Penetration vertices on top ---
    for vertex_id in sorted(frame_penetration_vertices):
        center_x, center_y = projected_vertices[vertex_id]
        draw.ellipse([center_x - 8, center_y - 8, center_x + 8, center_y + 8],
                     fill=PENETRATION_COLOR, outline=(255, 255, 255), width=2)
        draw.line([(center_x - 5, center_y - 5), (center_x + 5, center_y + 5)],
                  fill=(255, 255, 255), width=2)
        draw.line([(center_x - 5, center_y + 5), (center_x + 5, center_y - 5)],
                  fill=(255, 255, 255), width=2)

    # --- HUD ---
    verdict_color = {
        "OK": (120, 230, 150),
        "RECATURE_MARKERS": (255, 206, 84),
        "REWORK_WEIGHTS": (255, 120, 90),
        "BOTH": (255, 90, 200),
    }.get(diagnosis_verdict, TEXT_COLOR)
    lines = [
        f"{segment_id}   frame {frame:03d} / {trajectory.frame_count - 1}   t = {time_s:.3f} s",
        f"penetration vertices: {len(frame_penetration_vertices)}   "
        f"stretch edges: {len(frame_stretch_edges)}",
        f"residual rms={trajectory.frame_residual_rms[frame] * 1000:.1f} mm   "
        f"max={trajectory.frame_residual_max[frame] * 1000:.1f} mm   "
        f"jitter={'YES' if trajectory.jitter_flag[frame] else 'no'}",
        f"diagnosis: {diagnosis_verdict}",
    ]
    panel_height = 26 * len(lines) + 14
    draw.rectangle([0, 0, projector.width, panel_height], fill=(8, 11, 18, 210) if image.mode == "RGBA" else (8, 11, 18))
    for index, line in enumerate(lines):
        color = verdict_color if index == len(lines) - 1 else TEXT_COLOR
        _draw_text_with_shadow(draw, (14, 10 + index * 26), line, font, fill=color)

    legend = [
        ("skeleton / IK joints", SKELETON_COLOR),
        ("smoothed marker", MARKER_SMOOTH_COLOR),
        ("raw marker + residual", MARKER_RAW_COLOR),
        ("stretched edge", STRETCH_COLOR),
        ("penetration vertex", PENETRATION_COLOR),
    ]
    legend_y = projector.height - 12 - len(legend) * 22
    draw.rectangle([8, legend_y - 8, 360, projector.height - 8], fill=(8, 11, 18))
    for index, (label, color) in enumerate(legend):
        y = legend_y + index * 22
        draw.line([(18, y + 7), (46, y + 7)], fill=color, width=4)
        draw.text((54, y), label, font=small_font, fill=DIM_TEXT)

    return image


def select_view_frames(trajectory: TrajectoryResult, defects: DefectReport,
                       max_frames: int = 18) -> list[int]:
    event_frames = set(defects.stretch_by_frame) | set(defects.penetration_by_frame)
    jitter_frames = {int(frame) for frame in np.flatnonzero(trajectory.jitter_flag)}
    selected = event_frames | jitter_frames
    if not selected:
        frame_count = trajectory.frame_count
        return sorted({0, frame_count // 4, frame_count // 2, (3 * frame_count) // 4, frame_count - 1})
    if len(selected) <= max_frames:
        return sorted(selected)
    scored = []
    for frame in selected:
        score = (len(defects.stretch_by_frame.get(frame, []))
                 + 2 * len(defects.penetration_by_frame.get(frame, []))
                 + float(trajectory.frame_residual_max[frame]) * 20.0)
        scored.append((score, frame))
    scored.sort(reverse=True)
    return sorted(frame for _, frame in scored[:max_frames])


def build_contact_sheet(images: list[Image.Image], labels: list[str], out_path: Path,
                        cell_width: int = 320, cell_height: int = 220,
                        label_height: int = 22, columns: int = 4) -> Path:
    if not images:
        return out_path
    rows = int(np.ceil(len(images) / columns))
    sheet = Image.new("RGB", (columns * cell_width, rows * (cell_height + label_height)), BACKGROUND)
    draw = ImageDraw.Draw(sheet)
    font = load_font(15)
    for index, (image, label) in enumerate(zip(images, labels)):
        row, column = divmod(index, columns)
        thumbnail = image.copy()
        thumbnail.thumbnail((cell_width, cell_height), Image.LANCZOS)
        x = column * cell_width + (cell_width - thumbnail.width) // 2
        y = row * (cell_height + label_height) + (cell_height - thumbnail.height) // 2
        sheet.paste(thumbnail, (x, y))
        draw.text((column * cell_width + 8, row * (cell_height + label_height) + cell_height + 2),
                  label, font=font, fill=TEXT_COLOR)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path, format="PNG")
    return out_path


def render_segment_views(
    *,
    segment_id: str,
    trajectory: TrajectoryResult,
    ik_result: IKResult,
    defects: DefectReport,
    skinned_positions: np.ndarray,
    skeleton: SkeletonData,
    marker_map: MarkerMapData,
    topology: MeshTopology,
    camera: dict[str, Any],
    diagnosis_verdict: str,
    out_dir: Path,
) -> list[Path]:
    view_dir = Path(out_dir) / "views"
    view_dir.mkdir(parents=True, exist_ok=True)
    projector = CameraProjector(camera)
    skeleton_positions = fk_positions_per_frame(skeleton, ik_result)
    frames = select_view_frames(trajectory, defects)
    written: list[Path] = []
    sheet_images: list[Image.Image] = []
    sheet_labels: list[str] = []
    for frame in frames:
        image = render_frame_image(
            segment_id=segment_id, frame=frame, time_s=frame / skeleton.unit_record.fps,
            skinned_positions=skinned_positions[frame],
            skeleton_positions=skeleton_positions[frame],
            skeleton=skeleton, trajectory=trajectory, marker_map=marker_map,
            defects=defects, topology=topology, projector=projector,
            diagnosis_verdict=diagnosis_verdict,
        )
        path = view_dir / f"{segment_id}_f{frame:03d}.png"
        image.save(path, format="PNG")
        written.append(path)
        if len(sheet_images) < 12:
            sheet_images.append(image)
            sheet_labels.append(f"{segment_id} f{frame:03d}")
    contact_path = view_dir / f"{segment_id}_contact.png"
    build_contact_sheet(sheet_images, sheet_labels, contact_path)
    written.append(contact_path)
    return written
