"""人工标注样本加载与标记准确率、三元组精确率/召回率评估。"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .glossary import Glossary
from .parser import DepToken, DepTree
from .preprocess import Sentence, Token


class SampleLoadError(Exception):
    """样本缺失或格式不符；上层捕获后记为评估错误，不中断整体审校。"""


@dataclass
class AnnotatedSample:
    sample_id: str
    text: str
    tokens: list[dict]
    gold_triples: list[dict]


@dataclass
class SampleBundle:
    samples: list[AnnotatedSample] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def load_annotated_samples(path: str | Path) -> SampleBundle:
    """加载并逐样本校验；坏样本记入 errors 并跳过，好样本照常参与评估。"""
    path = Path(path)
    bundle = SampleBundle()
    if not path.exists():
        bundle.errors.append(f"人工标注样本文件不存在: {path}")
        return bundle
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        bundle.errors.append(f"人工标注样本 JSON 解析失败 {path}: {exc}")
        return bundle
    if not isinstance(data, dict) or not isinstance(data.get("samples"), list):
        bundle.errors.append("人工标注样本根节点需为对象且包含 samples 列表")
        return bundle

    for raw in data["samples"]:
        label = raw.get("id", "<unknown>") if isinstance(raw, dict) else "<malformed>"
        try:
            if not isinstance(raw, dict):
                raise SampleLoadError("样本不是对象")
            if "text" not in raw or "tokens" not in raw:
                raise SampleLoadError("缺少必需字段 text/tokens")
            tokens = raw["tokens"]
            if not isinstance(tokens, list) or not tokens:
                raise SampleLoadError("tokens 必须是非空列表")
            reconstructed = "".join(item["form"] for item in tokens)
            if reconstructed != raw["text"]:
                raise SampleLoadError(
                    f"词面拼接“{reconstructed}”与句子文本“{raw['text']}”不一致"
                )
            for index, item in enumerate(tokens, start=1):
                for key in ("form", "pos", "head", "deprel"):
                    if key not in item:
                        raise SampleLoadError(f"第 {index} 个词缺少字段 {key}")
                if not isinstance(item["head"], int) or item["head"] < 0:
                    raise SampleLoadError(f"第 {index} 个词 head 必须是非负整数")
            heads = [item["head"] for item in tokens]
            if sum(1 for head in heads if head == 0) != 1:
                raise SampleLoadError("标注树必须恰好包含一个根（head=0）")
            gold = raw.get("gold_triples", [])
            if not isinstance(gold, list):
                raise SampleLoadError("gold_triples 必须是列表")
            bundle.samples.append(AnnotatedSample(
                sample_id=str(raw.get("id", label)),
                text=raw["text"],
                tokens=tokens,
                gold_triples=gold,
            ))
        except SampleLoadError as exc:
            bundle.errors.append(f"样本 {label} 格式不符已跳过: {exc}")
    return bundle


def _to_deptree(sample: AnnotatedSample) -> DepTree:
    offset = 0
    dep_tokens: list[DepToken] = []
    for index, item in enumerate(sample.tokens, start=1):
        length = len(item["form"])
        dep_tokens.append(DepToken(
            id=index, form=item["form"], pos=item["pos"],
            head=item["head"], deprel=item["deprel"],
            start=offset, end=offset + length,
            doc_start=offset, doc_end=offset + length,
        ))
        offset += length
    return DepTree(
        sid=1, text=sample.text, doc_start=0, doc_end=len(sample.text),
        tokens=dep_tokens,
    )


def _pred_tokens(sample: AnnotatedSample, glossary: Glossary) -> list[Token]:
    from .preprocess import tokenize
    return tokenize(sample.text, 0, glossary.terrain_list())


def _pred_tree(sample: AnnotatedSample, glossary: Glossary) -> DepTree:
    from .parser import parse
    tokens = _pred_tokens(sample, glossary)
    sentence = Sentence(
        sid=1, text=sample.text, doc_start=0,
        doc_end=len(sample.text), tokens=tokens,
    )
    return parse(sentence)


def _safe_rate(numerator: int, denominator: int) -> float:
    return round(float(numerator) / denominator, 6) if denominator else 0.0


def _canonical_triple_key(raw: tuple[str, str, str], glossary: Glossary) -> tuple[str, str, str]:
    """关系别名归一到术语表标准关系词；复合方位宾语保持原面形式。"""
    subject, relation, obj = raw
    spec = glossary.lookup_relation(relation)
    return (subject, spec.relation if spec is not None else relation, obj)


def evaluate(bundle: SampleBundle, glossary: Glossary) -> dict:
    """逐词核对词性/中心词/依存标签，逐三元组核对精确率与召回率（NumPy 统计）。"""
    pos_match = pos_total = 0
    uas_match = las_match = head_total = 0
    pred_keys: set[tuple[str, str, str]] = set()
    gold_keys: set[tuple[str, str, str]] = set()
    per_sample: list[dict] = []

    from .extraction import extract_triples

    for sample in bundle.samples:
        gold_tree = _to_deptree(sample)
        pred_tree = _pred_tree(sample, glossary)
        gold_forms = [tok.form for tok in gold_tree.tokens]
        pred_forms = [tok.form for tok in pred_tree.tokens]
        tokenizable = gold_forms == pred_forms

        sample_pos = sample_uas = sample_las = sample_total = 0
        if tokenizable:
            gold_pos = np.array([tok.pos for tok in gold_tree.tokens])
            pred_pos = np.array([tok.pos for tok in pred_tree.tokens])
            gold_head = np.array([tok.head for tok in gold_tree.tokens])
            pred_head = np.array([tok.head for tok in pred_tree.tokens])
            gold_rel = np.array([tok.deprel for tok in gold_tree.tokens])
            pred_rel = np.array([tok.deprel for tok in pred_tree.tokens])
            pos_hits = int(np.count_nonzero(gold_pos == pred_pos))
            head_hits = int(np.count_nonzero(gold_head == pred_head))
            las_hits = int(np.count_nonzero(
                (gold_head == pred_head) & (gold_rel == pred_rel)
            ))
            pos_match += pos_hits
            uas_match += head_hits
            las_match += las_hits
            pos_total += len(gold_pos)
            head_total += len(gold_head)
            sample_pos, sample_uas, sample_las, sample_total = (
                pos_hits, head_hits, las_hits, len(gold_head))

        sample_gold = {
            _canonical_triple_key(
                (item["subject"], item["relation"], item["object"]), glossary
            )
            for item in sample.gold_triples
        }
        sample_pred = {
            _canonical_triple_key(triple.key(), glossary)
            for triple in extract_triples(pred_tree, glossary)
        }
        gold_keys |= sample_gold
        pred_keys |= sample_pred

        per_sample.append({
            "id": sample.sample_id,
            "tokenization_aligned": tokenizable,
            "pos_accuracy": _safe_rate(sample_pos, sample_total),
            "uas": _safe_rate(sample_uas, sample_total),
            "las": _safe_rate(sample_las, sample_total),
            "gold_triples": len(sample_gold),
            "pred_triples": len(sample_pred),
            "triple_hits": len(sample_gold & sample_pred),
        })

    true_positive = len(gold_keys & pred_keys)
    metrics = {
        "valid_samples": len(bundle.samples),
        "load_errors": bundle.errors,
        "token_metrics": {
            "token_count": head_total,
            "pos_accuracy": _safe_rate(pos_match, pos_total),
            "uas_head_accuracy": _safe_rate(uas_match, head_total),
            "las_labeled_accuracy": _safe_rate(las_match, head_total),
        },
        "triple_metrics": {
            "gold_count": len(gold_keys),
            "pred_count": len(pred_keys),
            "true_positive": true_positive,
            "precision": _safe_rate(true_positive, len(pred_keys)),
            "recall": _safe_rate(true_positive, len(gold_keys)),
        },
        "per_sample": per_sample,
    }
    f1_denom = metrics["triple_metrics"]["precision"] + metrics["triple_metrics"]["recall"]
    metrics["triple_metrics"]["f1"] = (
        round(2 * metrics["triple_metrics"]["precision"]
              * metrics["triple_metrics"]["recall"] / f1_denom, 6)
        if f1_denom else 0.0
    )
    return metrics
