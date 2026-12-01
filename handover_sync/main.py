"""同步入口：读取样本与数据库路径，输出全局聚合、扣减账目与同步核对报告。

子命令：
  gen          生成固定种子样本（events/batches/offline_windows/append_*）
  full         全量同步：部分聚合 -> 合并 -> 与独立基准逐组比对，结果入库
  incremental  增量同步：仅重建新增/范围变更批次，与全量重算逐组比对
  baseline     运行独立基准脚本逻辑（逐事件去重直算）
  lookup       按批次号回看扣减明细与部分聚合快照版本
"""
import argparse
import json
from pathlib import Path

import baseline
import generator
from engine import (compare_groups, deduction_invariant, full_sync,
                    group_evidence, validate_declarations, validate_events)
from incremental import (expand_affected, incremental_sync,
                         merge_declarations, plan_affected)
from storage import Storage


def load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def load_base_samples(sample_dir):
    root = Path(sample_dir)
    return {
        "events": load_json(root / "events.json"),
        "decls": load_json(root / "batches.json"),
        "offline_windows": load_json(root / "offline_windows.json"),
        "append_events": load_json(root / "append_events.json"),
        "append_decls": load_json(root / "append_batches.json"),
    }


def deduction_summary(deductions):
    by_batch = {}
    for r in deductions:
        slot = by_batch.setdefault(r["batch_id"],
                                   {"count": 0, "quantity": 0, "reasons": set()})
        slot["count"] += 1
        slot["quantity"] += r["quantity"]
        slot["reasons"].add(r["reason"])
    return {str(bid): {"count": s["count"], "quantity": s["quantity"],
                       "reasons": sorted(s["reasons"])}
            for bid, s in sorted(by_batch.items())}


def build_full_report(result, base_agg, offline_windows, events):
    diffs = compare_groups(result.global_agg,
                           {g: v[0] for g, v in base_agg.items()})
    first_mismatch = None
    if diffs:
        d = diffs[0]
        first_mismatch = {"diff": d,
                          "evidence": group_evidence(result, d["site"],
                                                     d["material"])}
    bad_batches = deduction_invariant(result, events)
    return {
        "kind": "full",
        "offline_windows": offline_windows,
        "batches": {
            "accepted": len(result.accepted),
            "rejected": len(result.rejected),
            "rejected_detail": result.rejected,
        },
        "events": {
            "malformed": result.malformed_events,
            "ignored_rejected_batch": result.ignored_events,
            "undeclared": [
                {"batch_id": e["batch_id"], "terminal_id": e["terminal_id"],
                 "event_seq": e["event_seq"], "quantity": e["quantity"]}
                for e in result.undeclared
            ],
        },
        "conflicts": result.conflicts,
        "deductions": {
            "total_count": len(result.deductions),
            "total_quantity": sum(r["quantity"] for r in result.deductions),
            "by_batch": deduction_summary(result.deductions),
            "invariant_violations": bad_batches,
        },
        "global_aggregation": [
            {"site": g[0], "material": g[1],
             "quantity": result.global_agg[g],
             "events": result.global_counts[g]}
            for g in sorted(result.global_agg)
        ],
        "baseline_compare": {
            "groups_compared": len(set(result.global_agg) | set(base_agg)),
            "diff": diffs,
            "first_mismatch": first_mismatch,
            "status": "OK" if not diffs else "MISMATCH",
        },
    }


