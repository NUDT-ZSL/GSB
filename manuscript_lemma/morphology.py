"""异体字归一、缩写还原与前缀/后缀/词干切分。"""


def normalize_form(form, variants):
    """按异体字对照表逐字归一，返回 (规范字形, 命中规则列表)。"""
    chars = []
    hits = []
    for char in form:
        if char in variants:
            canonical, rule_id = variants[char]
            chars.append(canonical)
            hits.append({"from": char, "to": canonical, "rule_id": rule_id})
        else:
            chars.append(char)
    return "".join(chars), hits


def segment_form(form, variants, rules):
    normalized, variant_hits = normalize_form(form, variants)
    prefixes, suffixes, abbreviations = (
        rules["prefix"], rules["suffix"], rules["abbreviation"]
    )

    matched_prefixes = []
    remainder = normalized
    while True:
        hit = _first_match(remainder, prefixes, at_start=True)
        if hit is None:
            break
        matched_prefixes.append(
            {"kind": "prefix", "text": hit["target"], "rule_id": hit["rule_id"]}
        )
        remainder = remainder[len(hit["target"]):]

    matched_suffixes = []
    while True:
        hit = _first_match(remainder, suffixes, at_start=False)
        if hit is None or len(remainder) <= len(hit["target"]):
            break
        matched_suffixes.append(
            {"kind": "suffix", "text": hit["target"], "rule_id": hit["rule_id"]}
        )
        remainder = remainder[: len(remainder) - len(hit["target"])]

    abbr_hit = _exact_match(remainder, abbreviations)
    if abbr_hit is not None:
        expansion = abbr_hit["expansion"]
        segments = list(matched_prefixes)
        segments.append(
            {
                "kind": "stem",
                "text": remainder,
                "rule_id": "STEM-ABBR",
                "expansion": expansion,
                "expansion_rule_id": abbr_hit["rule_id"],
            }
        )
        segments.extend(matched_suffixes)
        return _result(form, normalized, variant_hits, segments, expansion)

    if matched_prefixes or matched_suffixes:
        segments = list(matched_prefixes)
        segments.append({"kind": "stem", "text": remainder, "rule_id": "STEM-PLAIN"})
        segments.extend(matched_suffixes)
        return _result(form, normalized, variant_hits, segments, remainder)

    segments = [
        {"kind": "unsegmented", "text": normalized, "rule_id": "UNSEG-01"}
    ]
    return _result(form, normalized, variant_hits, segments, normalized)


def _first_match(text, rule_bucket, at_start):
    for rule in rule_bucket:
        target = rule["target"]
        if at_start and text.startswith(target) and len(text) > len(target):
            return rule
        if not at_start and text.endswith(target) and len(text) > len(target):
            return rule
    return None


def _exact_match(text, rule_bucket):
    for rule in rule_bucket:
        if rule["target"] == text:
            return rule
    return None


def _result(original, normalized, variant_hits, segments, full_form):
    return {
        "original_form": original,
        "normalized_form": normalized,
        "variant_rules": variant_hits,
        "segments": segments,
        "full_form": full_form,
    }

