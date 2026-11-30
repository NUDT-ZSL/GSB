from __future__ import annotations

import re
from dataclasses import dataclass, field

from .models import (
    STATE_NORMAL,
    STATE_RECHECK,
    STATE_RECOVERED,
    STATE_REPAIR,
    ActionEvent,
    DefectEvent,
    Sentence,
    UnrecognizedItem,
    WorkOrder,
)
from .normalization import (
    DEFECT_ALIASES,
    DEFECT_PATTERN,
    find_axle_mentions,
    find_wheel_mentions,
)
from .time_normalizer import normalize_time


_SENTENCE_ENDINGS = "。！？!?；;\n"
_DEFECT_RE = re.compile(DEFECT_PATTERN)
_LEVEL_RE = re.compile(
    r"(?:判定为|评定为|定为|属于|达到|为)?\s*"
    r"(?P<level>一级|二级|三级|[IⅠ]{1,3}\s*级|[一二三1-3]\s*级)"
)
_MAINTENANCE_RE = re.compile(r"镟修|更换|维修|打磨|焊修|修复|机加工")
_RECHECK_RE = re.compile(r"探伤复检|探伤|复检|复测|复查")
_NORMAL_RESULT_RE = re.compile(
    r"(?:结果|状态|外观|情况)?\s*(?:为|显示|均|恢复正常|恢复为)?\s*"
    r"(?:正常|合格|通过|无异常|未见异常|良好)"
)
_INSPECTION_RE = re.compile(r"检查|入段|核对|确认|验收|状态|外观")
_DEFECT_CUE_RE = re.compile(
    r"发现|存在|出现|可见|有一处|一处|判定为[一二三1-3]级缺陷|缺陷"
)
_UNSUPPORTED_DEFECT_RE = re.compile(r"凹坑|烧伤|压痕|磨耗|缺损|掉块|变形|锈蚀|毛刺")
_NEGATION_RE = re.compile(r"未|没有|无需|不需|免于|不必|不|无法|不能|无")

_DIMENSION_LABEL_MAP = {
    "长度": "length_mm",
    "长": "length_mm",
    "宽度": "width_mm",
    "宽": "width_mm",
    "深度": "depth_mm",
    "深": "depth_mm",
    "直径": "diameter_mm",
    "高度": "height_mm",
    "高": "height_mm",
}
_DIMENSION_RE = re.compile(
    r"(?P<label>长度|宽度|深度|直径|高度|长|宽|深|高)\s*"
    r"(?:约|为|是|达到|：|:)?\s*"
    r"(?P<value>\d+(?:\.\d+)?)\s*(?P<unit>mm|毫米|cm|厘米)",
    re.IGNORECASE,
)
_GENERIC_DIMENSION_RE = re.compile(
    r"(?P<a>\d+(?:\.\d+)?)\s*(?P<unit_a>mm|毫米|cm|厘米)?\s*"
    r"[xX×*]\s*(?P<b>\d+(?:\.\d+)?)\s*(?P<unit_b>mm|毫米|cm|厘米)?\s*"
    r"(?:[xX×*]\s*(?P<c>\d+(?:\.\d+)?)\s*(?P<unit_c>mm|毫米|cm|厘米)?)?"
)

_UNKNOWN_TYPE_STOPWORDS = {
    "缺陷",
    "损伤",
    "故障",
    "异常",
    "问题",
    "痕迹",
    "情况",
    "一处",
    "部位",
    "表面",
    "踏面",
    "轮对",
    "处理",
    "维修",
}
_NEGATIVE_DEFECT_CUE_RE = re.compile(
    r"(?:未见|未发现|未见明显|没有发现|无|不存在|排除)"
    r"[^，,；;。]{0,10}(?:缺陷|异常|损伤|擦伤|剥离|裂纹|凹坑|烧伤|压痕|磨耗)"
)


@dataclass
class ExtractionResult:
    work_order: WorkOrder
    defects: list[DefectEvent] = field(default_factory=list)
    actions: list[ActionEvent] = field(default_factory=list)
    unrecognized: list[UnrecognizedItem] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "work_order_id": self.work_order.work_order_id,
            "source": self.work_order.path,
            "inspection_date": (
                self.work_order.inspection_date.isoformat()
                if self.work_order.inspection_date
                else None
            ),
            "wheel_ids": list(self.work_order.wheel_ids),
            "defects": [event.to_dict() for event in self.defects],
            "actions": [event.to_dict() for event in self.actions],
            "unrecognized": [item.to_dict() for item in self.unrecognized],
        }


