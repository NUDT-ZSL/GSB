"""检修描述 JSONL 的中文缺陷事件抽取。

采用有序正则规则 + 跨度重叠消解：
1. 先在每条描述中找出所有缺陷类型锚点（更具体的类型规则优先匹配）；
2. 对重叠锚点保留最长（最具体）匹配，避免“制动盘裂纹”被误判为通用裂纹；
3. 在同一分句内抽取严重程度等级（数字等级优先，中文程度词兜底）
   与发生里程（支持 km/公里/万 km/万公里 与千分位）；
4. 缺失等级或里程的事件保留 None，交由 ingest 进入隔离表。

本模块只依赖标准库 re/json/dataclasses。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, asdict
from typing import Any, Optional


# 缺陷类型目录（id, 中文标签, 锚点正则）。顺序即优先级：越具体越靠前。
TYPE_RULES: list[tuple[str, str, str]] = [
    (
        "brake_disc_crack",
        "制动盘裂纹",
        r"制动盘[\s\S]{0,6}?(?:裂纹|裂损|横裂|开裂)",
    ),
    (
        "axle_crack",
        "车轴裂纹",
        r"(?:车轴(?:轴颈|轮座)?|轴颈|轮座)[\s\S]{0,6}?(?:裂纹|横裂|裂损|开裂)",
    ),
    (
        "diameter_diff",
        "轮径差",
        r"轮径(?:差|偏差)(?:值)?",
    ),
    (
        "rim_wear",
        "轮缘磨耗",
        r"轮缘厚度|轮缘(?:磨耗|磨损|偏磨|超限)",
    ),
    (
        "tread_wear",
        "踏面磨耗",
        r"踏面(?:磨耗|磨损|碾宽|磨耗量)",
    ),
    (
        "tread_flat",
        "踏面擦伤扁疤",
        r"踏面(?:擦伤|扁疤|剥离|凹坑|擦伤深度|扁疤深度)|擦伤深度|扁疤深度",
    ),
    (
        "crack",
        "轮对裂纹",
        r"(?:轮对|轮辋|轮芯)?[\s\S]{0,4}?(?:横向裂纹|纵向裂纹|裂纹|横裂|裂损)",
    ),
]

# 严重程度：数字等级优先。
SEVERITY_NUM_PATTERNS = [
    re.compile(r"严重程度\s*[：:]?\s*(?:为|是)?\s*([1-4])\s*级"),
    re.compile(r"(?:严重度|等级|级别)\s*[：:]?\s*([1-4])\s*级"),
    re.compile(r"([1-4])\s*级(?:缺陷|故障|伤损)"),
]

SEVERITY_WORD_MAP = {
    "危急": 4,
    "紧急": 4,
    "严重": 3,
    "重度": 3,
    "中等": 2,
    "中度": 2,
    "轻微": 1,
    "轻度": 1,
    "一般": 1,
}

# 里程：数字 + 可选单位；“万”单位换算为 km。
MILEAGE_PATTERN = re.compile(
    r"(?:发生里程|累计里程|运行里程|走行里程|里程)\s*[：:]?\s*"
    r"([0-9][0-9,]*(?:\.[0-9]+)?)\s*"
    r"(万公里|万km|万KM|万千米|km|KM|公里|千米)?"
)

# 分句边界：分号、句号、换行；逗号在模板中用于同一事件内部，不切分。
CLAUSE_SPLIT = re.compile(r"[；;。\n\r]+")


@dataclass
class DefectEvent:
    wheel_id: str
    record_id: str
    phase: str  # current / history
    date: str
    defect_type: str
    type_label: str
    severity: Optional[int]
    mileage_km: Optional[int]
    snippet: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def parse_mileage(raw_number: str, unit: Optional[str]) -> Optional[int]:
    """把里程文本解析为整数公里；无法解析返回 None。"""
    try:
        value = float(raw_number.replace(",", ""))
    except (ValueError, AttributeError):
        return None
    if unit:
        unit_lower = unit.lower()
        if unit in ("万公里", "万千米") or unit_lower in ("万km",):
            value *= 10000.0
        elif unit in ("公里", "千米", "km", "KM") or unit_lower == "km":
            pass
    else:
        # 无单位时按 km 处理（人工数据均显式带单位或使用 km 数值）。
        pass
    return int(round(value))


def extract_severity(clause: str) -> Optional[int]:
    """在分句内抽取严重程度等级；数字等级优先，中文词兜底。"""
    for pattern in SEVERITY_NUM_PATTERNS:
        match = pattern.search(clause)
        if match:
            return int(match.group(1))
    # 中文程度词：取在文本中最后出现的最强? 这里取映射中最先命中的等级，
    # 但为避免“严重程度”等固定搭配误判，要求词前不是“程度”。
    best: Optional[int] = None
    for word, level in SEVERITY_WORD_MAP.items():
        for match in re.finditer(re.escape(word), clause):
            before = clause[max(0, match.start() - 2):match.start()]
            if before.endswith("程度"):
                continue
            # 多词并存时取更高等级（描述通常只含一个评定词）。
            if best is None or level > best:
                best = level
    return best


def extract_mileage(clause: str) -> Optional[int]:
    match = MILEAGE_PATTERN.search(clause)
    if not match:
        return None
    return parse_mileage(match.group(1), match.group(2))


def _resolve_type_anchors(clause: str) -> list[tuple[int, int, str]]:
    """返回分句内互不重叠的类型锚点 (start, end, type_id)。

    重叠时保留跨度更长的匹配（通常是更具体的类型）。
    """
    anchors: list[tuple[int, int, str]] = []
    for type_id, _label, pattern in TYPE_RULES:
        for match in re.finditer(pattern, clause):
            anchors.append((match.start(), match.end(), type_id))
    anchors.sort(key=lambda item: (item[0], -(item[1] - item[0])))
    resolved: list[tuple[int, int, str]] = []
    for start, end, type_id in anchors:
        if resolved and start < resolved[-1][1]:
            # 与已保留锚点重叠：若当前匹配更长则替换。
            prev_start, prev_end, prev_type = resolved[-1]
            if (end - start) > (prev_end - prev_start):
                resolved[-1] = (start, end, type_id)
            continue
        resolved.append((start, end, type_id))
    return resolved


def extract_events_from_text(
    text: str,
    wheel_id: str,
    record_id: str,
    phase: str,
    date: str = "",
) -> list[DefectEvent]:
    """从一条描述文本抽取全部缺陷事件。"""
    events: list[DefectEvent] = []
    seen: set[tuple[str, Optional[int], Optional[int]]] = set()
    for clause in CLAUSE_SPLIT.split(text):
        clause = clause.strip()
        if not clause:
            continue
        severity = extract_severity(clause)
        mileage = extract_mileage(clause)
        for start, end, type_id in _resolve_type_anchors(clause):
            label = dict((t[0], t[1]) for t in TYPE_RULES)[type_id]
            snippet = clause if len(clause) <= 160 else clause[:157] + "..."
            dedup_key = (type_id, severity, mileage)
            if dedup_key in seen:
                continue
            seen.add(dedup_key)
            events.append(
                DefectEvent(
                    wheel_id=wheel_id,
                    record_id=record_id,
                    phase=phase,
                    date=date,
                    defect_type=type_id,
                    type_label=label,
                    severity=severity,
                    mileage_km=mileage,
                    snippet=snippet,
                )
            )
    return events


def extract_records(records: list[dict[str, Any]]) -> list[DefectEvent]:
    """对 JSONL 解析出的记录列表批量抽取。"""
    events: list[DefectEvent] = []
    for record in records:
        events.extend(
            extract_events_from_text(
                str(record.get("text", "")),
                str(record.get("wheel_id", "")),
                str(record.get("record_id", "")),
                str(record.get("phase", "current")),
                str(record.get("date", "")),
            )
        )
    return events
