from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Iterable

from .model import ActionMatch, AthleteMention, RateMention, SpeedMention, TimeMention, Token
from .textutil import chinese_to_int, nfkc, normalize_key, ordinal_key


@dataclass(frozen=True)
class ActionSpec:
    code: str
    pattern: str
    anchor: str | None = None
    priority: int = 50


ACTION_SPECS: tuple[ActionSpec, ...] = (
    ActionSpec("rhythm_not_back", "节奏(?:一直|都|也|还是|始终)?(?:没|没有|未)(?:有)?(?:回来|恢复|回来过)", "没回来", 95),
    ActionSpec("rhythm_not_back", "节奏(?:一直|都|也)?(?:丢了|乱了|散了|没找回来|回不来)", "节奏", 94),
    ActionSpec("rhythm_not_back", "(?:没|没有|未)(?:有)?缓过来", "缓过来", 93),
    ActionSpec("rhythm_not_back", "缓不过来", "缓不过来", 93),
    ActionSpec("rhythm_back", "节奏(?:又|已经|终于|慢慢)?(?:回来了|恢复(?:了)?|找回来了)", "回来", 92),
    ActionSpec("rhythm_back", "缓过来了", "缓过来", 91),
    ActionSpec("form_fail", "动作(?:明显|有点|已经|一直|很)?(?:跟不上|跟不住|变形了?|散了?|乱了?)", "跟不上", 90),
    ActionSpec("form_fail", "(?:明显|完全|有点|已经|一直|还是)?跟不上(?:节奏|动作|桨|船)?(?:了)?", "跟不上", 89),
    ActionSpec("form_fail", "(?:明显|完全|有点|已经|一直|还是|也)?(?:没|没有|未)(?:能)?跟上(?:节奏|动作|桨|船)?(?:了)?", "跟上", 89),
    ActionSpec("form_fail", "跟不住(?:节奏|动作|桨|船)?", "跟不住", 88),
    ActionSpec("form_fail", "(?:乱桨|乱频|动作走样|划崩了?|崩了|撑不住|没顶住|顶不住|散架了?|坚持不住)", "乱桨", 87),
    ActionSpec("form_fail", "(?:没力|没劲|腿软|体力跟不上|体力不支)(?:了)?", "没力", 86),
    ActionSpec("paddle_drop", "(?:掉桨|掉浆|脱桨|失桨|断桨|丢桨|掉频|掉档|掉桨频|桨频掉了|桨频掉下来)", "掉", 85),
    ActionSpec("rate_hold", "(?:稳住|守住|按住|压住|稳在|稳定在|保持(?:在|住)?|维持(?:在|住)?|定在|控制在|压在|守在|顶住|锁在)(?:桨频)?", "稳住", 80),
    ActionSpec("rate_hold", "稳(?=\\s*(?:[0-9]+|[零〇一二两三四五六七八九十百]+))", "稳", 72),
    ActionSpec("rate_up", "(?:提到|提至|提高到|提升到|提频到|加到|加至|升到|升至|拉到|冲到|顶到|调到|上调到|上调)(?:桨频)?", "提到", 76),
    ActionSpec("rate_up", "(?:提频|加频|升频|加快|提速|起频)(?:到|至)?", "提频", 75),
    ActionSpec("rate_down", "(?:降到|降至|降低到|下调到|减到|减至|回落到|掉到|放慢到|慢到|收频到)(?:桨频)?", "降到", 76),
    ActionSpec("rate_down", "(?:降频|减频|放慢|收频|降速|减速)(?:到|至)?", "降频", 75),
)


@dataclass(frozen=True)
class SpeedSpec:
    direction: str
    pattern: str


SPEED_SPECS: tuple[SpeedSpec, ...] = (
    SpeedSpec("up", "(?:船速|航速|艇速|速度)(?:明显|一下|很快|也|又|终于|已经)?(?:上来了|上来|提起来|起来|升上来|跟上来|提升了?|增加了?|变快了?|快了起来)"),
    SpeedSpec("up", "(?:船速|航速|艇速|速度)(?:明显|一下|很快)?(?:冲上来|顶上来|起来了?)"),
    SpeedSpec("down", "(?:船速|航速|艇速|速度)(?:明显|一下|又|已经)?(?:降下来|降了|掉下来|掉了|慢下来|下去了|没了)"),
    SpeedSpec("down", "(?:掉速|掉航速|航速掉了|船速掉了)"),
    SpeedSpec("stable", "(?:船速|航速|艇速|速度)(?:一直|基本|比较)?(?:稳定|稳住|没变|保持不变)"),
    SpeedSpec("none", "(?:船速|航速|艇速|速度)(?:一直|还是|始终)?(?:没起来|没有起来|上不来|提不起来)"),
)