@dataclass
class _RawAction:
    start: int
    end: int
    kind: str
    action: str
    state: str
    detail: dict
    sentence: Sentence


def iter_sentences(text: str) -> list[Sentence]:
    sentences: list[Sentence] = []
    start = 0
    index = 0
    while index < len(text):
        if text[index] in _SENTENCE_ENDINGS:
            end = index + 1
            chunk = text[start:end]
            if chunk.strip():
                sentences.append(Sentence(chunk, start, end))
            next_start = end
            while next_start < len(text) and text[next_start] in " \t\r\n":
                next_start += 1
            start = next_start
            index = next_start
            continue
        index += 1
    if start < len(text):
        chunk = text[start:]
        if chunk.strip():
            sentences.append(Sentence(chunk, start, len(text)))
    return sentences


def _convert_to_mm(value: str, unit: str | None) -> float:
    number = float(value)
    if unit in {"cm", "厘米"}:
        number *= 10
    return round(number, 4)


def extract_dimensions(text: str) -> dict[str, float]:
    dimensions: dict[str, float] = {}
    for match in _DIMENSION_RE.finditer(text):
        key = _DIMENSION_LABEL_MAP[match.group("label")]
        if key not in dimensions:
            dimensions[key] = _convert_to_mm(match.group("value"), match.group("unit"))
    if dimensions:
        return dimensions

    generic = _GENERIC_DIMENSION_RE.search(text)
    if generic:
        unit = (
            generic.group("unit_a")
            or generic.group("unit_b")
            or generic.group("unit_c")
        )
        keys = ("length_mm", "width_mm", "depth_mm")
        values = (generic.group("a"), generic.group("b"), generic.group("c"))
        for key, value in zip(keys, values):
            if value is None:
                continue
            dimensions[key] = _convert_to_mm(value, unit)
    return dimensions


def extract_level(text: str) -> int | None:
    match = _LEVEL_RE.search(text)
    if not match:
        return None
    raw = re.sub(r"\s*级$", "", match.group("level")).strip()
    mapping = {
        "一": 1,
        "二": 2,
        "三": 3,
        "1": 1,
        "2": 2,
        "3": 3,
        "I": 1,
        "II": 2,
        "III": 3,
        "Ⅰ": 1,
        "Ⅱ": 2,
        "Ⅲ": 3,
    }
    return mapping.get(raw)


def _nearest_axle(mentions, position: int):
    if not mentions:
        return None
    before = [mention for mention in mentions if mention.start <= position]
    if before:
        return max(before, key=lambda mention: mention.start)
    return min(mentions, key=lambda mention: mention.start)


def _clause_bounds(text: str, position: int) -> tuple[int, int]:
    delimiters = "，,；;。！？!?"
    start = max(text.rfind(delimiter, 0, position) for delimiter in delimiters) + 1
    ends = [
        index
        for delimiter in delimiters
        if (index := text.find(delimiter, position)) >= 0
    ]
    return start, min(ends) if ends else len(text)


def _has_negation(text: str, start: int, window: int = 6) -> bool:
    clause_start = max(
        text.rfind("，", 0, start),
        text.rfind(",", 0, start),
        text.rfind("；", 0, start),
        text.rfind(";", 0, start),
        text.rfind("。", 0, start),
    ) + 1
    prefix = text[max(clause_start, start - window) : start]
    return bool(_NEGATION_RE.search(prefix))


