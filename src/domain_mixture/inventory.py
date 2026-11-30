"""语料清单校验、领域汇总与结构化分布报告。"""

from __future__ import annotations

from typing import Any

from .errors import ErrorCode, MixtureError

NORMALIZED_TOL = 1e-6


def validate_inventory(inventory: dict, targets: dict | None = None) -> None:
    """校验清单与目标比例，失败时抛 :class:`MixtureError`，不进入训练。"""
    sources = inventory.get("sources")
    if not isinstance(sources, list) or not sources:
        raise MixtureError(ErrorCode.EMPTY_CORPUS, "语料清单为空，未发现任何来源。")

    seen_sources: set[str] = set()
    seen_domains: set[str] = set()
    for record in sources:
        if not isinstance(record, dict):
            raise MixtureError(
                ErrorCode.INVALID_SOURCE_RECORD, f"来源记录必须是对象，实际为 {type(record)!r}。"
            )
        source_id = record.get("source_id")
        if not source_id:
            raise MixtureError(
                ErrorCode.INVALID_SOURCE_RECORD,
                f"来源记录缺少 source_id 字段：{record!r}。",
            )
        if source_id in seen_sources:
            raise MixtureError(
                ErrorCode.INVALID_SOURCE_RECORD, f"来源标识重复：{source_id}。"
            )
        seen_sources.add(source_id)
        domain = record.get("domain")
        if not isinstance(domain, str) or not domain.strip():
            raise MixtureError(
                ErrorCode.DOMAIN_MISSING, f"来源 {source_id} 存在领域缺失。"
            )
        seen_domains.add(domain)
        token_count = record.get("token_count")
        if not isinstance(token_count, int) or isinstance(token_count, bool):
            raise MixtureError(
                ErrorCode.INVALID_SOURCE_RECORD,
                f"来源 {source_id} 的 token_count 必须为整数。",
            )
        if token_count <= 0:
            raise MixtureError(
                ErrorCode.ZERO_TOKEN_SOURCE,
                f"来源 {source_id} 的 token 数为 {token_count}，无法参与采样。",
            )
        doc_count = record.get("doc_count")
        if not isinstance(doc_count, int) or doc_count <= 0:
            raise MixtureError(
                ErrorCode.INVALID_SOURCE_RECORD,
                f"来源 {source_id} 的 doc_count 必须为正整数。",
            )

    if targets is not None:
        if "baseline" in targets or "adjusted" in targets:
            for name in ("baseline", "adjusted"):
                if name in targets:
                    _validate_target(name, targets[name], seen_domains)
        else:
            _validate_target("target", targets, seen_domains)


def _validate_target(name: str, target: Any, known_domains: set[str]) -> None:
    if not isinstance(target, dict) or not target:
        raise MixtureError(
            ErrorCode.TARGET_NOT_NORMALIZED, f"目标比例 {name} 必须是非空映射。"
        )
    missing = known_domains - set(target)
    if missing:
        raise MixtureError(
            ErrorCode.TARGET_DOMAIN_MISMATCH,
            f"目标比例 {name} 缺少领域：{sorted(missing)}。",
        )
    extra = set(target) - known_domains
    if extra:
        raise MixtureError(
            ErrorCode.TARGET_DOMAIN_MISMATCH,
            f"目标比例 {name} 含未知领域：{sorted(extra)}。",
        )
    total = 0.0
    for domain, value in target.items():
        if not isinstance(value, (int, float)) or isinstance(value, bool) or value < 0:
            raise MixtureError(
                ErrorCode.TARGET_NOT_NORMALIZED,
                f"目标比例 {name}.{domain} 必须为非负数值。",
            )
        total += float(value)
    if abs(total - 1.0) > NORMALIZED_TOL:
        raise MixtureError(
            ErrorCode.TARGET_NOT_NORMALIZED,
            f"目标比例 {name} 之和为 {total:.6f}，未归一化到 1.0。",
        )


def _direction(actual: float, target: float) -> str:
    if abs(actual - target) <= NORMALIZED_TOL:
        return "keep"
    return "upsample" if target > actual else "downsample"


def build_distribution_report(inventory: dict, target: dict) -> dict:
    """按领域汇总文档数/token 数，对比目标比例给出偏差与采样方向。"""
    sources = inventory["sources"]
    total_docs = sum(s["doc_count"] for s in sources)
    total_tokens = sum(s["token_count"] for s in sources)

    domain_agg: dict[str, dict] = {}
    for source in sources:
        agg = domain_agg.setdefault(
            source["domain"],
            {"doc_count": 0, "token_count": 0, "sources": []},
        )
        agg["doc_count"] += source["doc_count"]
        agg["token_count"] += source["token_count"]
        agg["sources"].append(source["source_id"])

    domain_rows = []
    for domain in sorted(domain_agg):
        agg = domain_agg[domain]
        actual = agg["token_count"] / total_tokens
        target_share = float(target[domain])
        deviation = target_share - actual
        domain_rows.append(
            {
                "domain": domain,
                "sources": agg["sources"],
                "doc_count": agg["doc_count"],
                "token_count": agg["token_count"],
                "actual_share": actual,
                "target_share": target_share,
                "absolute_deviation": abs(deviation),
                "signed_deviation": deviation,
                "direction": _direction(actual, target_share),
            }
        )

    source_rows = [
        {
            "source_id": s["source_id"],
            "domain": s["domain"],
            "doc_count": s["doc_count"],
            "token_count": s["token_count"],
            "actual_token_share": s["token_count"] / total_tokens,
            "actual_doc_share": s["doc_count"] / total_docs,
        }
        for s in sources
    ]
    return {
        "total_doc_count": total_docs,
        "total_token_count": total_tokens,
        "domain_report": domain_rows,
        "source_report": source_rows,
    }
