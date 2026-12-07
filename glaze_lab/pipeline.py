from __future__ import annotations

import csv
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from .conditions import (
    ParsedTrial,
    PreparedTrial,
    build_frame_condition,
    parse_descriptions,
    prepare_trial,
)
from .generation import (
    decode_latent_to_rgb,
    generate_frame_arrays,
    save_trajectory_npz,
    write_png,
)
from .metrics import compare_image_files, load_rgb
from .reference import Gallery
from .storage import Database
from .textutil import (
    canonical_json,
    read_json,
    sha256_bytes,
    sha256_file,
    sha256_json,
    stable_id,
    write_json,
)


WORK_ROOT = Path("work")
FRAME_SUBDIR = "frames"
TRAJECTORY_SUBDIR = "trajectories"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def load_work_inputs(work_dir: str | Path) -> tuple[
    dict[str, Any], dict[str, Any], Gallery, list[ParsedTrial], list[dict[str, Any]]
]:
    root = Path(work_dir).resolve()
    params_path = root / "config" / "generation.json"
    vocab_path = root / "config" / "glaze_vocabulary.json"
    gallery_dir = root / "gallery"
    descriptions_path = root / "samples" / "trial_descriptions.txt"

    params = read_json(params_path)
    vocab = read_json(vocab_path)
    gallery = Gallery(gallery_dir, int(params["hue_bins"]))
    trials, warnings = parse_descriptions(
        descriptions_path, vocab, int(params["frame_limit"])
    )
    return params, vocab, gallery, trials, warnings


def build_input_manifest(
    work_dir: str | Path,
    params_path: Path,
    vocab_path: Path,
    gallery: Gallery,
    descriptions_path: Path,
) -> dict[str, Any]:
    root = Path(work_dir).resolve()
    return {
        "generation_params_file": str(params_path),
        "generation_params_sha256": sha256_file(params_path),
        "vocabulary_file": str(vocab_path),
        "vocabulary_sha256": sha256_file(vocab_path),
        "descriptions_file": str(descriptions_path),
        "descriptions_sha256": sha256_file(descriptions_path),
        "gallery_index_file": str(gallery.index_path),
        "gallery_index_sha256": sha256_file(gallery.index_path),
        "references": {
            plate.reference_id: {
                "recipe_id": plate.recipe_id,
                "glaze_name": plate.glaze_name,
                "sha256": plate.sha256,
                "file": str(plate.path.relative_to(gallery.directory)),
            }
            for plate in gallery.all_plates()
        },
        "work_dir": str(root),
    }


def _relative_image_path(frame_id: str) -> str:
    return f"{FRAME_SUBDIR}/{_sanitize_for_filename(frame_id)}.png"


def _trajectory_path(frame_id: str) -> str:
    return f"{TRAJECTORY_SUBDIR}/{_sanitize_for_filename(frame_id)}.npz"


def _sanitize_for_filename(value: str) -> str:
    return value.replace("/", "_").replace("\\", "_")


