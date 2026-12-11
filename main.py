"""配置传播调度 CLI。

子命令：
  generate  生成输入文件（发布事件序列/快照/订阅者清单/回执流）
  run       整批传播推进一次，产出差异、进度、视图摘要等保留结果
  verify    按完整发布序列独立复算并与保留结果逐项比对（零误差验收）
  review    值班员按终端回看本轮差异、确认版本、滞后与无效回执、墓碑冲突
  bench     性能与规模基准（耗时/峰值内存/增幅/保留结果上限）
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from config_sync import bench as bench_mod
from config_sync.engine import CATEGORY_LABELS, Engine, peak_rss_mib
from config_sync.generator import generate
from config_sync.model import load_inputs
from config_sync.verifier import Verifier


def cmd_generate(args):
    stats = generate(args.out, num_events=args.events, num_keys=args.keys,
                     num_subs=args.subs, num_versions=args.versions,
                     seed=args.seed)
    print(f"已生成输入: {args.out} {stats}")


def cmd_run(args):
    t0 = time.perf_counter()
    inputs = load_inputs(args.input)
    engine = Engine(inputs)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    diff_entries_total = 0
    with (out / "diffs.jsonl").open("w", encoding="utf-8") as fh:
        def sink(sid, entries):
            nonlocal diff_entries_total
            diff_entries_total += len(entries)
            fh.write(json.dumps({"subscriber": sid, "entries": entries},
                                ensure_ascii=False) + "\n")
        engine.run_batch(inputs.acks, diff_sink=sink)

    (out / "progress.json").write_text(json.dumps({
        "latest_version": engine.latest,
        "confirmed": engine.confirmed,
        "pull_base": engine.pull_base,
        "unconverged": engine.unconverged,
        "unconverged_series": engine.unconverged_series,
        "stale_ack_count": engine.stale_ack_count,
        "progress_count": engine.progress_count,
    }, ensure_ascii=False), encoding="utf-8")

    with (out / "invalid_acks.jsonl").open("w", encoding="utf-8") as fh:
        for rec in engine.invalid_acks:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")

    (out / "view_digests.json").write_text(
        json.dumps(engine.view_digests, ensure_ascii=False), encoding="utf-8")
    (out / "diff_summaries.json").write_text(
        json.dumps(engine.diff_summaries, ensure_ascii=False), encoding="utf-8")

    summary = {
        "events": len(inputs.events),
        "keys": len(engine.all_keys),
        "subscribers": len(inputs.subscribers),
        "acks": len(inputs.acks),
        "latest_version": engine.latest,
        "diff_entries": diff_entries_total,
        "invalid_acks": len(engine.invalid_acks),
        "stale_acks": engine.stale_ack_count,
        "progress_count": engine.progress_count,
        "unconverged_count": len(engine.unconverged),
        "timings": engine.timings,
        "wall_total_sec": round(time.perf_counter() - t0, 6),
        "peak_rss_mib": round(peak_rss_mib(), 3),
    }
    (out / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"推进完成: 版本 1..{engine.latest}, 订阅者 {len(inputs.subscribers)}, "
          f"差异条目 {diff_entries_total}, 无效回执 {len(engine.invalid_acks)}, "
          f"未收敛 {len(engine.unconverged)}, "
          f"耗时 {summary['wall_total_sec']}s, 峰值RSS {summary['peak_rss_mib']} MiB")


def cmd_verify(args):
    inputs = load_inputs(args.input)
    engine = Engine(inputs)
    engine.run_batch(inputs.acks)
    verifier = Verifier(inputs)
    report = verifier.compare(engine)

    results = Path(args.results)
    confirmed, position, invalid, _, _ = verifier.expected_progress()

    # 保留的逐订阅者差异与独立复算逐键比对
    retained_diff_mismatch = 0
    retained_diff_entries = 0
    with (results / "diffs.jsonl").open(encoding="utf-8") as fh:
        for line in fh:
            doc = json.loads(line)
            expected = verifier.expected_diff(position[doc["subscriber"]])
            retained_diff_entries += len(doc["entries"])
            if doc["entries"] != expected:
                retained_diff_mismatch += 1
    report["retained_diff_mismatch"] = retained_diff_mismatch
    report["retained_diff_entries"] = retained_diff_entries

    progress = json.loads((results / "progress.json").read_text(encoding="utf-8"))
    report["retained_confirmed_mismatch"] = sum(
        1 for sid in confirmed
        if progress["confirmed"].get(sid) != confirmed[sid])
    expected_unconverged = {sid: verifier.latest - c
                            for sid, c in confirmed.items()
                            if c < verifier.latest}
    report["retained_unconverged_mismatch"] = sum(
        1 for sid in set(expected_unconverged) | set(progress["unconverged"])
        if expected_unconverged.get(sid) != progress["unconverged"].get(sid))

    retained_invalid = []
    with (results / "invalid_acks.jsonl").open(encoding="utf-8") as fh:
        for line in fh:
            retained_invalid.append(json.loads(line))
    report["retained_invalid_mismatch"] = 0 if retained_invalid == invalid else 1

    digests = json.loads((results / "view_digests.json").read_text(encoding="utf-8"))
    digest_cache = {}
    view_mismatch = 0
    for sid, c in confirmed.items():
        if c not in digest_cache:
            digest_cache[c] = verifier.expected_view_digest(c)
        if digests.get(sid) != digest_cache[c]:
            view_mismatch += 1
    report["retained_view_digest_mismatch"] = view_mismatch

    report["total_mismatch"] += (retained_diff_mismatch
                                 + report["retained_confirmed_mismatch"]
                                 + report["retained_unconverged_mismatch"]
                                 + report["retained_invalid_mismatch"]
                                 + view_mismatch)
    print(f"复算比对: 差异条目 {retained_diff_entries}, "
          f"不一致总计 {report['total_mismatch']}")
    print(json.dumps(report, ensure_ascii=False))


def cmd_review(args):
    inputs = load_inputs(args.input)
    engine = Engine(inputs)
    engine.run_batch(inputs.acks)
    info = engine.review(args.subscriber)

    consistent = None
    if args.results:
        retained = None
        with (Path(args.results) / "diffs.jsonl").open(encoding="utf-8") as fh:
            for line in fh:
                doc = json.loads(line)
                if doc["subscriber"] == args.subscriber:
                    retained = doc["entries"]
                    break
        consistent = (retained == info["diff_entries"])

    print(f"终端 {info['subscriber']}: 确认版本 {info['confirmed_version']} / "
          f"最新 {info['latest_version']}, 滞后 {info['lag_versions']} 版, "
          f"本轮拉取起点 {info['pull_base']}")
    cats = {}
    for e in info["diff_entries"]:
        cats[e["category"]] = cats.get(e["category"], 0) + 1
    cat_text = ", ".join(f"{CATEGORY_LABELS[k]} {v}" for k, v in sorted(cats.items()))
    print(f"本轮差异键 {len(info['diff_entries'])} 个（{cat_text or '无'}）")
    for e in info["diff_entries"][: args.limit]:
        print(f"  {e['key']}: {CATEGORY_LABELS[e['category']]}"
              f" -> {e['value']} (v{e['version']}, t{e['ltime']})")
    if len(info["diff_entries"]) > args.limit:
        print(f"  ... 其余 {len(info['diff_entries']) - args.limit} 条略")
    print(f"无效回执 {len(info['invalid_acks'])} 条, "
          f"墓碑冲突 {len(info['tombstone_conflicts'])} 条")
    for t in info["tombstone_conflicts"][: args.limit]:
        print(f"  墓碑冲突 {t['key']}: 删除于 v{t['deleted_version']}"
              f"(t{t['deleted_ltime']}), 重见于 v{t['rewritten_version']}"
              f"(t{t['rewritten_ltime']}) -> {t['value']}")
    if consistent is not None:
        print(f"与保留结果一致性: {'一致' if consistent else '不一致'}")
        if not consistent:
            sys.exit(1)


def cmd_bench(args):
    report = bench_mod.run_bench(Path(__file__).resolve(), args.work, seed=args.seed)
    large = report["large"]
    print(f"小规模: 单轮差异 {report['small']['diff_round_sec']}s, "
          f"峰值RSS {report['small']['peak_rss_mib']} MiB")
    print(f"大规模: 端到端 {large['engine_total_sec']}s, "
          f"单轮差异 {large['diff_round_sec']}s, "
          f"峰值RSS {large['peak_rss_mib']} MiB, "
          f"保留结果 {large['retained_mib']} MiB")
    print(f"增幅: 差异耗时 x{report['diff_time_ratio']}, 峰值RSS x{report['rss_ratio']}")
    print(f"检查: {json.dumps(report['checks'], ensure_ascii=False)}")
    print(f"总体: {'通过' if report['all_passed'] else '未通过'}")
    if not report["all_passed"]:
        sys.exit(1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("generate")
    p.add_argument("--out", required=True)
    p.add_argument("--events", type=int, default=300_000)
    p.add_argument("--keys", type=int, default=5000)
    p.add_argument("--subs", type=int, default=800)
    p.add_argument("--versions", type=int, default=5000)
    p.add_argument("--seed", type=int, default=7)
    p.set_defaults(func=cmd_generate)

    p = sub.add_parser("run")
    p.add_argument("--input", required=True)
    p.add_argument("--out", required=True)
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("verify")
    p.add_argument("--input", required=True)
    p.add_argument("--results", required=True)
    p.set_defaults(func=cmd_verify)

    p = sub.add_parser("review")
    p.add_argument("--input", required=True)
    p.add_argument("--subscriber", required=True)
    p.add_argument("--results", default=None)
    p.add_argument("--limit", type=int, default=20)
    p.set_defaults(func=cmd_review)

    p = sub.add_parser("bench")
    p.add_argument("--work", required=True)
    p.add_argument("--seed", type=int, default=7)
    p.set_defaults(func=cmd_bench)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
