from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Iterable

import numpy as np
from PIL import Image

from .incremental import apply_change, initial_state, scheduled_subtitles
from .model import Project, format_timecode, load_project
from .pipeline import (
    LayoutEngine,
    build_full_state,
    build_incremental_state,
)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _deep_diff(
    expected: Any,
    actual: Any,
    path: str,
    differences: list[dict[str, Any]],
    limit: int = 80,
) -> None:
    if len(differences) >= limit:
        return
    if type(expected) is not type(actual):
        differences.append(
            {
                "field": path,
                "expected": expected,
                "actual": actual,
                "reason": "type_mismatch",
            }
        )
        return
    if isinstance(expected, dict):
        expected_keys = set(expected)
        actual_keys = set(actual)
        for key in sorted(expected_keys - actual_keys):
            differences.append(
                {
                    "field": f"{path}.{key}" if path else str(key),
                    "expected": expected[key],
                    "actual": "<missing>",
                    "reason": "missing_field",
                }
            )
        for key in sorted(actual_keys - expected_keys):
            differences.append(
                {
                    "field": f"{path}.{key}" if path else str(key),
                    "expected": "<missing>",
                    "actual": actual[key],
                    "reason": "extra_field",
                }
            )
            if len(differences) >= limit:
                return
        for key in sorted(expected_keys & actual_keys):
            _deep_diff(
                expected[key],
                actual[key],
                f"{path}.{key}" if path else str(key),
                differences,
                limit,
            )
            if len(differences) >= limit:
                return
        return
    if isinstance(expected, list):
        if len(expected) != len(actual):
            differences.append(
                {
                    "field": f"{path}.length",
                    "expected": len(expected),
                    "actual": len(actual),
                    "reason": "length_mismatch",
                }
            )
        for index, (expected_item, actual_item) in enumerate(zip(expected, actual)):
            _deep_diff(
                expected_item,
                actual_item,
                f"{path}[{index}]",
                differences,
                limit,
            )
            if len(differences) >= limit:
                return
        return
    if expected != actual:
        differences.append(
            {
                "field": path,
                "expected": expected,
                "actual": actual,
                "reason": "value_mismatch",
            }
        )


def compare_artifact_sets(
    expected: Iterable[Any],
    actual: Iterable[Any],
    direction: str,
) -> list[dict[str, Any]]:
    from .pipeline import artifact_truth

    expected_map = {artifact.cue.id: artifact for artifact in expected}
    actual_map = {artifact.cue.id: artifact for artifact in actual}
    mismatches: list[dict[str, Any]] = []
    for cue_id in sorted(set(expected_map) | set(actual_map)):
        if cue_id not in actual_map:
            mismatches.append(
                {
                    "cue_id": cue_id,
                    "field": "<cue>",
                    "expected": "present",
                    "actual": "missing",
                    "direction": direction,
                }
            )
            continue
        if cue_id not in expected_map:
            mismatches.append(
                {
                    "cue_id": cue_id,
                    "field": "<cue>",
                    "expected": "missing",
                    "actual": "present",
                    "direction": direction,
                }
            )
            continue
        differences: list[dict[str, Any]] = []
        _deep_diff(
            artifact_truth(expected_map[cue_id]),
            artifact_truth(actual_map[cue_id]),
            "",
            differences,
        )
        for difference in differences:
            difference["cue_id"] = cue_id
            difference["timecode"] = format_timecode(
                actual_map[cue_id].cue.start_ms
            )
            difference["direction"] = direction
            mismatches.append(difference)
    return mismatches


def compare_truth_state(
    expected: dict[str, Any],
    actual_artifacts: Iterable[Any],
) -> list[dict[str, Any]]:
    from .pipeline import artifact_truth

    expected_cues = expected.get("cues", {})
    actual_cues = {artifact.cue.id: artifact_truth(artifact) for artifact in actual_artifacts}
    mismatches: list[dict[str, Any]] = []
    for cue_id in sorted(set(expected_cues) | set(actual_cues)):
        if cue_id not in actual_cues:
            mismatches.append(
                {
                    "cue_id": cue_id,
                    "field": "<cue>",
                    "expected": "present",
                    "actual": "missing",
                }
            )
            continue
        if cue_id not in expected_cues:
            mismatches.append(
                {
                    "cue_id": cue_id,
                    "field": "<cue>",
                    "expected": "missing",
                    "actual": "present",
                }
            )
            continue
        differences: list[dict[str, Any]] = []
        _deep_diff(expected_cues[cue_id], actual_cues[cue_id], "", differences)
        for difference in differences:
            difference["cue_id"] = cue_id
            difference["timecode"] = actual_cues[cue_id].get("timecode")
            mismatches.append(difference)
    return mismatches


