"""End-to-end offline pipeline orchestration."""

from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
from pathlib import Path
from typing import Any, Iterable

import numpy as np
from PIL import Image

from .config import load_config, species_by_id
from .extractor import EXTRACTOR_SCHEMA_VERSION, extract_venation
from .morphology import (
    ALIGNMENT_SCHEMA_VERSION,
    align_description,
    load_glossary,
    load_measurements,
    load_size_reference,
)
from .renderer import RENDERER_SCHEMA_VERSION, render_lineart
from .reporting import REPORT_SCHEMA_VERSION, build_report, write_report_bundle
from .sample_generator import GENERATOR_SCHEMA_VERSION, generate_all_samples
from .storage import (
    directory_file_hashes,
    read_history,
    write_bundle_atomically,
    write_history_index,
    write_latest_pointer,
)
from .util import digest_json, read_json, resolve_path, sha256_file, write_json
from .verification import (
    SCORE_SCHEMA_VERSION,
    compare_structure_to_truth,
    evaluate_organs,
)

PIPELINE_VERSION = "1.0.0"
MANIFEST_SCHEMA_VERSION = "publication-bundle-manifest-1.0"


def _pipeline_code_digest() -> str:
    package_root = Path(__file__).resolve().parent
    entries: list[dict[str, str]] = []
    for source_path in sorted(package_root.glob("*.py")):
        entries.append(
            {
                "path": source_path.name,
                "sha256": sha256_file(source_path),
            }
        )
    return digest_json(entries)


def _input_version(
    config: dict[str, Any],
    species: dict[str, Any],
    sample: dict[str, Any],
    glossary_path: Path,
    size_reference_path: Path,
) -> str:
    payload = {
        "pipeline_version": PIPELINE_VERSION,
        "pipeline_code_sha256": _pipeline_code_digest(),
        "generator_schema": GENERATOR_SCHEMA_VERSION,
        "extractor_schema": EXTRACTOR_SCHEMA_VERSION,
        "alignment_schema": ALIGNMENT_SCHEMA_VERSION,
        "renderer_schema": RENDERER_SCHEMA_VERSION,
        "score_schema": SCORE_SCHEMA_VERSION,
        "report_schema": REPORT_SCHEMA_VERSION,
        "sample_version": sample["sample_version"],
        "scan_sha256": sha256_file(sample["scan_path"]),
        "ground_truth_sha256": sha256_file(sample["ground_truth_path"]),
        "description_sha256": sha256_file(sample["description_path"]),
        "measurements_sha256": sha256_file(sample["measurements_path"]),
        "glossary_sha256": sha256_file(glossary_path),
        "organ_size_reference_sha256": sha256_file(size_reference_path),
        "extraction": config["extraction"],
        "generation": config["generation"],
        "verification": config["verification"],
    }
    return "v_" + digest_json(payload)[:16]


def _write_bundle(
    target: Path,
    *,
    task_id: str,
    species: dict[str, Any],
    sample: dict[str, Any],
    structure: dict[str, Any],
    alignment: dict[str, Any],
    measurements: dict[str, Any],
    lineart: dict[str, Any],
    report: dict[str, Any],
    truth_check: dict[str, Any],
    input_version: str,
    config: dict[str, Any],
    glossary_path: Path,
    size_reference: dict[str, Any],
    size_reference_path: Path,
) -> None:
    write_json(target / "structure.json", structure)
    write_json(target / "alignment.json", alignment)
    write_json(target / "lineart.json", lineart)
    write_json(target / "truth_check.json", truth_check)
    write_json(target / "size_reference.json", size_reference)
    write_report_bundle(target, report)

    inputs = {
        "sample_version": sample["sample_version"],
        "scan_sha256": sha256_file(sample["scan_path"]),
        "ground_truth_sha256": sha256_file(sample["ground_truth_path"]),
        "description_sha256": sha256_file(sample["description_path"]),
        "measurements_sha256": sha256_file(sample["measurements_path"]),
        "glossary_sha256": sha256_file(glossary_path),
        "organ_size_reference_sha256": sha256_file(size_reference_path),
    }
    output_hashes = directory_file_hashes(target)
    manifest = {
        "schema_version": MANIFEST_SCHEMA_VERSION,
        "pipeline_version": PIPELINE_VERSION,
        "pipeline_code_sha256": _pipeline_code_digest(),
        "task_id": task_id,
        "species_id": species["species_id"],
        "species_name": species["species_name"],
        "input_version": input_version,
        "sample_version": sample["sample_version"],
        "status": report["summary"]["status"],
        "review_count": report["summary"]["review_count"],
        "review_organ_ids": report["summary"]["review_organ_ids"],
        "score_threshold": report["score_threshold"],
        "inputs": inputs,
        "source_config": {
            "seed": int(config["seed"]),
            "image": config["image"],
            "extraction": config["extraction"],
            "generation": config["generation"],
            "verification": config["verification"],
        },
        "output_sha256": output_hashes,
        "lineart_generation_digest": lineart["pointwise_digest"],
        "truth_check_passed": bool(truth_check["passed"]),
    }
    write_json(target / "manifest.json", manifest)


