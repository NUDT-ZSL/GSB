"""Natural-language edit instruction parser.

Turns a Chinese edit command into the structured condition consumed by the
generator:

* ``target_char`` / ``target_stroke_id`` (resolved against the draft);
* semantic slots for direction, thickness and curvature;
* deterministic control coefficients used to scale step offsets.

Any unresolved target or contradictory thickness description raises
``BusinessError("E_EDIT", ...)`` with the offending fields.
"""

from __future__ import annotations

import re
from collections import defaultdict
from typing import Any

from .codes import BusinessError, edit_error
from .draft import Draft, Glyph, Stroke

DEFAULT_SEED = 20261202
DEFAULT_STEPS = 48
MIN_STEPS = 8
MAX_STEPS = 256

CHINESE_DIGITS = {
    "零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
    "六": 6, "七": 7, "八": 8, "九": 9, "十": 10,
}

# Calligraphic aliases per stroke kind (the draft's own ``name`` is always
# added as an alias).
KIND_ALIASES: dict[str, tuple[str, ...]] = {
    "dian": ("点", "点画", "侧", "侧笔", "点笔"),
    "heng": ("横", "横画", "勒", "勒笔", "横笔"),
    "shu": ("竖", "竖画", "努", "弩", "竖笔", "直竖"),
    "gou": ("钩", "钩子", "趯", "钩画", "钩笔", "竖钩"),
    "ti": ("提", "提画", "策", "提笔顺", "挑笔"),
    "pie": ("撇", "撇画", "掠", "长撇", "撇笔"),
    "zhuo": ("短撇", "啄", "啄笔", "短撇画"),
    "na": ("捺", "捺笔", "磔", "捺画", "波磔"),
}

NEUTRAL_THICKNESS_PHRASES = (
    "粗细适中", "粗细均匀", "粗细一致", "粗细得当", "粗细适度",
    "粗细匀称", "粗细自然", "不粗不细", "粗细合度",
)
NEUTRAL_CURVATURE_PHRASES = (
    "曲率自然连贯", "曲率自然流畅", "曲率连贯", "曲率流畅",
    "自然连贯", "自然流畅", "流畅连贯", "曲率自然",
)

THICK_LEXEMES = (
    "无限制加粗", "大幅度加粗", "大幅加粗", "明显加粗", "更加粗",
    "加粗", "粗重", "粗壮", "粗厚", "厚重", "更粗", "变粗", "粗些",
    "粗一点", "粗大", "粗",
)
THIN_LEXEMES = (
    "非常纤细", "十分纤细", "极其纤细", "极度纤细", "纤细", "纤瘦",
    "收细", "变细", "更细", "细瘦", "细些", "细一点", "细长", "细",
)
CURVED_LEXEMES = (
    "曲率夸张扭曲", "夸张扭曲", "曲率夸张", "曲率更大", "曲率增大",
    "弧度很大", "弧度大", "弧度更大", "弧度明显", "扭曲", "弯曲",
    "蜿蜒", "夸张", "弯度大", "更弯",
)
FLAT_LEXEMES = ("曲率平直", "趋于平直", "平直", "笔直", "平缓", "变平", "平顺")
NATURAL_CURV_LEXEMES = ("自然连贯", "自然流畅", "流畅", "连贯", "自然")
SHARPEN_LEXEMES = (
    "收锋更尖锐", "收锋尖锐", "收锋", "出锋", "锋锐", "尖锐",
    "锐利", "尖锋", "更尖", "变尖", "锋利", "尖",
)
LIFT_UP_LEXEMES = ("末端轻微上挑", "轻微上挑", "末端上挑", "向上挑", "上挑", "上扬", "上翘", "挑起", "翘")
LIFT_DOWN_LEXEMES = ("向下挑", "下挑", "下压", "下沉", "向下压", "向下垂", "垂落")
STRONG_MODIFIERS = (
    "极度", "极端", "极其", "极为", "非常", "十分", "大幅", "大幅度",
    "剧烈", "猛烈", "无限", "无限制", "明显", "强烈", "狠狠", "大大",
)
MILD_MODIFIERS = ("轻微", "略微", "略为", "稍微", "稍许", "稍", "一点", "一点儿", "些微", "淡淡", "小幅")
COMPARATIVE_MODIFIERS = ("更加", "更为", "更", "愈发", "越")