def determinism_check(artifact: Any, engine: LayoutEngine) -> dict[str, Any]:
    first = engine.render(artifact.layout, None)
    second = engine.render(artifact.layout, None)
    first_mapping = [glyph.to_dict() for glyph in first.glyphs]
    second_mapping = [glyph.to_dict() for glyph in second.glyphs]
    ok = (
        first.image_sha256 == second.image_sha256
        and first.image_sha256 == artifact.image_sha256
        and first.pixel_sha256 == second.pixel_sha256
        and first.pixel_sha256 == artifact.render.pixel_sha256
        and first_mapping == second_mapping
    )
    return {
        "ok": ok,
        "cue_id": artifact.cue.id,
        "first_image_sha256": first.image_sha256,
        "second_image_sha256": second.image_sha256,
        "recorded_image_sha256": artifact.image_sha256,
        "first_pixel_sha256": first.pixel_sha256,
        "second_pixel_sha256": second.pixel_sha256,
        "recorded_pixel_sha256": artifact.render.pixel_sha256,
        "glyph_mapping_equal": first_mapping == second_mapping,
    }


def _image_file_check(artifacts: Iterable[Any]) -> dict[str, Any]:
    problems = []
    for artifact in artifacts:
        if not artifact.image_path:
            problems.append({"cue_id": artifact.cue.id, "problem": "no_image_path"})
            continue
        path = Path(artifact.image_path)
        if not path.is_file():
            problems.append(
                {"cue_id": artifact.cue.id, "problem": "missing_file", "path": str(path)}
            )
            continue
        digest = _sha256_bytes(path.read_bytes())
        if digest != artifact.image_sha256:
            problems.append(
                {
                    "cue_id": artifact.cue.id,
                    "problem": "sha_mismatch",
                    "path": str(path),
                    "expected": artifact.image_sha256,
                    "actual": digest,
                }
            )
            continue
        with Image.open(path) as image:
            pixel_digest = _sha256_bytes(
                np.asarray(image.convert("RGBA"), dtype=np.uint8).tobytes()
            )
        if pixel_digest != artifact.render.pixel_sha256:
            problems.append(
                {
                    "cue_id": artifact.cue.id,
                    "problem": "pixel_sha_mismatch",
                    "path": str(path),
                    "expected": artifact.render.pixel_sha256,
                    "actual": pixel_digest,
                }
            )
    return {"ok": not problems, "problems": problems}


def verify_workspace(
    work_root: str | Path,
    project_path: str | Path | None = None,
    truth_path: str | Path | None = None,
    report_path: str | Path | None = None,
) -> dict[str, Any]:
    root = Path(work_root)
    project_file = Path(project_path) if project_path else root / "project.json"
    truth_file = Path(truth_path) if truth_path else root / "ground_truth.json"
    report_file = Path(report_path) if report_path else root / "verification_report.json"
    project = load_project(project_file)
    with truth_file.open("r", encoding="utf-8") as handle:
        truth = json.load(handle)

    engine = LayoutEngine()
    state = initial_state(project)
    previous = None
    states_report: list[dict[str, Any]] = []
    all_ok = True
    for index in range(len(project.changes) + 1):
        if index == 0:
            state_id = "state_000_initial"
            application = None
            affected = {cue.id for cue in scheduled_subtitles(project, state)}
            previous_state_id = None
        else:
            application = apply_change(project, state, project.changes[index - 1])
            state = application.state
            state_id = f"state_{index:03d}_{application.change_id}"
            affected = set(application.affected_cue_ids)
            previous_state_id = states_report[-1]["state_id"]

        incremental = build_incremental_state(
            project,
            state,
            engine,
            previous=previous,
            affected_ids=affected,
            image_dir=root / "verification_images" / state_id,
            state_id=state_id,
            previous_state_id=previous_state_id,
        )
        full = build_full_state(project, state, engine, image_dir=None, state_id=state_id)
        comparison = compare_artifact_sets(
            expected=full,
            actual=incremental,
            direction="full_to_incremental",
        )
        expected_state = truth.get("states", {}).get(state_id)
        if expected_state is None:
            truth_comparison = [
                {
                    "cue_id": "<state>",
                    "field": "<state>",
                    "expected": "present",
                    "actual": "missing",
                }
            ]
        else:
            truth_comparison = compare_truth_state(expected_state, full)
        images = _image_file_check(incremental)
        deterministic = determinism_check(incremental[0], engine)
        state_ok = (
            not comparison
            and not truth_comparison
            and images["ok"]
            and deterministic["ok"]
        )
        all_ok = all_ok and state_ok
        states_report.append(
            {
                "state_id": state_id,
                "ok": state_ok,
                "incremental_vs_full": {
                    "ok": not comparison,
                    "mismatch_count": len(comparison),
                    "mismatches": comparison,
                },
                "truth_comparison": {
                    "ok": not truth_comparison,
                    "mismatch_count": len(truth_comparison),
                    "mismatches": truth_comparison,
                },
                "image_files": images,
                "pixel_determinism": deterministic,
            }
        )
        previous = incremental

    report = {
        "ok": all_ok,
        "project": str(project_file),
        "truth": str(truth_file),
        "state_count": len(states_report),
        "states": states_report,
    }
    report_file = Path(report_file)
    report_file.parent.mkdir(parents=True, exist_ok=True)
    report_file.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return report
