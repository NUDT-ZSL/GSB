"""位置、范围、程度三类属性论元的句内抽取。"""

import re

NOT_STATED = "未述"


def extract_attributes(sentence, change, attribute_terms, text_map):
    """仅在变化提及所在分句内抽取属性，绝不跨分句拼接。"""
    text = sentence["text"]
    base = sentence["norm_start"]
    location = _extract_location(text, base, attribute_terms, text_map)
    extent = _extract_extent(text, base, attribute_terms, text_map)
    degree = _extract_degree(text, base, attribute_terms, text_map)
    return {
        "位置": location,
        "范围": extent,
        "程度": degree,
        "extraction_scope_sentence_order": sentence["order"],
    }


def _spans_to_terms(text, spans):
    return [
        {"surface": text[start:end], "rel_start": start, "rel_end": end}
        for start, end in sorted(spans)
    ]


def _pack(spans, base, text, text_map, value):
    if not spans:
        return {"state": NOT_STATED, "value": NOT_STATED}
    terms = _spans_to_terms(text, spans)
    norm_start = base + min(span[0] for span in spans)
    norm_end = base + max(span[1] for span in spans)
    return {
        "state": "已述",
        "value": value,
        "matched_terms": terms,
        "norm_span": [norm_start, norm_end],
        "raw_span": text_map.to_raw_span(norm_start, norm_end),
    }


def _extract_location(text, base, attribute_terms, text_map):
    spans = []
    for term in attribute_terms.get("orientation_terms", []):
        start = 0
        while True:
            found = text.find(term, start)
            if found < 0:
                break
            spans.append((found, found + len(term)))
            start = found + 1
    survey_number = None
    pattern = attribute_terms.get("survey_number_pattern")
    if pattern:
        match = re.search(pattern, text)
        if match:
            survey_number = {
                "value": match.group(),
                "rel_start": match.start(),
                "rel_end": match.end(),
            }
    merged = _merge_spans(spans)
    packed = _pack(
        merged,
        base,
        text,
        text_map,
        "".join(text[start:end] for start, end in merged),
    )
    packed["survey_number"] = survey_number
    if not merged and not survey_number:
        return {"state": NOT_STATED, "value": NOT_STATED, "survey_number": None}
    if not merged:
        packed["state"] = "已述"
        packed["value"] = survey_number["value"]
    return packed


def _extract_extent(text, base, attribute_terms, text_map):
    spans = []
    for pattern in attribute_terms.get("extent_patterns", []):
        for match in re.finditer(pattern, text):
            candidate = (match.start(), match.end())
            if all(
                not (candidate[0] < end and start < candidate[1])
                for start, end in spans
            ):
                spans.append(candidate)
    merged = _merge_spans(spans)
    return _pack(
        merged,
        base,
        text,
        text_map,
        "；".join(text[start:end] for start, end in merged),
    )


def _extract_degree(text, base, attribute_terms, text_map):
    spans = []
    for term in attribute_terms.get("degree_terms", []):
        start = 0
        while True:
            found = text.find(term, start)
            if found < 0:
                break
            spans.append((found, found + len(term)))
            start = found + 1
    merged = _merge_spans(spans)
    return _pack(
        merged,
        base,
        text,
        text_map,
        "；".join(text[start:end] for start, end in merged),
    )


def _merge_spans(spans):
    if not spans:
        return []
    ordered = sorted(spans)
    merged = [list(ordered[0])]
    for start, end in ordered[1:]:
        if start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [(start, end) for start, end in merged]
