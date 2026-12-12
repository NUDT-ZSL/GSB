from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any, Iterable

from .domain import (
    AliasEntry,
    build_alias_index,
    find_unknown_seat_mentions,
    resolve_alias,
    seat_bucket,
)
from .lexer import (
    CHINESE_NUM_CHARS,
    normalize_rate_hint,
    normalize_time_hint,
    tokenize,
)
from .model import (
    ActionMatch,
    Athlete,
    AthleteMention,
    RateMention,
    Record,
    SpeedMention,
    TimeMention,
    Token,
)
from .textutil import chinese_to_int, clean_space, nfkc


DEFAULT_ACTION_LABELS = {
    "rate_up": "提桨频",
    "rate_down": "降桨频",
    "rate_hold": "稳住桨频",
    "paddle_drop": "掉桨",
    "form_fail": "动作跟不上",
    "rhythm_not_back": "节奏未恢复",
    "rhythm_back": "节奏恢复",
}

DEFAULT_SPEED_LABELS = {
    "up": "船速上升",
    "down": "船速下降",
    "stable": "船速稳定",
    "none": "船速未响应",
}

RATE_STATE_LABELS = {
    "drop": "掉桨",
    "up": "提频",
    "down": "降频",
    "hold": "稳住",
}

_SUBJECT_STOPWORDS = {
    "桨频", "桨", "船速", "航速", "艇速", "速度", "节奏", "动作", "心率",
    "呼吸", "船", "艇", "训练", "记录", "情况", "状态", "表现", "后半程",
    "前半程", "最后", "分钟", "开始", "结束", "全队", "大家", "队员",
    "桨手", "划手", "今天", "昨日", "当日", "上午", "下午", "晚间",
}


@dataclass
class ExtractionContext:
    athletes: list[Athlete]
    alias_index: dict[str, list[AliasEntry]]
    by_id: dict[str, Athlete]
    by_name: dict[str, Athlete]
    labels: dict[str, dict[str, str]] = field(default_factory=dict)

    @classmethod
    def build(cls, athletes: Iterable[Athlete], labels: dict[str, dict[str, str]] | None = None) -> "ExtractionContext":
        athlete_list = list(athletes)
        index, by_id, by_name = build_alias_index(athlete_list)
        return cls(athlete_list, index, by_id, by_name, labels or {})


def _clause_ranges(text: str, tokens: list[Token]) -> list[tuple[int, int, list[int]]]:
    ranges: list[tuple[int, int, list[int]]] = []
    start = 0
    for tok in tokens:
        if tok.kind == "punct" and tok.form in "，。；;！!？?、,.;:：\n\r":
            if start < tok.start:
                ranges.append((start, tok.start, [t.index for t in tokens if t.start >= start and t.end <= tok.start]))
            start = tok.end
    if start < len(text):
        ranges.append((start, len(text), [t.index for t in tokens if t.start >= start]))
    if not ranges:
        ranges.append((0, len(text), [t.index for t in tokens]))
    return ranges


def _clause_for_char(ranges: list[tuple[int, int, list[int]]], pos: int) -> tuple[int, int, list[int]]:
    for r in ranges:
        if r[0] <= pos < r[1]:
            return r
    if ranges:
        return min(ranges, key=lambda r: abs(r[0] - pos))
    return (pos, pos, [])


def _number_value(token: Token) -> int | None:
    if token.kind != "number":
        return None
    if token.meta.get("int") is not None:
        return int(token.meta["int"])
    raw = str(token.meta.get("value", token.form)).replace(",", "")
    try:
        value = float(raw)
    except ValueError:
        return chinese_to_int(raw)
    return int(value) if value.is_integer() else None


