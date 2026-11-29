from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .errors import KernelFormatError, PipelineError
from .util import load_kernel_file, normalize_kernel, read_gray_image, read_json, sha256_file


@dataclass
class LoadedProject:
    root: Path
    manifest_path: Path
    manifest: dict[str, Any]
    reference: dict[str, Any]
    observed: dict[str, Any]
    bit_depth: int
    noise: dict[str, Any]
    kernel_params: dict[str, Any] | None
    kernel_truth: np.ndarray | None
    kernel_truth_path: Path | None
    annotations: dict[str, Any]
    regions: list[dict[str, Any]]
    fiducials: list[dict[str, Any]]
    tolerances: dict[str, Any]
    kernel_version: str
    noise_version: str
    annotations_version: str
    anomalies: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[dict[str, Any]] = field(default_factory=list)


def _first(payload: dict[str, Any], *keys: str, default: Any = None) -> Any:
    for key in keys:
        if key in payload and payload[key] is not None:
            return payload[key]
    return default


def _mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _manifest_path(project: str | Path) -> Path:
    source = Path(project)
    if source.is_dir():
        for name in ("manifest.json", "project.json"):
            candidate = source / name
            if candidate.exists():
                return candidate
        raise PipelineError(
            "MANIFEST_MISSING",
            "manifest",
            f"No manifest.json or project.json found under {source}",
        )
    if not source.exists():
        raise PipelineError("MANIFEST_MISSING", "manifest", f"Project does not exist: {source}")
    return source


def _resolve(root: Path, value: str | Path | None, field: str) -> Path | None:
    if value is None:
        return None
    path = Path(value)
    if not path.is_absolute():
        path = root / path
    if not path.exists():
        raise PipelineError("FILE_MISSING", field, f"File does not exist: {path}")
    return path


def _image_reference(manifest: dict[str, Any]) -> tuple[str | None, str | None]:
    images = _mapping(manifest.get("images"))
    reference = _first(
        images,
        "reference",
        "reference_image",
        "sharp",
        "sharp_reference",
        default=_first(manifest, "reference_image", "reference"),
    )
    observed = _first(
        images,
        "observed",
        "blurred",
        "observed_image",
        "blurred_image",
        "capture",
        default=_first(manifest, "observed_image", "blurred_image", "observed"),
    )
    return reference, observed


def _declared_bit_depth(manifest: dict[str, Any]) -> int:
    images = _mapping(manifest.get("images"))
    observation = _mapping(manifest.get("observation"))
    value = _first(
        manifest,
        "bit_depth",
        "bitdepth",
        default=_first(
            images,
            "bit_depth",
            "bitdepth",
            default=_first(observation, "bit_depth", "bitdepth"),
        ),
    )
    if value is None:
        raise PipelineError(
            "BIT_DEPTH_MISSING",
            "bit_depth",
            "Declared observation bit depth is required",
        )
    if isinstance(value, bool):
        raise PipelineError("BIT_DEPTH_UNSUPPORTED", "bit_depth", "Bit depth must be 8 or 16")
    try:
        bit_depth = int(value)
    except (TypeError, ValueError) as exc:
        raise PipelineError(
            "BIT_DEPTH_UNSUPPORTED",
            "bit_depth",
            "Bit depth must be 8 or 16",
            {"actual": value},
        ) from exc
    if bit_depth not in {8, 16}:
        raise PipelineError(
            "BIT_DEPTH_UNSUPPORTED",
            "bit_depth",
            "Bit depth must be 8 or 16",
            {"actual": bit_depth},
        )
    return bit_depth


