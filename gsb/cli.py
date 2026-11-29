"""命令行入口：generate 生成样本，run 运行裁决并出报告/状态库，verify 独立核对。"""
from __future__ import annotations

import argparse
import json
import os
import sys

from . import db as db_mod
from . import generator, loader, progress, recompute, reference
from . import report as report_mod
from .scheduler import SimState, simulate


def _cmd_generate(args):
    manifest = generator.generate(args.out, seed=args.seed)
    print(
        json.dumps(
            {
                "generated": args.out,
                "seed": manifest["seed"],
                "shards": manifest["shard_count"],
                "nodes": manifest["node_count"],
            },
            ensure_ascii=False,
        )
    )
    return 0


def _cmd_run(args):
    sample = loader.load_sample(args.sample)
    state, tick_logs, snapshots, _cap = recompute.run_baseline(
        sample.jobs, sample.nodes, sample.volumes, sample.events
    )
    change = sample.change
    if args.change:
        with open(args.change, "r", encoding="utf-8") as fh:
            change = json.load(fh)
    if change:
        recompute_section = recompute.recompute_with_change(
            sample.jobs, sample.nodes, sample.volumes, sample.events,
            change, snapshots,
        )
    else:
        recompute_section = {
            "consistent": None,
            "conclusion": "未提供变化，跳过增量重算比对",
        }
    open_realloc_ids = {
        r["job_id"]
        for r in state.reallocations
        if r["conclusion"] == "no_node_available"
    }
    progress_section = progress.progress_report(
        sample.jobs, state.status, open_realloc_ids, sample.shard_records
    )
    report = report_mod.build_report(
        sample, state, tick_logs, recompute_section, progress_section
    )
    report_mod.write_report(report, args.report)
    db_mod.persist(
        args.db, sample.jobs, sample.nodes, sample.volumes,
        sample.events, state, tick_logs,
    )
    summary = {
        "report": args.report,
        "db": args.db,
        "ticks": len(tick_logs),
        "completed": sum(1 for s in state.status.values() if s == "completed"),
        "queued": sum(1 for s in state.status.values() if s == "pending"),
        "reallocations": len(state.reallocations),
        "incremental_vs_full": recompute_section.get("conclusion"),
        "reconciled": progress_section["reconciliation"]["reconciled"],
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def _occupancy_violations(sample, tick_logs):
    violations = []
    node_defs = {n.name: n for n in sample.nodes}
    vol_defs = {v.name: v for v in sample.volumes}
    for tick in sorted(tick_logs):
        log = tick_logs[tick]
        for name, used in log["occupancy"].items():
            node = node_defs[name]
            if used["cores_mc"] > node.cores_mc or used["mem_mib"] > node.mem_mib:
                violations.append({"tick": tick, "node": name, "used": used})
        for name, used in log["volume_usage"].items():
            if used > vol_defs[name].max_attachments:
                violations.append({"tick": tick, "volume": name, "used": used})
    return violations


def _cmd_verify(args):
    sample = loader.load_sample(args.sample)
    state = SimState(sample.jobs, sample.nodes, sample.volumes)
    cap = loader.compute_tick_cap(sample.jobs, sample.events)
    tick_logs = simulate(state, sample.events_by_tick, 0, cap)
    ref = reference.reference_schedule(
        sample.jobs, sample.nodes, sample.volumes, sample.events
    )
    mismatches = reference.cross_check(sample.jobs, tick_logs, ref)
    violations = _occupancy_violations(sample, tick_logs)
    prov_issues = []
    for job in sample.jobs:
        for field, src in job.provenance.items():
            full = os.path.join(args.sample, src.path)
            if src.line < 1 or not os.path.exists(full):
                prov_issues.append(
                    {
                        "job_id": job.job_id,
                        "field": field,
                        "path": src.path,
                        "line": src.line,
                    }
                )
    result = {
        "reference_match": not mismatches,
        "reference_mismatches": mismatches[:5],
        "occupancy_ok": not violations,
        "occupancy_violations": violations[:5],
        "provenance_ok": not prov_issues,
        "provenance_issues": prov_issues[:5],
    }
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    ok = (
        result["reference_match"]
        and result["occupancy_ok"]
        and result["provenance_ok"]
    )
    return 0 if ok else 1


def build_parser():
    parser = argparse.ArgumentParser(
        prog="gsb",
        description="巡天归档分片合并调度裁决工具",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    gen = sub.add_parser("generate", help="按固定种子生成确定性样本")
    gen.add_argument("--seed", type=int, default=generator.DEFAULT_SEED)
    gen.add_argument("--out", default="samples")
    gen.set_defaults(func=_cmd_generate)

    run = sub.add_parser("run", help="运行放置裁决并输出 JSON 报告与 SQLite 状态库")
    run.add_argument("--sample", default="samples")
    run.add_argument("--report", default="out/report.json")
    run.add_argument("--db", default="out/state.db")
    run.add_argument(
        "--change", default=None, help="变化描述 JSON（默认取样本内 change.json）"
    )
    run.set_defaults(func=_cmd_run)

    ver = sub.add_parser("verify", help="以独立参考调度器逐作业核对并校验账目不变量")
    ver.add_argument("--sample", default="samples")
    ver.set_defaults(func=_cmd_verify)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
