"""命令行入口：validate / generate / run / report / verify-truth / compare / revise。"""

from __future__ import annotations

import argparse
import copy
import json
import os
import sys
from typing import Any

from . import RECORD_FORMAT
from .config import ConfigValidationError, load_config_dir, parse_config, structure_summary
from .deps import build_joint_limit_closure, compare_accounts, run_full, run_local_recompute
from .engine import SimulatedCrash, Simulation
from .fp import dump_json, load_json
from .generator import DEFAULT_SEED, generate_sample
from .store import (checkpoint_exists, config_fingerprint, read_checkpoint, read_record,
                    render_text_report, save_checkpoint, save_record)
from .truth_ref import compare_record_to_truth, reference_run


def _print_validation(config) -> None:
    summary = structure_summary(config)
    print("=" * 78)
    print("可推演结构摘要")
    print("=" * 78)
    print(f"参数目录: {config.config_dir}")
    print(f"定点规模: 1/{config.scale}   推演时刻数: {config.horizon}   "
          f"步长: {config.tick_seconds_fp / config.scale}s")
    print(f"关节 {summary['joint_count']} 个 | 动作 {summary['action_count']} 条 | "
          f"互斥规则 {summary['mutex_rule_count']} 条")
    print("\n关节层级（父 -> 子，level 为派生深度）:")
    for jid, info in summary["joints"].items():
        parent = info["parent"] or "—"
        print(f"  L{info['level']} {jid:<7} {info['name']:<6} parent={parent:<7} "
              f"力矩上限={info['torque_limit_nm']:>7.3f} N·m 安全阈值={info['safety_torque_nm']:>7.3f} "
              f"角度范围=[{info['angle_range_deg'][0]:.3f}, {info['angle_range_deg'][1]:.3f}]°")
    print("动作优先级顺序（数值越小优先级越高）:")
    for jid, items in summary["actions_by_joint"].items():
        for item in items:
            print(f"  p{item['priority']:<3} {item['id']:<18} -> {jid:<7} "
                  f"torque={item['torque_nm']:>6.3f} N·m sign={item['torque_sign']:+d} "
                  f"Δθ={item['angle_delta_deg']:>+7.3f}° tick窗口={item['window_ticks']} "
                  f"fatigue_gain={item['fatigue_gain']:.3f}")
    print("\n互斥规则:")
    for rule in summary["mutex_rules"]:
        print(f"  {rule['id']:<16} {rule['name']} 成员={rule['actions']} "
              f"策略={rule['on_conflict']} max_defer={rule['max_defer']}")
    print("\n层级保护策略:")
    for level, policy in summary["protection_policies"].items():
        print(f"  L{level}: {policy['code']:<16} cap_mode={policy['cap_mode']:<12} "
              f"cooldown={policy['cooldown_ticks']}t 《{policy['label']}》")
    report = config.report
    print("\n" + "=" * 78)
    print(f"非法参数清单: 错误 {len(report.errors)} 条，警告 {len(report.warnings)} 条")
    print("=" * 78)
    for item in report.errors:
        print(f"  [ERROR][{item['code']}] {item['target']}: {item['message']}")
    for item in report.warnings:
        print(f"  [WARN ][{item['code']}] {item['target']}: {item['message']}")
    if report.valid:
        print("\n校验结论: 通过，结构可推演（关节层级无环、定点为正整数、引用完整、优先级唯一）。")
    else:
        print("\n校验结论: 存在非法参数，引擎拒绝运行，请按上述清单修正。")


def cmd_validate(args) -> int:
    config = load_config_dir(args.config)
    _print_validation(config)
    if args.json_out:
        dump_json(args.json_out, {
            "validation": config.report.to_dict(),
            "summary": structure_summary(config),
        })
        print(f"\n校验报告已写入: {args.json_out}")
    return 0 if config.report.valid else 2


def cmd_generate(args) -> int:
    manifest = generate_sample(args.seed, args.out)
    print(f"样本已生成: {os.path.abspath(args.out)}  seed={args.seed}")
    print(f"配方版本: {manifest['recipe_version']}  LCG 抽取次数: {manifest['meta']['rng_draws']}")
    print("文件哈希:")
    for name, digest in manifest["files"].items():
        print(f"  {name:<14} sha256:{digest[:16]}...")
    print("场景契约核对:")
    all_passed = True
    for check in manifest["contract"]:
        all_passed &= check["passed"]
        print(f"  [{'PASS' if check['passed'] else 'FAIL'}] {check['id']}: {check['detail']}")
    print(f"manifest: {os.path.join(os.path.abspath(args.out), 'manifest.json')}")
    if not all_passed:
        print("生成样本未满足场景契约！")
        return 3
    print("同一种子重复生成结果完全相同（可再次运行并 diff 校验）。")
    return 0


