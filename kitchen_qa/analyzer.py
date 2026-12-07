"""问句类型判定、槽位核对、答案类型裁决与候选步骤匹配。"""

from .errors import E_UNKNOWN_PREDICATE, PipelineError

TYPE_BY_RELATION = {
    "advmod:manner": "manner",
    "advmod:tmod": "timing",
    "dep:quant": "quantity",
}


def classify_question(tokens, focus_paths, root_idx):
    """依据疑问焦点到中心谓词的依存边判定四类问句。

    存在两条不同类型的路径时保留全部冲突证据，按“弧数少者优先、
    时序优先于方式”的保守规则给单一保守类型。
    """
    evidences = []
    duration_measure = any(
        token["pos"] == "M" and token["category"] == "duration"
        for token in tokens
    )
    for path in focus_paths:
        if path["focus_kind"] == "state_focus":
            evidences.append(
                {
                    "focus": path["focus_form"],
                    "edge": "conj:a-not-a",
                    "question_type": "state",
                    "arc_count": len(path["arcs"]),
                }
            )
            continue
        last_arc = path["arcs"][-1] if path["arcs"] else None
        edge = last_arc["relation"] if last_arc else ""
        q_type = TYPE_BY_RELATION.get(edge)
        if q_type is None or edge == "dep:unk":
            q_type = {
                "manner": "manner",
                "duration": "timing",
                "time_point": "timing",
                "quantity": "quantity",
            }.get(path["focus_kind"])
            edge = "focus:%s" % path["focus_kind"]
        if (
            path["focus_kind"] == "quantity"
            and tokens[root_idx]["pos"] == "ADJ"
        ):
            q_type = "state"
        if path["focus_kind"] == "quantity" and duration_measure:
            q_type = "timing"
        evidences.append(
            {
                "focus": path["focus_form"],
                "edge": edge,
                "question_type": q_type,
                "arc_count": len(path["arcs"]),
            }
        )
    distinct = {item["question_type"] for item in evidences}
    conflict = len(distinct) > 1
    if not evidences:
        q_type = "state" if tokens[root_idx]["pos"] == "ADJ" else None
    elif conflict:
        order = {"timing": 0, "state": 1, "quantity": 2, "manner": 3}
        chosen = sorted(
            evidences,
            key=lambda item: (item["arc_count"], order[item["question_type"]]),
        )[0]
        q_type = chosen["question_type"]
    else:
        q_type = evidences[0]["question_type"]
    return q_type, evidences, conflict


def build_predicate_args(tokens, heads, relations, root_idx):
    """抽取中心谓词及其论元结构。"""
    root_token = tokens[root_idx]
    arguments = []
    for token in tokens:
        idx = token["id"]
        if idx == root_idx or heads[idx] != root_idx:
            continue
        role = relations[idx]
        if role in {"ROOT", "aux", "discourse", "advmod:neg"}:
            continue
        arguments.append(
            {
                "token_id": idx,
                "form": token["form"],
                "pos": token["pos"],
                "category": token["category"],
                "role": role,
            }
        )
    return {
        "predicate_token_id": root_idx,
        "predicate_form": root_token["form"],
        "predicate_pos": root_token["pos"],
        "predicate_category": root_token["category"],
        "arguments": arguments,
    }


def ensure_known_predicate(tokens, root_idx):
    """中心谓词既非操作动词也非状态谓词时隔离失败。"""
    root_token = tokens[root_idx]
    if root_token["pos"] not in {"V", "ADJ"}:
        raise PipelineError(
            E_UNKNOWN_PREDICATE,
            "中心谓词 %s 未在操作动词与状态谓词词表中登记" % root_token["form"],
        )


def detect_missing_slots(tokens, q_type, rules):
    """按映射规则表的所需槽位逐项核对已出现论元。"""
    forms = {token["form"] for token in tokens}
    has_ingredient = any(token["pos"] == "N_ING" for token in tokens)
    has_demonstrative = any(token["pos"] == "DEM" for token in tokens)
    root_id = next(
        (token["id"] for token in tokens if token["pos"] in {"V", "ADJ"}),
        len(tokens),
    )
    preverbal_ingredient = any(
        token["pos"] == "N_ING" and token["id"] < root_id
        for token in tokens
    )
    has_time_noun = any(token["pos"] == "N_TIME" for token in tokens)
    has_measure = any(token["pos"] == "M" for token in tokens)
    slot_presence = {
        "operation_subject": preverbal_ingredient,
        "state_subject": has_ingredient,
        "target_ingredient": has_ingredient,
        "time_reference": has_time_noun,
        "quantity_target": has_ingredient,
        "measure_word": has_measure,
        "action": any(token["pos"] == "V" for token in tokens),
    }
    missing = []
    for slot_rule in rules[q_type]["required_slots"]:
        slot = slot_rule["slot"]
        if q_type == "manner" and slot == "operation_subject":
            present = has_ingredient
        else:
            present = slot_presence.get(slot, False)
        if present:
            continue
        missing.append(
            {
                "slot": slot,
                "default_kind": slot_rule["default_kind"],
                "followup": slot_rule["followup"],
                "observed_forms": sorted(forms),
            }
        )
    return missing