def print_full_report(report, run_id):
    print(f"== 全量同步完成 (run_id={run_id}) ==")
    b = report["batches"]
    print(f"批次: 受理 {b['accepted']} 拒绝 {b['rejected']}")
    for r in b["rejected_detail"]:
        print(f"  拒绝 批次={r['batch_id']} 错误码={r['error_code']} {r['detail']}")
    ev = report["events"]
    print(f"事件: 缺字段 {len(ev['malformed'])} 未声明 {len(ev['undeclared'])} "
          f"随拒绝批次忽略 {ev['ignored_rejected_batch']}")
    for c in report["conflicts"]:
        print(f"  序号冲突 终端={c['terminal_id']} 序号={c['event_seq']} "
              f"首见批次={c['first_batch_id']} 数量={c['first_quantity']} "
              f"冲突批次={c['conflict_batch_id']} 数量={c['conflict_quantity']}")
    d = report["deductions"]
    print(f"扣减账目: 共 {d['total_count']} 条, 扣减数量合计 {d['total_quantity']}")
    for bid, s in d["by_batch"].items():
        print(f"  批次 {bid}: {s['count']} 条, 扣减 {s['quantity']}, "
              f"依据={','.join(s['reasons'])}")
    print(f"扣减恒等式(范围内到达=部分聚合+扣减)违例批次: "
          f"{d['invariant_violations'] or '无'}")
    print("全局聚合 (站点/物资编码: 数量[事件数]):")
    for row in report["global_aggregation"]:
        print(f"  {row['site']} / {row['material']}: "
              f"{row['quantity']} [{row['events']}]")
    cmp_ = report["baseline_compare"]
    print(f"基准比对: 分组数={cmp_['groups_compared']} "
          f"差异={len(cmp_['diff'])} 状态={cmp_['status']}")


def cmd_gen(args):
    for name in generator.generate(args.samples):
        print(f"已生成 {args.samples}/{name}")


def cmd_full(args):
    samples = load_base_samples(args.samples)
    result = full_sync(samples["events"], samples["decls"])
    base_agg = baseline.compute(samples["events"], samples["decls"])
    report = build_full_report(result, base_agg, samples["offline_windows"],
                               samples["events"])
    storage = Storage(args.db)
    run_id = storage.next_run_id("full")
    accepted_ids = [d["batch_id"] for d in result.accepted]
    storage.replace_deductions(run_id, accepted_ids, result.deductions)
    for bid in accepted_ids:
        storage.save_snapshot(run_id, bid, result.partials.get(bid, {}))
    storage.replace_key_index(None, result.batch_keys)
    storage.save_report(run_id, "full", report)
    storage.close()
    print_full_report(report, run_id)
    print(f"报告与账目已持久化: {args.db}")


def cmd_incremental(args):
    samples = load_base_samples(args.samples)
    all_events = samples["events"] + samples["append_events"]
    merged_decls = merge_declarations(samples["decls"], samples["append_decls"])
    storage = Storage(args.db)
    stored_keys = storage.key_index()
    stored_snapshots = storage.latest_snapshots()
    if not stored_keys:
        storage.close()
        raise SystemExit("数据库中无全量同步状态，请先运行 full 子命令")
    added, changed = plan_affected(samples["decls"], samples["append_decls"])
    accepted, _ = validate_declarations(merged_decls)
    accepted_ids = {d["batch_id"] for d in accepted}
    valid, _ = validate_events(all_events)
    occur = {}
    for e in valid:
        if e["batch_id"] in accepted_ids:
            key = (e["terminal_id"], e["event_seq"])
            occur.setdefault(key, set()).add(e["batch_id"])
    old_decl_map = {d["batch_id"]: d for d in samples["decls"]
                    if d.get("batch_id") is not None}
    new_decl_map = {d["batch_id"]: d for d in accepted}
    first = {k: v[0] for k, v in stored_keys.items()}
    affected = expand_affected((added | changed) & accepted_ids,
                               old_decl_map, new_decl_map, occur, first)
    inc = incremental_sync(all_events, merged_decls, affected,
                           stored_keys, stored_snapshots)
    full = full_sync(all_events, merged_decls, kind="full-recompute")
    diffs = compare_groups(inc["global_agg"], full.global_agg)
    first_mismatch = None
    if diffs:
        d0 = diffs[0]
        first_mismatch = {"diff": d0,
                          "evidence": group_evidence(full, d0["site"],
                                                     d0["material"])}
    run_id = storage.next_run_id("incremental")
    affected_sorted = inc["affected_batches"]
    storage.replace_deductions(run_id, affected_sorted, inc["deductions"])
    for bid in affected_sorted:
        storage.save_snapshot(run_id, bid, inc["partials"].get(bid, {}))
    storage.replace_key_index(affected_sorted, inc["batch_keys"])
    report = {
        "kind": "incremental",
        "batches": {"accepted": len(inc["accepted"]),
                    "rejected": len(inc["rejected"]),
                    "rejected_detail": inc["rejected"]},
        "planned": {"added": sorted(added), "changed": sorted(changed)},
        "affected_batches": affected_sorted,
        "deductions": {
            "total_count": len(inc["deductions"]),
            "total_quantity": sum(r["quantity"] for r in inc["deductions"]),
            "by_batch": deduction_summary(inc["deductions"]),
        },
        "recompute_compare": {
            "groups_compared": len(set(inc["global_agg"]) | set(full.global_agg)),
            "diff": diffs,
            "first_mismatch": first_mismatch,
            "status": "OK" if not diffs else "MISMATCH",
        },
        "global_aggregation": [
            {"site": g[0], "material": g[1], "quantity": inc["global_agg"][g]}
            for g in sorted(inc["global_agg"])
        ],
    }
    storage.save_report(run_id, "incremental", report)
    storage.close()
    print(f"== 增量同步完成 (run_id={run_id}) ==")
    print(f"计划受影响: 新增={report['planned']['added']} "
          f"范围变更={report['planned']['changed']}")
    print(f"实际重建批次: {affected_sorted}")
    d = report["deductions"]
    print(f"重建扣减账目: {d['total_count']} 条, 扣减数量 {d['total_quantity']}")
    for bid, s in d["by_batch"].items():
        print(f"  批次 {bid}: {s['count']} 条, 扣减 {s['quantity']}, "
              f"依据={','.join(s['reasons'])}")
    cmp_ = report["recompute_compare"]
    print(f"与全量重算比对: 分组数={cmp_['groups_compared']} "
          f"差异={len(cmp_['diff'])} 状态={cmp_['status']}")
    if first_mismatch:
        print(f"  首个不一致分组: {first_mismatch['diff']}")
    print(f"报告与账目已持久化: {args.db}")


