"""三方对账：期望读音（标注+规则）× 录音声学比对 × 词条库初始标注。

产出逐字判定、词条级一致性结论与“回库修订”建议；修订清单只收录存在
规则可解释的初始标注差异且有逐字依据的词条，类别全部可溯源。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from .acoustic import AcousticVerdict
from .align import CharAlignment
from .rules import ExpectedChar


CATEGORY_SANDHI = "RULE_TONE_SANDHI_UNLABELED"
CATEGORY_NEUTRAL = "RULE_NEUTRAL_UNLABELED"
CATEGORY_POLYPHONE = "POLYPHONY_CONTEXT_MISLABELED"
CATEGORY_ENTERING = "ENTERING_RHYME_MARKER_MISSING"
CATEGORY_AUDIO_SANDHI = "SYNTH_SANDHI_REVERTED"
CATEGORY_AUDIO_NEUTRAL = "SYNTH_NEUTRAL_FULL_TONE"
CATEGORY_AUDIO_POLY = "SYNTH_POLYPHONY_DEFAULT"
CATEGORY_AUDIO_ENTERING = "SYNTH_ENTERING_LONG"
CATEGORY_AUDIO_OTHER = "SYNTH_PRONUNCIATION_MISMATCH"


@dataclass
class CharDecision:
    entry_id: str
    pos: int
    char: str
    expected: ExpectedChar
    alignment: CharAlignment
    acoustic: Optional[AcousticVerdict]
    decision: str               # match | mismatch | undecidable
    category: str = ""
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "entry_id": self.entry_id, "pos": self.pos, "char": self.char,
            "initial": self.expected.initial.to_dict(),
            "expected": self.expected.expected.to_dict(),
            "expected_token": self.expected.expected.token,
            "source": self.expected.source,
            "rule_ids": self.expected.rule_ids,
            "conflict": self.expected.conflict,
            "conflict_rules": self.expected.conflict_rules,
            "resolution": self.expected.resolution,
            "phenomena": self.expected.phenomena,
            "alignment": self.alignment.to_dict(),
            "acoustic": self.acoustic.to_dict() if self.acoustic else None,
            "decision": self.decision, "category": self.category, "detail": self.detail,
        }


def _audio_category(ec: ExpectedChar, av: AcousticVerdict) -> str:
    reason = av.reason
    tags = set(ec.phenomena)
    if "NEUTRAL" in reason or "neutral" in reason.lower():
        return CATEGORY_AUDIO_NEUTRAL
    if "ENTERING" in reason:
        return CATEGORY_AUDIO_ENTERING
    if "SEGMENT" in reason:
        if "polyphone" in tags or ec.source == "context_rule":
            return CATEGORY_AUDIO_POLY
        return CATEGORY_AUDIO_OTHER
    if "TONE" in reason:
        if "neutral" in tags:
            return CATEGORY_AUDIO_NEUTRAL
        if "third_tone" in tags or "yi_bu" in tags:
            return CATEGORY_AUDIO_SANDHI
        return CATEGORY_AUDIO_OTHER
    return CATEGORY_AUDIO_OTHER


def build_char_decisions(entry_id: str, expected: list[ExpectedChar],
                        alignments: list[CharAlignment],
                        acoustics: dict[int, AcousticVerdict]) -> list[CharDecision]:
    out: list[CharDecision] = []
    for ec in expected:
        al = alignments[ec.pos] if ec.pos < len(alignments) else CharAlignment(ec.pos, False, 0, 0, 0, reason="missing")
        av = acoustics.get(ec.pos)
        if not al.aligned or av is None or not av.aligned:
            out.append(CharDecision(entry_id, ec.pos, ec.char, ec, al, av,
                                    "undecidable", "", al.reason or "alignment_failed"))
            continue
        if av.reason == "acoustic_unreliable":
            out.append(CharDecision(entry_id, ec.pos, ec.char, ec, al, av,
                                    "undecidable", "", av.reason))
            continue
        if av.expected_match:
            out.append(CharDecision(entry_id, ec.pos, ec.char, ec, al, av, "match"))
        else:
            out.append(CharDecision(entry_id, ec.pos, ec.char, ec, al, av,
                                    "mismatch", _audio_category(ec, av), av.reason))
    return out


def _basis_category(ec: ExpectedChar) -> Optional[str]:
    """初始标注与规则期望存在可解释差异时的回库依据类别。"""
    if not ec.label_changed:
        return None
    winner_family = ec.hits[0].family if ec.hits else ""
    # hits 已按优先级排序？这里用 resolution 找胜选规则
    winner = next((h for h in ec.hits if h.rule_id == ec.resolution), ec.hits[0] if ec.hits else None)
    fam = winner.family if winner else ""
    tags = set(ec.phenomena)
    if fam == "neutral" or "neutral" in tags and ec.expected.neutral:
        return CATEGORY_NEUTRAL
    if fam == "polyphone":
        return CATEGORY_POLYPHONE
    if fam == "entering":
        return CATEGORY_ENTERING
    if fam == "third_tone" or fam == "yi_bu" or {"yi_bu", "third_tone"} & tags:
        return CATEGORY_SANDHI
    if ec.source == "context_rule":
        return CATEGORY_POLYPHONE
    return CATEGORY_SANDHI


@dataclass
class EntryVerdict:
    entry_id: str
    title: str
    author: str
    total_chars: int
    aligned_count: int
    match_count: int
    mismatch_positions: list[int] = field(default_factory=list)
    undecidable_positions: list[int] = field(default_factory=list)
    conclusion: str = "PUBLISHABLE"          # PUBLISHABLE / CONSISTENT_PARTIAL_UNDECIDABLE / RECORDING_MISMATCH / ANNOTATION_REVISION / UNDECIDABLE
    consistent: bool = True
    revise: bool = False
    recommendation: str = "PUBLISH"          # PUBLISH / RESYNTHESIZE / REVISE_ANNOTATION / MANUAL_REVIEW
    basis_categories: list[str] = field(default_factory=list)
    basis_evidence: list[dict] = field(default_factory=list)
    mismatch_categories: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return self.__dict__


def adjudicate_entry(entry_id: str, title: str, author: str,
                     decisions: list[CharDecision]) -> EntryVerdict:
    total = len(decisions)
    aligned = sum(1 for d in decisions if d.alignment.aligned)
    matches = sum(1 for d in decisions if d.decision == "match")
    mism = [d for d in decisions if d.decision == "mismatch"]
    undec = [d for d in decisions if d.decision == "undecidable"]

    mismatch_positions = [d.pos for d in mism]
    undecidable_positions = [d.pos for d in undec]
    cat_counts: dict[str, int] = {}
    for d in mism:
        cat_counts[d.category] = cat_counts.get(d.category, 0) + 1

    # 回库修订依据：初始标注 vs 规则期望的确定性差异（可引用规则与字位）
    basis_cats: list[str] = []
    evidence: list[dict] = []
    for d in decisions:
        cat = _basis_category(d.expected)
        if cat is None:
            continue
        if cat not in basis_cats:
            basis_cats.append(cat)
        audio_corroborates = d.decision == "mismatch"
        evidence.append({
            "pos": d.pos, "char": d.char,
            "initial": d.expected.initial.to_dict(),
            "expected": d.expected.expected.to_dict(),
            "source": d.expected.source,
            "rule_ids": d.expected.rule_ids,
            "conflict": d.expected.conflict,
            "conflict_rules": d.expected.conflict_rules,
            "basis_category": cat,
            "audio_decision": d.decision,
            "audio_category": d.category,
            "audio_corroborates_annotation_error": audio_corroborates,
            "acoustic_detail": d.detail,
        })

    revise = bool(evidence)
    if revise:
        conclusion = "ANNOTATION_REVISION"
        recommendation = "REVISE_ANNOTATION"
        consistent = False  # 该条目录音沿错误标注读出，与独立标准不一致
    elif mism:
        conclusion = "RECORDING_MISMATCH"
        recommendation = "RESYNTHESIZE"
        consistent = False
    elif undec:
        conclusion = "CONSISTENT_PARTIAL_UNDECIDABLE"
        recommendation = "MANUAL_REVIEW_ALIGNMENT"
        consistent = True
    else:
        conclusion = "PUBLISHABLE"
        recommendation = "PUBLISH"
        consistent = True

    return EntryVerdict(
        entry_id=entry_id, title=title, author=author, total_chars=total,
        aligned_count=aligned, match_count=matches,
        mismatch_positions=mismatch_positions,
        undecidable_positions=undecidable_positions,
        conclusion=conclusion, consistent=consistent, revise=revise,
        recommendation=recommendation,
        basis_categories=basis_cats, basis_evidence=evidence,
        mismatch_categories=cat_counts)
