"""Rule-based sense scoring with transparent context evidence."""

from __future__ import annotations
from typing import Dict, List, Optional, Tuple


def _partial_match(text: str, terms: List[str]) -> Tuple[bool, Optional[str]]:
    if text in terms:
        return True, text
    if len(text) >= 2:
        for term in terms:
            if len(term) >= 2 and (term in text or text in term):
                return True, term
    return False, None


def _sibling_category_match(candidate_term: dict, sense: dict, text: str, resources: dict) -> bool:
    entries = resources["tool_surface_index"].get(text, [])
    for other_sense in candidate_term["senses"]:
        if other_sense["sense_id"] == sense["sense_id"]:
            continue
        if any(entry["tool"]["category"] in other_sense.get("tool_categories", []) for entry in entries):
            return True
        if text in other_sense.get("tool_names", []):
            return True
    return False


def score_candidate(candidate: dict, resources: dict, gap_threshold: float) -> dict:
    term = resources["term_by_id"][candidate["term_id"]]
    sense_scores: List[dict] = []
    positive_evidence_count = 0

    for sense in term["senses"]:
        score = 0.0
        evidence: List[dict] = []
        fragments: List[str] = []

        def add(points: float, code: str, description: str, fragment: Optional[str] = None) -> None:
            nonlocal score, positive_evidence_count
            score += points
            item = {
                "code": code,
                "points": round(points, 3),
                "description": description,
                "fragment": fragment,
            }
            evidence.append(item)
            if points > 0:
                positive_evidence_count += 1
            if fragment and fragment not in fragments:
                fragments.append(fragment)

        process_id = candidate.get("process_id")
        if process_id == sense["process_id"]:
            add(
                3.0,
                "process_match",
                f"候选所属工序「{candidate['process_name']}」与义项工序「{sense['process_name']}」一致",
                f"工序段落：{candidate['process_name']}（归属方式：{candidate['process_attribution']}）",
            )
        elif process_id is not None:
            add(
                -2.0,
                "process_mismatch",
                f"候选所属工序「{candidate['process_name']}」与义项工序「{sense['process_name']}」冲突",
                f"工序段落：{candidate['process_name']}",
            )
        else:
            add(
                0.0,
                "process_absent",
                "候选未能归属到明确工序段落，工序证据缺失",
                candidate["sentence_text"],
            )

        # The candidate surface itself can be a listed tool name (e.g. 墨斗).
        self_tool_entries = resources["tool_surface_index"].get(candidate["matched_text"], [])
        for entry in self_tool_entries:
            tool = entry["tool"]
            if tool["category"] in sense.get("tool_categories", []) or candidate["matched_text"] in sense.get("tool_names", []):
                add(
                    4.0,
                    "candidate_is_tool",
                    f"候选词形「{candidate['matched_text']}」是工具清单中的「{tool['name']}」，类别 {tool['category']}",
                    f"{candidate['matched_text']} / {tool['category_name']} / {entry['process']['process_name']}",
                )
            elif _sibling_category_match(term, sense, candidate["matched_text"], resources):
                add(
                    -1.5,
                    "candidate_tool_category_mismatch",
                    f"候选工具「{tool['name']}」类别指向同术语另一义项",
                    candidate["matched_text"],
                )

        # Direct dependency neighbors are the strongest structural evidence.
        direct_tool_texts = set()
        direct_object_texts = set()
        for fact in candidate.get("dependency_neighbors", []):
            other_text = fact["text"]
            relation = fact["relation"]
            if relation == "tool":
                direct_tool_texts.add(other_text)
                entries = resources["tool_surface_index"].get(other_text, [])
                current_match = any(
                    entry["tool"]["category"] in sense.get("tool_categories", [])
                    or other_text in sense.get("tool_names", [])
                    or sense["sense_id"] in entry["tool"].get("sense_ids", [])
                    for entry in entries
                )
                if current_match:
                    relation_bonus = 0.5 if relation in sense.get("dependency_relations", []) else 0.0
                    add(
                        3.5 + relation_bonus,
                        "dependency_tool",
                        f"依存邻接「{other_text}」（{fact['relation_zh']}）命中该义项工具类别",
                        f"{other_text} --{relation}--> {candidate['term']}({candidate['matched_text']})",
                    )
                elif _sibling_category_match(term, sense, other_text, resources):
                    add(
                        -1.5,
                        "dependency_tool_mismatch",
                        f"依存工具「{other_text}」属于同术语另一义项的工具类别",
                        f"{other_text} --{relation}--> {candidate['matched_text']}",
                    )

            if relation == "obj" and fact.get("side") == "dependent":
                direct_object_texts.add(other_text)
                exact = other_text in sense.get("object_terms", [])
                partial, matched_term = _partial_match(other_text, sense.get("object_terms", []))
                if exact or partial:
                    points = 3.0 if exact else 2.0
                    relation_bonus = 0.5 if relation in sense.get("dependency_relations", []) else 0.0
                    add(
                        points + relation_bonus,
                        "dependency_object",
                        f"宾语依存邻接「{other_text}」命中义项对象词「{matched_term or other_text}」",
                        f"{other_text} --obj--> {candidate['matched_text']}",
                    )
                else:
                    sibling_match = False
                    for other_sense in term["senses"]:
                        if other_sense["sense_id"] == sense["sense_id"]:
                            continue
                        sibling_match, _ = _partial_match(other_text, other_sense.get("object_terms", []))
                        if sibling_match:
                            break
                    if sibling_match:
                        add(
                            -1.0,
                            "dependency_object_mismatch",
                            f"宾语「{other_text}」更符合同术语另一义项的对象范围",
                            f"{other_text} --obj--> {candidate['matched_text']}",
                        )

            if relation in {"mod", "advmod"} and fact.get("side") == "dependent":
                if other_text in sense.get("context_terms", []) or other_text in sense.get("action_terms", []):
                    add(
                        1.0,
                        "dependency_modifier",
                        f"修饰依存邻接「{other_text}」与义项上下文词一致",
                        f"{other_text} --{relation}--> {candidate['matched_text']}",
                    )

        # Work-record component evidence attached to direct objects.
        for component_evidence in candidate.get("component_evidence", []):
            if sense["sense_id"] in component_evidence.get("sense_ids", []) if "sense_ids" in component_evidence else False:
                add(
                    1.5,
                    "work_component_sense",
                    f"作品《{component_evidence['work_name']}》部件「{component_evidence['component_name']}」关联该义项",
                    f"{component_evidence['text']} → {component_evidence['component_name']}（{component_evidence['work_id']}）",
                )
            elif component_evidence.get("process_id") == sense["process_id"]:
                add(
                    0.8,
                    "work_component_process",
                    f"宾语对应作品部件「{component_evidence['component_name']}」，位于{senses_process_label(sense)}",
                    f"{component_evidence['text']} → {component_evidence['component_name']}",
                )

        # Sentence-wide tool-list context, with lower weight than direct dependency.
        for tool_evidence in candidate.get("tool_evidence", []):
            if tool_evidence.get("direct_dependency"):
                continue
            if (
                tool_evidence["category"] in sense.get("tool_categories", [])
                or tool_evidence["tool_name"] in sense.get("tool_names", [])
            ):
                add(
                    1.2,
                    "sentence_tool_context",
                    f"同句工具清单证据「{tool_evidence['text']}={tool_evidence['tool_name']}」属于该义项类别",
                    f"同句工具：{tool_evidence['text']}（{tool_evidence['process_name']}）",
                )
            elif _sibling_category_match(term, sense, tool_evidence["text"], resources):
                add(
                    -0.5,
                    "sentence_tool_mismatch",
                    f"同句工具「{tool_evidence['text']}」指向同术语另一义项",
                    f"同句工具：{tool_evidence['text']}",
                )

        if candidate["matched_text"] in sense.get("action_terms", []):
            add(
                1.5,
                "action_form_match",
                f"候选原文片段「{candidate['matched_text']}」是该义项的动作词形",
                candidate["matched_text"],
            )

        object_hits = []
        for object_term in sense.get("object_terms", []):
            if object_term in candidate["sentence_text"] and object_term not in direct_object_texts:
                object_hits.append(object_term)
        if object_hits:
            add(
                min(1.6, 0.8 * len(set(object_hits))),
                "sentence_object_context",
                f"句中出现义项对象词：{('、'.join(sorted(set(object_hits))))}",
                candidate["sentence_text"],
            )

        context_hits = []
        for context_term in sense.get("context_terms", []):
            if context_term and context_term in candidate["sentence_text"]:
                context_hits.append(context_term)
        if context_hits:
            add(
                min(1.8, 0.6 * len(set(context_hits))),
                "context_keywords",
                f"工序/动作上下文词命中：{('、'.join(sorted(set(context_hits))))}",
                candidate["sentence_text"],
            )

        sense_scores.append(
            {
                "sense_id": sense["sense_id"],
                "label": sense["label"],
                "process_id": sense["process_id"],
                "process_name": sense["process_name"],
                "score": round(score, 3),
                "evidence": evidence,
                "context_fragments": fragments,
            }
        )

    ranked = sorted(sense_scores, key=lambda item: (-item["score"], item["sense_id"]))
    polysemous = len(term["senses"]) > 1
    top = ranked[0]
    second = ranked[1] if len(ranked) > 1 else None
    score_gap = round(top["score"] - second["score"], 3) if second else None

    low_reasons: List[str] = []
    has_positive_evidence = positive_evidence_count > 0
    if polysemous:
        if not has_positive_evidence:
            low_reasons.append("全部上下文证据缺失，所有候选义项均无正分证据")
        if score_gap is not None and score_gap < gap_threshold:
            low_reasons.append(f"最高与次高义项得分差 {score_gap} 小于阈值 {gap_threshold}")

    auto_low = bool(low_reasons)
    auto_selected = None if auto_low else top["sense_id"]

    return {
        "term_id": candidate["term_id"],
        "term": candidate["term"],
        "polysemous": polysemous,
        "candidate_senses": [
            {"sense_id": sense["sense_id"], "label": sense["label"], "process_name": sense["process_name"]}
            for sense in term["senses"]
        ],
        "scores": ranked,
        "top_sense_id": top["sense_id"],
        "auto_selected_sense_id": auto_selected,
        "auto_low_confidence": auto_low,
        "auto_score_gap": score_gap,
        "low_reasons": low_reasons,
        "gap_threshold": gap_threshold,
        "has_positive_evidence": has_positive_evidence,
        "context_snippet": candidate["sentence_text"],
    }


def senses_process_label(sense: dict) -> str:
    return f"「{sense.get('process_name', sense.get('process_id'))}」"


def apply_teacher_confirmation(candidate: dict, scoring: dict, confirmation: Optional[dict]) -> dict:
    result = dict(scoring)
    if confirmation:
        sense_id = confirmation["sense_id"]
        valid_ids = {item["sense_id"] for item in scoring["candidate_senses"]}
        if sense_id not in valid_ids:
            raise ValueError(f"确认义项 {sense_id} 不属于术语 {candidate['term']} 的候选义项")
        result["selected_sense_id"] = sense_id
        result["low_confidence"] = False
        result["decision_source"] = "teacher_confirmed"
        result["confirmation"] = {
            "confirmed_by": confirmation.get("confirmed_by"),
            "confirmed_at": confirmation.get("confirmed_at"),
            "note": confirmation.get("note"),
            "confirmation_id": confirmation.get("confirmation_id"),
        }
    else:
        result["selected_sense_id"] = scoring["auto_selected_sense_id"]
        result["low_confidence"] = scoring["auto_low_confidence"]
        result["decision_source"] = "rule_score" if scoring["auto_selected_sense_id"] else "pending_review"
    return result
