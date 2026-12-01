"""命令行入口：sites / recover / ledger / compare 四个独立动作。"""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .compare import build_compare_payload, load_samples_by_key
from .jsonio import dump_json, load_json, write_jsonl
from .ledger import diff_pair, load_ledger, verify_ledger_against_plan
from .planner import build_plan, plan_rows_csv, replay_summary_for_resume
from .recovery import analyze_late_arrivals, derive_recovery
from .report import render_compare_report, render_recovery_report

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATA_DIR = PROJECT_ROOT / "data"
DEFAULT_OUT_DIR = PROJECT_ROOT / "out"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="rowing-kernel",
        description="赛艇终端训练抢占恢复内核：位点解析 / 恢复推导 / 账本核验 / 续训比对（纯标准库）",
    )
    parser.add_argument("--version", action="version", version=f"rowing-kernel {__version__}")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR, help="数据目录（默认项目内 data/）")
    common.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR, help="产物输出目录（默认项目内 out/）")

    sub = parser.add_subparsers(dest="action", required=True)

    p_sites = sub.add_parser(
        "sites", aliases=["resolve-sites", "位点解析"], parents=[common],
        help="动作1：展开全局步/微批消费位点清单",
    )
    p_sites.add_argument("--index", choices=["pre", "post"], default="pre",
                         help="使用抢占前索引(pre)还是补传后索引(post)，默认 pre")
    p_sites.add_argument("--index-path", type=Path, default=None, help="自定义分片索引路径（优先于 --index）")
    p_sites.set_defaults(handler=cmd_sites)

    p_recover = sub.add_parser(
        "recover", aliases=["derive-recovery", "恢复推导"], parents=[common],
        help="动作2+7：推导安全续训下界、晚到回填与运维恢复报告",
    )
    p_recover.add_argument("--event", type=str, default="preemption_events.json",
                           help="events/ 下的抢占事件文件名或绝对路径")
    p_recover.set_defaults(handler=cmd_recover)

    p_ledger = sub.add_parser(
        "ledger", aliases=["verify-ledger", "账本核验"], parents=[common],
        help="动作4：重启前后账本差集与重叠/缺失定位",
    )
    p_ledger.add_argument("--pair", type=str, default=None, help="只核验 manifest 中的某个比对项")
    p_ledger.add_argument("--manifest", type=str, default="ledger_manifest.json",
                          help="ledger/ 下的账本清单文件名或绝对路径")
    p_ledger.set_defaults(handler=cmd_ledger)

    p_compare = sub.add_parser(
        "compare", aliases=["compare-resume", "续训比对"], parents=[common],
        help="动作8：安全位点后续训段与未中断基线逐键比对",
    )
    p_compare.add_argument("--event", type=str, default="preemption_events.json",
                           help="events/ 下的抢占事件文件名或绝对路径")
    p_compare.set_defaults(handler=cmd_compare)

    return parser


def _resolve_data_file(data_dir: Path, relative: str, subdir: str) -> Path:
    candidate = Path(relative)
    if candidate.is_absolute():
        return candidate
    return data_dir / subdir / relative


def load_context(data_dir: Path) -> dict[str, Any]:
    config = load_json(data_dir / "config" / "sampling_config.json")
    pre_index = load_json(data_dir / "index" / "shard_index_pre.json")
    post_index = load_json(data_dir / "index" / "shard_index_post.json")
    events_doc = load_json(data_dir / "events" / "preemption_events.json")
    events = events_doc.get("events", events_doc if isinstance(events_doc, list) else [])
    samples_by_key = load_samples_by_key(data_dir)
    return {
        "config": config,
        "pre_index": pre_index,
        "post_index": post_index,
        "events": events,
        "samples_by_key": samples_by_key,
    }


