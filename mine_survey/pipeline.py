"""End-to-end run orchestration and incremental acceptance helpers."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any, Iterable

from .cache import GeometryCache
from .checks import run_checks
from .errors import E_DETERMINISM, ValidationError
from .export import write_geojson, write_svg
from .geometry import build_axis, build_mesh
from .model import validate_project
from .report import build_report, report_markdown
from .sample import adjusted_copy, write_sample
from .strokes import build_strokes
from .util import (
    canonical_json,
    clean_value,
    sha256_file,
    write_json,
    write_text,
)

GEOMETRY_FILES = ("axis.json", "mesh.json", "strokes.json")


def _cache_root(path: str | Path) -> Path:
    candidate = Path(path)
    if candidate.name == "cache":
        return candidate
    if (candidate / "cache").is_dir():
        return candidate / "cache"
    return candidate


def _section_map(project: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {section["id"]: section for section in project["sections"]}


def _changed_sections(
    previous: dict[str, Any] | None,
    current: dict[str, Any],
) -> list[str]:
    if previous is None:
        return sorted(section["id"] for section in current["sections"])
    before = _section_map(previous)
    after = _section_map(current)
    changed = []
    for section_id in sorted(set(before) | set(after)):
        if canonical_json(before.get(section_id)) != canonical_json(after.get(section_id)):
            changed.append(section_id)
    return changed


def _file_hashes(directory: Path) -> dict[str, str]:
    return {
        name: sha256_file(directory / name)
        for name in GEOMETRY_FILES
        if (directory / name).is_file()
    }


def _compare_geometry_directories(
    current: Path,
    reference: Path | None,
) -> tuple[bool, dict[str, Any]]:
    if reference is None:
        return True, {"reference": None}
    current_hashes = _file_hashes(current)
    reference_hashes = _file_hashes(reference)
    matches = {
        name: current_hashes.get(name) == reference_hashes.get(name)
        for name in GEOMETRY_FILES
    }
    return all(matches.values()), {
        "reference": str(reference.resolve()),
        "current_hashes": current_hashes,
        "reference_hashes": reference_hashes,
        "file_matches": matches,
    }


def _cache_namespaces(cache: GeometryCache, prefix: str) -> list[str]:
    values = list(cache.reused.values())
    return sorted(
        {
            value[len(prefix) :]
            for value in values
            if value.startswith(prefix)
        }
    )


def run_analysis(
    project: dict[str, Any],
    truth: dict[str, Any] | None,
    out_dir: str | Path,
    *,
    cache_sources: Iterable[str | Path] = (),
    previous_project: dict[str, Any] | None = None,
    reference_out: str | Path | None = None,
) -> dict[str, Any]:
    """Run validation-to-report pipeline and write all local artifacts."""
    normalized = validate_project(project)
    previous_normalized = (
        validate_project(previous_project) if previous_project is not None else None
    )
    if truth is not None and truth.get("project_id") not in {
        None,
        normalized["project_id"],
    }:
        raise ValidationError(
            "E109_TRUTH_MISMATCH",
            "truth project_id does not match project",
            "$.truth.project_id",
        )
    target = Path(out_dir)
    target.mkdir(parents=True, exist_ok=True)
    cache_dirs = [_cache_root(source) for source in cache_sources]
    cache = GeometryCache(target / "cache", cache_dirs)

    axis = build_axis(normalized, cache)
    mesh = build_mesh(normalized, axis, cache)
    strokes = build_strokes(normalized, axis, cache)
    checks = run_checks(normalized, axis, mesh, strokes)

    write_json(target / "axis.json", axis)
    write_json(target / "mesh.json", mesh)
    write_json(target / "strokes.json", strokes)
    write_json(target / "checks.json", checks)

    reference_path = Path(reference_out) if reference_out is not None else None
    geometry_consistent, comparison = _compare_geometry_directories(
        target, reference_path
    )
    changed = _changed_sections(previous_normalized, normalized)
    altered_config = (
        previous_normalized is None
        or canonical_json(previous_normalized.get("config"))
        != canonical_json(normalized["config"])
    )
    incremental = {
        "schema": "mine-survey-incremental/v1",
        "project_id": normalized["project_id"],
        "mode": (
            "incremental"
            if previous_project is not None or cache_dirs
            else "full"
        ),
        "cache_sources": [str(path.resolve()) for path in cache_dirs],
        "cache": cache.stats(),
        "changed_section_ids": changed,
        "config_changed": altered_config,
        "reused_mesh_spans": _cache_namespaces(cache, "mesh_span:"),
        "recomputed_mesh_spans": sorted(
            value[len("mesh_span:") :]
            for value in cache.computed.values()
            if value.startswith("mesh_span:")
        ),
        "reused_stroke_segments": sorted(
            set(_cache_namespaces(cache, "stroke_branch_layer:"))
            | set(_cache_namespaces(cache, "stroke_layer_network:"))
        ),
        "recomputed_stroke_segments": sorted(
            {
                value
                for value in cache.computed.values()
                if value.startswith(
                    ("stroke_branch_layer:", "stroke_layer_network:")
                )
            }
        ),
        "geometry_consistent": geometry_consistent,
        "comparison": comparison,
        "geometry_hashes": _file_hashes(target),
    }
    write_json(target / "incremental.json", incremental)

    report = build_report(
        normalized,
        truth,
        axis,
        mesh,
        strokes,
        checks,
        incremental=incremental,
    )
    write_json(target / "report.json", report)
    write_text(target / "report.md", report_markdown(report))
    write_geojson(target / "survey_map.geojson", normalized, axis, strokes)
    write_svg(
        str(target / "survey_display.svg"),
        normalized,
        axis,
        mesh,
        strokes,
        report,
    )
    write_json(
        target / "cache_manifest.json",
        {
            "schema": "mine-survey-cache-manifest/v1",
            "project_id": normalized["project_id"],
            "cache": cache.stats(),
        },
    )
    summary = {
        "schema": "mine-survey-run-summary/v1",
        "project_id": normalized["project_id"],
        "status": report["status"],
        "overall_pass": report["overall_pass"],
        "outputs": {
            "axis": "axis.json",
            "mesh": "mesh.json",
            "strokes": "strokes.json",
            "checks": "checks.json",
            "report_json": "report.json",
            "report_markdown": "report.md",
            "display": "survey_display.svg",
            "geojson": "survey_map.geojson",
            "incremental": "incremental.json",
        },
        "geometry_hashes": _file_hashes(target),
        "qc": checks["summary"],
        "incremental": {
            "mode": incremental["mode"],
            "geometry_consistent": geometry_consistent,
            "reused_mesh_span_count": len(incremental["reused_mesh_spans"]),
            "recomputed_mesh_span_count": len(incremental["recomputed_mesh_spans"]),
        },
    }
    write_json(target / "run_summary.json", summary)
    return summary


def _invalid_projects(project: dict[str, Any]) -> dict[str, dict[str, Any]]:
    chainage = clean_value(copy.deepcopy(project))
    chainage["centerline_points"][0]["chainage"] = (
        chainage["centerline_points"][1]["chainage"] + 2.0
    )
    confidence = clean_value(copy.deepcopy(project))
    confidence["centerline_points"][1]["confidence"] = 1.4
    reference = clean_value(copy.deepcopy(project))
    reference["sections"][0]["centerline_ref"] = "DOES-NOT-EXIST"
    return {
        "chainage": chainage,
        "confidence": confidence,
        "reference": reference,
    }


def run_demo(
    out_dir: str | Path,
    *,
    seed: int = 20261129,
    profile: str = "standard",
) -> dict[str, Any]:
    """Execute the full deterministic + invalid + incremental acceptance flow."""
    root = Path(out_dir)
    root.mkdir(parents=True, exist_ok=True)
    sample_dir = root / "sample"
    project_path, truth_path = write_sample(sample_dir, seed=seed, profile=profile)
    project = json.loads(project_path.read_text(encoding="utf-8"))
    truth = json.loads(truth_path.read_text(encoding="utf-8"))

    full_dir = root / "full"
    full_summary = run_analysis(project, truth, full_dir)

    # Exercise all stable business error codes without mutating the sample.
    invalid_dir = root / "invalid"
    invalid_results = []
    invalid_codes = {
        "chainage": "E102_CHAINAGE_MONOTONIC",
        "confidence": "E104_CONFIDENCE_RANGE",
        "reference": "E105_SECTION_REFERENCE",
    }
    for name, invalid_project in _invalid_projects(project).items():
        write_json(invalid_dir / f"{name}.json", invalid_project)
        try:
            validate_project(invalid_project)
        except Exception as exc:  # noqa: BLE001 - report the business error
            code = getattr(exc, "code", "E900_INTERNAL")
            invalid_results.append(
                {
                    "case": name,
                    "expected_code": invalid_codes[name],
                    "actual_code": code,
                    "rejected": code == invalid_codes[name],
                }
            )
        else:
            invalid_results.append(
                {
                    "case": name,
                    "expected_code": invalid_codes[name],
                    "actual_code": None,
                    "rejected": False,
                }
            )

    adjusted_path = root / "adjusted" / "project.json"
    adjusted = adjusted_copy(project, section_id="SEC-M-06", chainage=48.8)
    write_json(adjusted_path, adjusted)

    incremental_dir = root / "incremental"
    incremental_summary = run_analysis(
        adjusted,
        truth,
        incremental_dir,
        cache_sources=[full_dir],
        previous_project=project,
    )
    full_adjusted_dir = root / "full_adjusted"
    full_adjusted_summary = run_analysis(
        adjusted,
        truth,
        full_adjusted_dir,
        previous_project=project,
    )
    inc_hashes = _file_hashes(incremental_dir)
    full_hashes = _file_hashes(full_adjusted_dir)
    geometry_equal = inc_hashes == full_hashes
    if not geometry_equal:
        raise ValidationError(
            E_DETERMINISM,
            "incremental geometry differs from a clean full recomputation",
            "$.incremental",
            {"incremental": inc_hashes, "full": full_hashes},
        )

    critical_project_path, critical_truth_path = write_sample(
        root / "critical" / "sample",
        seed=seed,
        profile="critical",
    )
    critical_project = json.loads(
        critical_project_path.read_text(encoding="utf-8")
    )
    critical_truth = json.loads(critical_truth_path.read_text(encoding="utf-8"))
    run_analysis(
        critical_project,
        critical_truth,
        root / "critical" / "run",
    )
    critical_checks = json.loads(
        (root / "critical" / "run" / "checks.json").read_text(encoding="utf-8")
    )
    critical_detected = critical_checks["summary"]["coverage_gap_count"] >= 2

    acceptance = {
        "schema": "mine-survey-acceptance/v1",
        "seed": seed,
        "profile": profile,
        "sample": {
            "project": str(project_path.relative_to(root)),
            "truth": str(truth_path.relative_to(root)),
            "project_sha256": sha256_file(project_path),
            "truth_sha256": sha256_file(truth_path),
        },
        "full_run": {
            **full_summary,
            "directory": str(full_dir.relative_to(root)),
        },
        "invalid_cases": invalid_results,
        "critical_detection": {
            "sample": str(
                critical_project_path.relative_to(root)
            ),
            "coverage_gap_count": critical_checks["summary"][
                "coverage_gap_count"
            ],
            "issue_codes": critical_checks["summary"]["by_code"],
            "detected": critical_detected,
        },
        "incremental": {
            "directory": str(incremental_dir.relative_to(root)),
            "full_recompute_directory": str(full_adjusted_dir.relative_to(root)),
            "geometry_equal": geometry_equal,
            "incremental_hashes": inc_hashes,
            "full_recompute_hashes": full_hashes,
            "summary": incremental_summary,
        },
        "status": (
            "pass"
            if full_summary["overall_pass"]
            and all(item["rejected"] for item in invalid_results)
            and geometry_equal
            and critical_detected
            else "fail"
        ),
    }
    write_json(root / "acceptance.json", acceptance)
    return clean_value(acceptance)
