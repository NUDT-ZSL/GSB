from __future__ import annotations

import os
import re
import shutil
import uuid
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows fallback
    fcntl = None  # type: ignore[assignment]

from .constants import (
    CHANGE_CODES,
    FORMAT_VERSION,
    IMAGE_HEIGHT,
    IMAGE_WIDTH,
)
from .io_utils import read_json, sha256_file, write_json
from .pipeline import RoundBundle


REQUIRED_FILES = (
    "round_meta.json",
    "sample_snapshot.json",
    "parsed_sketch.json",
    "conditions.json",
    "constraint_field.npz",
    "latent_field.npz",
    "zone_masks.npz",
    "coastline_evolution.png",
    "geomorphic_change.png",
    "offset_raster.npy",
    "offset_raster.png",
    "class_raster.npy",
    "class_raster.png",
    "segments.json",
    "conflicts.json",
    "review_list.json",
    "quality_report.json",
    "manifest.json",
)

ROUND_PATTERN = re.compile(r"^round_(\d{4,})$")


class RoundIntegrityError(ValueError):
    pass


def _round_sort_key(path: Path) -> tuple[int, str]:
    match = ROUND_PATTERN.match(path.name)
    return (int(match.group(1)) if match else -1, path.name)


def _write_png(path: Path, array: np.ndarray) -> None:
    Image.fromarray(np.asarray(array, dtype=np.uint8), mode="RGB").save(
        path, format="PNG", optimize=False
    )


def _offset_png(array: np.ndarray) -> np.ndarray:
    clipped = np.clip(np.nan_to_num(array, nan=0.0), -64.0, 64.0)
    encoded = np.rint((clipped + 64.0) / 128.0 * 65535.0).astype(np.uint16)
    encoded[np.isnan(array)] = 0
    return encoded


def _class_png(array: np.ndarray) -> Image.Image:
    height, width = array.shape
    palette = [0] * 768
    palette[:12] = [
        89,
        187,
        138,
        238,
        183,
        82,
        220,
        83,
        75,
        64,
        137,
        210,
    ]
    palette[765:768] = [48, 48, 48]
    image = Image.new("P", (width, height), 255)
    image.putpalette(palette)
    image.putdata(
        np.where(array < 0, np.uint8(255), array.astype(np.uint8)).ravel().tolist()
    )
    image.info["transparency"] = 255
    return image


def _serialize_parsed(bundle: RoundBundle) -> dict[str, Any]:
    parsed = bundle.parsed
    return {
        "points": [
            {
                "id": point.id,
                "x": point.x,
                "y": point.y,
                "source_index": point.source_index,
                "role": point.role,
            }
            for point in parsed.points
        ],
        "sections": [
            {
                "segment_id": section.id,
                "start_vertex": section.start_vertex_id,
                "end_vertex": section.end_vertex_id,
                "vertex_ids": list(section.vertex_ids),
                "morphology": section.morphology,
                "geometry_valid": section.geometry_valid,
                "morphology_valid": section.morphology_valid,
                "generated": section.generated,
                "invalid_reasons": list(section.invalid_reasons),
                "response_channels": list(section.response_channels),
                "horizontal_band": list(section.horizontal_band),
                "vertical_band": list(section.vertical_band),
                "length_px": round(section.length_px, 6),
                "sparse": section.sparse,
            }
            for section in parsed.sections
        ],
        "vertex_metrics": parsed.vertex_metrics,
        "sketch_issues": parsed.sketch_issues,
    }


