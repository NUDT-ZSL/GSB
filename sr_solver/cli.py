"""命令行入口（业务需求 8）。

用法示例：
  # 全量重建 + 指标报告
  python -m sr_solver --mode full --seed 7 --out out/run1

  # 验收：全量 + 替换一帧后的增量重建 + 逐像素一致性比对
  python -m sr_solver --mode verify --seed 7 --out out/run1 --replace-frame 6

  # 在已有全量结果上执行增量更新（替换帧 / 调整搜索范围）
  python -m sr_solver --mode incremental --seed 7 --out out/run1 \
      --replace-frame 6
  python -m sr_solver --mode incremental --seed 7 --out out/run1 \
      --new-search-range 3.0

非法参数或缺失输入以非零退出码与明确错误信息返回：
  2 = 参数非法；3 = 全量状态缺失；4 = 验收未通过。
"""

from __future__ import annotations

import argparse
import json
import os
import sys

import numpy as np

from . import incremental, pipeline, report


def build_parser():
    p = argparse.ArgumentParser(
        prog="sr_solver",
        description="多帧亚像素配准与超分重建求解器")
    p.add_argument("--mode", choices=["full", "incremental", "verify"],
                   default="verify", help="运行模式（默认 verify）")
    p.add_argument("--seed", type=int, default=7, help="样本种子")
    p.add_argument("--out", required=True, help="输出目录")
    p.add_argument("--num-frames", type=int, default=8, help="帧数")
    p.add_argument("--ref-frame", type=int, default=None,
                   help="参考帧编号（默认中间帧）")
    p.add_argument("--hr-size", type=int, default=160, help="高分辨率网格尺寸")
    p.add_argument("--scale", type=int, default=2, help="超分放大倍数")
    p.add_argument("--photons", type=float, default=400.0,
                   help="散粒噪声光子数（越大噪声越小）")
    p.add_argument("--search-range", type=float, default=4.0,
                   help="平移搜索范围 ±LR 像素")
    p.add_argument("--rot-range", type=float, default=3.0,
                   help="旋转搜索范围 ±度")
    p.add_argument("--rot-step", type=float, default=0.25,
                   help="旋转搜索步长（度）")
    p.add_argument("--ibp-iters", type=int, default=pipeline.IBP_ITERS,
                   help="迭代反投影次数")
    p.add_argument("--ibp-lam", type=float, default=pipeline.IBP_LAM,
                   help="迭代反投影步长")
    p.add_argument("--replace-frame", type=int, default=None,
                   help="要替换的帧编号（触发增量重建）")
    p.add_argument("--replace-seed", type=int, default=None,
                   help="替换帧的随机种子（默认由样本种子派生）")
    p.add_argument("--new-search-range", type=float, default=None,
                   help="调整后的配准搜索范围（触发增量重建）")
    return p


def validate(args) -> list[str]:
    errs = []
    if args.num_frames < 3:
        errs.append("--num-frames 必须 >= 3")
    ref = args.ref_frame if args.ref_frame is not None else args.num_frames // 2
    if not (0 <= ref < args.num_frames):
        errs.append(f"--ref-frame 必须在 [0, {args.num_frames - 1}] 内")
    if args.hr_size % args.scale != 0 or args.hr_size < 32:
        errs.append("--hr-size 必须能被 --scale 整除且 >= 32")
    if args.scale < 1:
        errs.append("--scale 必须 >= 1")
    if args.search_range <= 0:
        errs.append("--search-range 必须为正数")
    if args.rot_range <= 0:
        errs.append("--rot-range 必须为正数")
    if not (0 < args.rot_step <= args.rot_range):
        errs.append("--rot-step 必须在 (0, --rot-range] 内")
    if args.photons <= 0:
        errs.append("--photons 必须为正数")
    if args.ibp_iters < 1:
        errs.append("--ibp-iters 必须 >= 1")
    if not (0 < args.ibp_lam <= 1.0):
        errs.append("--ibp-lam 必须在 (0, 1] 内")
    if args.replace_frame is not None and \
            not (0 <= args.replace_frame < args.num_frames):
        errs.append(f"--replace-frame 必须在 [0, {args.num_frames - 1}] 内")
    if args.new_search_range is not None and args.new_search_range <= 0:
        errs.append("--new-search-range 必须为正数")
    if args.mode in ("incremental", "verify") and \
            args.replace_frame is None and args.new_search_range is None:
        errs.append(f"{args.mode} 模式需要 --replace-frame 或 "
                    f"--new-search-range 指定变更")
    return errs


