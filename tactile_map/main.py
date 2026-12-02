"""触觉地图亚像素边缘定位处理台 —— 命令行入口。

子命令：generate / run / incremental。
错误码：E_DECODE（图像损坏，exit 2）、E_PARA（参数越界，exit 3）。
"""

from __future__ import annotations

import argparse
import json
import os
import sys

import numpy as np

from tmap import deviation, generator, incremental, pipeline, preview
from tmap.config import ParamError, load_config, validate_config
from tmap.pipeline import DecodeError


def _die_decode(exc: DecodeError):
    print(str(exc), file=sys.stderr)
    sys.exit(2)


def _die_param(exc: ParamError):
    print(str(exc), file=sys.stderr)
    sys.exit(3)


def _parse_resolution(text):
    w, h = text.lower().split("x")
    return [int(w), int(h)]


def _write_json(path, obj):
    def default(o):
        if isinstance(o, (np.integer,)):
            return int(o)
        if isinstance(o, (np.floating,)):
            return float(o)
        if isinstance(o, np.ndarray):
            return o.tolist()
        return str(o)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=1, default=default)


def cmd_generate(args):
    try:
        cfg = load_config(args.config)
        if args.resolution:
            cfg["resolution"] = _parse_resolution(args.resolution)
        degrade = {}
        if args.blur:
            degrade["blur_sigma"] = args.blur
        if args.salt_pepper:
            x, y, w, h, p = [float(v) for v in args.salt_pepper.split(",")]
            degrade["salt_pepper"] = {"region": [int(x), int(y), int(w), int(h)], "p": p}
        if degrade:
            cfg["degrade"] = degrade
        resolutions = [_parse_resolution(r) for r in args.resolutions] \
            if args.resolutions else None
        outputs = generator.generate_dataset(cfg, args.outdir, resolutions)
    except ParamError as exc:
        _die_param(exc)
    # 同步写出与样本匹配的参数配置（含符号数量），供 run 校验
    for out in outputs:
        gt = pipeline.load_ground_truth(out["gt"])
        run_cfg = dict(cfg)
        run_cfg["resolution"] = [gt["width"], gt["height"]]
        run_cfg["symbol_count"] = len(gt["symbols"])
        cfg_path = os.path.join(
            args.outdir, f"config_{gt['width']}x{gt['height']}.json"
        )
        with open(cfg_path, "w", encoding="utf-8") as fh:
            json.dump(run_cfg, fh, ensure_ascii=False, indent=1)
        print(f"[generate] image={out['image']} gt={out['gt']} "
              f"symbols={out['symbols']} config={cfg_path}")


def cmd_run(args):
    try:
        cfg = load_config(args.config)
    except ParamError as exc:
        _die_param(exc)
    try:
        img = pipeline.load_image(args.image)
        gt = pipeline.load_ground_truth(args.gt)
    except DecodeError as exc:
        _die_decode(exc)
    try:
        symbol_ids = pipeline.validate_inputs(img, gt, cfg)
    except ParamError as exc:
        _die_param(exc)

    print(f"[validate] image={args.image} size={img.shape[1]}x{img.shape[0]} "
          f"dtype={img.dtype} range=[{img.min()},{img.max()}]")
    print(f"[validate] symbols({len(symbol_ids)}): {symbol_ids}")

    os.makedirs(args.outdir, exist_ok=True)
    result = pipeline.run_pipeline(img, cfg)
    er, sp, prims = result["edges"], result["subpix"], result["primitives"]
    print(f"[edges] candidates={int(er.edge_mask.sum())} "
          f"strong={int(er.strong_mask.sum())} weak_kept={int(er.kept_weak_mask.sum())} "
          f"weak_links={len(er.weak_links)}")
    print(f"[subpixel] points={len(sp.sub_xy)} "
          f"offset_range=[{sp.offset.min():.3f},{sp.offset.max():.3f}]")
    from tmap.subpixel import verify_opposite_sides
    checked, passed = verify_opposite_sides(sp)
    if checked:
        print(f"[subpixel] opposite-side offset pairs: {passed}/{checked} "
              f"({passed / checked:.1%}) direction-opposite")
    low_conf = [p for p in prims if p.low_confidence]
    print(f"[primitives] total={len(prims)} "
          f"line={sum(1 for p in prims if p.kind == 'line')} "
          f"arc={sum(1 for p in prims if p.kind == 'arc')} "
          f"low_confidence={len(low_conf)}")

    gtobj = deviation.GroundTruth(gt["symbols"])
    report, regions, signed, sym_ids = deviation.analyze_deviation(
        sp, result["chains"], gtobj, cfg
    )
    print(f"[deviation] median={report['median']:.3f} "
          f"q{report['upper_quantile']:.2f}={report['upper_quantile_value']:.3f} "
          f"max={report['max']:.3f} exceed={report['exceed_count']}"
          f" ({report['exceed_ratio']:.1%}) regions={len(regions)}")

    prim_dicts = [p.to_dict() for p in prims]
    diag_path = os.path.join(args.outdir, "diagnostic.png")
    preview.render_diagnostic(img, gt, sp, prim_dicts, regions, diag_path)
    braille_path = os.path.join(args.outdir, "braille.png")
    _, cov = preview.render_braille(img.shape, prim_dicts, gt, cfg, braille_path)
    print(f"[braille] dots={cov['dot_count']} coverage={cov['coverage']:.1%} "
          f"confident_prims={cov['confident_primitives']}/{cov['total_primitives']}")

    _write_json(os.path.join(args.outdir, "deviation_report.json"),
                {"report": report, "exceed_regions": regions})
    _write_json(os.path.join(args.outdir, "primitives.json"), prim_dicts)
    _write_json(os.path.join(args.outdir, "edges_report.json"), {
        "candidates": int(er.edge_mask.sum()),
        "strong": int(er.strong_mask.sum()),
        "weak_kept": int(er.kept_weak_mask.sum()),
        "weak_links": {f"{y},{x}": v for (y, x), v in er.weak_links.items()},
    })
    _write_json(os.path.join(args.outdir, "braille_stats.json"), cov)
    cache_dir = args.cache_dir or os.path.join(args.outdir, "cache")
    key = pipeline.save_cache(cache_dir, img, cfg, result)
    print(f"[cache] saved key={key} dir={cache_dir}")
    print(f"[output] diagnostic={diag_path} braille={braille_path}")


