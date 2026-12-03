"""Command line entry point: ``python -m can_label.cli ...``."""
from __future__ import annotations

import argparse
import json
import signal
import sys

from . import __version__
from .demo import run_demo
from .errors import LabelInspectError, PipelineTimeoutError
from .pipeline import DEFAULT_INSPECT_CONFIG, run_inspection
from .sample_gen import generate_all


class JsonArgumentParser(argparse.ArgumentParser):
    def error(self, message):  # type: ignore[override]
        payload = {"ok": False, "error_code": "E_INVALID_ARGUMENT",
                   "message": message}
        print(json.dumps(payload, ensure_ascii=False), file=sys.stderr)
        raise SystemExit(2)


class TimeoutGuard:
    def __init__(self, seconds):
        self.seconds = int(seconds or 0)

    def _handler(self, signum, frame):
        raise PipelineTimeoutError(f"处理超过超时限制 {self.seconds}s")

    def __enter__(self):
        if self.seconds > 0 and hasattr(signal, "SIGALRM"):
            signal.signal(signal.SIGALRM, self._handler)
            signal.alarm(self.seconds)
        return self

    def __exit__(self, exc_type, exc, tb):
        if self.seconds > 0 and hasattr(signal, "SIGALRM"):
            signal.alarm(0)
            signal.signal(signal.SIGALRM, signal.SIG_DFL)
        return False


def build_parser():
    parser = JsonArgumentParser(
        prog="can-label",
        description="离线易拉罐曲面标签弯曲文字字符级校对工具")
    parser.add_argument("--version", action="version",
                        version=f"can-label-inspector {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    gen = sub.add_parser("generate-sample",
                         help="按固定种子生成合成样本（含四类退化变体）")
    gen.add_argument("--config", default="configs/sample_generation.json")
    gen.add_argument("--out-dir", default=None,
                     help="样本输出根目录（默认取配置 sample_dir）")
    gen.add_argument("--cases", default=None,
                     help="逗号分隔的变体名，默认全部")
    gen.set_defaults(func=cmd_generate)

    inspect = sub.add_parser("inspect",
                             help="读取展开图/设计稿/色版配置，输出两份结构化结果")
    inspect.add_argument("--image", required=True, help="展开图栅格图像路径")
    inspect.add_argument("--design", required=True, help="设计稿 JSON 路径")
    inspect.add_argument("--plates-config", required=True,
                         help="色版分离与套准标记配置 JSON 路径")
    inspect.add_argument("--out-dir", default="output/inspect",
                         help="结果输出目录")
    inspect.add_argument("--config", default=None,
                         help="检测阈值配置 JSON（默认内置 configs/inspect.json）")
    inspect.add_argument("--ground-truth", default=None,
                         help="可选真值 JSON，提供后额外输出 evaluation_report.json")
    inspect.add_argument("--timeout", type=int, default=120,
                          help="运行超时秒数，超时返回退出码 4 与 E_TIMEOUT")
    inspect.set_defaults(func=cmd_inspect)

    demo = sub.add_parser("demo",
                          help="生成全部样本并跑完整检测+真值核对+确定性比对")
    demo.add_argument("--config", default="configs/sample_generation.json")
    demo.add_argument("--out-dir", default="output")
    demo.add_argument("--fail-on-check", action="store_true",
                      help="验收检查未全部通过时以退出码 1 结束")
    demo.set_defaults(func=cmd_demo)
    return parser


def cmd_generate(args):
    cases = [c.strip() for c in args.cases.split(",")] if args.cases else None
    cfg, results = generate_all(config_path=args.config,
                               out_root=args.out_dir, cases=cases)
    payload = {"ok": True, "seed": cfg["seed"],
              "generated": [{"case": r["case"], "case_dir": r["case_dir"],
                              "image": r["image"], "design": r["design"],
                              "plates_config": r["plates_config"],
                              "ground_truth": r["ground_truth"],
                              "halftone_dot_count": r["dot_count"],
                              "noise_speck_count": r["speck_count"]}
                             for r in results]}
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def cmd_inspect(args):
    with TimeoutGuard(args.timeout):
        result = run_inspection(
            image_path=args.image,
            design_path=args.design,
            plates_config_path=args.plates_config,
            config_path=args.config,
            ground_truth_path=args.ground_truth,
            out_dir=args.out_dir,
        )
    loc = result["loc"]
    ano = result["anomalies"]
    payload = {
        "ok": True,
        "out_dir": args.out_dir,
        "lines": len(loc["lines"]),
        "characters": len(loc["characters"]),
        "components": loc["extraction"]["raw_component_count"],
        "noise_removed": loc["extraction"]["noise_removed_count"],
        "halftone_components_excluded":
            loc["extraction"]["halftone_component_count"],
        "anomalies": ano["summary"]["total_anomalies"],
        "anomaly_by_type": ano["summary"]["by_type"],
        "files": result["written"],
    }
    if result["report"] is not None:
        payload["evaluation"] = result["report"]["metrics"]
        payload["all_checks_passed"] = result["report"]["all_checks_passed"]
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def cmd_demo(args):
    summary = run_demo(args.config, out_dir=args.out_dir,
                       fail_on_check=args.fail_on_check)
    return 0 if summary["all_passed"] or not args.fail_on_check else 1


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except LabelInspectError as exc:
        print(json.dumps(exc.to_payload(), ensure_ascii=False), file=sys.stderr)
        return exc.exit_code
    except FileNotFoundError as exc:
        payload = {"ok": False, "error_code": "E_INPUT_NOT_FOUND",
                   "message": str(exc)}
        print(json.dumps(payload, ensure_ascii=False), file=sys.stderr)
        return 3
    except Exception as exc:  # noqa: BLE001 - CLI top-level safety net
        payload = {"ok": False, "error_code": "E_INTERNAL",
                   "message": f"{type(exc).__name__}: {exc}"}
        print(json.dumps(payload, ensure_ascii=False), file=sys.stderr)
        return 5


if __name__ == "__main__":
    raise SystemExit(main())
