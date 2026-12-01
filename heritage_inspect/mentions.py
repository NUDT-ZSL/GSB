"""构件提及、回指表述与变化触发词的句内扫描。"""

import re


def _all_literal_spans(text, surface):
    spans = []
    start = 0
    while True:
        found = text.find(surface, start)
        if found < 0:
            return spans
        spans.append((found, found + len(surface)))
        start = found + 1


def _overlaps(span, claimed):
    start, end = span
    for claimed_start, claimed_end in claimed:
        if start < claimed_end and claimed_start < end:
            return True
    return False


def scan_component_mentions(sentence, instances, component_lexicon):
    """扫描句内构件实例、回指表述与裸类型名，返回不重叠提及列表。"""
    text = sentence["text"]
    base = sentence["norm_start"]
    claimed = []
    mentions = []

    instance_surfaces = []
    for instance in instances:
        for surface in instance.get("names", [instance["id"]]):
            instance_surfaces.append((surface, instance))
    instance_surfaces.sort(key=lambda item: len(item[0]), reverse=True)
    for surface, instance in instance_surfaces:
        for rel_start, rel_end in _all_literal_spans(text, surface):
            span = (rel_start, rel_end)
            if _overlaps(span, claimed):
                continue
            claimed.append(span)
            mentions.append(
                _make_mention(
                    "instance",
                    surface,
                    base,
                    span,
                    sentence,
                    type_hint=instance["type"],
                    instance_id=instance["id"],
                )
            )

    anaphor_surfaces = []
    for type_entry in component_lexicon["component_types"]:
        for surface in type_entry.get("anaphors", []):
            anaphor_surfaces.append((surface, type_entry["type_name"]))
    for surface in component_lexicon.get("neutral_anaphors", []):
        anaphor_surfaces.append((surface, None))
    anaphor_surfaces.sort(key=lambda item: len(item[0]), reverse=True)
    for surface, type_hint in anaphor_surfaces:
        for rel_start, rel_end in _all_literal_spans(text, surface):
            span = (rel_start, rel_end)
            if _overlaps(span, claimed):
                continue
            claimed.append(span)
            mentions.append(
                _make_mention(
                    "anaphor",
                    surface,
                    base,
                    span,
                    sentence,
                    type_hint=type_hint,
                )
            )

    type_surfaces = []
    for type_entry in component_lexicon["component_types"]:
        type_surfaces.append((type_entry["type_name"], type_entry["type_name"]))
        for alias in type_entry.get("aliases", []):
            type_surfaces.append((alias, type_entry["type_name"]))
    type_surfaces.sort(key=lambda item: len(item[0]), reverse=True)
    for surface, type_hint in type_surfaces:
        for rel_start, rel_end in _all_literal_spans(text, surface):
            span = (rel_start, rel_end)
            if _overlaps(span, claimed):
                continue
            claimed.append(span)
            mentions.append(
                _make_mention(
                    "type_only",
                    surface,
                    base,
                    span,
                    sentence,
                    type_hint=type_hint,
                )
            )

    mentions.sort(key=lambda item: item["norm_start"])
    return mentions


def _make_mention(
    kind, surface, base, span, sentence, type_hint=None, instance_id=None
):
    rel_start, rel_end = span
    return {
        "kind": kind,
        "surface": surface,
        "type_hint": type_hint,
        "instance_id": instance_id,
        "sentence_order": sentence["order"],
        "paragraph_id": sentence["paragraph_id"],
        "rel_start": rel_start,
        "rel_end": rel_end,
        "norm_start": base + rel_start,
        "norm_end": base + rel_end,
        "raw_span": sentence["raw_span"],
    }


def scan_change_mentions(sentence, trigger_entries, text_map):
    """定位变化触发词，同一字符区间只保留一个类型，长串优先。"""
    text = sentence["text"]
    base = sentence["norm_start"]
    candidates = []
    for entry in trigger_entries:
        if entry.get("mode", "literal") == "regex":
            for match in re.finditer(entry["surface"], text):
                if match.group():
                    candidates.append((match.start(), match.end(), entry))
        else:
            for rel_start, rel_end in _all_literal_spans(text, entry["surface"]):
                candidates.append((rel_start, rel_end, entry))
    candidates.sort(
        key=lambda item: (-(item[1] - item[0]), -item[2].get("priority", 100))
    )
    claimed = []
    changes = []
    for rel_start, rel_end, entry in candidates:
        if _overlaps((rel_start, rel_end), claimed):
            continue
        claimed.append((rel_start, rel_end))
        norm_start = base + rel_start
        norm_end = base + rel_end
        changes.append(
            {
                "change_type": entry["type"],
                "surface": entry["surface"],
                "matched_text": text[rel_start:rel_end],
                "match_mode": entry.get("mode", "literal"),
                "match_source": entry.get("source", "direct"),
                "rule_id": entry.get("rule_id"),
                "sentence_order": sentence["order"],
                "paragraph_id": sentence["paragraph_id"],
                "rel_start": rel_start,
                "rel_end": rel_end,
                "norm_start": norm_start,
                "norm_end": norm_end,
                "norm_span": [norm_start, norm_end],
                "raw_span": text_map.to_raw_span(norm_start, norm_end),
            }
        )
    changes.sort(key=lambda item: item["norm_start"])
    return changes
