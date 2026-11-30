"""交互式命令行工作台 + 子命令入口。

子命令：setup / align / train / resume / evaluate / report / status / interactive
所有业务错误以 [E_xxx] 形式打印，交互模式下程序继续运行。
"""

import argparse
import json
import sys

from . import workspace
from .errors import BizError, E_INDEX_RANGE, E_PARAM
from .trainer import TrainConfig
from .vocab import load_vocabs


def _print_json(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def _parse_temperatures(text: str):
    try:
        return [float(x) for x in str(text).split(",") if str(x).strip() != ""]
    except ValueError:
        raise BizError(E_PARAM, f"温度方案格式非法: {text!r}，应为逗号分隔数字")


def cmd_setup(args) -> int:
    stats = workspace.setup(args.root, seed=args.seed)
    print("[E_OK] 资源生成完成：")
    _print_json(stats)
    return 0


def cmd_align(args) -> int:
    result = workspace.align(args.root, temperature=args.temperature)
    counts = result["mapping"]["counts"]
    pos = result["report"]["positions"]
    print("[E_OK] 词表对齐完成：")
    print(f"  重合词 {counts['shared']} / 特殊符号 {counts['special']} / "
          f"学生独有 {counts['student_only']} / 教师独有 {counts['teacher_only']}")
    print(f"  训练位置：对齐 {pos['aligned']}（{pos['aligned_ratio']:.2%}），"
          f"学生独有 {pos['student_only_no_target']}（{pos['student_only_ratio']:.2%}）")
    mass = result["report"]["probability_mass"]
    print(f"  被裁剪质量均值 {mass['trimmed_mean_per_aligned_position']:.6f}，"
          f"重归一化前剩余质量均值 {mass['renorm_mass_mean']:.6f}")
    return 0


def _make_config(args) -> TrainConfig:
    return TrainConfig(
        run_id=args.run_id,
        seed=args.seed,
        temperatures=_parse_temperatures(args.temperatures),
        ratio=args.ratio,
        batch_size=args.batch_size,
        epochs=args.epochs,
        lr=args.lr,
        max_grad_norm=args.max_grad_norm,
    )


def _print_train_summary(log: dict) -> None:
    cfg = log["config"]
    print(f"  温度方案 {cfg['temperatures']}，配比 {cfg['ratio']}，"
          f"批大小 {cfg['batch_size']}，学习率 {cfg['lr']}")
    for e in log["epochs"]:
        print(f"  轮 {e['epoch']}: 平均损失 {e['loss_mean']:.6f} "
              f"(温度 {e['temperature']}, {e['n_steps']} 步)")
    last = log["steps"][-1]
    print(f"  末步构成: 领域 {last['n_domain']} / 通用 {last['n_general']} "
          f"(实际配比 {last['actual_ratio']:.4f})")


def cmd_train(args) -> int:
    config = _make_config(args)
    log = workspace.run_train(args.root, config)
    print(f"[E_OK] 训练完成（运行 {config.run_id}）：")
    _print_train_summary(log)
    return 0


def cmd_resume(args) -> int:
    config = TrainConfig(run_id=args.run_id, epochs=args.epochs)
    log = workspace.run_train(args.root, config, resume=True, target_epochs=args.epochs)
    print(f"[E_OK] 续训完成（运行 {args.run_id}，目标轮数 {args.epochs}）：")
    _print_train_summary(log)
    return 0


def cmd_evaluate(args) -> int:
    result = workspace.run_evaluate(args.root, args.run_id)
    print(f"[E_OK] 评估完成（运行 {args.run_id}）：")
    print(f"  领域损失 {result['domain_loss_before']:.6f} -> "
          f"{result['domain_loss_after']:.6f}，增益 {result['domain_adaptation_gain']:.6f}")
    print(f"  通用损失 {result['general_loss_before']:.6f} -> "
          f"{result['general_loss_after']:.6f}，遗忘 {result['general_forgetting']:.6f}")
    return 0


def cmd_report(args) -> int:
    workspace.run_report(args.root)
    p = workspace.paths(args.root)
    print(f"[E_OK] 报告已导出: {p['summary']}，结构化记录: {p['eval_report']}")
    return 0


def cmd_status(args) -> int:
    runs = workspace.collect_runs(args.root)
    if not runs:
        print("[E_OK] 当前无训练运行记录")
        return 0
    print("[E_OK] 已有运行：")
    for rs in runs:
        ev = "已评估" if rs.get("eval") else "未评估"
        print(f"  {rs['run_id']}: 温度 {rs['temperatures']}，配比 {rs['ratio']}，"
              f"{rs['epochs']} 轮，末轮损失 {rs['last_epoch_loss']:.6f}，{ev}")
    return 0


def cmd_check_index(args) -> int:
    """校验词表索引是否越界（演示 E_INDEX_RANGE 业务错误码）。"""
    p = workspace.paths(args.root)
    vocabs = load_vocabs(p["vocabs"])
    n = len(vocabs["student"]["tokens"])
    if args.index < 0 or args.index >= n:
        raise BizError(E_INDEX_RANGE,
                       f"词表索引越界: 有效范围 [0, {n - 1}]，收到 {args.index}")
    print(f"[E_OK] 索引 {args.index} 对应词: {vocabs['student']['tokens'][args.index]}")
    return 0


MENU = """
====== 宠物健康蒸馏工作台 ======
 1) 生成资源（词表/模型/语料）
 2) 词表对齐
 3) 蒸馏训练
 4) 断点续训
 5) 留出集评估
 6) 导出摘要报告
 7) 查看运行状态
 8) 校验词表索引
 0) 退出
"""


def _ask(prompt: str, default: str) -> str:
    text = input(f"{prompt} [{default}]: ").strip()
    return text if text else default


def interactive(root: str) -> int:
    ns = argparse.Namespace(root=root, seed=workspace.DEFAULT_SEED)
    while True:
        print(MENU)
        choice = input("请选择步骤: ").strip()
        try:
            if choice == "1":
                ns.seed = int(_ask("固定种子", str(ns.seed)))
                cmd_setup(ns)
            elif choice == "2":
                ns.temperature = float(_ask("对齐报告温度", "2.0"))
                cmd_align(ns)
            elif choice == "3":
                ns.run_id = _ask("运行标识", "run_interactive")
                ns.temperatures = _ask("温度方案（逗号分隔，按轮循环）", "2.0")
                ns.ratio = float(_ask("领域配比", "0.5"))
                ns.batch_size = int(_ask("批大小", "16"))
                ns.epochs = int(_ask("训练轮数", "3"))
                ns.lr = float(_ask("学习率", "3.0"))
                ns.max_grad_norm = float(_ask("梯度裁剪阈值", "5.0"))
                cmd_train(ns)
            elif choice == "4":
                ns.run_id = _ask("运行标识", "run_interactive")
                ns.epochs = int(_ask("目标总轮数", "4"))
                cmd_resume(ns)
            elif choice == "5":
                ns.run_id = _ask("运行标识", "run_interactive")
                cmd_evaluate(ns)
            elif choice == "6":
                cmd_report(ns)
            elif choice == "7":
                cmd_status(ns)
            elif choice == "8":
                ns.index = int(_ask("学生词表索引", "0"))
                cmd_check_index(ns)
            elif choice == "0":
                print("退出工作台。")
                return 0
            else:
                print(f"[{E_PARAM}] 无法识别的选项: {choice!r}，请重新选择")
        except BizError as exc:
            print(f"{exc}，已返回主菜单，可继续操作")
        except ValueError as exc:
            print(f"[{E_PARAM}] 参数解析失败: {exc}，已返回主菜单，可继续操作")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="petkd", description="宠物健康软目标蒸馏工作台")
    parser.add_argument("--root", default=".", help="工作区根目录")
    sub = parser.add_subparsers(dest="command")

    p = sub.add_parser("setup", help="生成词表/模型/语料")
    p.add_argument("--seed", type=int, default=workspace.DEFAULT_SEED)
    p.set_defaults(func=cmd_setup)

    p = sub.add_parser("align", help="词表对齐")
    p.add_argument("--temperature", type=float, default=2.0)
    p.set_defaults(func=cmd_align)

    p = sub.add_parser("train", help="蒸馏训练")
    p.add_argument("--run-id", default="run_default")
    p.add_argument("--seed", type=int, default=workspace.DEFAULT_SEED)
    p.add_argument("--temperatures", default="2.0", help="逗号分隔，按轮循环")
    p.add_argument("--ratio", type=float, default=0.5)
    p.add_argument("--batch-size", type=int, default=16)
    p.add_argument("--epochs", type=int, default=3)
    p.add_argument("--lr", type=float, default=3.0)
    p.add_argument("--max-grad-norm", type=float, default=5.0)
    p.set_defaults(func=cmd_train)

    p = sub.add_parser("resume", help="从最近检查点续训")
    p.add_argument("--run-id", required=True)
    p.add_argument("--epochs", type=int, required=True, help="目标总轮数")
    p.set_defaults(func=cmd_resume)

    p = sub.add_parser("evaluate", help="留出集评估")
    p.add_argument("--run-id", required=True)
    p.set_defaults(func=cmd_evaluate)

    p = sub.add_parser("report", help="导出摘要报告")
    p.set_defaults(func=cmd_report)

    p = sub.add_parser("status", help="查看运行状态")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("check-index", help="校验学生词表索引")
    p.add_argument("--index", type=int, required=True)
    p.set_defaults(func=cmd_check_index)

    p = sub.add_parser("interactive", help="交互式工作台")
    p.set_defaults(func=None)
    return parser


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if getattr(args, "func", None) is None:
            if args.command == "interactive" or args.command is None:
                return interactive(args.root)
            parser.print_help()
            return 0
        return args.func(args)
    except BizError as exc:
        print(str(exc), file=sys.stderr)
        return 2
