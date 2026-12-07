"""主管线：对齐 → 切分 → 打分 → 版本约束 → 歧义标注 → 样本评估。"""

from .alignment import align_tokens
from .morphology import segment_form
from .scoring import (
    AMBIG_GAP,
    WEIGHT_AFFIX,
    WEIGHT_CONTEXT,
    WEIGHT_STEM,
    build_stage_contexts,
    score_candidates,
)


def run_pipeline(tokens, versions, variants, rules, samples):
    aligned, unaligned = align_tokens(tokens, versions)

    morphology_by_form = {}
    for item in aligned:
        morphology_by_form.setdefault(
            item["form"], segment_form(item["form"], variants, rules)
        )

    stage_contexts = build_stage_contexts(aligned, morphology_by_form)
    lemmas = sorted({entry["lemma"] for entry in versions})
    abbr_index = {
        rule["target"]: rule["expansion"] for rule in rules["abbreviation"]
    }
    stage_entry_lemmas = _stage_entry_lemmas(versions)

    records = []
    for item in aligned:
        morph = morphology_by_form[item["form"]]
        candidates = score_candidates(
            item, morph, lemmas, abbr_index, stage_contexts
        )
        record = _build_record(
            item, morph, candidates, stage_entry_lemmas, abbr_index
        )
        records.append(record)

    review = [_review_record(record) for record in records if record["ambiguous"]]
    review.sort(key=lambda record: record["token_id"])
    evaluation = evaluate(samples, aligned, unaligned, records)

    return {
        "records": records,
        "review": review,
        "aligned": aligned,
        "unaligned": unaligned,
        "morphology_by_form": morphology_by_form,
        "evaluation": evaluation,
        "params": {
            "weight_stem": WEIGHT_STEM,
            "weight_affix": WEIGHT_AFFIX,
            "weight_context": WEIGHT_CONTEXT,
            "ambiguity_gap": AMBIG_GAP,
        },
    }


def _stage_entry_lemmas(versions):
    table = {}
    for entry in versions:
        table.setdefault((entry["stage"], entry["entry_id"]), entry["lemma"])
    return table


def _build_record(item, morph, candidates, stage_entry_lemmas, abbr_index):
    version_lemma = item["version_lemma"]
    retained = [cand for cand in candidates if cand["retained"]]
    top_lemma = candidates[0]["lemma"]

    conflicts = []
    if top_lemma != version_lemma:
        conflicts.append(
            {
                "type": "score_vs_version",
                "source": "scoring",
                "detail": "top_scored=%s version_lemma=%s"
                % (top_lemma, version_lemma),
            }
        )

    competing = next(
        (
            cand
            for cand in retained
            if cand["lemma"] != version_lemma
            and cand["evidence"]["context"] != "cooccur_hits=0"
            and not cand["evidence"]["context"].startswith("cooccur_hits=0")
        ),
        None,
    )
    if competing is not None:
        conflicts.append(
            {
                "type": "context_vs_version",
                "source": "context",
                "detail": "context_lemma=%s version_lemma=%s total=%s"
                % (
                    competing["lemma"],
                    version_lemma,
                    competing["scores"]["total"],
                ),
            }
        )

    blocked = sorted(
        {
            lemma
            for (stage, entry_id), lemma in stage_entry_lemmas.items()
            if stage == item["stage"]
            and entry_id != item["entry_id"]
        }
    )

    ambiguity_reasons = []
    if len(retained) > 1:
        ambiguity_reasons.append("score_gap<=%.2f" % AMBIG_GAP)
    if any(conflict["type"] == "context_vs_version" for conflict in conflicts):
        ambiguity_reasons.append("version_context_conflict")

    return {
        "token_id": item["token_id"],
        "line_no": item["line_no"],
        "source_lineno": item["source_lineno"],
        "stage": item["stage"],
        "page": item["page"],
        "slot": item["slot"],
        "entry_id": item["entry_id"],
        "original_form": morph["original_form"],
        "normalized_form": morph["normalized_form"],
        "full_form": morph["full_form"],
        "variant_rules": morph["variant_rules"],
        "segments": morph["segments"],
        "candidates": candidates,
        "retained_lemmas": [cand["lemma"] for cand in retained],
        "version_constraint": {
            "entry_id": item["entry_id"],
            "assigned_lemma": version_lemma,
            "blocked_same_stage_lemmas": blocked,
        },
        "conflicts": conflicts,
        "ambiguous": bool(ambiguity_reasons),
        "ambiguity_reasons": ambiguity_reasons,
        "status": "ambiguous" if ambiguity_reasons else "resolved",
    }


def _review_record(record):
    return {
        "token_id": record["token_id"],
        "stage": record["stage"],
        "page": record["page"],
        "slot": record["slot"],
        "entry_id": record["entry_id"],
        "form": record["original_form"],
        "normalized_form": record["normalized_form"],
        "retained_lemmas": list(record["retained_lemmas"]),
        "assigned_lemma": record["version_constraint"]["assigned_lemma"],
        "ambiguity_reasons": list(record["ambiguity_reasons"]),
        "conflicts": list(record["conflicts"]),
        "candidate_evidence": [
            {
                "lemma": cand["lemma"],
                "scores": dict(cand["scores"]),
                "evidence": dict(cand["evidence"]),
            }
            for cand in record["candidates"]
        ],
        "segments": list(record["segments"]),
        "variant_rules": list(record["variant_rules"]),
    }


def evaluate(samples, aligned, unaligned, records):
    aligned_forms = {item["form"] for item in aligned}
    unaligned_forms = {item["form"] for item in unaligned}
    assignments = {}
    for record in records:
        assignments.setdefault(record["original_form"], set()).add(
            record["version_constraint"]["assigned_lemma"]
        )

    result = {
        "total_samples": len(samples),
        "evaluated": 0,
        "correct": 0,
        "errors": [],
        "uncovered": [],
        "coverage_note": (
            "未登录或未对齐词条列入未覆盖清单并单独计数，"
            "不计入准确率分母"
        ),
        "by_category": {},
    }
    categories = ("variant", "abbreviation", "affix")
    for category in categories:
        result["by_category"][category] = {
            "total": 0, "evaluated": 0, "correct": 0,
            "uncovered": 0, "errors": 0, "accuracy": None,
        }

    for sample in samples:
        bucket = result["by_category"][sample["category"]]
        bucket["total"] += 1
        form = sample["form"]
        if form not in aligned_forms:
            reason = "UNALIGNED_FORM" if form in unaligned_forms else "UNSEEN_FORM"
            result["uncovered"].append(
                {
                    "form": form,
                    "expected_lemma": sample["lemma"],
                    "category": sample["category"],
                    "reason": reason,
                }
            )
            bucket["uncovered"] += 1
            continue
        result["evaluated"] += 1
        bucket["evaluated"] += 1
        assigned = assignments.get(form, set())
        if assigned == {sample["lemma"]}:
            result["correct"] += 1
            bucket["correct"] += 1
        else:
            entry = {
                "form": form,
                "expected_lemma": sample["lemma"],
                "assigned_lemmas": sorted(assigned),
                "category": sample["category"],
            }
            result["errors"].append(entry)
            bucket["errors"] += 1

    result["accuracy"] = (
        round(result["correct"] / result["evaluated"], 4)
        if result["evaluated"] else None
    )
    for bucket in result["by_category"].values():
        bucket["accuracy"] = (
            round(bucket["correct"] / bucket["evaluated"], 4)
            if bucket["evaluated"] else None
        )
    result["uncovered_count"] = len(result["uncovered"])
    return result