def _find_action_matches(sentence: Sentence) -> list[_RawAction]:
    text = sentence.text
    actions: list[_RawAction] = []
    seen_recheck_spans: list[tuple[int, int]] = []

    for match in _RECHECK_RE.finditer(text):
        if _has_negation(text, match.start(), 5):
            continue
        if any(start <= match.start() < end for start, end in seen_recheck_spans):
            continue
        actions.append(
            _RawAction(
                start=match.start(),
                end=match.end(),
                kind="recheck",
                action=match.group(0),
                state=STATE_RECHECK,
                detail={"action_text": match.group(0)},
                sentence=sentence,
            )
        )
        seen_recheck_spans.append((match.start(), match.end()))

    for match in _MAINTENANCE_RE.finditer(text):
        if _has_negation(text, match.start(), 7):
            continue
        if text.startswith("探伤", match.start()):
            continue
        actions.append(
            _RawAction(
                start=match.start(),
                end=match.end(),
                kind="maintenance",
                action=match.group(0),
                state=STATE_REPAIR,
                detail={"action_text": match.group(0)},
                sentence=sentence,
            )
        )

    for match in _NORMAL_RESULT_RE.finditer(text):
        if _has_negation(text, match.start(), 5):
            continue
        prior_recheck = [
            action
            for action in actions
            if action.kind == "recheck" and action.start < match.start()
        ]
        prior_maintenance = [
            action
            for action in actions
            if action.kind == "maintenance" and action.start < match.start()
        ]
        if prior_recheck:
            actions.append(
                _RawAction(
                    start=match.start(),
                    end=match.end(),
                    kind="recovery",
                    action="复检结果正常",
                    state=STATE_RECOVERED,
                    detail={
                        "result": match.group(0).strip(),
                        "after_recheck": prior_recheck[-1].action,
                    },
                    sentence=sentence,
                )
            )
        elif prior_maintenance:
            actions.append(
                _RawAction(
                    start=match.start(),
                    end=match.end(),
                    kind="recovery",
                    action="维修后结果正常",
                    state=STATE_RECOVERED,
                    detail={
                        "result": match.group(0).strip(),
                        "after_maintenance": prior_maintenance[-1].action,
                        "note": "未明确出现独立复检动作",
                    },
                    sentence=sentence,
                )
            )
        elif "恢复" in text[max(0, match.start() - 8) : match.end()]:
            actions.append(
                _RawAction(
                    start=match.start(),
                    end=match.end(),
                    kind="recovery",
                    action="恢复结果正常",
                    state=STATE_RECOVERED,
                    detail={
                        "result": match.group(0).strip(),
                        "note": "未明确出现维修或复检动作",
                    },
                    sentence=sentence,
                )
            )
        elif _INSPECTION_RE.search(text[: match.start() + 2]):
            actions.append(
                _RawAction(
                    start=match.start(),
                    end=match.end(),
                    kind="normal",
                    action="检查结果正常",
                    state=STATE_NORMAL,
                    detail={"result": match.group(0).strip()},
                    sentence=sentence,
                )
            )

    unique: dict[tuple[int, str], _RawAction] = {}
    for action in actions:
        unique[(action.start, action.kind)] = action
    return sorted(
        unique.values(),
        key=lambda action: (
            action.start,
            {"normal": 0, "maintenance": 1, "recheck": 2, "recovery": 3}[action.kind],
        ),
    )


def _extract_unknown_candidate(text: str) -> str | None:
    patterns = (
        re.compile(
            r"(?:发现|存在|出现|可见|有)\s*(?:一处|两处|三处|若干)?\s*"
            r"([\u4e00-\u9fff]{2,6}?)(?=，|,|。|；|;|$|判定)"
        ),
        re.compile(r"(?:一处|两处|三处)([\u4e00-\u9fff]{2,6})"),
    )
    for pattern in patterns:
        for match in pattern.finditer(text):
            candidate = match.group(1).strip()
            candidate = re.sub(r"^(?:长约|宽约|深约).*", "", candidate)
            if not candidate:
                continue
            if candidate in DEFECT_ALIASES:
                continue
            if any(stopword in candidate for stopword in _UNKNOWN_TYPE_STOPWORDS):
                continue
            return candidate
    return None


def _wheel_for_position(
    work_order: WorkOrder,
    wheel_mentions: list[tuple[str, int, int]],
    local_position: int,
) -> str | None:
    before = [mention for mention in wheel_mentions if mention[2] <= local_position]
    if before:
        return before[-1][0]
    if wheel_mentions:
        return wheel_mentions[0][0]
    return work_order.primary_wheel_id