def _mask_phrases(text: str, phrases: tuple[str, ...]) -> tuple[str, list[dict[str, Any]]]:
    """Replace known neutral phrases with same-length markers."""
    masked = text
    hits: list[dict[str, Any]] = []
    for phrase in sorted(phrases, key=len, reverse=True):
        start = 0
        while True:
            pos = masked.find(phrase, start)
            if pos < 0:
                break
            hits.append({"phrase": phrase, "start": pos, "end": pos + len(phrase)})
            masked = masked[:pos] + "〇" * len(phrase) + masked[pos + len(phrase) :]
            start = pos + len(phrase)
    return masked, hits


def _scan_lexemes(text: str, lexemes: tuple[str, ...], label: str, polarity: int) -> list[dict[str, Any]]:
    hits: list[dict[str, Any]] = []
    for word in sorted(lexemes, key=len, reverse=True):
        start = 0
        while True:
            pos = text.find(word, start)
            if pos < 0:
                break
            hits.append({"lexeme": word, "label": label, "polarity": polarity,
                         "start": pos, "end": pos + len(word)})
            start = pos + len(word)
    # De-duplicate overlapping hits keeping the longest match at each start.
    hits.sort(key=lambda h: (h["start"], -(h["end"] - h["start"])))
    kept: list[dict[str, Any]] = []
    for hit in hits:
        if kept and hit["start"] < kept[-1]["end"] and hit["lexeme"] != kept[-1]["lexeme"]:
            continue
        kept.append(hit)
    return kept


def _parse_number_token(token: str) -> int | None:
    token = token.strip()
    if token.isdigit():
        return int(token)
    if token in CHINESE_DIGITS:
        return CHINESE_DIGITS[token]
    if "十" in token:
        left, _, right = token.partition("十")
        tens = CHINESE_DIGITS.get(left, 1) if left else 1
        ones = CHINESE_DIGITS.get(right, 0) if right else 0
        return tens * 10 + ones
    return None


def _resolve_char(command: dict[str, Any], text: str, draft: Draft) -> str:
    explicit = command.get("char") or command.get("target_char") or command.get("target_char_id")
    if explicit:
        explicit = str(explicit)
        if draft.glyph(explicit) is None:
            raise edit_error(
                f"指令目标字“{explicit}”不在字形草稿字库中",
                conflict_fields=["target_char"],
                unresolved_fields=["target_char"],
                target_char=explicit,
                available_chars=draft.chars,
            )
        return explicit
    pattern_match = re.search(r"([\u4e00-\u9fff])\s*字", text)
    if pattern_match and pattern_match.group(1) in draft.chars:
        return pattern_match.group(1)
    present = [ch for ch in draft.chars if ch in text]
    if len(present) == 1:
        return present[0]
    if len(present) > 1:
        raise edit_error(
            "指令文本同时出现多个字库字符，目标字不唯一",
            conflict_fields=["target_char"],
            unresolved_fields=["target_char"],
            candidate_chars=present,
            available_chars=draft.chars,
        )
    raise edit_error(
        "指令未能解析出字库中的目标字",
        conflict_fields=["target_char"],
        unresolved_fields=["target_char"],
        available_chars=draft.chars,
        instruction_text=text,
    )


def _stroke_aliases(glyph: Glyph, stroke: Stroke) -> tuple[str, ...]:
    aliases = {stroke.name, stroke.stroke_id}
    aliases.update(KIND_ALIASES.get(stroke.kind, ()))
    # Single-character name is the strongest natural reference (捺/撇/横...).
    return tuple(a for a in aliases if a)


