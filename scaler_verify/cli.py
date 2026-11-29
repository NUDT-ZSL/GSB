"""Command line entry for the autoscaler verification kernel.

Usage:
    python3 -m scaler_verify.cli --samples samples \
        --db snapshots.db --report report.json --summary summary.txt

Reads the fixed-seed sample directory, normalizes the multi-version
declarations, replays scaling decisions tick by tick, runs the
incremental-vs-full comparison when a changed_declarations/ directory is
present, aligns key ticks against human annotations, persists a versioned
SQLite snapshot and emits a structured JSON report plus a text summary.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Dict, List, Optional

from .engine import ReplayResult, replay
from .errors import DeclarationError
from .incremental import compare_results, incremental_recompute
from .metrics import prepare_metrics
from .model import FilledMetric
from .normalize import normalize_dir
from .report import (align_annotations, build_report, load_annotations,
                     render_summary)
from .store import SnapshotStore


def _truncate(filled: Dict[str, List[FilledMetric]], max_tick: Optional[int]
              ) -> Dict[str, List[FilledMetric]]:
    if max_tick is None:
        return filled
    return {svc: [fm for fm in series if fm.tick <= max_tick]
            for svc, series in filled.items()}


def run(args: argparse.Namespace) -> int:
    decl_dir = os.path.join(args.samples, "declarations")
    metrics_path = os.path.join(args.samples, "metrics.json")
    annotations_path = os.path.join(args.samples, "annotations.json")
    changed_dir = os.path.join(args.samples, "changed_declarations")

    try:
        policies = normalize_dir(decl_dir)
    except DeclarationError as exc:
        print(json.dumps(exc.to_dict(), ensure_ascii=False, indent=2),
              file=sys.stderr)
        print("声明归一化失败,未进入推演阶段。", file=sys.stderr)
        return 2

    metric_names = {p.metric_name for p in policies.values()}
    try:
        tick_seconds, filled = prepare_metrics(
            metrics_path, metric_names, sorted(policies))
    except DeclarationError as exc:
        print(json.dumps(exc.to_dict(), ensure_ascii=False, indent=2),
              file=sys.stderr)
        return 2
    filled = _truncate(filled, args.max_ticks)

    store = SnapshotStore(args.db)
    resume_info = None
    if args.resume:
        resumed = store.resume_state()
        if resumed is None:
            print("没有可续算的历史快照,改为全量推演。", file=sys.stderr)
            result = replay(policies, filled)
        else:
            last_tick, state, from_version = resumed
            tail = replay(policies, filled, start_tick=last_tick + 1,
                          state=state)
            previous = store.load_result(from_version)
            result = ReplayResult(
                decisions=previous.decisions + tail.decisions,
                protections=previous.protections + tail.protections,
                final_state=tail.final_state if tail.decisions
                else previous.final_state,
                last_complete_tick=tail.last_complete_tick
                if tail.decisions else previous.last_complete_tick,
            )
            resume_info = {"from_version": from_version,
                           "from_tick": last_tick,
                           "new_decisions": len(tail.decisions)}
    else:
        result = replay(policies, filled)

    base_version = store.save_snapshot(
        result, tick_seconds,
        kind="resumed" if resume_info else "baseline",
        note="baseline" if not resume_info else "resumed")

    comparison = None
    if os.path.isdir(changed_dir) and any(
            f.endswith((".yaml", ".yml")) for f in os.listdir(changed_dir)):
        try:
            new_policies = normalize_dir(changed_dir)
        except DeclarationError as exc:
            print(json.dumps(exc.to_dict(), ensure_ascii=False, indent=2),
                  file=sys.stderr)
            return 2
        inc = incremental_recompute(policies, new_policies, filled, result)
        full_new = replay(new_policies, filled)
        cmp_result = compare_results(inc["result"], full_new)
        comparison = {
            "affected_ticks_per_service": inc["affected"],
            "recomputed_ticks": inc["recomputed_ticks"],
            **cmp_result,
        }
        store.save_snapshot(inc["result"], tick_seconds,
                            comparisons={"incremental_vs_full": comparison},
                            kind="after-change", note="after-change")

    annotations = load_annotations(annotations_path)
    alignment = align_annotations(result, annotations)
    metric_inheritance = [
        {"service": svc, "tick": fm.tick, "value": fm.value,
         "inherited_from": fm.inherited_from, "chain": fm.chain}
        for svc, series in sorted(filled.items())
        for fm in series if fm.inherited
    ]
    report = build_report(
        policies, result, comparison, alignment, base_version,
        store.summary(base_version), resume_info=resume_info,
        metric_inheritance=metric_inheritance)

    with open(args.report, "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)
    summary_text = render_summary(report)
    with open(args.summary, "w", encoding="utf-8") as fh:
        fh.write(summary_text)
    sys.stdout.write(summary_text)
    store.close()
    return 0 if alignment["diff_count"] == 0 else 1


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="scaler_verify",
        description="弹性伸缩核验内核:归一化多版本声明,逐时刻推演,"
                    "库存扣减副本保护,增量/全量比对,SQLite 快照。")
    parser.add_argument("--samples", default="samples",
                        help="固定种子样本目录")
    parser.add_argument("--db", default="snapshots.db",
                        help="SQLite 快照库路径")
    parser.add_argument("--report", default="report.json",
                        help="结构化核验报告 JSON 输出路径")
    parser.add_argument("--summary", default="summary.txt",
                        help="摘要文本输出路径")
    parser.add_argument("--resume", action="store_true",
                        help="从上次快照的最后完整时刻续算")
    parser.add_argument("--max-ticks", type=int, default=None,
                        help="只推演到该逻辑时刻(用于演示续算)")
    return run(parser.parse_args(argv))


if __name__ == "__main__":
    raise SystemExit(main())
