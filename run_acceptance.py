"""验收脚本：解析真值核验、增量/全量一致、异常业务码、历史回看。"""
from __future__ import annotations

import hashlib
import os
import shutil
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from mirror_inspect.config import OpticalConfig, validate_config
from mirror_inspect.db import ResultDB
from mirror_inspect.errors import E_GEOM, MirrorInspectError
from mirror_inspect.generator import generate_dataset, generate_rays
from mirror_inspect.incremental import incremental_recompute
from mirror_inspect.pipeline import run_inspection
from mirror_inspect.surface import HeightField
from mirror_inspect.tracer import trace_rays

WORK = "acceptance_out"
DB = os.path.join(WORK, "results.db")
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append((name, ok, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}  {detail}")


def sha(path):
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def main():
    shutil.rmtree(WORK, ignore_errors=True)
    os.makedirs(WORK)
    cfg = OpticalConfig(seed=42, mirror_id="MIRROR-ACC")

    # 1. 生成器确定性：两次生成逐字节一致
    p1 = generate_dataset(cfg, os.path.join(WORK, "gen1"))
    p2 = generate_dataset(cfg, os.path.join(WORK, "gen2"))
    same = all(sha(p1[k]) == sha(p2[k]) for k in ("grid", "truth", "config"))
    check("1 生成器确定性（网格/真值/配置逐字节一致）", same)

    # 2. 完整检测 + 解析真值核验
    rep = run_inspection(cfg, os.path.join(WORK, "run1"), DB)
    v = rep["verification"]
    check("2a 光程差与解析真值吻合",
          v["max_opd_err"] is not None and not v["opd_over_tolerance"],
          f"max_err={v['max_opd_err']:.3e} tol={v['opd_tol']:.3e}")
    check("2b 低阶泽尼克系数与理论值一致",
          not v["zernike_over_tolerance"],
          f"tol={v['zernike_tol']:.3e}")
    check("2c 斯特列尔比与理论值一致", v["strehl_ok"],
          f"S={v['strehl']:.4f} S_theory={v['strehl_theory']:.4f}")
    check("2d 检测状态", rep["status"] == "OK", rep["status"])

    # 3. 渲染重复逐像素一致 + 不同采样数参数快照
    rep2 = run_inspection(cfg, os.path.join(WORK, "run2"), DB)
    check("3a 重复渲染逐像素一致",
          rep["render"]["sha256"] == rep2["render"]["sha256"])
    cfg_hi = OpticalConfig(seed=42, mirror_id="MIRROR-ACC", rays_per_field=900)
    rep3 = run_inspection(cfg_hi, os.path.join(WORK, "run3"), DB)
    snap = os.path.join(WORK, "run3", "preview_s900_params.json")
    check("3b 不同采样数保留参数快照",
          os.path.exists(snap)
          and rep3["render"]["sha256"] != rep["render"]["sha256"])

    # 4. 增量重算与全量一致（区域面形修改，区域覆盖主光线落点 -> 活塞项平移）
    base = rep["_cache"]
    grid_new = base["grid"].copy()
    region = [224, 224, 288, 288]
    yy, xx = np.mgrid[0:grid_new.shape[0], 0:grid_new.shape[1]]
    bump = np.exp(-(((xx - 256) ** 2 + (yy - 256) ** 2) / (2 * 16.0 ** 2)))
    mask = np.zeros_like(grid_new)
    mask[224:289, 224:289] = 1.0
    grid_new = grid_new + 5e-8 * bump * mask
    inc = incremental_recompute(base, grid_new, cfg, region=region)
    check("4a 区域修改：增量重算与全量一致", inc["consistent"],
          f"mode={inc['mode']} affected={inc['n_affected_rays']}/"
          f"{inc['n_rays_total']}")

    # 4b. 波长变化：相位重标定路径
    cfg_w = OpticalConfig(seed=42, mirror_id="MIRROR-ACC", wavelength=550e-9)
    inc_w = incremental_recompute(base, base["grid"], cfg_w,
                                  param_changes={"wavelength": 550e-9})
    check("4b 波长变化：重标定与全量一致", inc_w["consistent"],
          f"mode={inc_w['mode']}")

    # 4c. 焦距变化：整体重算路径
    cfg_f = OpticalConfig(seed=42, mirror_id="MIRROR-ACC", focal_length=4.5)
    inc_f = incremental_recompute(base, base["grid"], cfg_f,
                                  param_changes={"focal_length": 4.5})
    check("4c 焦距变化：全量重算路径一致", inc_f["consistent"],
          f"mode={inc_f['mode']}")

    # 5. 参数注入验证 -> E_PARA
    bad = OpticalConfig(seed=42, wavelength=-1.0, grid_size=3,
                        jitter="random-walk", rays_per_field=1)
    try:
        validate_config(bad)
        check("5 非法参数返回 E_PARA", False, "未抛异常")
    except MirrorInspectError as exc:
        check("5 非法参数返回 E_PARA 且记录快照",
              exc.code == "E_PARA" and "snapshot" in exc.context,
              f"problems={len(exc.context.get('problems', []))}")

    # 6. 坏光线降级：越界/无解/退化网格 -> E_GEOM，批不中断
    rays = generate_rays(cfg)
    escape_ray = {"ray_id": 900001, "field": 0,
                  "origin": np.array([10.0, 10.0, cfg.entrance_z]),
                  "direction": np.array([0.0, 0.0, -1.0])}
    up_ray = {"ray_id": 900002, "field": 0,
              "origin": np.array([0.0, 0.0, cfg.entrance_z]),
              "direction": np.array([0.0, 0.0, 1.0])}
    res = trace_rays(HeightField(base["grid"], cfg.radius, cfg.focal_length),
                     rays + [escape_ray, up_ray], cfg)
    tail = {r["ray_id"]: r for r in res[-2:]}
    n_ok = sum(1 for r in res if r["status"] == "OK")
    check("6a 越界/反向光线返回 E_GEOM 且整批不中断",
          tail[900001]["error"]["code"] == E_GEOM
          and tail[900002]["error"]["code"] == E_GEOM
          and n_ok == rep["n_valid"],
          f"ok={n_ok}")
    deg = HeightField(np.full((9, 9), np.nan), cfg.radius, cfg.focal_length)
    res_deg = trace_rays(deg, rays[:5], cfg)
    check("6b 退化网格返回 E_GEOM",
          all(r["error"] and r["error"]["code"] == E_GEOM for r in res_deg))

    # 7. 历史回看 + 版本记录
    db = ResultDB(DB)
    db.add_mirror_version(cfg.mirror_id, {"region": region, "delta": 5e-8},
                          "面形修正方案 v1")
    db.add_mirror_version(cfg.mirror_id, {"region": [100, 100, 150, 150],
                                          "delta": -3e-8}, "面形修正方案 v2")
    hist = db.history(cfg.mirror_id)
    db.close()
    n_runs = len(hist["runs"])
    check("7a 按镜面编号回看历史检测记录", n_runs >= 3, f"runs={n_runs}")
    check("7b 修正版本追加且保留旧版本",
          [vv["version"] for vv in hist["versions"]] == [1, 2])
    r0 = hist["runs"][0]
    check("7c 历史记录含渲染/泽尼克/指标",
          bool(r0["renders"]) and bool(r0["zernike"]) and bool(r0["metrics"]))

    n_fail = sum(1 for _, ok, _ in RESULTS if not ok)
    print(f"\n== 验收结果: {len(RESULTS) - n_fail}/{len(RESULTS)} 通过 ==")
    return 1 if n_fail else 0


if __name__ == "__main__":
    sys.exit(main())