def _write_sites_artifacts(plan, out_dir: Path, index_label: str) -> tuple[Path, Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    first_payload = plan.to_dict()
    second_plan = build_plan(plan.config, _index_from_plan(plan), index_source=plan.index_source)
    repeat_hash = second_plan.sequence_fingerprint
    stable = repeat_hash == plan.sequence_fingerprint
    first_payload["determinism"] = {
        "repeat_expansion_sequence_fingerprint": repeat_hash,
        "stable_across_repeated_parsing": stable,
    }
    sites_path = dump_json(out_dir / "sites.json", first_payload)

    csv_path = out_dir / "sites.csv"
    rows = plan_rows_csv(plan)
    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)

    assignment_path = dump_json(
        out_dir / "rank_assignment.json",
        {
            "schema": "rowing-kernel/rank-assignment/v1",
            "index_source": index_label,
            "config": plan.config.to_dict(),
            "ranks": [plan.ranks[rank].assignment_dict() for rank in sorted(plan.ranks)],
        },
    )
    return sites_path, csv_path, assignment_path


def _index_from_plan(plan):
    # 重复解析校验只需要键序列；重建一个最小索引对象。
    shards = []
    for rank in sorted(plan.ranks):
        for span in plan.ranks[rank].spans:
            rank_plan = plan.ranks[rank]
            keys = rank_plan.pool_keys[span.stream_start:span.stream_end]
            shards.append({"shard_id": span.shard_id, "keys": keys})
    return {"shards": shards}


def cmd_sites(args: argparse.Namespace) -> int:
    ctx = load_context(args.data_dir)
    if args.index_path is not None:
        index = load_json(args.index_path)
        index_label = str(args.index_path)
    elif args.index == "post":
        index = ctx["post_index"]
        index_label = "data/index/shard_index_post.json"
    else:
        index = ctx["pre_index"]
        index_label = "data/index/shard_index_pre.json"

    plan = build_plan(ctx["config"], index, index_source=index_label)
    sites_path, csv_path, assignment_path = _write_sites_artifacts(plan, args.out_dir, index_label)

    print("【位点解析 sites】")
    print(f"  索引: {index_label}")
    print(
        f"  配置: B={plan.config.micro_batch_size} 微批/ rank, "
        f"G={plan.config.grad_accum_steps} 微批/全局步, R={plan.config.world_size} rank, "
        f"seed={plan.config.seed} shuffle={plan.config.shuffle}"
    )
    print(f"  全局步数/ rank: {plan.global_step_count}；微批数/ rank: {plan.total_microbatches_per_rank}；"
          f"消费键总数: {len(plan.all_key_sites())}")
    print(f"  序列指纹: {plan.sequence_fingerprint[:24]}…")
    print(f"  重复解析一致: {plan.sequence_fingerprint == build_plan(plan.config, index, index_source=index_label).sequence_fingerprint}")
    for rank in sorted(plan.ranks):
        rp = plan.ranks[rank]
        print(f"  rank {rank}: 分片 {rp.shard_ids} -> 流长度 {rp.pool_length} 键, "
              f"{rp.step_count} 步 × {plan.config.grad_accum_steps} 微批")
    print(f"  产物: {sites_path}")
    print(f"        {csv_path}")
    print(f"        {assignment_path}")
    return 0


def _load_event(args: argparse.Namespace, data_dir: Path) -> dict[str, Any]:
    path = _resolve_data_file(data_dir, args.event, "events")
    doc = load_json(path)
    if isinstance(doc, dict) and "events" in doc:
        events = doc["events"]
    else:
        events = doc if isinstance(doc, list) else [doc]
    if not events:
        raise SystemExit(f"抢占事件文件 {path} 中没有事件")
    return events[0]


