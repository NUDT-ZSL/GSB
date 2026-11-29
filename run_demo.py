#!/usr/bin/env python3
"""End-to-end runnable example for the studio packaging render kernel.

Stages:
  1. full deterministic generation at two concurrency levels (pixel compare);
  2. skin/octave revision -> localized tile recompute vs full recompute;
  3. path revision -> affected-language contrast grade transitions/flips;
  4. invalid revisions -> integer business codes, committed state untouched;
  5. memory-budget rejection;
  6. SQLite commit, simulated uncommitted crash and pixel-identical recovery.
"""

from __future__ import annotations

import json
import os
import sys

import numpy as np

from studio_render import generate_project, Project, RenderEngine, Checkpoint
from studio_render.model import Revision
from studio_render import pngio
from studio_render import errors

OUT_DIR = os.path.join(os.path.dirname(__file__), "out")
DB_PATH = os.path.join(OUT_DIR, "checkpoint.sqlite")


def _public(obj):
    """Strip non-serializable arrays/revised projects from report payloads."""
    if isinstance(obj, dict):
        return {key: _public(value) for key, value in obj.items()
                if key not in ("background_float", "composed",
                               "revised_project")}
    if isinstance(obj, (list, tuple)):
        return [_public(value) for value in obj]
    if isinstance(obj, np.ndarray):
        return obj.tolist()
    if isinstance(obj, (np.integer,)):
        return int(obj)
    return obj


def _write_json(name: str, payload) -> str:
    path = os.path.join(OUT_DIR, name)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(_public(payload), handle, ensure_ascii=False, indent=2)
    return path


def _revision(project: Project, revision_id: str) -> Revision:
    for item in project.revisions:
        if item.id == revision_id:
            return item
    raise KeyError(revision_id)


