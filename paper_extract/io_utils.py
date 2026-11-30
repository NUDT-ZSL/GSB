"""Manifest discovery and tolerant parsing of OCR/caption inputs."""

from __future__ import annotations

import json
import re
import os
from pathlib import Path
from typing import Any, Iterable

from .errors import (
    E_INVALID_CAPTIONS,
    E_INVALID_MANIFEST,
    E_INVALID_OCR,
    E_MISSING_IMAGE,
    E_MISSING_OCR,
    InputError,
)
from .geometry import BBox
from .models import CaptionCandidate, DocumentSpec, OCRLine
from .text_utils import (
    FIGURE_CN_RE,
    FIGURE_RE,
    TABLE_CN_RE,
    TABLE_RE,
    caption_kind,
    caption_label,
    normalize_label,
)


IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}
QUALITY_SUFFIX_RE = re.compile(r"(?i)[_-](?:q|quality)(\d+)$")
SEQUENCE_RE = re.compile(r"(\d+)")


def load_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise InputError(E_INVALID_MANIFEST, f"cannot read JSON {path}: {exc}") from exc


def write_json(path: Path, payload: Any) -> None:
    """Write JSON atomically so an interrupted batch leaves no partial file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp")
    try:
        temporary.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=False) + "\n",
            encoding="utf-8",
        )
        os.replace(temporary, path)
    except OSError as exc:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        raise InputError("E_OUTPUT_WRITE", f"cannot write output {path}: {exc}", stage="output") from exc


def _resolve_path(value: str | None, base: Path) -> Path | None:
    if not value:
        return None
    path = Path(value)
    return path if path.is_absolute() else (base / path).resolve()


def _infer_quality(stem: str) -> tuple[str, str]:
    match = QUALITY_SUFFIX_RE.search(stem)
    if match:
        return f"q{match.group(1)}", stem[: match.start()]
    return "original", stem


def _infer_sequence(value: str, fallback: int) -> int:
    match = SEQUENCE_RE.search(value)
    return int(match.group(1)) if match else fallback


def _manifest_files(root: Path) -> list[Path]:
    candidates: list[Path] = []
    for name in ("manifest.json", "dataset.json"):
        path = root / name
        if path.is_file():
            candidates.append(path)
    candidates.extend(sorted(root.rglob("*.manifest.json")))
    # A nested ordinary manifest.json is also useful for multi-paper folders.
    candidates.extend(sorted(root.rglob("manifest.json")))
    seen: set[Path] = set()
    unique = []
    for path in candidates:
        resolved = path.resolve()
        if resolved not in seen:
            seen.add(resolved)
            unique.append(resolved)
    return unique


def discover_documents(root: Path) -> list[DocumentSpec]:
    root = root.resolve()
    if root.is_file():
        if root.suffix.lower() == ".json":
            return _documents_from_manifest(root)
        if root.suffix.lower() in IMAGE_EXTENSIONS:
            root = root.parent
        else:
            raise InputError(E_INVALID_MANIFEST, f"unsupported input path: {root}")
    if not root.exists():
        raise InputError(E_INVALID_MANIFEST, f"input path does not exist: {root}")
    manifests = _manifest_files(root)
    if manifests:
        documents: list[DocumentSpec] = []
        for manifest in manifests:
            documents.extend(_documents_from_manifest(manifest))
        return _deduplicate_specs(documents)
    return _discover_from_images(root)


def _documents_from_manifest(manifest_path: Path) -> list[DocumentSpec]:
    try:
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise InputError(E_INVALID_MANIFEST, f"cannot read manifest {manifest_path}: {exc}") from exc
    if isinstance(payload, list):
        pages = payload
        paper_id = manifest_path.parent.name
    elif isinstance(payload, dict):
        pages = payload.get("pages", payload.get("documents"))
        paper_id = str(payload.get("paper_id") or payload.get("id") or manifest_path.parent.name)
    else:
        raise InputError(E_INVALID_MANIFEST, f"manifest root must be an object or array: {manifest_path}")
    if not isinstance(pages, list) or not pages:
        raise InputError(E_INVALID_MANIFEST, f"manifest has no non-empty pages/documents array: {manifest_path}")

    base = manifest_path.parent
    specs: list[DocumentSpec] = []
    for index, page in enumerate(pages, start=1):
        if not isinstance(page, dict):
            raise InputError(E_INVALID_MANIFEST, f"page entry {index} is not an object: {manifest_path}")
        image_value = page.get("image") or page.get("image_path")
        if not image_value:
            raise InputError(E_INVALID_MANIFEST, f"page entry {index} has no image: {manifest_path}")
        image_path = _resolve_path(str(image_value), base)
        if image_path is None:
            raise InputError(E_INVALID_MANIFEST, f"page entry {index} has an invalid image path")
        image_stem = image_path.stem
        inferred_quality, inferred_logical = _infer_quality(image_stem)
        quality = str(page.get("quality") or inferred_quality)
        logical_page_id = str(page.get("logical_page_id") or page.get("page_id") or inferred_logical)
        sequence = int(page.get("sequence") or page.get("page_number") or _infer_sequence(logical_page_id, index))
        sample_id = str(page.get("sample_id") or image_stem)
        ocr_path = _resolve_path(page.get("ocr") or page.get("ocr_path"), base)
        captions_value = page.get("captions")
        captions_path = None
        if not isinstance(captions_value, list):
            captions_path = _resolve_path(captions_value or page.get("captions_path"), base)
        captions_inline = page.get("caption_candidates")
        if captions_inline is None and isinstance(captions_value, list):
            captions_inline = captions_value
        ocr_inline = page.get("ocr_lines")
        if ocr_inline is not None:
            ocr_path = None
        specs.append(
            DocumentSpec(
                sample_id=sample_id,
                page_id=sample_id,
                logical_page_id=logical_page_id,
                sequence=sequence,
                quality=quality,
                image_path=image_path,
                ocr_path=ocr_path,
                captions_path=captions_path,
                captions_inline=captions_inline if isinstance(captions_inline, list) else None,
                ocr_inline=ocr_inline,
                paper_id=str(page.get("paper_id") or paper_id),
                manifest_dir=base,
            )
        )
    return specs


def _discover_from_images(root: Path) -> list[DocumentSpec]:
    images = [
        path for path in sorted(root.rglob("*"))
        if path.is_file() and path.suffix.lower() in IMAGE_EXTENSIONS and "output" not in path.parts
    ]
    if not images:
        raise InputError(E_MISSING_IMAGE, f"no page images found in {root}")
    specs: list[DocumentSpec] = []
    for index, image_path in enumerate(images, start=1):
        stem = image_path.stem
        quality, logical_page_id = _infer_quality(stem)
        ocr_path = _find_sidecar(image_path, (".ocr.json", ".ocr.txt"))
        captions_path = _find_sidecar(image_path, (".captions.json", ".caption.json", ".titles.json"))
        paper_id = image_path.parent.name
        specs.append(
            DocumentSpec(
                sample_id=stem,
                page_id=stem,
                logical_page_id=logical_page_id,
                sequence=_infer_sequence(logical_page_id, index),
                quality=quality,
                image_path=image_path,
                ocr_path=ocr_path,
                captions_path=captions_path,
                captions_inline=None,
                ocr_inline=None,
                paper_id=paper_id,
                manifest_dir=image_path.parent,
            )
        )
    return specs


def _find_sidecar(image_path: Path, suffixes: tuple[str, ...]) -> Path | None:
    for suffix in suffixes:
        candidate = image_path.with_suffix(suffix)
        if candidate.is_file():
            return candidate
    for folder_name in ("ocr", "captions"):
        folder = image_path.parent / folder_name
        if not folder.is_dir():
            continue
        for suffix in suffixes:
            candidate = folder / f"{image_path.stem}{suffix}"
            if candidate.is_file():
                return candidate
    return None


def _deduplicate_specs(specs: Iterable[DocumentSpec]) -> list[DocumentSpec]:
    result: list[DocumentSpec] = []
    seen: set[tuple[str, str, str]] = set()
    for spec in specs:
        key = (spec.paper_id, spec.logical_page_id, spec.quality)
        if key in seen:
            continue
        seen.add(key)
        result.append(spec)
    return result


def load_ocr(path: Path | None, inline: list[dict[str, Any]] | dict[str, Any] | None) -> list[OCRLine]:
    if inline is not None:
        payload = inline
    elif path is not None:
        if not path.exists():
            raise InputError(E_MISSING_OCR, f"OCR file does not exist: {path}")
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise InputError(E_INVALID_OCR, f"cannot read OCR file {path}: {exc}") from exc
    else:
        raise InputError(E_MISSING_OCR, "page has no OCR lines or OCR file")

    if isinstance(payload, list):
        raw_lines = payload
    elif isinstance(payload, dict):
        raw_lines = payload.get("lines", payload.get("items", payload.get("text_lines")))
        if raw_lines is None and isinstance(payload.get("ocr"), list):
            raw_lines = payload["ocr"]
    else:
        raise InputError(E_INVALID_OCR, "OCR root must be an array or an object containing lines")
    if not isinstance(raw_lines, list):
        raise InputError(E_INVALID_OCR, "OCR lines must be an array")

    lines: list[OCRLine] = []
    for index, item in enumerate(raw_lines, start=1):
        if not isinstance(item, dict):
            continue
        text = item.get("text", item.get("content", item.get("value", "")))
        if not isinstance(text, str) or not text.strip():
            continue
        bbox_value = item.get("bbox", item.get("box", item.get("rect")))
        try:
            bbox = _parse_bbox(bbox_value)
        except ValueError:
            continue
        confidence = _safe_confidence(item.get("confidence", item.get("score", 1.0)))
        lines.append(
            OCRLine(
                id=str(item.get("id") or f"ocr_{index:04d}"),
                text=text.strip(),
                bbox=bbox,
                confidence=confidence,
            )
        )
    return lines


def load_captions(
    path: Path | None,
    inline: list[dict[str, Any]] | None,
    *,
    page_keys: Iterable[str] = (),
) -> list[CaptionCandidate]:
    if inline is not None:
        payload: Any = inline
    elif path is not None:
        if not path.exists():
            raise InputError(E_INVALID_CAPTIONS, f"caption file does not exist: {path}")
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise InputError(E_INVALID_CAPTIONS, f"cannot read caption file {path}: {exc}") from exc
    else:
        return []

    if isinstance(payload, dict):
        if isinstance(payload.get("pages"), dict):
            page_payload = None
            for key in page_keys:
                if key in payload["pages"]:
                    page_payload = payload["pages"][key]
                    break
            if page_payload is None and len(payload["pages"]) == 1:
                page_payload = next(iter(payload["pages"].values()))
            payload = page_payload if page_payload is not None else []
        elif isinstance(payload.get("candidates"), list):
            payload = payload["candidates"]
        elif isinstance(payload.get("captions"), list):
            payload = payload["captions"]
        elif isinstance(payload.get("titles"), list):
            payload = payload["titles"]
        else:
            payload = []
    if not isinstance(payload, list):
        raise InputError(E_INVALID_CAPTIONS, "caption candidates must be an array")

    candidates: list[CaptionCandidate] = []
    for index, item in enumerate(payload, start=1):
        if not isinstance(item, dict):
            continue
        text = item.get("text", item.get("caption", item.get("content", "")))
        if not isinstance(text, str) or not text.strip():
            continue
        bbox_value = item.get("bbox", item.get("box", item.get("rect")))
        try:
            bbox = _parse_bbox(bbox_value)
        except ValueError:
            continue
        kind_value = str(item.get("kind", item.get("type", item.get("target_type", "")))).lower()
        if kind_value in {"fig", "figure", "图表", "图", "plot", "image"}:
            kind = "figure"
        elif kind_value in {"tab", "table", "表格", "表"}:
            kind = "table"
        else:
            kind = caption_kind(text)
        if kind not in {"figure", "table"}:
            continue
        label = normalize_label(str(item.get("label"))) if item.get("label") else caption_label(text, kind)
        candidates.append(
            CaptionCandidate(
                id=str(item.get("id") or f"caption_{index:04d}"),
                kind=kind,
                text=text.strip(),
                bbox=bbox,
                confidence=_safe_confidence(item.get("confidence", item.get("score", 1.0))),
                label=label,
                raw=item,
            )
        )
    return candidates


def derive_caption_candidates(lines: Iterable[OCRLine]) -> list[CaptionCandidate]:
    reference_verbs = {
        "show", "shows", "shown", "present", "presents", "report", "reports",
        "list", "lists", "compare", "compares", "illustrate", "illustrates",
        "confirm", "confirms", "summarize", "summarizes", "describe", "describes",
        "give", "gives", "contain", "contains", "continued", "extend", "extends",
    }
    candidates: list[CaptionCandidate] = []
    for line in lines:
        kind = caption_kind(line.text)
        if kind is None:
            continue
        if len(line.text) > 500:
            continue
        pattern = FIGURE_RE if kind == "figure" else TABLE_RE
        chinese_pattern = FIGURE_CN_RE if kind == "figure" else TABLE_CN_RE
        match = pattern.match(line.text.strip())
        if match is None:
            match = chinese_pattern.match(line.text.strip())
        if match is None:
            continue
        remainder = line.text.strip()[match.end():].strip()
        if remainder and remainder[0] not in ".:-—–([":
            first_token = re.split(r"\s+", remainder, maxsplit=1)[0].strip(".,:;()[]").lower()
            if first_token in reference_verbs:
                continue
        candidates.append(
            CaptionCandidate(
                id=f"derived_{line.id}",
                kind=kind,
                text=line.text,
                bbox=line.bbox,
                confidence=line.confidence,
                label=caption_label(line.text, kind),
                raw={"derived": True, "ocr_line_id": line.id},
            )
        )
    return candidates


def _parse_bbox(value: Any) -> BBox:
    if isinstance(value, dict):
        if all(key in value for key in ("x", "y", "width", "height")):
            x, y = float(value["x"]), float(value["y"])
            return BBox(x, y, x + float(value["width"]), y + float(value["height"]))
        if all(key in value for key in ("left", "top", "right", "bottom")):
            return BBox(float(value["left"]), float(value["top"]), float(value["right"]), float(value["bottom"]))
        if "x0" in value:
            return BBox(float(value["x0"]), float(value["y0"]), float(value["x1"]), float(value["y1"]))
    if isinstance(value, list) and len(value) == 4:
        if isinstance(value[0], (list, tuple)):
            points = [tuple(float(item) for item in point) for point in value]
            xs, ys = [point[0] for point in points], [point[1] for point in points]
            return BBox(min(xs), min(ys), max(xs), max(ys))
        return BBox.from_value(value)
    raise ValueError("unsupported bbox")


def _safe_confidence(value: Any) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return 1.0
    if result > 1.0:
        result /= 100.0
    return max(0.0, min(1.0, result))