def _rate_context_ok(tokens: list[Token], idx: int) -> tuple[bool, int | None, int | None]:
    """判断数字 token 是否处于桨频语境；返回 (是否, 语境内起点, 终点)。"""
    token = tokens[idx]
    start, end = token.start, token.end
    next_tokens = tokens[idx + 1 : idx + 3]
    prev_tokens = tokens[max(0, idx - 6) : idx]
    next_forms = [t.form for t in next_tokens]
    prev_forms = [t.form for t in prev_tokens]
    next_kinds = [t.kind for t in next_tokens]
    unit_after = False
    for t in next_tokens:
        if t.start > token.end + 2:
            break
        if t.form in ("桨", "桨频", "次", "频") or str(t.meta.get("upper", "")).upper() == "SPM":
            unit_after = True
            end = t.end
            break
    if str(next_forms[0]).upper() == "SPM" if next_forms else False:
        unit_after = True
        end = next_tokens[0].end
    prev_unit = False
    for t in reversed(prev_tokens):
        if token.start - t.end > 4:
            break
        if t.form in ("桨频", "次", "频") or str(t.meta.get("upper", "")).upper() == "SPM":
            prev_unit = True
            break
        if t.kind == "action":
            action: ActionMatch = t.meta.get("action")
            if action and action.code in {"rate_up", "rate_down", "rate_hold"}:
                prev_unit = True
                break
            if action and action.code == "paddle_drop":
                prev_unit = True
                break
    if unit_after or prev_unit:
        return True, start, end
    # 中文数字后紧跟“桨/频”，即使有空格也已经由 next_tokens 覆盖。
    # 兼容“34桨/三十四桨”。
    text_tail = ""
    if idx + 1 < len(tokens) and tokens[idx + 1].start <= token.end + 2:
        text_tail = tokens[idx + 1].form
    if text_tail in ("桨", "浆", "桨频", "频", "次"):
        return True, start, tokens[idx + 1].end
    # 无单位时只接受明确的桨频动词。
    action_before = None
    for t in prev_tokens:
        if t.kind == "action":
            action_before = t.meta.get("action")
    if action_before and action_before.code in {"rate_up", "rate_down", "rate_hold"}:
        return True, start, end
    return False, start, end


def find_rate_mentions(tokens: list[Token], start: int, end: int) -> list[RateMention]:
    out: list[RateMention] = []
    for idx, token in enumerate(tokens):
        if token.start < start or token.end > end:
            continue
        if token.kind == "number":
            ok, span_start, span_end = _rate_context_ok(tokens, idx)
            if not ok:
                continue
            value = _number_value(token)
            if value is None or value < 8 or value > 80:
                continue
            token_ids = [token.index]
            for t in tokens[idx + 1 : idx + 3]:
                if t.start < span_end and t.end <= span_end:
                    token_ids.append(t.index)
            out.append(
                RateMention(
                    start=span_start,
                    end=span_end,
                    surface=clean_space("".join(t.form for t in tokens if t.start <= span_start and t.end >= span_end) or token.form),
                    value=value,
                    state="numeric",
                    token_ids=token_ids,
                )
            )
        elif token.kind == "rate_state":
            out.append(
                RateMention(
                    start=token.start,
                    end=token.end,
                    surface=token.form,
                    value=None,
                    state=str(token.meta.get("rate_state", "drop")),
                    token_ids=[token.index],
                )
            )
        elif token.kind == "latin" and str(token.meta.get("upper", "")).upper() == "SPM":
            # SPM 后面的数字。
            for nxt in tokens[idx + 1 : idx + 3]:
                if nxt.kind == "number":
                    value = _number_value(nxt)
                    if value is not None:
                        out.append(RateMention(token.start, nxt.end, f"{token.form}{nxt.form}", value, "numeric", [token.index, nxt.index]))
                    break
    return out


def _choose_rate(mentions: list[RateMention], action: ActionMatch) -> RateMention | None:
    if not mentions:
        return None
    before = [m for m in mentions if m.start <= action.anchor_start]
    after = [m for m in mentions if m.start > action.anchor_start]
    if action.code in {"rate_up", "rate_down", "rate_hold"}:
        preferred = after or before
    else:
        preferred = before or after
    return min(preferred, key=lambda m: abs(m.start - action.anchor_start))


def _choose_time(mentions: list[TimeMention], base: TimeMention | None, action: ActionMatch,
                 clause_start: int, clause_end: int) -> TimeMention | None:
    same = [t for t in mentions if t.start >= clause_start and t.end <= clause_end]
    before_same = [t for t in same if t.start <= action.anchor_start]
    if before_same:
        return max(before_same, key=lambda t: t.start)
    after_same = [t for t in same if t.start > action.anchor_start]
    if after_same and after_same[0].start - action.anchor_end <= 12:
        return after_same[0]
    before_all = [t for t in mentions if t.start <= action.anchor_start]
    if before_all:
        return max(before_all, key=lambda t: t.start)
    after_all = [t for t in mentions if t.start > action.anchor_start]
    if after_all and after_all[0].start - action.anchor_end <= 18:
        return after_all[0]
    return base