TIME_REGEXES: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?:训练)?第\s*([0-9]+|[零〇一二两三四五六七八九十百]+)\s*(?:段|组|轮|节|部分|阶段)(?:训练)?"),
    re.compile(r"第\s*([0-9]+|[零〇一二两三四五六七八九十百]+)\s*(?:个)?训练(?:段|组|轮|节|阶段)"),
    re.compile(r"(?:最后|末尾|临收桨前)\s*([0-9]+|[零〇一二两三四五六七八九十百]+)\s*分钟"),
    re.compile(r"(?:前|头|最初)\s*([0-9]+|[零〇一二两三四五六七八九十百]+)\s*分钟"),
    re.compile(r"第\s*([0-9]+|[零〇一二两三四五六七八九十百]+)\s*分钟"),
)

TIME_WORD_KEYS: dict[str, tuple[str, str]] = {
    "前半程": ("H1", "前半程"),
    "前半段": ("H1", "前半程"),
    "前段": ("H1", "前半段"),
    "前半部分": ("H1", "前半段"),
    "后半程": ("H2", "后半程"),
    "后半段": ("H2", "后半程"),
    "后段": ("H2", "后半段"),
    "后半部分": ("H2", "后半段"),
    "中段": ("MID", "中段"),
    "中间": ("MID", "中段"),
    "中程": ("MID", "中段"),
    "收桨前": ("PRE_FINISH", "收桨前"),
    "收桨阶段": ("PRE_FINISH", "收桨前"),
    "开场": ("START", "开场"),
    "开始阶段": ("START", "开场"),
    "全程": ("WHOLE", "全程"),
}


GENERIC_TERMS: dict[str, tuple[str, str]] = {
    "在": ("P", "case"),
    "把": ("P", "case"),
    "将": ("P", "case"),
    "从": ("P", "case"),
    "到": ("P", "case"),
    "至": ("P", "case"),
    "为": ("P", "case"),
    "于": ("P", "case"),
    "对": ("P", "case"),
    "朝": ("P", "case"),
    "向": ("P", "case"),
    "跟": ("P", "case"),
    "和": ("CC", "cc"),
    "与": ("CC", "cc"),
    "之后": ("AD", "mark"),
    "以后": ("AD", "mark"),
    "随后": ("AD", "mark"),
    "然后": ("AD", "mark"),
    "后": ("AD", "mark"),
    "时": ("AD", "mark"),
    "的时候": ("AD", "mark"),
    "了": ("AS", "aux"),
    "着": ("AS", "aux"),
    "过": ("AS", "aux"),
    "的": ("DEC", "case"),
    "地": ("DEV", "mark"),
    "得": ("DEV", "mark"),
    "明显": ("AD", "advmod"),
    "一直": ("AD", "advmod"),
    "始终": ("AD", "advmod"),
    "还是": ("AD", "advmod"),
    "已经": ("AD", "advmod"),
    "终于": ("AD", "advmod"),
    "又": ("AD", "advmod"),
    "再": ("AD", "advmod"),
    "都": ("AD", "advmod"),
    "也": ("AD", "advmod"),
    "很": ("AD", "advmod"),
    "挺": ("AD", "advmod"),
    "比较": ("AD", "advmod"),
    "有点": ("AD", "advmod"),
    "完全": ("AD", "advmod"),
    "基本": ("AD", "advmod"),
    "没": ("AD", "neg"),
    "没有": ("AD", "neg"),
    "未": ("AD", "neg"),
    "不": ("AD", "neg"),
    "动作": ("NN", "nsubj"),
    "节奏": ("NN", "nsubj"),
    "桨频": ("NN", "obj"),
    "船速": ("NN", "nsubj"),
    "航速": ("NN", "nsubj"),
    "艇速": ("NN", "nsubj"),
    "速度": ("NN", "nsubj"),
    "桨": ("M", "clf"),
    "频": ("M", "clf"),
    "次": ("M", "clf"),
    "分钟": ("M", "clf"),
    "秒": ("M", "clf"),
    "上来": ("VV", "xcomp"),
    "起来": ("VV", "xcomp"),
    "回来": ("VV", "xcomp"),
    "恢复": ("VV", "xcomp"),
    "掉": ("VV", "conj"),
    "降": ("VV", "conj"),
    "升": ("VV", "conj"),
    "稳": ("VV", "conj"),
    "提": ("VV", "conj"),
    "保持": ("VV", "conj"),
    "控制": ("VV", "conj"),
    "维持": ("VV", "conj"),
    "左右": ("NN", "dep"),
    "大概": ("AD", "advmod"),
    "约": ("AD", "advmod"),
    "第": ("ORD", "mark"),
    "训练": ("NN", "dep"),
}