def process_species(
    config: dict[str, Any],
    species: dict[str, Any],
    sample: dict[str, Any],
    glossary: dict[str, Any],
    glossary_path: Path,
    size_reference: dict[str, Any],
    size_reference_path: Path,
    project_root: Path,
    task_id: str,
    *,
    force: bool = False,
) -> dict[str, Any]:
    scan = np.asarray(
        Image.open(sample["scan_path"]).convert("L"), dtype=np.uint8
    )
    structure = extract_venation(scan, config["extraction"])
    ground_truth = read_json(sample["ground_truth_path"])
    truth_check = compare_structure_to_truth(
        structure, ground_truth, config["verification"]
    )
    structure["truth_check"] = {
        "passed": truth_check["passed"],
        "main_max_distance_px": truth_check["main_max_distance_px"],
        "branch_angle_max_error_deg": truth_check["branch_angle_max_error_deg"],
    }
    description_text = sample["description_path"].read_text(encoding="utf-8")
    alignment = align_description(
        description_text,
        glossary,
        species["organs"],
    )
    measurements = load_measurements(sample["measurements_path"])
    input_version = _input_version(
        config,
        species,
        sample,
        glossary_path,
        size_reference_path,
    )

    task_root = (
        resolve_path(project_root, config["storage"]["output_root"])
        / species["species_id"]
        / task_id
    )
    target = task_root / input_version

    mutable_holder: dict[str, Any] = {}

    def bundle_writer(target_dir: Path) -> None:
        lineart = render_lineart(
            species,
            structure,
            alignment,
            measurements,
            config["image"],
            config["generation"],
            target_dir,
        )
        evaluation = evaluate_organs(
            species,
            alignment,
            measurements,
            lineart,
            float(config["verification"]["review_score_threshold"]),
            size_reference,
        )
        report = build_report(
            task_id,
            input_version,
            species,
            structure,
            alignment,
            lineart,
            evaluation,
            float(config["verification"]["review_score_threshold"]),
            size_reference,
        )
        _write_bundle(
            target_dir,
            task_id=task_id,
            species=species,
            sample=sample,
            structure=structure,
            alignment=alignment,
            measurements=measurements,
            lineart=lineart,
            report=report,
            truth_check=truth_check,
            input_version=input_version,
            config=config,
            glossary_path=glossary_path,
            size_reference=size_reference,
            size_reference_path=size_reference_path,
        )
        mutable_holder.update(
            {
                "lineart": lineart,
                "report": report,
                "measurements": measurements,
            }
        )

    write_result = write_bundle_atomically(target, bundle_writer, force=force)
    if "lineart" not in mutable_holder:
        lineart = read_json(target / "lineart.json")
        report = read_json(target / "report.json")
        measurements = read_json(target / "measurements.json")
    else:
        lineart = mutable_holder["lineart"]
        report = mutable_holder["report"]
        measurements = mutable_holder["measurements"]
    manifest_path = target / "manifest.json"
    latest = {
        "species_id": species["species_id"],
        "task_id": task_id,
        "input_version": input_version,
        "sample_version": sample["sample_version"],
        "relative_path": str(target.relative_to(task_root.parent.parent)),
        "manifest_sha256": sha256_file(manifest_path),
        "status": report["summary"]["status"],
        "review_count": report["summary"]["review_count"],
    }
    write_latest_pointer(task_root, latest)
    history = write_history_index(task_root, species["species_id"], task_id)
    return {
        "species_id": species["species_id"],
        "species_name": species["species_name"],
        "task_id": task_id,
        "input_version": input_version,
        "sample_version": sample["sample_version"],
        "output_dir": target,
        "write_status": write_result["status"],
        "manifest": read_json(manifest_path),
        "report": report,
        "structure": structure,
        "alignment": alignment,
        "lineart": lineart,
        "truth_check": truth_check,
        "measurements": measurements,
        "history": history,
    }


