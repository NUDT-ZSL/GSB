"""本地命令入口：generate / check / full / incremental / acceptance。"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .errors import LoadError
from .generator import DEFAULT_SEED, generate_sample
from .incremental import (
    AdjustmentError,
    apply_adjustments,
    load_adjustments,
    run_incremental,
    write_patched_sample,
)
from .model import load_project
from .records import build_full_record, load_record, write_record

ROOT = Path(__file__).resolve().parent.parent


def _print_issues(issues: list[dict[str, Any]]) -> None:
    print(json.dumps({"ok": False, "errors": issues}, ensure_ascii=False, indent=2))


def _cmd_generate(args: argparse.Namespace) -> int:
    written = generate_sample(args.out, seed=args.seed)
    print(f"[generate] seed={args.seed} 已生成确定性样本到 {Path(args.out)}")
    for name, path in written.items():
        print(f"  - {name}: {path}")
    return 0


def _cmd_check(args: argparse.Namespace) -> int:
    try:
        project = load_project(args.sample)
    except LoadError as exc:
        _print_issues(exc.to_dicts())
        print(f"[check] 装载一致性检查未通过，共 {len(exc.issues)} 个业务错误，拒绝推演。", file=sys.stderr)
        return 2
    graph_edges = 0
    from .graph import build_graph
    graph_edges = len(build_graph(project).edges)
    print(json.dumps({
        "ok": True,
        "sample": str(args.sample),
        "mechanisms": len(project.mechanisms),
        "clues": len(project.clues),
        "events": len(project.events),
        "scenes": len(project.scenes),
        "dependency_edges": graph_edges,
    }, ensure_ascii=False, indent=2))
    print("[check] 装载一致性检查通过。")
    return 0


def _print_transition_table(record: dict[str, Any]) -> None:
    sim = record["simulation"]
    labels = sim["state_labels"]
    print("\n== 逐事件状态迁移表 ==")
    header = "步 事件        迁移（机关: 状态from -> to [action]）"
    print(header)
    for step in sim["step_tables"]:
        migs = step["migrations"]
        if migs:
            for mig in migs:
                print(f"{mig['step']:<2} {step['event_id']:<10} "
                      f"{mig['mech']}: {labels[mig['from_state']]}->{labels[mig['to_state']]} "
                      f"[{mig['action']}#{mig['seq']}]")
        else:
            print(f"{step['step']:<2} {step['event_id']:<10} （无状态迁移；场景={step['scene']}）")

    print("\n== 机关状态矩阵（列=事件步 0..N）==")
    mechs = sim["mech_order"]
    steps_count = sim["steps_count"]
    head = "机关".ljust(6) + "".join(str(i).rjust(4) for i in range(steps_count + 1))
    print(head)
    short = {"untriggered": "U", "triggered": "T", "held": "H", "reset": "R"}
    for mid in mechs:
        row = sim["state_table"][mid]
        print(mid.ljust(6) + "".join(short[s].rjust(4) for s in row))


def _print_clue_summary(record: dict[str, Any]) -> None:
    print("\n== 线索可达性与最短路径 ==")
    for cid, rep in record["clue_paths"].items():
        if rep["reachable"]:
            print(f"  {cid} {rep['name']}: 可达 @第{rep['unlock_step']}步 "
                  f"机关动作数={rep['path_length_mech']} 序列={rep['mechanism_sequence']} verified={rep['verified']}")
        else:
            cats = record["diagnosis"][cid].get("category_labels", [])
            print(f"  {cid} {rep['name']}: 不可达 归因={cats or ['(无显式阻断)']}")


def _print_animation_summary(record: dict[str, Any]) -> None:
    anim = record["animation"]
    print("\n== 动画时序核验 ==")
    print("  动画触发先后：")
    for item in anim["order"]:
        print(f"    #{item['order_index']:>2} 第{item['step']}步 {item['mech']} "
              f"{item['segment_id']}（{item['role']}）")
    if anim["errors"]:
        print("  错序项：")
        for err in anim["errors"]:
            print(f"    [{err['code']}] {err.get('label','')} 机关={err['mech']} "
                  f"段={err.get('segment_id')} 时刻={err.get('actual_step')} "
                  f"期望={err.get('expected_step')} :: {err['message']}")
    else:
        print("  未发现动画错序。")


def _cmd_full(args: argparse.Namespace) -> int:
    try:
        project = load_project(args.sample)
    except LoadError as exc:
        _print_issues(exc.to_dicts())
        return 2
    record = build_full_record(project, sample_dir=args.sample, seed=args.seed)
    out_path = write_record(args.out, record)
    print(f"[full] 全量推演完成，记录已写出：{out_path}")
    print(f"  停机步={record['summary']['halt_step']} 稳定未触发={record['summary']['stable_untriggered']}")
    print(f"  归因计数={record['summary']['finding_counts']}")
    print(f"  动画错序计数={record['summary']['animation_error_counts']}")
    if not args.quiet:
        _print_transition_table(record)
        _print_clue_summary(record)
        _print_animation_summary(record)
    return 0


def _cmd_incremental(args: argparse.Namespace) -> int:
    try:
        project = load_project(args.sample)
        base_record = load_record(args.base)
        adj_doc = load_adjustments(args.adjustments)
    except LoadError as exc:
        _print_issues(exc.to_dicts())
        return 2
    except AdjustmentError as exc:
        _print_issues([i.to_dict() for i in exc.issues])
        return 3

    record = run_incremental(project, base_record, adj_doc, sample_dir=args.sample)
    inc = record["incremental"]
    out_path = write_record(args.out, record)
    print(f"[incremental] 增量推演完成，记录已写出：{out_path}")
    print(f"  重算覆盖机关：{inc['coverage']['mechanisms']}")
    print(f"  重算覆盖线索：{inc['coverage']['clues']}")
    print(f"  复用机关：{inc['reused']['mechanisms']}")
    print(f"  复用线索：{inc['reused']['clues']}")
    print(f"  局部重推迁移数：{inc['scoped_recompute']['scoped_migration_count']}")
    print(f"  与全量逐项一致：{inc['verification']['consistent']} "
          f"（差异 {inc['verification']['diff_count']} 条，交付来源={inc['verification']['delivered_source']}）")
    for diff in inc["verification"]["diffs"][:20]:
        print(f"    DIFF {diff}")
    if args.patched_out:
        adjusted_project, _changed, _applied = apply_adjustments(project, adj_doc)
        patched_dir = write_patched_sample(adjusted_project, args.patched_out)
        print(f"  调整后工程已写出：{patched_dir}")
    return 0 if inc["verification"]["consistent"] else 4


def _cmd_acceptance(args: argparse.Namespace) -> int:
    script = ROOT / "tests" / "acceptance_check.py"
    if not script.exists():
        print(f"[acceptance] 验收脚本不存在：{script}", file=sys.stderr)
        return 1
    env = dict(__import__("os").environ)
    env["PYTHONPATH"] = str(ROOT) + (":" + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    result = subprocess.run([sys.executable, str(script)], cwd=str(ROOT), env=env)
    return result.returncode


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="puzzle-sim",
        description="互动解谜密室确定性推演内核（装载检查 / 全量推演 / 增量重推 / 记录写出 / 验收）",
    )
    parser.add_argument("--version", action="version", version=f"puzzle-kernel {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_gen = sub.add_parser("generate", help="用固定种子生成确定性样本工程")
    p_gen.add_argument("--out", default=str(ROOT / "samples" / "generated"), help="样本输出目录")
    p_gen.add_argument("--seed", type=int, default=DEFAULT_SEED)
    p_gen.set_defaults(func=_cmd_generate)

    p_check = sub.add_parser("check", help="只做装载一致性检查")
    p_check.add_argument("--sample", required=True, help="样本目录")
    p_check.set_defaults(func=_cmd_check)

    p_full = sub.add_parser("full", help="全量推演并写出记录")
    p_full.add_argument("--sample", required=True)
    p_full.add_argument("--out", required=True, help="记录 JSON 输出路径")
    p_full.add_argument("--seed", type=int, default=None)
    p_full.add_argument("--quiet", action="store_true", help="只输出摘要")
    p_full.set_defaults(func=_cmd_full)

    p_inc = sub.add_parser("incremental", help="应用调整并做增量重推")
    p_inc.add_argument("--sample", required=True, help="原始样本目录")
    p_inc.add_argument("--base", required=True, help="全量基线记录 JSON")
    p_inc.add_argument("--adjustments", required=True, help="调整序列 JSON")
    p_inc.add_argument("--out", required=True, help="增量记录输出路径")
    p_inc.add_argument("--patched-out", default=None, help="可选：写出调整后样本目录")
    p_inc.set_defaults(func=_cmd_incremental)

    p_acc = sub.add_parser("acceptance", help="运行内置验收脚本")
    p_acc.set_defaults(func=_cmd_acceptance)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