def _constraint_npz(bundle: RoundBundle) -> dict[str, np.ndarray]:
    ids: list[str] = []
    baseline: list[np.ndarray] = []
    normals: list[np.ndarray] = []
    allowed: list[np.ndarray] = []
    horizontal_bands: list[np.ndarray] = []
    vertical_bands: list[np.ndarray] = []
    response_channels: list[str] = []
    incidences: list[np.ndarray] = []
    generated: list[bool] = []
    for constraint in bundle.constraints:
        count = len(constraint.baseline_x)
        ids.extend([constraint.section.id] * count)
        baseline.append(
            np.column_stack((constraint.baseline_x, constraint.baseline_y))
        )
        normals.append(np.column_stack((constraint.normal_x, constraint.normal_y)))
        allowed.append(
            np.column_stack((constraint.allowed_min, constraint.allowed_max))
        )
        horizontal_bands.append(
            np.tile(np.asarray(constraint.section.horizontal_band), (count, 1))
        )
        vertical_bands.append(
            np.tile(np.asarray(constraint.section.vertical_band), (count, 1))
        )
        response_channels.extend(
            ["+".join(constraint.section.response_channels)] * count
        )
        incidences.append(constraint.local_wave_incidence_deg)
        generated.extend([constraint.section.generated] * count)
    size = sum(len(item) for item in baseline)
    return {
        "section_ids": np.asarray(ids, dtype="U32"),
        "baseline_xy": np.concatenate(baseline, axis=0)
        if size
        else np.empty((0, 2), dtype=np.float64),
        "normals_xy": np.concatenate(normals, axis=0)
        if size
        else np.empty((0, 2), dtype=np.float64),
        "allowed_offset": np.concatenate(allowed, axis=0)
        if size
        else np.empty((0, 2), dtype=np.float64),
        "horizontal_band": np.concatenate(horizontal_bands, axis=0)
        if size
        else np.empty((0, 2), dtype=np.float64),
        "vertical_band": np.concatenate(vertical_bands, axis=0)
        if size
        else np.empty((0, 2), dtype=np.float64),
        "response_channels": np.asarray(response_channels, dtype="U32"),
        "wave_incidence_deg": np.concatenate(incidences, axis=0)
        if size
        else np.empty((0,), dtype=np.float64),
        "generated": np.asarray(generated, dtype=bool),
        "condition_vector": np.asarray(
            bundle.conditions["condition_vector"], dtype=np.float64
        ),
        "image_size": np.asarray(
            [bundle.artifacts.evolution_image.shape[1], bundle.artifacts.evolution_image.shape[0]],
            dtype=np.int64,
        ),
    }


def _zone_npz(bundle: RoundBundle) -> dict[str, np.ndarray]:
    section_ids = np.asarray(
        [item.section.id for item in bundle.artifacts.generated_constraints],
        dtype="U32",
    )
    tide_mask = np.zeros_like(bundle.artifacts.zone_id, dtype=bool)
    wave_mask = np.zeros_like(bundle.artifacts.zone_id, dtype=bool)
    for index, constraint in enumerate(bundle.artifacts.generated_constraints):
        section = constraint.section
        zone = bundle.artifacts.zone_id == index
        if "tide" in section.response_channels:
            tide_mask |= zone
        if "wave" in section.response_channels:
            wave_mask |= zone
    return {
        "zone_id": bundle.artifacts.zone_id,
        "section_ids": section_ids,
        "tide_affected_mask": tide_mask,
        "wave_affected_mask": wave_mask,
        "shoreline_mask": bundle.artifacts.shoreline_mask,
    }


def _collect_paths(directory: Path) -> dict[str, dict[str, Any]]:
    entries: dict[str, dict[str, Any]] = {}
    for path in sorted(directory.iterdir(), key=lambda item: item.name):
        if not path.is_file() or path.name == "manifest.json":
            continue
        entries[path.name] = {
            "sha256": sha256_file(path),
            "size_bytes": path.stat().st_size,
        }
    return entries


def _next_round_id(rounds_dir: Path) -> tuple[str, int]:
    highest = 0
    for path in rounds_dir.iterdir():
        match = ROUND_PATTERN.match(path.name)
        if match and path.is_dir():
            highest = max(highest, int(match.group(1)))
    number = highest + 1
    return f"round_{number:04d}", number