def run_pipeline(
    config_path: str | Path,
    root: str | Path = ".",
    *,
    task_id: str | None = None,
    species_ids: Iterable[str] | None = None,
    force: bool = False,
    output_root_override: str | Path | None = None,
    write_latest: bool = True,
) -> dict[str, Any]:
    project_root = Path(root).resolve()
    config = load_config(config_path)
    selected_task = str(task_id if task_id is not None else config["task_id"])
    if output_root_override is not None:
        config["storage"] = dict(config["storage"])
        config["storage"]["output_root"] = str(output_root_override)
    selected_ids = (
        [str(value) for value in species_ids] if species_ids is not None else None
    )
    generated = generate_all_samples(config, project_root)
    sample_lookup = {
        item["manifest"]["species_id"]: item for item in generated
    }
    glossary_path = resolve_path(project_root, config["glossary"])
    glossary = load_glossary(glossary_path)
    size_reference_path = resolve_path(project_root, config["organ_size_reference"])
    size_reference = load_size_reference(size_reference_path)

    results: list[dict[str, Any]] = []
    for species in config["species"]:
        species_id = str(species["species_id"])
        if selected_ids is not None and species_id not in selected_ids:
            continue
        sample = sample_lookup[species_id]
        previous_latest = None
        task_root = (
            resolve_path(project_root, config["storage"]["output_root"])
            / species_id
            / selected_task
        )
        latest_path = task_root / "latest.json"
        if latest_path.exists():
            previous_latest = read_json(latest_path)
        result = process_species(
            config,
            species,
            sample,
            glossary,
            glossary_path,
            size_reference,
            size_reference_path,
            project_root,
            selected_task,
            force=force,
        )
        if not write_latest and previous_latest is not None:
            write_latest_pointer(task_root, previous_latest)
        results.append(result)

    return {
        "schema_version": "pipeline-run-1.0",
        "task_id": selected_task,
        "species_count": len(results),
        "results": results,
    }


def _review_check(report: dict[str, Any]) -> dict[str, Any]:
    from .util import interval_contains, roubnd

    checks: list[dict[str, Any]] = []
    review_ids = {
        str(organ["organ_id"]) for organ in report["review_organs"]
    }
    for organ in report["organs"]:
        interval = organ["allowed_ratio_interval"]
        if interval is None:
            continue
        out_of_range = not interval_contains(organ["actual_ratio"], interval)
        if not out_of_range:
            continue
        ratio_component = float(organ["score_components"]["organ_ratio_score"])
        ratio_weight = 0.40 if organ["organ_id"] == "leaf" else 0.60
        drop = (1.0 - ratio_component) * ratio_weight * 100.0
        checks.append(
            {
                "organ_id": organ["organ_id"],
                "actual_ratio": organ["actual_ratio"],
                "allowed_ratio_interval": interval,
                "in_review_list": organ["organ_id"] in review_ids,
                "match_score": organ["match_score"],
                "score_drop_from_ratio": roubnd(drop),
                "passed": bool(
                    organ["organ_id"] in review_ids and drop > 0.0
                ),
            }
        )
    return {
        "out_of_range_organs": checks,
        "passed": all(check["passed"] for check in checks),
    }


