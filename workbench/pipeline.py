from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import numpy as np

from .config import config_hash, dependency_closure, interval_frames
from .io_utils import (
    atomic_save_npz,
    ensure_dir,
    load_json,
    load_npy,
    save_json,
    write_ppm,
)
from .keying import run_keying
from .render import (
    build_highlight_overlay,
    load_full_frames,
    plan_sequence,
    render_sequence,
    save_version_snapshot,
)
from .rerender import compare_sequences, local_rerender
from .synth import (
    DEFAULT_SEED,
    build_revision_configs,
    build_sample_config,
    generate_sample,
)
from .validation import keyword_window_conflicts, validate_config
from .verify import build_verification_report


def _write_highlights(
    root: Path,
    version: str,
    config: dict[str, Any],
    timestamps: np.ndarray,
) -> dict[str, Any]:
    rgba, mask = build_highlight_overlay(config, timestamps)
    path = root / "render" / "highlights" / f"{version}.npz"
    atomic_save_npz(path, rgba=rgba, mask=mask)
    return {
        "file": str(path.relative_to(root)),
        "shape": list(rgba.shape),
        "active_pixel_count": int(mask.sum()),
        "active_frame_count": int(np.any(mask, axis=(1, 2)).sum()),
        "fill_rgba": [255, 215, 42, 107],
        "border_rgba": [224, 126, 18, 255],
    }