def save_round(
    bundle: RoundBundle,
    rounds_dir: str | Path,
    *,
    sample_path: str | None = None,
    created_at: str | None = None,
) -> Path:
    rounds = Path(rounds_dir)
    rounds.mkdir(parents=True, exist_ok=True)
    lock_path = rounds / ".rounds.lock"
    with open(lock_path, "a+b") as lock_handle:
        if fcntl is not None:
            fcntl.flock(lock_handle.fileno(), fcntl.LOCK_EX)
        round_id, round_number = _next_round_id(rounds)
        final_dir = rounds / round_id
        if final_dir.exists():
            raise FileExistsError(f"轮次目录已存在，禁止覆盖: {final_dir}")
        temp_dir = rounds / f".{round_id}.tmp-{os.getpid()}-{uuid.uuid4().hex[:8]}"
        try:
            temp_dir.mkdir(parents=False, exist_ok=False)
            image_height, image_width = bundle.artifacts.evolution_image.shape[:2]
            round_meta = {
                "format_version": FORMAT_VERSION,
                "round_id": round_id,
                "round_number": round_number,
                "created_at": created_at,
                "sample_path": sample_path,
                "sample_id": bundle.sample.get("sample_id"),
                "sample_name": bundle.sample.get("name"),
                "seed": bundle.seed,
                "input_hash": bundle.input_hash,
                "image_size": [image_width, image_height],
                "observation": bundle.conditions["observations"],
                "generated_segment_ids": bundle.quality["generated_segment_ids"],
                "excluded_segment_ids": bundle.quality["excluded_segment_ids"],
            }
            write_json(temp_dir / "round_meta.json", round_meta)
            write_json(temp_dir / "sample_snapshot.json", bundle.sample)
            write_json(temp_dir / "parsed_sketch.json", _serialize_parsed(bundle))
            write_json(temp_dir / "conditions.json", bundle.conditions)
            np.savez_compressed(
                temp_dir / "constraint_field.npz", **_constraint_npz(bundle)
            )
            np.savez_compressed(
                temp_dir / "latent_field.npz", **bundle.artifacts.latent
            )
            np.savez_compressed(temp_dir / "zone_masks.npz", **_zone_npz(bundle))
            _write_png(temp_dir / "coastline_evolution.png", bundle.artifacts.evolution_image)
            _write_png(temp_dir / "geomorphic_change.png", bundle.artifacts.change_image)
            np.save(
                temp_dir / "offset_raster.npy",
                np.asarray(bundle.artifacts.offset_raster, dtype=np.float32),
                allow_pickle=False,
            )
            Image.fromarray(_offset_png(bundle.artifacts.offset_raster)).save(
                temp_dir / "offset_raster.png", format="PNG", optimize=False
            )
            np.save(
                temp_dir / "class_raster.npy",
                np.asarray(bundle.artifacts.class_raster, dtype=np.int8),
                allow_pickle=False,
            )
            _class_png(bundle.artifacts.class_raster).save(
                temp_dir / "class_raster.png", format="PNG", optimize=False
            )
            write_json(temp_dir / "segments.json", bundle.sections)
            write_json(
                temp_dir / "conflicts.json",
                {
                    "conflicts": bundle.conflicts,
                    "count": len(bundle.conflicts),
                },
            )
            write_json(temp_dir / "review_list.json", bundle.review_list)
            write_json(temp_dir / "quality_report.json", bundle.quality)

            files = _collect_paths(temp_dir)
            missing = [name for name in REQUIRED_FILES if name not in files and name != "manifest.json"]
            if missing:
                raise RoundIntegrityError(f"轮次落盘缺少文件: {', '.join(missing)}")
            manifest = {
                "format_version": FORMAT_VERSION,
                "round_id": round_id,
                "complete": True,
                "created_at": created_at,
                "files": files,
            }
            write_json(temp_dir / "manifest.json", manifest)
            verification = verify_round(temp_dir, expected_round_id=round_id)
            if not verification["valid"]:
                raise RoundIntegrityError(
                    "轮次提交前完整性校验失败: "
                    + "; ".join(verification["errors"])
                )
            os.rename(temp_dir, final_dir)
            if hasattr(os, "O_DIRECTORY"):
                try:
                    directory_fd = os.open(rounds, os.O_RDONLY | os.O_DIRECTORY)
                    os.fsync(directory_fd)
                    os.close(directory_fd)
                except OSError:
                    pass
            return final_dir
        except Exception:
            if temp_dir.exists():
                shutil.rmtree(temp_dir, ignore_errors=True)
            raise
        finally:
            if fcntl is not None:
                fcntl.flock(lock_handle.fileno(), fcntl.LOCK_UN)


def list_rounds(rounds_dir: str | Path) -> list[dict[str, Any]]:
    rounds = Path(rounds_dir)
    if not rounds.exists():
        return []
    result: list[dict[str, Any]] = []
    for path in sorted(rounds.iterdir(), key=_round_sort_key):
        if not path.is_dir() or not ROUND_PATTERN.match(path.name):
            continue
        meta_path = path / "round_meta.json"
        item = {"round_id": path.name, "path": str(path), "integral": False}
        if meta_path.exists():
            try:
                item.update(read_json(meta_path))
            except Exception as exc:
                item["error"] = str(exc)
        try:
            verification = verify_round(path)
            item["integral"] = bool(verification["valid"])
        except Exception as exc:
            item["error"] = str(exc)
        result.append(item)
    return result


