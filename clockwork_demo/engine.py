from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
from typing import Any

from . import __version__
from .consistency import compare_views
from .diagnostics import build_diagnostics, write_diagnostics_text
from .errors import ErrorRecord, InputFileError, ProjectValidationError
from .parser import load_json, parse_project, parse_revisions
from .revisions import compute_revision_impact
from .simulation import simulate_project


def run_analysis(
    project_path: str | Path,
    revisions_path: str | Path,
    output_dir: str | Path,
) -> dict[str, Any]:
    project_path = Path(project_path).resolve()
    revisions_path = Path(revisions_path).resolve()
    output_dir = Path(output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    try:
        raw_project = load_json(project_path)
        project = parse_project(raw_project)
        raw_revisions = load_json(revisions_path)
        revised_project, revision_set, applied_info = parse_revisions(
            raw_revisions, project
        )
    except (ProjectValidationError, InputFileError) as exc:
        return _write_rejection(
            output_dir,
            project_path,
            revisions_path,
            exc,
        )

    baseline_run = simulate_project(project)
    revised_full_run = simulate_project(revised_project)
    impact = compute_revision_impact(
        project,
        revised_project,
        revision_set,
        baseline_run,
        revised_full_run,
    )
    local_run = impact["local_recompute"].pop("result")
    consistency = compare_views(local_run, revised_full_run)

    impact_summary = copy.deepcopy(impact)
    impact_summary["changed"]["baseline_ratio_mismatches"] = copy.deepcopy(
        baseline_run["train_analysis"]["ratio_mismatches"]
    )
    impact_summary["changed"]["revised_ratio_mismatches"] = copy.deepcopy(
        revised_full_run["train_analysis"]["ratio_mismatches"]
    )

    result = copy.deepcopy(local_run)
    result["status"] = "PASS" if consistency["consistent"] else "FAIL"
    result["kernel_version"] = __version__
    result["revision_context"] = applied_info
    result["revision_impact"] = impact_summary
    result["local_recompute"] = {
        "mode": "local_recompute_merged",
        "strategy": impact["local_recompute"]["strategy"],
        "affected_axes": impact["affected"]["axes"],
        "affected_segments": impact["affected"]["segments"],
        "unaffected_axes": impact["unaffected"]["axes"],
        "unaffected_segments": impact["unaffected"]["segments"],
        "affected_segment_count": impact["local_recompute"][
            "affected_segment_count"
        ],
        "unaffected_segment_count": impact["local_recompute"][
            "unaffected_segment_count"
        ],
        "reused_axis_cells": impact["local_recompute"]["reused_axis_cells"],
    }
    result["consistency"] = consistency
    result["outputs"] = {
        "full_recompute_file": "full_recompute.json",
        "diagnostics_file": "diagnostics.json",
        "diagnostics_text_file": "diagnostics.txt",
        "consistency_file": "consistency.json",
    }
    result["input_files"] = {
        "project": str(project_path),
        "revisions": str(revisions_path),
        "project_sha256": _sha256_file(project_path),
        "revisions_sha256": _sha256_file(revisions_path),
    }

    result_path = output_dir / "clockwork_result.json"
    _write_json(result_path, result)
    result_hash = _sha256_file(result_path)

    full_view = copy.deepcopy(revised_full_run)
    full_view["status"] = result["status"]
    full_view["revision_context"] = applied_info
    full_view["consistency"] = consistency
    _write_json(output_dir / "full_recompute.json", full_view)
    _write_json(
        output_dir / "local_recompute.json",
        {
            "mode": "local_recompute_merged",
            "project_id": result["project_id"],
            "revision_ids": impact["revision_ids"],
            "affected": impact["affected"],
            "unaffected": impact["unaffected"],
            "segments": result["segments"],
            "consistency": consistency,
        },
    )
    _write_json(output_dir / "consistency.json", consistency)

    diagnostics = build_diagnostics(
        result,
        result_sha256=result_hash,
        project_path=str(project_path),
        revisions_path=str(revisions_path),
    )
    _write_json(output_dir / "diagnostics.json", diagnostics)
    write_diagnostics_text(diagnostics, output_dir / "diagnostics.txt")

    manifest = {
        "schema_version": "1.0",
        "kernel_version": __version__,
        "status": result["status"],
        "project_id": result["project_id"],
        "project_file": str(project_path),
        "project_sha256": result["input_files"]["project_sha256"],
        "revisions_file": str(revisions_path),
        "revisions_sha256": result["input_files"]["revisions_sha256"],
        "result_file": str(result_path),
        "result_sha256": result_hash,
        "diagnostics_sha256": _sha256_file(
            output_dir / "diagnostics.json"
        ),
        "consistency": consistency["conclusion"],
        "first_mismatch": consistency["first_mismatch"],
    }
    _write_json(output_dir / "run_manifest.json", manifest)
    return {
        "status": result["status"],
        "result": result,
        "consistency": consistency,
        "diagnostics": diagnostics,
        "output_dir": str(output_dir),
    }


def _write_rejection(
    output_dir: Path,
    project_path: Path,
    revisions_path: Path,
    exc: ProjectValidationError | InputFileError,
) -> dict[str, Any]:
    if isinstance(exc, ProjectValidationError):
        errors = [error.as_dict() for error in exc.errors]
        message = "工程或修订文件未通过校验，已拒绝推演"
    else:
        errors = [
            ErrorRecord("CW0001", str(exc), "$").as_dict()
        ]
        message = "输入文件不可读，已拒绝推演"
    result = {
        "schema_version": "1.0",
        "kernel_version": __version__,
        "status": "REJECTED",
        "message": message,
        "errors": errors,
        "input_files": {
            "project": str(project_path),
            "revisions": str(revisions_path),
        },
        "consistency": {
            "consistent": False,
            "release_approved": False,
            "conclusion": "NOT_RUN",
            "first_mismatch": None,
            "mismatches": [],
            "summary": "输入未通过校验，未执行局部/全量一致性比对",
        },
    }
    _write_json(output_dir / "clockwork_result.json", result)
    _write_json(output_dir / "consistency.json", result["consistency"])
    _write_json(
        output_dir / "diagnostics.json",
        {
            "schema_version": "1.0",
            "status": "REJECTED",
            "errors": errors,
            "segments": [],
        },
    )
    (output_dir / "diagnostics.txt").write_text(
        "钟表轮系演示诊断\n状态: REJECTED\n"
        + "\n".join(f"{item['code']}: {item['message']}" for item in errors)
        + "\n",
        encoding="utf-8",
    )
    return {
        "status": "REJECTED",
        "result": result,
        "consistency": result["consistency"],
        "diagnostics": None,
        "output_dir": str(output_dir),
    }


def _write_json(path: Path, value: Any) -> None:
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    with tmp_path.open("w", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    tmp_path.replace(path)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()
