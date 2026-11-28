"""Localized recomputation and full-recompute consistency checks."""

from __future__ import annotations

import copy
import hashlib
import json
import os
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any

import numpy as np

from .artifacts import write_result_frame
from .config import PIPELINE_VERSION, canonical_json, merge_config_override, validate_config
from .errors import TaaError
from .generator import generate_scene
from .imaging import write_ppm
from .pipeline import process_frame, processing_parameters, write_json
from .runner import build_quality_report_from_qualities, run_scene
from .scene import Scene, load_scene
from .snapshot import sha256_file


INCREMENTAL_MANIFEST_VERSION = 1


def _frame_key(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def apply_change_patch(base_config: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    """Apply camera/showcase/lighting overrides without changing other frames."""

    config = copy.deepcopy(base_config)
    count = int(config["frame_count"])

    def validate_frame(index: int) -> None:
        if index < 0 or index >= count:
            raise TaaError(
                "E_CONFIG",
                f"change references frame {index} outside [0, {count - 1}]",
                frame=index,
            )

    for raw_frame, fields in patch.get("frame_overrides", {}).items():
        frame = _frame_key(raw_frame)
        if frame is None:
            raise TaaError("E_CONFIG", "frame_overrides keys must be frame indices")
        validate_frame(frame)
        if not isinstance(fields, dict):
            raise TaaError("E_CONFIG", "frame override must be an object", frame=frame)
        if "camera_eye" in fields:
            config["camera"]["path"][frame]["eye"] = list(fields["camera_eye"])
        if "camera_target" in fields:
            config["camera"]["path"][frame]["target"] = list(fields["camera_target"])
        if "showcase_open" in fields:
            config["showcase"]["open"][frame] = float(fields["showcase_open"])
        if "showcase_slide_x" in fields:
            config["showcase"]["slide_x"][frame] = float(fields["showcase_slide_x"])
        if "lighting" in fields:
            config["lighting"][frame] = float(fields["lighting"])

    camera_override = patch.get("camera_path", patch.get("camera", {}))
    if isinstance(camera_override, dict):
        for raw_frame, fields in camera_override.items():
            frame = _frame_key(raw_frame)
            if frame is None:
                continue
            validate_frame(frame)
            if not isinstance(fields, dict):
                raise TaaError("E_CONFIG", "camera_path override must be an object", frame=frame)
            if "eye" in fields:
                config["camera"]["path"][frame]["eye"] = list(fields["eye"])
            if "target" in fields:
                config["camera"]["path"][frame]["target"] = list(fields["target"])
            if "up" in fields:
                config["camera"]["path"][frame]["up"] = list(fields["up"])

    showcase_override = patch.get("showcase", {})
    if isinstance(showcase_override, dict):
        delta_frames = showcase_override.get("frames")
        if isinstance(delta_frames, list):
            for raw_frame in delta_frames:
                frame = _frame_key(raw_frame)
                if frame is None:
                    raise TaaError("E_CONFIG", "showcase delta frame must be an integer")
                validate_frame(frame)
                if "open" in showcase_override:
                    config["showcase"]["open"][frame] = float(
                        config["showcase"]["open"][frame] + showcase_override["open"]
                    )
                if "slide_x" in showcase_override:
                    config["showcase"]["slide_x"][frame] = float(
                        config["showcase"]["slide_x"][frame] + showcase_override["slide_x"]
                    )
        else:
            for raw_frame, fields in showcase_override.items():
                frame = _frame_key(raw_frame)
                if frame is None:
                    continue
                validate_frame(frame)
                if not isinstance(fields, dict):
                    raise TaaError("E_CONFIG", "showcase override must be an object", frame=frame)
                if "open" in fields:
                    config["showcase"]["open"][frame] = float(fields["open"])
                if "slide_x" in fields:
                    config["showcase"]["slide_x"][frame] = float(fields["slide_x"])

    showcase_delta = patch.get("showcase_delta", {})
    if isinstance(showcase_delta, dict) and isinstance(showcase_delta.get("frames"), list):
        for raw_frame in showcase_delta["frames"]:
            frame = _frame_key(raw_frame)
            if frame is None:
                raise TaaError("E_CONFIG", "showcase_delta frame must be an integer")
            validate_frame(frame)
            if "open" in showcase_delta:
                config["showcase"]["open"][frame] = float(
                    config["showcase"]["open"][frame] + showcase_delta["open"]
                )
            if "slide_x" in showcase_delta:
                config["showcase"]["slide_x"][frame] = float(
                    config["showcase"]["slide_x"][frame] + showcase_delta["slide_x"]
                )

    camera_delta = patch.get("camera_delta", {})
    if isinstance(camera_delta, dict) and isinstance(camera_delta.get("frames"), list):
        eye_delta = np.asarray(camera_delta.get("eye", [0.0, 0.0, 0.0]), dtype=np.float64)
        target_delta = np.asarray(camera_delta.get("target", [0.0, 0.0, 0.0]), dtype=np.float64)
        for raw_frame in camera_delta["frames"]:
            frame = _frame_key(raw_frame)
            if frame is None:
                raise TaaError("E_CONFIG", "camera_delta frame must be an integer")
            validate_frame(frame)
            config["camera"]["path"][frame]["eye"] = (
                np.asarray(config["camera"]["path"][frame]["eye"], dtype=np.float64) + eye_delta
            ).tolist()
            config["camera"]["path"][frame]["target"] = (
                np.asarray(config["camera"]["path"][frame]["target"], dtype=np.float64) + target_delta
            ).tolist()

    for raw_frame, value in patch.get("lighting_overrides", {}).items():
        frame = _frame_key(raw_frame)
        if frame is None:
            raise TaaError("E_CONFIG", "lighting_overrides keys must be frame indices")
        validate_frame(frame)
        config["lighting"][frame] = float(value)

    validate_config(config)
    return config


def _max_abs(first: np.ndarray, second: np.ndarray) -> float:
    if first.shape != second.shape:
        return float("inf")
    return float(np.max(np.abs(first.astype(np.float64) - second.astype(np.float64))))


def detect_direct_changes(original: Scene, changed: Scene) -> list[int]:
    direct: list[int] = []
    for frame_index in range(original.frame_count):
        first = original.load_frame(frame_index)
        second = changed.load_frame(frame_index)
        differences = (
            _max_abs(first.view, second.view),
            _max_abs(first.projection, second.projection),
            _max_abs(first.models, second.models),
            _max_abs(first.depth, second.depth),
            _max_abs(first.normals, second.normals),
            _max_abs(first.color, second.color),
            _max_abs(first.reference, second.reference),
        )
        if max(differences) > 1e-12:
            direct.append(frame_index)
    return direct


def affected_interval(direct_frames: list[int], frame_count: int, reset_span: int) -> tuple[int, int, dict[str, Any]]:
    if not direct_frames:
        raise TaaError("E_CONFIG", "the change produced no frame-level difference")
    start = min(direct_frames)
    direct_end = max(direct_frames)
    span = max(int(reset_span), 1)
    next_checkpoint = ((direct_end // span) + 1) * span
    end = min(next_checkpoint, frame_count - 1)
    return start, end, {
        "direct_changed_frames": direct_frames,
        "first_direct_frame": start,
        "last_direct_frame": direct_end,
        "history_checkpoint_span": span,
        "first_checkpoint_after_changes": next_checkpoint,
        "recomputed_interval": [start, end],
        "reason": (
            "replay starts at the first changed frame and includes the next history checkpoint. "
            "The checkpoint frame is recomputed because its reprojected-history diagnostic can "
            "still differ; its output final color resets temporal history, so later frames can be "
            "reused safely"
        ),
    }


def _copy_reused_frames(baseline_run: Path, output: Path, start: int, end: int, count: int) -> list[int]:
    reused: list[int] = []
    for frame in list(range(0, start)) + list(range(end + 1, count)):
        source = baseline_run / "frames" / f"{frame:06d}"
        target = output / "frames" / f"{frame:06d}"
        if not source.is_dir():
            raise TaaError(
                "E_METADATA",
                "baseline run is missing a frame required for reuse",
                frame=frame,
                path=str(source),
            )
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(source, target)
        reused.append(frame)
    return reused


def _incremental_config_hash(config: dict[str, Any]) -> str:
    return hashlib.sha256(canonical_json(config).encode("utf-8")).hexdigest()


def _fresh_incremental_state(
    base_scene: Scene,
    baseline: Path,
    changed_config: dict[str, Any],
    start: int,
    end: int,
) -> dict[str, Any]:
    return {
        "incremental_manifest_version": INCREMENTAL_MANIFEST_VERSION,
        "pipeline_version": PIPELINE_VERSION,
        "scene_signature": base_scene.signature,
        "changed_config_hash": _incremental_config_hash(changed_config),
        "baseline_run": str(baseline.resolve()),
        "recomputed_interval": [start, end],
        "status": "active",
        "last_committed": start - 1,
        "next_frame": start,
        "frames": [],
        "updated_at": time.time(),
    }


def _load_or_initialize_incremental_state(
    output: Path,
    base_scene: Scene,
    baseline: Path,
    changed_config: dict[str, Any],
    start: int,
    end: int,
) -> tuple[dict[str, Any], str | None]:
    expected = _fresh_incremental_state(base_scene, baseline, changed_config, start, end)
    manifest_path = output / "incremental_manifest.json"
    if not output.exists():
        return expected, None
    reason: str | None = None
    state: dict[str, Any] | None = None
    if not (output / "frames").is_dir():
        reason = "incremental frames directory is missing"
    elif not manifest_path.exists():
        reason = "incremental manifest is missing"
    else:
        try:
            candidate = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            reason = f"incremental manifest is unreadable: {exc}"
            candidate = None
        if isinstance(candidate, dict):
            keys = (
                "incremental_manifest_version",
                "pipeline_version",
                "scene_signature",
                "changed_config_hash",
                "baseline_run",
                "recomputed_interval",
            )
            mismatch = [
                key for key in keys if candidate.get(key) != expected.get(key)
            ]
            if mismatch:
                reason = f"incremental identity changed: {', '.join(mismatch)}"
            else:
                state = candidate
        elif candidate is not None:
            reason = "incremental manifest root is not an object"
    if state is not None:
        entries = state.get("frames")
        last = state.get("last_committed")
        next_frame = state.get("next_frame")
        if (
            not isinstance(entries, list)
            or not isinstance(last, int)
            or not isinstance(next_frame, int)
            or next_frame != last + 1
            or [entry.get("frame") for entry in entries] != list(range(start, last + 1))
            or next_frame > end + 1
        ):
            reason = "incremental manifest counters are invalid"
        else:
            for entry in entries:
                frame = int(entry["frame"])
                target = output / "frames" / f"{frame:06d}"
                checksums = entry.get("checksums")
                if not isinstance(checksums, dict):
                    reason = f"incremental frame {frame} has no checksums"
                    break
                for name, checksum in checksums.items():
                    path = target / name
                    if not path.exists() or sha256_file(path) != checksum:
                        reason = f"incremental frame {frame} checksum mismatch for {name}"
                        break
                if reason is not None:
                    break
    if reason is None and state is not None:
        for child in list((output / "frames").iterdir()):
            if child.name.startswith(".staging-"):
                shutil.rmtree(child, ignore_errors=True)
                continue
            try:
                index = int(child.name)
            except ValueError:
                shutil.rmtree(child, ignore_errors=True)
                continue
            if start <= index <= end and index >= int(state["next_frame"]):
                shutil.rmtree(child, ignore_errors=True)
        return state, None

    old_name = output.name + ".invalidated"
    with (output.parent / f"{old_name}.json").open("w", encoding="utf-8") as handle:
        json.dump(
            {
                "reason": reason,
                "at": time.time(),
                "expected_identity": expected,
            },
            handle,
            indent=2,
            ensure_ascii=False,
        )
        handle.write("\n")
    shutil.rmtree(output)
    return expected, reason


def _commit_incremental_frame(
    output: Path,
    state: dict[str, Any],
    frame: int,
    result: dict[str, Any],
) -> None:
    staging = output / "frames" / f".staging-{frame:06d}-{os.getpid()}-{time.time_ns()}"
    if staging.exists():
        shutil.rmtree(staging)
    write_result_frame(staging, result)
    checksums = {
        path.name: sha256_file(path)
        for path in sorted(staging.iterdir())
        if path.is_file()
    }
    target = output / "frames" / f"{frame:06d}"
    if target.exists():
        shutil.rmtree(target)
    os.replace(staging, target)
    state["frames"].append(
        {"frame": frame, "checksums": checksums}
    )
    state["last_committed"] = frame
    state["next_frame"] = frame + 1
    state["status"] = "active"
    write_json(output / "incremental_manifest.json", state)


def _compare_runs(incremental: Path, full: Path, count: int) -> tuple[list[dict[str, Any]], bool]:
    float_files = (
        "final_color.npy",
        "motion_vectors.npy",
        "reprojected_color.npy",
        "spatial_aa.npy",
        "depth.npy",
        "history_weight.npy",
    )
    boolean_files = ("validity_mask.npy", "ghost_mask.npy")
    frames: list[dict[str, Any]] = []
    all_equal = True
    for frame in range(count):
        first_dir = incremental / "frames" / f"{frame:06d}"
        second_dir = full / "frames" / f"{frame:06d}"
        max_diffs = {
            name: _max_abs(
                np.load(first_dir / name, allow_pickle=False),
                np.load(second_dir / name, allow_pickle=False),
            )
            for name in float_files
        }
        bool_mismatch = {
            name: int(
                np.count_nonzero(
                    np.load(first_dir / name, allow_pickle=False)
                    != np.load(second_dir / name, allow_pickle=False)
                )
            )
            for name in boolean_files
        }
        frame_equal = all(value == 0.0 for value in max_diffs.values()) and all(
            value == 0 for value in bool_mismatch.values()
        )
        all_equal = all_equal and frame_equal
        frames.append(
            {
                "frame": frame,
                "pixel_exact": frame_equal,
                "max_abs_difference": max_diffs,
                "mask_mismatch_pixels": bool_mismatch,
            }
        )
    return frames, all_equal


def run_incremental(
    scene_root: str | Path,
    baseline_run: str | Path,
    change: dict[str, Any] | None,
    output_dir: str | Path,
    *,
    patched_config: dict[str, Any] | None = None,
    progress: Any = None,
) -> dict[str, Any]:
    base_scene = load_scene(scene_root)
    baseline = Path(baseline_run)
    output = Path(output_dir)
    if output.resolve() in (baseline.resolve(), base_scene.root):
        raise TaaError("E_CONFIG", "incremental output must not overwrite the scene or baseline run")
    if patched_config is not None:
        changed_config = merge_config_override(base_scene.config, patched_config)
        change_description: dict[str, Any] = {"patched_config": True}
    else:
        if change is None:
            raise TaaError("E_CONFIG", "either change or patched_config is required")
        changed_config = apply_change_patch(base_scene.config, change)
        change_description = change
    if progress is not None:
        progress("generating changed deterministic scene")

    with tempfile.TemporaryDirectory(prefix="taa-incremental-", dir=str(output.parent if output.parent.exists() else None)) as temp:
        temporary = Path(temp)
        changed_scene_root = generate_scene(changed_config, temporary / "scene")
        changed_scene = load_scene(changed_scene_root)
        direct = detect_direct_changes(base_scene, changed_scene)
        start, end, dependency = affected_interval(
            direct,
            base_scene.frame_count,
            int(changed_config["taa"]["history_reset_span"]),
        )
        output.parent.mkdir(parents=True, exist_ok=True)
        state, invalidation_reason = _load_or_initialize_incremental_state(
            output,
            base_scene,
            baseline,
            changed_config,
            start,
            end,
        )
        (output / "frames").mkdir(parents=True, exist_ok=True)
        if not (output / "incremental_manifest.json").exists() or invalidation_reason is not None:
            write_json(output / "incremental_manifest.json", state)
        reused = _copy_reused_frames(baseline, output, start, end, base_scene.frame_count)

        resume_from = int(state["next_frame"])
        previous = None
        history_color = None
        previous_final = None
        if resume_from > start:
            previous = changed_scene.load_frame(resume_from - 1)
            history_color = np.load(
                output / "frames" / f"{resume_from - 1:06d}" / "final_color.npy",
                allow_pickle=False,
            )
            previous_final = history_color
        elif start > 0:
            previous = changed_scene.load_frame(start - 1)
            history_color = np.load(
                baseline / "frames" / f"{start - 1:06d}" / "final_color.npy",
                allow_pickle=False,
            )
            previous_final = history_color

        processed_this_run: list[int] = []
        kill_after = None
        raw_kill = os.environ.get("TAA_KILL_AFTER_INCREMENTAL_FRAME")
        if raw_kill:
            try:
                kill_after = int(raw_kill)
            except ValueError:
                kill_after = None
        for frame_index in range(resume_from, end + 1):
            frame = changed_scene.load_frame(frame_index)
            if frame_index == 0:
                previous = frame
                history_color = frame.history_color
                previous_final = None
            if progress is not None:
                progress(f"incremental frame {frame_index + 1}/{base_scene.frame_count}")
            result = process_frame(
                frame,
                previous,
                history_color,
                previous_final,
                changed_config,
            )
            _commit_incremental_frame(output, state, frame_index, result)
            processed_this_run.append(frame_index)
            if kill_after is not None and frame_index == kill_after:
                if progress is not None:
                    progress(f"test termination requested after incremental frame {frame_index}")
                os._exit(137)
            previous = frame
            history_color = result["final_color"]
            previous_final = result["final_color"]
        if int(state["next_frame"]) == end + 1:
            state["status"] = "complete"
            write_json(output / "incremental_manifest.json", state)

        for frame_index in range(base_scene.frame_count):
            write_ppm(
                output / "frames" / f"{frame_index:06d}" / "reference.ppm",
                changed_scene.load_frame(frame_index).reference,
            )

        qualities = [
            json.loads(
                (output / "frames" / f"{frame_index:06d}" / "quality.json").read_text(encoding="utf-8")
            )
            for frame_index in range(base_scene.frame_count)
        ]
        quality_report = build_quality_report_from_qualities(qualities, changed_config)
        write_json(output / "quality_report.json", quality_report)
        write_json(output / "processing_parameters.json", processing_parameters(changed_config))
        write_json(output / "incremental_changed_config.json", changed_config)

        if progress is not None:
            progress("running full recomputation for local/full pixel comparison")
        full_run = temporary / "full"
        run_scene(changed_scene_root, full_run, config=changed_config, resume=False)
        comparisons, all_equal = _compare_runs(output, full_run, base_scene.frame_count)

    report = {
        **dependency,
        "frame_count": base_scene.frame_count,
        "recomputed_frames": list(range(start, end + 1)),
        "recomputed_frame_count": end - start + 1,
        "processed_this_run": processed_this_run,
        "reused_frames": reused,
        "reused_frame_count": len(reused),
        "not_full_recompute": end - start + 1 < base_scene.frame_count,
        "baseline_run": str(baseline),
        "change": change_description,
        "incremental_recovery": {
            "resumed_from_frame": resume_from,
            "invalidated_reason": invalidation_reason,
        },
        "pixel_comparison": {
            "tolerance": 0.0,
            "arrays": [
                "final_color",
                "motion_vectors",
                "reprojected_color",
                "spatial_aa",
                "depth",
                "history_weight",
                "validity_mask",
                "ghost_mask",
            ],
            "all_frames_pixel_exact": all_equal,
        },
        "frames": comparisons,
        "pass": all_equal and bool(direct),
    }
    write_json(output / "incremental_report.json", report)
    return report
