"""命令行入口。

  python -m mirror_inspect.cli generate --seed 42 --out data/run1
  python -m mirror_inspect.cli run --seed 42 --out data/run1 --db results.db
  python -m mirror_inspect.cli incremental --seed 42 --region 200 200 260 260 \
      --delta 5e-8 --out data/run1 --db results.db
  python -m mirror_inspect.cli incremental --seed 42 --new-wavelength 550e-9 ...
  python -m mirror_inspect.cli history --mirror-id MIRROR-001 --db results.db
"""
from __future__ import annotations

import argparse
import json
import sys

import numpy as np

from .config import OpticalConfig, validate_config
from .db import ResultDB
from .errors import MirrorInspectError
from .generator import generate_dataset
from .incremental import incremental_recompute
from .pipeline import run_inspection


def _cfg_from_args(args):
    field_angles = tuple(float(v) for v in args.fields.split(",")) \
        if args.fields else (0.0, 5e-4, 1e-3)
    return OpticalConfig(
        seed=args.seed, mirror_id=args.mirror_id,
        aperture=args.aperture, focal_length=args.focal_length,
        wavelength=args.wavelength, grid_size=args.grid_size,
        field_angles=field_angles, rays_per_field=args.samples,
        jitter=args.jitter,
    )


def _add_common(p):
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--mirror-id", default="MIRROR-001")
    p.add_argument("--aperture", type=float, default=1.0)
    p.add_argument("--focal-length", type=float, default=4.0)
    p.add_argument("--wavelength", type=float, default=632.8e-9)
    p.add_argument("--grid-size", type=int, default=513)
    p.add_argument("--samples", type=int, default=441)
    p.add_argument("--jitter", default="stratified")
    p.add_argument("--fields", default=None,
                   help="逗号分隔视场角(rad)，如 0,5e-4,1e-3")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="mirror_inspect")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_gen = sub.add_parser("generate", help="生成确定性测量数据与真值")
    _add_common(p_gen)
    p_gen.add_argument("--out", required=True)

    p_run = sub.add_parser("run", help="完整检测流程")
    _add_common(p_run)
    p_run.add_argument("--out", required=True)
    p_run.add_argument("--db", required=True)

    p_inc = sub.add_parser("incremental", help="增量重算与全量对照")
    _add_common(p_inc)
    p_inc.add_argument("--out", required=True)
    p_inc.add_argument("--db", required=True)
    p_inc.add_argument("--region", nargs=4, type=int,
                       metavar=("I0", "J0", "I1", "J1"),
                       help="修改的网格单元区域")
    p_inc.add_argument("--delta", type=float, default=5e-8,
                       help="区域内面形修改幅值 (m)")
    p_inc.add_argument("--new-wavelength", type=float, default=None)
    p_inc.add_argument("--new-focal-length", type=float, default=None)

    p_his = sub.add_parser("history", help="按镜面编号回看历史检测")
    p_his.add_argument("--mirror-id", default="MIRROR-001")
    p_his.add_argument("--db", required=True)

    args = ap.parse_args(argv)
    try:
        if args.cmd == "generate":
            cfg = _cfg_from_args(args)
            validate_config(cfg)
            paths = generate_dataset(cfg, args.out)
            print(json.dumps(paths, indent=1))
        elif args.cmd == "run":
            cfg = _cfg_from_args(args)
            rep = run_inspection(cfg, args.out, args.db)
            rep.pop("_cache", None)
            print(json.dumps(rep, indent=1, default=str))
        elif args.cmd == "incremental":
            cfg = _cfg_from_args(args)
            base_rep = run_inspection(cfg, args.out, args.db)
            base = base_rep["_cache"]
            grid_new = base["grid"].copy()
            param_changes = {}
            cfg_new = _cfg_from_args(args)
            if args.new_wavelength:
                param_changes["wavelength"] = args.new_wavelength
                cfg_new.wavelength = args.new_wavelength
            if args.new_focal_length:
                param_changes["focal_length"] = args.new_focal_length
                cfg_new.focal_length = args.new_focal_length
            validate_config(cfg_new)
            region = None
            if args.region:
                region = list(args.region)
                i0, j0, i1, j1 = region
                yy, xx = np.mgrid[0:grid_new.shape[0], 0:grid_new.shape[1]]
                bump = np.exp(-(((xx - (i0 + i1) / 2) ** 2
                                 + (yy - (j0 + j1) / 2) ** 2)
                                / (2 * ((i1 - i0) / 2 + 1) ** 2)))
                mask = np.zeros_like(grid_new)
                mask[j0:j1 + 1, i0:i1 + 1] = 1.0
                grid_new = grid_new + args.delta * bump * mask
            inc = incremental_recompute(base, grid_new, cfg_new,
                                        region=region,
                                        param_changes=param_changes)
            db = ResultDB(args.db)
            if region:
                version = db.add_mirror_version(
                    cfg.mirror_id,
                    {"region": region, "delta": args.delta},
                    f"面形修正: region={region} delta={args.delta}")
                inc["mirror_version"] = version
            db.close()
            out = {k: v for k, v in inc.items()
                   if k not in ("results", "sum_map", "cnt_map", "mean_map")}
            print(json.dumps(out, indent=1, default=str))
        elif args.cmd == "history":
            db = ResultDB(args.db)
            print(json.dumps(db.history(args.mirror_id), indent=1, default=str))
            db.close()
        return 0
    except MirrorInspectError as exc:
        print(json.dumps(exc.to_dict(), indent=1, default=str,
                         ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
