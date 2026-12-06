"""命令行入口：样本生成 / 补全核验 / 拼接导出 / 验收自检（全程离线）。"""

from __future__ import annotations

import argparse
import filecmp
import json
import os
import sys

import numpy as np

from .continuity import circular_diff
from .errors import CorelogError, MaskError, RecordError
from .generator import generate_sample, load_sample
from .pipeline import run_pipeline
from .record import compare_entries, load_entry


def _cmd_generate(args):
    out = generate_sample(args.seed, args.out)
    print(f"样本已生成: {out} (seed={args.seed})")


def _cmd_run(args):
    result = run_pipeline(args.sample, args.out, args.borehole)
    print(f"补全完成: {result['run_dir']}")
    print(f"剖面图: {result['profile']}")
    print(f"编录条目: {result['entry']}")
    for rec in result["scores"]:
        flag = " [低于阈值]" if rec["below_threshold"] else ""
        print(
            f"  {rec['interval_id']}: score={rec['score']:.4f} "
            f"dev={rec['deviation_deg']:.2f}° verdict={rec['verdict']}{flag}"
        )
    if result["reviews"]:
        print("需人工复核区间:")
        for r in result["reviews"]:
            print(f"  seg{r['segment']} 区间{r['interval']} ({r['reason']})")


def _cmd_validate_entry(args):
    entry = load_entry(args.entry)
    print(f"编录条目校验通过: {entry['entry_id']}")


def _cmd_compare(args):
    result = compare_entries(load_entry(args.a), load_entry(args.b))
    print(json.dumps(result, ensure_ascii=False, indent=2))


def _check(name, ok, detail=""):
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" - {detail}" if detail else ""))
    return ok


