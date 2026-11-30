"""Reference-image validation and deterministic fallback selection."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from PIL import Image

from .image_utils import ensure_rgb


class ReferenceResolver:
    def __init__(self, reference_root: str | Path, expected_size: tuple[int, int]):
        self.reference_root = Path(reference_root)
        self.expected_size = (int(expected_size[0]), int(expected_size[1]))
        self.manifest_path = self.reference_root / "manifest.json"
        self.manifest = self._load_manifest()
        self._validation_cache: dict[str, dict[str, Any]] = {}

    def _load_manifest(self) -> dict[str, Any]:
        with self.manifest_path.open("r", encoding="utf-8") as handle:
            manifest = json.load(handle)
        manifest.setdefault("characters", {})
        manifest.setdefault("scenes", {})
        manifest.setdefault("default_scene", "scenes/default.png")
        return manifest

    def manifest_fingerprint(self) -> str:
        entries: list[str] = []
        for category in ("characters", "scenes"):
            for name, relative_path in sorted(self.manifest[category].items()):
                path = self._safe_path(relative_path)
                digest = hashlib.sha256()
                if path.exists():
                    with path.open("rb") as handle:
                        for block in iter(lambda: handle.read(65536), b""):
                            digest.update(block)
                else:
                    digest.update(b"missing")
                entries.append(f"{category}:{name}:{relative_path}:{digest.hexdigest()}")
        default_path = self.manifest["default_scene"]
        path = self._safe_path(default_path)
        digest = hashlib.sha256()
        if path.exists():
            with path.open("rb") as handle:
                for block in iter(lambda: handle.read(65536), b""):
                    digest.update(block)
        entries.append(f"default_scene:{default_path}:{digest.hexdigest()}")
        style_path = str(self.manifest.get("style") or "")
        if style_path:
            style_digest = hashlib.sha256()
            candidate = self._safe_path(style_path)
            if candidate.exists():
                with candidate.open("rb") as handle:
                    for block in iter(lambda: handle.read(65536), b""):
                        style_digest.update(block)
            entries.append(f"style:{style_path}:{style_digest.hexdigest()}")
        return hashlib.sha256("\n".join(entries).encode("utf-8")).hexdigest()

    def _safe_path(self, relative_path: str) -> Path:
        candidate = (self.reference_root / relative_path).resolve()
        if not candidate.is_relative_to(self.reference_root.resolve()):
            raise ValueError(f"reference path escapes data directory: {relative_path}")
        return candidate

    def _inspect(self, relative_path: str) -> dict[str, Any]:
        cached = self._validation_cache.get(relative_path)
        if cached is not None:
            return cached
        result: dict[str, Any] = {
            "relative_path": relative_path,
            "valid": False,
            "reason_code": None,
            "size": None,
            "format": None,
        }
        try:
            path = self._safe_path(relative_path)
            if not path.exists():
                result["reason_code"] = "REFERENCE_FILE_MISSING"
                self._validation_cache[relative_path] = result
                return result
            with Image.open(path) as image:
                result["format"] = image.format
                result["size"] = [int(image.width), int(image.height)]
                if image.format != "PNG":
                    result["reason_code"] = "REFERENCE_FORMAT_UNSUPPORTED"
                elif (image.width, image.height) != self.expected_size:
                    result["reason_code"] = "REFERENCE_INVALID_SIZE"
                else:
                    image.load()
                    result["valid"] = True
                    result["mode"] = image.mode
        except Exception as exc:  # pragma: no cover - defensive corruption path
            result["reason_code"] = "REFERENCE_UNREADABLE"
            result["error"] = str(exc)
        self._validation_cache[relative_path] = result
        return result

    def _selected_reference(
        self,
        kind: str,
        relative_path: str,
    ) -> dict[str, Any]:
        inspection = self._inspect(relative_path)
        if not inspection["valid"]:
            raise ValueError(
                f"selected {kind} reference is invalid: {relative_path}"
            )
        return {
            "kind": kind,
            "relative_path": relative_path,
            "absolute_path": str(self._safe_path(relative_path)),
            "size": inspection["size"],
            "format": inspection["format"],
        }

    def resolve_style_reference(self) -> dict[str, Any]:
        relative_path = str(self.manifest.get("style") or "")
        if not relative_path:
            raise ValueError("reference manifest does not configure style")
        return self._selected_reference("style", relative_path)

    def resolve_scene(self, location: str) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        relative_path = self.manifest["scenes"].get(location)
        if relative_path:
            inspection = self._inspect(relative_path)
            if inspection["valid"]:
                return self._selected_reference("scene", relative_path), None
            reason = "SCENE_REFERENCE_INVALID"
            detail = inspection
        else:
            reason = "SCENE_REFERENCE_MISSING"
            detail = {"requested_location": location}
        default_relative = self.manifest["default_scene"]
        default_inspection = self._inspect(default_relative)
        if default_inspection["valid"]:
            selected = self._selected_reference("scene", default_relative)
            return selected, {
                "reason_code": reason,
                "detail": detail,
                "selected_reference": default_relative,
                "fallback_reference": default_relative,
            }
        raise ValueError(
            f"no usable scene reference for {location!r}; default scene is invalid"
        )

    def resolve_for_shot(self, shot: dict[str, Any]) -> dict[str, Any]:
        character_name = shot.get("character") or ""
        degradation: dict[str, Any] | None = None
        character_reference: dict[str, Any] | None = None

        if not character_name:
            degradation = {
                "reason_code": "MISSING_SUBJECT",
                "detail": {"message": "镜头主体缺失，按业务规则降级为场景参考。"},
            }
        else:
            relative_path = self.manifest["characters"].get(character_name)
            if not relative_path:
                degradation = {
                    "reason_code": "CHARACTER_REFERENCE_MISSING",
                    "detail": {"requested_character": character_name},
                }
            else:
                inspection = self._inspect(relative_path)
                if inspection["valid"]:
                    character_reference = self._selected_reference(
                        "character", relative_path
                    )
                else:
                    degradation = {
                        "reason_code": inspection["reason_code"]
                        or "CHARACTER_REFERENCE_INVALID",
                        "detail": {
                            "requested_character": character_name,
                            "reference": relative_path,
                            "expected_size": list(self.expected_size),
                            "actual": inspection,
                        },
                    }

        scene_reference, scene_fallback = self.resolve_scene(
            shot.get("location") or ""
        )
        selected = character_reference or scene_reference
        result: dict[str, Any] = {
            "character_reference": character_reference,
            "scene_reference": scene_reference,
            "selected_reference": selected,
            "reference_kind": "character" if character_reference else "scene",
            "degraded": degradation is not None,
            "degradation": None,
        }
        if degradation is not None:
            degradation = dict(degradation)
            degradation.update(
                {
                    "shot_ordinal": shot["ordinal"],
                    "shot_number": shot["shot_number"],
                    "shot_id": shot["shot_id"],
                    "requested_character": character_name or None,
                    "affected_shots": [shot["shot_id"]],
                    "selected_reference": selected["relative_path"],
                }
            )
            if scene_fallback:
                degradation["scene_fallback"] = scene_fallback
            result["degradation"] = degradation

        return result

    @staticmethod
    def load_reference(reference: dict[str, Any]) -> Image.Image:
        with Image.open(reference["absolute_path"]) as image:
            return ensure_rgb(image).copy()