PUNCTUATION = set("，。；;！!？?、,.;:：\n\r")
CHINESE_NUM_CHARS = "零〇一二两三四五六七八九十百"


def _compiled_action_specs() -> list[tuple[ActionSpec, re.Pattern[str]]]:
    return [(spec, re.compile(spec.pattern)) for spec in ACTION_SPECS]


COMPILED_ACTION_SPECS = _compiled_action_specs()
COMPILED_SPEED_SPECS = [(s, re.compile(s.pattern)) for s in SPEED_SPECS]


def find_time_mentions(text: str) -> list[TimeMention]:
    out: list[TimeMention] = []
    taken: set[int] = set()
    for regex in TIME_REGEXES:
        for match in regex.finditer(text):
            if any(i in taken for i in range(match.start(), match.end())):
                continue
            surface = match.group(0)
            num = ordinal_key(match.group(1))
            if num is None:
                continue
            if "分钟" in surface:
                if any(x in surface for x in ("最后", "末尾", "临收桨")):
                    key, label = f"LAST:{num}", f"最后{num}分钟"
                elif any(x in surface for x in ("前", "头", "最初")):
                    key, label = f"FIRST:{num}", f"前{num}分钟"
                else:
                    key, label = f"MIN:{num}", f"第{num}分钟"
            else:
                key, label = f"W:{num}", f"第{num}段"
            out.append(TimeMention(match.start(), match.end(), surface, key, label))
            taken.update(range(match.start(), match.end()))
    for surface, (key, label) in TIME_WORD_KEYS.items():
        for match in re.finditer(re.escape(surface), text):
            if any(i in taken for i in range(match.start(), match.end())):
                continue
            out.append(TimeMention(match.start(), match.end(), surface, key, label))
            taken.update(range(match.start(), match.end()))
    return sorted(out, key=lambda x: (x.start, -(x.end - x.start)))


def _action_priority(code: str) -> int:
    order = {
        "rhythm_not_back": 7,
        "rhythm_back": 6,
        "form_fail": 5,
        "paddle_drop": 4,
        "rate_hold": 3,
        "rate_up": 2,
        "rate_down": 1,
    }
    return order.get(code, 0)


def find_action_matches(text: str) -> list[ActionMatch]:
    candidates: list[ActionMatch] = []
    for spec, regex in COMPILED_ACTION_SPECS:
        for match in regex.finditer(text):
            surface = match.group(0)
            anchor = spec.anchor or surface
            anchor_pos = surface.find(anchor)
            if anchor_pos < 0:
                anchor_pos = 0
                anchor = surface
            candidates.append(
                ActionMatch(
                    code=spec.code,
                    start=match.start(),
                    end=match.end(),
                    surface=surface,
                    anchor_start=match.start() + anchor_pos,
                    anchor_end=match.start() + anchor_pos + len(anchor),
                    anchor=anchor,
                )
            )
    candidates.sort(key=lambda m: (-(m.end - m.start), -_action_priority(m.code), m.start))
    chosen: list[ActionMatch] = []
    occupied: set[int] = set()
    for cand in candidates:
        span = range(cand.start, cand.end)
        if any(i in occupied for i in span):
            continue
        chosen.append(cand)
        occupied.update(span)
    return sorted(chosen, key=lambda m: m.start)


def find_speed_mentions(text: str, blocked: Iterable[tuple[int, int]] = ()) -> list[SpeedMention]:
    out: list[SpeedMention] = []
    blocked_ranges = list(blocked)
    for spec, regex in COMPILED_SPEED_SPECS:
        for match in regex.finditer(text):
            if any(a <= match.start() < b or a < match.end() <= b for a, b in blocked_ranges):
                continue
            out.append(SpeedMention(match.start(), match.end(), match.group(0), spec.direction))
    out.sort(key=lambda m: (m.start, -(m.end - m.start)))
    chosen: list[SpeedMention] = []
    for cand in out:
        if any(cand.start < x.end and x.start < cand.end for x in chosen):
            continue
        chosen.append(cand)
    return chosen