def verify_pipeline(
    config_path: str | Path,
    root: str | Path = ".",
    *,
    task_id: str | None = None,
) -> dict[str, Any]:
    project_root = Path(root).resolve()
    config = load_config(config_path)
    selected_task = str(task_id if task_id is not None else config["task_id"])
    first = run_pipeline(
        config_path,
        project_root,
        task_id=selected_task,
    )
    output_root = resolve_path(project_root, config["storage"]["output_root"])
    verification_temp_root = output_root / ".verification_tmp"
    verification_temp_root.mkdir(parents=True, exist_ok=True)
    temporary_dir = Path(
        tempfile.mkdtemp(prefix="run2-", dir=verification_temp_root)
    )
    try:
        second = run_pipeline(
            config_path,
            project_root,
            task_id=selected_task,
            output_root_override=temporary_dir,
            write_latest=False,
        )
        per_species: list[dict[str, Any]] = []
        all_passed = True
        for first_result, second_result in zip(first["results"], second["results"]):
            first_hashes = directory_file_hashes(first_result["output_dir"])
            second_hashes = directory_file_hashes(second_result["output_dir"])
            identical = first_hashes == second_hashes
            truth = first_result["truth_check"]
            review = _review_check(first_result["report"])
            species_passed = bool(
                truth["passed"] and review["passed"] and identical
            )
            all_passed = all_passed and species_passed
            per_species.append(
                {
                    "species_id": first_result["species_id"],
                    "species_name": first_result["species_name"],
                    "input_version": first_result["input_version"],
                    "truth_check": truth,
                    "review_check": review,
                    "reproducibility": {
                        "identical": identical,
                        "file_count": len(first_hashes),
                        "combined_sha256": hashlib.sha256(
                            json.dumps(
                                first_hashes,
                                sort_keys=True,
                                separators=(",", ":"),
                            ).encode("utf-8")
                        ).hexdigest(),
                    },
                    "passed": species_passed,
                }
            )
        verification = {
            "schema_version": "pipeline-verification-1.0",
            "task_id": selected_task,
            "pipeline_version": PIPELINE_VERSION,
            "pipeline_code_sha256": _pipeline_code_digest(),
            "species_count": len(per_species),
            "all_passed": bool(all_passed),
            "criteria": {
                "main_distance_tolerance_px": config["verification"][
                    "truth_main_distance_tolerance_px"
                ],
                "branch_angle_tolerance_deg": config["verification"][
                    "truth_angle_tolerance_deg"
                ],
                "review_score_threshold": config["verification"][
                    "review_score_threshold"
                ],
            },
            "species": per_species,
        }
    finally:
        shutil.rmtree(temporary_dir, ignore_errors=True)
        if verification_temp_root.exists() and not any(
            verification_temp_root.iterdir()
        ):
            verification_temp_root.rmdir()

    verification_dir = output_root / "_verification" / selected_task
    verification_dir.mkdir(parents=True, exist_ok=True)
    write_json(verification_dir / "verification.json", verification)
    lines = [
        "# 管线独立验收记录",
        "",
        f"- 任务编号：`{selected_task}`",
        f"- 总体结论：{'PASS' if verification['all_passed'] else 'FAIL'}",
        "",
    ]
    for species in verification["species"]:
        lines.append(
            "- {sid}：主脉最大偏差 {main} px，二级脉最大角差 {angle} deg，"
            "尺寸越界复核 {review}，重跑逐字节一致 {same}，结论 {status}".format(
                sid=species["species_id"],
                main=species["truth_check"]["main_max_distance_px"],
                angle=species["truth_check"]["branch_angle_max_error_deg"],
                review="PASS" if species["review_check"]["passed"] else "FAIL",
                same="PASS" if species["reproducibility"]["identical"] else "FAIL",
                status="PASS" if species["passed"] else "FAIL",
            )
        )
    (verification_dir / "verification.md").write_text(
        "\n".join(lines) + "\n", encoding="utf-8"
    )
    return verification


def get_history(
    config_path: str | Path,
    root: str | Path = ".",
    *,
    task_id: str | None = None,
    species_id: str,
) -> dict[str, Any]:
    project_root = Path(root).resolve()
    config = load_config(config_path)
    selected_task = str(task_id if task_id is not None else config["task_id"])
    species_by_id(config, species_id)
    task_root = (
        resolve_path(project_root, config["storage"]["output_root"])
        / species_id
        / selected_task
    )
    return read_history(task_root, species_id, selected_task)