def _choose_athlete(mentions: list[AthleteMention], base: AthleteMention | None,
                    action: ActionMatch) -> tuple[AthleteMention | None, AthleteMention | None]:
    before = [m for m in mentions if m.start <= action.anchor_start]
    if before:
        nearest = max(before, key=lambda m: (m.start, m.end))
        # 全局称谓重名但记录级字段已指明队员时，以记录级字段消歧，不猜测。
        if nearest.ambiguous and base is not None and not nearest.unknown:
            nearest.athlete_id = base.athlete_id
            nearest.athlete_name = base.athlete_name
            nearest.seat = base.seat
            nearest.seat_id = base.seat_id
            nearest.ambiguous = False
            return nearest, nearest
        return (None if nearest.unknown or nearest.ambiguous else nearest), nearest
    return base, base


def _unknown_subject_mentions(text: str, tokens: list[Token], actions: list[ActionMatch],
                              times: list[TimeMention], speeds: list[SpeedMention],
                              known: list[AthleteMention],
                              clauses: list[tuple[int, int, list[int]]]) -> list[AthleteMention]:
    """识别明确出现但名册无法匹配的短姓名式主语，阻断向上一话题的误继承。"""
    occupied = [(m.start, m.end) for m in known if m.start < m.end]
    occupied += [(t.start, t.end) for t in times]
    occupied += [(s.start, s.end) for s in speeds]
    occupied += [(a.start, a.end) for a in actions]
    action_starts = [a.start for a in actions]
    out: list[AthleteMention] = []
    for idx, token in enumerate(tokens):
        if token.kind not in ("char", "word") or token.pos not in ("NN", "NR", "X"):
            continue
        form = token.form
        if not (2 <= len(form) <= 4 and all("\u4e00" <= ch <= "\u9fff" for ch in form)):
            continue
        if form in _SUBJECT_STOPWORDS or any(word in form for word in _SUBJECT_STOPWORDS):
            continue
        if any(a < token.end and token.start < b for a, b in occupied):
            continue
        clause = _clause_for_char(clauses, token.start)
        next_real = next(
            (t for t in tokens[idx + 1 :] if t.kind not in ("punct",)),
            None,
        )
        next_action = next((a for a in actions if a.start > token.end), None)
        looks_subject = False
        if next_real and next_real.form in ("在", "把", "将", "从", "对", "跟", "向", "朝"):
            looks_subject = True
        elif next_action is not None and next_action.start - token.end <= 10:
            looks_subject = True
        prev_real = next(
            (t for t in reversed(tokens[:idx]) if t.kind not in ("punct",)), None
        )
        starts_clause = token.start - clause[0] <= 2
        after_time = prev_real is not None and prev_real.kind == "time"
        after_boundary = prev_real is not None and prev_real.kind == "punct"
        if looks_subject and (starts_clause or after_time or after_boundary):
            out.append(
                AthleteMention(
                    start=token.start,
                    end=token.end,
                    surface=form,
                    athlete_id=None,
                    athlete_name=None,
                    seat=None,
                    seat_id=None,
                    unknown=True,
                    matched_alias="",
                )
            )
    return out


def _event_id(record: Record, action: ActionMatch, ordinal: int) -> str:
    raw = f"{record.record_id}|{record.sequence_id}|{action.start}|{action.end}|{action.code}|{ordinal}"
    return "ev-" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _label(mapping: dict[str, str], key: str, default: str) -> str:
    return mapping.get(key) or default


