"""命令行入口：数据准备、切分、训练、故障注入、对比、账目回看。"""

import argparse
import json
import os
import sys

import torch

from .comm import summarize_comm
from .config import MODEL_CONFIG, SEED, TRAIN_CONFIG
from .dataset import prepare_dataset
from .model import init_model_state
from .sharding import build_shards, save_shards, state_dict_hash, verify_reassembly

DEFAULT_ARTIFACTS = "artifacts"


def _paths(args):
    root = args.artifacts
    return {
        "data_dir": os.path.join(root, "data"),
        "snapshot": os.path.join(root, "init_snapshot.pt"),
        "shard_dir": os.path.join(root, "shards", f"p{getattr(args, 'parallelism', 0)}"),
        "runs_dir": os.path.join(root, "runs"),
    }


def cmd_prepare_data(args):
    paths = _paths(args)
    plan = prepare_dataset(paths["data_dir"])
    state = init_model_state(MODEL_CONFIG, SEED)
    snapshot_hash = state_dict_hash(state)
    torch.save({
        "state_dict": state,
        "snapshot_hash": snapshot_hash,
        "seed": SEED,
        "model_config": MODEL_CONFIG,
    }, paths["snapshot"])
    print(f"样本集与分层批次划分已生成: {paths['data_dir']}")
    print(f"  批次数={len(plan['batches'])} 批次大小={plan['batch_size']} plan_hash={plan['plan_hash'][:16]}...")
    print(f"初始化参数快照: {paths['snapshot']} snapshot_hash={snapshot_hash[:16]}...")


def cmd_shard(args):
    paths = _paths(args)
    snapshot = torch.load(paths["snapshot"], weights_only=False)
    shards, mapping = build_shards(snapshot["state_dict"], MODEL_CONFIG, args.parallelism)
    ok, max_diff = verify_reassembly(snapshot["state_dict"], shards, mapping)
    save_shards(paths["shard_dir"], shards, mapping, MODEL_CONFIG, args.parallelism,
                snapshot["snapshot_hash"])
    status = "逐元素一致" if ok else f"不一致(max_diff={max_diff})"
    print(f"并行度 P={args.parallelism}: 生成 {len(mapping)} 个分片, 拼接校验 {status}")
    print(f"切分映射表: {os.path.join(paths['shard_dir'], 'mapping.json')}")
    if not ok:
        sys.exit(1)


def cmd_train(args):
    from .train import FAULT_EXIT_CODE, FaultInjected, run_training
    paths = _paths(args)
    run_dir = args.run_dir or os.path.join(paths["runs_dir"], f"p{args.parallelism}")
    mapping_path = os.path.join(paths["shard_dir"], "mapping.json")
    try:
        run_training(args.parallelism, paths["data_dir"], paths["snapshot"], mapping_path,
                     run_dir, epochs=args.epochs, lr=args.lr,
                     fault_at_step=args.fault_at_step, resume=args.resume)
    except FaultInjected:
        print(f"通信中断已在步 {args.fault_at_step} 注入，进程组已退出。"
              f"使用 --resume 从最近检查点续训。")
        sys.exit(FAULT_EXIT_CODE)
    print(f"训练完成: {run_dir}/run_summary.json")


def cmd_fault_test(args):
    from .report import fault_injection_test
    paths = _paths(args)
    workdir = args.workdir or os.path.join(paths["runs_dir"], f"fault_p{args.parallelism}")
    mapping_path = os.path.join(paths["shard_dir"], "mapping.json")
    report = fault_injection_test(args.parallelism, args.fault_at_step, workdir,
                                  paths["data_dir"], paths["snapshot"], mapping_path,
                                  epochs=args.epochs, lr=args.lr)
    print(f"故障注入步={report['fault_at_step']} 恢复自={report['resumed_from']}")
    print(f"逐轮损失偏差={report['loss_deviation_per_round']}")
    print(f"参数最大绝对差={report['param_max_abs_diff']:.3e}")
    print(f"续训结论: {report['verdict']} — {report['explanation']}")
    print(f"报告: {os.path.join(workdir, 'fault_report.json')}")


def cmd_compare(args):
    from .report import compare_runs
    paths = _paths(args)
    run_dirs = args.run_dirs or [
        os.path.join(paths["runs_dir"], f"p{p}") for p in (2, 4, 8)
    ]
    out_path = args.out or os.path.join(paths["runs_dir"], "comparison.json")
    report = compare_runs(run_dirs, out_path)
    if not report["comparable"]:
        print(f"不可比: {report['note']}")
        sys.exit(2)
    header = f"{'P':>3} {'最终损失':>10} {'平均吞吐(样本/秒)':>16} {'AllReduce总耗时(ms)':>18} {'群体准确率':>10} {'个体准确率':>10}"
    print(header)
    for t in report["table"]:
        print(f"{t['parallelism']:>3} {t['final_loss']:>10.6f} {t['avg_throughput_sps']:>16.1f} "
              f"{t['total_allreduce_ms']:>18.1f} {t['group_acc']:>10.4f} {t['individual_acc']:>10.4f}")
    rec = report["recommendation"]
    print(f"收敛一致性: {report['convergence_consistent']} (跨P最大损失偏差={report['max_loss_deviation_across_p']:.3e})")
    print(f"推荐配置: P={rec['parallelism']} — {rec['reason']}")
    print(f"对比表: {out_path}")


