"""Command line entry point.

Examples:

    python -m dentalpool.cli run \
        --manifest data/inputs_manifest.json \
        --set window_size=6 --set stride=3
    python -m dentalpool.cli verify
    python -m dentalpool.cli demo

Successful ``run`` prints the JSON run record to stdout and atomically saves
it under the runs directory (or ``--out``).  Process exit codes map to the
E_xxx business codes in :mod:`dentalpool.errors`.
"""

import argparse
import json
import os
import sys
from typing import Any, Dict, List, Optional

from .config import config_from_overrides, load_config
from .engine import run_pipeline
from .errors import EXIT_CODES, WorkbenchError
from .meshio import default_config_path, load_dataset
from .render import render_run, render_workbench_error
from .report import atomic_write_json, save_run_record
from .verify import render_acceptance, run_acceptance

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_MANIFEST = os.path.join(REPO_ROOT, "data", "inputs_manifest.json")


def _parse_set_overrides(values: List[str]) -> Dict[str, Any]:
    # Reuse the REPL's typed coercion so CLI and interactive edits agree.
    from .demo import DemoSession

    overrides: Dict[str, Any] = {}
    for item in values or []:
        if "=" not in item:
            raise WorkbenchError(
                "E_CONFIG", f"--set 参数必须是 key=value 形式，收到 {item!r}",
                {"bad_value": item},
            )
        key, raw = item.split("=", 1)
        overrides.update(DemoSession._coerce(key.strip(), raw.strip()))
    return overrides


def cmd_run(args: argparse.Namespace) -> int:
    mesh, manifest, manifest_dir = load_dataset(args.manifest)
    config_path = args.config or default_config_path(manifest, manifest_dir)
    if config_path and not os.path.isabs(config_path):
        config_path = os.path.normpath(os.path.join(manifest_dir, config_path))
    config = load_config(config_path) if config_path else None
    if config is None:
        from .config import PoolConfig

        config = PoolConfig()

    overrides = _parse_set_overrides(args.set or [])
    if args.inject_fault and args.inject_fault != "none":
        overrides["fault_mode"] = args.inject_fault
    if args.runs_dir:
        overrides["runs_dir"] = args.runs_dir
    if overrides:
        config = config_from_overrides(config, overrides)

    try:
        result = run_pipeline(mesh, config)
    except WorkbenchError as exc:
        print(json.dumps(exc.to_dict(), ensure_ascii=False, indent=2), file=sys.stderr)
        return EXIT_CODES.get(exc.code, 1)

    if args.out:
        out_path = os.path.abspath(args.out)
        atomic_write_json(out_path, result.record)
        saved = out_path
    else:
        runs_dir = config.runs_dir
        if not os.path.isabs(runs_dir):
            runs_dir = os.path.join(REPO_ROOT, runs_dir)
        saved = save_run_record(result.record, runs_dir)

    if args.text:
        print(render_run(result))
        print(f"运行记录(JSON)已保存: {saved}", file=sys.stderr)
    else:
        print(json.dumps(result.record, ensure_ascii=False, indent=2))
        print(f"# run record saved: {saved}", file=sys.stderr)
    return 0


def cmd_verify(_args: argparse.Namespace) -> int:
    report = run_acceptance()
    if getattr(_args, "json", False):
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(render_acceptance(report))
    return 0 if report["ok"] else 1


def cmd_demo(args: argparse.Namespace) -> int:
    from .demo import main as demo_main

    demo_args = ["--manifest", args.manifest]
    if args.runs_dir:
        demo_args.extend(["--runs-dir", args.runs_dir])
    return demo_main(demo_args)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m dentalpool.cli",
        description="匿名牙模网格滑动窗口池化 / 边界归属 / 梯度守恒工作台",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="读取清单并运行一次完整流水线，输出 JSON 记录")
    p_run.add_argument("--manifest", default=DEFAULT_MANIFEST)
    p_run.add_argument("--config", default=None, help="覆盖清单中的配置路径")
    p_run.add_argument("--set", action="append", default=[],
                       help="覆盖配置项 key=value，可多次使用")
    p_run.add_argument("--out", default=None, help="JSON 记录输出路径")
    p_run.add_argument("--runs-dir", default=None, help="运行记录目录")
    p_run.add_argument("--inject-fault", default="none",
                       choices=["none", "avg_zero_pad", "overwrite_overlap"],
                       help="注入梯度分配故障以演练 E_GRAD")
    p_run.add_argument("--text", action="store_true", help="打印人类可读报告而非 JSON")
    p_run.set_defaults(func=cmd_run)

    p_verify = sub.add_parser("verify", help="运行独立参考核对与验收演练")
    p_verify.add_argument("--json", action="store_true")
    p_verify.set_defaults(func=cmd_verify)

    p_demo = sub.add_parser("demo", help="启动交互式终端演示入口")
    p_demo.add_argument("--manifest", default=DEFAULT_MANIFEST)
    p_demo.add_argument("--runs-dir", default=None)
    p_demo.set_defaults(func=cmd_demo)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except WorkbenchError as exc:
        print(render_workbench_error(exc), file=sys.stderr)
        return EXIT_CODES.get(exc.code, 1)


if __name__ == "__main__":
    sys.exit(main())
