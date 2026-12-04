#!/usr/bin/env python3
"""解剖教学模型可见性与轮廓诊断工具入口."""
from __future__ import annotations

import argparse
import json
import os
import sys

from organviz.incremental import (affected_by_hierarchy, affected_by_plane,
                                  compare_with_full, local_update)
from organviz.model import load_sample
from organviz.pipeline import run_pipeline, run_step, write_report
from organviz.render import render_scene
from organviz.sample import SEED, build_sample
from organviz.steps import render_candidates


def cmd_generate(args):
    build_sample(args.data, SEED)
    print(f"样本已生成: {args.data}/ (seed={SEED})")


def cmd_run(args):
    sample = load_sample(args.data)
    result = run_pipeline(sample)
    write_report(result, args.out)
    for e in result.hier_errors:
        print(f"[{e.code}] 器官 {e.organ}: {e.reason}")
    for x in result.inconsistencies:
        print(f"不一致[{x.kind}] {x.organ_a}-{x.organ_b}: {x.evidence}")
    for sr in result.steps:
        d = sr.diff
        flag = "一致" if d.consistent else "不一致"
        print(f"步骤 {sr.index} [{sr.name}] 应可见={sorted(d.expected)} "
              f"实际={sorted(d.actual)} -> {flag}")
        for oid, reason in d.missing:
            print(f"  缺失 器官 {oid}: {reason}")
        for oid, reason in d.extra:
            print(f"  多余 器官 {oid}: {reason}")
    print(f"报告已写出: {args.out}/report.json")


def cmd_adjust(args):
    sample = load_sample(args.data)
    i = args.step
    old = run_step(sample, i)
    step = sample.steps[i]
    old_offset = float(step.get("plane_offset", sample.plane_offset))

    affected = set()
    if args.plane_offset is not None:
        step["plane_offset"] = args.plane_offset
        affected |= affected_by_plane(sample, old_offset, args.plane_offset)
        new_offset = args.plane_offset
    else:
        new_offset = old_offset
    if args.set_parent:
        oid, pid = args.set_parent
        affected |= affected_by_hierarchy(sample, oid)
        sample.organs[oid].parent = pid
    if not affected:
        print("调整未影响任何器官")
        return

    candidates = render_candidates(sample, i)
    camera = old.camera
    local = local_update(sample, candidates, affected, old.renders, old.comp,
                         old.contours, camera, new_offset)
    # 从零全量重算
    full_renders, full_comp = render_scene(sample, candidates, camera, new_offset)
    cmp = compare_with_full(local, full_comp, old.comp, camera.resolution)

    print(f"受影响器官集合: {sorted(affected)}")
    print(f"受影响像素块: {local.blocks}")
    print(f"局部重算 vs 全量重算: {'逐像素一致' if cmp.identical else '不一致'}")
    if not cmp.identical:
        print(f"  不一致像素数: {cmp.n_mismatch}, 首个: {cmp.first_mismatch} "
              f"所属器官: {cmp.first_mismatch_organ}")
    print(f"  遗漏像素数: {len(cmp.missed)}")
    if cmp.missed:
        print(f"  遗漏清单(前10): {cmp.missed[:10]}")

    os.makedirs(args.out, exist_ok=True)
    with open(os.path.join(args.out, "adjust.json"), "w", encoding="utf-8") as fh:
        json.dump({
            "step": i,
            "affected": sorted(affected),
            "blocks": local.blocks,
            "identical": cmp.identical,
            "n_mismatch": cmp.n_mismatch,
            "first_mismatch": cmp.first_mismatch,
            "first_mismatch_organ": cmp.first_mismatch_organ,
            "missed": cmp.missed,
        }, fh, ensure_ascii=False, indent=1)
    print(f"调整报告已写出: {args.out}/adjust.json")


def cmd_view(args):
    from organviz.view import run_view
    sample = load_sample(args.data)
    result = run_pipeline(sample)
    run_view(result, args.step)


def cmd_check(args):
    from tests.acceptance import run_all
    ok = run_all(args.data)
    sys.exit(0 if ok else 1)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--data", default="data")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("generate", help="生成固定种子样本")
    p.set_defaults(fn=cmd_generate)

    p = sub.add_parser("run", help="全量运行诊断流水线")
    p.add_argument("--out", default="report")
    p.set_defaults(fn=cmd_run)

    p = sub.add_parser("adjust", help="调整层级/切面并局部重算")
    p.add_argument("--step", type=int, default=1)
    p.add_argument("--plane-offset", type=float, default=None)
    p.add_argument("--set-parent", type=int, nargs=2, default=None,
                   metavar=("ORGAN", "PARENT"))
    p.add_argument("--out", default="report_adjust")
    p.set_defaults(fn=cmd_adjust)

    p = sub.add_parser("view", help="打开诊断视图 (tkinter)")
    p.add_argument("--step", type=int, default=1)
    p.set_defaults(fn=cmd_view)

    p = sub.add_parser("check", help="运行验收检查")
    p.set_defaults(fn=cmd_check)

    args = ap.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
