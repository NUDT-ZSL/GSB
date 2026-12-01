"""artguard 命令行入口。

子命令：generate / run / recompute / query / serve / verify / selftest。
退出码：0 正常结束；2 配置/参数错误；1 运行期业务失败。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .codes import BusinessError, EXIT_CONFIG, EXIT_OK, EXIT_RUNTIME
from .generate import generate_dataset
from .pipeline import recompute_batch, run_inspection
from .store import RecordStore


def _print_json(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2, default=str))


def _cmd_generate(args: argparse.Namespace) -> int:
    info = generate_dataset(
        seed=args.seed,
        out_dir=args.out,
        scenario=args.scenario,
        n_good_views=args.views,
        with_blocked_view=not args.no_blocked,
        width=args.width,
        height=args.height,
        supersample=args.supersample,
    )
    _print_json({"ok": True, "generator": info})
    return EXIT_OK


def _cmd_run(args: argparse.Namespace) -> int:
    store = RecordStore(args.store)
    record = run_inspection(
        args.inspection, store, batch_id=args.batch_id, role=args.role,
        progress=lambda m: print(f"[run] {m}", file=sys.stderr),
    )
    _print_json({
        "ok": True,
        "batch_id": record["batch_id"],
        "is_baseline": record["is_baseline"],
        "baseline_batch_id": record["baseline_batch_id"],
        "summary": record["summary"],
        "views": [
            {
                "view_index": v["view_index"],
                "status": v["status"],
                "business_code": v["business_code"],
                "reason": v["reason"],
                "feature_count": v["feature_count"],
                "cross_view_match_count": v["cross_view_match_count"],
                "match_count": v["match_count"],
                "reprojection_error_px": v["reprojection_error_px"],
            }
            for v in record["views"]
        ],
        "regions": record["regions"],
    })
    return EXIT_OK


def _cmd_recompute(args: argparse.Namespace) -> int:
    store = RecordStore(args.store)
    kps = [s.strip() for s in args.keypoints.split(",") if s.strip()] if args.keypoints else None
    parts = [s.strip() for s in args.parts.split(",") if s.strip()] if args.parts else None
    result = recompute_batch(store, args.batch, kps, parts)
    _print_json({"ok": True, "result": result})
    return EXIT_OK


def _cmd_query(args: argparse.Namespace) -> int:
    store = RecordStore(args.store)
    if args.batches:
        _print_json({"ok": True, "batches": store.list_batches()})
        return EXIT_OK
    if args.regions:
        _print_json({"ok": True, "batch_id": args.batch or store.latest_batch_id(),
                     "regions": store.query_regions(args.batch)})
        return EXIT_OK
    if args.keypoint:
        _print_json({"ok": True, "kp_id": args.keypoint, "history": store.query_keypoint(args.keypoint)})
        return EXIT_OK
    if args.part:
        _print_json({"ok": True, "history": store.query_part(args.part)})
        return EXIT_OK
    if args.batch:
        _print_json({"ok": True, "batch": store.load_batch(args.batch)})
        return EXIT_OK
    raise BusinessError("E_BAD_REQUEST", "query 需要指定 --batches/--regions/--batch/--keypoint/--part")


def _cmd_serve(args: argparse.Namespace) -> int:
    from .api import serve

    serve(args.store, args.host, args.port)
    return EXIT_OK


def _cmd_verify(args: argparse.Namespace) -> int:
    from .verify import run_verification

    report = run_verification(
        current_dir=args.current,
        baseline_dir=args.baseline,
        store_root=args.store,
        batch_id=args.batch,
        check_determinism=not args.skip_determinism,
    )
    print(report["text"])
    return EXIT_OK if report["passed"] else EXIT_RUNTIME


def _cmd_selftest(args: argparse.Namespace) -> int:
    from .selftest import run_selftest

    report = run_selftest()
    print(report["text"])
    return EXIT_OK if report["passed"] else EXIT_RUNTIME


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="artguard",
        description="户外金属雕塑年度巡检本地处理内核（生成/配准/分割/偏差/区域/存储/HTTP/验收）",
    )
    parser.add_argument("--version", action="version", version=f"artguard {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_gen = sub.add_parser("generate", help="按固定种子生成巡检照片与真值")
    p_gen.add_argument("--seed", type=int, required=True)
    p_gen.add_argument("--out", required=True, help="数据集输出目录")
    p_gen.add_argument("--scenario", choices=["baseline", "current", "degenerate"], default="current")
    p_gen.add_argument("--views", type=int, default=6, help="正常环绕视角数")
    p_gen.add_argument("--no-blocked", action="store_true", help="不生成遮挡失败视角")
    p_gen.add_argument("--width", type=int, default=1280)
    p_gen.add_argument("--height", type=int, default=960)
    p_gen.add_argument("--supersample", type=int, default=2)
    p_gen.set_defaults(func=_cmd_generate)

    p_run = sub.add_parser("run", help="对一个巡检目录执行全量处理")
    p_run.add_argument("--inspection", required=True)
    p_run.add_argument("--store", default="artguard_store")
    p_run.add_argument("--batch-id", default=None)
    p_run.add_argument("--role", choices=["auto", "baseline", "inspection"], default="auto")
    p_run.set_defaults(func=_cmd_run)

    p_rec = sub.add_parser("recompute", help="局部重算指定关键点/部件并与全量比对")
    p_rec.add_argument("--store", default="artguard_store")
    p_rec.add_argument("--batch", required=True)
    p_rec.add_argument("--keypoints", default=None, help="逗号分隔关键点编号，如 KP-001,KP-002")
    p_rec.add_argument("--parts", default=None, help="逗号分隔部件编号，如 P03,P04")
    p_rec.set_defaults(func=_cmd_recompute)

    p_q = sub.add_parser("query", help="按批次/关键点/部件/区域回查历史")
    p_q.add_argument("--store", default="artguard_store")
    p_q.add_argument("--batches", action="store_true")
    p_q.add_argument("--regions", action="store_true")
    p_q.add_argument("--batch", default=None)
    p_q.add_argument("--keypoint", default=None)
    p_q.add_argument("--part", default=None)
    p_q.set_defaults(func=_cmd_query)

    p_srv = sub.add_parser("serve", help="启动本地 HTTP 接口")
    p_srv.add_argument("--store", default="artguard_store")
    p_srv.add_argument("--host", default="127.0.0.1")
    p_srv.add_argument("--port", type=int, default=8765)
    p_srv.set_defaults(func=_cmd_serve)

    p_ver = sub.add_parser("verify", help="读取真值执行独立验收核算")
    p_ver.add_argument("--current", required=True, help="本次巡检数据集目录（含 truth/）")
    p_ver.add_argument("--baseline", required=True, help="基准巡检数据集目录（含 truth/）")
    p_ver.add_argument("--store", default="artguard_store")
    p_ver.add_argument("--batch", default=None, help="本次批次号（默认取 current 目录名）")
    p_ver.add_argument("--skip-determinism", action="store_true")
    p_ver.set_defaults(func=_cmd_verify)

    p_self = sub.add_parser("selftest", help="运行内置合成自检（位姿/三角化/版本/E_DELTA）")
    p_self.set_defaults(func=_cmd_selftest)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except BusinessError as exc:
        print(f"[{exc.code}] {exc.message}", file=sys.stderr)
        if exc.details:
            print(f"详情：{json.dumps(exc.details, ensure_ascii=False, default=str)[:2000]}", file=sys.stderr)
        return EXIT_CONFIG if exc.code == "E_BAD_CONFIG" else EXIT_RUNTIME
    except FileNotFoundError as exc:
        print(f"[E_MISSING_FILE] 文件不存在：{exc}", file=sys.stderr)
        return EXIT_RUNTIME


if __name__ == "__main__":
    raise SystemExit(main())