def _resolve_stroke(command: dict[str, Any], text: str, glyph: Glyph) -> Stroke:
    explicit = command.get("stroke") or command.get("target_stroke") or command.get("target_stroke_id")
    if explicit:
        explicit = str(explicit)
        stroke = glyph.stroke(explicit) or glyph.stroke_by_order(_parse_number_token(explicit) or -1)
        if stroke is None:
            raise edit_error(
                f"目标字“{glyph.char}”不存在笔画编号“{explicit}”",
                conflict_fields=["target_stroke"],
                unresolved_fields=["target_stroke"],
                target_char=glyph.char,
                requested_stroke=explicit,
                available_strokes=[
                    {"stroke_id": s.stroke_id, "name": s.name, "order": s.order}
                    for s in glyph.strokes
                ],
            )
        return stroke

    number_match = re.search(r"第\s*([0-9]{1,2}|[一二两三四五六七八九十]{1,3})\s*[笔笔画画]", text)
    if number_match:
        order = _parse_number_token(number_match.group(1))
        stroke = glyph.stroke_by_order(order or -1)
        if stroke is None:
            raise edit_error(
                f"“{glyph.char}”只有 {len(glyph.strokes)} 个标注笔画，不存在第 {order} 笔",
                conflict_fields=["target_stroke"],
                unresolved_fields=["target_stroke"],
                target_char=glyph.char,
                requested_order=order,
                available_orders=[s.order for s in glyph.strokes],
                available_strokes=[
                    {"stroke_id": s.stroke_id, "name": s.name, "order": s.order}
                    for s in glyph.strokes
                ],
            )
        return stroke

    best: tuple[int, Stroke, str] | None = None  # (alias length, stroke, alias)
    for stroke in glyph.strokes:
        for alias in _stroke_aliases(glyph, stroke):
            pos = text.find(alias)
            if pos >= 0:
                if best is None or len(alias) > best[0]:
                    best = (len(alias), stroke, alias)
    if best is not None:
        return best[1]

    raise edit_error(
        f"指令未能在“{glyph.char}”中解析出目标笔画",
        conflict_fields=["target_stroke"],
        unresolved_fields=["target_stroke"],
        target_char=glyph.char,
        available_strokes=[
            {"stroke_id": s.stroke_id, "name": s.name, "order": s.order, "kind": s.kind}
            for s in glyph.strokes
        ],
        instruction_text=text,
    )


def _modifier_intensity(masked: str) -> tuple[float, dict[str, list[str]]]:
    strong = [w for w in STRONG_MODIFIERS if w in masked]
    mild = [w for w in MILD_MODIFIERS if w in masked]
    comparative = [w for w in COMPARATIVE_MODIFIERS if w in masked]
    if strong:
        intensity = 1.6
    elif comparative:
        intensity = 0.9
    elif mild:
        intensity = 0.45
    else:
        intensity = 1.0
    return intensity, {"strong": strong, "mild": mild, "comparative": comparative}


