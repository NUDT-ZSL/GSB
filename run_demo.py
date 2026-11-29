#!/usr/bin/env python3
"""Entry point: generate samples, inpaint them, verify incremental recompute,
write reports and serve the local maintenance demo on 127.0.0.1.

Usage:
    python run_demo                # full pipeline + incremental checks + server
    python run_demo --no-serve     # write outputs and exit
    python run_demo --port 9000    # choose a preferred localhost port
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np

from mech_inpaint import generator, incremental, pipeline, server, util

ROOT = Path(__file__).resolve().parent
OUTPUT_DIR = ROOT / "output"
WEB_DIR = ROOT / "web"
SEED = 20261129


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--no-serve", action="store_true",
                        help="run the pipeline and exit without starting HTTP")
    parser.add_argument("--port", type=int, default=server.DEFAULT_PORT)
    parser.add_argument("--seed", type=int, default=SEED)
    return parser.parse_args()


def run() -> int:
    args = parse_args()
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    summaries = []

    for sample in generator.generate_all(args.seed):
        print(f"[pipeline] {sample.component_id}: "
              f"mask={int(sample.mask.sum())}px "
              f"defects={len(sample.defects)}")
        result = pipeline.run_pipeline(sample)
        report = pipeline.write_outputs(result, OUTPUT_DIR)

        # Requirement 7: local mask edit -> incremental vs full recompute.
        # Pick a pixel that is actually inside the defect so the edit is
        # guaranteed to touch a filled block.
        defect_ys, defect_xs = np.where(sample.mask)
        anchor_y = int(defect_ys[len(defect_ys) // 2])
        anchor_x = int(defect_xs[len(defect_xs) // 2])
        mask_record = incremental.recompute_and_verify(
            result,
            change_type="mask",
            output_dir=OUTPUT_DIR,
            edited_mask=incremental.edit_mask(
                sample.mask, center_y=anchor_y, center_x=anchor_x,
                radius=4, add=False),
        )
        # Requirement 7: local sample-library invalidation.
        used_ids = {record.source_patch_id
                    for record in result.fill_history}
        used = [p for p in result.patch_records
                if p.patch_id in used_ids]
        patch_id = sorted(used, key=lambda p: p.patch_id)[
            len(used) // 2].patch_id if used else None
        library_record = incremental.recompute_and_verify(
            result,
            change_type="sample_library",
            output_dir=OUTPUT_DIR,
            invalidated_patch_id=patch_id,
        )
        util.write_json(
            OUTPUT_DIR / sample.component_id / "incremental" / "summary.json",
            {"mask_change": mask_record,
             "sample_library_change": library_record})

        summaries.append({
            "component_id": sample.component_id,
            "version": result.version,
            "continuity_score": result.continuity.score,
            "lbp_chi": result.continuity.lbp_chi,
            "hog_chi": result.continuity.hog_chi,
            "gradient_jump_p95":
                result.seam.metrics["p95_gradient_jump"],
            "seam_pixels": result.seam.metrics["seam_pixel_count"],
            "accuracy_passed": result.accuracy["all_passed"],
            "incremental_mask_identical": mask_record["pixel_identical"],
            "incremental_library_identical":
                library_record["pixel_identical"],
        })

    util.write_json(OUTPUT_DIR / "summary.json",
                    {"seed": args.seed, "components": summaries})
    print("\n=== 验收汇总 ===")
    for item in summaries:
        print(
            f"{item['component_id']:<16} "
            f"score={item['continuity_score']:6.2f} "
            f"gradP95={item['gradient_jump_p95']:6.2f} "
            f"seams={item['seam_pixels']:4d} "
            f"accuracy={'PASS' if item['accuracy_passed'] else 'FAIL'} "
            f"incremental={'PASS' if (item['incremental_mask_identical'] and item['incremental_library_identical']) else 'FAIL'}"
        )

    if args.no_serve:
        return 0

    httpd = server.serve(OUTPUT_DIR, WEB_DIR, port=args.port)
    print("按 Ctrl+C 停止服务。")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n[demo] shutting down")
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(run())