def cmd_baseline(args):
    events, decls = baseline.load_samples(args.samples, args.with_append)
    agg = baseline.compute(events, decls)
    total = 0
    print("独立基准（逐事件去重直算，忽略终端批次结构）")
    for (site, material), (qty, cnt) in sorted(agg.items()):
        total += qty
        print(f"  {site} / {material}: 数量={qty} 事件数={cnt}")
    print(f"  合计: 数量={total} 分组数={len(agg)}")


def cmd_lookup(args):
    storage = Storage(args.db)
    print(f"== 批次 {args.batch} 回看 ==")
    rows = storage.deductions_for_batch(args.batch,
                                        current_only=not args.history)
    print(f"扣减明细 ({'全部版本' if args.history else '当前版本'}):")
    for r in rows:
        flag = " [序号冲突]" if r["conflict"] else ""
        print(f"  键=({r['terminal_id']},{r['event_seq']}) "
              f"{r['site']}/{r['material']} 扣减={r['quantity']} "
              f"依据={r['reason']} 首见批次={r['first_batch_id']}"
              f" run={r['run_id']} current={r['current']}{flag}")
    versions = storage.snapshot_versions(args.batch)
    print(f"快照版本: {versions}")
    version, cells = storage.snapshot_at(args.batch, args.version)
    print(f"快照内容 (版本 {version}):")
    for (site, material), (qty, cnt) in sorted(cells.items()):
        print(f"  {site} / {material}: 数量和={qty} 事件数={cnt}")
    storage.close()


def main():
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--samples", default="samples", help="样本目录")
    parser.add_argument("--db", default="sync.db", help="SQLite 数据库路径")
    sub = parser.add_subparsers(dest="cmd")
    sub.add_parser("gen")
    sub.add_parser("full")
    sub.add_parser("incremental")
    p_base = sub.add_parser("baseline")
    p_base.add_argument("--with-append", action="store_true")
    p_lookup = sub.add_parser("lookup")
    p_lookup.add_argument("--batch", type=int, required=True)
    p_lookup.add_argument("--version", type=int, default=None)
    p_lookup.add_argument("--history", action="store_true")
    args = parser.parse_args()
    if args.cmd in (None, "gen"):
        cmd_gen(args)
        if args.cmd is None:
            args.cmd = "full"
            cmd_full(args)
    elif args.cmd == "full":
        cmd_full(args)
    elif args.cmd == "incremental":
        cmd_incremental(args)
    elif args.cmd == "baseline":
        cmd_baseline(args)
    elif args.cmd == "lookup":
        cmd_lookup(args)


if __name__ == "__main__":
    main()
