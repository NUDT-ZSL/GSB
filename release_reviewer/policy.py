"""Admission policy loading, validation and deterministic evaluation."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable

from .canonical import read_json
from .findings import sort_findings


class PolicyError(ValueError):
    """Raised when the admission policy or allowlist is structurally invalid."""


def load_policy(path: Path) -> dict[str, Any]:
    try:
        policy = read_json(path)
    except FileNotFoundError as exc:
        raise PolicyError(f"准入策略文件不存在: {path}") from exc
    except Exception as exc:  # noqa: BLE001 - surface a precise configuration error
        raise PolicyError(f"准入策略 JSON 无法解析: {exc}") from exc
    validate_policy(policy)
    return policy


def validate_policy(policy: dict[str, Any]) -> None:
    if not isinstance(policy, dict):
        raise PolicyError("准入策略必须是 JSON 对象")

    decision = policy.get("decision")
    if not isinstance(decision, dict):
        raise PolicyError("准入策略缺少 decision 段")
    ranks = decision.get("ranks")
    if not isinstance(ranks, dict):
        raise PolicyError("准入策略缺少 decision.ranks")
    for name in ("admit", "manual_review", "isolate"):
        if name not in ranks or not isinstance(ranks[name], int):
            raise PolicyError(f"decision.ranks 缺少整数等级: {name}")
    if not ranks["admit"] < ranks["manual_review"] < ranks["isolate"]:
        raise PolicyError("decision.ranks 必须满足 admit < manual_review < isolate")
    if decision.get("default") != "admit":
        raise PolicyError("decision.default 必须为 admit")

    precedence = policy.get("precedence")
    if not isinstance(precedence, dict):
        raise PolicyError("准入策略缺少 precedence 段")
    if precedence.get("mode") != "maximum_strictness":
        raise PolicyError("precedence.mode 必须为 maximum_strictness")
    if precedence.get("manual_review_cannot_be_upgraded") is not True:
        raise PolicyError("必须启用 manual_review_cannot_be_upgraded")

    signature = policy.get("signature")
    if not isinstance(signature, dict):
        raise PolicyError("准入策略缺少 signature 段")
    required_fields = signature.get("required_covered_fields")
    if not isinstance(required_fields, list) or not required_fields:
        raise PolicyError("signature.required_covered_fields 必须是非空列表")
    trusted_keys = signature.get("trusted_keys")
    if not isinstance(trusted_keys, dict) or not trusted_keys:
        raise PolicyError("signature.trusted_keys 必须是非空对象")
    for key_id, key_hex in trusted_keys.items():
        if not isinstance(key_id, str) or not key_id:
            raise PolicyError("签名密钥标识必须是非空字符串")
        if not isinstance(key_hex, str):
            raise PolicyError(f"签名密钥 {key_id} 不是十六进制字符串")
        try:
            key_bytes = bytes.fromhex(key_hex)
        except ValueError as exc:
            raise PolicyError(f"签名密钥 {key_id} 不是合法十六进制") from exc
        if len(key_bytes) != int(signature.get("value_bytes", 32)):
            raise PolicyError(f"签名密钥 {key_id} 长度与 value_bytes 不一致")

    rules = policy.get("rules")
    if not isinstance(rules, list) or not rules:
        raise PolicyError("准入策略 rules 必须是非空列表")
    seen_ids: set[str] = set()
    for index, rule in enumerate(rules):
        if not isinstance(rule, dict):
            raise PolicyError(f"rules[{index}] 必须是对象")
        rule_id = rule.get("id")
        if not isinstance(rule_id, str) or not rule_id:
            raise PolicyError(f"rules[{index}].id 必须是非空字符串")
        if rule_id in seen_ids:
            raise PolicyError(f"策略条款编号重复: {rule_id}")
        seen_ids.add(rule_id)
        outcome = rule.get("outcome")
        if outcome not in ranks:
            raise PolicyError(f"策略条款 {rule_id} 的 outcome 非法: {outcome}")
        if not isinstance(rule.get("finding"), (str, list)) and rule.get("finding") is not None:
            raise PolicyError(f"策略条款 {rule_id} 的 finding 必须是字符串或列表")


def load_allowlist(path: Path) -> dict[str, Any]:
    try:
        allowlist = read_json(path)
    except FileNotFoundError as exc:
        raise PolicyError(f"依赖白名单文件不存在: {path}") from exc
    except Exception as exc:  # noqa: BLE001
        raise PolicyError(f"依赖白名单 JSON 无法解析: {exc}") from exc
    validate_allowlist(allowlist)
    return allowlist


def validate_allowlist(allowlist: dict[str, Any]) -> None:
    if not isinstance(allowlist, dict):
        raise PolicyError("依赖白名单必须是 JSON 对象")
    dependencies = allowlist.get("dependencies")
    if not isinstance(dependencies, list):
        raise PolicyError("依赖白名单缺少 dependencies 列表")
    seen: set[str] = set()
    for index, entry in enumerate(dependencies):
        if not isinstance(entry, dict):
            raise PolicyError(f"dependencies[{index}] 必须是对象")
        name = entry.get("name")
        if not isinstance(name, str) or not name:
            raise PolicyError(f"dependencies[{index}].name 必须是非空字符串")
        if name in seen:
            raise PolicyError(f"依赖白名单名称重复: {name}")
        seen.add(name)
        versions = entry.get("versions")
        if not isinstance(versions, list) or not versions:
            raise PolicyError(f"依赖白名单 {name} 缺少 versions")
        if not all(isinstance(item, str) and item for item in versions):
            raise PolicyError(f"依赖白名单 {name} 的 versions 必须是非空字符串列表")
        clause_id = entry.get("clause_id")
        if not isinstance(clause_id, str) or not clause_id:
            raise PolicyError(f"依赖白名单 {name} 缺少 clause_id")


def outcome_rank(policy: dict[str, Any], outcome: str) -> int:
    return int(policy["decision"]["ranks"][outcome])


def _as_spec_list(value: Any) -> list[str]:
    if value is None:
        return ["*"]
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [str(item) for item in value]
    return []


def rule_matches(
    rule: dict[str, Any],
    finding: dict[str, Any],
    artifact_meta: dict[str, Any],
) -> bool:
    stages = _as_spec_list(rule.get("stage"))
    if "*" not in stages and finding.get("stage") not in stages:
        return False

    finding_specs = _as_spec_list(rule.get("finding"))
    if "*" not in finding_specs and finding.get("code") not in finding_specs:
        return False

    field_in = rule.get("field_in")
    if isinstance(field_in, list) and finding.get("field") not in field_in:
        return False

    error_in = rule.get("error_code_in")
    if isinstance(error_in, list) and finding.get("error_code") not in error_in:
        return False

    artifact_ids = rule.get("artifact_ids")
    if isinstance(artifact_ids, list) and artifact_meta.get("artifact_id") not in artifact_ids:
        return False

    artifact_classes = rule.get("artifact_classes")
    if (
        isinstance(artifact_classes, list)
        and artifact_meta.get("artifact_class") not in artifact_classes
    ):
        return False

    dependency_name_in = rule.get("dependency_name_in")
    if isinstance(dependency_name_in, list):
        dependency = finding.get("dependency") or {}
        if dependency.get("name") not in dependency_name_in:
            return False

    return True


def _clause_from_rule(
    rule: dict[str, Any], policy: dict[str, Any], rule_index: int
) -> dict[str, Any]:
    outcome = str(rule["outcome"])
    return {
        "rule_id": rule["id"],
        "outcome": outcome,
        "rank": outcome_rank(policy, outcome),
        "clause": str(rule.get("clause", "")),
        "rule_index": rule_index,
        "fallback": False,
    }


def evaluate(
    policy: dict[str, Any],
    findings: Iterable[dict[str, Any]],
    artifact_meta: dict[str, Any],
) -> dict[str, Any]:
    """Apply all matching policy rules and return a deterministic decision.

    The final outcome is the maximum strictness rank of every matching clause.
    This is the single fixed precedence rule for combinations such as
    "signature valid + provenance anomaly" or "signature valid + out-of-policy
    dependency".  Manual review can therefore never be silently upgraded to
    admit.
    """

    ordered_findings = sort_findings(findings)
    rules = policy["rules"]
    per_finding: list[dict[str, Any]] = []
    aggregated: dict[str, dict[str, Any]] = {}

    for finding_index, finding in enumerate(ordered_findings):
        matched = False
        for rule_index, rule in enumerate(rules):
            if not rule_matches(rule, finding, artifact_meta):
                continue
            matched = True
            clause = _clause_from_rule(rule, policy, rule_index)
            per_finding.append(
                {
                    "finding_index": finding_index,
                    "rule_id": clause["rule_id"],
                    "outcome": clause["outcome"],
                    "rank": clause["rank"],
                    "clause": clause["clause"],
                    "fallback": False,
                }
            )
            bucket = aggregated.setdefault(
                clause["rule_id"],
                {
                    **clause,
                    "finding_codes": set(),
                    "fields": set(),
                    "error_codes": set(),
                },
            )
            bucket["finding_codes"].add(finding.get("code", ""))
            bucket["fields"].add(finding.get("field", ""))
            bucket["error_codes"].add(finding.get("error_code", ""))

        if not matched:
            fallback_outcome = "isolate"
            fallback = {
                "rule_id": "POL-UNMAPPED-FAILCLOSED",
                "outcome": fallback_outcome,
                "rank": outcome_rank(policy, fallback_outcome),
                "clause": "任何未映射的发现均按失败关闭原则隔离",
                "rule_index": len(rules),
                "fallback": True,
            }
            per_finding.append(
                {
                    "finding_index": finding_index,
                    "rule_id": fallback["rule_id"],
                    "outcome": fallback["outcome"],
                    "rank": fallback["rank"],
                    "clause": fallback["clause"],
                    "fallback": True,
                }
            )
            bucket = aggregated.setdefault(
                fallback["rule_id"],
                {
                    **fallback,
                    "finding_codes": set(),
                    "fields": set(),
                    "error_codes": set(),
                },
            )
            bucket["finding_codes"].add(finding.get("code", ""))
            bucket["fields"].add(finding.get("field", ""))
            bucket["error_codes"].add(finding.get("error_code", ""))

    if not ordered_findings:
        decision_cfg = policy["decision"]
        aggregated["__default__"] = {
            "rule_id": decision_cfg.get("default_clause", "POL-DEFAULT-ADMIT"),
            "outcome": "admit",
            "rank": outcome_rank(policy, "admit"),
            "clause": decision_cfg.get(
                "default_clause_text", "未触发任何负面发现，按默认准入条款放行"
            ),
            "rule_index": -1,
            "fallback": False,
            "finding_codes": set(),
            "fields": set(),
            "error_codes": set(),
        }

    clauses: list[dict[str, Any]] = []
    for item in aggregated.values():
        clauses.append(
            {
                "rule_id": item["rule_id"],
                "outcome": item["outcome"],
                "rank": int(item["rank"]),
                "clause": item["clause"],
                "rule_index": int(item["rule_index"]),
                "fallback": bool(item["fallback"]),
                "finding_codes": sorted(item["finding_codes"]),
                "fields": sorted(item["fields"]),
                "error_codes": sorted(item["error_codes"]),
            }
        )
    clauses.sort(key=lambda item: (-item["rank"], item["rule_index"], item["rule_id"]))

    outcomes = {item["outcome"] for item in clauses}
    decision = max(clauses, key=lambda item: (item["rank"], -item["rule_index"]))
    decision_name = decision["outcome"]
    conflict = len(outcomes) > 1

    # Explicit invariant: manual_review must never be reduced to admit.
    if "manual_review" in outcomes and decision_name == "admit":
        decision_name = "manual_review"

    return {
        "decision": decision_name,
        "decision_rank": outcome_rank(policy, decision_name),
        "clauses": clauses,
        "conflict": conflict,
        "resolution": "maximum_strictness" if conflict else "single_outcome",
        "per_finding_rules": per_finding,
        "finding_count": len(ordered_findings),
    }