def _cmd_verify(args):
    """验收自检：真值核对评分方向、正反构造判定、重放逐像素一致、边界对齐。"""
    work = args.workdir
    os.makedirs(work, exist_ok=True)
    sample_dir = os.path.join(work, "sample")
    run_a = os.path.join(work, "run_a")
    run_b = os.path.join(work, "run_b")
    generate_sample(args.seed, sample_dir)
    res_a = run_pipeline(sample_dir, run_a)
    res_b = run_pipeline(sample_dir, run_b)
    sample = load_sample(sample_dir)
    results = []

    print("1) 同种子重放逐像素一致")
    ok = True
    for seg in sample.segments:
        i = seg.index
        png_same = filecmp.cmp(
            os.path.join(run_a, "completed", f"seg{i}.png"),
            os.path.join(run_b, "completed", f"seg{i}.png"),
            shallow=False,
        )
        ok &= png_same
        band = 0
        while True:
            pa = os.path.join(run_a, "latents", f"seg{i}_band{band}_traj.npy")
            pb = os.path.join(run_b, "latents", f"seg{i}_band{band}_traj.npy")
            if not os.path.exists(pa):
                break
            ok &= bool(np.array_equal(np.load(pa), np.load(pb)))
            band += 1
    results.append(_check("补全图像与潜变量序列完全一致", ok))

    print("2) 掩码外像素逐字节保持不变")
    ok = True
    for seg in sample.segments:
        i = seg.index
        completed = np.asarray(
            __import__("PIL.Image", fromlist=["Image"]).open(
                os.path.join(run_a, "completed", f"seg{i}.png")
            ).convert("RGB")
        )
        outside = seg.mask == 0
        ok &= bool(np.array_equal(completed[outside], seg.image[outside]))
    results.append(_check("掩码外像素不变", ok))

    print("3) 以内嵌真值核对连续性评分方向")
    ok = True
    details = []

    def _axial_mean(angles_deg):
        rad = np.deg2rad(2.0 * np.asarray(angles_deg, dtype=np.float64))
        return float(np.degrees(0.5 * np.arctan2(np.sin(rad).mean(), np.cos(rad).mean())) % 180.0)

    for rec in res_a["scores"]:
        seg = sample.segments[rec["segment"]]
        y0, y1 = rec["y0"], rec["y1"]
        truth = seg.orient_truth
        truth_band = _axial_mean(truth[y0:y1, :][seg.mask[y0:y1, :] > 0])
        est_band = _axial_mean([rec["dom_band_top"], rec["dom_band_bottom"]])
        diff = circular_diff(truth_band, est_band)
        expected = seg.meta["expected_verdict"]
        if expected == "drift":
            # 漂移样本：评分应检出与真值的显著方向偏差
            passed = diff > 10.0 and rec["deviation_deg"] > 10.0
            details.append(
                f"{rec['interval_id']} 漂移样本 真值{truth_band:.1f}° 估计{est_band:.1f}° "
                f"偏差{diff:.1f}°(应>10°)"
            )
        else:
            passed = diff < 12.0
            details.append(
                f"{rec['interval_id']} 真值{truth_band:.1f}° 估计{est_band:.1f}° 差{diff:.1f}°"
            )
        ok &= passed
    results.append(_check("生成段主方向与真值核对(漂移段应检出偏差)", ok, "; ".join(details)))

    print("4) 正反构造样本突变来源判定")
    ok = True
    details = []
    for srec in res_a["structures"]:
        expected = srec["expected"]
        got = srec["verdict"]
        match = (expected == got) or (expected == "consistent" and got == "consistent")
        ok &= match
        details.append(f"seg{srec['segment']} 期望{expected} 判定{got} ({srec['advice']})")
    results.append(_check("构造/漂移判定与真值标签一致", ok, "; ".join(details)))

    print("5) 拼接边界逐段对齐")
    with open(os.path.join(run_a, "stitch_record.json"), encoding="utf-8") as fh:
        stitch = json.load(fh)
    ok = all(r["aligned"] for r in stitch) and len(stitch) == len(sample.segments) - 1
    results.append(_check("边界对齐记录", ok, f"{len(stitch)} 条边界全部对齐"))

    print("6) 错误码路径")
    try:
        bad_dir = os.path.join(work, "bad_sample")
        generate_sample(args.seed + 1, bad_dir)
        import PIL.Image as PILImage

        mask_path = os.path.join(bad_dir, "mask1.png")
        mask = np.asarray(PILImage.open(mask_path)).copy()
        mask[5, 7] = 9
        PILImage.fromarray(mask).save(mask_path)
        load_sample(bad_dir)
        results.append(_check("E_MASK 触发", False, "未抛出异常"))
    except MaskError as exc:
        results.append(
            _check("E_MASK 触发", exc.segment == 1 and exc.coord == (5, 7), str(exc))
        )
    try:
        entry = load_entry(res_a["entry"])
        entry["scores"] = entry["scores"][:-1]
        from .record import validate_entry

        validate_entry(entry)
        results.append(_check("E_RECORD 触发", False, "未抛出异常"))
    except RecordError as exc:
        results.append(_check("E_RECORD 触发", exc.field == "scores", str(exc)))

    passed = all(results)
    print(f"\n验收结果: {'全部通过' if passed else '存在失败项'}")
    return 0 if passed else 1


def main(argv=None):
    parser = argparse.ArgumentParser(prog="corelog", description="离线确定性岩芯补全与编录")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("generate", help="生成确定性岩芯样本")
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--out", required=True)
    p.set_defaults(func=_cmd_generate)

    p = sub.add_parser("run", help="补全 + 核验 + 拼接 + 导出编录条目")
    p.add_argument("--sample", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--borehole", default="BH-001")
    p.set_defaults(func=_cmd_run)

    p = sub.add_parser("verify", help="验收自检")
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--workdir", default="verify_out")
    p.set_defaults(func=_cmd_verify)

    p = sub.add_parser("validate-entry", help="校验编录条目文件")
    p.add_argument("--entry", required=True)
    p.set_defaults(func=_cmd_validate_entry)

    p = sub.add_parser("compare", help="跨钻孔比较两个编录条目")
    p.add_argument("--a", required=True)
    p.add_argument("--b", required=True)
    p.set_defaults(func=_cmd_compare)

    args = parser.parse_args(argv)
    try:
        rc = args.func(args)
    except CorelogError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    return rc or 0


if __name__ == "__main__":
    sys.exit(main())
