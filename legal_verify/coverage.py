"""Exact character-coverage support judgment.

The judgment is deliberately lexical and deterministic: the answer claim is
split into punctuation-delimited assertion units and each unit must appear as
an exact contiguous substring of the resolved clause text (after NFKC and
whitespace normalization).  No similarity/embedding score is ever used to
promote a tier.  Position out of range and empty clause text are forced to
``不支持`` with an explicit reason.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from . import SUPPORT_LABELS

MIN_SUBSTANTIVE_UNIT = 2
SPLIT_PATTERN = re.compile(
    r"[\s，。；、,.;：:！!？?（）()【】\[\]「」『』“”‘’\"'\-—…·~～]+"
)


def normalize_text(value: str) -> str:
    return unicodedata.normalize("NFKC", str(value or ""))


def split_claim_units(claim: str) -> list[str]:
    normalized = normalize_text(claim)
    return [unit for unit in SPLIT_PATTERN.split(normalized) if unit]


@dataclass
class CoverageResult:
    label: str
    ratio: float
    covered_units: int
    total_units: int
    reason: str
    evidence: list[dict[str, Any]] = field(default_factory=list)
    evidence_text: str = ""
    available_positions: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "support_label": self.label,
            "coverage_ratio": round(float(self.ratio), 4),
            "covered_units": self.covered_units,
            "total_units": self.total_units,
            "support_reason": self.reason,
            "coverage_evidence": self.evidence_text,
            "evidence_spans": self.evidence,
            "available_positions": self.available_positions,
        }


def _snippet(text: str, pos: int, unit: str, radius: int = 14) -> str:
    start = max(0, pos - radius)
    end = min(len(text), pos + len(unit) + radius)
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(text) else ""
    return f"{prefix}{text[start:end]}{suffix}"


def resolve_clause(version: dict[str, Any] | None, cited_position: Any) -> tuple[dict[str, Any] | None, str | None, list[str]]:
    """Resolve the cited position inside a version's provisions.

    Returns ``(clause, error, available_locators)``.  A numeric position is a
    1-based clause index; a string is matched against ``locator`` exactly
    (whitespace-insensitive).
    """
    if version is None:
        return None, "裁定版本不存在，无法核对条款正文", []
    provisions = version.get("provisions") or version.get("clauses") or []
    locators = [str(clause.get("locator", f"第{index + 1}款")) for index, clause in enumerate(provisions)]
    if not provisions:
        return None, "所选版本未登记任何条款正文", locators
    if isinstance(cited_position, int) and not isinstance(cited_position, bool):
        if cited_position < 1 or cited_position > len(provisions):
            return None, (
                f"被引位置序号 {cited_position} 越界：该版本仅登记 {len(provisions)} 个条款"
                f"（可用位置：{'、'.join(locators)}）"
            ), locators
        return provisions[cited_position - 1], None, locators
    wanted = str(cited_position or "").strip()
    for clause, locator in zip(provisions, locators):
        if wanted == locator.strip() or wanted.replace(" ", "") == locator.replace(" ", ""):
            return clause, None, locators
    return None, (
        f"被引位置“{wanted}”越界：所选版本 {version.get('version_no')} 仅登记位置 "
        f"{'、'.join(locators)}"
    ), locators


def exact_coverage(claim: str, clause_text: str) -> CoverageResult:
    """Compute exact character coverage of ``claim`` by ``clause_text``."""
    clause_original = str(clause_text or "")
    clause_norm = normalize_text(clause_original)
    units = split_claim_units(claim)
    total_units = len(units)
    if not clause_original.strip():
        return CoverageResult(
            label=SUPPORT_LABELS[2],
            ratio=0.0,
            covered_units=0,
            total_units=total_units,
            reason="被引版本对应位置的条款正文为空，无法进行精确字符覆盖核对，归入不支持",
        )
    if total_units == 0:
        return CoverageResult(
            label=SUPPORT_LABELS[2],
            ratio=0.0,
            covered_units=0,
            total_units=0,
            reason="回答主张为空，没有可核对的字符单元，归入不支持",
        )
    claim_mask = np.zeros(sum(len(unit) for unit in units), dtype=bool)
    cursor = 0
    evidence: list[dict[str, Any]] = []
    covered_count = 0
    substantive_covered = False
    for unit in units:
        length = len(unit)
        pos_norm = clause_norm.find(unit)
        covered = pos_norm >= 0
        if covered:
            claim_mask[cursor:cursor + length] = True
            covered_count += 1
            if length >= MIN_SUBSTANTIVE_UNIT:
                substantive_covered = True
            search_text = clause_original
            pos_original = search_text.find(unit)
            snippet_text = _snippet(search_text if pos_original >= 0 else clause_norm,
                                   pos_original if pos_original >= 0 else pos_norm, unit)
            evidence.append(
                {
                    "claim_unit": unit,
                    "matched": True,
                    "match_position": pos_norm,
                    "evidence_snippet": snippet_text,
                }
            )
        else:
            evidence.append(
                {
                    "claim_unit": unit,
                    "matched": False,
                    "match_position": None,
                    "evidence_snippet": "",
                }
            )
        cursor += length
    ratio = float(claim_mask.mean()) if claim_mask.size else 0.0
    covered_snippets = [item["evidence_snippet"] for item in evidence if item["matched"]]
    evidence_text = " ｜ ".join(covered_snippets)
    if ratio >= 1.0 - 1e-9 and covered_count == total_units and substantive_covered:
        label = SUPPORT_LABELS[0]
        reason = (
            f"主张拆分为 {total_units} 个字符单元，全部在被引条款正文中找到精确连续子串"
            f"（字符覆盖率 {ratio:.0%}），条款精确覆盖回答主张"
        )
    elif substantive_covered and ratio > 0.0:
        uncovered = [item["claim_unit"] for item in evidence if not item["matched"]]
        label = SUPPORT_LABELS[1]
        reason = (
            f"{covered_count}/{total_units} 个主张单元被条款精确覆盖（字符覆盖率 {ratio:.1%}），"
            f"但存在未覆盖单元：{'；'.join(uncovered)}，故仅部分支持；不依据文本相似提升档位"
        )
    else:
        label = SUPPORT_LABELS[2]
        reason = (
            f"主张的 {total_units} 个字符单元均未在条款正文中找到长度≥{MIN_SUBSTANTIVE_UNIT} 的"
            f"精确连续覆盖（字符覆盖率 {ratio:.1%}），不得因文本相似判定支持"
        )
    return CoverageResult(
        label=label,
        ratio=ratio,
        covered_units=covered_count,
        total_units=total_units,
        reason=reason,
        evidence=evidence,
        evidence_text=evidence_text,
    )


def evaluate_position_coverage(
    version: dict[str, Any] | None,
    cited_position: Any,
    claim: str,
) -> CoverageResult:
    """Position resolution first, then exact coverage against the clause."""
    clause, error, locators = resolve_clause(version, cited_position)
    if error is not None:
        return CoverageResult(
            label=SUPPORT_LABELS[2],
            ratio=0.0,
            covered_units=0,
            total_units=len(split_claim_units(claim)),
            reason=error,
            available_positions=locators,
        )
    result = exact_coverage(claim, clause.get("text", ""))
    result.available_positions = locators
    return result
