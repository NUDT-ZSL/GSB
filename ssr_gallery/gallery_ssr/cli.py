"""Command line interface: render, update, verify."""

from __future__ import annotations

import argparse
import os
import sys

import numpy as np

from . import io
from .incremental import (
    incremental_render,
    influence_mask,
    load_result,
    save_result,
)
from .render import Renderer, compute_occlusion_boundaries
from .scene import load_scene
from .truth import load_truth
from .verify import check_occlusion, check_truth_pixels, compare_results


def _write_visualizations(out_dir, outputs, gbuffer):
    boundary = compute_occlusion_boundaries(gbuffer)
    io.write_ppm(
        os.path.join(out_dir, "reflection_color.ppm"),
        io.color_map(outputs["color"]),
    )
    io.write_ppm(
        os.path.join(out_dir, "visibility.ppm"),
        io.visibility_map(outputs["visibility"]),
    )
    io.write_pgm(
        os.path.join(out_dir, "intensity.pgm"),
        io.intensity_map(outputs["intensity"]),
    )
    io.write_ppm(
        os.path.join(out_dir, "occlusion_boundary.ppm"),
        io.boundary_map(boundary, outputs["color"]),
    )


def _truth_section(scene, truth_path, outputs):
    truth = load_truth(truth_path)
    checks = check_truth_pixels(scene, truth, outputs)
    mismatches = check_occlusion(truth, outputs["visibility"])
    return {
        "truth_file": truth_path,
        "truth_checks": checks,
        "truth_passed": all(c["within_tolerance"] for c in checks),
        "occlusion_mismatch_count": len(mismatches),
        "occlusion_mismatches": mismatches,
    }


def cmd_render(args):
    scene = load_scene(args.scene)
    os.makedirs(args.out, exist_ok=True)
    renderer = Renderer(scene)
    outputs = renderer.render()
    save_result(os.path.join(args.out, "result.npz"), outputs)
    _write_visualizations(args.out, outputs, renderer.gbuffer)
    report = {
        "command": "render",
        "scene": args.scene,
        "pixel_count": int(renderer.width * renderer.height),
    }
    if args.truth:
        report.update(_truth_section(scene, args.truth, outputs))
        report["passed"] = report["truth_passed"] and (
            report["occlusion_mismatch_count"] == 0
        )
    io.write_report(os.path.join(args.out, "consistency_report.json"), report)
    print("rendered %s -> %s" % (args.scene, args.out))
    if args.truth:
        print("truth passed: %s" % report["truth_passed"])
        print("occlusion mismatches: %d" % report["occlusion_mismatch_count"])
    return 0


def cmd_update(args):
    old_scene = load_scene(args.old_scene)
    new_scene = load_scene(args.new_scene)
    old_outputs = load_result(args.old_result)
    os.makedirs(args.out, exist_ok=True)

    mask = influence_mask(old_scene, new_scene, old_outputs)
    merged = incremental_render(new_scene, old_outputs, mask)

    full_renderer = Renderer(new_scene)
    full = full_renderer.render()

    diff_report, diff_mask = compare_results(merged, full)
    missed = []
    if diff_report["diff_pixel_count"]:
        for x, y in diff_report["diff_pixels"]:
            if not mask[y, x]:
                missed.append([x, y])

    save_result(os.path.join(args.out, "result.npz"), merged)
    _write_visualizations(args.out, merged, full_renderer.gbuffer)
    io.write_pgm(os.path.join(args.out, "influence_mask.pgm"), io.mask_map(mask))

    report = {
        "command": "update",
        "old_scene": args.old_scene,
        "new_scene": args.new_scene,
        "mask_pixel_count": int(np.count_nonzero(mask)),
        "missed_pixels": missed,
        "incremental_matches_full": diff_report["diff_pixel_count"] == 0,
    }
    report.update(diff_report)
    if args.truth:
        report.update(_truth_section(new_scene, args.truth, merged))
    report["passed"] = (
        diff_report["diff_pixel_count"] == 0
        and not missed
        and report.get("truth_passed", True)
        and report.get("occlusion_mismatch_count", 0) == 0
    )
    io.write_report(os.path.join(args.out, "consistency_report.json"), report)
    print("mask pixels: %d" % report["mask_pixel_count"])
    print("diff pixels: %d" % report["diff_pixel_count"])
    print("max deviation: %g" % report["max_channel_deviation"])
    print("missed pixels: %d" % len(missed))
    print("passed: %s" % report["passed"])
    return 0 if report["passed"] else 1


def cmd_verify(args):
    scene = load_scene(args.scene)
    outputs = load_result(args.result)
    report = {"command": "verify", "scene": args.scene}
    report.update(_truth_section(scene, args.truth, outputs))
    report["passed"] = report["truth_passed"] and (
        report["occlusion_mismatch_count"] == 0
    )
    if args.out:
        os.makedirs(args.out, exist_ok=True)
        io.write_report(os.path.join(args.out, "verify_report.json"), report)
    for check in report["truth_checks"]:
        print(
            "pixel %s: point_err=%.4f len_err=%.4f screen_err=%.4f ok=%s"
            % (
                check["pixel"],
                check["hit_point_error"],
                check["path_length_error"],
                check["screen_error"],
                check["within_tolerance"],
            )
        )
    print("occlusion mismatches: %d" % report["occlusion_mismatch_count"])
    print("passed: %s" % report["passed"])
    return 0 if report["passed"] else 1


def main(argv=None):
    parser = argparse.ArgumentParser(prog="gallery-ssr")
    sub = parser.add_subparsers(dest="command", required=True)

    p_render = sub.add_parser("render", help="full render of one scene")
    p_render.add_argument("--scene", required=True)
    p_render.add_argument("--out", required=True)
    p_render.add_argument("--truth", default=None)
    p_render.set_defaults(func=cmd_render)

    p_update = sub.add_parser("update", help="incremental update between scenes")
    p_update.add_argument("--old-scene", required=True)
    p_update.add_argument("--new-scene", required=True)
    p_update.add_argument("--old-result", required=True)
    p_update.add_argument("--out", required=True)
    p_update.add_argument("--truth", default=None)
    p_update.set_defaults(func=cmd_update)

    p_verify = sub.add_parser("verify", help="check a result against truth")
    p_verify.add_argument("--scene", required=True)
    p_verify.add_argument("--truth", required=True)
    p_verify.add_argument("--result", required=True)
    p_verify.add_argument("--out", default=None)
    p_verify.set_defaults(func=cmd_verify)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