def _warning_records_by_id(warnings: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {warning["warning_id"]: warning for warning in warnings}


def _attach_warning_frames(
    trial: ParsedTrial, warning_map: dict[str, dict[str, Any]] | None = None
) -> None:
    for warning in trial.warnings:
        warning["affected_frame_ids"] = trial.frame_ids
        if warning_map is not None:
            original = warning_map.get(warning["warning_id"])
            if original is not None:
                original["affected_frame_ids"] = trial.frame_ids


def _write_jsonl(path: Path, records: list[dict[str, Any]]) -> None:
    lines = [canonical_json(record) for record in records]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")


def _build_frame_record(
    *,
    condition: dict[str, Any],
    diffusion: dict[str, Any],
    metric: dict[str, Any],
    image_path: str,
    image_sha256: str,
    pixel_sha256: str,
    run_id: str,
    params: dict[str, Any],
    reference_stats: dict[str, Any],
) -> dict[str, Any]:
    threshold = float(params["fidelity_threshold"])
    over_threshold = float(metric["fidelity_score"]) >= threshold
    return {
        "frame_id": condition["frame_id"],
        "run_id": run_id,
        "trial_id": condition["trial_id"],
        "recipe_id": condition["recipe_id"],
        "frame_index": condition["frame_index"],
        "seed": condition["seed"],
        "frame_seed": condition["frame_seed"],
        "reference_id": condition["reference_id"],
        "resolved_glaze_name": condition["resolved_glaze_name"],
        "condition_trusted": condition["condition_trusted"],
        "untrusted_reasons": condition["untrusted_reasons"],
        "warning_ids": condition["warning_ids"],
        "latent_layout": condition["latent_layout"],
        "latent_vector": condition["latent_vector"],
        "semantic": condition["semantic"],
        "reference_stats": reference_stats,
        "provenance_sha256": condition["provenance_sha256"],
        "params": params,
        "image_path": image_path,
        "image_sha256": image_sha256,
        "pixel_sha256": pixel_sha256,
        "width": int(diffusion["rgb"].shape[1]),
        "height": int(diffusion["rgb"].shape[0]),
        "forward_trajectory_sha256": diffusion["forward_sha256"],
        "denoise_trajectory_sha256": diffusion["denoise_sha256"],
        "target_latent_sha256": diffusion["target_sha256"],
        "final_latent_sha256": diffusion["final_latent_sha256"],
        "histogram_tv": float(metric["histogram_total_variation"]),
        "dominant_hue_distance": float(metric["dominant_hue_distance"]),
        "fidelity_score": float(metric["fidelity_score"]),
        "over_threshold": over_threshold,
        "major_deviation": metric["major_deviation"],
        "fidelity": {
            "threshold": threshold,
            "over_threshold": over_threshold,
            "degraded": over_threshold,
            **metric,
        },
    }


def _generate_one_frame(
    *,
    prepared: PreparedTrial,
    frame_index: int,
    seed: int,
    params: dict[str, Any],
    vocab: dict[str, Any],
    output_dir: Path,
    run_id: str,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    condition = build_frame_condition(
        prepared,
        frame_index,
        seed,
        vocab,
        params["temperature_range"],
    )
    diffusion = generate_frame_arrays(condition, params)
    image_relative = _relative_image_path(condition["frame_id"])
    image_path = output_dir / image_relative
    write_png(
        diffusion["rgb"],
        image_path,
        compress_level=int(params["png_compress_level"]),
    )
    metric = compare_image_files(
        image_path,
        prepared.reference.path,
        bins=int(params["hue_bins"]),
        histogram_weight=float(params["histogram_weight"]),
        dominant_hue_weight=float(params["dominant_hue_weight"]),
    )
    image_sha = sha256_file(image_path)
    pixel_sha = sha256_bytes(np.ascontiguousarray(diffusion["rgb"]).tobytes())
    record = _build_frame_record(
        condition=condition,
        diffusion=diffusion,
        metric=metric,
        image_path=image_relative,
        image_sha256=image_sha,
        pixel_sha256=pixel_sha,
        run_id=run_id,
        params=params,
        reference_stats=prepared.reference.stats.to_json(),
    )
    save_trajectory_npz(diffusion, output_dir / _trajectory_path(condition["frame_id"]))
    return condition, record, diffusion


def _insert_frame(
    db: Database, condition: dict[str, Any], record: dict[str, Any], diffusion: dict[str, Any]
) -> None:
    db.upsert_frame(record, condition["provenance"], diffusion)


def _prepare_and_store_trial(
    *,
    trial: ParsedTrial,
    gallery: Gallery,
    vocab: dict[str, Any],
    params: dict[str, Any],
    db: Database,
    run_id: str,
    warning_map: dict[str, dict[str, Any]] | None = None,
    patch_components: set[str] | None = None,
    patch_id: str | None = None,
) -> PreparedTrial:
    _attach_warning_frames(trial, warning_map)
    prepared = prepare_trial(
        trial,
        gallery,
        vocab,
        params,
        patch_components=patch_components,
        patch_id=patch_id,
    )
    db.upsert_trial(trial.to_record(), prepared.to_record(), prepared.warnings)
    db.replace_warnings(prepared.trial.trial_id, prepared.warnings, prepared.trial.recipe_id, run_id)
    return prepared


def generate_baseline(
    work_dir: str | Path = WORK_ROOT,
    output_dir: str | Path = Path("work/output"),
    seed: int | None = None,
) -> dict[str, Any]:
    root = Path(work_dir).resolve()
    params, vocab, gallery, trials, warnings = load_work_inputs(root)
    params_path = root / "config" / "generation.json"
    vocab_path = root / "config" / "glaze_vocabulary.json"
    descriptions_path = root / "samples" / "trial_descriptions.txt"
    input_manifest = build_input_manifest(
        root, params_path, vocab_path, gallery, descriptions_path
    )
    if seed is not None:
        params["seed"] = int(seed)
    actual_seed = int(params["seed"])
    input_manifest["seed"] = actual_seed

    output = Path(output_dir).resolve()
    if output.exists():
        shutil.rmtree(output)
    output.mkdir(parents=True, exist_ok=True)
    (output / FRAME_SUBDIR).mkdir(parents=True, exist_ok=True)
    (output / TRAJECTORY_SUBDIR).mkdir(parents=True, exist_ok=True)

    run_id = stable_id(
        "RUN",
        "baseline",
        actual_seed,
        canonical_json(params),
        canonical_json(input_manifest),
    )
    db = Database(output / "glaze_lab.sqlite3")
    db.insert_run(
        run_id=run_id,
        mode="baseline",
        seed=actual_seed,
        params=params,
        input_manifest=input_manifest,
        patch={},
        created_at=_now(),
    )
    for plate in gallery.all_plates():
        db.upsert_reference(plate.to_record())

    warning_map = _warning_records_by_id(warnings)
    prepared_trials: list[PreparedTrial] = []
    generated_frames: list[str] = []
    for trial in trials:
        prepared = _prepare_and_store_trial(
            trial=trial,
            gallery=gallery,
            vocab=vocab,
            params=params,
            db=db,
            run_id=run_id,
            warning_map=warning_map,
        )
        prepared_trials.append(prepared)
        for index in range(trial.frame_count):
            condition, record, diffusion = _generate_one_frame(
                prepared=prepared,
                frame_index=index,
                seed=actual_seed,
                params=params,
                vocab=vocab,
                output_dir=output,
                run_id=run_id,
            )
            _insert_frame(db, condition, record, diffusion)
            generated_frames.append(record["frame_id"])

    artifacts = write_public_artifacts(
        db=db,
        output_dir=output,
        run_id=run_id,
        params=params,
        seed=actual_seed,
        input_manifest=input_manifest,
        mode="baseline",
    )
    db.close()
    summary = {
        "run_id": run_id,
        "mode": "baseline",
        "seed": actual_seed,
        "output_dir": str(output),
        "trials": len(trials),
        "frames": len(generated_frames),
        "warnings": len(warnings),
        "recommendations": artifacts["ranking"]["recommendations"],
    }
    return summary


def _load_patch(path: str | Path) -> dict[str, Any]:
    payload = read_json(path)
    changes = payload.get("changes")
    if not isinstance(changes, list) or not changes:
        raise ValueError("patch 必须包含非空 changes 列表")
    return payload


def _apply_patch_to_trials(
    trials: list[ParsedTrial],
    patch: dict[str, Any],
) -> tuple[list[ParsedTrial], dict[str, set[str]], dict[str, str], list[str]]:
    patched = [
        ParsedTrial(
            trial_id=trial.trial_id,
            recipe_id=trial.recipe_id,
            glaze_name=trial.glaze_name,
            oxides=dict(trial.oxides),
            kiln_temp=trial.kiln_temp,
            patterns=dict(trial.patterns),
            frame_count=trial.frame_count,
            source_id=trial.source_id,
            source_line=trial.source_line,
            warnings=[dict(warning) for warning in trial.warnings],
        )
        for trial in trials
    ]
    by_recipe = {trial.recipe_id: trial for trial in patched}
    patch_components: dict[str, set[str]] = {}
    patch_source_ids: dict[str, str] = {}
    patch_ids: list[str] = []
    for index, change in enumerate(patch["changes"], start=1):
        recipe_id = str(change["recipe_id"])
        if recipe_id not in by_recipe:
            raise ValueError(f"patch 指向未知配方 {recipe_id}")
        trial = by_recipe[recipe_id]
        component = str(change["component"])
        value = change.get("value")
        patch_id = f"PATCH-{index:04d}"
        patch_ids.append(patch_id)
        changed: set[str] = {component}
        if component == "kiln_temp":
            trial.kiln_temp = None if value is None else float(value)
        elif component.startswith("oxide."):
            oxide = component.split(".", 1)[1]
            if value is None:
                trial.oxides.pop(oxide, None)
            else:
                trial.oxides[oxide] = float(value)
        elif component.startswith("pattern."):
            old_pattern = component.split(".", 1)[1]
            new_pattern = str(change.get("new_component", component)).split(".", 1)[1]
            trial.patterns.pop(old_pattern, None)
            if value is not None:
                trial.patterns[new_pattern] = float(value)
            changed.add(f"pattern.{new_pattern}")
        elif component == "glaze_name":
            trial.glaze_name = None if value is None else str(value)
        else:
            raise ValueError(f"不支持的局部条件分量：{component}")
        patch_components.setdefault(recipe_id, set()).update(changed)
        patch_source_ids.setdefault(recipe_id, patch_id)
        trial.source_line += f"  # {patch_id}: {component}"
    return patched, patch_components, patch_source_ids, patch_ids


def run_incremental(
    work_dir: str | Path = WORK_ROOT,
    base_output: str | Path = Path("work/output"),
    output_dir: str | Path = Path("work/output_incremental"),
    patch_path: str | Path = Path("work/patches/local_adjustment.json"),
) -> dict[str, Any]:
    root = Path(work_dir).resolve()
    base = Path(base_output).resolve()
    output = Path(output_dir).resolve()
    if not base.exists():
        raise FileNotFoundError(f"基准输出不存在：{base}")
    if output == base:
        raise ValueError("增量输出目录不能与基准输出目录相同")
    if output.exists():
        shutil.rmtree(output)
    shutil.copytree(base, output)
    for sidecar in output.glob("glaze_lab.sqlite3-*"):
        sidecar.unlink()

    params, vocab, gallery, trials, input_warnings = load_work_inputs(root)
    params_path = root / "config" / "generation.json"
    vocab_path = root / "config" / "glaze_vocabulary.json"
    descriptions_path = root / "samples" / "trial_descriptions.txt"
    input_manifest = build_input_manifest(
        root, params_path, vocab_path, gallery, descriptions_path
    )
    actual_seed = int(params["seed"])
    input_manifest["seed"] = actual_seed
    patch = _load_patch(patch_path)

    base_db_path = output / "glaze_lab.sqlite3"
    db = Database(base_db_path)
    base_run = db.latest_run()
    base_run_id = base_run["run_id"] if base_run else None
    run_id = stable_id(
        "RUN",
        "incremental",
        actual_seed,
        canonical_json(params),
        canonical_json(input_manifest),
        canonical_json(patch),
    )
    db.insert_run(
        run_id=run_id,
        mode="incremental",
        seed=actual_seed,
        params=params,
        input_manifest=input_manifest,
        patch=patch,
        created_at=_now(),
        note=f"base_run_id={base_run_id}",
    )

    (
        patched_trials,
        patch_components,
        patch_source_ids,
        patch_ids,
    ) = _apply_patch_to_trials(trials, patch)
    affected_by_change: list[dict[str, Any]] = []
    affected_ids: set[str] = set()
    for index, change in enumerate(patch["changes"]):
        recipe_id = str(change["recipe_id"])
        components = [str(change["component"])]
        if "new_component" in change:
            components.append(str(change["new_component"]))
        rows = db.find_affected_frames(recipe_id, components)
        frame_ids = sorted({row["frame_id"] for row in rows})
        affected_by_change.append(
            {
                "change_index": index + 1,
                "patch_id": patch_ids[index],
                "recipe_id": recipe_id,
                "component": change["component"],
                "new_component": change.get("new_component"),
                "matched_frame_ids": frame_ids,
                "matched_components": sorted({row["component"] for row in rows}),
            }
        )
        affected_ids.update(frame_ids)

    pre_state = {
        row["frame_id"]: row for row in db.get_frames() if row["frame_id"] in affected_ids
    }
    warning_map = _warning_records_by_id(input_warnings)
    prepared_trials: list[PreparedTrial] = []
    for trial in patched_trials:
        components = patch_components.get(trial.recipe_id, set())
        patch_id = patch_source_ids.get(trial.recipe_id)
        prepared = _prepare_and_store_trial(
            trial=trial,
            gallery=gallery,
            vocab=vocab,
            params=params,
            db=db,
            run_id=run_id,
            warning_map=warning_map,
            patch_components=components,
            patch_id=patch_id,
        )
        prepared_trials.append(prepared)

    condition_by_frame: dict[str, dict[str, Any]] = {}
    prepared_by_frame: dict[str, PreparedTrial] = {}
    for prepared in prepared_trials:
        for index in range(prepared.trial.frame_count):
            condition = build_frame_condition(
                prepared,
                index,
                actual_seed,
                vocab,
                params["temperature_range"],
            )
            condition_by_frame[condition["frame_id"]] = condition
            prepared_by_frame[condition["frame_id"]] = prepared

    regenerated_evidence: list[dict[str, Any]] = []
    for frame_id in sorted(affected_ids):
        condition = condition_by_frame[frame_id]
        prepared = prepared_by_frame[frame_id]
        previous = pre_state[frame_id]
        _, record, diffusion = _generate_one_frame(
            prepared=prepared,
            frame_index=int(condition["frame_index"]),
            seed=actual_seed,
            params=params,
            vocab=vocab,
            output_dir=output,
            run_id=run_id,
        )
        _insert_frame(db, condition, record, diffusion)
        regenerated_evidence.append(
            {
                "frame_id": frame_id,
                "before_image_sha256": previous["image_sha256"],
                "after_image_sha256": record["image_sha256"],
                "before_pixel_sha256": previous["pixel_sha256"],
                "after_pixel_sha256": record["pixel_sha256"],
                "before_latent_sha256": previous["final_latent_sha256"],
                "after_latent_sha256": record["final_latent_sha256"],
                "pixels_changed": previous["pixel_sha256"] != record["pixel_sha256"],
            }
        )

    unchanged_evidence: list[dict[str, Any]] = []
    for row in db.get_frames():
        if row["frame_id"] in affected_ids:
            continue
        current_path = output / row["image_path"]
        current_image_sha = sha256_file(current_path)
        current_rgb = load_rgb(current_path)
        current_pixel_sha = sha256_bytes(np.ascontiguousarray(current_rgb).tobytes())
        provenance = db.get_provenance(row["frame_id"])
        provenance_sha = _canonical_provenance_sha(provenance)
        unchanged_evidence.append(
            {
                "frame_id": row["frame_id"],
                "image_sha256_before": row["image_sha256"],
                "image_sha256_after": current_image_sha,
                "pixel_sha256_before": row["pixel_sha256"],
                "pixel_sha256_after": current_pixel_sha,
                "latent_sha256_before": row["final_latent_sha256"],
                "latent_sha256_after": row["final_latent_sha256"],
                "provenance_sha256_before": row["provenance_sha256"],
                "provenance_sha256_after": provenance_sha,
                "image_unchanged": row["image_sha256"] == current_image_sha,
                "pixels_unchanged": row["pixel_sha256"] == current_pixel_sha,
                "latent_unchanged": True,
                "provenance_unchanged": row["provenance_sha256"] == provenance_sha,
            }
        )

    manifest = {
        "run_id": run_id,
        "base_run_id": base_run_id,
        "patch_path": str(Path(patch_path).resolve()),
        "patch_sha256": sha256_file(patch_path),
        "patch": patch,
        "affected_by_component": affected_by_change,
        "affected_frame_ids": sorted(affected_ids),
        "regenerated_frame_ids": sorted(affected_ids),
        "regenerated_evidence": regenerated_evidence,
        "unchanged_frame_ids": [item["frame_id"] for item in unchanged_evidence],
        "unchanged_evidence": unchanged_evidence,
        "all_unaffected_pixels_equal": all(
            item["pixels_unchanged"] for item in unchanged_evidence
        ),
        "all_unaffected_provenance_equal": all(
            item["provenance_unchanged"] for item in unchanged_evidence
        ),
        "regenerated_count": len(affected_ids),
        "unchanged_count": len(unchanged_evidence),
    }
    write_json(output / "incremental_manifest.json", manifest)
    artifacts = write_public_artifacts(
        db=db,
        output_dir=output,
        run_id=run_id,
        params=params,
        seed=actual_seed,
        input_manifest=input_manifest,
        mode="incremental",
        incremental_manifest=manifest,
    )
    db.insert_incremental_job(
        run_id=run_id,
        base_run_id=base_run_id,
        patch=patch,
        manifest=manifest,
        affected_frames=sorted(affected_ids),
        unchanged_evidence=unchanged_evidence,
    )
    db.close()
    return {
        "run_id": run_id,
        "mode": "incremental",
        "base_run_id": base_run_id,
        "output_dir": str(output),
        "affected_frame_ids": sorted(affected_ids),
        "regenerated_count": len(affected_ids),
        "unchanged_count": len(unchanged_evidence),
        "all_unaffected_pixels_equal": manifest["all_unaffected_pixels_equal"],
        "recommendations": artifacts["ranking"]["recommendations"],
    }


def _canonical_provenance_sha(provenance: list[dict[str, Any]]) -> str:
    canonical = []
    for item in provenance:
        canonical.append(
            {
                "component": item["component"],
                "value": item["value"],
                "source_type": item["source_type"],
                "source_id": item["source_id"],
                "missing": bool(item["missing"]),
                "invalid": bool(item["invalid"]),
                "trusted": bool(item["trusted"]),
                "reference_id": item["reference_id"],
                "frame_ids": item["frame_ids"],
                "detail": item["detail"],
            }
        )
    return sha256_json(canonical)


def _frame_report_record(db: Database, row: dict[str, Any]) -> dict[str, Any]:
    provenance = db.get_provenance(row["frame_id"])
    provenance_by_name = {item["component"]: item for item in provenance}
    fidelity = json.loads(row["fidelity_json"])
    warning_ids = json.loads(row["warning_ids_json"])
    untrusted_reasons = json.loads(row["untrusted_reasons_json"])
    condition_terms = {
        "trial_id": row["trial_id"],
        "recipe_id": row["recipe_id"],
        "frame_index": row["frame_index"],
        "glaze_name": {
            "requested": json.loads(row["semantic_json"])["requested_glaze_name"],
            "resolved": row["resolved_glaze_name"],
            "source": provenance_by_name["glaze_name"],
        },
        "oxides": {
            name: provenance_by_name[name]
            for name in provenance_by_name
            if name.startswith("oxide.")
        },
        "kiln_temp": provenance_by_name["kiln_temp"],
        "patterns": {
            name: provenance_by_name[name]
            for name in provenance_by_name
            if name.startswith("pattern.")
        },
        "reference": {
            "reference_id": row["reference_id"],
            "main_rgb": provenance_by_name["reference.main_rgb"],
            "hue_histogram": provenance_by_name["reference.hue_hist"],
        },
    }
    return {
        "frame_id": row["frame_id"],
        "trial_id": row["trial_id"],
        "recipe_id": row["recipe_id"],
        "frame_index": row["frame_index"],
        "seed": row["seed"],
        "image": row["image_path"],
        "reference_id": row["reference_id"],
        "condition_trusted": bool(row["condition_trusted"]),
        "untrusted_reasons": untrusted_reasons,
        "warning_ids": warning_ids,
        "over_threshold": bool(row["over_threshold"]),
        "degraded": bool(row["over_threshold"]),
        "metrics": {
            "histogram_total_variation": row["histogram_tv"],
            "dominant_hue_distance": row["dominant_hue_distance"],
            "fidelity_score": row["fidelity_score"],
            "threshold": fidelity["threshold"],
            "generated_dominant_hue_deg": fidelity["generated_dominant_hue_deg"],
            "reference_dominant_hue_deg": fidelity["reference_dominant_hue_deg"],
            "major_deviation": json.loads(row["major_deviation_json"]),
        },
        "condition_terms": condition_terms,
        "provenance": provenance,
        "provenance_sha256": row["provenance_sha256"],
        "pixel_sha256": row["pixel_sha256"],
        "image_sha256": row["image_sha256"],
    }


def build_ranking(
    frame_reports: list[dict[str, Any]], params: dict[str, Any]
) -> dict[str, Any]:
    by_recipe: dict[str, list[dict[str, Any]]] = {}
    for frame in frame_reports:
        by_recipe.setdefault(frame["recipe_id"], []).append(frame)

    candidates: list[dict[str, Any]] = []
    for recipe_id, frames in by_recipe.items():
        keyframe = min(
            frames,
            key=lambda frame: (
                int(frame["over_threshold"]),
                float(frame["metrics"]["fidelity_score"]),
                float(frame["metrics"]["histogram_total_variation"]),
                float(frame["metrics"]["dominant_hue_distance"]),
                frame["frame_id"],
            ),
        )
        over_count = sum(1 for frame in frames if frame["over_threshold"])
        all_pass = over_count == 0
        condition_trusted = all(frame["condition_trusted"] for frame in frames)
        candidates.append(
            {
                "recipe_id": recipe_id,
                "trial_id": keyframe["trial_id"],
                "key_frame_id": keyframe["frame_id"],
                "reference_id": keyframe["reference_id"],
                "frame_count": len(frames),
                "frame_ids": sorted(frame["frame_id"] for frame in frames),
                "safe_frame_count": len(frames) - over_count,
                "over_threshold_frame_count": over_count,
                "all_frames_pass": all_pass,
                "condition_trusted": condition_trusted,
                "warning_ids": sorted(
                    {
                        warning_id
                        for frame in frames
                        for warning_id in frame["warning_ids"]
                    }
                ),
                "degraded": bool(keyframe["over_threshold"]),
                "keyframe_fidelity_score": keyframe["metrics"]["fidelity_score"],
                "keyframe_histogram_total_variation": keyframe["metrics"][
                    "histogram_total_variation"
                ],
                "keyframe_dominant_hue_distance": keyframe["metrics"][
                    "dominant_hue_distance"
                ],
                "keyframe_major_deviation": keyframe["metrics"]["major_deviation"],
            }
        )
    candidates.sort(
        key=lambda item: (
            int(item["degraded"]),
            float(item["keyframe_fidelity_score"]),
            float(item["keyframe_histogram_total_variation"]),
            float(item["keyframe_dominant_hue_distance"]),
            item["recipe_id"],
            item["key_frame_id"],
        )
    )
    for rank, candidate in enumerate(candidates, start=1):
        candidate["rank"] = rank

    recommendation_limit = int(params.get("max_recommendations", 2))
    recommendations = [
        candidate
        for candidate in candidates
        if not candidate["degraded"]
        and candidate["condition_trusted"]
        and candidate["all_frames_pass"]
    ][:recommendation_limit]
    recommendation_entries = []
    for index, candidate in enumerate(recommendations, start=1):
        recommendation_entries.append(
            {
                "priority": index,
                "recipe_id": candidate["recipe_id"],
                "key_frame_id": candidate["key_frame_id"],
                "basis": {
                    "fidelity_score": candidate["keyframe_fidelity_score"],
                    "histogram_total_variation": candidate[
                        "keyframe_histogram_total_variation"
                    ],
                    "dominant_hue_distance": candidate[
                        "keyframe_dominant_hue_distance"
                    ],
                    "threshold": float(params["fidelity_threshold"]),
                    "all_frames_pass": candidate["all_frames_pass"],
                    "safe_frame_count": candidate["safe_frame_count"],
                    "frame_count": candidate["frame_count"],
                    "condition_trusted": candidate["condition_trusted"],
                },
                "reason": (
                    f"关键帧 {candidate['key_frame_id']} 保真分数 "
                    f"{candidate['keyframe_fidelity_score']:.4f} < "
                    f"阈值 {float(params['fidelity_threshold']):.4f}，"
                    f"且 {candidate['frame_count']} 帧全部通过、条件来源可信。"
                ),
            }
        )
    return {
        "stable_sort_key": [
            "degraded",
            "keyframe_fidelity_score",
            "keyframe_histogram_total_variation",
            "keyframe_dominant_hue_distance",
            "recipe_id",
            "key_frame_id",
        ],
        "threshold": float(params["fidelity_threshold"]),
        "candidates": candidates,
        "recommendations": recommendation_entries,
    }


def write_public_artifacts(
    *,
    db: Database,
    output_dir: Path,
    run_id: str,
    params: dict[str, Any],
    seed: int,
    input_manifest: dict[str, Any],
    mode: str,
    incremental_manifest: dict[str, Any] | None = None,
) -> dict[str, Any]:
    rows = db.get_frames()
    frame_reports = [_frame_report_record(db, row) for row in rows]
    ranking = build_ranking(frame_reports, params)
    warnings = db.get_warnings()
    trials = db.get_trials()
    references = [
        db.get_reference(reference_id)
        for reference_id in sorted(
            {
                row["reference_id"] for row in rows
            }
        )
    ]

    conditions_records = []
    noise_records = []
    for row in rows:
        conditions_records.append(
            {
                "frame_id": row["frame_id"],
                "trial_id": row["trial_id"],
                "recipe_id": row["recipe_id"],
                "frame_index": row["frame_index"],
                "seed": row["seed"],
                "frame_seed": row["frame_seed"],
                "reference_id": row["reference_id"],
                "condition_trusted": bool(row["condition_trusted"]),
                "untrusted_reasons": json.loads(row["untrusted_reasons_json"]),
                "warning_ids": json.loads(row["warning_ids_json"]),
                "latent_layout": json.loads(row["latent_layout_json"]),
                "latent_vector": json.loads(row["latent_vector_json"]),
                "semantic": json.loads(row["semantic_json"]),
                "provenance": db.get_provenance(row["frame_id"]),
                "provenance_sha256": row["provenance_sha256"],
            }
        )
        noise_records.extend(db.get_noise_schedule(row["frame_id"]))

    fidelity_report = {
        "schema_version": 1,
        "run_id": run_id,
        "mode": mode,
        "seed": seed,
        "generation_params": params,
        "threshold": float(params["fidelity_threshold"]),
        "independent_metric_definition": (
            "对生成 PNG 与参考 PNG 各自按 12 个等宽色相分区统计像素分布；"
            "直方图差异使用 total variation，主色调距离使用色相圆周距离；"
            "fidelity_score = 0.72*TV + 0.28*主色调距离。"
        ),
        "frames": frame_reports,
        "warnings": warnings,
        "candidates": ranking["candidates"],
        "recommendations": ranking["recommendations"],
    }
    write_json(output_dir / "fidelity_report.json", fidelity_report)
    write_json(output_dir / "ranking.json", ranking)
    write_json(output_dir / "warnings.json", warnings)
    write_json(output_dir / "trials.json", trials)
    write_json(output_dir / "reference_plates.json", references)
    _write_jsonl(output_dir / "conditions.jsonl", conditions_records)
    _write_jsonl(output_dir / "noise_schedule.jsonl", noise_records)
    manifest = {
        "schema_version": 1,
        "run_id": run_id,
        "mode": mode,
        "seed": seed,
        "params": params,
        "input_manifest": input_manifest,
        "frame_count": len(rows),
        "warning_count": len(warnings),
        "recommendation_count": len(ranking["recommendations"]),
        "incremental": incremental_manifest is not None,
    }
    write_json(output_dir / "manifest.json", manifest)

    with (output_dir / "fidelity_report.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "frame_id",
                "recipe_id",
                "frame_index",
                "condition_trusted",
                "over_threshold",
                "fidelity_score",
                "histogram_tv",
                "dominant_hue_distance",
                "major_deviation_description",
            ]
        )
        for frame in frame_reports:
            writer.writerow(
                [
                    frame["frame_id"],
                    frame["recipe_id"],
                    frame["frame_index"],
                    int(frame["condition_trusted"]),
                    int(frame["over_threshold"]),
                    f"{frame['metrics']['fidelity_score']:.8f}",
                    f"{frame['metrics']['histogram_total_variation']:.8f}",
                    f"{frame['metrics']['dominant_hue_distance']:.8f}",
                    frame["metrics"]["major_deviation"]["description"],
                ]
            )
    return {
        "fidelity_report": fidelity_report,
        "ranking": ranking,
        "warnings": warnings,
    }


def replay_candidates(
    db_path: str | Path,
    output_dir: str | Path,
    recipe_id: str,
    seed: int,
    frame_id: str | None = None,
) -> dict[str, Any]:
    db_file = Path(db_path).resolve()
    db = Database(db_file)
    frames = db.find_frames(recipe_id, int(seed))
    if frame_id:
        frames = [row for row in frames if row["frame_id"] == frame_id]
    if not frames:
        db.close()
        raise ValueError(
            f"未找到 recipe_id={recipe_id}, seed={seed}"
            + (f", frame_id={frame_id}" if frame_id else "")
        )
    output = Path(output_dir).resolve()
    output.mkdir(parents=True, exist_ok=True)
    replays = []
    for row in frames:
        params = json.loads(row["params_json"])
        semantic = json.loads(row["semantic_json"])
        latent_layout = json.loads(row["latent_layout_json"])
        condition = {
            "frame_id": row["frame_id"],
            "trial_id": row["trial_id"],
            "recipe_id": row["recipe_id"],
            "frame_index": row["frame_index"],
            "seed": row["seed"],
            "frame_seed": row["frame_seed"],
            "frame_phase": semantic["frame_phase"],
            "reference_id": row["reference_id"],
            "resolved_glaze_name": row["resolved_glaze_name"],
            "latent_layout": latent_layout,
            "latent_vector": json.loads(row["latent_vector_json"]),
            "semantic": semantic,
            "provenance": [],
            "condition_trusted": bool(row["condition_trusted"]),
            "untrusted_reasons": json.loads(row["untrusted_reasons_json"]),
            "warning_ids": json.loads(row["warning_ids_json"]),
        }
        diffusion = generate_frame_arrays(condition, params)
        replay_image_path = output / row["image_path"]
        write_png(
            diffusion["rgb"],
            replay_image_path,
            compress_level=int(params["png_compress_level"]),
        )

        original_path = db_file.parent / row["image_path"]
        original_rgb = load_rgb(original_path)
        replay_rgb = diffusion["rgb"]
        pixel_equal = np.array_equal(original_rgb, replay_rgb)
        original_pixel_sha = sha256_bytes(np.ascontiguousarray(original_rgb).tobytes())
        replay_pixel_sha = sha256_bytes(np.ascontiguousarray(replay_rgb).tobytes())

        stored_trajectory = db.get_trajectory(row["frame_id"])
        trajectory_equal = True
        for direction, arrays, records in (
            ("forward", diffusion["forward"], diffusion["noise_records"]),
            ("denoise", diffusion["denoise"], diffusion["denoise_records"]),
        ):
            for array, meta in zip(arrays, records):
                stored = stored_trajectory.get(direction, {}).get(int(meta["step"]))
                if stored is None or not np.array_equal(stored, array):
                    trajectory_equal = False
                    break

        stored_schedule = db.get_noise_schedule(row["frame_id"])
        schedule_equal = len(stored_schedule) == len(diffusion["noise_records"])
        if schedule_equal:
            for stored, recomputed in zip(stored_schedule, diffusion["noise_records"]):
                schedule_equal = schedule_equal and (
                    int(stored["derived_seed"]) == int(recomputed["derived_seed"])
                    and stored["epsilon_sha256"] == recomputed["epsilon_sha256"]
                    and abs(float(stored["alpha_cumprod"]) - recomputed["alpha_cumprod"])
                    < 1e-12
                )

        provenance = db.get_provenance(row["frame_id"])
        provenance_sha = _canonical_provenance_sha(provenance)
        provenance_equal = provenance_sha == row["provenance_sha256"]
        replays.append(
            {
                "frame_id": row["frame_id"],
                "recipe_id": row["recipe_id"],
                "seed": row["seed"],
                "replay_image": row["image_path"],
                "original_image_sha256": row["image_sha256"],
                "replay_image_sha256": sha256_file(replay_image_path),
                "original_pixel_sha256": original_pixel_sha,
                "replay_pixel_sha256": replay_pixel_sha,
                "pixel_equal": pixel_equal,
                "trajectory_equal": trajectory_equal,
                "noise_schedule_equal": schedule_equal,
                "provenance_sha256": provenance_sha,
                "stored_provenance_sha256": row["provenance_sha256"],
                "provenance_equal": provenance_equal,
                "reference_id": row["reference_id"],
                "reference_stats": json.loads(row["reference_stats_json"]),
            }
        )
    manifest = {
        "db_path": str(db_file),
        "recipe_id": recipe_id,
        "seed": int(seed),
        "frame_count": len(replays),
        "all_pixels_equal": all(item["pixel_equal"] for item in replays),
        "all_trajectories_equal": all(item["trajectory_equal"] for item in replays),
        "all_noise_schedules_equal": all(item["noise_schedule_equal"] for item in replays),
        "all_provenance_equal": all(item["provenance_equal"] for item in replays),
        "frames": replays,
    }
    write_json(output / "replay_manifest.json", manifest)
    db.close()
    return manifest