def parse_command(command: dict[str, Any], draft: Draft) -> dict[str, Any]:
    """Parse one instruction command into a structured condition dict."""
    command_id = str(command.get("id") or f"cmd-{len(command)}")
    text = str(command.get("text") or command.get("instruction") or "").strip()
    if not text:
        raise edit_error("编辑指令缺少自然语言文本（text/instruction）",
                         conflict_fields=["instruction_text"], command_id=command_id)

    char = _resolve_char(command, text, draft)
    glyph = draft.glyph(char)
    assert glyph is not None
    stroke = _resolve_stroke(command, text, glyph)

    thickness_masked, neutral_thick_hits = _mask_phrases(text, NEUTRAL_THICKNESS_PHRASES)
    curvature_masked, neutral_curv_hits = _mask_phrases(thickness_masked, NEUTRAL_CURVATURE_PHRASES)

    thick_hits = _scan_lexemes(curvature_masked, THICK_LEXEMES, "thickness", +1)
    thin_hits = _scan_lexemes(curvature_masked, THIN_LEXEMES, "thickness", -1)
    if thick_hits and thin_hits:
        raise edit_error(
            f"指令对同一笔画 {char}/{stroke.stroke_id} 给出互相矛盾的粗细描述",
            command_id=command_id,
            conflict_fields=["thickness"],
            conflicts=[
                {
                    "field": "thickness",
                    "target_char": char,
                    "target_stroke_id": stroke.stroke_id,
                    "values": ["thick", "thin"],
                    "evidence": [
                        {"polarity": "thick", "lexemes": [h["lexeme"] for h in thick_hits]},
                        {"polarity": "thin", "lexemes": [h["lexeme"] for h in thin_hits]},
                    ],
                }
            ],
        )

    curved_hits = _scan_lexemes(curvature_masked, CURVED_LEXEMES, "curvature", +1)
    flat_hits = _scan_lexemes(curvature_masked, FLAT_LEXEMES, "curvature", -1)
    natural_hits = _scan_lexemes(curvature_masked, NATURAL_CURV_LEXEMES, "curvature", 0)
    if curved_hits and flat_hits:
        raise edit_error(
            f"指令对同一笔画 {char}/{stroke.stroke_id} 给出互相矛盾的曲率描述",
            command_id=command_id,
            conflict_fields=["curvature"],
            conflicts=[
                {"field": "curvature", "values": ["curved", "flat"],
                 "evidence": [h["lexeme"] for h in curved_hits + flat_hits]},
            ],
        )

    sharpen_hits = _scan_lexemes(curvature_masked, SHARPEN_LEXEMES, "tip", 0)
    lift_up_hits = _scan_lexemes(curvature_masked, LIFT_UP_LEXEMES, "tip_lift", +1)
    lift_down_hits = _scan_lexemes(curvature_masked, LIFT_DOWN_LEXEMES, "tip_lift", -1)
    if lift_up_hits and lift_down_hits:
        raise edit_error(
            f"指令对 {char}/{stroke.stroke_id} 末端挑向给出互相矛盾的方向",
            command_id=command_id,
            conflict_fields=["tip_direction"],
            conflicts=[{"field": "tip_direction", "values": ["up", "down"]}],
        )

    intensity, modifier_hits = _modifier_intensity(curvature_masked)
    has_mild = bool(modifier_hits["mild"])
    has_strong = bool(modifier_hits["strong"])

    if thick_hits:
        thickness_polarity, thickness_label = +1, "thick"
        thickness_evidence = [h["lexeme"] for h in thick_hits]
    elif thin_hits:
        thickness_polarity, thickness_label = -1, "thin"
        thickness_evidence = [h["lexeme"] for h in thin_hits]
    else:
        thickness_polarity, thickness_label = 0, "neutral"
        thickness_evidence = [h["phrase"] for h in neutral_thick_hits]

    if curved_hits:
        curv_polarity, curv_label = +1, "curved"
        curv_evidence = [h["lexeme"] for h in curved_hits]
    elif flat_hits:
        curv_polarity, curv_label = -1, "flat"
        curv_evidence = [h["lexeme"] for h in flat_hits]
    elif natural_hits or neutral_curv_hits:
        curv_polarity, curv_label = 0, "natural"
        curv_evidence = [h["lexeme"] for h in natural_hits] + [h["phrase"] for h in neutral_curv_hits]
    else:
        curv_polarity, curv_label = 0, "neutral"
        curv_evidence = []

    lift_sign = 0
    lift_evidence: list[str] = []
    if lift_up_hits:
        lift_sign, lift_evidence = +1, [h["lexeme"] for h in lift_up_hits]
    elif lift_down_hits:
        lift_sign, lift_evidence = -1, [h["lexeme"] for h in lift_down_hits]

    direction_snippets = re.findall(r"(?:方向|走势|笔势)[^，。；,！？\n]{0,16}", text)
    direction_snippets += re.findall(r"顺[^，。；,！？\n]{0,10}而行", text)

    x0, y0, x1, y1 = stroke.bbox
    bbox_scale = max(x1 - x0, y1 - y0, 1.0)

    # --- semantic slots -> control coefficients (1.0 == keep draft behaviour) ---
    if thickness_polarity > 0:
        width_scale = round(1.0 + 0.5 * intensity, 4)
    elif thickness_polarity < 0:
        width_scale = round(max(0.45, 1.0 - 0.35 * intensity), 4)
    else:
        width_scale = 1.0

    if curv_polarity > 0:
        curvature_scale = round(1.0 + 0.7 * intensity, 4)
    elif curv_polarity < 0:
        curvature_scale = round(max(0.4, 1.0 - 0.45 * intensity), 4)
    else:
        curvature_scale = 1.0

    if sharpen_hits:
        sharpen_strength = 1.6 if has_strong else (0.9 if modifier_hits["comparative"] else (0.5 if has_mild else 1.0))
        tip_sharp_exponent = round(0.9 + 1.0 * sharpen_strength, 4)
    else:
        tip_sharp_exponent = 0.0

    if lift_sign != 0:
        lift_strength = 0.5 if has_mild else (1.6 if has_strong else 1.0)
        tip_lift_pt = round(lift_sign * 0.10 * bbox_scale * lift_strength, 4)
    else:
        tip_lift_pt = 0.0

    coefficients = {
        "width_scale": width_scale,
        "curvature_scale": curvature_scale,
        "direction_scale": 1.0,
        "latent_scale": 1.0,
        "tip_sharp_exponent": tip_sharp_exponent,
        "tip_lift_pt": tip_lift_pt,
    }

    overrides = command.get("coefficients") or command.get("control_coefficients") or {}
    coefficient_overrides: dict[str, Any] = {}
    if isinstance(overrides, dict):
        for key, value in overrides.items():
            if key in coefficients:
                coefficient_overrides[key] = float(value)
                coefficients[key] = float(value)
            else:
                coefficients[key] = value
                coefficient_overrides[key] = value

    seed = int(command.get("seed", DEFAULT_SEED))
    steps = int(command.get("steps", DEFAULT_STEPS))
    if not (MIN_STEPS <= steps <= MAX_STEPS):
        raise edit_error(
            f"生成步数 steps 必须在 [{MIN_STEPS}, {MAX_STEPS}] 之间，收到 {steps}",
            conflict_fields=["steps"], command_id=command_id,
        )

    slots = {
        "target": {
            "target_char": char,
            "target_stroke_id": stroke.stroke_id,
            "stroke_name": stroke.name,
            "stroke_kind": stroke.kind,
            "stroke_order": stroke.order,
            "contour_range": list(stroke.contour_range),
            "bbox_pt": [round(v, 4) for v in stroke.bbox],
        },
        "direction": {
            "raw_snippets": direction_snippets,
            "tip_vertical": lift_sign,
            "tip_keywords": lift_evidence,
            "sharpen_keywords": [h["lexeme"] for h in sharpen_hits],
        },
        "thickness": {
            "polarity": thickness_polarity,
            "label": thickness_label,
            "evidence": thickness_evidence,
            "neutral_phrases": [h["phrase"] for h in neutral_thick_hits],
        },
        "curvature": {
            "polarity": curv_polarity,
            "label": curv_label,
            "evidence": curv_evidence,
            "neutral_phrases": [h["phrase"] for h in neutral_curv_hits],
        },
        "tip": {
            "sharpen": bool(sharpen_hits),
            "lift_sign": lift_sign,
            "sharpen_evidence": [h["lexeme"] for h in sharpen_hits],
            "lift_evidence": lift_evidence,
        },
        "modifiers": {**modifier_hits, "intensity": intensity},
    }

    return {
        "command_id": command_id,
        "text": text,
        "seed": seed,
        "steps": steps,
        "slots": slots,
        "coefficients": coefficients,
        "coefficient_overrides": coefficient_overrides,
        "parser": "nl-slots/v1",
    }