@dataclass
class CandidateSpan:
    start: int
    end: int
    priority: int
    kind: str
    value: Any


def _find_alias_spans(text: str, alias_index: dict[str, Any], min_len: int = 2) -> list[CandidateSpan]:
    spans: list[CandidateSpan] = []
    if not alias_index:
        return spans
    max_len = max(len(k) for k in alias_index)
    n = len(text)
    for start in range(n):
        upper = min(n, start + max_len)
        for length in range(upper - start, min_len - 1, -1):
            piece = text[start : start + length]
            if any(ch.isspace() or ch in PUNCTUATION for ch in piece):
                continue
            key = normalize_key(piece)
            if key and key in alias_index:
                spans.append(CandidateSpan(start, start + length, 110, "alias", alias_index[key]))
                break
    return spans


def _choose_special_spans(candidates: list[CandidateSpan]) -> list[CandidateSpan]:
    candidates.sort(key=lambda c: (-c.priority, -(c.end - c.start), c.start))
    chosen: list[CandidateSpan] = []
    occupied: set[int] = set()
    for cand in candidates:
        if any(i in occupied for i in range(cand.start, cand.end)):
            continue
        chosen.append(cand)
        occupied.update(range(cand.start, cand.end))
    return sorted(chosen, key=lambda c: c.start)


