"""Version-aware code-domain normalization."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .errors import ParamNormalizeError


@dataclass
class NormalizationOutcome:
    field: str
    raw: Any
    domain: str
    version: int
    codes: list[str] = field(default_factory=list)
    canonical_keys: list[str] = field(default_factory=list)
    matched_labels: list[str] = field(default_factory=list)
    normalization_kind: str = "DIRECT_CODE_OR_ALIAS"

    def to_dict(self) -> dict[str, Any]:
        return {
            "field": self.field,
            "raw": self.raw,
            "domain": self.domain,
            "version": self.version,
            "codes": self.codes,
            "canonical_keys": self.canonical_keys,
            "matched_labels": self.matched_labels,
            "normalization_kind": self.normalization_kind,
        }


def _case_key(value: Any) -> str:
    return str(value).strip().casefold()


def normalize_value(domain: dict[str, Any], raw: Any, field_name: str,
                     version: int, version_code: str,
                     domain_name: str | None = None) -> NormalizationOutcome:
    domain_name = domain_name or domain.get("name", "CODE_DOMAIN")
    if isinstance(raw, (list, tuple)):
        raw_values = list(raw)
        original_raw = list(raw)
    else:
        raw_values = [raw]
        original_raw = raw

    entries = domain.get("entries", [])
    code_set = {str(entry["code"]) for entry in entries}
    lookup: dict[str, dict[str, Any]] = {}
    for entry in entries:
        for candidate in [entry.get("code"), entry.get("label"), *entry.get("aliases", [])]:
            if candidate is None:
                continue
            lookup.setdefault(_case_key(candidate), entry)

    expansions = domain.get("alias_expansions", {}) or {}
    expansion_lookup = {_case_key(alias): codes for alias, codes in expansions.items()}

    outcome = NormalizationOutcome(
        field=field_name,
        raw=original_raw,
        domain=domain_name,
        version=version,
    )
    seen_codes: set[str] = set()
    seen_canonical: set[str] = set()

    for value in raw_values:
        if value is None or str(value).strip() == "":
            raise ParamNormalizeError(
                field_name, value, version, version_code, domain_name,
                reason="参数值为空",
            )
        key = _case_key(value)
        if key in expansion_lookup:
            codes = list(expansion_lookup[key])
            missing = [code for code in codes if code not in code_set]
            if missing:
                raise ParamNormalizeError(
                    field_name, value, version, version_code, domain_name,
                    reason=f"别名展开目标编码不存在: {missing}",
                )
            outcome.normalization_kind = "ALIAS_EXPANSION"
            for code in codes:
                if code not in seen_codes:
                    seen_codes.add(code)
                    outcome.codes.append(code)
                    entry = next((item for item in entries if str(item["code"]) == code), None)
                    canonical = entry.get("canonical", code) if entry else code
                    if canonical not in seen_canonical:
                        seen_canonical.add(canonical)
                        outcome.canonical_keys.append(canonical)
                    if entry and entry.get("label") not in outcome.matched_labels:
                        outcome.matched_labels.append(str(entry.get("label")))
            continue

        entry = lookup.get(key)
        if entry is None:
            raise ParamNormalizeError(
                field_name, value, version, version_code, domain_name,
                reason="该写法不是当前版本编码、标签或登记别名",
            )
        code = str(entry["code"])
        canonical = str(entry.get("canonical", code))
        if code not in seen_codes:
            seen_codes.add(code)
            outcome.codes.append(code)
        if canonical not in seen_canonical:
            seen_canonical.add(canonical)
            outcome.canonical_keys.append(canonical)
        label = str(entry.get("label", code))
        if label not in outcome.matched_labels:
            outcome.matched_labels.append(label)

    if not outcome.codes:
        raise ParamNormalizeError(
            field_name, original_raw, version, version_code, domain_name,
            reason="归一化结果为空",
        )
    return outcome
