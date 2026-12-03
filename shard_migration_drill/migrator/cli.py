"""命令行入口：generate / run / query / verify。"""
from __future__ import annotations

import argparse
import json
import os
import sys

from . import datagen, ledger
from .ledger import LEDGER_NAME, REPORT_NAME, canonical_json, load_ledger, query, run_pipeline
from .ledger import verify_acceptance, write_ledger


def _read_json(path):
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def _load_inputs(data_dir):
    manifest = _read_json(os.path.join(data_dir, "shards.json"))["shards"]
    placements = _read_json(os.path.join(data_dir, "placements.json"))["placements"]
    heat_rows = _read_json(os.path.join(data_dir, "heat.json"))["heat"]
    config = _read_json(os.path.join(data_dir, "config.json"))
    return manifest, placements, heat_rows, config


def cmd_generate(args):
    params = dict(datagen.DEFAULT_PARAMS)
    params.update({
        "seed": args.seed,
        "shard_count": args.shard_count,
        "node_count": args.node_count,
        "maintenance_node": args.maintenance_node,
        "window_seconds": args.window_seconds,
        "inject_inconsistency": args.inject_inconsistency,
    })
    dataset = datagen.generate_dataset(params)
    paths = datagen.write_dataset(dataset, args.data_dir)
    print("已生成固定种子演练数据（seed=%s）：" % args.seed)
    for path in paths:
        print(" -", path)


def cmd_run(args):
    manifest, placements, heat_rows, config = _load_inputs(args.data_dir)
    result, _view = run_pipeline(manifest, placements, heat_rows, config)
    ledger_path = write_ledger(result, args.data_dir)
    report_path = os.path.join(args.data_dir, REPORT_NAME)
    with open(report_path, "w", encoding="utf-8") as handle:
        handle.write(render_report(result))
    print(render_report(result))
    print("账目文件：%s" % ledger_path)
    print("文本报告：%s" % report_path)


def cmd_query(args):
    result = load_ledger(args.data_dir)
    try:
        answer = query(result, shard_id=args.shard, batch_id=args.batch)
    except KeyError as exc:
        print("回查失败：%s" % exc, file=sys.stderr)
        return 2
    print(canonical_json(answer).rstrip())
    return 0


def cmd_verify(args):
    result = load_ledger(args.data_dir)
    acceptance = verify_acceptance(result)
    print(canonical_json(acceptance).rstrip())
    return 0 if acceptance["passed"] else 1


def render_report(result):
    lines = []
    summary = result["summary"]
    lines.append("================ 维护窗口迁移演练账目 ================")
    lines.append("维护节点：%s" % result["maintenance_node"])
    lines.append("有效分片：%d，被拒绝条目：%d，待迁副本：%d"
                 % (summary["valid_shard_count"], summary["rejected_shard_count"],
                    summary["candidate_replica_count"]))
    lines.append("脆弱单副本分片：%s" % ", ".join(result["fragile_shard_ids"]) or "无")
    lines.append("")
    lines.append("-- 拒绝条目（不静默丢弃）--")
    if result["rejections"]:
        for entry in result["rejections"]:
            lines.append("[%s] %s" % (entry["code"], entry["reason"]))
    else:
        lines.append("无")
    lines.append("")
    lines.append("-- 驱逐排序（前 10 条）--")
    for item in result["eviction_order"][:10]:
        lines.append("#%02d %s tier=%d 优先级=%.2f %s"
                     % (item["eviction_rank"], item["shard_id"], item["tier"],
                        item["priority_score"], item["tier_label"]))
    lines.append("")
    lines.append("-- 批次明细 --")
    for batch in result["batches"]:
        lines.append("%s 副本=%d 字节=%d 时长=%ss 决策=%s | %s"
                     % (batch["batch_id"], len(batch["shard_ids"]), batch["bytes"],
                        batch["estimated_seconds"], batch["decision"],
                        batch["window_comparison"]))
        if batch["risk"]["is_risk_batch"]:
            for risk in batch["risk"]["risk_shards"]:
                lines.append("   风险：%s 热度=%d -> %s"
                             % (risk["shard_id"], risk["requests_per_window"],
                                risk["attribution"]))
    lines.append("")
    lines.append("-- 不可迁移残留（%d 条）--" % summary["residue_count"])
    for entry in result["residues"]:
        lines.append("%s [%s] 建议：%s；依据：%s"
                     % (entry["shard_id"], entry["reason_code"],
                        entry["recommended_action"], entry["decision_basis"]))
    lines.append("")
    lines.append("-- 汇总 --")
    lines.append("执行批次=%d 阻断批次=%s 迁移字节总量=%d 残留数量=%d"
                 % (summary["executed_batch_count"],
                    ",".join(summary["blocked_batch_ids"]) or "无",
                    summary["migrated_bytes"], summary["residue_count"]))
    lines.append("最终视图核对：%s" % result["final_view_check"]["detail"])
    coverage = result["coverage_check"]
    lines.append("覆盖核对：全覆盖=%s 无重复=%s 水印满足=%s"
                 % (coverage["all_candidates_covered"], coverage["no_overlap"],
                    coverage["all_watermarks_respected"]))
    lines.append("======================================================")
    return "\n".join(lines) + "\n"


def build_parser():
    parser = argparse.ArgumentParser(
        prog="python3 -m migrator",
        description="音乐档案分片维护窗口迁移本地演练工具（仅标准库）")
    sub = parser.add_subparsers(dest="command", required=True)

    gen = sub.add_parser("generate", help="生成固定种子演练数据")
    gen.add_argument("--data-dir", default="data")
    gen.add_argument("--seed", type=int, default=datagen.DEFAULT_PARAMS["seed"])
    gen.add_argument("--shard-count", type=int, default=datagen.DEFAULT_PARAMS["shard_count"])
    gen.add_argument("--node-count", type=int, default=datagen.DEFAULT_PARAMS["node_count"])
    gen.add_argument("--maintenance-node", default=datagen.DEFAULT_PARAMS["maintenance_node"])
    gen.add_argument("--window-seconds", type=int,
                     default=datagen.DEFAULT_PARAMS["window_seconds"])
    gen.add_argument("--inject-inconsistency", action="store_true",
                     help="注入声明不一致/重复节点归属，用于验证拒绝路径")
    gen.set_defaults(func=cmd_generate)

    run = sub.add_parser("run", help="执行校验、排序、批次与风险模拟并写账目")
    run.add_argument("--data-dir", default="data")
    run.set_defaults(func=cmd_run)

    qry = sub.add_parser("query", help="按分片编号/批次编号回查")
    qry.add_argument("--data-dir", default="data")
    qry.add_argument("--shard", help="分片编号，如 SHARD-001")
    qry.add_argument("--batch", help="批次编号，如 B001")
    qry.set_defaults(func=cmd_query)

    ver = sub.add_parser("verify", help="按验收项核对账目")
    ver.add_argument("--data-dir", default="data")
    ver.set_defaults(func=cmd_verify)
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main() or 0)