def arbitrate_answer_types(tokens, predicate_args, q_type, rules):
    """多答案类型一致性裁决，固定权重 2*谓词命中 + 食材命中。"""
    predicate_categories = {predicate_args["predicate_category"]}
    ingredient_categories = {
        token["category"]
        for token in tokens
        if token["pos"] == "N_ING"
    }
    focus_kinds = {
        token["category"]
        for token in tokens
        if token["pos"] == "PRON_Q"
    }
    if q_type == "timing" and any(
        token["pos"] == "M" and token["category"] == "duration"
        for token in tokens
    ):
        focus_kinds.add("duration")
    if q_type == "state":
        focus_kinds.discard("quantity")
    candidates = []
    for option in rules[q_type]["candidate_answer_types"]:
        triggers = option.get("trigger_interrogatives")
        if triggers and not (set(triggers) & focus_kinds):
            continue
        verb_hits = len(
            predicate_categories & set(option["verb_categories"])
        )
        ingredient_hits = len(
            ingredient_categories & set(option["ingredient_categories"])
        )
        weight = 2 * verb_hits + ingredient_hits
        candidates.append(
            {
                "answer_type": option["answer_type"],
                "verb_category_hits": verb_hits,
                "ingredient_category_hits": ingredient_hits,
                "weight": weight,
            }
        )
    candidates.sort(key=lambda item: (-item["weight"], item["answer_type"]))
    if not candidates:
        return [], candidates, False
    top_weight = candidates[0]["weight"]
    tied = [item for item in candidates if item["weight"] == top_weight]
    selected = [item["answer_type"] for item in tied]
    conflict = len(tied) > 1
    return selected, candidates, conflict


def match_steps(tokens, predicate_args, q_type, steps):
    """按谓词命中（权重 2）与食材命中（权重 1）排序候选步骤。"""
    predicate_form = predicate_args["predicate_form"]
    predicate_pos = predicate_args["predicate_pos"]
    ingredient_forms = [
        token["form"] for token in tokens if token["pos"] == "N_ING"
    ]
    scored = []
    for step in steps:
        verb_hit = (
            predicate_form in step["verbs"]
            if predicate_pos == "V"
            else False
        )
        hit_ingredients = [
            form for form in ingredient_forms if form in step["ingredients"]
        ]
        if not verb_hit and not hit_ingredients:
            continue
        verb_score = 2 if verb_hit else 0
        ingredient_score = len(hit_ingredients)
        score = verb_score + ingredient_score
        scored.append(
            {
                "step_id": step["step_id"],
                "title": step["title"],
                "score": score,
                "verb_score": verb_score,
                "ingredient_score": ingredient_score,
                "predicate_hit": verb_hit,
                "ingredient_hits": hit_ingredients,
                "basis": _build_basis(
                    predicate_form, verb_hit, hit_ingredients, step
                ),
            }
        )
    scored.sort(
        key=lambda item: (
            -item["verb_score"],
            -item["ingredient_score"],
            -item["score"],
            item["step_id"],
        )
    )
    if not scored:
        reason = (
            "步骤目录中没有任何步骤命中中心谓词“%s”（%s类）或已识别食材%s；"
            "谓词命中数=0，食材命中数=0"
            % (
                predicate_form,
                predicate_args["predicate_pos"],
                ingredient_forms or "[]",
            )
        )
        return [], reason
    return scored, ""


def _build_basis(predicate_form, verb_hit, hit_ingredients, step):
    parts = []
    if verb_hit:
        parts.append(
            "谓词“%s”命中步骤动词表 %s（+2）"
            % (predicate_form, step["verbs"])
        )
    if hit_ingredients:
        parts.append(
            "食材 %s 命中步骤食材表 %s（+%d）"
            % (
                hit_ingredients,
                step["ingredients"],
                len(hit_ingredients),
            )
        )
    return "；".join(parts)
