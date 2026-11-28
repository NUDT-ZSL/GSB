"""命令行入口：gen / validate / run / resume（仅标准库）。"""

import argparse
import json
import os
import sys

from . import baseline, errors, generator, model, report, snapshot
from .simulator import Simulator

EXIT_OK = 0
EXIT_CHAIN_INVALID = 2
EXIT_FINGERPRINT = 3
EXIT_INPUT = 4


def _emit(code, message):
    print(errors.format_error(code, message), file=sys.stderr)


def _write_json(path, data):
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)


def _load_validated(chain_path, scenario_path):
    """加载并校验链路与场景；失败时按业务码退出。"""
    try:
        chain_raw = model.load_chain(chain_path)
    except model.ChainInputError as exc:
        _emit(exc.code, exc.message)
        sys.exit(EXIT_INPUT)
    chain, topo, chain_errors = model.validate_chain(chain_raw)
    if chain_errors:
        for item in chain_errors:
            _emit(item["code"], "环节 {}: {}".format(item["node"], item["message"]))
        print(json.dumps({"ok": False, "errors": chain_errors}, ensure_ascii=False, indent=2))
        sys.exit(EXIT_CHAIN_INVALID)
    try:
        scenario = generator.load_scenario(scenario_path)
    except generator.ScenarioInputError as exc:
        _emit(exc.code, exc.message)
        sys.exit(EXIT_INPUT)
    scenario_errors = generator.validate_scenario(scenario, chain)
    if scenario_errors:
        for item in scenario_errors:
            _emit(item["code"], item["message"])
        sys.exit(EXIT_INPUT)
    return chain_raw, chain, topo, scenario


def cmd_gen(args):
    chain = generator.generate_chain(args.seed)
    scenario = generator.generate_scenario(args.seed, args.ticks)
    os.makedirs(args.out, exist_ok=True)
    chain_path = os.path.join(args.out, "chain.json")
    scenario_path = os.path.join(args.out, "scenario.json")
    _write_json(chain_path, chain)
    _write_json(scenario_path, scenario)
    print("已生成链路声明 {} 与场景 {}".format(chain_path, scenario_path))
    return EXIT_OK


def cmd_validate(args):
    try:
        chain_raw = model.load_chain(args.chain)
    except model.ChainInputError as exc:
        _emit(exc.code, exc.message)
        return EXIT_INPUT
    chain, topo, chain_errors = model.validate_chain(chain_raw)
    if chain_errors:
        for item in chain_errors:
            _emit(item["code"], "环节 {}: {}".format(item["node"], item["message"]))
        print(json.dumps({"ok": False, "errors": chain_errors}, ensure_ascii=False, indent=2))
        return EXIT_CHAIN_INVALID
    print(json.dumps({"ok": True, "chain_id": chain["chain_id"], "topo": topo},
                     ensure_ascii=False, indent=2))
    return EXIT_OK


def _run_ticks(sim, scenario, start_tick, trace_fh, snapshot_dir, snapshot_every, fp):
    records = []
    for tick in range(start_tick, scenario["ticks"]):
        tick_records = sim.step(tick)
        records.extend(tick_records)
        for rec in tick_records:
            trace_fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        trace_fh.flush()
        if snapshot_dir and snapshot_every and (tick + 1) % snapshot_every == 0:
            path = os.path.join(snapshot_dir, "snapshot_{:04d}.json".format(tick + 1))
            snapshot.save_snapshot(sim, tick + 1, fp, path)
    return records


def _finish(chain, scenario, gov_records, gov_metrics, out_dir):
    base_records, base_metrics = baseline.run_baseline(chain, scenario)
    with open(os.path.join(out_dir, "baseline_trace.jsonl"), "w", encoding="utf-8") as fh:
        for rec in base_records:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    rep = report.build_report(gov_records, base_records, gov_metrics, base_metrics, chain)
    _write_json(os.path.join(out_dir, "report.json"), rep)
    with open(os.path.join(out_dir, "report.md"), "w", encoding="utf-8") as fh:
        fh.write(report.render_markdown(rep))
    summary = {
        "chain_id": chain["chain_id"],
        "ticks": scenario["ticks"],
        "governed": rep["governed"],
        "baseline": rep["baseline"],
    }
    _write_json(os.path.join(out_dir, "summary.json"), summary)
    return summary