def _ledger_summary(data_dir: Path, plan, *, only_pair: str | None = None) -> dict[str, Any]:
    manifest_path = _resolve_data_file(data_dir, "ledger_manifest.json", "ledger")
    manifest = load_json(manifest_path)
    results: dict[str, Any] = {}
    comparisons = manifest.get("comparisons", [])
    for spec in comparisons:
        name = spec["name"]
        if only_pair and name != only_pair:
            continue
        ledgers = manifest["ledgers"]
        before = load_ledger(data_dir / "ledger" / ledgers[spec["before"]]["file"])
        after = load_ledger(data_dir / "ledger" / ledgers[spec["after"]]["file"])

        universe: set[str] | None = None
        universe_kind = spec.get("universe", "canonical_plan")
        if universe_kind == "canonical_plan":
            universe = set(plan.key_site_index())
        elif universe_kind == "late_arrivals":
            ctx = load_context(data_dir)
            late = analyze_late_arrivals(
                ctx["pre_index"], ctx["post_index"], ctx["samples_by_key"], ctx["config"]
            )
            universe = set(late["skipped_retransmission_keys"])
        elif universe_kind == "none":
            universe = None

        diff = diff_pair(before, after, universe=universe)
        expectation = spec.get("expect", {})
        expectation_pass = _evaluate_expectation(expectation, diff, spec)

        coordinate_checks: dict[str, Any] = {}
        if universe_kind == "canonical_plan":
            for role, records in (("before", before), ("after", after)):
                coordinate_checks[role] = verify_ledger_against_plan(
                    records, plan, check_sequence=False
                )

        first_divergence = None
        if diff["first_overlap"] is not None:
            first_divergence = {
                "key": diff["first_overlap"]["key"],
                "coordinate": diff["first_overlap"]["after"],
            }
        covered = {record.key for record in before} | {record.key for record in after}
        first_missing = None
        if universe is not None and diff["missing_keys_in_universe"]:
            from .ledger import first_missing_in_plan

            first_missing = first_missing_in_plan(plan, covered)

        results[name] = {
            "spec": {
                "before": spec["before"],
                "after": spec["after"],
                "universe": universe_kind,
                "expect": expectation,
            },
            "counts": {
                "before_records": diff["before_record_count"],
                "after_records": diff["after_record_count"],
                "overlap_keys": diff["overlap_key_count"],
                "before_only_keys": diff["before_only_key_count"],
                "after_only_keys": diff["after_only_key_count"],
                "missing_keys": len(diff["missing_keys_in_universe"]),
                "extra_keys": len(diff["extra_keys_outside_universe"]),
            },
            "no_duplication": diff["no_duplication"],
            "no_omission": diff["no_omission"],
            "first_overlap": diff["first_overlap"],
            "first_divergence": first_divergence,
            "first_missing": first_missing,
            "overlap_entries_preview": diff["overlap_entries"][:10],
            "missing_keys_preview": diff["missing_keys_in_universe"][:20],
            "extra_keys": diff["extra_keys_outside_universe"],
            "within_ledger_duplicate_keys": diff["within_ledger_duplicate_keys"],
            "coordinate_checks": {
                role: {
                    "record_count": check["record_count"],
                    "mismatch_count": check["mismatch_count"],
                    "mismatches": check["mismatches"][:5],
                }
                for role, check in coordinate_checks.items()
            },
            "expectation_pass": expectation_pass,
        }
    return {"manifest": str(manifest_path), "comparisons": results}


def _evaluate_expectation(expectation: dict[str, Any], diff: dict[str, Any], spec: dict[str, Any]) -> bool:
    kind = expectation.get("kind", "any")
    if kind == "disjoint_cover":
        return diff["no_duplication"] and diff["no_omission"]
    if kind == "has_overlap":
        if diff["overlap_key_count"] <= 0:
            return False
        wanted = expectation.get("first_overlap_at")
        if wanted and diff["first_overlap"]:
            coord = diff["first_overlap"]["after"]
            for field_name, expected_value in wanted.items():
                if coord.get(field_name) != expected_value:
                    return False
        return True
    if kind == "disjoint_new_keys":
        return diff["overlap_key_count"] == 0
    return True