def tokenize(text: str, alias_index: dict[str, Any]) -> tuple[list[Token], list[ActionMatch], list[TimeMention], list[SpeedMention], list[AthleteMention]]:
    times = find_time_mentions(text)
    actions = find_action_matches(text)
    speed = find_speed_mentions(text, [(a.start, a.end) for a in actions])
    candidates = _find_alias_spans(text, alias_index)
    for t in times:
        candidates.append(CandidateSpan(t.start, t.end, 100, "time", t))
    for a in actions:
        candidates.append(CandidateSpan(a.start, a.end, 90, "action", a))
    for s in speed:
        candidates.append(CandidateSpan(s.start, s.end, 105, "speed", s))
    special = _choose_special_spans(candidates)

    tokens: list[Token] = []

    def add(form: str, pos: str, start: int, end: int, kind: str, meta: dict[str, Any] | None = None) -> Token:
        tok = Token(index=len(tokens), form=form, pos=pos, start=start, end=end, kind=kind, meta=meta or {})
        tokens.append(tok)
        return tok

    def generic_gap(start: int, end: int) -> None:
        i = start
        while i < end:
            ch = text[i]
            if ch.isspace():
                i += 1
                continue
            if ch in PUNCTUATION:
                add(ch, "PU", i, i + 1, "punct")
                i += 1
                continue
            matched = ""
            for length in range(min(6, end - i), 0, -1):
                piece = text[i : i + length]
                if piece in GENERIC_TERMS:
                    matched = piece
                    break
            if matched:
                pos, dep = GENERIC_TERMS[matched]
                add(matched, pos, i, i + len(matched), "word", {"generic_dep": dep})
                i += len(matched)
                continue
            if ch.isdigit() or (ch == "." and i + 1 < end and text[i + 1].isdigit()):
                m = re.match(r"\d+(?:\.\d+)?", text[i:end])
                assert m is not None
                form = m.group(0)
                add(form, "CD", i, i + len(form), "number", {"value": form, "numeric": True})
                i += len(form)
                continue
            if ch.isascii() and ch.isalpha():
                m = re.match(r"[A-Za-z]+(?:[-_]?\d+)?(?:[-_][A-Za-z0-9]+)?", text[i:end])
                assert m is not None
                form = m.group(0)
                pos = "CD" if form.upper() == "SPM" else "FW"
                add(form, pos, i, i + len(form), "latin", {"upper": form.upper()})
                i += len(form)
                continue
            if ch in CHINESE_NUM_CHARS:
                j = i
                while j < end and text[j] in CHINESE_NUM_CHARS:
                    j += 1
                form = text[i:j]
                add(form, "CD", i, j, "number", {"value": form, "numeric": False, "int": chinese_to_int(form)})
                i = j
                continue
            if "\u4e00" <= ch <= "\u9fff":
                j = i + 1
                while j < end and "\u4e00" <= text[j] <= "\u9fff" and j - i < 2:
                    piece = text[i : j + 1]
                    if piece in GENERIC_TERMS:
                        break
                    j += 1
                add(text[i:j], "NN" if j - i > 1 else "X", i, j, "char")
                i = j
            else:
                add(ch, "X", i, i + 1, "char")
                i += 1

    cursor = 0
    for cand in special:
        if cursor < cand.start:
            generic_gap(cursor, cand.start)
        if cand.kind == "action":
            action: ActionMatch = cand.value
            if action.code == "paddle_drop" and action.surface.endswith(("桨", "浆", "频", "档")):
                cut = cand.end - 1
                add(action.anchor, "VV", cand.start, cut, "action", {"action": action, "anchor": True})
                unit = text[cut:cand.end]
                add(unit, "M", cut, cand.end, "rate_state", {"rate_state": "drop"})
            else:
                if action.anchor_start > cand.start:
                    generic_gap(cand.start, action.anchor_start)
                add(action.anchor, "VV", action.anchor_start, action.anchor_end, "action", {"action": action, "anchor": action.anchor})
                if action.anchor_end < cand.end:
                    generic_gap(action.anchor_end, cand.end)
        elif cand.kind == "time":
            t: TimeMention = cand.value
            add(t.surface, "NT", cand.start, cand.end, "time", {"time_key": t.key, "time_label": t.label})
        elif cand.kind == "speed":
            s: SpeedMention = cand.value
            add(s.surface, "VV", cand.start, cand.end, "speed", {"direction": s.direction})
        elif cand.kind == "alias":
            entries = cand.value
            add(text[cand.start : cand.end], "NR", cand.start, cand.end, "alias", {"entries": entries})
        cursor = cand.end
    if cursor < len(text):
        generic_gap(cursor, len(text))

    def ids_in_span(start: int, end: int) -> list[int]:
        return [t.index for t in tokens if t.start < end and t.end > start]

    for action in actions:
        action.token_ids = ids_in_span(action.anchor_start, action.anchor_end)
        if not action.token_ids:
            action.token_ids = ids_in_span(action.start, action.end)
    for t in times:
        t.token_ids = ids_in_span(t.start, t.end)
    for s in speed:
        s.token_ids = ids_in_span(s.start, s.end)

    mentions: list[AthleteMention] = []
    for tok in tokens:
        if tok.kind != "alias":
            continue
        entries = tok.meta.get("entries", [])
        if not entries:
            continue
        resolved = sorted({
            (
                getattr(e, "athlete_id", None),
                getattr(e, "athlete_name", None),
                getattr(e, "seat", None),
                getattr(e, "seat_id", None),
            )
            for e in entries
        })
        unknown = any(x[0] is None for x in resolved)
        ambiguous = len(resolved) > 1
        if len(resolved) == 1 and not unknown:
            aid, name, seat, seat_id = resolved[0]
        else:
            aid = name = seat = seat_id = None
        mentions.append(
            AthleteMention(
                start=tok.start,
                end=tok.end,
                surface=tok.form,
                athlete_id=aid,
                athlete_name=name,
                seat=seat,
                seat_id=seat_id,
                token_ids=[tok.index],
                unknown=unknown,
                ambiguous=ambiguous,
                matched_alias=tok.form,
            )
        )
    return tokens, actions, times, speed, mentions


def normalize_time_hint(text: str) -> TimeMention | None:
    text = nfkc(text)
    if not text:
        return None
    found = find_time_mentions(text)
    if found:
        return found[0]
    num = ordinal_key(text)
    if num is not None:
        return TimeMention(0, len(text), text, f"W:{num}", f"第{num}段")
    return TimeMention(0, len(text), text, f"MISC:{normalize_key(text)}", text)


def normalize_rate_hint(text: str) -> RateMention | None:
    text = nfkc(text)
    if not text:
        return None
    if any(x in text for x in ("掉桨", "掉频", "失桨", "drop")):
        return RateMention(0, len(text), text, None, "drop")
    m = re.search(r"(\d+|[" + CHINESE_NUM_CHARS + r"]+)", text)
    if not m:
        return None
    value = chinese_to_int(m.group(1))
    return RateMention(0, len(text), text, value, "numeric")
