"""Natural-language property parsing and explicit conflict arbitration."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from .errors import (
    E_INPUT_BAD_VALUE,
    E_PROPERTY_DUPLICATE,
    E_PROPERTY_MISSING,
    E_PROPERTY_UNPARSABLE,
    fail,
)


PRIORITY_POLICY: dict[str, int] = {
    "rigidity": 100,
    "aromatic_ring_fraction": 90,
    "solubility": 70,
    "polar_extension": 60,
    "hba": 50,
    "hbd": 50,
    "rotatable_bonds": 40,
    "molecular_weight": 40,
}

KIND_LABELS = {
    "solubility": "水溶性",
    "aromatic_ring_fraction": "芳香环占比",
    "hba": "氢键受体数量",
    "hbd": "氢键供体数量",
    "rigidity": "刚性/平面性",
    "polar_extension": "极性基团舒展度",
    "rotatable_bonds": "可旋转键数量",
    "molecular_weight": "分子量",
}

METRIC_SCALE = {
    "solubility": 1.0,
    "aromatic_ring_fraction": 1.0,
    "hba": 10.0,
    "hbd": 10.0,
    "rigidity": 1.0,
    "polar_extension": 1.0,
    "rotatable_bonds": 10.0,
    "molecular_weight": 500.0,
}

FAMILY = {
    "rigidity": "rigidity",
    "solubility": "solubility",
    "polar_extension": "solubility",
    "aromatic_ring_fraction": "structure",
    "hba": "structure",
    "hbd": "structure",
    "rotatable_bonds": "structure",
    "molecular_weight": "structure",
}

DEFAULT_TARGETS = {
    "solubility": (1.00, 0.30),
    "rigidity": (1.00, 0.30),
    "polar_extension": (1.00, 0.30),
}

KIND_CODE = {
    "solubility": 1,
    "aromatic_ring_fraction": 2,
    "hba": 3,
    "hbd": 4,
    "rigidity": 5,
    "polar_extension": 6,
    "rotatable_bonds": 7,
    "molecular_weight": 8,
}

DIRECTION_CODE = {
    "maximize": 1.0,
    "minimize": -1.0,
    "target": 0.0,
    "upper_bound": 2.0,
    "lower_bound": -2.0,
    "range": 3.0,
}


@dataclass
class Constraint:
    constraint_id: str
    kind: str
    direction: str
    source_text: str
    target: float | None = None
    lower: float | None = None
    upper: float | None = None
    tolerance: float = 0.5
    weight: float = 1.0
    priority: int = 0
    enabled: bool = True
    downranked: bool = False
    zero_weight_reason: str | None = None
    original_weight: float | None = None

    def __post_init__(self) -> None:
        if not self.priority:
            self.priority = PRIORITY_POLICY[self.kind]
        if self.original_weight is None:
            self.original_weight = self.weight

    @property
    def label(self) -> str:
        return KIND_LABELS[self.kind]

    @property
    def family(self) -> str:
        return FAMILY[self.kind]

    @property
    def applied_weight(self) -> float:
        return self.weight if self.enabled else 0.0

    def interval(self) -> tuple[float | None, float | None]:
        if self.direction == "upper_bound":
            return None, self.upper
        if self.direction == "lower_bound":
            return self.lower, None
        if self.direction in {"target", "maximize", "minimize"} and self.target is not None:
            return self.target - self.tolerance, self.target + self.tolerance
        return self.lower, self.upper

    def to_dict(self) -> dict[str, Any]:
        return {
            "constraint_id": self.constraint_id,
            "kind": self.kind,
            "label": self.label,
            "family": self.family,
            "direction": self.direction,
            "target": self.target,
            "lower": self.lower,
            "upper": self.upper,
            "tolerance": round(self.tolerance, 4),
            "weight": round(self.weight, 4),
            "original_weight": round(float(self.original_weight or 0.0), 4),
            "priority": self.priority,
            "enabled": self.enabled,
            "downranked": self.downranked,
            "zero_weight_reason": self.zero_weight_reason,
            "source_text": self.source_text,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "Constraint":
        return cls(
            constraint_id=str(raw["constraint_id"]),
            kind=str(raw["kind"]),
            direction=str(raw["direction"]),
            source_text=str(raw.get("source_text", "")),
            target=None if raw.get("target") is None else float(raw["target"]),
            lower=None if raw.get("lower") is None else float(raw["lower"]),
            upper=None if raw.get("upper") is None else float(raw["upper"]),
            tolerance=float(raw.get("tolerance", 0.5)),
            weight=float(raw.get("weight", 1.0)),
            priority=int(raw.get("priority", PRIORITY_POLICY[str(raw["kind"])])),
            enabled=bool(raw.get("enabled", True)),
            downranked=bool(raw.get("downranked", False)),
            zero_weight_reason=raw.get("zero_weight_reason"),
            original_weight=float(raw.get("original_weight", raw.get("weight", 1.0))),
        )


@dataclass
class ConflictResolution:
    has_conflict: bool = False
    resolved: bool = True
    policy: dict[str, int] = field(default_factory=lambda: dict(PRIORITY_POLICY))
    decisions: list[dict[str, Any]] = field(default_factory=list)
    unresolved: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "has_conflict": self.has_conflict,
            "resolved": self.resolved,
            "policy": self.policy,
            "decisions": self.decisions,
            "unresolved": self.unresolved,
        }


_NUMBER = r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)"
_UPPER_RE = re.compile(
    rf"(?:不超过|不高于|小于等于|≤|<=|最多|最高|上限(?:为|是|约)?)\s*({_NUMBER})\s*([%％]?)"
)
_LOWER_RE = re.compile(
    rf"(?:不低于|不少于|大于等于|≥|>=|至少|最低|下限(?:为|是|约)?)\s*({_NUMBER})\s*([%％]?)"
)
_TARGET_RE = re.compile(
    rf"(?:接近|约为|大约|等于|约|为)\s*({_NUMBER})\s*([%％]?)"
)
_RANGE_RE = re.compile(
    rf"(?:区间(?:为|是|约)?\s*[\[\(（]?)?({_NUMBER})\s*([%％]?)\s*(?:-|~|～|—|–|到|至)\s*({_NUMBER})\s*([%％]?)"
)
_BARE_NUMBER_RE = re.compile(rf"({_NUMBER})\s*([%％]?)")


def _clauses(text: str) -> list[str]:
    normalized = (
        text.replace("（", "(")
        .replace("）", ")")
        .replace("：", ":")
        .replace("，", "、")
        .replace("；", "、")
        .replace(";", "、")
        .replace(",", "、")
        .replace("。", "、")
        .replace("\n", "、")
    )
    return [part.strip() for part in re.split(r"[、]+", normalized) if part.strip()]


def _detect_kinds(clause: str) -> list[str]:
    lowered = clause.lower()
    kinds: list[str] = []
    if re.search(r"氢键受体|hba|hydrogen\s*bond\s*acceptor", clause, re.IGNORECASE):
        kinds.append("hba")
    if re.search(r"氢键供体|hbd|hydrogen\s*bond\s*donor", clause, re.IGNORECASE):
        kinds.append("hbd")
    if re.search(r"芳香环占比|芳环占比|芳香性占比|芳香比例|aromatic\s*(?:ring\s*)?fraction", clause, re.IGNORECASE):
        kinds.append("aromatic_ring_fraction")
    if re.search(r"水溶性|溶解度|solubility", clause, re.IGNORECASE):
        kinds.append("solubility")
    if re.search(r"极性基团", clause) and re.search(r"舒展|外展|伸展|延伸|暴露", clause):
        kinds.append("polar_extension")
    elif re.search(r"polar\s*(?:group)?\s*(?:extension|exposure)|polar\s+groups?\s+(?:extend|exposed)", lowered):
        kinds.append("polar_extension")
    if re.search(r"刚性|平面性|共平面|接近平面|rigidity|planarity|planar", clause, re.IGNORECASE):
        kinds.append("rigidity")
    if re.search(r"可旋转键|rotatable\s*bond", clause, re.IGNORECASE):
        kinds.append("rotatable_bonds")
    if re.search(r"分子量|molecular\s*weight|\bmw\b", clause, re.IGNORECASE):
        kinds.append("molecular_weight")
    return kinds


def _number_match(clause: str) -> tuple[str, float, bool] | None:
    for kind, regex in (("upper", _UPPER_RE), ("lower", _LOWER_RE), ("target", _TARGET_RE)):
        match = regex.search(clause)
        if match:
            value = float(match.group(1))
            is_percent = bool(match.group(2))
            return kind, value, is_percent
    match = _BARE_NUMBER_RE.search(clause)
    if match:
        return "bare", float(match.group(1)), bool(match.group(2))
    return None


def _range_match(clause: str) -> tuple[float, float, bool] | None:
    match = _RANGE_RE.search(clause)
    if not match:
        return None
    try:
        lower = float(match.group(1))
        upper = float(match.group(3))
    except (TypeError, ValueError):
        return None
    if lower > upper:
        lower, upper = upper, lower
    return lower, upper, bool(match.group(2) or match.group(4))


def _scaled_number(kind: str, value: float, is_percent: bool) -> float:
    if not math.isfinite(value):
        fail(E_PROPERTY_UNPARSABLE, "性质数值必须是有限数", value=value)
    if kind == "aromatic_ring_fraction" and is_percent:
        value /= 100.0
    return value


def _parse_kind(clause: str, kind: str, index: int) -> Constraint:
    cid = f"{kind}#{index}"
    found = _number_match(clause)
    range_found = _range_match(clause)

    if kind in {"solubility", "rigidity", "polar_extension"}:
        low_words = re.search(
            r"偏低|较低|降低|下降|减小|减弱|低|weak|low|decrease",
            clause,
            re.IGNORECASE,
        )
        high_words = re.search(
            r"偏高|较高|提高|增强|增加|升高|良好|好|高|strong|high|increase",
            clause,
            re.IGNORECASE,
        )
        if kind == "polar_extension" and re.search(r"舒展|外展|伸展|延伸|暴露|extend|exposed", clause):
            high_words = True
        if range_found is not None:
            lower, upper, is_percent = range_found
            lower = _scaled_number(kind, lower, is_percent)
            upper = _scaled_number(kind, upper, is_percent)
            return Constraint(
                cid,
                kind,
                "range",
                clause,
                lower=lower,
                upper=upper,
                tolerance=max(0.05, (upper - lower) / 2.0),
            )
        if found and found[0] in {"target", "bare", "upper", "lower"}:
            direction_key, value, is_percent = found
            value = _scaled_number(kind, value, is_percent)
            tolerance = max(0.05, abs(value) * 0.2)
            if direction_key == "upper":
                return Constraint(
                    cid,
                    kind,
                    "upper_bound",
                    clause,
                    upper=value,
                    tolerance=tolerance,
                )
            if direction_key == "lower":
                return Constraint(
                    cid,
                    kind,
                    "lower_bound",
                    clause,
                    lower=value,
                    tolerance=tolerance,
                )
            return Constraint(
                cid,
                kind,
                "target",
                clause,
                target=value,
                tolerance=tolerance,
            )
        target, tolerance = DEFAULT_TARGETS[kind]
        if low_words and not high_words:
            target = 1.0 - target
            return Constraint(
                cid,
                kind,
                "minimize",
                clause,
                target=target,
                tolerance=tolerance,
            )
        if high_words or not low_words:
            return Constraint(
                cid,
                kind,
                "maximize",
                clause,
                target=target,
                tolerance=tolerance,
            )
        fail(
            E_PROPERTY_UNPARSABLE,
            f"无法判断约束方向: {clause}",
            clause=clause,
            kind=kind,
        )

    if kind == "aromatic_ring_fraction":
        if range_found is not None:
            lower, upper, is_percent = range_found
            lower = _scaled_number(kind, lower, is_percent)
            upper = _scaled_number(kind, upper, is_percent)
            if lower < 0.0 or upper > 1.0 + 1e-9:
                fail(
                    E_PROPERTY_UNPARSABLE,
                    "芳香环占比区间必须位于 0 到 1 或 0% 到 100%",
                    clause=clause,
                    lower=lower,
                    upper=upper,
                )
            return Constraint(
                cid,
                kind,
                "range",
                clause,
                lower=lower,
                upper=upper,
                tolerance=max(0.02, (upper - lower) / 2.0),
            )
        if found:
            direction_key, value, is_percent = found
            value = _scaled_number(kind, value, is_percent)
            if value > 1.0 + 1e-9:
                fail(
                    E_PROPERTY_UNPARSABLE,
                    "芳香环占比必须位于 0 到 1 或 0% 到 100%",
                    clause=clause,
                    value=value,
                )
            tolerance = max(0.02, value * 0.2)
            if direction_key == "lower":
                return Constraint(
                    cid,
                    kind,
                    "lower_bound",
                    clause,
                    lower=value,
                    tolerance=tolerance,
                )
            if direction_key == "target":
                return Constraint(
                    cid,
                    kind,
                    "target",
                    clause,
                    target=value,
                    tolerance=tolerance,
                )
            if direction_key == "bare" and re.search(r"不低于|至少|大于", clause):
                return Constraint(
                    cid,
                    kind,
                    "lower_bound",
                    clause,
                    lower=value,
                    tolerance=tolerance,
                )
            return Constraint(
                cid,
                kind,
                "upper_bound",
                clause,
                upper=value,
                tolerance=tolerance,
            )
        if re.search(r"不宜过大|不宜过高|不要太大|偏高|过大|过高|too\s+high|large", clause, re.IGNORECASE):
            return Constraint(
                cid,
                kind,
                "upper_bound",
                clause,
                upper=0.40,
                tolerance=0.10,
            )
        if re.search(r"偏低|不宜过小|过低|too\s+low|small", clause, re.IGNORECASE):
            return Constraint(
                cid,
                kind,
                "lower_bound",
                clause,
                lower=0.20,
                tolerance=0.10,
            )
        fail(
            E_PROPERTY_UNPARSABLE,
            f"芳香环占比约束缺少可解析的上限/下限/目标: {clause}",
            clause=clause,
            kind=kind,
        )

    if kind in {"hba", "hbd", "rotatable_bonds", "molecular_weight"}:
        if range_found is not None:
            lower, upper, is_percent = range_found
            lower = _scaled_number(kind, lower, is_percent)
            upper = _scaled_number(kind, upper, is_percent)
            default_tol = max(
                0.25,
                (upper - lower) / 2.0,
                0.75 if kind in {"hba", "hbd"} else 0.5,
            )
            return Constraint(
                cid,
                kind,
                "range",
                clause,
                lower=lower,
                upper=upper,
                tolerance=default_tol,
            )
        if not found:
            fail(
                E_PROPERTY_UNPARSABLE,
                f"{KIND_LABELS[kind]}约束缺少数值: {clause}",
                clause=clause,
                kind=kind,
            )
        direction_key, value, is_percent = found
        value = _scaled_number(kind, value, is_percent)
        default_tol = 0.75 if kind in {"hba", "hbd"} else max(0.5, abs(value) * 0.15)
        if direction_key == "upper":
            return Constraint(
                cid,
                kind,
                "upper_bound",
                clause,
                upper=value,
                tolerance=default_tol,
            )
        if direction_key == "lower":
            return Constraint(
                cid,
                kind,
                "lower_bound",
                clause,
                lower=value,
                tolerance=default_tol,
            )
        if direction_key == "target" or direction_key == "bare":
            return Constraint(
                cid,
                kind,
                "target",
                clause,
                target=value,
                tolerance=default_tol,
            )

    fail(
        E_PROPERTY_UNPARSABLE,
        f"无法解析性质约束: {clause}",
        clause=clause,
        kind=kind,
    )


def _intervals_overlap(
    left: tuple[float | None, float | None],
    right: tuple[float | None, float | None],
) -> bool:
    left_lower, left_upper = left
    right_lower, right_upper = right
    lower = max(x for x in (left_lower, right_lower) if x is not None) if any(
        x is not None for x in (left_lower, right_lower)
    ) else None
    upper = min(x for x in (left_upper, right_upper) if x is not None) if any(
        x is not None for x in (left_upper, right_upper)
    ) else None
    return lower is None or upper is None or lower <= upper + 1e-9


def resolve_conflicts(constraints: list[Constraint]) -> ConflictResolution:
    result = ConflictResolution()
    by_family: dict[str, list[Constraint]] = {}
    for constraint in constraints:
        by_family.setdefault(constraint.family, []).append(constraint)

    rigidity_constraints = [
        c for c in by_family.get("rigidity", []) if c.enabled and c.weight > 0
    ]
    solubility_constraints = [
        c for c in by_family.get("solubility", []) if c.enabled and c.weight > 0
    ]
    if rigidity_constraints and solubility_constraints:
        result.has_conflict = True
        for loser in solubility_constraints:
            reason = (
                f"几何目标冲突：刚性约束要求构象趋近平面的优先级为 "
                f"{PRIORITY_POLICY['rigidity']}，高于{loser.label}约束的优先级 "
                f"{loser.priority}；按预声明策略保留刚性方向，将约束 "
                f"{loser.constraint_id} 的权重置零，不做隐式平均。"
            )
            loser.downranked = True
            loser.original_weight = loser.weight
            loser.weight = 0.0
            loser.zero_weight_reason = reason
            result.decisions.append(
                {
                    "type": "geometric_direction_conflict",
                    "winner": "rigidity",
                    "winner_constraint_ids": [c.constraint_id for c in rigidity_constraints],
                    "winner_priority": PRIORITY_POLICY["rigidity"],
                    "loser": loser.constraint_id,
                    "loser_family": loser.family,
                    "loser_priority": loser.priority,
                    "action": "set_weight_zero",
                    "previous_weight": loser.original_weight,
                    "new_weight": 0.0,
                    "reason": reason,
                }
            )

    by_kind: dict[str, list[Constraint]] = {}
    for constraint in constraints:
        if constraint.enabled:
            by_kind.setdefault(constraint.kind, []).append(constraint)
    for kind, group in by_kind.items():
        if len(group) < 2:
            continue
        for i in range(len(group)):
            for j in range(i + 1, len(group)):
                left, right = group[i], group[j]
                if left.weight == 0 and right.weight == 0:
                    continue
                if not _intervals_overlap(left.interval(), right.interval()):
                    result.has_conflict = True
                    result.resolved = False
                    reason = (
                        f"同一性质 {KIND_LABELS[kind]} 的两个约束 "
                        f"{left.constraint_id} 与 {right.constraint_id} 的可行区间不相交，"
                        "且优先级相同，无法静默取舍。"
                    )
                    detail = {
                        "type": "unresolved_same_property_conflict",
                        "kind": kind,
                        "constraint_ids": [left.constraint_id, right.constraint_id],
                        "intervals": [left.interval(), right.interval()],
                        "reason": reason,
                    }
                    result.unresolved.append(detail)
                    for constraint in (left, right):
                        constraint.enabled = False
                        constraint.downranked = True
                        constraint.zero_weight_reason = reason
    return result


def parse_property_text(text: str) -> tuple[list[Constraint], ConflictResolution]:
    if not isinstance(text, str) or not text.strip():
        fail(E_PROPERTY_UNPARSABLE, "性质文本为空")
    constraints: list[Constraint] = []
    recognized_but_failed: list[dict[str, Any]] = []
    for clause in _clauses(text):
        kinds = _detect_kinds(clause)
        if not kinds:
            continue
        for kind in kinds:
            count = sum(1 for c in constraints if c.kind == kind) + 1
            try:
                constraints.append(_parse_kind(clause, kind, count))
            except Exception as exc:
                if hasattr(exc, "code"):
                    recognized_but_failed.append(
                        {"clause": clause, "kind": kind, "code": exc.code, "message": str(exc)}
                    )
                else:
                    raise
    if not constraints:
        fail(
            E_PROPERTY_UNPARSABLE,
            "性质文本中没有任何可识别的约束",
            text=text,
            recognized_but_failed=recognized_but_failed,
        )
    if recognized_but_failed:
        first = recognized_but_failed[0]
        fail(
            E_PROPERTY_UNPARSABLE,
            first["message"],
            text=text,
            clause=first["clause"],
            kind=first["kind"],
            failures=recognized_but_failed,
        )
    resolution = resolve_conflicts(constraints)
    return constraints, resolution


def load_property_texts(path: str | Path) -> dict[str, str]:
    path = Path(path)
    for candidate_path in (path, Path.cwd() / path):
        if candidate_path.exists():
            path = candidate_path
            break
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        fail(E_PROPERTY_MISSING, f"性质文本文件不存在: {path}", path=str(path))
    except IsADirectoryError:
        fail(E_PROPERTY_MISSING, f"性质文本路径是目录: {path}", path=str(path))
    except OSError as exc:
        fail(E_PROPERTY_MISSING, f"无法读取性质文本文件: {exc}", path=str(path))
    try:
        import json

        data = json.loads(raw)
    except json.JSONDecodeError:
        return _parse_plain_property_text(raw)

    if isinstance(data, str):
        return {"*": data}
    if isinstance(data, dict):
        if isinstance(data.get("properties"), dict):
            data = data["properties"]
        if isinstance(data.get("candidates"), list):
            result: dict[str, str] = {}
            for idx, item in enumerate(data["candidates"]):
                if not isinstance(item, dict) or "id" not in item or "property_text" not in item:
                    fail(
                        E_INPUT_BAD_VALUE,
                        f"properties.candidates[{idx}] 需要 id 和 property_text",
                    )
                if item["id"] in result:
                    fail(E_PROPERTY_DUPLICATE, f"性质文本候选 id 重复: {item['id']}")
                result[str(item["id"])] = str(item["property_text"])
            return result
        result = {}
        for key, value in data.items():
            if not isinstance(value, str):
                fail(E_INPUT_BAD_VALUE, f"性质文本 {key} 必须是字符串")
            result[str(key)] = value
        return result
    if isinstance(data, list):
        result = {}
        for idx, item in enumerate(data):
            if not isinstance(item, dict) or "id" not in item or "property_text" not in item:
                fail(E_INPUT_BAD_VALUE, f"properties[{idx}] 需要 id 和 property_text")
            if str(item["id"]) in result:
                fail(E_PROPERTY_DUPLICATE, f"性质文本候选 id 重复: {item['id']}")
            result[str(item["id"])] = str(item["property_text"])
        return result
    fail(E_INPUT_BAD_VALUE, "性质文本 JSON 格式不受支持", path=str(path))


def _parse_plain_property_text(raw: str) -> dict[str, str]:
    result: dict[str, str] = {}
    current: str | None = None
    buffer: list[str] = []
    for line in raw.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        header = re.fullmatch(r"\[([^\]]+)\]", stripped)
        if header:
            if current is not None:
                result[current] = "；".join(buffer)
            current = header.group(1).strip()
            if current in result:
                fail(E_PROPERTY_DUPLICATE, f"性质文本候选 id 重复: {current}")
            buffer = []
            continue
        if ":" in stripped and current is None:
            key, value = stripped.split(":", 1)
            if key.strip() and value.strip():
                result[key.strip()] = value.strip()
                continue
        if current is None:
            current = "*"
        buffer.append(stripped)
    if current is not None:
        result[current] = "；".join(buffer)
    if not result:
        fail(E_PROPERTY_UNPARSABLE, "性质文本文件为空或格式不可识别")
    return result


def property_text_for(constraints: Iterable[Constraint]) -> str:
    return "；".join(constraint.source_text for constraint in constraints)