def cmd_recover(args: argparse.Namespace) -> int:
    ctx = load_context(args.data_dir)
    event = _load_event(args, args.data_dir)
    plan = build_plan(ctx["config"], ctx["pre_index"], index_source="data/index/shard_index_pre.json")
    derivation = derive_recovery(event, plan)
    replay = replay_summary_for_resume(plan, derivation.done_mb_ordinal)

    ledger_summary = _ledger_summary(args.data_dir, plan)
    consumed_keys: set[str] = set()
    manifest = load_json(_resolve_data_file(args.data_dir, "ledger_manifest.json", "ledger"))
    ledgers = manifest["ledgers"]
    for role in ("preempted", "resume_safe"):
        for record in load_ledger(args.data_dir / "ledger" / ledgers[role]["file"]):
            consumed_keys.add(record.key)

    late = analyze_late_arrivals(
        ctx["pre_index"],
        ctx["post_index"],
        ctx["samples_by_key"],
        ctx["config"],
        consumed_keys=consumed_keys,
    )
    compare_payload = build_compare_payload(args.data_dir, ctx["config"], plan, derivation)

    summary_for_report = {
        "comparisons": {
            name: {
                "overlap_key_count": result["counts"]["overlap_keys"],
                "missing_count": result["counts"]["missing_keys"],
                "no_duplication": result["no_duplication"],
                "no_omission": result["no_omission"],
                "first_divergence": result["first_divergence"],
            }
            for name, result in ledger_summary["comparisons"].items()
        }
    }
    risks = [
        "粗粒度检查点只对齐到已提交优化器步边界；若从全局步 "
        f"{derivation.committed_updates} 重新开始，会重复消费步 {derivation.resume_global_step} "
        f"内已完成的 {derivation.completed_microbatches_in_step} 个微批（见 naive_coarse_restart 首个重叠）。",
        "本内核保证样本键消费账本的 exactly-once；若训练运行时未在微批粒度持久化梯度累加器，"
        "需由调度层对未完成累积窗做重算或微批级检查点，避免优化器梯度口径漂移。",
        f"晚到补传涉及分片 {', '.join(late['affected_shard_ids']) or '无'}，其采集时间早于分片原有范围；"
        "回填前相关桨频判定窗口缺样本或漏判，回填后必须重算窗口指标与异常标签。",
        "打乱重放依赖主种子、rank 流派生与固定 Fisher-Yates 顺序；恢复必须使用同一 sampling_config 与同一内核版本。",
        "恢复前应交叉核对抢占事件 completed_microbatches 与账本高水位；二者不一致时以账本位点为准并人工介入。",
        "数据并行 rank 分片归属以配置为准；分片索引版本变化会改变偏移映射，恢复时核对 sites.json 的 index_fingerprint。",
    ]

    report_data = {
        "schema": "rowing-kernel/recovery-report/v1",
        "config": ctx["config"],
        "recovery": derivation.to_dict(),
        "replay_summary": replay,
        "late_arrivals": late,
        "ledger_summary": summary_for_report,
        "compare_summary": {
            "sequence_matches": compare_payload["sequence_matches"],
            "set_diff": {
                "intersection": compare_payload["set_diff"]["intersection"],
                "resume_only": compare_payload["set_diff"]["resume_only"],
                "baseline_only": compare_payload["set_diff"]["baseline_only"],
            },
            "metrics": {"fingerprint_match": compare_payload["metrics"]["fingerprint_match"]},
        },
        "rank_assignment": [plan.ranks[rank].assignment_dict() for rank in sorted(plan.ranks)],
        "risks": risks,
    }

    args.out_dir.mkdir(parents=True, exist_ok=True)
    json_path = dump_json(args.out_dir / "recovery_report.json", report_data)
    replay_path = dump_json(args.out_dir / "replay_summary.json", replay)
    md_path = args.out_dir / "recovery_report.md"
    md_path.write_text(render_recovery_report(report_data), encoding="utf-8")

    print("【恢复推导 recover】")
    print(f"  事件: {derivation.event_id} @ {derivation.occurred_at}")
    print(f"  已提交优化器更新: {derivation.committed_updates}；抢占所在累积步: {derivation.active_global_step}")
    print(f"  => 恢复全局步: {derivation.resume_global_step}（0-based）")
    print(f"  => 微批下界(步内): {derivation.resume_mb_index_in_step}，序数下界: {derivation.done_mb_ordinal}")
    for rank_text, bound in derivation.per_rank_lower_bound.items():
        cursor = bound["lower_bound_cursor"]
        first = bound["first_consumed_key"]
        print(f"  rank {rank_text}: 下界 {cursor['shard_id']}#{cursor['shard_offset']} "
              f"(stream@{cursor['stream_offset']})，首键 {first['key']}")
    print(f"  晚到补传: {late['total_added_keys']} 键 / 分片 {late['affected_shard_ids']}，"
          f"需回填 {late['backfill_shard_ids']}")
    print(f"  报告: {md_path}")
    print(f"        {json_path}")
    print(f"  重放摘要: {replay_path}")
    return 0


