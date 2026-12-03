"""审校主流水线：串起预处理、依存分析、抽取、规则、独立校验与报告生成。"""

from __future__ import annotations

from pathlib import Path

from .evaluation import SampleBundle, evaluate, load_annotated_samples
from .extraction import extract_triples
from .glossary import GlossaryError, load_glossary
from .independent_checker import diff_with_main, run_independent_check
from .parser import parse_document, validate_tree
from .preprocess import preprocess
from .rules import RULES, document_score, evaluate_tree
from .storage import content_hash


def review_document(text: str, glossary_path: str | Path,
                    samples_path: str | Path | None = None,
                    manuscript_id: str = "default") -> dict:
    """运行完整审校；样本问题只记录错误信息，不中断整体审校。"""
    glossary_errors: list[str] = []
    try:
        glossary = load_glossary(glossary_path)
    except GlossaryError as exc:
        # 术语表不可用时无法审校，作为显式错误返回，避免静默产出空结果
        return {
            "manuscript_id": manuscript_id,
            "status": "failed",
            "glossary_errors": [str(exc)],
        }

    sentences = preprocess(text, glossary.terrain_list())
    trees = parse_document(sentences)

    sentence_reports: list[dict] = []
    all_main_alerts: list[dict] = []
    verdicts = []
    for sentence, tree in zip(sentences, trees):
        tree_errors = validate_tree(tree)
        triples = extract_triples(tree, glossary)
        verdict = evaluate_tree(tree, triples, glossary)
        verdicts.append(verdict)
        all_main_alerts.extend(alert.to_dict() for alert in verdict.alerts)
        sentence_reports.append({
            "sentence": sentence.to_dict(),
            "dependency_tree": tree.to_dict(),
            "tree_validation_errors": tree_errors,
            "triples": [triple.to_dict() for triple in triples],
            "alerts": [alert.to_dict() for alert in verdict.alerts],
            "score": round(verdict.score, 4),
        })

    independent = run_independent_check(trees, glossary)
    divergence = diff_with_main(all_main_alerts, independent)

    evaluation_block: dict = {"status": "skipped", "errors": ["未提供人工标注样本路径"]}
    if samples_path is not None:
        bundle: SampleBundle = load_annotated_samples(samples_path)
        evaluation_block = evaluate(bundle, glossary)
        evaluation_block["status"] = (
            "ok_with_errors" if bundle.errors else "ok"
        )

    report = {
        "manuscript_id": manuscript_id,
        "status": "ok",
        "content_hash": content_hash(text),
        "glossary_path": str(glossary_path),
        "samples_path": str(samples_path) if samples_path else None,
        "glossary_errors": glossary_errors,
        "sentence_count": len(sentence_reports),
        "document_score": document_score(verdicts),
        "rule_catalog": [
            {"rule_id": rule_id, "name": meta["name"], "family": meta["family"],
             "penalty": meta["penalty"], "reason": meta["reason"]}
            for rule_id, meta in sorted(RULES.items())
        ],
        "sentences": sentence_reports,
        "independent_check": {
            "alerts": independent.to_dict()["alerts"],
            "divergence": divergence,
        },
        "evaluation": evaluation_block,
    }
    return report