def parse_instructions_batch(doc: dict[str, Any] | list[dict[str, Any]], draft: Draft) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Parse a whole instruction document.

    Returns ``(valid_commands, edit_failures)``.  Cross-command thickness
    contradictions for the same ``(char, stroke)`` are reported as E_EDIT
    failures and never reach generation.
    """
    if isinstance(doc, list):
        commands = doc
        batch_meta: dict[str, Any] = {}
    else:
        commands = doc.get("commands", [])
        batch_meta = {k: v for k, v in doc.items() if k != "commands"}

    valid: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []
    for command in commands:
        try:
            valid.append(parse_command(command, draft))
        except BusinessError as exc:
            failures.append(
                {
                    "command_id": str(command.get("id", f"cmd-{len(failures) + 1}")),
                    "text": str(command.get("text") or command.get("instruction") or ""),
                    "stage": "parse",
                    **exc.to_dict(),
                }
            )

    groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for parsed in valid:
        target = parsed["slots"]["target"]
        groups[(target["target_char"], target["target_stroke_id"])].append(parsed)

    blocked_ids: set[str] = set()
    batch_conflicts: list[dict[str, Any]] = []
    for (char, stroke_id), group in groups.items():
        polarities = {p["command_id"]: p["slots"]["thickness"]["polarity"] for p in group}
        thick_ids = [cid for cid, pol in polarities.items() if pol > 0]
        thin_ids = [cid for cid, pol in polarities.items() if pol < 0]
        if thick_ids and thin_ids:
            conflict = {
                "business_code": "E_EDIT",
                "stage": "batch-consistency",
                "message": f"同一笔画 {char}/{stroke_id} 的多个指令存在互相矛盾的粗细描述",
                "command_id": None,
                "conflict_fields": ["thickness"],
                "conflicts": [
                    {
                        "field": "thickness",
                        "target_char": char,
                        "target_stroke_id": stroke_id,
                        "thick_command_ids": thick_ids,
                        "thin_command_ids": thin_ids,
                    }
                ],
            }
            batch_conflicts.append(conflict)
            blocked_ids.update(thick_ids)
            blocked_ids.update(thin_ids)
            for cid in list(thick_ids) + list(thin_ids):
                failures.append({"command_id": cid, "text": next(p["text"] for p in group if p["command_id"] == cid), **conflict})

    if blocked_ids:
        valid = [p for p in valid if p["command_id"] not in blocked_ids]

    return valid, failures