def cmd_view(args):
    paths = _paths(args)
    shard_dir = args.shard_dir or paths["shard_dir"]
    run_dir = args.run_dir or os.path.join(paths["runs_dir"], f"p{args.parallelism}")

    with open(os.path.join(shard_dir, "mapping.json"), encoding="utf-8") as f:
        record = json.load(f)
    print(f"== 参数分片清单 (P={record['parallelism']}) ==")
    print(f"{'张量':<24} {'切分':<7} {'轴':>2} {'偏移区间':>12} {'目标卡':>4}")
    for e in record["mapping"]:
        print(f"{e['tensor']:<24} {e['kind']:<7} {e['axis']:>2} "
              f"{str(e['offset']):>12} {e['rank']:>4}")

    comm_path = os.path.join(run_dir, "comm_rank0.jsonl")
    if not os.path.exists(comm_path):
        print(f"无通信日志: {comm_path}")
        return
    events = []
    with open(comm_path, encoding="utf-8") as f:
        for line in f:
            if line.strip():
                events.append(json.loads(line))
    if args.round is not None:
        events = [e for e in events if e["round"] == args.round]
    if args.layer is not None:
        events = [e for e in events if e["tensor"] == args.layer]
    summary = summarize_comm([e for e in events if e["status"] == "ok"])
    print(f"\n== 通信开销账目 (run={run_dir}) ==")
    for rnd in sorted(summary):
        r = summary[rnd]
        print(f"轮次 {rnd}: 共 {r['ops']} 次归约, {r['bytes']/1024:.1f} KiB, {r['ms']:.1f} ms")
        for layer in sorted(r["layers"]):
            l = r["layers"][layer]
            print(f"    {layer:<24} ops={l['ops']:<5} {l['bytes']/1024:>8.1f} KiB {l['ms']:>8.1f} ms")
    interrupts = [e for e in events if e["status"] != "ok"]
    for e in interrupts:
        print(f"中断事件: 轮次{e['round']} 步{e['step']} 状态={e['status']}")


def build_parser():
    parser = argparse.ArgumentParser(prog="feeding_tp",
                                     description="牧场摄食行为识别器张量并行微调仿真")
    parser.add_argument("--artifacts", default=DEFAULT_ARTIFACTS, help="产物根目录")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("prepare-data", help="生成样本集、分层批次划分与初始化参数快照")

    p = sub.add_parser("shard", help="按并行度生成参数分片与切分映射表")
    p.add_argument("--parallelism", type=int, required=True, choices=[2, 4, 8])

    p = sub.add_parser("train", help="张量并行训练（可注入通信中断/续训）")
    p.add_argument("--parallelism", type=int, required=True, choices=[2, 4, 8])
    p.add_argument("--epochs", type=int, default=TRAIN_CONFIG["epochs"])
    p.add_argument("--lr", type=float, default=TRAIN_CONFIG["lr"])
    p.add_argument("--fault-at-step", type=int, default=None)
    p.add_argument("--resume", action="store_true")
    p.add_argument("--run-dir", default=None)

    p = sub.add_parser("fault-test", help="注入一次通信中断并评估续训可信度")
    p.add_argument("--parallelism", type=int, required=True, choices=[2, 4, 8])
    p.add_argument("--fault-at-step", type=int, required=True)
    p.add_argument("--epochs", type=int, default=TRAIN_CONFIG["epochs"])
    p.add_argument("--lr", type=float, default=TRAIN_CONFIG["lr"])
    p.add_argument("--workdir", default=None)

    p = sub.add_parser("compare", help="汇总并行度 2/4/8 对比表并给出推荐配置")
    p.add_argument("--run-dirs", nargs="+", default=None)
    p.add_argument("--out", default=None)

    p = sub.add_parser("view", help="参数分片清单与通信开销账目回看")
    p.add_argument("--parallelism", type=int, required=True, choices=[2, 4, 8])
    p.add_argument("--shard-dir", default=None)
    p.add_argument("--run-dir", default=None)
    p.add_argument("--round", type=int, default=None)
    p.add_argument("--layer", default=None)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    handlers = {
        "prepare-data": cmd_prepare_data,
        "shard": cmd_shard,
        "train": cmd_train,
        "fault-test": cmd_fault_test,
        "compare": cmd_compare,
        "view": cmd_view,
    }
    handlers[args.cmd](args)


if __name__ == "__main__":
    main()
