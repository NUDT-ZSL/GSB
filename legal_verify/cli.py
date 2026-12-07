"""Command line entry point: verify samples and query the SQLite ledger."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

from . import __version__
from .engine import run_verification
from .intervals import canonical_registry_fingerprint, file_sha256
from .ledger import Ledger
from .loader import SampleLoadError, load_samples
from .report import write_artifacts, write_json
from .truth import evaluate_truth


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="legal_verify",
        description="法律文献检索核验组件：版本区间匹配 + 精确字符覆盖（本机离线）",
    )
    parser.add_argument("--version", action="version", version=f"legal-verify {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    verify_parser = sub.add_parser("verify", help="解析样本并输出核验账目与报告")
    verify_parser.add_argument("samples", help="样本目录（含 version_registry.json / citation_relations.json / answer_citations.json）")
    verify_parser.add_argument("out", help="输出目录（JSON 报告 + SQLite 账目）")
    verify_parser.add_argument("--db", help="SQLite 账目路径，默认 <out>/legal_verify.sqlite3")
    verify_parser.add_argument("--registry-file", help="自定义版本登记文件名/路径")
    verify_parser.add_argument("--relations-file", help="自定义引用关系文件名/路径")
    verify_parser.add_argument("--answers-file", help="自定义回答引证文件名/路径")
    verify_parser.add_argument("--quiet", action="store_true", help="只输出结果路径与真值结论")

    query_parser = sub.add_parser("query", help="按引证编号或条文编号回看 SQLite 裁决路径")
    query_parser.add_argument("db", help="SQLite 账目文件路径")
    query_parser.add_argument("--citation", help="引证编号，如 C01")
    query_parser.add_argument("--article", help="条文/文献编号，如 ART-LIAB")
    query_parser.add_argument("--runs", action="store_true", help="列出全部核验运行与指纹")
    query_parser.add_argument("--run-id", help="指定 run_id（默认当前运行，避免新旧账目混用）")
    query_parser.add_argument("--json", action="store_true", help="以 JSON 输出")
    return parser


def _fingerprints(sample) -> dict[str, str]:
    registry_fp = canonical_registry_fingerprint(sample.versions)
    relations_fp = file_sha256(sample.relations_path)
    answers_fp = file_sha256(sample.answers_path)
    sample_fp = hashlib.sha256(
        f"{registry_fp}|{relations_fp}|{answers_fp}".encode("utf-8")
    ).hexdigest()
    return {"registry": registry_fp, "relations": relations_fp, "answers": answers_fp, "sample": sample_fp}


def cmd_verify(args: argparse.Namespace) -> int:
    try:
        sample = load_samples(
            args.samples,
            registry_file=args.registry_file,
            relations_file=args.relations_file,
            answers_file=args.answers_file,
        )
    except SampleLoadError as exc:
        print(f"[错误] {exc}", file=sys.stderr)
        return 2

    out_dir = Path(args.out).expanduser().resolve()
    db_path = Path(args.db).expanduser().resolve() if args.db else out_dir / "legal_verify.sqlite3"
    out_dir.mkdir(parents=True, exist_ok=True)

    fingerprints = _fingerprints(sample)
    result = run_verification(sample)
    truth_report = evaluate_truth(sample, result)
    artifact_paths = write_artifacts(out_dir, result, truth_report)

    ledger = Ledger(db_path)
    guard = ledger.registry_fingerprint_guard(fingerprints["registry"])
    expected_truth = {
        str(citation["citation_id"]): {
            "expected_version": citation.get("expected_version"),
            "expected_support": citation.get("expected_support"),
        }
        for citation in sample.citations
    }
    run_id = ledger.write_run(
        samples_dir=sample.samples_dir,
        out_dir=out_dir,
        fingerprints=fingerprints,
        result=result,
        truth_report=truth_report,
        expected_truth=expected_truth,
    )
    ledger.close()

    manifest = {
        "schema": "legal-verify/ledger-manifest/v1",
        "run_id": run_id,
        "db_path": str(db_path),
        "fingerprints": fingerprints,
        "fingerprint_guard": guard,
        "summary_counts": result["summary_counts"],
        "truth_all_passed": truth_report["all_passed"],
        "truth_passed_citations": f"{truth_report['citations_passed']}/{truth_report['citations_total']}",
        "artifacts": {key: str(path) for key, path in artifact_paths.items()},
    }
    write_json(out_dir / "ledger_manifest.json", manifest)

    if not args.quiet:
        counts = result["summary_counts"]
        print("=" * 72)
        print("法律文献检索核验完成")
        print(f"样本目录：{sample.samples_dir}")
        print(f"输出目录：{out_dir}")
        print(f"SQLite 账目：{db_path}（run_id={run_id}）")
        if guard["registry_set_changed"]:
            print(
                f"[指纹守卫] 版本登记集合相对上一运行发生变化："
                f"{guard['previous_registry_fingerprint'][:12]} -> {fingerprints['registry'][:12]}；"
                "旧运行已归档，查询默认只读取当前 run，新旧账目不混用。"
            )
        print(
            f"引证 {counts['citations_total']} 条：裁定 {counts['ruled']}，缺口 {counts['gaps']}；"
            f"错版 {counts['consistency_错版']}；支持/部分/不支持 = "
            f"{counts['support_支持']}/{counts['support_部分支持']}/{counts['support_不支持']}；"
            f"不可衔接关系 {counts['unconnectable_relations']}；异常跳 {counts['anomaly_hops']}。"
        )
        gap_counts = result["gap_diagnostics"]["counts"]
        print(
            "缺口诊断："
            f"链时间断裂 {gap_counts['chain_time_broken']}，"
            f"引用时刻无版本 {gap_counts['no_version_at_time']}，"
            f"文献编号不存在 {gap_counts['doc_not_found']}。"
        )
        print(f"内嵌真值核对：{truth_report['citations_passed']}/{truth_report['citations_total']} 通过"
              f"（all_passed={truth_report['all_passed']}）")
        print("主要产物：")
        for key in ("summary_md", "verdicts", "chain_hops", "unconnectable", "suggestions", "gaps", "truth"):
            print(f"  - {artifact_paths[key]}")
        print("回看账目：python3 -m legal_verify query "
              f"{db_path} --citation C01")
        print("=" * 72)
    else:
        print(json.dumps({
            "run_id": run_id,
            "out_dir": str(out_dir),
            "db_path": str(db_path),
            "truth_all_passed": truth_report["all_passed"],
            "summary_counts": result["summary_counts"],
            "registry_set_changed": guard["registry_set_changed"],
        }, ensure_ascii=False, indent=2))
    return 0 if truth_report["all_passed"] else 1


def _format_citation_query(payload: dict) -> str:
    citation = payload["citation"]
    lines = [
        f"run_id={payload['run_id']}  citation={citation['citation_id']}  "
        f"{citation['doc_id']}（回答标 {citation['answer_version']}）",
        f"目标文书：{citation['target_doc_id']}  引证时刻：{citation['citation_time']}  位置：{citation['cited_position']}",
        f"裁定状态：{citation['adjudication_status']} / 缺口成因：{citation['gap_cause'] or '—'} / "
        f"首断点：{citation['first_break_record_id'] or '—'}",
        f"裁定版本：{citation['adjudicated_version'] or '—'}  链上终跳版本：{citation['chain_terminal_version'] or '—'}  "
        f"一致性：{citation['consistency']}  区间不可衔接：{bool(citation['interval_unconnectable'])}",
        f"支持判定：{citation['support_label'] or '—'}（覆盖率 {citation['coverage_ratio']}）"
        f"  真值核对通过={citation['truth_passed']}",
    ]
    if citation["mismatch_reason"]:
        lines.append(f"错版说明：{citation['mismatch_reason']}")
    if citation["support_reason"]:
        lines.append(f"覆盖理由：{citation['support_reason']}")
    lines.append("引用跳序：")
    for hop in payload["hops"]:
        lines.append(
            f"  #{hop['hop_order']} {hop['rel_id']} {hop['from_doc_id']}->{hop['to_doc_id']} "
            f"t={hop['relation_time']} 裁定={hop['matched_version'] or '—'} "
            f"区间={hop['matched_interval'] or '—'} 异常={hop['anomaly_flag']}"
        )
        if hop["anomaly_reason"]:
            lines.append(f"      异常缘由：{hop['anomaly_reason']}")
        if hop["hit_basis"]:
            lines.append(f"      命中依据：{hop['hit_basis']}")
    if payload["suggestion"]:
        suggestion = payload["suggestion"]
        if suggestion.get("target_version"):
            interval_text = f"{suggestion['interval_start']}~{suggestion['interval_end'] or '∞（开放）'}"
        else:
            interval_text = "无选定版本（处置建议）"
        lines.append(
            f"修订建议[{suggestion['kind']}]：{suggestion['action']} "
            f"（版本 {suggestion['target_version'] or '—'}，区间 {interval_text}）"
        )
    return "\n".join(lines)


def cmd_query(args: argparse.Namespace) -> int:
    db_path = Path(args.db)
    if not db_path.exists():
        print(f"[错误] SQLite 账目不存在：{db_path}", file=sys.stderr)
        return 2
    ledger = Ledger(db_path)
    try:
        if args.runs:
            runs = ledger.list_runs()
            if args.json:
                print(json.dumps(runs, ensure_ascii=False, indent=2))
            else:
                print("run_id       status    citations ruled gaps truth registry_fp")
                for run in runs:
                    print(
                        f"{run['run_id']}  {run['status']:<9} {run['citation_count']:<9} "
                        f"{run['ruled_count']:<5} {run['gap_count']:<4} {run['truth_passed']:<5} "
                        f"{run['registry_fingerprint'][:16]}"
                    )
            return 0
        if args.citation:
            payload = ledger.query_citation(args.citation, args.run_id)
            if args.json:
                print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
            else:
                print(_format_citation_query(payload))
            return 0
        if args.article:
            payload = ledger.query_article(args.article, args.run_id)
            if args.json:
                print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
            else:
                print(f"run_id={payload['run_id']}  条文/文献 {payload['doc_id']} 的版本时间线：")
                for version in payload["timeline"]:
                    print(
                        f"  {version['version_no']:<4} [{version['effective_from']},"
                        f" {version['effective_to'] or '∞'})  {version['version_label']}"
                    )
                print("该文献下的引证裁决路径：")
                for row in payload["citations"]:
                    print(
                        f"  {row['citation_id']} 答{row['answer_version']} -> 裁{row['adjudicated_version'] or '—'} "
                        f"[{row['consistency']}] 支持={row['support_label'] or '—'} "
                        f"跳数={row['hop_count']} 建议={row['suggestion_kind'] or '—'} 真值通过={row['truth_passed']}"
                    )
            return 0
        print("请指定 --citation、--article 或 --runs。", file=sys.stderr)
        return 2
    except KeyError as exc:
        print(f"[错误] {exc}", file=sys.stderr)
        return 2
    finally:
        ledger.close()


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    known_subcommands = {"verify", "query"}
    if raw_argv and raw_argv[0] not in known_subcommands and not raw_argv[0].startswith("-"):
        raw_argv = ["verify", *raw_argv]
    parser = _build_parser()
    args = parser.parse_args(raw_argv)
    if args.command == "verify":
        return cmd_verify(args)
    if args.command == "query":
        return cmd_query(args)
    parser.error(f"未知子命令：{args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