def _seed_of(config) -> int | None:
    rules_seed = config.raw.get("rules", {}).get("seed")
    return rules_seed if isinstance(rules_seed, int) and not isinstance(rules_seed, bool) else None


def _materialize_record(config, account: dict[str, Any], seed: int | None,
                       comparison: dict[str, Any] | None = None,
                       extra: dict[str, Any] | None = None) -> dict[str, Any]:
    record = {
        "format": RECORD_FORMAT,
        "seed": seed,
        "config_dir": config.config_dir,
        "config_fingerprint": config_fingerprint(config),
        "fixed_point_scale": config.scale,
        "horizon": config.horizon,
        "last_complete_tick": config.horizon - 1,
        "status": "complete",
        "structure_summary": structure_summary(config),
        "ticks": account["ticks"],
        "events": account.get("events", []),
        "decisions": account.get("decisions", []),
        "event_count": len(account.get("events", [])),
        "decision_count": len(account.get("decisions", [])),
        "comparison": comparison,
    }
    if extra:
        record.update(extra)
    return record


def cmd_run(args) -> int:
    config = load_config_dir(args.config)
    if not config.report.valid:
        _print_validation(config)
        raise ConfigValidationError(config.report)
    output = os.path.abspath(args.output)
    seed = _seed_of(config)

    if args.resume:
        if not checkpoint_exists(output):
            print(f"未找到检查点 {output}.checkpoint.json，无法续算；请先不带 --resume 运行。", file=sys.stderr)
            return 2
        checkpoint = read_checkpoint(output)
        sim = Simulation(config)
        next_tick = sim.restore_checkpoint(checkpoint)
        print(f"从检查点续算: last_complete_tick={checkpoint['last_complete_tick']}，"
              f"从 t={next_tick} 推进到 t={config.horizon - 1}")

        def cb(sim_ref: Simulation, tick: int) -> None:
            save_checkpoint(output, sim_ref.export_checkpoint(tick))

        sim._on_tick = cb
        sim.run_range(next_tick, config.horizon)
    else:
        sim = Simulation(config)

        def cb(sim_ref: Simulation, tick: int) -> None:
            save_checkpoint(output, sim_ref.export_checkpoint(tick))

        try:
            sim.run_all(crash_after=args.simulate_crash_after, on_tick=cb)
        except SimulatedCrash as crash:
            save_checkpoint(output, sim.export_checkpoint(args.simulate_crash_after))
            print(f"[模拟崩溃] {crash}；检查点已保存: {checkpoint_path_of(output)}")
            print("现在可使用 `run --resume --output <同一记录路径>` 从最后完整时刻续算。")
            return 42

    account = {"ticks": sim.ticks, "events": sim.events, "decisions": sim.decisions}
    record = _materialize_record(config, account, seed)
    save_record(output, record)
    print(f"推演完成: {config.horizon} 时刻 × {len(config.joints)} 关节；"
          f"异常事件 {len(record['events'])} 条；裁决记录 {len(record['decisions'])} 条")
    for event in record["events"]:
        attr = event["attribution"]
        print(f"  t={event['t']:>2} {event['joint']:<7} demand={event['demand_fp'] / config.scale:7.3f} "
              f"safety={event['safety_fp'] / config.scale:6.3f} "
              f"verdict={attr['verdict']:<26} protect={event['protection_code']}")
    print(f"记录文件: {output}")
    print(f"账目文本: {os.path.join(os.path.dirname(output), 'ledger.csv')} / events.csv / arbitration.csv")
    print(f"查看完整账目: python -m prosthetic_train.cli report --record {output}")
    return 0


def checkpoint_path_of(record_path: str) -> str:
    return record_path + ".checkpoint.json"


def cmd_report(args) -> int:
    record = read_record(args.record)
    text = render_text_report(record)
    print(text)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as handle:
            handle.write(text + "\n")
        print(f"\n文本报告已写入: {args.out}")
    return 0


def cmd_verify_truth(args) -> int:
    truth = load_json(args.truth)
    if args.record:
        record = read_record(args.record)
    else:
        if not args.config:
            print("verify-truth 需要 --record 或 --config", file=sys.stderr)
            return 2
        config = load_config_dir(args.config)
        account = run_full(config)
        record = {"ticks": account["ticks"], "events": account["events"], "decisions": account["decisions"]}
    result = compare_record_to_truth(record, truth)
    print("=" * 78)
    print(f"真值核对: 比对时刻 {result['compared_ticks']}，关节单元 {result['compared_joint_cells']}")
    if result["consistent"]:
        print("结论: PASS — 引擎逐时刻、逐关节受力/角度/保护/裁决与生成器真值完全一致。")
    else:
        print(f"结论: FAIL — 分歧 {result['mismatch_count']} 处；首个分歧: {result['first_mismatch']}")
        for item in result["mismatches"][:20]:
            print(f"  t={item['t']} joint={item['joint']} field={item['field']} "
                  f"engine={item['engine']} truth={item['truth']}")
    if args.out:
        dump_json(args.out, result)
        print(f"核对结果已写入: {args.out}")
    return 0 if result["consistent"] else 1


