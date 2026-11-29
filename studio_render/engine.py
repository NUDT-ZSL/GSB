"""Rendering kernel orchestrating textures, coverage, compositing and edits."""

from __future__ import annotations

import hashlib
import sys
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from . import errors
from .model import Project
from . import texture
from . import raster
from . import text as text_mod
from . import composite
from . import contrast as contrast_mod
from . import revisions as revisions_mod


def frame_hash(frame: np.ndarray) -> str:
    return hashlib.sha256(np.ascontiguousarray(frame).tobytes()).hexdigest()


class RenderEngine:
    def __init__(self, workers: int = 4, tile_byte_budget: int | None = None):
        self.workers = max(1, int(workers))
        self.tile_byte_budget = tile_byte_budget

    # ------------------------------------------------------------------
    # Background texture
    # ------------------------------------------------------------------
    def render_background(self, project: Project, frame_no: int):
        spec = project.frame
        cols, rows = project.tile_grid()
        tile_bytes = texture.estimate_tile_bytes(spec.tile_w, spec.tile_h)
        rejected: list[dict] = []
        if self.tile_byte_budget is not None \
                and tile_bytes > self.tile_byte_budget:
            for ty in range(rows):
                for tx in range(cols):
                    rejected.append({
                        "tile": [tx, ty],
                        "required_bytes": tile_bytes,
                        "budget_bytes": self.tile_byte_budget,
                        "code": errors.ERR_BLOCK_BUDGET_EXCEEDED,
                    })
            return None, rejected

        background = np.zeros((spec.height, spec.width, 3), dtype=np.float64)
        coordinates = [(tx, ty) for ty in range(rows) for tx in range(cols)]

        def work(tile_coord):
            tx, ty = tile_coord
            return tile_coord, texture.render_tile(
                project.skin, spec, frame_no, tx, ty
            )

        results = []
        with ThreadPoolExecutor(max_workers=self.workers) as pool:
            for tile_coord, tile in pool.map(work, coordinates):
                results.append((tile_coord, tile))

        # Block coordinates define assembly order, independent of completion.
        for (tx, ty), tile in results:
            x0 = tx * spec.tile_w
            y0 = ty * spec.tile_h
            h, w = tile.shape[:2]
            background[y0:y0 + h, x0:x0 + w, :] = tile
        return background, rejected

    def render_background_tiles(self, project: Project, frame_no: int,
                                tiles: set[tuple[int, int]]):
        """Re-render only the supplied tile coordinates (requirement 4)."""
        spec = project.frame
        tile_bytes = texture.estimate_tile_bytes(spec.tile_w, spec.tile_h)
        if self.tile_byte_budget is not None \
                and tile_bytes > self.tile_byte_budget:
            return None, [{
                "tile": list(coord),
                "required_bytes": tile_bytes,
                "budget_bytes": self.tile_byte_budget,
                "code": errors.ERR_BLOCK_BUDGET_EXCEEDED,
            } for coord in sorted(tiles)]

        patches: dict[tuple[int, int], np.ndarray] = {}
        coordinates = sorted(tiles)
        with ThreadPoolExecutor(max_workers=self.workers) as pool:
            for (tx, ty), tile in pool.map(
                lambda c: (c, texture.render_tile(
                    project.skin, spec, frame_no, c[0], c[1])),
                coordinates,
            ):
                patches[(tx, ty)] = tile
        return patches, []

    # ------------------------------------------------------------------
    # Coverage + compositing
    # ------------------------------------------------------------------
    def _all_elements(self, project: Project):
        elements = list(project.paths)
        elements.extend(text_mod.text_to_element(spec) for spec in project.texts)
        return sorted(elements, key=lambda element: element.z)

    def rasterize_all(self, project: Project):
        width, height = project.frame.width, project.frame.height
        safe = project.frame.safe_area
        elements = self._all_elements(project)

        def work(element):
            return element.id, element.z, *raster.rasterize_element(
                element, width, height, safe
            )

        records = []
        with ThreadPoolExecutor(max_workers=self.workers) as pool:
            for record in pool.map(work, elements):
                records.append(record)
        records.sort(key=lambda record: record[1])
        return [
            {"id": record[0], "z": record[1],
             "coverage": record[2], "annotations": record[3]}
            for record in records
        ]

    def compose(self, project: Project, background: np.ndarray,
                coverage_records: list[dict]) -> np.ndarray:
        frame = background.copy()
        elements = {element.id: element for element in self._all_elements(project)}
        for record in coverage_records:
            element = elements[record["id"]]
            composite.composite_layer(
                frame, record["coverage"], element.fill,
                project.frame.safe_area,
            )
        return composite.quantize_frame(frame)

    def render_frame(self, project: Project, frame_no: int) -> dict:
        background, rejected = self.render_background(project, frame_no)
        if background is None:
            return {
                "frame": frame_no,
                "ok": False,
                "rejected_tiles": rejected,
                "code": errors.ERR_BLOCK_BUDGET_EXCEEDED,
            }
        records = self.rasterize_all(project)
        composed = self.compose(project, background, records)
        readability = contrast_mod.analyze_project(project, composed)
        return {
            "frame": frame_no,
            "ok": True,
            "background": composite.quantize_frame(background),
            "background_float": background,
            "composed": composed,
            "hash": frame_hash(composed),
            "readability": readability,
            "annotations": {record["id"]: record["annotations"]
                            for record in records if record["annotations"]},
            "rejected_tiles": rejected,
        }

    # ------------------------------------------------------------------
    # Requirement 4: skin / seed revision with localized recompute
    # ------------------------------------------------------------------
    def apply_skin_revision(self, project: Project, revision,
                            full_baseline: dict) -> dict:
        code, reason = revisions_mod.validate_revision(
            project, revision, project.skin.version
        )
        if code != errors.OK:
            print(f"[reject {revision.id}] {reason}", file=sys.stderr)
            return {"revision_id": revision.id, "accepted": False,
                    "code": code, "reason": reason}

        revised = revisions_mod.apply_skin_revision(project, revision)
        affected_tiles, affected_octaves, scope = \
            revisions_mod.skin_dependencies(project, revision)
        frame_no = revision.frame

        patches, rejected = self.render_background_tiles(
            revised, frame_no, affected_tiles
        )
        if patches is None:
            return {"revision_id": revision.id, "accepted": False,
                    "code": errors.ERR_BLOCK_BUDGET_EXCEEDED,
                    "rejected_tiles": rejected}

        partial_background = full_baseline["background_float"].copy()
        spec = revised.frame
        for (tx, ty), tile in patches.items():
            x0 = tx * spec.tile_w
            y0 = ty * spec.tile_h
            h, w = tile.shape[:2]
            partial_background[y0:y0 + h, x0:x0 + w, :] = tile

        records = self.rasterize_all(revised)
        partial_composed = self.compose(
            revised, partial_background, records
        )

        # Independent full re-render of the revised project is the reference.
        full_background, _ = self.render_background(revised, frame_no)
        full_records = self.rasterize_all(revised)
        full_composed = self.compose(revised, full_background, full_records)

        mismatched = int(np.count_nonzero(
            partial_composed != full_composed
        ))
        background_mismatch = int(np.count_nonzero(
            composite.quantize_frame(partial_background)
            != composite.quantize_frame(full_background)
        ))
        readability = contrast_mod.analyze_project(revised, full_composed)
        return {
            "revision_id": revision.id,
            "accepted": True,
            "code": errors.OK,
            "scope": scope,
            "affected_octaves": affected_octaves,
            "affected_tiles": [list(tile) for tile in sorted(affected_tiles)],
            "affected_tile_count": len(affected_tiles),
            "total_tile_count": revised.tile_grid()[0]
            * revised.tile_grid()[1],
            "inconsistent_pixels": mismatched,
            "background_inconsistent_pixels": background_mismatch,
            "partial_hash": frame_hash(partial_composed),
            "full_hash": frame_hash(full_composed),
            "readability": readability,
            "revised_project": revised,
            "frame_hashes": {str(frame_no): frame_hash(full_composed)},
        }

    # ------------------------------------------------------------------
    # Requirement 5: path-only revision with contrast grade transitions
    # ------------------------------------------------------------------
    def apply_path_revision(self, project: Project, revision,
                            baseline_render: dict) -> dict:
        code, reason = revisions_mod.validate_revision(
            project, revision, project.skin.version
        )
        if code != errors.OK:
            print(f"[reject {revision.id}] {reason}", file=sys.stderr)
            return {"revision_id": revision.id, "accepted": False,
                    "code": code, "reason": reason}

        revised = revisions_mod.apply_path_revision(project, revision)
        background = baseline_render["background_float"]
        records = self.rasterize_all(revised)
        composed = self.compose(revised, background, records)

        before = {entry["text_id"]: entry
                  for entry in baseline_render["readability"]}
        after_entries = contrast_mod.analyze_project(revised, composed)
        after = {entry["text_id"]: entry for entry in after_entries}

        langs = revisions_mod.affected_text_langs(
            project, revision.element_id
        )
        transitions = []
        for spec in revised.texts:
            if spec.lang not in langs:
                continue
            old = before[spec.id]
            new = after[spec.id]
            transitions.append({
                "lang": spec.lang,
                "text_id": spec.id,
                "font_size": spec.font_size,
                "grade_before": old["grade"],
                "grade_after": new["grade"],
                "min_contrast_before": old["min_contrast_ratio"],
                "min_contrast_after": new["min_contrast_ratio"],
                "readable_before": old["readable"],
                "readable_after": new["readable"],
                "readability_flipped": old["readable"] != new["readable"],
                "failures_after": new["failures"],
            })
        return {
            "revision_id": revision.id,
            "accepted": True,
            "code": errors.OK,
            "element_id": revision.element_id,
            "affected_langs": langs,
            "transitions": transitions,
            "flips": [t for t in transitions if t["readability_flipped"]],
            "hash": frame_hash(composed),
            "composed": composed,
            "revised_project": revised,
            "frame_hashes": {str(revision.frame): frame_hash(composed)},
        }

    # ------------------------------------------------------------------
    # Requirement 7: crash recovery verification
    # ------------------------------------------------------------------
    def verify_recovery(self, recovered_project: Project,
                        committed_hashes: dict[str, str]) -> dict:
        checks = {}
        for frame_key, expected in committed_hashes.items():
            frame_no = int(frame_key)
            result = self.render_frame(recovered_project, frame_no)
            checks[frame_key] = {
                "expected_hash": expected,
                "actual_hash": result["hash"],
                "pixel_identical": result["hash"] == expected,
            }
        return {
            "frames_checked": len(checks),
            "all_identical": all(item["pixel_identical"]
                                 for item in checks.values()),
            "checks": checks,
        }
