#!/usr/bin/env python3
"""园林景观场景内核入口脚本（仅标准库）。

子命令:
  generate   按固定种子生成确定性场景样本（写入 samples/）
  run        装载场景 -> 布局 -> 逐月推演 -> 输出结论与快照
  diagnose   输出指定月的阻断路径 / 阴影区域字符栅格诊断视图
  resume     加载快照续算剩余月份，并与连续推演逐字段比对（E_DIFF）
"""

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from kernel import diagnostics, engine, generator, snapshot
from kernel.errors import KernelError
from kernel.loader import load_scene

ROOT = os.path.dirname(os.path.abspath(__file__))
SAMPLES_DIR = os.path.join(ROOT, "samples")
OUTPUTS_DIR = os.path.join(ROOT, "outputs")


def cmd_generate(args):
    if args.scene_id:
        scene = generator.generate(args.seed, args.width, args.height,
                                   scene_id=args.scene_id,
                                   autumn_block=args.autumn_block)
        path = generator.write_scene(scene, SAMPLES_DIR)
        print("已生成场景: %s" % path)
        return 0
    outputs = generator.build_samples(SAMPLES_DIR)
    for name in sorted(outputs):
        print("已生成样本 %s: %s" % (name, outputs[name]))
    return 0


def cmd_run(args):
    scene = load_scene(args.scene)
    result = engine.run(scene, version=args.version)
    os.makedirs(OUTPUTS_DIR, exist_ok=True)
    out_path = os.path.join(
        OUTPUTS_DIR, "result_%s_%s.json" % (scene.scene_id, args.version))
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=2, sort_keys=True)
        fh.write("\n")
    snap_path = snapshot.save_snapshot(OUTPUTS_DIR, result)

    print("场景 %s 共 %d 区块 / %d 景点 / %d 个月相" % (
        scene.scene_id, len(scene.blocks), len(scene.spots), len(scene.months)))
    print("分区布局: %d 个分区" % len(result["layout"]["zones"]))
    for month in result["months"]:
        spots = month["reachability"]["spots"]
        lost = [s["spot"] for s in spots if not s["reachable"]]
        print("  月 %2d: 新增遮蔽带 %d 条, 失联景点 %s" % (
            month["month"], len(month["occluded_blocks"]),
            ",".join(lost) if lost else "无"))
    if result["long_shade"]:
        for shade in result["long_shade"]:
            print("  长期阴影: %s 月份=%s" % (
                shade["spot"], ",".join(str(m) for m in shade["months"])))
    print("结论已写入: %s" % out_path)
    print("快照已写入: %s" % snap_path)
    return 0


def cmd_diagnose(args):
    scene = load_scene(args.scene)
    result = engine.run(scene, version=args.version)
    index = args.month_index
    if not 0 <= index < len(result["months"]):
        raise KernelError("E_INPUT", "月索引越界: %d" % index,
                          {"field": "month_index"})
    print(diagnostics.render(scene, result, index))
    return 0


def cmd_resume(args):
    scene = load_scene(args.scene)
    payload = snapshot.load_snapshot(
        args.snapshot, expect_version=args.version,
        expect_scene_id=scene.scene_id)
    result = engine.verify_resume(scene, payload, args.version)
    print("快照续算与连续推演逐字段一致，共 %d 个月相" % len(result["months"]))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="园林景观场景内核")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("generate", help="生成确定性场景样本")
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--width", type=int, default=12)
    p.add_argument("--height", type=int, default=5)
    p.add_argument("--scene-id", default=None)
    p.add_argument("--autumn-block", action="store_true")
    p.set_defaults(func=cmd_generate)

    p = sub.add_parser("run", help="完整推演并输出结论与快照")
    p.add_argument("--scene", required=True)
    p.add_argument("--version", default="v1")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("diagnose", help="输出指定月的诊断视图")
    p.add_argument("--scene", required=True)
    p.add_argument("--month-index", type=int, required=True, help="从 0 起的月索引")
    p.add_argument("--version", default="v1")
    p.set_defaults(func=cmd_diagnose)

    p = sub.add_parser("resume", help="快照续算并比对连续推演")
    p.add_argument("--scene", required=True)
    p.add_argument("--snapshot", required=True)
    p.add_argument("--version", default="v1")
    p.set_defaults(func=cmd_resume)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except KernelError as err:
        err.emit(sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
