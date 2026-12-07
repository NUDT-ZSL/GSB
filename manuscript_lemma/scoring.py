"""候选词元生成、加权打分与版本约束裁决。"""

WEIGHT_STEM = 0.55
WEIGHT_AFFIX = 0.25
WEIGHT_CONTEXT = 0.20
AMBIG_GAP = 0.15


def build_stage_contexts(aligned, morphology_by_token):
    """每个修改阶段的上下文词形集合（归一后，含正文词与上下文列）。"""
    contexts = {}
    for item in aligned:
        stage = item["stage"]
        bucket = contexts.setdefault(stage, {})
        for word in item["context"] + [item["form"]]:
            morph = morphology_by_token.get(word)
            key = morph["normalized_form"] if morph else word
            bucket[key] = bucket.get(key, 0) + 1
    return contexts


def score_candidates(item, morph, lemmas, abbr_index, stage_contexts):
    stage = item["stage"]
    context_table = stage_contexts.get(stage, {})
    prefixes = tuple(
        seg["text"] for seg in morph["segments"] if seg["kind"] == "prefix"
    )
    suffixes = tuple(
        seg["text"] for seg in morph["segments"] if seg["kind"] == "suffix"
    )
    candidates = []
    for lemma in lemmas:
        stem_score, stem_evidence = _stem_similarity(morph, lemma, abbr_index)
        affix_score, affix_evidence = _affix_consistency(
            lemma, prefixes, suffixes, abbr_index
        )
        context_score, context_evidence = _context_cooccurrence(
            lemma, context_table
        )
        total = round(
            WEIGHT_STEM * stem_score
            + WEIGHT_AFFIX * affix_score
            + WEIGHT_CONTEXT * context_score,
            4,
        )
        candidates.append(
            {
                "lemma": lemma,
                "scores": {
                    "stem_similarity": round(stem_score, 4),
                    "affix_consistency": round(affix_score, 4),
                    "context_cooccurrence": round(context_score, 4),
                    "total": total,
                },
                "evidence": {
                    "stem": stem_evidence,
                    "affix": affix_evidence,
                    "context": context_evidence,
                },
            }
        )
    candidates.sort(key=lambda cand: (-cand["scores"]["total"], cand["lemma"]))
    return _mark_retained(candidates)


def _mark_retained(candidates):
    if not candidates:
        return candidates
    top = candidates[0]["scores"]["total"]
    for cand in candidates:
        retained = top - cand["scores"]["total"] <= AMBIG_GAP
        cand["retained"] = retained
    return candidates


def _stem_similarity(morph, lemma, abbr_index):
    full_form = morph["full_form"]
    if full_form == lemma:
        return 1.0, "full_form_equals_lemma"
    expanded = abbr_index.get(full_form)
    if expanded == lemma:
        return 1.0, "abbreviation_expansion_equals_lemma"
    base = expanded or full_form
    overlap = _longest_common_ratio(base, lemma)
    return overlap, "lcs_ratio=%.4f" % overlap


def _affix_consistency(lemma, prefixes, suffixes, abbr_index):
    if not prefixes and not suffixes:
        return 1.0, "no_affix"
    target = abbr_index.get(lemma, lemma)
    score = 1.0
    details = []
    for prefix in prefixes:
        if target.startswith(prefix):
            details.append("prefix:%s:present" % prefix)
        else:
            score -= 0.25
            details.append("prefix:%s:absent" % prefix)
    for suffix in suffixes:
        if target.endswith(suffix):
            details.append("suffix:%s:present" % suffix)
        else:
            score -= 0.25
            details.append("suffix:%s:absent" % suffix)
    return max(score, 0.0), ";".join(details)


def _context_cooccurrence(lemma, context_table):
    if not context_table:
        return 0.0, "empty_context"
    hits = context_table.get(lemma, 0)
    if hits:
        return 1.0, "cooccur_hits=%d" % hits
    return 0.0, "cooccur_hits=0"


def _longest_common_ratio(left, right):
    if not left or not right:
        return 0.0
    previous = [0] * (len(right) + 1)
    best = 0
    for char_left in left:
        current = [0]
        for idx, char_right in enumerate(right, start=1):
            value = previous[idx - 1] + 1 if char_left == char_right else 0
            current.append(value)
            if value > best:
                best = value
        previous = current
    return (2.0 * best) / (len(left) + len(right))