class Extractor:
    def __init__(self, context: ExtractionContext):
        self.ctx = context
        self.labels = context.labels
        self.seat_labels = self.labels.get("seat", {})
        self.athlete_labels = self.labels.get("athlete", {})
        self.learned_action_surfaces: dict[str, dict[str, str]] = self.labels.get("action_surface", {})

    def parse_record(self, record: Record) -> dict[str, Any]:
        tokens, actions, times, speeds, mentions = tokenize(record.text, self.ctx.alias_index)
        if self.learned_action_surfaces:
            blocked_initial = [(a.start, a.end) for a in actions] + [(t.start, t.end) for t in times] + [(s.start, s.end) for s in speeds]
            for key, item in self.learned_action_surfaces.items():
                surface = item.get("surface", "")
                if not surface:
                    continue
                start = 0
                while True:
                    pos = record.text.find(surface, start)
                    if pos < 0:
                        break
                    end = pos + len(surface)
                    start = end
                    if any(a < end and pos < b for a, b in blocked_initial):
                        continue
                    token_ids = [t.index for t in tokens if t.start < end and t.end > pos]
                    if token_ids:
                        actions.append(
                            ActionMatch(
                                code=f"surface:{key}",
                                start=pos,
                                end=end,
                                surface=surface,
                                anchor_start=token_ids and tokens[token_ids[0]].start or pos,
                                anchor_end=token_ids and tokens[token_ids[-1]].end or end,
                                anchor=surface,
                                token_ids=token_ids,
                            )
                        )
            actions.sort(key=lambda a: a.start)
        unknown = find_unknown_seat_mentions(record.text, self.ctx.alias_index, mentions)
        mentions.extend(unknown)
        mentions.sort(key=lambda m: (m.start, m.end))
        # 明显落在船速响应或时间短语内的动词不再单独建事件。
        blocked = [(s.start, s.end) for s in speeds] + [(t.start, t.end) for t in times]
        actions = [
            a for a in actions
            if a.token_ids and not any(b0 <= a.anchor_start < b1 or b0 < a.anchor_end <= b1 for b0, b1 in blocked)
        ]

        base_athlete = resolve_alias(record.athlete_hint, self.ctx.alias_index) if record.athlete_hint else None
        if base_athlete is None and record.seat_hint:
            base_athlete = resolve_alias(record.seat_hint, self.ctx.alias_index)
        if base_athlete is not None:
            base_athlete.start = -1
            base_athlete.end = -1
            base_athlete.token_ids = []
        base_time = normalize_time_hint(record.time_hint) if record.time_hint else None
        base_rate = normalize_rate_hint(record.rate_hint) if record.rate_hint else None
        clauses = _clause_ranges(record.text, tokens)
        unknown_subjects = _unknown_subject_mentions(record.text, tokens, actions, times, speeds, mentions, clauses)
        if unknown_subjects:
            mentions.extend(unknown_subjects)
            mentions.sort(key=lambda m: (m.start, m.end))
        events: list[dict[str, Any]] = []
        recent: dict[str, Any] | None = None

        if base_rate:
            base_rate.token_ids = [t.index for t in tokens if t.kind == "number" and base_rate.surface in t.form]

        for ordinal, action in enumerate(actions):
            clause_start, clause_end, clause_token_ids = _clause_for_char(clauses, action.anchor_start)
            clause_text = record.text[clause_start:clause_end]
            athlete_mention, nearest_mention = _choose_athlete(mentions, base_athlete, action)
            time_mention = _choose_time(times, base_time, action, clause_start, clause_end)
            rate_mentions = find_rate_mentions(tokens, clause_start, clause_end)
            explicit_rate = _choose_rate(rate_mentions, action)
            rate_mention: RateMention | None = explicit_rate
            rate_source = "explicit" if explicit_rate else "missing"

            if action.code == "paddle_drop":
                drop_units = [
                    t for t in tokens
                    if t.start >= action.start and t.end <= action.end and t.kind == "rate_state"
                ]
                if drop_units:
                    unit = drop_units[0]
                    rate_mention = RateMention(unit.start, unit.end, unit.form, None, "drop", [unit.index])
                else:
                    rate_mention = RateMention(action.start, action.end, action.surface, None, "drop", action.token_ids)
                rate_source = "lexical"
            elif rate_mention is None:
                same_context = (
                    recent is not None
                    and recent.get("athlete_id") == (athlete_mention.athlete_id if athlete_mention else None)
                    and (recent.get("time_key") or "")
                    == (time_mention.key if time_mention else (base_time.key if base_time else ""))
                    and action.start - int(recent.get("_anchor_end", -999)) <= 120
                )
                if same_context and action.code in {"form_fail", "rhythm_not_back", "rhythm_back", "rate_hold"}:
                    rate_mention = recent.get("_rate_mention")
                    rate_source = "inherited"
                elif action.code == "rate_hold" and recent is not None and recent.get("rate_value") is not None:
                    rate_mention = recent.get("_rate_mention")
                    rate_source = "inherited"
                elif action.code == "rate_up":
                    rate_mention = RateMention(action.start, action.end, action.surface, None, "up", action.token_ids)
                    rate_source = "lexical_state"
                elif action.code == "rate_down":
                    rate_mention = RateMention(action.start, action.end, action.surface, None, "down", action.token_ids)
                    rate_source = "lexical_state"
                elif action.code == "rate_hold":
                    rate_mention = RateMention(action.start, action.end, action.surface, None, "hold", action.token_ids)
                    rate_source = "lexical_state"

            rate_value = rate_mention.value if rate_mention else None
            rate_state = rate_mention.state if rate_mention else "missing"
            if rate_state == "numeric" and rate_value is not None:
                rate_key = f"num:{rate_value}"
                rate_default = str(rate_value)
            elif rate_state in RATE_STATE_LABELS:
                rate_key = f"state:{rate_state}"
                rate_default = RATE_STATE_LABELS[rate_state]
            else:
                rate_key = "missing"
                rate_default = ""
            rate_level = _label(self.labels.get("rate", {}), rate_key, rate_default)

            if time_mention:
                time_key = time_mention.key
                time_default = time_mention.label
                time_surface = time_mention.surface
                time_source = "record_hint" if (base_time and time_mention is base_time) else "explicit"
            else:
                time_key = ""
                time_default = ""
                time_surface = ""
                time_source = "missing"
            time_window = _label(self.labels.get("time", {}), time_key, time_default) if time_key else ""

            athlete_id = athlete_mention.athlete_id if athlete_mention else None
            athlete_name = athlete_mention.athlete_name if athlete_mention else None
            seat = athlete_mention.seat if athlete_mention else None
            seat_id = athlete_mention.seat_id if athlete_mention else None
            if (
                not athlete_mention
                and base_athlete
                and (nearest_mention is None or nearest_mention.start < 0)
            ):
                athlete_id = base_athlete.athlete_id
                athlete_name = base_athlete.athlete_name
                seat = base_athlete.seat
                seat_id = base_athlete.seat_id
            athlete_label = _label(self.athlete_labels, athlete_id or "", athlete_name or "")
            seat_label = _label(self.seat_labels, seat_id or seat or "", seat or "")

            missing: list[str] = []
            if not athlete_id:
                missing.append("athlete")
            if not seat:
                missing.append("seat")
            if not rate_level:
                missing.append("rate_level")
            if not time_window:
                missing.append("time_window")

            action_label = _label(self.labels.get("action", {}), action.code, DEFAULT_ACTION_LABELS.get(action.code, action.code))
            pred_ids = action.token_ids or []
            arg_tokens: dict[str, list[int]] = {
                "athlete": athlete_mention.token_ids if athlete_mention and athlete_mention.start >= 0 else [],
                "seat": athlete_mention.token_ids if athlete_mention and athlete_mention.start >= 0 else [],
                "rate": rate_mention.token_ids if rate_mention else [],
                "time": time_mention.token_ids if time_mention else [],
            }
            event: dict[str, Any] = {
                "event_id": _event_id(record, action, ordinal),
                "record_id": record.record_id,
                "sequence_id": record.sequence_id,
                "date": record.date,
                "mode": record.mode,
                "content_id": record.content_id or "",
                "event_order": ordinal,
                "global_order": record.order,
                "action_type": action_label,
                "action_code": action.code,
                "athlete_id": athlete_id,
                "athlete_name": athlete_name,
                "athlete_label": athlete_label,
                "athlete": athlete_label,
                "seat": seat_label or seat,
                "seat_id": seat_id,
                "seat_label": seat_label,
                "rate_level": rate_level,
                "rate_value": rate_value,
                "rate_state": rate_state,
                "rate_key": rate_key,
                "rate_surface": rate_mention.surface if rate_mention else "",
                "rate_bucket": seat_bucket(rate_state, rate_value),
                "time_window": time_window,
                "time_key": time_key,
                "time_surface": time_surface,
                "predicate": action.anchor,
                "predicate_surface": action.surface,
                "predicate_start": action.anchor_start,
                "predicate_end": action.anchor_end,
                "action_start": action.start,
                "action_end": action.end,
                "clause_start": clause_start,
                "clause_end": clause_end,
                "clause_text": clause_text,
                "source_text": record.text,
                "complete": not missing,
                "bound": not missing,
                "missing_arguments": missing,
                "argument_labels": {
                    "action": action_label,
                    "athlete": athlete_label,
                    "seat": seat_label,
                    "rate": rate_level,
                    "time": time_window,
                },
                "canonical_arguments": {
                    "action": action.code,
                    "athlete": athlete_id,
                    "seat": seat_id,
                    "rate": rate_key,
                    "time": time_key,
                },
                "unmatched_mentions": (
                    [{"surface": nearest_mention.surface, "start": nearest_mention.start, "end": nearest_mention.end}]
                    if nearest_mention and (nearest_mention.unknown or nearest_mention.ambiguous) else []
                ),
                "athlete_source": "explicit" if athlete_mention and athlete_mention.start >= 0 else ("record_field" if base_athlete else "missing"),
                "time_source": time_source,
                "rate_source": rate_source,
                "_predicate_token_id": pred_ids[0] if pred_ids else None,
                "_arg_token_ids": arg_tokens,
                "_athlete_mention": athlete_mention,
                "_time_mention": time_mention,
                "_rate_mention": rate_mention,
                "_anchor_end": action.anchor_end,
                "_speed": None,
            }
            events.append(event)
            recent = event

        for speed in speeds:
            candidates = [e for e in events if int(e["_anchor_end"]) <= speed.start]
            if not candidates:
                continue
            target = max(candidates, key=lambda e: int(e["_anchor_end"]))
            target["_speed"] = speed
            target["speed_response"] = speed.direction
            target["speed_label"] = _label(self.labels.get("speed", {}), speed.direction, DEFAULT_SPEED_LABELS.get(speed.direction, speed.direction))
            target["speed_surface"] = speed.surface
            target["_speed_token_ids"] = speed.token_ids
            target["_arg_token_ids"]["speed"] = speed.token_ids
        for event in events:
            event.setdefault("speed_response", "none")
            event.setdefault("speed_label", DEFAULT_SPEED_LABELS["none"])
            event.setdefault("speed_surface", "")
            event.setdefault("_speed_token_ids", [])

        dependency = self._build_dependency(record, tokens, events, mentions, times, speeds)
        self._attach_evidence(record, tokens, events, dependency, clauses)
        public_events = [self._public_event(e) for e in events]
        record_athletes = [
            {
                "athlete_id": m.athlete_id,
                "athlete_name": m.athlete_name,
                "seat": m.seat,
                "surface": m.surface,
                "start": m.start,
                "end": m.end,
                "unknown": m.unknown or m.ambiguous,
                "source": "text",
            }
            for m in mentions
            if m.start >= 0
        ]
        if base_athlete is not None:
            record_athletes.append(
                {
                    "athlete_id": base_athlete.athlete_id,
                    "athlete_name": base_athlete.athlete_name,
                    "seat": base_athlete.seat,
                    "surface": base_athlete.surface,
                    "start": None,
                    "end": None,
                    "unknown": False,
                    "source": "record_field",
                }
            )
        parse = {
            "record_id": record.record_id,
            "sequence_id": record.sequence_id,
            "date": record.date,
            "mode": record.mode,
            "text": record.text,
            "tokens": [t.as_dict() for t in tokens],
            "dependency_tree": [
                {
                    "governor": (t.head + 1 if t.head >= 0 else 0),
                    "dependent": t.index + 1,
                    "relation": t.dep or "dep",
                }
                for t in tokens
            ],
            "roots": [t.index + 1 for t in tokens if t.head < 0],
            "clauses": [{"start": a, "end": b, "token_ids": [i + 1 for i in ids]} for a, b, ids in clauses],
            "events": [
                {
                    "event_id": e["event_id"],
                    "predicate_token_id": (e.get("_predicate_token_id") or -1) + 1,
                    "predicate": e["predicate"],
                    "predicate_start": e["predicate_start"],
                    "predicate_end": e["predicate_end"],
                    "paths": e.get("evidence", {}).get("paths", {}),
                }
                for e in events
            ],
        }
        return {
            "parse": parse,
            "events": public_events,
            "raw_text": record.text,
            "record_athletes": record_athletes,
        }

    def _build_dependency(self, record: Record, tokens: list[Token], events: list[dict[str, Any]],
                          mentions: list[AthleteMention], times: list[TimeMention],
                          speeds: list[SpeedMention]) -> list[dict[str, Any]]:
        for token in tokens:
            token.head = -1
            token.dep = ""

        event_pred_ids = [e.get("_predicate_token_id") for e in events if e.get("_predicate_token_id") is not None]
        root_id = event_pred_ids[0] if event_pred_ids else next((t.index for t in tokens if t.pos in ("VV", "VA")), 0)
        if tokens:
            tokens[root_id].head = -1
            tokens[root_id].dep = "root"

        def set_head(dep_id: int, head_id: int, rel: str) -> None:
            if dep_id < 0 or head_id < 0 or dep_id == head_id:
                return
            if tokens[dep_id].head >= 0 and tokens[dep_id].head != head_id:
                return
            # 防环。
            cur = head_id
            seen = {dep_id}
            while cur >= 0 and tokens[cur].head >= 0 and cur not in seen:
                seen.add(cur)
                cur = tokens[cur].head
            if cur == dep_id:
                return
            tokens[dep_id].head = head_id
            tokens[dep_id].dep = rel

        previous_pred: int | None = None
        for event in events:
            pred = event.get("_predicate_token_id")
            if pred is None:
                continue
            if previous_pred is not None and pred != root_id:
                set_head(pred, previous_pred, "conj")
            previous_pred = pred
            for role, token_ids in event.get("_arg_token_ids", {}).items():
                for tid in token_ids:
                    if role == "athlete":
                        set_head(tid, pred, "nsubj")
                    elif role == "seat":
                        set_head(tid, pred, "nsubj")
                    elif role == "time":
                        set_head(tid, pred, "obl:tmod")
                    elif role == "rate":
                        if tokens[tid].kind == "rate_state":
                            set_head(tid, pred, "obj")
                        elif tokens[tid].pos == "M":
                            prev = next((x.index for x in reversed(tokens[:tid]) if x.kind == "number"), None)
                            if prev is not None:
                                set_head(tid, prev, "clf")
                            else:
                                set_head(tid, pred, "clf")
                        else:
                            set_head(tid, pred, "obj")
                    elif role == "speed":
                        set_head(tid, pred, "xcomp" if tokens[tid].pos == "VV" else "advmod")

        pred_ids = [t.index for t in tokens if t.kind == "action"]

        def nearest_pred(pos: int, prefer_after: bool = True) -> int:
            if not pred_ids:
                return root_id
            before = [i for i in pred_ids if tokens[i].start <= pos]
            after = [i for i in pred_ids if tokens[i].start > pos]
            if prefer_after and after:
                return after[0]
            if before:
                return before[-1]
            return (after or pred_ids)[0]

        for token in tokens:
            if token.head >= 0 or token.index == root_id:
                continue
            if token.kind == "punct":
                prev = next((t for t in reversed(tokens[: token.index]) if t.kind == "action"), None)
                set_head(token.index, prev.index if prev else root_id, "punct")
                continue
            generic_dep = token.meta.get("generic_dep", "")
            if generic_dep == "case":
                target = next(
                    (t for t in tokens[token.index + 1 : token.index + 7]
                     if t.kind in ("time", "alias", "number", "rate_state") or t.form in ("桨频", "桨")),
                    None,
                )
                set_head(token.index, target.index if target else nearest_pred(token.start), "case")
            elif generic_dep == "clf":
                prev_num = next((t for t in reversed(tokens[: token.index]) if t.kind == "number"), None)
                set_head(token.index, prev_num.index if prev_num else nearest_pred(token.start), "clf")
            elif generic_dep == "aux":
                prev_v = next((t for t in reversed(tokens[: token.index]) if t.pos in ("VV", "VA")), None)
                set_head(token.index, prev_v.index if prev_v else nearest_pred(token.start, False), "aux")
            elif generic_dep == "mark":
                prev_v = next((t for t in reversed(tokens[: token.index]) if t.pos in ("VV", "VA")), None)
                if prev_v and token.start - prev_v.end <= 8:
                    set_head(token.index, prev_v.index, "mark")
                else:
                    set_head(token.index, nearest_pred(token.start), "mark")
            elif generic_dep in ("advmod", "neg"):
                set_head(token.index, nearest_pred(token.start), generic_dep)
            elif generic_dep in ("nsubj", "obj", "xcomp", "conj"):
                set_head(token.index, nearest_pred(token.start, generic_dep == "nsubj"), generic_dep)
            elif token.kind == "alias":
                set_head(token.index, nearest_pred(token.start, False), "nsubj")
            elif token.kind == "number":
                set_head(token.index, nearest_pred(token.start, False), "nummod")
            else:
                set_head(token.index, nearest_pred(token.start, token.pos != "NN"), "dep")
        if tokens and all(t.head < 0 for t in tokens):
            tokens[root_id].head = -1
        return [t.as_dict() for t in tokens]

    def _path_edges(self, tokens: list[Token], start: int, targets: Iterable[int]) -> tuple[list[dict[str, Any]], int | None]:
        adjacency: dict[int, list[tuple[int, str]]] = {}
        for token in tokens:
            if token.head >= 0:
                adjacency.setdefault(token.head, []).append((token.index, token.dep or "dep"))
                adjacency.setdefault(token.index, []).append((token.head, token.dep or "dep"))
        best: tuple[list[dict[str, Any]], int] | None = None
        from collections import deque

        for target in targets:
            if target == start:
                candidate = ([], target)
            else:
                queue = deque([(start, [])])
                visited = {start}
                candidate = None
                while queue and candidate is None:
                    node, path = queue.popleft()
                    for nxt, rel in adjacency.get(node, []):
                        if nxt in visited:
                            continue
                        edge = {
                            "from": node + 1,
                            "to": nxt + 1,
                            "relation": rel,
                            "direction": "up" if tokens[node].head == nxt else "down",
                            "from_form": tokens[node].form,
                            "to_form": tokens[nxt].form,
                        }
                        new_path = path + [edge]
                        if nxt == target:
                            candidate = (new_path, nxt)
                            break
                        visited.add(nxt)
                        queue.append((nxt, new_path))
            if candidate is not None:
                if best is None or len(candidate[0]) < len(best[0]):
                    best = candidate
        return (best[0], best[1]) if best else ([], None)

    def _attach_evidence(self, record: Record, tokens: list[Token], events: list[dict[str, Any]],
                         dependency: list[dict[str, Any]], clauses: list[tuple[int, int, list[int]]]) -> None:
        for event in events:
            pred = event.get("_predicate_token_id")
            pred = int(pred) if pred is not None else 0
            role_values = {
                "athlete": event.get("athlete_id"),
                "seat": event.get("seat"),
                "rate": event.get("rate_level"),
                "time": event.get("time_window"),
                "speed": event.get("speed_response") if event.get("speed_response") != "none" else None,
            }
            role_text = {
                "athlete": event.get("athlete_name") or event.get("athlete_label"),
                "seat": event.get("seat_label") or event.get("seat"),
                "rate": event.get("rate_surface"),
                "time": event.get("time_surface"),
                "speed": event.get("speed_surface"),
            }
            arguments: dict[str, Any] = {}
            paths: dict[str, Any] = {}
            for role, value in role_values.items():
                token_ids = event.get("_arg_token_ids", {}).get(role, [])
                source = "explicit"
                if role == "athlete" and event.get("athlete_source") == "record_field":
                    source = "record_field"
                elif role == "seat" and event.get("athlete_source") == "record_field":
                    source = "record_field"
                elif role == "time" and event.get("time_source") == "record_hint":
                    source = "record_hint"
                elif role == "rate" and event.get("rate_source") in ("inherited", "lexical", "lexical_state"):
                    source = event.get("rate_source", "")
                if not value:
                    arguments[role] = {
                        "value": None,
                        "surface": "",
                        "token_ids": [],
                        "char_start": None,
                        "char_end": None,
                        "source": "unbound",
                        "path_edges": [],
                    }
                    paths[role] = {"edges": [], "status": "unbound"}
                    continue
                span = [t for t in tokens if t.index in token_ids]
                if span:
                    char_start = min(t.start for t in span)
                    char_end = max(t.end for t in span)
                    surface = record.text[char_start:char_end]
                else:
                    char_start = char_end = None
                    surface = role_text.get(role) or str(value)
                edges, endpoint = self._path_edges(tokens, pred, token_ids)
                status = "ok" if (edges or any(tid == pred for tid in token_ids)) else ("self" if any(tid == pred for tid in token_ids) else ("record_field" if source in ("record_field", "record_hint") else "missing"))
                arguments[role] = {
                    "value": value,
                    "surface": surface,
                    "token_ids": [i + 1 for i in token_ids],
                    "char_start": char_start,
                    "char_end": char_end,
                    "path_edges": edges,
                    "source": source,
                    "status": status,
                }
                paths[role] = {
                    "status": status,
                    "edges": edges,
                    "endpoint": (endpoint + 1) if endpoint is not None else None,
                }
            clause_start, clause_end, clause_token_ids = _clause_for_char(clauses, event["action_start"])
            evidence_ok = True
            for role in ("athlete", "seat", "rate", "time"):
                if role_values.get(role):
                    status = arguments[role]["status"]
                    if status in ("missing", "record_field", "record_hint"):
                        evidence_ok = False
                        break
            event["evidence"] = {
                "record_id": record.record_id,
                "source_text": record.text,
                "predicate": {
                    "token_id": pred + 1,
                    "token_ids": [(event.get("_predicate_token_id") or 0) + 1],
                    "form": event.get("predicate"),
                    "surface": event.get("predicate_surface"),
                    "char_start": event.get("predicate_start"),
                    "char_end": event.get("predicate_end"),
                },
                "arguments": arguments,
                "paths": paths,
                "clause": {
                    "start": clause_start,
                    "end": clause_end,
                    "text": record.text[clause_start:clause_end],
                    "token_ids": [i + 1 for i in clause_token_ids],
                },
                "dependency_edges": [e for p in paths.values() for e in p.get("edges", [])],
                "evidence_ok": evidence_ok,
            }
            event["evidence_ok"] = evidence_ok
            event["evidence_paths"] = paths
            event["argument_evidence"] = arguments

    def _public_event(self, event: dict[str, Any]) -> dict[str, Any]:
        out = {k: v for k, v in event.items() if not k.startswith("_")}
        out["status"] = "bound" if out.get("complete") else "pending_supplement"
        return out