def cmd_incremental(args):
    try:
        old_cfg = load_config(args.config)
        new_cfg = dict(old_cfg)
        for kv in args.set or []:
            k, v = kv.split("=", 1)
            if k not in new_cfg:
                raise ParamError(k, f"unknown field {k}")
            new_cfg[k] = float(v) if "." in v else int(v)
        validate_config(new_cfg)
    except ParamError as exc:
        _die_param(exc)
    try:
        base_img = pipeline.load_image(args.image)
    except DecodeError as exc:
        _die_decode(exc)
    cache = pipeline.load_cache(args.cache_dir, base_img)
    if cache is None:
        print(f"E_CACHE no cached result for {args.image} in {args.cache_dir}; "
              f"run `main.py run` first", file=sys.stderr)
        sys.exit(4)

    patch = None
    new_img = base_img
    if args.patch:
        x, y, w, h, val = [float(v) for v in args.patch.split(",")]
        patch = (int(x), int(y), int(w), int(h), val)
        new_img = base_img.copy()
        new_img[patch[1]:patch[1] + patch[3], patch[0]:patch[0] + patch[2]] = val

    merged, prims, chains, stats = incremental.incremental_recompute(
        base_img, new_img, old_cfg, new_cfg, cache, patch
    )
    full = pipeline.run_pipeline(new_img, new_cfg)
    cmp_report = incremental.compare_with_full(merged, full)

    print(f"[incremental] affected={stats['affected_pixels']}/{stats['total_pixels']} px "
          f"recomputed_pts={stats['recomputed_points']} reused_pts={stats['reused_points']} "
          f"reused_prims={stats.get('reused_primitives')} "
          f"recomputed_prims={stats.get('recomputed_primitives')}")
    if cmp_report["consistent"]:
        print(f"[consistency] CONSISTENT compared_points={cmp_report['compared_points']}")
    else:
        print(f"[consistency] MISMATCH first={cmp_report['first_mismatch']}")

    os.makedirs(args.outdir, exist_ok=True)
    _write_json(os.path.join(args.outdir, "incremental_report.json"),
                {"stats": stats, "consistency": cmp_report,
                 "param_changes": {k: [old_cfg[k], new_cfg[k]] for k in new_cfg
                                    if k in old_cfg and old_cfg[k] != new_cfg[k]},
                 "patch": patch})
    if patch is not None:
        from PIL import Image
        Image.fromarray(new_img).save(os.path.join(args.outdir, "patched.png"))


def main():
    ap = argparse.ArgumentParser(description="触觉地图亚像素边缘定位处理台")
    sub = ap.add_subparsers(dest="cmd", required=True)

    g = sub.add_parser("generate", help="生成确定性样本")
    g.add_argument("--config", required=True)
    g.add_argument("--outdir", required=True)
    g.add_argument("--resolution", help="单个分辨率 WxH（覆盖配置）")
    g.add_argument("--resolutions", nargs="+", help="多个分辨率 WxH 列表")
    g.add_argument("--blur", type=float, help="注入高斯模糊 sigma")
    g.add_argument("--salt-pepper", help="注入椒盐噪声 x,y,w,h,p")
    g.set_defaults(func=cmd_generate)

    r = sub.add_parser("run", help="全量流水线")
    r.add_argument("--config", required=True)
    r.add_argument("--image", required=True)
    r.add_argument("--gt", required=True)
    r.add_argument("--outdir", required=True)
    r.add_argument("--cache-dir")
    r.set_defaults(func=cmd_run)

    i = sub.add_parser("incremental", help="增量重算与一致性比对")
    i.add_argument("--config", required=True)
    i.add_argument("--image", required=True)
    i.add_argument("--gt", required=True)
    i.add_argument("--cache-dir", required=True)
    i.add_argument("--outdir", required=True)
    i.add_argument("--set", nargs="*", help="参数覆盖 key=value")
    i.add_argument("--patch", help="局部补丁 x,y,w,h,value")
    i.set_defaults(func=cmd_incremental)

    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