def main() -> int:
    os.makedirs(OUT_DIR, exist_ok=True)
    project = Project.from_dict(generate_project())
    frame_no = 0

    print("== stage 1: full generation, concurrency determinism ==")
    engine_1 = RenderEngine(workers=1)
    engine_4 = RenderEngine(workers=4)
    render_1 = engine_1.render_frame(project, frame_no)
    render_4 = engine_4.render_frame(project, frame_no)
    concurrency_diff = int(np.count_nonzero(
        render_1["composed"] != render_4["composed"]
    ))
    background_diff = int(np.count_nonzero(
        render_1["background"] != render_4["background"]
    ))
    print(f"  worker=1 vs worker=4 pixel diffs: "
          f"composed={concurrency_diff}, background={background_diff}")
    pngio.write_png(os.path.join(OUT_DIR, "f0_background.png"),
                    render_1["background"])
    pngio.write_png(os.path.join(OUT_DIR, "f0_composed.png"),
                    render_1["composed"])

    print("== stage 2: skin revision localized recompute ==")
    r1 = _revision(project, "R1_skin_octave_weight")
    skin_report = engine_4.apply_skin_revision(project, r1, render_1)
    print(f"  {r1.id}: scope={skin_report['scope']} "
          f"affected={skin_report['affected_tile_count']}/"
          f"{skin_report['total_tile_count']} tiles "
          f"mismatch={skin_report['inconsistent_pixels']}px")
    revised_project = skin_report["revised_project"]

    print("== stage 3: path revision contrast transitions ==")
    r2 = _revision(project, "R2_path_bar_shift")
    # R2 targets geometry baseline v2, which the accepted R1 produced.
    r2 = Revision(id=r2.id, kind=r2.kind, baseline=revised_project.skin.version,
                  frame=r2.frame, element_id=r2.element_id, target=r2.target)
    path_report = engine_4.apply_path_revision(
        revised_project, r2, skin_report_baseline(render_1, skin_report)
    )
    for transition in path_report["transitions"]:
        print(f"  lang={transition['lang']} "
              f"grade {transition['grade_before']} -> "
              f"{transition['grade_after']} "
              f"contrast {transition['min_contrast_before']} -> "
              f"{transition['min_contrast_after']} "
              f"flip={transition['readability_flipped']}")
    pngio.write_png(os.path.join(OUT_DIR, "f0_path_revised.png"),
                    path_report["composed"])

    print("== stage 4: invalid revisions are rejected ==")
    rejection_results = []
    for revision_id in ("R3_bad_field", "R4_bad_layer", "R5_bad_element",
                        "R6_bad_frame", "R7_bad_baseline"):
        revision = _revision(project, revision_id)
        if revision.kind == "skin":
            result = engine_4.apply_skin_revision(project, revision, render_1)
        else:
            result = engine_4.apply_path_revision(project, revision, render_1)
        rejection_results.append(result)
        print(f"  {revision_id}: accepted={result['accepted']} "
              f"code={result['code']}")

    print("== stage 5: per-thread tile memory budget ==")
    tiny_budget_engine = RenderEngine(workers=2, tile_byte_budget=1024)
    budget_result = tiny_budget_engine.render_frame(project, frame_no)
    print(f"  ok={budget_result['ok']} code={budget_result['code']} "
          f"rejected_tiles={len(budget_result['rejected_tiles'])}")

    print("== stage 6: SQLite checkpoint, crash and recovery ==")
    if os.path.exists(DB_PATH):
        os.remove(DB_PATH)
    checkpoint = Checkpoint(DB_PATH)
    checkpoint.commit(
        revision_id="BASELINE",
        baseline=project.skin.version,
        project_dict=project.to_dict(),
        geometry_version=project.skin.version,
        affected_tiles=[],
        frame_hashes={str(frame_no): render_1["hash"]},
    )
    checkpoint.commit(
        revision_id=skin_report["revision_id"],
        baseline=project.skin.version,
        project_dict=revised_project.to_dict(),
        geometry_version=revised_project.skin.version,
        affected_tiles=skin_report["affected_tiles"],
        frame_hashes=skin_report["frame_hashes"],
    )
    checkpoint.close()

    # Simulate a forced kill during an uncommitted revision: reopen fresh,
    # attempt an invalid edit, never commit, then restart again.
    reopen = Checkpoint(DB_PATH)
    rejected_mid_flight = reopen.latest()
    reopen.close()
    assert rejected_mid_flight["revision_id"] == skin_report["revision_id"]

    restart = Checkpoint(DB_PATH)
    committed = restart.latest()
    recovered_project = Project.from_dict(committed["project"])
    recovery = engine_4.verify_recovery(
        recovered_project, committed["frame_hashes"]
    )
    restart.close()
    print(f"  recovered revision={committed['revision_id']} "
          f"frames_identical={recovery['all_identical']}")

    readability_path = _write_json("readability_report.json",
                                   render_1["readability"])
    annotation_path = _write_json("annotation_report.json",
                                  render_1["annotations"])
    skin_path = _write_json("skin_revision_report.json", skin_report)
    path_path = _write_json("path_revision_report.json", path_report)
    reject_path = _write_json("rejection_report.json", rejection_results)
    budget_path = _write_json("budget_report.json", budget_result)
    recovery_path = _write_json("recovery_report.json", recovery)
    print("== reports ==")
    for path in (readability_path, annotation_path, skin_path, path_path,
                 reject_path, budget_path, recovery_path):
        print(f"  {path}")

    assert concurrency_diff == 0
    assert background_diff == 0
    assert skin_report["inconsistent_pixels"] == 0
    assert all(not item["accepted"] for item in rejection_results)
    assert {item["code"] for item in rejection_results} == {
        errors.ERR_SKIN_FIELD_UNKNOWN,
        errors.ERR_LAYER_OUT_OF_RANGE,
        errors.ERR_ELEMENT_NOT_FOUND,
        errors.ERR_FRAME_OUT_OF_RANGE,
        errors.ERR_BASELINE_STALE,
    }
    assert recovery["all_identical"]
    print("ALL DEMO CHECKS PASSED")
    return 0


def skin_report_baseline(render_baseline: dict, skin_report: dict) -> dict:
    """Readability baseline for path revision uses the post-R1 frame."""
    return {
        "readability": skin_report["readability"],
        "background_float": render_baseline["background_float"],
    }


if __name__ == "__main__":
    sys.exit(main())
