"""命令行入口：python -m ferment_sampler <subcommand>。"""

import argparse
import json
import os

from .config import Config
from .generate import generate_dataset
from .reporting import (print_pool_overview, print_round, print_summary,
                        inspect_round)
from .selector import ActiveSelector


def _add_config_args(parser: argparse.ArgumentParser) -> None:
    defaults = Config()
    for field in defaults.to_dict():
        value = getattr(defaults, field)
        if isinstance(value, bool):
            parser.add_argument(f"--{field}", type=_str2bool, default=value)
        else:
            parser.add_argument(f"--{field}", type=type(value), default=value)


def _str2bool(text: str) -> bool:
    if text.lower() in ("1", "true", "yes", "y", "on"):
        return True
    if text.lower() in ("0", "false", "no", "n", "off"):
        return False
    raise argparse.ArgumentTypeError(f"无法解析布尔值: {text}")


def _config_from_args(args: argparse.Namespace) -> Config:
    data = {k: v for k, v in vars(args).items()
            if k in Config.__dataclass_fields__}  # type: ignore[attr-defined]
    return Config(**data)


def cmd_run(args: argparse.Namespace) -> None:
    config = _config_from_args(args)
    os.makedirs(args.workdir, exist_ok=True)
    generate_dataset(args.workdir, config, force=args.force_regenerate)
    selector = ActiveSelector(args.workdir, config, run_name=args.run_name)
    print_pool_overview(selector.pool, config)
    summary = selector.run()
    for record in summary["rounds"]:
        print_round(record)
    print_summary(summary)
    print(f"\n轮次记录文件: {selector.state_path}")


def cmd_inspect(args: argparse.Namespace) -> None:
    config = _config_from_args(args)
    selector = ActiveSelector(args.workdir, config, run_name=args.run_name)
    state = selector._load_state(verify_config=not args.allow_config_mismatch)
    if state is None:
        raise SystemExit("未找到运行记录，请先执行 run 子命令")
    inspect_round(state, args.round, args.batch)


def cmd_replay(args: argparse.Namespace) -> None:
    config = _config_from_args(args)
    selector = ActiveSelector(args.workdir, config, run_name=args.run_name)
    summary = selector.replay_check(
        verify_config=not args.allow_config_mismatch)
    print("已复读轮次记录，最终结果：")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="ferment_sampler",
        description="发酵批次温度曲线主动选样组件（仅依赖 NumPy）")
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="生成数据并执行逐轮主动选样")
    p_run.add_argument("--workdir", default="ferment_workspace")
    p_run.add_argument("--run-name", default="default")
    p_run.add_argument("--force-regenerate", action="store_true",
                       help="忽略已有数据资产并按种子重新生成")
    _add_config_args(p_run)
    p_run.set_defaults(func=cmd_run)

    p_inspect = sub.add_parser("inspect", help="按轮次/批次回看入选或降权依据")
    p_inspect.add_argument("--workdir", default="ferment_workspace")
    p_inspect.add_argument("--run-name", default="default")
    p_inspect.add_argument("--round", type=int, required=True)
    p_inspect.add_argument("--batch", default=None)
    p_inspect.add_argument("--allow-config-mismatch", action="store_true",
                           help="回看时仅读取记录，不校验当前配置是否一致")
    _add_config_args(p_inspect)
    p_inspect.set_defaults(func=cmd_inspect)

    p_replay = sub.add_parser("replay", help="复读已有轮次记录")
    p_replay.add_argument("--workdir", default="ferment_workspace")
    p_replay.add_argument("--run-name", default="default")
    p_replay.add_argument("--allow-config-mismatch", action="store_true")
    _add_config_args(p_replay)
    p_replay.set_defaults(func=cmd_replay)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