def _load_npz(path: Path) -> dict[str, np.ndarray]:
    with np.load(path, allow_pickle=False) as data:
        return {key: data[key].copy() for key in data.files}


def _review_verify(
    parsed: dict[str, Any],
    conflicts_payload: dict[str, Any],
    review_payload: dict[str, Any],
) -> list[str]:
    errors: list[str] = []
    point_ids = {str(item["id"]) for item in parsed.get("points", [])}
    conflicts = conflicts_payload.get("conflicts", [])
    conflict_ids = {str(item.get("conflict_id")) for item in conflicts}
    if len(conflict_ids) != len(conflicts):
        errors.append("冲突编号不唯一")
    for conflict in conflicts:
        for vertex_id in conflict.get("key_vertex_ids", []):
            if str(vertex_id) not in point_ids:
                errors.append(f"冲突 {conflict.get('conflict_id')} 引用不存在折点 {vertex_id}")
    items = review_payload.get("items", [])
    review_ids = {str(item.get("review_id")) for item in items}
    if len(review_ids) != len(items):
        errors.append("复核编号不唯一")
    for item in items:
        if str(item.get("conflict_id")) not in conflict_ids:
            errors.append(f"复核项 {item.get('review_id')} 无法回溯到冲突")
        for vertex_id in item.get("key_vertex_ids", []):
            if str(vertex_id) not in point_ids:
                errors.append(f"复核项 {item.get('review_id')} 引用不存在折点 {vertex_id}")
    lengths = [float(item.get("affected_length_px", 0.0)) for item in items]
    if lengths != sorted(lengths, reverse=True):
        errors.append("复核清单未按影响长度降序排列")
    reviewed_conflicts = {str(item.get("conflict_id")) for item in items}
    for conflict_id in sorted(conflict_ids - reviewed_conflicts):
        errors.append(f"冲突 {conflict_id} 未进入复核清单")
    return errors


