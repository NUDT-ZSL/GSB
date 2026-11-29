"""命令行入口：
  python main.py generate --out samples [--seed 20261130]
  python main.py run --samples samples --policy samples/policy.json --out out
"""

import argparse
import json
import os
import sys

from . import attribution
from . import generate as gen
from . import health as health_mod
from . import incremental
from . import loader
from . import recommend
from . import timing
from .errors import SimError
from .flow import build_flow_model

DEFAULT_SEED = 20261130


def _write_json(out_dir, name, payload):
    path = os.path.join(out_dir, name)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    return path


def cmd_generate(args):
    written = gen.generate(args.out, args.seed)
    print("样本已生成（种子 %d）：" % args.seed)
    for path in written:
        print("  %s" % path)
    return 0


def cmd_run(args):
    flows = loader.load_incidents(os.path.join(args.samples, "incidents.json"))
    topology = loader.load_topology(os.path.join(args.samples, "topology.json"))
    health = loader.load_health(os.path.join(args.samples, "health.json"))
    policy = loader.load_policy(args.policy)
    loader.check_levels(flows, policy)

    valid_flows, anomalies = build_flow_model(flows)

    timing_result = timing.compute_timing(valid_flows, policy["time_limits"])
    stagnation = timing.stagnation_report(timing_result["records"], topology)
    account = timing.overtime_account(timing_result["records"])

    health_report = health_mod.compute_health_report(health, policy)
    bottleneck = attribution.attribute_overtime(
        timing_result["records"], valid_flows, topology, health_report
    )

    rec = recommend.build_recommendations(
        valid_flows, topology, health, policy, health_report,
        timing_result["overall"]["overtime"],
    )
    simulations = rec.pop("simulations")
    baseline_sim = simulations["keep"]

    inc_report = incremental.incremental_recompute(valid_flows, health, policy)

    os.makedirs(args.out, exist_ok=True)
    outputs = {}
    outputs["flow_model"] = _write_json(args.out, "flow_model.json", {
        "valid_incidents": sorted(valid_flows.keys()),
        "anomalies": anomalies,
        "anomaly_count": len(anomalies),
        "excluded_incidents": sorted({a["incident_id"] for a in anomalies}),
    })
    outputs["timing"] = _write_json(args.out, "timing.json", {
        "records": timing_result["records"],
        "level_summary": timing_result["level_summary"],
        "overall": timing_result["overall"],
        "stagnation": stagnation,
        "overtime_account": account,
    })
    outputs["health"] = _write_json(args.out, "health.json", health_report)
    outputs["attribution"] = _write_json(args.out, "attribution.json", {
        "overtime_attribution": bottleneck,
    })
    outputs["simulation"] = _write_json(args.out, "simulation.json", {
        "unfinished_incidents": baseline_sim["unfinished"],
        "capacity_stats": baseline_sim["capacity_stats"],
        "conservation": {a: s["conservation"] for a, s in simulations.items()},
        "conservation_balanced": all(
            s["conservation_balanced"] for s in simulations.values()
        ),
        "actions": {
            a: {
                "unfinished": s["unfinished"],
                "diverted_count": s["diverted_count"],
                "capacity_stats": s["capacity_stats"],
            }
            for a, s in simulations.items()
        },
    })
    outputs["recommendations"] = _write_json(args.out, "recommendations.json", rec)
    if inc_report is not None:
        outputs["incremental"] = _write_json(
            args.out, "incremental.json", inc_report
        )

    _print_summary(timing_result, anomalies, account, bottleneck, baseline_sim,
                   rec, inc_report, outputs)
    return 0


def _print_summary(timing_result, anomalies, account, bottleneck, baseline_sim,
                   rec, inc_report, outputs):
    overall = timing_result["overall"]
    print("=== 推演摘要 ===")
    print("有效警情 %d 起，结构化异常 %d 条；达标 %d，超标 %d（达标率 %.1f%%）"
          % (overall["total"], len(anomalies), overall["on_time"],
             overall["overtime"], (overall["on_time_rate"] or 0) * 100))
    for level, s in timing_result["level_summary"].items():
        print("  等级 %s：%d/%d 达标（%.1f%%），超标 %d 起"
              % (level, s["on_time"], s["total"],
                 (s["on_time_rate"] or 0) * 100, s["overtime"]))
    if account["overtime_incidents"]:
        shares = "，".join(
            "%s %.1f%%" % (seg, v["share"] * 100)
            for seg, v in account["segments"].items()
        )
        print("超标时间占比账目：%s" % shares)
    primaries = [b["primary_segment"] for b in bottleneck if b["primary_segment"]]
    if primaries:
        top = max(set(primaries), key=primaries.count)
        print("瓶颈归因主因（众数段）：%s（%d/%d 起超标警情有劣化主因）"
              % (top, len(primaries), len(bottleneck)))
    print("未完成警情：%s" % (", ".join(baseline_sim["unfinished"]) or "无"))
    best = rec["recommendations"][0]
    print("建议首位：%s（预期达标率 %s，提升 %s，代价 %s）"
          % (best["label"], best["expected_on_time_rate"], best["gain"],
             best["cost_detail"]))
    if inc_report is not None:
        diff = inc_report["diff_report"]
        print("增量重算：受影响警情 %d 起；一致 %d 项，不一致 %d 项；"
              "健康窗口一致 %d/%d"
              % (len(inc_report["affected_incidents"]), diff["items_consistent"],
                 diff["items_inconsistent"], diff["health_windows_consistent"],
                 diff["health_windows_checked"]))
    print("结果文件：")
    for name, path in outputs.items():
        print("  [%s] %s" % (name, path))


def build_parser():
    parser = argparse.ArgumentParser(
        prog="fdsim", description="城市消防接警调度推演内核"
    )
    sub = parser.add_subparsers(dest="command", required=True)
    p_gen = sub.add_parser("generate", help="生成固定种子样本")
    p_gen.add_argument("--out", required=True, help="样本输出目录")
    p_gen.add_argument("--seed", type=int, default=DEFAULT_SEED, help="随机种子")
    p_gen.set_defaults(func=cmd_generate)
    p_run = sub.add_parser("run", help="执行推演")
    p_run.add_argument("--samples", required=True, help="样本目录")
    p_run.add_argument("--policy", required=True, help="策略声明文件")
    p_run.add_argument("--out", required=True, help="结果输出目录")
    p_run.set_defaults(func=cmd_run)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except SimError as exc:
        json.dump(exc.to_dict(), sys.stderr, ensure_ascii=False, indent=2)
        sys.stderr.write("\n")
        return 2