def cmd_ledger(args: argparse.Namespace) -> int:
    ctx = load_context(args.data_dir)
    plan = build_plan(ctx["config"], ctx["pre_index"], index_source="data/index/shard_index_pre.json")
    if args.pair is not None:
        manifest_path = _resolve_data_file(args.data_dir, args.manifest, "ledger")
        manifest = load_json(manifest_path)
        known = {spec["name"] for spec in manifest.get("comparisons", [])}
        if args.pair not in known:
            print(f"错误: 未知比对项 {args.pair!r}，可选: {sorted(known)}", file=sys.stderr)
            return 2
    summary = _ledger_summary(args.data_dir, plan, only_pair=args.pair)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    out_path = dump_json(args.out_dir / "ledger_diff.json", summary)

    print("【账本核验 ledger】")
    all_pass = True
    for name, result in summary["comparisons"].items():
        counts = result["counts"]
        status = "PASS" if result["expectation_pass"] else "FAIL"
        all_pass &= result["expectation_pass"]
        first = result["first_divergence"]
        first_text = "无"
        if first:
            coord = first["coordinate"]
            first_text = (
                f"{first['key']} @step {coord['global_step']} mb {coord['mb_index']} "
                f"rank {coord['rank']} {coord['shard_id']}#{coord['shard_offset']}"
            )
        missing = result["first_missing"]
        missing_text = "无"
        if missing:
            missing_text = (
                f"{missing['key']} @step {missing['global_step']} mb {missing['mb_index']} "
                f"rank {missing['rank']} {missing['shard_id']}#{missing['shard_offset']}"
            )
        print(
            f"  [{status}] {name}: 记录 {counts['before_records']}->{counts['after_records']}, "
            f"重叠 {counts['overlap_keys']}, 缺失 {counts['missing_keys']}, "
            f"重复键 {len(result['within_ledger_duplicate_keys'])}"
        )
        print(f"         首个重叠分歧: {first_text}")
        print(f"         首个缺失位点: {missing_text}")
        coord_bad = sum(
            check["mismatch_count"] for check in result["coordinate_checks"].values()
        )
        if coord_bad:
            print(f"         坐标核对不一致条数: {coord_bad}")
            all_pass = False
    print(f"  产物: {out_path}")
    return 0 if all_pass else 1


def cmd_compare(args: argparse.Namespace) -> int:
    ctx = load_context(args.data_dir)
    event = _load_event(args, args.data_dir)
    plan = build_plan(ctx["config"], ctx["pre_index"], index_source="data/index/shard_index_pre.json")
    derivation = derive_recovery(event, plan)
    payload = build_compare_payload(args.data_dir, ctx["config"], plan, derivation)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    json_path = dump_json(args.out_dir / "resume_compare.json", payload)
    md_path = args.out_dir / "resume_compare.md"
    md_path.write_text(render_compare_report(payload), encoding="utf-8")

    print("【续训比对 compare】")
    print(f"  比对段微批序数: {payload['segment']['mb_ordinal_range']}")
    print(f"  续训键数 {payload['resume_key_count']} / 基线段键数 {payload['baseline_key_count']}")
    print(f"  序列逐键一致: {payload['sequence_matches']}；计划重放一致: {payload['plan_replay_matches']}")
    print(f"  集合差集: {payload['set_diff']}")
    print(f"  段内异常窗口: 续训 {payload['metrics']['resume']['flagged_window_count']} / "
          f"基线 {payload['metrics']['baseline']['flagged_window_count']}；"
          f"指标指纹一致: {payload['metrics']['fingerprint_match']}")
    for rank, check in payload["rank_checks"].items():
        print(f"  rank {rank}: 序列一致={check['resume_matches_baseline_sequence']} "
              f"计划重放={check['resume_matches_plan_replay']} 键数={check['resume_key_count']}")
    print(f"  产物: {json_path}")
    print(f"        {md_path}")
    return 0 if payload["sequence_matches"] and payload["plan_replay_matches"] and payload["metrics"]["fingerprint_match"] else 1


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.handler(args))
    except (SystemExit,):
        raise
    except Exception as exc:  # noqa: BLE001 - 运维 CLI 需要把错误清晰呈现
        print(f"错误: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