def verify_round(
    path: str | Path, *, expected_round_id: str | None = None
) -> dict[str, Any]:
    directory = Path(path)
    errors: list[str] = []
    if not directory.is_dir():
        raise RoundIntegrityError(f"轮次目录不存在: {directory}")
    manifest_path = directory / "manifest.json"
    if not manifest_path.is_file():
        raise RoundIntegrityError(f"缺少 manifest.json: {directory}")
    manifest = read_json(manifest_path)
    if not manifest.get("complete"):
        errors.append("manifest.complete 不为 true")
    if manifest.get("format_version") != FORMAT_VERSION:
        errors.append("manifest 格式版本不匹配")
    if expected_round_id is not None and manifest.get("round_id") != expected_round_id:
        errors.append("manifest.round_id 与目录不一致")
    if ROUND_PATTERN.match(directory.name) and manifest.get("round_id") != directory.name:
        errors.append("manifest.round_id 与目录名不一致")

    file_entries = manifest.get("files", {})
    for name in REQUIRED_FILES:
        if name == "manifest.json":
            continue
        if name not in file_entries:
            errors.append(f"manifest 未登记必填文件: {name}")
            continue
        file_path = directory / name
        if not file_path.is_file():
            errors.append(f"必填文件缺失: {name}")
            continue
        expected_hash = file_entries[name].get("sha256")
        expected_size = file_entries[name].get("size_bytes")
        actual_size = file_path.stat().st_size
        if expected_size != actual_size:
            errors.append(f"{name} 大小不匹配")
        if expected_hash != sha256_file(file_path):
            errors.append(f"{name} 哈希不匹配")
    for name, entry in file_entries.items():
        if not (directory / name).is_file():
            errors.append(f"manifest 登记文件不存在: {name}")
        actual_hash = sha256_file(directory / name)
        if actual_hash != entry.get("sha256"):
            errors.append(f"{name} 哈希不匹配")

    if errors:
        return {
            "valid": False,
            "errors": errors,
            "round_id": manifest.get("round_id"),
            "file_count": len(file_entries),
        }

    try:
        meta = read_json(directory / "round_meta.json")
        parsed = read_json(directory / "parsed_sketch.json")
        conditions = read_json(directory / "conditions.json")
        segments = read_json(directory / "segments.json")
        conflicts_payload = read_json(directory / "conflicts.json")
        review_payload = read_json(directory / "review_list.json")
        quality = read_json(directory / "quality_report.json")
        constraint = _load_npz(directory / "constraint_field.npz")
        latent = _load_npz(directory / "latent_field.npz")
        zones = _load_npz(directory / "zone_masks.npz")
        offset_raster = np.load(directory / "offset_raster.npy", allow_pickle=False)
        class_raster = np.load(directory / "class_raster.npy", allow_pickle=False)
        with Image.open(directory / "coastline_evolution.png") as image:
            evolution_image = np.asarray(image.convert("RGB"))
        with Image.open(directory / "geomorphic_change.png") as image:
            change_image = np.asarray(image.convert("RGB"))
        with Image.open(directory / "offset_raster.png") as offset_image:
            offset_size = (offset_image.height, offset_image.width)
        with Image.open(directory / "class_raster.png") as class_image:
            class_size = (class_image.height, class_image.width)
    except Exception as exc:
        return {
            "valid": False,
            "errors": [f"回读失败: {exc}"],
            "round_id": manifest.get("round_id"),
            "file_count": len(file_entries),
        }

    image_size = meta.get("image_size", [IMAGE_WIDTH, IMAGE_HEIGHT])
    width, height = int(image_size[0]), int(image_size[1])
    shapes = {
        "offset_raster.npy": offset_raster.shape,
        "class_raster.npy": class_raster.shape,
        "zone_id": zones["zone_id"].shape,
        "latent.shoreline_offset": latent["shoreline_offset"].shape,
        "coastline_evolution.png": evolution_image.shape[:2],
        "geomorphic_change.png": change_image.shape[:2],
        "offset_raster.png": offset_size,
        "class_raster.png": class_size,
    }
    expected_shape = (height, width)
    for name, shape in shapes.items():
        if tuple(shape) != expected_shape:
            errors.append(f"{name} 尺寸 {shape} != {expected_shape}")
    if evolution_image.shape[2:] != (3,):
        errors.append("海岸演变图不是 RGB")
    if set(np.unique(class_raster).tolist()) - {-1, 0, 1, 2, 3}:
        errors.append("分类栅格含约定之外编码")
    if np.any(~np.isnan(offset_raster) & ~np.isfinite(offset_raster)):
        errors.append("偏移栅格含非有限数值")
    classes = segments.get("segments", [])
    generated_records = [item for item in classes if item.get("generated")]
    constraint_count = int(constraint.get("section_ids", np.asarray([])).shape[0])
    for key in (
        "baseline_xy",
        "normals_xy",
        "allowed_offset",
        "horizontal_band",
        "vertical_band",
        "response_channels",
        "wave_incidence_deg",
        "generated",
    ):
        value = constraint.get(key)
        if value is None or value.shape[0] != constraint_count:
            errors.append(f"constraint_field.{key} 与 section_ids 长度不一致")
    zone_ids = zones.get("zone_id")
    zone_sections = zones.get("section_ids")
    if zone_ids is None or zone_sections is None:
        errors.append("zone_masks 缺少 zone_id/section_ids")
    else:
        nonempty = np.unique(zone_ids[zone_ids >= 0])
        if nonempty.size and int(nonempty.max()) >= len(zone_sections):
            errors.append("zone_masks 的区段索引越界")
        if len(zone_sections) != len(generated_records):
            errors.append("zone_masks 区段数与生成清单不一致")

    legend = segments.get("class_legend", {})
    class_code_by_name = {
        str(value["name"]): int(code) for code, value in legend.items()
    }
    section_ids = [str(item) for item in zones["section_ids"].tolist()]
    for record in generated_records:
        segment_id = str(record["segment_id"])
        if segment_id not in section_ids:
            errors.append(f"区段 {segment_id} 未登记到 zone_masks")
            continue
        index = section_ids.index(segment_id)
        zone = zones["zone_id"] == index
        class_name = str(record.get("class"))
        expected_code = class_code_by_name.get(class_name)
        if expected_code is None:
            errors.append(f"区段 {segment_id} 分类 {class_name} 不在图例")
        elif np.unique(class_raster[zone]).tolist() != [expected_code]:
            errors.append(f"区段 {segment_id} 栅格分类与清单不一致")
        measured_offset = record.get("offset_px")
        if measured_offset is None or not np.allclose(
            offset_raster[zone], np.float32(measured_offset), atol=1e-5, rtol=0.0
        ):
            errors.append(f"区段 {segment_id} 偏移栅格与清单不一致")
    errors.extend(_review_verify(parsed, conflicts_payload, review_payload))
    if quality.get("class_connectivity", {}).get("has_isolated_pixel"):
        errors.append("分类区存在单像素孤岛")
    if not quality.get("class_consistency", {}).get("valid"):
        errors.append("落盘质量报告记录类别一致性失败")

    return {
        "valid": not errors,
        "errors": errors,
        "round_id": manifest.get("round_id"),
        "file_count": len(file_entries),
        "image_size": [width, height],
        "seed": meta.get("seed"),
        "generated_segment_ids": [
            str(item["segment_id"]) for item in generated_records
        ],
        "conflict_count": len(conflicts_payload.get("conflicts", [])),
        "review_count": len(review_payload.get("items", [])),
        "conditions_changed_channels": conditions.get("changed_channels", []),
    }