def cmd_compare(args) -> int:
    record_a = read_record(args.a)
    record_b = read_record(args.b)
    result = compare_accounts(record_a, record_b)
    print("=" * 78)
    print(f"比对 A={args.a}")
    print(f"比对 B={args.b}")
    print(f"关节单元比对 {result['joint_cells_compared']}；分歧字段 {result['diff_count']}；"
          f"事件一致={result['events_consistent']}")
    if result["consistent"]:
        print("结论: 一致 — 两份账目逐时刻、逐关节完全相同。")
    else:
        print(f"结论: 存在分歧 — {result['first_divergence_summary']}")
        if result.get("divergence_explanation"):
            print("归因说明: " + result["divergence_explanation"])
        for diff in result["diffs"][:20]:
            print(f"  t={diff['t']} {diff['joint']} {diff['field']}: "
                  f"A={diff['local']} B={diff['full']}")
    if args.out:
        dump_json(args.out, result)
        print(f"比对结论已写入: {args.out}")
    return 0 if result["consistent"] else 1


def cmd_revise(args) -> int:
    config = load_config_dir(args.config)
    if not config.report.valid:
        _print_validation(config)
        return 2
    if args.limit_fp <= 0:
        print("--limit-fp 必须为正整数定点值", file=sys.stderr)
        return 2

    old_joint = config.joint(args.joint)
    closure = build_joint_limit_closure(config, args.joint)
    out_dir = os.path.abspath(args.out_dir)
    revised_dir = os.path.join(out_dir, "revised_params")
    os.makedirs(revised_dir, exist_ok=True)

    revised_joints_doc = copy.deepcopy(config.raw["joints"])
    patched = False
    for joint_doc in revised_joints_doc["joints"]:
        if joint_doc.get("id") == args.joint:
            joint_doc["torque_limit_fp"] = args.limit_fp
            patched = True
    if not patched:
        print(f"关节 {args.joint} 不在参数中", file=sys.stderr)
        return 2
    dump_json(os.path.join(revised_dir, "joints.json"), revised_joints_doc)
    dump_json(os.path.join(revised_dir, "actions.json"), config.raw["actions"])
    dump_json(os.path.join(revised_dir, "rules.json"), config.raw["rules"])
    revised_config = load_config_dir(revised_dir)
    if not revised_config.report.valid:
        _print_validation(revised_config)
        return 2

    baseline = read_record(args.baseline)
    local_account = run_local_recompute(revised_config, baseline, closure)
    full_account = run_full(revised_config)
    comparison = compare_accounts(local_account, full_account)

    seed = _seed_of(revised_config) or baseline.get("seed")
    local_record = _materialize_record(
        revised_config, local_account, seed, comparison=comparison,
        extra={"recompute_mode": "local_closure",
               "closure": closure.to_dict(),
               "based_on_record": os.path.abspath(args.baseline)})
    full_record = _materialize_record(
        revised_config, full_account, seed, comparison=None,
        extra={"recompute_mode": "full"})

    local_path = os.path.join(out_dir, "local_record.json")
    full_path = os.path.join(out_dir, "full_record.json")
    compare_path = os.path.join(out_dir, "comparison.json")
    report_path = os.path.join(out_dir, "revision_report.json")
    save_record(local_path, local_record)
    save_record(full_path, full_record)
    dump_json(compare_path, comparison)

    impact = compare_accounts(baseline, full_account)
    revision_report = {
        "modified_joint": args.joint,
        "parameter": "torque_limit_fp",
        "old_limit_fp": old_joint.torque_limit_fp,
        "new_limit_fp": args.limit_fp,
        "old_limit_nm": old_joint.torque_limit_fp / config.scale,
        "new_limit_nm": args.limit_fp / config.scale,
        "closure": closure.to_dict(),
        "local_recompute_ticks": local_account.get("recomputed_ticks",
                                                  list(range(closure.first_tick or 0, config.horizon))),
        "local_vs_full": {
            "consistent": comparison["consistent"],
            "diff_count": comparison["diff_count"],
            "events_consistent": comparison["events_consistent"],
            "first_divergence": comparison["first_divergence"],
            "divergence_explanation": comparison.get("divergence_explanation"),
        },
        "revision_impact_vs_baseline": {
            "diff_count": impact["diff_count"],
            "first_divergence": impact["first_divergence"],
            "divergence_explanation": impact.get("divergence_explanation"),
        },
        "outputs": {"local_record": local_path, "full_record": full_path,
                    "comparison": compare_path, "revised_params": revised_dir},
    }
    dump_json(report_path, revision_report)

    print("=" * 78)
    print(f"参数修订: 关节 {args.joint} 力矩上限 "
          f"{old_joint.torque_limit_fp / config.scale:.3f} -> {args.limit_fp / config.scale:.3f} N·m")
    print(f"动作依赖闭包: 受影响动作 {sorted(closure.affected_actions)}")
    print(f"动作闭包直接命中时刻: {closure.action_closure_ticks}")
    print(f"实际重算时刻集合(含状态递推): {closure.recompute_ticks}")
    print(f"局部重算 vs 全量重算: consistent={comparison['consistent']} "
          f"diffs={comparison['diff_count']} events_consistent={comparison['events_consistent']}")
    if comparison["first_divergence_summary"]:
        print(comparison["first_divergence_summary"])
        print("归因: " + str(comparison.get("divergence_explanation")))
    print(f"修订相对基线的账目变化字段数: {impact['diff_count']}")
    if impact["first_divergence"]:
        fd = impact["first_divergence"]
        print(f"  首个变化: t={fd['t']} {fd['joint']} {fd['field']} "
              f"old={fd['local']} new={fd['full']}")
    print(f"修订报告: {report_path}")
    return 0 if comparison["consistent"] else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="prosthetic_train",
        description="假肢适配训练整数定点逐时刻推演、冲突裁决、保护归因与增量重算系统（标准库）")
    sub = parser.add_subparsers(dest="command", required=True)

    p_validate = sub.add_parser("validate", help="校验参数文件并输出结构摘要与非法清单")
    p_validate.add_argument("--config", required=True, help="参数目录（含 joints/actions/rules.json）")
    p_validate.add_argument("--json-out", default=None, help="可选：校验报告 JSON 输出路径")
    p_validate.set_defaults(func=cmd_validate)

    p_gen = sub.add_parser("generate", help="按固定整数种子生成确定性样本与真值清单")
    p_gen.add_argument("--seed", type=int, default=DEFAULT_SEED)
    p_gen.add_argument("--out", required=True)
    p_gen.set_defaults(func=cmd_generate)

    p_run = sub.add_parser("run", help="逐时刻推演并保存记录/检查点")
    p_run.add_argument("--config", required=True)
    p_run.add_argument("--output", required=True, help="记录文件路径（JSON）；检查点为其 .checkpoint.json")
    p_run.add_argument("--resume", action="store_true", help="从检查点最后完整时刻续算")
    p_run.add_argument("--simulate-crash-after", type=int, default=None,
                        help="验收用：完成该时刻检查点后模拟崩溃（退出码 42）")
    p_run.set_defaults(func=cmd_run)

    p_report = sub.add_parser("report", help="打印记录的逐时刻账目文本")
    p_report.add_argument("--record", required=True)
    p_report.add_argument("--out", default=None)
    p_report.set_defaults(func=cmd_report)

    p_verify = sub.add_parser("verify-truth", help="把记录/新推演与生成器真值逐格核对")
    p_verify.add_argument("--truth", required=True)
    p_verify.add_argument("--record", default=None)
    p_verify.add_argument("--config", default=None)
    p_verify.add_argument("--out", default=None)
    p_verify.set_defaults(func=cmd_verify_truth)

    p_compare = sub.add_parser("compare", help="逐时刻逐关节比对两份记录")
    p_compare.add_argument("--a", required=True)
    p_compare.add_argument("--b", required=True)
    p_compare.add_argument("--out", default=None)
    p_compare.set_defaults(func=cmd_compare)

    p_revise = sub.add_parser("revise", help="修订单个关节力矩上限并做闭包局部重算+全量比对")
    p_revise.add_argument("--config", required=True)
    p_revise.add_argument("--joint", required=True)
    p_revise.add_argument("--limit-fp", required=True, type=int)
    p_revise.add_argument("--baseline", required=True, help="修订前基线记录 JSON")
    p_revise.add_argument("--out-dir", required=True)
    p_revise.set_defaults(func=cmd_revise)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except ConfigValidationError as exc:
        print(f"参数校验失败: {exc}", file=sys.stderr)
        return 2
    except FileNotFoundError as exc:
        print(f"文件不存在: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