def _noise_descriptor(manifest: dict[str, Any], bit_depth: int) -> dict[str, Any]:
    observation = _mapping(manifest.get("observation"))
    noise = manifest.get("noise")
    if noise is None:
        noise = observation.get("noise")
    if noise is None and "noise_level" in manifest:
        noise = {"level": manifest["noise_level"]}
    if not isinstance(noise, dict):
        raise PipelineError(
            "NOISE_PARAM_MISSING",
            "noise",
            "A noise descriptor object with a level is required",
        )

    level = _first(noise, "level", "noise_level", "sigma_normalized")
    if level is None:
        raise PipelineError(
            "NOISE_PARAM_MISSING",
            "noise.level",
            "Missing normalized noise level",
        )
    named_levels = {"very_low": 0.005, "low": 0.015, "medium": 0.04, "high": 0.09, "very_high": 0.15}
    if isinstance(level, str):
        if level.lower() not in named_levels:
            raise PipelineError(
                "NOISE_PARAM_INVALID",
                "noise.level",
                "Named noise level is not recognized",
                {"actual": level, "allowed": sorted(named_levels)},
            )
        level = named_levels[level.lower()]
    try:
        level_value = float(level)
    except (TypeError, ValueError) as exc:
        raise PipelineError(
            "NOISE_PARAM_INVALID",
            "noise.level",
            "Noise level must be numeric",
            {"actual": level},
        ) from exc
    if not math.isfinite(level_value) or not (0.0 <= level_value <= 0.5):
        raise PipelineError(
            "NOISE_PARAM_INVALID",
            "noise.level",
            "Normalized noise level must be finite and within [0, 0.5]",
            {"actual": level_value},
        )

    max_code = (1 << bit_depth) - 1
    expected_code = level_value * max_code
    if "sigma_normalized" in noise:
        try:
            sigma_normalized = float(noise["sigma_normalized"])
        except (TypeError, ValueError) as exc:
            raise PipelineError(
                "NOISE_PARAM_INVALID",
                "noise.sigma_normalized",
                "sigma_normalized must be numeric",
            ) from exc
        if abs(sigma_normalized - level_value) > 1e-9:
            raise PipelineError(
                "NOISE_PARAM_INCONSISTENT",
                "noise.sigma_normalized",
                "sigma_normalized differs from noise.level",
                {"level": level_value, "sigma_normalized": sigma_normalized},
            )
    if "sigma_code" in noise:
        try:
            sigma_code = float(noise["sigma_code"])
        except (TypeError, ValueError) as exc:
            raise PipelineError(
                "NOISE_PARAM_INVALID",
                "noise.sigma_code",
                "sigma_code must be numeric",
            ) from exc
        tolerance = max(0.51, expected_code * 1e-6)
        if abs(sigma_code - expected_code) > tolerance:
            raise PipelineError(
                "NOISE_PARAM_INCONSISTENT",
                "noise.sigma_code",
                "sigma_code is inconsistent with noise.level and bit depth",
                {
                    "expected": expected_code,
                    "actual": sigma_code,
                    "bit_depth": bit_depth,
                },
            )

    descriptor = dict(noise)
    descriptor["level"] = level_value
    descriptor["sigma_normalized"] = level_value
    descriptor["sigma_code"] = expected_code
    descriptor["version"] = str(
        _first(noise, "version", "id", default=f"noise-{level_value:.6f}-b{bit_depth}")
    )
    snr_db = noise.get("snr_db")
    if snr_db is not None:
        try:
            snr_value = float(snr_db)
        except (TypeError, ValueError) as exc:
            raise PipelineError(
                "NOISE_PARAM_INVALID", "noise.snr_db", "snr_db must be numeric"
            ) from exc
        if not math.isfinite(snr_value):
            raise PipelineError(
                "NOISE_PARAM_INVALID", "noise.snr_db", "snr_db must be finite"
            )
        descriptor["snr_db"] = snr_value
    return descriptor


def _kernel_references(
    manifest: dict[str, Any],
) -> tuple[str | None, str | None, str | None]:
    kernel = _mapping(manifest.get("kernel"))
    observation = _mapping(manifest.get("observation"))
    params = _first(
        kernel,
        "params_file",
        "params",
        "file",
        "kernel_file",
        default=_first(
            manifest,
            "kernel_file",
            "kernel_params_file",
            "psf_file",
            default=_first(observation, "kernel_file", "kernel_params_file"),
        ),
    )
    truth = _first(
        kernel,
        "truth_file",
        "truth",
        "gt_file",
        default=_first(
            manifest,
            "truth_kernel_file",
            "kernel_truth_file",
            "truth_kernel",
            default=_first(observation, "truth_kernel_file", "kernel_truth_file"),
        ),
    )
    version = _first(kernel, "version", "id", default=_first(manifest, "kernel_version"))
    return params, truth, str(version) if version is not None else None


