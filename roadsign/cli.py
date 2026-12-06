"""程序入口：样本生成 / 分析 / 单标志调整局部重算 / 诊断视图 / 验收核对。"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np

from . import generator, terrain, visibility, night, recommend, local_update, view


def _json_dump(obj, path):
    def default(o):
        if isinstance(o, (np.floating, np.integer)):
            return o.item()
        if isinstance(o, np.ndarray):
            return o.tolist()
        return str(o)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2, default=default)


def cmd_generate(args):
    m = generator.generate(seed=args.seed, out_dir=args.out)
    print("已生成样本：%d 个标志，%d 个视线采样点 -> %s" % (
        len(m["signs"]), len(m["sight_points"]), args.out))


def _analyze(data_dir, out_dir):
    data = generator.load(data_dir)
    manifest, layers = data["manifest"], data["layers"]
    cell = manifest["grid"]["cell"]
    light = manifest["light"]
    night_p = manifest["night"]

    hs = terrain.hillshade(layers["total"], cell,
                           light["azimuth_deg"], light["altitude_deg"])
    vis = visibility.assess_signs(layers, cell, manifest["signs"],
                                  manifest["sight_points"])
    night_res = night.assess_night(manifest["signs"], night_p["headlamp_intensity"],
                                   night_p["recognition_threshold"],
                                   night_p["required_distance"])
    recs = recommend.recommend(vis, night_res, manifest["signs"], night_p)

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    np.save(out / "hillshade.npy", hs["hillshade"])
    np.save(out / "shadow_mask.npy", hs["shadow_mask"])
    img = view.render(manifest, hs["hillshade"], hs["shadow_mask"], vis, night_res)
    view.write_png(out / "diagnostic_view.png", img)
    _json_dump({"visibility": vis, "night": night_res, "recommendations": recs},
               out / "results.json")
    return manifest, layers, hs, vis, night_res, recs


def cmd_analyze(args):
    manifest, _, hs, vis, night_res, recs = _analyze(args.data, args.out)
    n_blocked = sum(1 for v in vis if not v["visible"])
    n_dim = sum(1 for r in night_res if r["below_threshold"])
    print("晕渲完成：自阴影像素 %d/%d" % (int(hs["shadow_mask"].sum()),
                                          hs["shadow_mask"].size))
    print("通视：%d/%d 个标志受阻；夜间：%d/%d 个标志低于阈值" % (
        n_blocked, len(vis), n_dim, len(night_res)))
    print("结果与诊断视图已写入 %s" % args.out)


def cmd_adjust(args):
    data = generator.load(args.data)
    report = local_update.adjust_and_verify(
        data["manifest"], data["layers"], args.sign,
        new_height=args.height, new_ra=args.ra)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    _json_dump({k: v for k, v in report.items() if k not in ("local", "full")},
               out / "adjust_report.json")
    print("受影响标志: %s" % report["affected_sign_ids"])
    print("受影响地形块: %s" % report["affected_block_ids"])
    print("局部 vs 全量一致性: 像素=%s 标志=%s 总体=%s" % (
        report["pixel_consistent"], report["sign_consistent"], report["consistent"]))
    if report["first_divergence"]:
        print("首个分歧: %s" % report["first_divergence"])
    if not report["consistent"]:
        sys.exit(1)


def cmd_view(args):
    data = generator.load(args.data)
    manifest, layers = data["manifest"], data["layers"]
    cell = manifest["grid"]["cell"]
    light = manifest["light"]
    night_p = manifest["night"]
    hs = terrain.hillshade(layers["total"], cell,
                           light["azimuth_deg"], light["altitude_deg"])
    vis = visibility.assess_signs(layers, cell, manifest["signs"],
                                  manifest["sight_points"])
    night_res = night.assess_night(manifest["signs"], night_p["headlamp_intensity"],
                                   night_p["recognition_threshold"],
                                   night_p["required_distance"])
    recs = recommend.recommend(vis, night_res, manifest["signs"], night_p)
    img = view.render(manifest, hs["hillshade"], hs["shadow_mask"], vis, night_res,
                      highlight_sign=args.sign)
    view.write_png(args.out, img)
    print("诊断视图 -> %s" % args.out)
    if args.sign is not None:
        print(view.sign_report(manifest, vis, night_res, recs, args.sign))


def cmd_verify(args):
    """验收核对：晕渲方向 / 解析遮挡 / 亮度翻倍 / 局部与全量一致。"""
    checks = []

    def check(name, ok, detail=""):
        checks.append((name, ok, detail))
        print("[%s] %s %s" % ("PASS" if ok else "FAIL", name, detail))

    data = generator.load(args.data)
    manifest, layers = data["manifest"], data["layers"]
    gt = manifest["ground_truth"]

    # 1) 固定坡向坡角样本核对晕渲方向
    g = gt["slope"]
    plane = terrain.make_plane((60, 60), 1.0, g["slope_deg"], g["aspect_deg"])
    hs_t = terrain.hillshade(plane, 1.0, g["sun_toward"]["azimuth_deg"],
                             g["sun_toward"]["altitude_deg"])
    hs_a = terrain.hillshade(plane, 1.0, g["sun_away"]["azimuth_deg"],
                             g["sun_away"]["altitude_deg"])
    interior = (slice(5, -5), slice(5, -5))
    lit_mean = float(hs_t["hillshade"][interior].mean())
    away_shadow = bool(hs_a["shadow_mask"][interior].all())
    check("hillshade_direction",
          lit_mean > 0.7 and away_shadow
          and lit_mean > float(hs_a["hillshade"][interior].mean()),
          "迎光面亮度=%.3f 背光面全自阴影=%s" % (lit_mean, away_shadow))

    # 2) 解析直线遮挡样本核对通视结论与首个遮挡物位置
    g = gt["occlusion"]
    field = np.zeros((20, 200))
    x0, x1 = g["wall_x_range"]
    field[:, int(x0):int(x1)] = g["wall_height"]
    flat = {"base": field, "cutwall": np.zeros_like(field),
            "vegetation": np.zeros_like(field)}
    r = visibility.march_los(flat, 1.0, tuple(g["eye"]), tuple(g["target"]), step=0.5)
    ok = (not r["visible"]) and abs(r["blocker"]["x"] - g["expect_first_blocker_x"]) < 1e-6
    r_clear = visibility.march_los(
        {"base": np.zeros((20, 200)), "cutwall": np.zeros((20, 200)),
         "vegetation": np.zeros((20, 200))},
        1.0, tuple(g["eye"]), tuple(g["target"]), step=0.5)
    check("analytic_occlusion", ok and r_clear["visible"],
          "首个遮挡物 x=%.1f（期望 %.1f），无障碍时通视=%s" % (
              r["blocker"]["x"], g["expect_first_blocker_x"], r_clear["visible"]))

    # 3) 逆反射系数翻倍样本核对亮度变化方向与量级
    g = gt["brightness"]
    l1 = night.luminance(g["ra"], g["intensity"], g["distance"], g["cos_inc"])
    l2 = night.luminance(g["ra"] * 2, g["intensity"], g["distance"], g["cos_inc"])
    d1 = night.max_visible_distance(g["ra"], g["intensity"], g["cos_inc"],
                                    g["threshold"])
    d2 = night.max_visible_distance(g["ra"] * 2, g["intensity"], g["cos_inc"],
                                    g["threshold"])
    ok = (abs(l1 - g["expect_luminance"]) < 1e-6
          and abs(l2 / l1 - g["doubling"]["luminance_ratio"]) < 1e-9
          and abs(d1 - g["expect_max_distance"]) < 1e-6
          and abs(d2 / d1 - g["doubling"]["distance_ratio"]) < 1e-9)
    check("retroreflectivity_doubling", ok,
          "L: %.1f->%.1f (x%.1f)，d_max: %.1f->%.1f (x%.3f)" % (
              l1, l2, l2 / l1, d1, d2, d2 / d1))

    # 4) 单标志调整后局部重算与全量重算逐像素逐标志一致
    sign0 = manifest["signs"][0]
    report = local_update.adjust_and_verify(
        manifest, layers, sign0["id"], new_height=sign0["pole_height"] + 1.0)
    check("local_vs_full_recompute", report["consistent"],
          "受影响标志=%s 块=%s 分歧=%s" % (report["affected_sign_ids"],
                                          report["affected_block_ids"],
                                          report["first_divergence"]))

    if not all(c[1] for c in checks):
        sys.exit(1)


def cmd_run_all(args):
    cmd_generate(args)
    args.data = args.out
    args.out = "out"
    cmd_analyze(args)
    cmd_verify(args)


def main(argv=None):
    p = argparse.ArgumentParser(prog="roadsign", description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)

    g = sub.add_parser("generate", help="生成固定种子样本")
    g.add_argument("--seed", type=int, default=generator.DEFAULT_SEED)
    g.add_argument("--out", default="data")
    g.set_defaults(func=cmd_generate)

    a = sub.add_parser("analyze", help="晕渲/通视/夜间亮度/建议 全量分析")
    a.add_argument("--data", default="data")
    a.add_argument("--out", default="out")
    a.set_defaults(func=cmd_analyze)

    j = sub.add_parser("adjust", help="单标志调整后的局部重算与一致性核对")
    j.add_argument("--data", default="data")
    j.add_argument("--sign", type=int, required=True)
    j.add_argument("--height", type=float, default=None)
    j.add_argument("--ra", type=float, default=None)
    j.add_argument("--out", default="out_adjust")
    j.set_defaults(func=cmd_adjust)

    v = sub.add_parser("view", help="诊断视图（可按标志编号查询）")
    v.add_argument("--data", default="data")
    v.add_argument("--sign", type=int, default=None)
    v.add_argument("--out", default="out/view.png")
    v.set_defaults(func=cmd_view)

    r = sub.add_parser("verify", help="验收核对")
    r.add_argument("--data", default="data")
    r.set_defaults(func=cmd_verify)

    ra = sub.add_parser("run-all", help="生成+分析+验收")
    ra.add_argument("--seed", type=int, default=generator.DEFAULT_SEED)
    ra.add_argument("--out", default="data")
    ra.set_defaults(func=cmd_run_all)

    args = p.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
