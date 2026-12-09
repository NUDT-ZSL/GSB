"""命令行入口：生成确定性样本 / 单独运行各套件 / 一键全量。

示例（可在任意工作目录运行，输出目录可参数化，用于复现性验证）：

    python3 -m hydrologic.cli gen-master --out /tmp/repro_a
    python3 -m hydrologic.cli gen-depth --out /tmp/repro_a
    python3 -m hydrologic.cli gen-boundary --out /tmp/repro_a/boundary
    python3 -m hydrologic.cli correctness
    python3 -m hydrologic.cli depth
    python3 -m hydrologic.cli boundary
    python3 -m hydrologic.cli all
"""

from __future__ import annotations

import argparse
import json
import runpy
import subprocess
import sys
from pathlib import Path

from . import config


def _cmd_gen_master(args: argparse.Namespace) -> int:
    from .stream_gen import write_master

    stream_path, manifest_path = write_master(args.out or config.DATA_DIR)
    manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    print(f"wrote {stream_path} ({manifest['stream_bytes']} bytes, {manifest['top_object_count']} tops)")
    return 0


def _cmd_gen_depth(args: argparse.Namespace) -> int:
    from .depth_sample import write_depth_sample

    stream_path, manifest_path = write_depth_sample(args.out or config.DATA_DIR)
    manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    print(f"wrote {stream_path} ({manifest['injected_count']} injected depth objects)")
    return 0


def _cmd_gen_boundary(args: argparse.Namespace) -> int:
    from .boundary_inputs import write_boundary_files

    cases = write_boundary_files(args.out or config.BOUNDARY_DIR)
    print(f"wrote {len(cases)} boundary cases to {args.out or config.BOUNDARY_DIR}")
    return 0


def _cmd_correctness(_args: argparse.Namespace) -> int:
    from .pipeline import run_correctness

    result = run_correctness()
    report = result["report"]
    print(f"all_schemes_zero_diff={report['all_schemes_zero_diff']} "
          f"manifest_pass={report['manifest_check_pass']} sweep_pass={report['sweep_pass']}")
    return 0 if report["all_schemes_pass"] and report["manifest_check_pass"] and report["sweep_pass"] else 1


def _cmd_depth(_args: argparse.Namespace) -> int:
    from .pipeline import run_depth_suite

    result = run_depth_suite()
    print(f"depth all_pass={result['report']['all_pass']}")
    return 0 if result["report"]["all_pass"] else 1


def _cmd_boundary(_args: argparse.Namespace) -> int:
    from .pipeline import run_boundary_suite

    result = run_boundary_suite()
    print(f"boundary all_pass={result['report']['all_pass']}")
    return 0 if result["report"]["all_pass"] else 1


def _cmd_perf(_args: argparse.Namespace) -> int:
    script = config.ROOT_DIR / "run_perf.py"
    return subprocess.call([sys.executable, str(script)])


def _cmd_all(_args: argparse.Namespace) -> int:
    run_all = config.ROOT_DIR / "run_all.py"
    runpy.run_path(str(run_all), run_name="__main__")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="hydrologic", description="水文观测 JSON 流式解析核验工具")
    sub = parser.add_subparsers(dest="command", required=True)

    p_gen = sub.add_parser("gen-master", help="生成主观测字节流与清单")
    p_gen.add_argument("--out", default=None, help="输出目录（默认仓库 data/）")
    p_gen.set_defaults(func=_cmd_gen_master)

    p_depth = sub.add_parser("gen-depth", help="生成超限深度注入样本")
    p_depth.add_argument("--out", default=None)
    p_depth.set_defaults(func=_cmd_gen_depth)

    p_bound = sub.add_parser("gen-boundary", help="生成五类边界输入")
    p_bound.add_argument("--out", default=None)
    p_bound.set_defaults(func=_cmd_gen_boundary)

    sub.add_parser("correctness", help="运行五方案等价矩阵").set_defaults(func=_cmd_correctness)
    sub.add_parser("depth", help="运行深度注入套件").set_defaults(func=_cmd_depth)
    sub.add_parser("boundary", help="运行边界输入套件").set_defaults(func=_cmd_boundary)
    sub.add_parser("perf", help="运行 100MB 逐字节性能基准").set_defaults(func=_cmd_perf)
    sub.add_parser("all", help="一键全量核验").set_defaults(func=_cmd_all)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