def _write_previews(
    root: Path,
    main_frames: np.ndarray,
    sign_frames: np.ndarray,
    alpha: np.ndarray,
    foreground: np.ndarray,
    truth: np.ndarray,
    final_frames: np.ndarray,
) -> dict[str, Any]:
    preview_dir = ensure_dir(root / "previews")
    sign_ids = [0, 24, 48, 72, 96]
    sign_sheet = np.concatenate([sign_frames[index] for index in sign_ids], axis=1)
    write_ppm(preview_dir / "sign_material_contact.ppm", sign_sheet)

    frame0 = 24
    checker_value = np.indices((sign_frames.shape[1], sign_frames.shape[2]))
    checker = np.where(
        ((checker_value[0] // 8 + checker_value[1] // 8) % 2) == 0, 165, 85
    ).astype(np.uint8)
    checker_rgb = np.stack([checker, checker, checker], axis=-1)
    keyed = (
        alpha[frame0][..., None] * foreground[frame0].astype(np.float32)
        + (1.0 - alpha[frame0][..., None]) * checker_rgb.astype(np.float32)
    )
    keyed_rgb = np.clip(np.rint(keyed), 0, 255).astype(np.uint8)
    alpha_rgb = np.repeat((alpha[frame0] * 255).astype(np.uint8)[..., None], 3, axis=2)
    truth_rgb = np.repeat((truth[frame0] * 255).astype(np.uint8)[..., None], 3, axis=2)
    keying_sheet = np.concatenate(
        [sign_frames[frame0], keyed_rgb, alpha_rgb, truth_rgb], axis=1
    )
    write_ppm(preview_dir / "keying_contact.ppm", keying_sheet)

    final_ids = [5, 35, 65, 95]
    final_sheet = np.concatenate([final_frames[index] for index in final_ids], axis=1)
    write_ppm(preview_dir / "final_v3_contact.ppm", final_sheet)
    write_ppm(preview_dir / "main_frame_0.ppm", main_frames[0])

    manifest = {
        "sign_material_contact.ppm": {
            "frames": sign_ids,
            "layout": "horizontal RGB frames",
        },
        "keying_contact.ppm": {
            "frame": frame0,
            "layout": "input | keyed-on-checker | alpha | contour truth",
        },
        "final_v3_contact.ppm": {
            "frames": final_ids,
            "layout": "horizontal final local-rerender frames",
        },
        "main_frame_0.ppm": {"frame": 0},
        "format": "binary PPM (P6), no external image dependency",
    }
    save_json(preview_dir / "manifest.json", manifest)
    return manifest


def run_workbench(
    output_dir: str | Path,
    seed: int = DEFAULT_SEED,
    fresh: bool = False,
) -> dict[str, Any]:
    root = Path(output_dir)
    if fresh and root.exists():
        shutil.rmtree(root)
    ensure_dir(root)

    base_config = build_sample_config(seed=seed)
    revisions = build_revision_configs(base_config)
    sample_dir = root / "sample"
    sample = generate_sample(base_config, sample_dir)
    timestamps = sample["timestamps"]
    main_frames = sample["main_frames"]
    sign_frames = sample["sign_frames"]
    hand_truth = sample["hand_alpha_truth"]
    hand_contour_truth = sample["hand_contour_truth"]
    configs = {"v1": base_config, "v2": revisions["v2"], "v3": revisions["v3"]}
    config_files = {
        "v1": "sample/config.json",
        "v2": "sample/revisions/v2_config.json",
        "v3": "sample/revisions/v3_config.json",
    }

    alpha, foreground, keying_report = run_keying(sample_dir, root / "keying")
    for version, config in configs.items():
        if version != "v1":
            save_json(sample_dir / "revisions" / f"{version}_config.json", config)

    validation_reports: dict[str, dict[str, Any]] = {}
    conflict_reports: dict[str, dict[str, Any]] = {}
    report_dir = ensure_dir(root / "reports")
    highlight_reports: dict[str, dict[str, Any]] = {}
    for version, config in configs.items():
        validation = validate_config(config, timestamps)
        conflicts = keyword_window_conflicts(config, timestamps)
        validation_reports[version] = validation
        conflict_reports[version] = conflicts
        save_json(report_dir / f"validation_{version}.json", validation)
        save_json(report_dir / f"conflicts_{version}.json", conflicts)
        highlight_reports[version] = _write_highlights(
            root, version, config, timestamps
        )

    snapshot_root = ensure_dir(root / "render" / "snapshots")
    reference_root = ensure_dir(root / "render" / "references")

    v1_frames, _ = render_sequence(
        base_config, main_frames, alpha, foreground, timestamps
    )
    v1_metadata = save_version_snapshot(
        snapshot_root / "v1",
        "v1",
        v1_frames,
        plan_sequence(base_config, timestamps),
        base_config,
        timestamps,
        {
            "kind": "baseline_full_render",
            "base_version": None,
            "changed_segments": [],
            "affected_frames": list(range(len(timestamps))),
            "affected_ranges": [[0, len(timestamps) - 1]],
            "rendered_frame_count": len(timestamps),
            "reused_frame_count": 0,
            "segment_reuse": [
                {
                    "segment_id": int(segment["id"]),
                    "frame_range": (
                        [
                            interval_frames(
                                timestamps,
                                float(segment["start"]),
                                float(segment["end"]),
                            )[0],
                            interval_frames(
                                timestamps,
                                float(segment["start"]),
                                float(segment["end"]),
                            )[-1],
                        ]
                    ),
                    "frame_count": len(
                        interval_frames(
                            timestamps,
                            float(segment["start"]),
                            float(segment["end"]),
                        )
                    ),
                    "rendered_frame_count": len(
                        interval_frames(
                            timestamps,
                            float(segment["start"]),
                            float(segment["end"]),
                        )
                    ),
                    "reused_frame_count": 0,
                    "fully_reused": False,
                    "rendered_frame_ranges": [
                        [
                            interval_frames(
                                timestamps,
                                float(segment["start"]),
                                float(segment["end"]),
                            )[0],
                            interval_frames(
                                timestamps,
                                float(segment["start"]),
                                float(segment["end"]),
                            )[-1],
                        ]
                    ],
                    "reused_frame_ranges": [],
                }
                for segment in base_config["segments"]
            ],
        },
    )

    comparisons: dict[str, dict[str, Any]] = {}
    version_records: list[dict[str, Any]] = [
        {
            "version": "v1",
            "base_version": None,
            "kind": "baseline_full_render",
            "config_file": config_files["v1"],
            "config_hash": config_hash(base_config),
            "frame_count": len(timestamps),
            "changed_segments": [],
            "changed_captions": [],
            "changed_keywords": [],
            "changed_global_keys": [],
            "affected_frames": list(range(len(timestamps))),
            "affected_ranges": [[0, len(timestamps) - 1]],
            "rendered_frame_count": len(timestamps),
            "reused_frame_count": 0,
            "snapshot_dir": "render/snapshots/v1",
            "reference_dir": None,
            "validation_file": "reports/validation_v1.json",
            "conflict_file": "reports/conflicts_v1.json",
            "highlight_file": highlight_reports["v1"]["file"],
            "comparison_file": None,
        }
    ]

    previous_version = "v1"
    previous_frames = v1_frames
    previous_config = base_config
    for version in ("v2", "v3"):
        current_config = configs[version]
        closure = dependency_closure(
            previous_config, current_config, timestamps, len(timestamps)
        )
        local_frames, local_bundle = local_rerender(
            previous_frames,
            previous_config,
            current_config,
            main_frames,
            alpha,
            foreground,
            timestamps,
            closure,
        )
        metadata = local_bundle["metadata"]
        metadata["base_version"] = previous_version
        metadata["previous_config_hash"] = config_hash(previous_config)
        save_version_snapshot(
            snapshot_root / version,
            version,
            local_frames,
            local_bundle["decisions"],
            current_config,
            timestamps,
            metadata,
        )

        full_frames, _ = render_sequence(
            current_config, main_frames, alpha, foreground, timestamps
        )
        save_version_snapshot(
            reference_root / f"{version}_full",
            version,
            full_frames,
            plan_sequence(current_config, timestamps),
            current_config,
            timestamps,
            {
                "kind": "full_reference_render",
                "base_version": None,
                "changed_segments": closure["changes"]["changed_segments"],
                "affected_frames": closure["affected_frames"],
                "affected_ranges": closure["affected_ranges"],
                "rendered_frame_count": len(timestamps),
                "reused_frame_count": 0,
            },
        )

        comparison = compare_sequences(
            local_frames, full_frames, closure["affected_frames"]
        )
        comparison["version"] = version
        comparison["affected_ranges"] = closure["affected_ranges"]
        comparison["unaffected_pixels_equal_previous"] = metadata[
            "unaffected_pixels_equal_previous"
        ]
        comparisons[version] = comparison
        save_json(report_dir / f"comparison_{version}.json", comparison)

        fully_reused_segments = [
            item["segment_id"]
            for item in metadata["segment_reuse"]
            if item["fully_reused"]
        ]
        version_records.append(
            {
                "version": version,
                "base_version": previous_version,
                "kind": "local_rerender_snapshot",
                "config_file": config_files[version],
                "config_hash": config_hash(current_config),
                "previous_config_hash": config_hash(previous_config),
                "frame_count": len(timestamps),
                "changed_segments": closure["changes"]["changed_segments"],
                "changed_captions": closure["changes"]["changed_captions"],
                "changed_keywords": closure["changes"]["changed_keywords"],
                "changed_global_keys": closure["changes"]["changed_global_keys"],
                "affected_frames": closure["affected_frames"],
                "affected_ranges": closure["affected_ranges"],
                "rendered_frame_count": metadata["rendered_frame_count"],
                "reused_frame_count": metadata["reused_frame_count"],
                "fully_reused_segments": fully_reused_segments,
                "segment_reuse": metadata["segment_reuse"],
                "snapshot_dir": f"render/snapshots/{version}",
                "reference_dir": f"render/references/{version}_full",
                "validation_file": f"reports/validation_{version}.json",
                "conflict_file": f"reports/conflicts_{version}.json",
                "highlight_file": highlight_reports[version]["file"],
                "comparison_file": f"reports/comparison_{version}.json",
                "comparison": comparison,
            }
        )
        previous_version = version
        previous_frames = local_frames
        previous_config = current_config

    versions_payload = {
        "schema_version": 1,
        "base_version": "v1",
        "latest_version": "v3",
        "config_fingerprint_rule": "SHA-256 over canonical JSON",
        "versions": version_records,
    }
    save_json(report_dir / "versions.json", versions_payload)

    geometries = {}
    for version in ("v1", "v2", "v3"):
        geometries[version] = load_json(
            snapshot_root / version / "geometry.json"
        )

    _write_previews(
        root,
        main_frames,
        sign_frames,
        alpha,
        foreground,
        hand_contour_truth,
        previous_frames,
    )

    verification = build_verification_report(
        output_root=root,
        sample_dir=sample_dir,
        keying_report=keying_report,
        validations=validation_reports,
        conflicts=conflict_reports,
        geometries=geometries,
        comparisons=comparisons,
        versions=versions_payload,
        config=base_config,
    )
    summary_json = {
        "output_root": str(root.resolve()),
        "overall_pass": verification["overall_pass"],
        "latest_version": "v3",
        "keying": {
            name: verification["keying"]["metrics"][name]
            for name in (
                "edge_alpha_mae",
                "hand_alpha_mae",
                "alpha_iou_at_0_5",
                "chroma_spill_ratio",
            )
        },
        "local_rerender": {
            version: {
                "consistent": comparison["consistent"],
                "first_divergence_frame": comparison["first_divergence_frame"],
                "pixel_mismatch_count": comparison["pixel_mismatch_count"],
            }
            for version, comparison in comparisons.items()
        },
        "conflicts": {
            version: conflict_reports[version]["conflict_count"]
            for version in conflict_reports
        },
        "validation_ok": {
            version: validation_reports[version]["ok"]
            for version in validation_reports
        },
        "reports": {
            "verification": "verification/report.json",
            "summary": "verification/summary.md",
            "versions": "reports/versions.json",
        },
    }
    save_json(root / "run_summary.json", summary_json)
    _ = v1_metadata
    return {
        "summary": summary_json,
        "verification": verification,
        "keying": keying_report,
        "sample": sample,
        "versions": versions_payload,
    }
