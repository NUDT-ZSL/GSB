"""命令行入口：review / check / evaluate / view，依赖仅为本机 Python 与 NumPy。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .evaluation import evaluate, load_annotated_samples
from .glossary import GlossaryError, load_glossary
from .independent_checker import diff_with_main, run_independent_check
from .pipeline import review_document
from .preprocess import preprocess
from .parser import parse_document
from .extraction import extract_triples
from .rules import evaluate_tree
from .storage import ReportStore


def _print_json(payload: dict) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
    sys.stdout.write("\n")


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def cmd_review(args: argparse.Namespace) -> int:
    text = _read(Path(args.text))
    report = review_document(
        text=text,
        glossary_path=args.glossary,
        samples_path=args.samples,
        manuscript_id=args.manuscript_id,
    )
    if report.get("status") == "failed":
        _print_json(report)
        return 2
    store = ReportStore(args.store)
    store_result = store.save_report(args.manuscript_id, report)
    report["storage"] = store_result.to_dict()
    report["version"] = store_result.version
    if not args.no_print:
        _print_human_report(report)
    if args.output:
        Path(args.output).write_text(
            json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True),
            encoding="utf-8",
        )
    return 0


def _print_human_report(report: dict) -> None:
    lines = [
        f"稿件: {report['manuscript_id']}  版本: {report.get('version')}  "
        f"整篇一致性评分: {report['document_score']}",
        f"句子数: {report['sentence_count']}",
    ]
    for item in report["sentences"]:
        sentence = item["sentence"]
        lines.append("")
        lines.append(f"[句{sentence['sid']}] {sentence['text']}  "
                     f"(原文偏移 {sentence['doc_start']}:{sentence['doc_end']})  "
                     f"评分={item['score']}")
        lines.append("  词性序列: " + " ".join(
            f"{tok['form']}/{tok['pos']}[{tok['start']}:{tok['end']}]"
            for tok in sentence["tokens"]))
        lines.append("  依存树:")
        lines.extend("    " + row for row in item["dependency_tree"]["tree_ascii"].splitlines())
        if item["triples"]:
            lines.append("  三元组:")
            for triple in item["triples"]:
                lines.append(
                    f"    ({triple['subject']}, {triple['relation']}, {triple['object']}) "
                    f"支撑词={triple['support_tokens']} 路径="
                    + " | ".join(triple["dependency_path"])
                )
        if item["alerts"]:
            lines.append("  告警:")
            for alert in item["alerts"]:
                lines.append(
                    f"    [{alert['rule_id']} {alert['rule_name']}] 扣 {alert['penalty']} 分"
                    f" - {alert['reason']}"
                )
        else:
            lines.append("  告警: 无")
    divergence = report["independent_check"]["divergence"]
    lines.append("")
    lines.append(
        f"独立规则校验: 主流程告警={divergence['main_alert_count']} "
        f"独立告警={divergence['independent_alert_count']} "
        f"一致={divergence['agreement_count']} 分歧={divergence['divergence_count']}"
    )
    evaluation = report.get("evaluation", {})
    if evaluation.get("status", "").startswith("ok"):
        token_metrics = evaluation["token_metrics"]
        triple_metrics = evaluation["triple_metrics"]
        lines.append(
            "标注评估: "
            f"词性准确率={token_metrics['pos_accuracy']} "
            f"UAS={token_metrics['uas_head_accuracy']} "
            f"LAS={token_metrics['las_labeled_accuracy']} "
            f"三元组P={triple_metrics['precision']} "
            f"R={triple_metrics['recall']} F1={triple_metrics['f1']}"
        )
    for error in evaluation.get("load_errors", []):
        lines.append(f"  样本加载错误（不中断审校）: {error}")
    if "storage" in report:
        lines.append(f"存储: {report['storage']['action']} -> {report['storage']['latest_path']}")
    sys.stdout.write("\n".join(lines) + "\n")


def cmd_check(args: argparse.Namespace) -> int:
    """独立规则校验：从原文重新产出句法树，仅消费树与术语表比对三类告警。"""
    glossary = load_glossary(args.glossary)
    text = _read(Path(args.text))
    sentences = preprocess(text, glossary.terrain_list())
    trees = parse_document(sentences)
    independent = run_independent_check(trees, glossary)

    main_alerts: list[dict] = []
    for tree in trees:
        triples = extract_triples(tree, glossary)
        verdict = evaluate_tree(tree, triples, glossary)
        main_alerts.extend(alert.to_dict() for alert in verdict.alerts)
    divergence = diff_with_main(main_alerts, independent)
    payload = {
        "independent_alerts": independent.to_dict()["alerts"],
        "divergence": divergence,
    }
    _print_json(payload)
    return 0 if divergence["divergence_count"] == 0 else 1


def cmd_evaluate(args: argparse.Namespace) -> int:
    try:
        glossary = load_glossary(args.glossary)
    except GlossaryError as exc:
        _print_json({"status": "failed", "errors": [str(exc)]})
        return 2
    bundle = load_annotated_samples(args.samples)
    result = evaluate(bundle, glossary)
    result["status"] = "ok_with_errors" if bundle.errors else "ok"
    _print_json(result)
    return 0 if bundle.samples else 1


def cmd_view(args: argparse.Namespace) -> int:
    store = ReportStore(args.store)
    if args.versions:
        _print_json({"manuscript_id": args.manuscript_id,
                     "versions": store.list_versions(args.manuscript_id)})
        return 0
    report = store.load_latest(args.manuscript_id)
    if report is None:
        _print_json({"status": "not_found", "manuscript_id": args.manuscript_id})
        return 1
    _print_json(report)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="terrain-proof",
        description="地形沙盘说明依存审校工具（本地运行，仅依赖 Python 与 NumPy）",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    review = sub.add_parser("review", help="执行完整审校并持久化报告")
    review.add_argument("--text", required=True, help="沙盘说明段落文本文件")
    review.add_argument("--glossary", required=True, help="地形地物关系术语表 JSON")
    review.add_argument("--samples", help="人工标注依存样本 JSON（可选）")
    review.add_argument("--manuscript-id", default="default", help="稿件标识")
    review.add_argument("--store", default="reports_store", help="报告持久化目录")
    review.add_argument("--output", help="额外导出完整 JSON 报告的路径")
    review.add_argument("--no-print", action="store_true", help="不打印可读报告")
    review.set_defaults(func=cmd_review)

    check = sub.add_parser("check", help="独立规则校验并输出与主流程的分歧")
    check.add_argument("--text", required=True)
    check.add_argument("--glossary", required=True)
    check.set_defaults(func=cmd_check)

    evaluate_cmd = sub.add_parser("evaluate", help="基于标注样本计算准确率/精确率/召回率")
    evaluate_cmd.add_argument("--samples", required=True)
    evaluate_cmd.add_argument("--glossary", required=True)
    evaluate_cmd.set_defaults(func=cmd_evaluate)

    view = sub.add_parser("view", help="按稿件标识回看报告或历史版本")
    view.add_argument("--manuscript-id", required=True)
    view.add_argument("--store", default="reports_store")
    view.add_argument("--versions", action="store_true", help="仅列出历史版本")
    view.set_defaults(func=cmd_view)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