def build_config(args) -> dict:
    ref = args.ref_frame if args.ref_frame is not None else args.num_frames // 2
    return {
        "seed": args.seed, "num_frames": args.num_frames, "ref_frame": ref,
        "hr_size": args.hr_size, "scale": args.scale,
        "photons": args.photons, "search_range": args.search_range,
        "rot_range": args.rot_range, "rot_step": args.rot_step,
        "ibp_iters": args.ibp_iters, "ibp_lam": args.ibp_lam,
    }


def build_change(args) -> dict:
    change = {}
    if args.replace_frame is not None:
        change["replace_frame"] = args.replace_frame
    if args.replace_seed is not None:
        change["replace_seed"] = args.replace_seed
    if args.new_search_range is not None:
        change["new_search_range"] = args.new_search_range
    return change


def _write_reports(out_dir, text, inc=None):
    with open(os.path.join(out_dir, "report.txt"), "w") as f:
        f.write(text)
    if inc is not None:
        inc_json = {k: v for k, v in inc.items()
                    if k not in ("X_inc", "X_full", "closure_mask")}
        with open(os.path.join(out_dir, "incremental_report.json"), "w") as f:
            json.dump(inc_json, f, indent=2, ensure_ascii=False)


def _run_incremental_and_compare(cfg, change, out_dir):
    state_path = os.path.join(out_dir, "state_full.npz")
    if not os.path.exists(state_path):
        print(f"错误：未找到全量重建状态 {state_path}，"
              f"请先以 --mode full 或 verify 运行", file=sys.stderr)
        sys.exit(3)
    state = pipeline.load_state(state_path)
    inc = incremental.run_incremental(state, cfg, change)
    pipeline.save_png(os.path.join(out_dir, "recon_incremental.png"),
                      inc["X_inc"])
    pipeline.save_png(os.path.join(out_dir, "closure_mask.png"),
                      inc["closure_mask"].astype(float))
    return inc


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    errs = validate(args)
    if errs:
        for e in errs:
            print(f"参数错误：{e}", file=sys.stderr)
        return 2
    cfg = build_config(args)
    change = build_change(args)

    try:
        if args.mode == "full":
            result = pipeline.run_full(cfg, save_dir=args.out)
            checks = pipeline.acceptance_checks(result)
            text = report.build_report(cfg, result["reg_rows"],
                                       result["rec"], result["quality"],
                                       checks)
            _write_reports(args.out, text)
            print(text)
            return 0 if all(c["pass"] for c in checks) else 4

        if args.mode == "verify":
            result = pipeline.run_full(cfg, save_dir=args.out)
            inc = _run_incremental_and_compare(cfg, change, args.out)
            checks = pipeline.acceptance_checks(result)
            checks.append({
                "name": "增量重建与全量逐像素一致",
                "value": inc["max_abs_diff"], "limit": 0.0,
                "pass": inc["identical"]})
            text = report.build_report(cfg, result["reg_rows"],
                                       result["rec"], result["quality"],
                                       checks, inc=inc)
            _write_reports(args.out, text, inc)
            print(text)
            return 0 if all(c["pass"] for c in checks) else 4

        # incremental 模式：复用已有全量状态
        result_cfg = cfg
        inc = _run_incremental_and_compare(result_cfg, change, args.out)
        text = "\n".join(report.incremental_section(inc)) + "\n"
        with open(os.path.join(args.out, "report_incremental.txt"), "w") as f:
            f.write(text)
        _write_reports(args.out, text, inc)
        print(text)
        return 0 if inc["identical"] else 4
    except SystemExit:
        raise
    except Exception as exc:  # 明确错误信息 + 非零退出码
        print(f"运行错误：{type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