def load_round(path: str | Path, *, verify: bool = True) -> dict[str, Any]:
    directory = Path(path)
    if verify:
        result = verify_round(directory)
        if not result["valid"]:
            raise RoundIntegrityError("; ".join(result["errors"]))
    offset_raster = np.load(directory / "offset_raster.npy", allow_pickle=False).copy()
    class_raster = np.load(directory / "class_raster.npy", allow_pickle=False).copy()
    with Image.open(directory / "coastline_evolution.png") as image:
        evolution_image = image.copy()
    with Image.open(directory / "geomorphic_change.png") as image:
        change_image = image.copy()
    return {
        "path": str(directory),
        "meta": read_json(directory / "round_meta.json"),
        "conditions": read_json(directory / "conditions.json"),
        "segments": read_json(directory / "segments.json"),
        "conflicts": read_json(directory / "conflicts.json"),
        "review_list": read_json(directory / "review_list.json"),
        "quality": read_json(directory / "quality_report.json"),
        "parsed_sketch": read_json(directory / "parsed_sketch.json"),
        "offset_raster": offset_raster,
        "class_raster": class_raster,
        "evolution_image": evolution_image,
        "change_image": change_image,
        "verification": verify_round(directory) if verify else None,
    }


def compare_rounds(
    earlier_path: str | Path,
    later_path: str | Path,
) -> dict[str, Any]:
    earlier = load_round(earlier_path)
    later = load_round(later_path)
    earlier_segments = {
        str(item["segment_id"]): item
        for item in earlier["segments"].get("segments", [])
    }
    later_segments = {
        str(item["segment_id"]): item
        for item in later["segments"].get("segments", [])
    }
    segment_comparisons: list[dict[str, Any]] = []
    for segment_id in sorted(set(earlier_segments) | set(later_segments)):
        before = earlier_segments.get(segment_id)
        after = later_segments.get(segment_id)
        item: dict[str, Any] = {
            "segment_id": segment_id,
            "before_present": before is not None,
            "after_present": after is not None,
            "before_class": before.get("class") if before else None,
            "after_class": after.get("class") if after else None,
            "before_offset_px": before.get("offset_px") if before else None,
            "after_offset_px": after.get("offset_px") if after else None,
            "class_changed": (
                before.get("class") != after.get("class")
                if before is not None and after is not None
                else None
            ),
            "offset_delta_px": (
                round(float(after["offset_px"]) - float(before["offset_px"]), 6)
                if before is not None
                and after is not None
                and before.get("offset_px") is not None
                and after.get("offset_px") is not None
                else None
            ),
            "before_morphology": before.get("morphology") if before else None,
            "after_morphology": after.get("morphology") if after else None,
        }
        segment_comparisons.append(item)
    return {
        "earlier_round": earlier["meta"].get("round_id"),
        "later_round": later["meta"].get("round_id"),
        "earlier_conditions": earlier["conditions"].get("observations"),
        "later_conditions": later["conditions"].get("observations"),
        "changed_channels": later["conditions"].get("changed_channels", []),
        "affected_segment_ids": later["conditions"].get("affected_segment_ids", []),
        "segments": segment_comparisons,
        "class_changes": [
            item["segment_id"] for item in segment_comparisons if item["class_changed"]
        ],
    }