def _parse_kernel_params(path: Path, field: str) -> dict[str, Any]:
    try:
        payload = read_json(path, field)
    except PipelineError as exc:
        raise KernelFormatError(
            "KERNEL_FORMAT_INVALID",
            field,
            f"Kernel parameter JSON is invalid: {exc.message}",
            exc.details,
        ) from exc
    if not isinstance(payload, dict):
        raise KernelFormatError(
            "KERNEL_FORMAT_INVALID", field, "Kernel parameter file must contain an object"
        )

    raw_type = _first(payload, "type", "kernel_type", "shape_type", "psf_type")
    if raw_type is None:
        raise KernelFormatError(
            "KERNEL_FORMAT_INVALID", f"{field}.type", "Missing kernel type"
        )
    kernel_type = str(raw_type).lower()
    if kernel_type in {"linear", "line", "motion_blur", "motion-blur"}:
        kernel_type = "motion"
    if kernel_type in {"normal", "gauss"}:
        kernel_type = "gaussian"
    if kernel_type not in {"gaussian", "motion"}:
        raise KernelFormatError(
            "KERNEL_FORMAT_INVALID",
            f"{field}.type",
            "Kernel type must be gaussian or motion",
            {"actual": raw_type},
        )

    shape = _first(payload, "shape", "size_xy", "kernel_shape")
    size = _first(payload, "size", "kernel_size", "diameter")
    if shape is not None:
        if isinstance(shape, (list, tuple)) and len(shape) == 2:
            shape_values = [int(shape[0]), int(shape[1])]
        else:
            raise KernelFormatError(
                "KERNEL_FORMAT_INVALID",
                f"{field}.shape",
                "Kernel shape must be [height, width]",
            )
    elif size is not None and isinstance(size, (list, tuple)) and len(size) == 2:
        shape_values = [int(size[0]), int(size[1])]
    elif size is not None:
        try:
            side = int(size)
        except (TypeError, ValueError) as exc:
            raise KernelFormatError(
                "KERNEL_FORMAT_INVALID", f"{field}.size", "Kernel size must be an integer"
            ) from exc
        shape_values = [side, side]
    else:
        raise KernelFormatError(
            "KERNEL_FORMAT_INVALID", f"{field}.size", "Missing kernel size"
        )
    if min(shape_values) < 3 or max(shape_values) > 255:
        raise KernelFormatError(
            "KERNEL_FORMAT_INVALID",
            f"{field}.size",
            "Kernel size must be between 3 and 255 pixels",
            {"shape": shape_values},
        )

    angle = _first(payload, "angle_deg", "angle", "theta_deg", "direction_deg", default=0.0)
    try:
        angle_value = float(angle)
    except (TypeError, ValueError) as exc:
        raise KernelFormatError(
            "KERNEL_FORMAT_INVALID", f"{field}.angle_deg", "Angle must be numeric"
        ) from exc
    if not math.isfinite(angle_value):
        raise KernelFormatError(
            "KERNEL_FORMAT_INVALID", f"{field}.angle_deg", "Angle must be finite"
        )

    sigma = _first(payload, "sigma", "sigma_x", "blur_sigma")
    length = _first(payload, "length", "motion_length", "line_length")
    if kernel_type == "gaussian":
        if sigma is None:
            raise KernelFormatError(
                "KERNEL_FORMAT_INVALID",
                f"{field}.sigma",
                "Gaussian kernel requires sigma",
            )
        try:
            sigma_value = float(sigma)
        except (TypeError, ValueError) as exc:
            raise KernelFormatError(
                "KERNEL_FORMAT_INVALID", f"{field}.sigma", "Sigma must be numeric"
            ) from exc
        if sigma_value <= 0.0 or not math.isfinite(sigma_value):
            raise KernelFormatError(
                "KERNEL_FORMAT_INVALID", f"{field}.sigma", "Sigma must be positive"
            )
        length_value = None
    else:
        if length is None:
            raise KernelFormatError(
                "KERNEL_FORMAT_INVALID",
                f"{field}.length",
                "Motion kernel requires length",
            )
        try:
            length_value = float(length)
        except (TypeError, ValueError) as exc:
            raise KernelFormatError(
                "KERNEL_FORMAT_INVALID", f"{field}.length", "Motion length must be numeric"
            ) from exc
        if length_value <= 0.0 or not math.isfinite(length_value):
            raise KernelFormatError(
                "KERNEL_FORMAT_INVALID", f"{field}.length", "Motion length must be positive"
            )
        sigma_value = None

    threshold = float(_first(payload, "support_threshold", "threshold", default=0.01))
    if not (0.0 < threshold < 1.0):
        raise KernelFormatError(
            "KERNEL_FORMAT_INVALID",
            f"{field}.support_threshold",
            "support_threshold must be within (0, 1)",
        )
    version = _first(payload, "version", "id")
    if version is None:
        raise KernelFormatError(
            "KERNEL_FORMAT_INVALID", f"{field}.version", "Missing kernel version"
        )
    parsed = dict(payload)
    parsed.update(
        {
            "type": kernel_type,
            "shape": shape_values,
            "size": int(max(shape_values)),
            "sigma": sigma_value,
            "length": int(round(length_value)) if length_value is not None else None,
            "angle_deg": angle_value % 180.0,
            "support_threshold": threshold,
            "version": str(version),
        }
    )
    return parsed


