"""Condition-text and model-source evidence for coverage gaps."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

from .definitions import BackboneDefinition, IntervalDefinition, LayerDefinitions, comparison_key
from .samples import ConformerSample


@dataclass
class CorpusEvidence:
    total_samples: int
    nonempty_texts: int
    model_known_samples: int
    model_counts: dict[str, int]
    dominant_model: str
    dominant_model_share: float
    model_concentration_hhi: float
    model_concentration_threshold: float
    missing_model_count: int

    @property
    def model_information_available(self) -> bool:
        return self.model_known_samples > 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_samples": self.total_samples,
            "nonempty_texts": self.nonempty_texts,
            "model_known_samples": self.model_known_samples,
            "missing_model_count": self.missing_model_count,
            "model_counts": dict(self.model_counts),
            "dominant_model": self.dominant_model,
            "dominant_model_share": self.dominant_model_share,
            "model_concentration_hhi": self.model_concentration_hhi,
            "model_concentration_threshold": self.model_concentration_threshold,
        }


def build_corpus_evidence(
    samples: list[ConformerSample],
    definitions: LayerDefinitions,
) -> CorpusEvidence:
    nonempty_texts = 0
    model_counts: dict[str, int] = {}
    missing_model_count = 0
    for sample in samples:
        if sample.condition_text:
            nonempty_texts += 1
        if sample.source_model:
            model_counts[sample.source_model] = model_counts.get(sample.source_model, 0) + 1
        else:
            missing_model_count += 1
    model_known = sum(model_counts.values())
    if model_known:
        shares = [count / model_known for count in model_counts.values()]
        dominant_model = max(model_counts, key=lambda item: (model_counts[item], item))
        dominant_share = model_counts[dominant_model] / model_known
        hhi = sum(share * share for share in shares)
    else:
        dominant_model = ""
        dominant_share = 0.0
        hhi = 0.0
    return CorpusEvidence(
        total_samples=len(samples),
        nonempty_texts=nonempty_texts,
        model_known_samples=model_known,
        model_counts=model_counts,
        dominant_model=dominant_model,
        dominant_model_share=dominant_share,
        model_concentration_hhi=hhi,
        model_concentration_threshold=definitions.config.model_concentration_threshold,
        missing_model_count=missing_model_count,
    )


def _matched_terms(text_key: str, terms: Iterable[str]) -> list[str]:
    result: list[str] = []
    for term in terms:
        normalized = comparison_key(term)
        if normalized and normalized in text_key and term not in result:
            result.append(term)
    return result


def _cue_counts(
    samples: list[ConformerSample],
    backbone: BackboneDefinition | None,
    psa_interval: IntervalDefinition | None,
    mw_interval: IntervalDefinition | None,
) -> dict[str, Any]:
    backbone_terms = backbone.all_text_terms if backbone is not None else ()
    psa_terms = psa_interval.all_text_terms if psa_interval is not None else ()
    mw_terms = mw_interval.all_text_terms if mw_interval is not None else ()
    counts = {
        "backbone": 0,
        "psa": 0,
        "mw": 0,
        "combined": 0,
    }
    matched = {"backbone": [], "psa": [], "mw": []}
    for sample in samples:
        if not sample.condition_text:
            continue
        text_key = comparison_key(sample.condition_text)
        backbone_hits = _matched_terms(text_key, backbone_terms)
        psa_hits = _matched_terms(text_key, psa_terms)
        mw_hits = _matched_terms(text_key, mw_terms)
        if backbone_hits:
            counts["backbone"] += 1
        if psa_hits:
            counts["psa"] += 1
        if mw_hits:
            counts["mw"] += 1
        if backbone_hits and psa_hits and mw_hits:
            counts["combined"] += 1
        for category, hits in (
            ("backbone", backbone_hits),
            ("psa", psa_hits),
            ("mw", mw_hits),
        ):
            for term in hits:
                if term not in matched[category]:
                    matched[category].append(term)
    return {"counts": counts, "matched_terms": matched}


def _ratio(numerator: int, denominator: int) -> float:
    return numerator / denominator if denominator else 0.0


def attribute_gap(
    definitions: LayerDefinitions,
    gap: dict[str, Any],
    samples: list[ConformerSample],
    corpus: CorpusEvidence,
) -> dict[str, Any]:
    """Attribute a gap to text omission, sampling bias, or pending evidence."""

    if gap.get("gap_type") == "unlayerable_record":
        return _attribute_unlayerable(gap, corpus)

    backbone = definitions.resolve_backbone(gap.get("backbone"))
    psa = (
        definitions.psa_interval(gap["psa_interval"])
        if gap.get("psa_interval")
        else None
    )
    mw = (
        definitions.mw_interval(gap["mw_interval"])
        if gap.get("mw_interval")
        else None
    )
    cue = _cue_counts(samples, backbone, psa, mw)
    counts = cue["counts"]
    nonempty = corpus.nonempty_texts
    text_evidence = {
        "scope": "all_samples",
        "total_samples": corpus.total_samples,
        "nonempty_condition_texts": corpus.nonempty_texts,
        "condition_text_coverage": _ratio(nonempty, corpus.total_samples),
        "backbone_mention_count": counts["backbone"],
        "psa_mention_count": counts["psa"],
        "mw_mention_count": counts["mw"],
        "combined_mention_count": counts["combined"],
        "backbone_mention_ratio": _ratio(counts["backbone"], nonempty),
        "psa_mention_ratio": _ratio(counts["psa"], nonempty),
        "mw_mention_ratio": _ratio(counts["mw"], nonempty),
        "combined_mention_ratio": _ratio(counts["combined"], nonempty),
        "matched_terms": cue["matched_terms"],
    }
    model_evidence = corpus.to_dict()

    missing_text_elements: list[str] = []
    if counts["backbone"] == 0:
        missing_text_elements.append("backbone_text")
    if counts["psa"] == 0:
        missing_text_elements.append("psa_text")
    if counts["mw"] == 0:
        missing_text_elements.append("mw_text")
    if (
        not missing_text_elements
        and counts["backbone"] > 0
        and counts["psa"] > 0
        and counts["mw"] > 0
        and counts["combined"] == 0
    ):
        missing_text_elements.append("combined_condition")

    missing_evidence: list[str] = []
    if nonempty == 0:
        attribution = "pending"
        missing_evidence.append("condition_text")
        rationale = "全部条件文本为空，无法判断条件是否提及目标骨架与性质区间。"
    elif missing_text_elements:
        attribution = "condition_not_driven"
        rationale = (
            "条件文本未同时覆盖目标骨架词与 PSA/MW 性质词；"
            f"缺少要素：{', '.join(missing_text_elements)}。"
        )
    elif not corpus.model_information_available:
        attribution = "pending"
        missing_evidence.append("sample_source_model")
        rationale = "条件文本已同时提及目标三要素，但全部样本缺少来源模型标识，无法验证采样集中度。"
    elif corpus.dominant_model_share < corpus.model_concentration_threshold:
        attribution = "pending"
        missing_evidence.append("model_sampling_concentration")
        rationale = (
            "条件文本已同时提及目标三要素，但来源模型集中度 "
            f"{corpus.dominant_model_share:.3f} 低于阈值 "
            f"{corpus.model_concentration_threshold:.3f}，不足以判定采样偏置。"
        )
    else:
        attribution = "sampling_bias"
        rationale = (
            "条件文本已同时提及目标三要素，但来源模型 "
            f"{corpus.dominant_model} 占 {corpus.dominant_model_share:.3f}，"
            f"超过集中度阈值 {corpus.model_concentration_threshold:.3f}，"
            "判定为采样集中偏置。"
        )
    return {
        "attribution": attribution,
        "rationale": rationale,
        "missing_evidence": missing_evidence,
        "missing_text_elements": missing_text_elements,
        "text_evidence": text_evidence,
        "model_evidence": model_evidence,
    }


def _attribute_unlayerable(gap: dict[str, Any], corpus: CorpusEvidence) -> dict[str, Any]:
    reason_codes = set(gap.get("reason_codes", []))
    missing_evidence: list[str] = []
    if "unknown_backbone" in reason_codes or "missing_backbone" in reason_codes:
        missing_evidence.extend(
            ["approved_backbone_reference", "backbone_synonym_mapping"]
        )
    if "psa_out_of_range" in reason_codes or "missing_psa" in reason_codes or "invalid_psa" in reason_codes:
        missing_evidence.append("psa_interval_reference")
    if "mw_out_of_range" in reason_codes or "missing_mw" in reason_codes or "invalid_mw" in reason_codes:
        missing_evidence.append("mw_interval_reference")
    if not missing_evidence:
        missing_evidence.append("reference_layer_definition")
    model_evidence = corpus.to_dict()
    return {
        "attribution": "pending",
        "rationale": (
            "该条构象无法落入任何已定义层，且没有对应参考期望；"
            "需先核对骨架同义词映射、数值有效性或区间定义，不能强行归入最近层。"
        ),
        "missing_evidence": missing_evidence,
        "missing_text_elements": [],
        "text_evidence": {
            "scope": "not_applicable",
            "nonempty_condition_texts": corpus.nonempty_texts,
        },
        "model_evidence": model_evidence,
    }