def cmd_run(args):
    chain_raw, chain, _topo, scenario = _load_validated(args.chain, args.scenario)
    fp = snapshot.fingerprint(chain_raw, scenario)
    os.makedirs(args.out, exist_ok=True)
    snapshot_dir = os.path.join(args.out, "snapshots")
    os.makedirs(snapshot_dir, exist_ok=True)
    sim = Simulator(chain, scenario)
    trace_path = os.path.join(args.out, "trace.jsonl")
    with open(trace_path, "w", encoding="utf-8") as trace_fh:
        records = _run_ticks(sim, scenario, 0, trace_fh, snapshot_dir,
                             args.snapshot_every, fp)
    snapshot.save_snapshot(sim, scenario["ticks"], fp,
                           os.path.join(snapshot_dir, "snapshot_final.json"))
    summary = _finish(chain, scenario, records, sim.metrics, args.out)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return EXIT_OK


def cmd_resume(args):
    chain_raw, chain, _topo, scenario = _load_validated(args.chain, args.scenario)
    fp = snapshot.fingerprint(chain_raw, scenario)
    try:
        snap = snapshot.load_snapshot(args.snapshot)
        snapshot.check_fingerprint(snap, fp)
    except snapshot.SnapshotError as exc:
        _emit(exc.code, exc.message)
        return EXIT_FINGERPRINT if exc.code == errors.E_SNAP_FINGERPRINT else EXIT_INPUT
    os.makedirs(args.out, exist_ok=True)
    sim = Simulator.from_snapshot(chain, scenario, snap)
    start_tick = snap["next_tick"]
    if not 0 <= start_tick <= scenario["ticks"]:
        _emit(errors.E_SNAP_CORRUPT,
              "快照 next_tick={} 超出场景推进范围 [0, {}]".format(start_tick, scenario["ticks"]))
        return EXIT_INPUT
    trace_path = os.path.join(args.out, "trace.jsonl")
    with open(trace_path, "w", encoding="utf-8") as trace_fh:
        records = _run_ticks(sim, scenario, start_tick, trace_fh, None, 0, fp)
    summary = _finish(chain, scenario, records, sim.metrics, args.out)
    summary["resumed_from_tick"] = start_tick
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return EXIT_OK


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="pdcguard",
        description="配用电采集链路限流/熔断/降级编排仿真（确定性、可快照续算）")
    sub = parser.add_subparsers(dest="command", required=True)

    p_gen = sub.add_parser("gen", help="生成固定种子的链路声明与场景样本")
    p_gen.add_argument("--seed", type=int, default=42)
    p_gen.add_argument("--ticks", type=int, default=60)
    p_gen.add_argument("--out", default="samples")
    p_gen.set_defaults(func=cmd_gen)

    p_val = sub.add_parser("validate", help="校验链路声明并输出拓扑序")
    p_val.add_argument("--chain", required=True)
    p_val.set_defaults(func=cmd_validate)

    p_run = sub.add_parser("run", help="全量推进并输出轨迹、快照与对比报告")
    p_run.add_argument("--chain", required=True)
    p_run.add_argument("--scenario", required=True)
    p_run.add_argument("--out", default="out")
    p_run.add_argument("--snapshot-every", type=int, default=10)
    p_run.set_defaults(func=cmd_run)

    p_res = sub.add_parser("resume", help="按快照续算（校验声明与参数指纹）")
    p_res.add_argument("--chain", required=True)
    p_res.add_argument("--scenario", required=True)
    p_res.add_argument("--snapshot", required=True)
    p_res.add_argument("--out", default="out_resumed")
    p_res.set_defaults(func=cmd_resume)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