def _normalize_regions(
    payload: dict[str, Any], image_shape: list[int], version: str
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    raw_regions = payload.get("regions", payload.get("features", payload.get("annotations")))
    if not isinstance(raw_regions, list) or not raw_regions:
        raise PipelineError(
            "ANNOTATION_FORMAT_INVALID",
            "regions",
            "Annotation file must contain a non-empty regions array",
        )
    h, w = image_shape
    regions: list[dict[str, Any]] = []
    for index, raw in enumerate(raw_regions):
        if not isinstance(raw, dict):
            raise PipelineError(
                "ANNOTATION_FORMAT_INVALID",
                f"regions[{index}]",
                "Each region must be an object",
            )
        region_id = raw.get("id", raw.get("region_id", raw.get("name")))
        if not region_id:
            raise PipelineError(
                "ANNOTATION_FORMAT_INVALID",
                f"regions[{index}].id",
                "Region is missing an id",
            )
        bbox = raw.get("bbox", raw.get("box", raw.get("rect")))
        if isinstance(bbox, dict):
            try:
                bbox = [bbox["x0"], bbox["y0"], bbox["x1"], bbox["y1"]]
            except KeyError as exc:
                raise PipelineError(
                    "ANNOTATION_FORMAT_INVALID",
                    f"regions[{index}].bbox",
                    "bbox object requires x0, y0, x1 and y1",
                ) from exc
        if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
            raise PipelineError(
                "ANNOTATION_FORMAT_INVALID",
                f"regions[{index}].bbox",
                "bbox must be [x0, y0, x1, y1]",
            )
        try:
            x0, y0, x1, y1 = (int(value) for value in bbox)
        except (TypeError, ValueError) as exc:
            raise PipelineError(
                "ANNOTATION_FORMAT_INVALID",
                f"regions[{index}].bbox",
                "bbox values must be integers",
            ) from exc
        if not (0 <= x0 < x1 <= w and 0 <= y0 < y1 <= h):
            raise PipelineError(
                "ANNOTATION_OUT_OF_BOUNDS",
                f"regions[{index}].bbox",
                "Region bbox is empty or outside the image",
                {"bbox": [x0, y0, x1, y1], "image_shape": [h, w]},
            )
        kind = str(raw.get("kind", raw.get("type", "feature")))
        kernel_sensitive = raw.get("kernel_sensitive")
        if kernel_sensitive is None:
            kernel_sensitive = kind not in {"flat", "background", "dark", "uniform"}
        region = dict(raw)
        region.update(
            {
                "id": str(region_id),
                "name": str(raw.get("name", region_id)),
                "bbox": [x0, y0, x1, y1],
                "kind": kind,
                "kernel_sensitive": bool(kernel_sensitive),
                "evaluate": bool(raw.get("evaluate", True)),
                "version": str(raw.get("version", f"{region_id}-v1")),
            }
        )
        regions.append(region)
    if len({region["id"] for region in regions}) != len(regions):
        raise PipelineError(
            "ANNOTATION_FORMAT_INVALID", "regions", "Region ids must be unique"
        )
    raw_fiducials = payload.get("fiducials", payload.get("point_sources", []))
    if not isinstance(raw_fiducials, list):
        raise PipelineError(
            "ANNOTATION_FORMAT_INVALID",
            "fiducials",
            "fiducials must be an array",
        )
    fiducials: list[dict[str, Any]] = []
    for index, raw in enumerate(raw_fiducials):
        if not isinstance(raw, dict):
            raise PipelineError(
                "ANNOTATION_FORMAT_INVALID",
                f"fiducials[{index}]",
                "Each fiducial must be an object",
            )
        try:
            x = int(raw["x"])
            y = int(raw["y"])
        except (KeyError, TypeError, ValueError) as exc:
            raise PipelineError(
                "ANNOTATION_FORMAT_INVALID",
                f"fiducials[{index}]",
                "Fiducial requires integer x and y",
            ) from exc
        if not (0 <= x < w and 0 <= y < h):
            raise PipelineError(
                "ANNOTATION_OUT_OF_BOUNDS",
                f"fiducials[{index}]",
                "Fiducial is outside the image",
                {"x": x, "y": y, "image_shape": [h, w]},
            )
        fiducials.append(
            {
                "id": str(raw.get("id", f"F{index:02d}")),
                "x": x,
                "y": y,
                "polarity": str(raw.get("polarity", "bright")),
            }
        )
    return regions, fiducials


def load_project(project: str | Path, overrides: dict[str, Any] | None = None) -> LoadedProject:
    overrides = overrides or {}
    manifest_path = _manifest_path(project)
    root = manifest_path.parent
    raw_manifest = read_json(manifest_path, "manifest")
    if not isinstance(raw_manifest, dict):
        raise PipelineError("MANIFEST_FORMAT_INVALID", "manifest", "Manifest must be an object")
    manifest = dict(raw_manifest)
    if overrides.get("observed"):
        manifest.setdefault("images", {})["observed"] = overrides["observed"]
    if overrides.get("reference"):
        manifest.setdefault("images", {})["reference"] = overrides["reference"]
    if overrides.get("annotations"):
        manifest["annotations"] = overrides["annotations"]
    if overrides.get("kernel_params"):
        manifest.setdefault("kernel", {})["params_file"] = overrides["kernel_params"]
    if overrides.get("kernel_truth"):
        manifest.setdefault("kernel", {})["truth_file"] = overrides["kernel_truth"]
    if overrides.get("noise_level") is not None:
        manifest.setdefault("noise", {})["level"] = float(overrides["noise_level"])
        manifest["noise"].pop("sigma_normalized", None)
        manifest["noise"].pop("sigma_code", None)
        manifest["noise"].pop("snr_db", None)
        manifest["noise"]["version"] = overrides.get(
            "noise_version", f"noise-override-{float(overrides['noise_level']):.6f}"
        )
    if overrides.get("kernel_type"):
        manifest.setdefault("kernel", {})["type"] = overrides["kernel_type"]
    if overrides.get("kernel_version"):
        manifest.setdefault("kernel", {})["version"] = overrides["kernel_version"]

    reference_ref, observed_ref = _image_reference(manifest)
    if reference_ref is None:
        raise PipelineError(
            "IMAGE_REFERENCE_MISSING",
            "images.reference",
            "Manifest does not identify the sharp reference image",
        )
    if observed_ref is None:
        raise PipelineError(
            "IMAGE_OBSERVED_MISSING",
            "images.observed",
            "Manifest does not identify the blurred observation image",
        )
    reference_path = _resolve(root, reference_ref, "images.reference")
    observed_path = _resolve(root, observed_ref, "images.observed")
    assert reference_path is not None and observed_path is not None
    bit_depth = _declared_bit_depth(manifest)
    reference = read_gray_image(reference_path, "images.reference")
    observed = read_gray_image(observed_path, "images.observed")

    if reference["shape"] != observed["shape"]:
        raise PipelineError(
            "IMAGE_SIZE_MISMATCH",
            "images.observed.shape",
            "Reference and observation dimensions differ",
            {
                "reference": reference["shape"],
                "observed": observed["shape"],
            },
        )
    for name, image in (("reference", reference), ("observed", observed)):
        if image["file_bit_depth"] != bit_depth:
            raise PipelineError(
                "BIT_DEPTH_RANGE_MISMATCH",
                f"images.{name}",
                "Declared bit depth does not match the PNG sample representation",
                {
                    "declared_bit_depth": bit_depth,
                    "file_bit_depth": image["file_bit_depth"],
                    "mode": image["mode"],
                    "min_code": image["min_code"],
                    "max_code": image["max_code"],
                },
            )
        max_allowed = (1 << bit_depth) - 1
        if image["min_code"] < 0 or image["max_code"] > max_allowed:
            raise PipelineError(
                "BIT_DEPTH_RANGE_MISMATCH",
                f"images.{name}.data_range",
                "Pixel values exceed the declared bit depth",
                {
                    "declared_bit_depth": bit_depth,
                    "min_code": image["min_code"],
                    "max_code": image["max_code"],
                    "allowed_max": max_allowed,
                },
            )

    noise = _noise_descriptor(manifest, bit_depth)
    warnings: list[dict[str, Any]] = []
    images_meta = _mapping(manifest.get("images"))
    for name, image in (("reference", reference), ("observed", observed)):
        declared_hash = images_meta.get(f"{name}_sha256")
        if declared_hash is not None and str(declared_hash) != image["sha256"]:
            warnings.append(
                {
                    "code": "INPUT_HASH_MISMATCH",
                    "field": f"images.{name}_sha256",
                    "message": "Declared input hash does not match the file; file hash is used",
                    "declared": str(declared_hash),
                    "actual": image["sha256"],
                }
            )

    annotations_ref = _first(
        manifest,
        "annotations",
        "regions",
        "regions_file",
        "target_annotations",
        default=_first(
            _mapping(manifest.get("observation")),
            "annotations",
            "regions_file",
        ),
    )
    if annotations_ref is None:
        raise PipelineError(
            "ANNOTATION_MISSING",
            "annotations",
            "Manifest does not identify the target feature annotations",
        )
    annotations_path = _resolve(root, annotations_ref, "annotations")
    assert annotations_path is not None
    annotations = read_json(annotations_path, "annotations")
    if not isinstance(annotations, dict):
        raise PipelineError(
            "ANNOTATION_FORMAT_INVALID", "annotations", "Annotation file must be an object"
        )
    annotations_version = str(
        _first(annotations, "version", "id", default=f"annotations-{sha256_file(annotations_path)[:12]}")
    )
    regions, fiducials = _normalize_regions(
        annotations, observed["shape"], annotations_version
    )
    annotations_shape = annotations.get("image_shape", annotations.get("image_size"))
    if annotations_shape is not None:
        try:
            shape_values = [int(annotations_shape[0]), int(annotations_shape[1])]
        except (TypeError, ValueError, IndexError) as exc:
            raise PipelineError(
                "ANNOTATION_FORMAT_INVALID",
                "annotations.image_shape",
                "image_shape must be [height, width]",
            ) from exc
        if shape_values != observed["shape"]:
            raise PipelineError(
                "ANNOTATION_SIZE_MISMATCH",
                "annotations.image_shape",
                "Annotation image dimensions differ from the observation",
                {"annotations": shape_values, "observed": observed["shape"]},
            )

    anomalies: list[dict[str, Any]] = list(warnings)
    kernel_params_ref, truth_ref, manifest_kernel_version = _kernel_references(manifest)
    kernel_params: dict[str, Any] | None = None
    kernel_truth: np.ndarray | None = None
    kernel_truth_path: Path | None = None
    kernel_params_path: Path | None = None
    if kernel_params_ref is None:
        anomalies.append(
            {
                "code": "KERNEL_PARAMS_MISSING",
                "field": "kernel.params_file",
                "message": "No kernel parameter file; estimation continues without design metadata",
                "severity": "warning",
            }
        )
    else:
        try:
            kernel_params_path = _resolve(root, kernel_params_ref, "kernel.params_file")
        except PipelineError as exc:
            anomalies.append(
                {
                    **exc.as_dict(),
                    "severity": "warning",
                    "message": "Kernel parameter file missing; estimation continues",
                }
            )
        if kernel_params_path is not None:
            try:
                kernel_params = _parse_kernel_params(kernel_params_path, "kernel.params_file")
            except KernelFormatError as exc:
                anomalies.append({**exc.as_dict(), "severity": "warning"})

    if truth_ref is not None:
        try:
            kernel_truth_path = _resolve(root, truth_ref, "kernel.truth_file")
            if kernel_truth_path is not None:
                kernel_truth = load_kernel_file(kernel_truth_path, "kernel.truth_file")
        except PipelineError as exc:
            anomalies.append(
                {
                    **exc.as_dict(),
                    "severity": "warning",
                    "message": "Kernel truth unavailable; comparison is skipped",
                }
            )
            kernel_truth_path = None

    manifest_kernel = _mapping(manifest.get("kernel"))
    declared_type = _first(manifest_kernel, "type", "kernel_type")
    if (
        declared_type is not None
        and kernel_params is not None
        and str(declared_type).lower() != kernel_params["type"]
    ):
        anomalies.append(
            {
                "code": "KERNEL_TYPE_CONFLICT",
                "field": "kernel.type",
                "message": "Manifest kernel type differs from kernel parameter file",
                "severity": "warning",
                "manifest": str(declared_type),
                "params": kernel_params["type"],
            }
        )

    kernel_version = manifest_kernel_version
    if kernel_version is None and kernel_params is not None:
        kernel_version = kernel_params["version"]
    if kernel_version is None:
        kernel_version = f"kernel-unverified-{observed['sha256'][:12]}"

    tolerances = dict(_mapping(manifest.get("tolerances")))
    if kernel_params is not None:
        params_tolerances = kernel_params.get("design_tolerance")
        if isinstance(params_tolerances, dict):
            merged_kernel = dict(tolerances.get("kernel", {}))
            merged_kernel.update(params_tolerances)
            tolerances["kernel"] = merged_kernel
    tolerances.setdefault(
        "global",
        {"psnr_db_min": 23.0, "ssim_min": 0.70, "edge_sharpness_min": 0.60},
    )
    tolerances.setdefault(
        "kernel",
        {
            "size_min": 7,
            "size_max": 35,
            "support_area_min": 5,
            "support_area_max": 700,
            "area_ratio_min": 0.35,
            "area_ratio_max": 3.0,
            "similarity_min": 0.58,
            "mse_max": 0.018,
            "angle_tolerance_deg": 7.0,
            "angle_stability_max_deg": 12.0,
        },
    )
    tolerances.setdefault("region_overrides", {})

    return LoadedProject(
        root=root,
        manifest_path=manifest_path,
        manifest=manifest,
        reference=reference,
        observed=observed,
        bit_depth=bit_depth,
        noise=noise,
        kernel_params=kernel_params,
        kernel_truth=kernel_truth,
        kernel_truth_path=kernel_truth_path,
        annotations=annotations,
        regions=regions,
        fiducials=fiducials,
        tolerances=tolerances,
        kernel_version=str(kernel_version),
        noise_version=noise["version"],
        annotations_version=annotations_version,
        anomalies=anomalies,
        warnings=warnings,
    )


def validation_payload(project: LoadedProject) -> dict[str, Any]:
    affected_by_anomalies = sorted(
        {
            region["id"]
            for region in project.regions
            if any(
                anomaly.get("code", "").startswith("KERNEL")
                for anomaly in project.anomalies
            )
        }
    )
    for anomaly in project.anomalies:
        if anomaly.get("code", "").startswith("KERNEL"):
            anomaly.setdefault("affected_regions", affected_by_anomalies)
    return {
        "valid": True,
        "status": "warning" if project.anomalies else "ok",
        "checked": {
            "image_shape": project.observed["shape"],
            "image_size_match": project.reference["shape"] == project.observed["shape"],
            "bit_depth": project.bit_depth,
            "reference_file_bit_depth": project.reference["file_bit_depth"],
            "observed_file_bit_depth": project.observed["file_bit_depth"],
            "noise_level": project.noise["level"],
            "noise_sigma_code": project.noise["sigma_code"],
            "kernel_params_loaded": project.kernel_params is not None,
            "kernel_truth_loaded": project.kernel_truth is not None,
            "fiducial_count": len(project.fiducials),
            "region_count": len(project.regions),
        },
        "anomalies": project.anomalies,
        "errors": [],
    }