def extract_work_order(work_order: WorkOrder) -> ExtractionResult:
    result = ExtractionResult(work_order=work_order)
    narrative = work_order.narrative
    sentences = iter_sentences(narrative)
    wheel_mentions = find_wheel_mentions(narrative)
    raw_actions: list[_RawAction] = []
    pending_defects: list[tuple[DefectEvent, Sentence, int]] = []

    for sentence in sentences:
        local = sentence.text
        all_type_matches = list(_DEFECT_RE.finditer(local))
        type_matches = [
            match
            for match in all_type_matches
            if not _has_negation(local, match.start(), 12)
        ]
        axle_mentions = find_axle_mentions(local)
        sentence_levels = {
            level
            for match in _LEVEL_RE.finditer(local)
            if (level := extract_level(match.group(0))) is not None
        }
        sentence_events: list[tuple[DefectEvent, int, int]] = []
        for index, match in enumerate(type_matches):
            event_wheel = _wheel_for_position(
                work_order,
                wheel_mentions,
                sentence.start + match.start(),
            )
            normalized_wheel = event_wheel
            window_start = type_matches[index - 1].end() if index else 0
            window_end = type_matches[index + 1].start() if index + 1 < len(type_matches) else len(local)
            window = local[window_start:window_end]
            clause_start, clause_end = _clause_bounds(local, match.start())
            clause = local[clause_start:clause_end]
            dimensions = extract_dimensions(clause) or extract_dimensions(window)
            level = extract_level(clause) or extract_level(window)
            if level is None and len(sentence_levels) == 1:
                level = next(iter(sentence_levels))
            axle = _nearest_axle(axle_mentions, match.start())

            if normalized_wheel is None:
                result.unrecognized.append(
                    UnrecognizedItem(
                        work_order_id=work_order.work_order_id,
                        wheel_id=None,
                        reason="无法确定轮对编号，未生成时间线事件",
                        evidence=sentence.text.strip(),
                        evidence_start=work_order.narrative_start + sentence.start,
                        evidence_end=work_order.narrative_start + sentence.end,
                        candidate_type=DEFECT_ALIASES.get(match.group(0), match.group(0)),
                        candidate_axle=axle.raw if axle else None,
                    )
                )
                continue

            if axle is None:
                result.unrecognized.append(
                    UnrecognizedItem(
                        work_order_id=work_order.work_order_id,
                        wheel_id=normalized_wheel,
                        reason="识别到缺陷类型，但未找到轴位（如“第三轴左侧”）",
                        evidence=sentence.text.strip(),
                        evidence_start=work_order.narrative_start + sentence.start,
                        evidence_end=work_order.narrative_start + sentence.end,
                        candidate_type=DEFECT_ALIASES.get(match.group(0), match.group(0)),
                    )
                )
                continue

            defect = DefectEvent(
                event_id="",
                work_order_id=work_order.work_order_id,
                wheel_id=normalized_wheel,
                defect_type=DEFECT_ALIASES.get(match.group(0), match.group(0)),
                axle=axle.raw,
                axle_normalized=axle.canonical,
                dimensions_mm=dimensions,
                level=level,
                evidence=sentence.text.strip(),
                evidence_start=work_order.narrative_start + sentence.start,
                evidence_end=work_order.narrative_start
                + sentence.start
                + len(sentence.text.rstrip()),
                type_start=work_order.narrative_start + sentence.start + match.start(),
                type_end=work_order.narrative_start + sentence.start + match.end(),
                time=normalize_time(
                    sentence.text,
                    match.start(),
                    work_order.inspection_date,
                ),
            )
            pending_defects.append((defect, sentence, match.start()))
            result.defects.append(defect)
            sentence_events.append((defect, clause_start, clause_end))

        grouped_events: dict[tuple[int, int], list[DefectEvent]] = {}
        for defect, clause_start, clause_end in sentence_events:
            grouped_events.setdefault((clause_start, clause_end), []).append(defect)
        for group in grouped_events.values():
            if len(group) < 2:
                continue
            shared_dimensions = next(
                (event.dimensions_mm for event in group if event.dimensions_mm),
                None,
            )
            if shared_dimensions:
                for event in group:
                    if not event.dimensions_mm:
                        event.dimensions_mm = dict(shared_dimensions)

        if not type_matches and (
            _DEFECT_CUE_RE.search(local) or _UNSUPPORTED_DEFECT_RE.search(local)
        ):
            candidate = _extract_unknown_candidate(local)
            if candidate is None:
                unsupported = _UNSUPPORTED_DEFECT_RE.search(local)
                if unsupported and not _has_negation(local, unsupported.start(), 12):
                    candidate = unsupported.group(0)
            negative_or_known = candidate is None and (
                all_type_matches
                or _NEGATIVE_DEFECT_CUE_RE.search(local)
                or re.search(r"正常|合格|无异常|未见异常", local)
            )
            if not negative_or_known:
                axle = _nearest_axle(axle_mentions, len(local) // 2)
                normalized_wheel = _wheel_for_position(
                    work_order,
                    wheel_mentions,
                    sentence.start + max(0, len(local) // 2),
                )
                if candidate is None:
                    reason = (
                        "检测到缺陷描述线索，但缺陷类型无法识别"
                        "（支持擦伤、剥离、裂纹）"
                    )
                else:
                    reason = (
                        f"缺陷类型“{candidate}”不在支持范围"
                        "（支持擦伤、剥离、裂纹）"
                    )
                result.unrecognized.append(
                    UnrecognizedItem(
                        work_order_id=work_order.work_order_id,
                        wheel_id=normalized_wheel,
                        reason=reason,
                        evidence=sentence.text.strip(),
                        evidence_start=work_order.narrative_start + sentence.start,
                        evidence_end=work_order.narrative_start + sentence.end,
                        candidate_type=candidate,
                        candidate_axle=axle.raw if axle else None,
                    )
                )

        raw_actions.extend(_find_action_matches(sentence))

    combined: list[tuple[int, int, object, Sentence]] = []
    for defect, sentence, position in pending_defects:
        combined.append((sentence.start + position, 0, defect, sentence))
    for action in raw_actions:
        combined.append((action.sentence.start + action.start, 1, action, action.sentence))
    combined.sort(key=lambda item: (item[0], item[1]))

    last_known_dates = {}
    for sequence, (_, _, item, sentence) in enumerate(combined, start=1):
        if isinstance(item, DefectEvent):
            local_position = item.type_start - work_order.narrative_start - sentence.start
            reference_date = last_known_dates.get(item.wheel_id or "")
            item.time = normalize_time(
                sentence.text,
                local_position,
                work_order.inspection_date,
                reference_date=reference_date,
            )
            item.time.sequence = sequence * 10
            if item.time.date_value is not None and item.wheel_id:
                last_known_dates[item.wheel_id] = item.time.date_value
            defect_index = result.defects.index(item) + 1
            item.event_id = f"{work_order.work_order_id}-D{defect_index:03d}"
            continue

        action = item
        assert isinstance(action, _RawAction)
        event_wheel = _wheel_for_position(
            work_order,
            wheel_mentions,
            action.sentence.start + action.start,
        )
        if event_wheel is None:
            result.unrecognized.append(
                UnrecognizedItem(
                    work_order_id=work_order.work_order_id,
                    wheel_id=None,
                    reason="识别到检修动作，但无法确定轮对编号",
                    evidence=action.sentence.text.strip(),
                    evidence_start=work_order.narrative_start + action.sentence.start,
                    evidence_end=work_order.narrative_start + action.sentence.end,
                )
            )
            continue
        normalized_time = normalize_time(
            action.sentence.text,
            action.start,
            work_order.inspection_date,
            reference_date=last_known_dates.get(event_wheel),
        )
        normalized_time.sequence = sequence * 10
        if normalized_time.date_value is not None:
            last_known_dates[event_wheel] = normalized_time.date_value
        action_event = ActionEvent(
            event_id=f"{work_order.work_order_id}-A{sequence:03d}",
            work_order_id=work_order.work_order_id,
            wheel_id=event_wheel,
            kind=action.kind,
            action=action.action,
            state=action.state,
            evidence=action.sentence.text.strip(),
            evidence_start=work_order.narrative_start + action.sentence.start,
            evidence_end=work_order.narrative_start
            + action.sentence.start
            + len(action.sentence.text.rstrip()),
            action_start=work_order.narrative_start + action.sentence.start + action.start,
            action_end=work_order.narrative_start + action.sentence.start + action.end,
            detail=action.detail,
            time=normalized_time,
        )
        result.actions.append(action_event)

    result.actions.sort(key=lambda event: (event.time.sequence if event.time else 0, event.action_start))
    return result
