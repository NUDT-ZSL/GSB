"""Group-commit adjudication kernel runner: samples, edge cases, acceptance."""

import argparse
import json
import os
import sys
from dataclasses import asdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from groupcommit import model, samples
from groupcommit.baseline import run_baseline
from groupcommit.engine import run_group_commit
from groupcommit.generator import FsyncModel
from groupcommit.ledger import Ledger
from groupcommit.stats import distribution
from groupcommit.verify import verify_run


def execute(spec):
    """Run group commit + baseline on one sample spec; return report dict."""
    fsync = FsyncModel(spec["seed"])
    result = run_group_commit(
        spec["requests"], spec["window"], spec["max_batch"],
        spec["max_retries"], fsync.batch_duration, spec["fail_plan"])

    base_fsync = FsyncModel(spec["seed"] + 1)
    baseline = run_baseline(spec["requests"], base_fsync.txn_duration)

    group_lat = [f["latency"] for f in result.finals.values()
                 if f["status"] == model.ST_ACKED]
    base_lat = [a["latency"] for a in baseline["acks"].values()
                if a["status"] == model.ST_ACKED]
    acked_durable = sum(1 for f in result.finals.values()
                        if f["status"] == model.ST_ACKED)

    checks, passed = verify_run(result, baseline)
    report = {
        "sample": spec["name"],
        "note": spec.get("note", ""),
        "config": {"window": spec["window"], "max_batch": spec["max_batch"],
                   "max_retries": spec["max_retries"], "seed": spec["seed"]},
        "codes": result.codes,
        "queue": result.queue_entries,
        "batches": [asdict(b) for b in result.batches],
        "txn_finals": [result.finals[k] for k in sorted(result.finals)],
        "failure_events": [asdict(e) for e in result.failure_events],
        "abandoned": sorted(t for t, f in result.finals.items()
                            if f["status"] == model.ST_ABANDONED),
        "latency": {"group_commit": distribution(group_lat),
                    "baseline_per_txn": distribution(base_lat)},
        "fsync": {
            "group_commit_attempts": result.fsync_attempts,
            "baseline_count": baseline["fsync_count"],
            "group_per_txn": (round(result.fsync_attempts / acked_durable, 4)
                              if acked_durable else 0),
            "baseline_per_txn": 1.0,
        },
        "verification": {"checks": [{"name": n, "ok": ok, "detail": d}
                                    for n, ok, d in checks],
                         "passed": passed},
    }
    return report, result, baseline


def run_edge_cases():
    rows = []
    for spec in samples.edge_cases():
        report, result, _ = execute(spec)
        got = result.codes
        ok = spec["expect"] in got
        processed = len(result.finals)
        total = len(spec["requests"])
        if spec["expect"] == model.INVALID_CONFIG:
            ok = ok and processed == 0  # rejected: nothing silently dropped
        else:
            ok = ok and processed == total  # every txn gets a final state
        rows.append({
            "case": spec["name"],
            "expected_code": spec["expect"],
            "codes": got,
            "finalized_txns": f"{processed}/{total}",
            "conclusion": spec["conclusion"],
            "ok": ok,
        })
    return rows


def main():
    ap = argparse.ArgumentParser()
    here = os.path.dirname(os.path.abspath(__file__))
    ap.add_argument("--out", default=os.path.join(here, "output"))
    ap.add_argument("--db", default=None)
    ap.add_argument("--txn", type=int, default=None)
    args = ap.parse_args()

    os.makedirs(args.out, exist_ok=True)
    db_path = args.db or os.path.join(args.out, "ledger.db")

    if args.txn is not None:
        ledger = Ledger(db_path)
        rec = ledger.query_txn(args.txn)
        if rec:
            print(json.dumps(rec, ensure_ascii=False, indent=2, default=str))
        else:
            print(f"txn {args.txn} not found in {db_path}")
        ledger.close()
        return 0

    reports = {}
    main_result = None
    for make in samples.ALL_SAMPLES:
        spec = make()
        report, result, _ = execute(spec)
        reports[spec["name"]] = report
        if spec["name"] == "main":
            main_result = result
        path = os.path.join(args.out, f"report_{spec['name']}.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=2)

    # Persist main-sample ledger, rebuild, compare field by field (req. 6).
    ledger = Ledger(db_path)
    ledger.rebuild()
    ledger.load(main_result)
    dump_first = ledger.dump()
    ledger.rebuild()
    ledger.load(main_result)
    dump_second = ledger.dump()
    ledger_deterministic = dump_first == dump_second
    ledger.close()

    # Rerun the whole main sample from scratch: report must be identical.
    report_again, _, _ = execute(samples.main_sample())
    rerun_identical = (json.dumps(reports["main"], sort_keys=True)
                       == json.dumps(report_again, sort_keys=True))

    edges = run_edge_cases()
    edge_path = os.path.join(args.out, "edge_cases.json")
    with open(edge_path, "w", encoding="utf-8") as fh:
        json.dump(edges, fh, ensure_ascii=False, indent=2)

    print("=== 组提交裁决内核运行摘要 ===")
    for name, rep in reports.items():
        lat_g = rep["latency"]["group_commit"]
        lat_b = rep["latency"]["baseline_per_txn"]
        fs = rep["fsync"]
        print(f"[{name}] codes={rep['codes']}")
        print(f"  fsync: group={fs['group_commit_attempts']} "
              f"baseline={fs['baseline_count']} "
              f"per_txn={fs['group_per_txn']} vs {fs['baseline_per_txn']}")
        print(f"  延迟 p50/p90/p99: group={lat_g['p50']}/{lat_g['p90']}/"
              f"{lat_g['p99']} baseline={lat_b['p50']}/{lat_b['p90']}/"
              f"{lat_b['p99']}")
        print(f"  验收: {'PASS' if rep['verification']['passed'] else 'FAIL'}")
        for c in rep["verification"]["checks"]:
            mark = "ok" if c["ok"] else "XX"
            print(f"    [{mark}] {c['name']}: {c['detail']}")
    print(f"账本重逐字段一致: {ledger_deterministic}")
    print(f"主样本重跑报告一致: {rerun_identical}")
    print("=== 异常配置业务码 ===")
    for e in edges:
        print(f"  [{'ok' if e['ok'] else 'XX'}] {e['case']}: {e['codes']} "
              f"finalized={e['finalized_txns']} -- {e['conclusion']}")
    all_ok = (all(r["verification"]["passed"] for r in reports.values())
              and ledger_deterministic and rerun_identical
              and all(e["ok"] for e in edges))
    print(f"=== 总体验收: {'PASS' if all_ok else 'FAIL'} ===")
    print(f"输出目录: {args.out}  账本: {db_path}")
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
