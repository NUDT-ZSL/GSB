"""Rule-based projective dependency parser with a guaranteed single root."""

from __future__ import annotations
from typing import Dict, List, Optional, Tuple


RELATION_ZH = {
    "root": "根节点",
    "nsubj": "主语",
    "obj": "宾语",
    "iobj": "间接宾语",
    "tool": "工具状语",
    "mod": "修饰语",
    "advmod": "状语修饰",
    "num": "数量修饰",
    "clf": "量词",
    "case": "介词标记",
    "cc": "并列连词",
    "conj": "并列成分",
    "mark": "结构标记",
    "aux": "助词",
    "loc": "方位",
    "locative": "处所状语",
    "comp": "补语",
    "punct": "标点",
    "dep": "一般依存",
    "clause": "从句",
}

CONJUNCTIONS = {"和", "与", "及", "并且", "以及"}
PREP_TOOL = {"用", "拿", "使用"}
PREP_OBJECT = {"把", "将"}
DIRECTIONAL_COMPLEMENTS = {"出", "去", "来", "起", "上", "下", "进", "回"}
LIGHT_VERBS_TAKING_VERB_OBJECT = {"练习", "学习", "进行", "开始"}


def relation_name(relation: str) -> str:
    return RELATION_ZH.get(relation, relation)


def choose_root(tokens: List[dict]) -> int:
    verbs = [token["id"] for token in tokens if token["pos"] == "动词"]
    if verbs:
        return verbs[0]
    content_nouns = [
        token["id"]
        for token in tokens
        if token["pos"] in {"名词", "代词", "方位词"} and token["text"] not in {"上", "下", "后", "前"}
    ]
    if content_nouns:
        return content_nouns[0]
    return tokens[0]["id"]


def parse_dependencies(sentence: dict) -> dict:
    tokens = sentence["tokens"]
    token_by_id: Dict[int, dict] = {token["id"]: token for token in tokens}
    root_id = choose_root(tokens)

    parent: Dict[int, Optional[int]] = {root_id: None}
    relation: Dict[int, str] = {root_id: "root"}

    def add(dependent: int, head: int, rel: str, overwrite: bool = False) -> None:
        if dependent == head or dependent not in token_by_id or head not in token_by_id:
            return
        if dependent in parent and not overwrite:
            return
        parent[dependent] = head
        relation[dependent] = rel

    def nearest_content(start: int, step: int) -> Optional[int]:
        cursor = start
        while 0 <= cursor < len(tokens):
            token = tokens[cursor]
            if token["pos"] != "标点":
                return token["id"]
            cursor += step
        return None

    # Coordination first so coordinated phrases share one phrase head.
    for index, token in enumerate(tokens):
        if token["text"] in CONJUNCTIONS:
            left = nearest_content(index - 1, -1)
            right = nearest_content(index + 1, 1)
            if left is not None and right is not None:
                add(right, left, "conj")
                add(token["id"], right, "cc")

    # Structural particles and localizers.
    for index, token in enumerate(tokens):
        if token["text"] == "的" and index > 0:
            add(token["id"], tokens[index - 1]["id"], "mark")
        elif token["text"] in {"了", "着", "过"} and index > 0 and tokens[index - 1]["pos"] == "动词":
            add(token["id"], tokens[index - 1]["id"], "aux")
        elif token["pos"] == "方位词" and index > 0 and tokens[index - 1]["pos"] in {"名词", "动词"}:
            add(token["id"], tokens[index - 1]["id"], "loc")

    # Numeral-classifier phrases.
    for index, token in enumerate(tokens):
        if token["pos"] == "数词" and index + 1 < len(tokens):
            next_token = tokens[index + 1]
            if next_token["pos"] == "量词":
                add(next_token["id"], token["id"], "clf")

    # Adverbial modifiers point to the nearest following predicate.
    for index, token in enumerate(tokens):
        if token["pos"] == "副词":
            for look_ahead in range(index + 1, min(index + 5, len(tokens))):
                target = tokens[look_ahead]
                if target["pos"] in {"动词", "形容词"}:
                    add(token["id"], target["id"], "advmod")
                    break

    # Preposition phrases: 用/拿 introduces a tool, 把/将 introduces patient.
    for index, token in enumerate(tokens):
        if token["pos"] != "介词":
            continue
        if token["text"] in PREP_TOOL:
            tool_id = None
            for look_ahead in range(index + 1, min(index + 5, len(tokens))):
                if tokens[look_ahead]["pos"] == "名词":
                    tool_id = tokens[look_ahead]["id"]
                    break
            if tool_id is not None:
                add(token["id"], tool_id, "case")
                verb_id = None
                for look_ahead in range(tool_id + 1, min(tool_id + 7, len(tokens))):
                    if tokens[look_ahead]["pos"] == "动词":
                        verb_id = tokens[look_ahead]["id"]
                        break
                if verb_id is not None:
                    add(tool_id, verb_id, "tool")
        elif token["text"] in PREP_OBJECT:
            object_id = None
            for look_ahead in range(index + 1, min(index + 5, len(tokens))):
                if tokens[look_ahead]["pos"] == "名词":
                    object_id = tokens[look_ahead]["id"]
                    break
            if object_id is not None:
                add(token["id"], object_id, "case")
                verb_id = None
                for look_ahead in range(object_id + 1, min(object_id + 5, len(tokens))):
                    if tokens[look_ahead]["pos"] == "动词":
                        verb_id = tokens[look_ahead]["id"]
                        break
                if verb_id is not None:
                    add(object_id, verb_id, "obj")
        elif token["text"] == "在":
            place_id = None
            for look_ahead in range(index + 1, min(index + 5, len(tokens))):
                if tokens[look_ahead]["pos"] == "名词":
                    place_id = tokens[look_ahead]["id"]
                    break
            if place_id is not None:
                add(token["id"], place_id, "case")
                verb_id = None
                for look_ahead in range(place_id + 1, min(place_id + 6, len(tokens))):
                    if tokens[look_ahead]["pos"] == "动词":
                        verb_id = tokens[look_ahead]["id"]
                        break
                if verb_id is not None:
                    add(place_id, verb_id, "locative")
        elif token["text"] == "直到":
            for look_ahead in range(index + 1, min(index + 5, len(tokens))):
                if tokens[look_ahead]["pos"] in {"动词", "形容词"}:
                    add(token["id"], tokens[look_ahead]["id"], "advmod")
                    break

    # Verb-centered subject/object attachment.
    for verb in [token for token in tokens if token["pos"] == "动词"]:
        verb_index = verb["id"]

        if verb["text"] in DIRECTIONAL_COMPLEMENTS and verb_index > 0:
            previous = tokens[verb_index - 1]
            if previous["pos"] == "动词":
                add(verb["id"], previous["id"], "comp")

        # Find the object noun phrase following this verb.
        region: List[dict] = []
        cursor = verb_index + 1
        while cursor < len(tokens):
            candidate = tokens[cursor]
            if candidate["pos"] == "标点" or candidate["text"] in CONJUNCTIONS:
                break
            if candidate["pos"] == "动词" and candidate["text"] not in DIRECTIONAL_COMPLEMENTS:
                break
            region.append(candidate)
            cursor += 1

        noun_ids = [item["id"] for item in region if item["pos"] == "名词"]
        if noun_ids:
            object_head = noun_ids[-1]
            add(object_head, verb["id"], "obj")
            for noun_id in noun_ids[:-1]:
                add(noun_id, object_head, "mod")
            for item in region:
                if item["pos"] == "形容词" and item["id"] != object_head:
                    add(item["id"], object_head, "mod")
        elif verb["text"] in LIGHT_VERBS_TAKING_VERB_OBJECT:
            for item in region:
                if item["pos"] == "动词":
                    add(item["id"], verb["id"], "obj")
                    break

        # Find an unassigned subject in the current comma/colon clause.
        clause_start = verb_index - 1
        while clause_start >= 0 and tokens[clause_start]["pos"] != "标点":
            clause_start -= 1
        for cursor in range(verb_index - 1, clause_start, -1):
            candidate = tokens[cursor]
            if candidate["pos"] in {"名词", "代词"} and candidate["id"] not in parent:
                add(candidate["id"], verb["id"], "nsubj")
                break

    # Attach remaining predicates as serial/clause coordination.
    for token in tokens:
        if token["id"] == root_id or token["id"] in parent:
            continue
        if token["pos"] in {"动词", "形容词"}:
            previous_predicate = None
            for cursor in range(token["id"] - 1, -1, -1):
                if tokens[cursor]["pos"] in {"动词", "形容词"}:
                    previous_predicate = tokens[cursor]["id"]
                    break
            if previous_predicate is not None:
                add(token["id"], previous_predicate, "conj")
            else:
                add(token["id"], root_id, "clause")

    # Punctuation gets explicit punctuation arcs before the generic fallback.
    terminal_punctuation = {"。", "！", "？", "!", "?"}
    for token in tokens:
        if token["id"] == root_id or token["id"] in parent:
            continue
        if token["pos"] == "标点":
            if token["text"] in terminal_punctuation:
                add(token["id"], root_id, "punct")
            else:
                predicate_id = None
                for cursor in range(token["id"] - 1, -1, -1):
                    if tokens[cursor]["pos"] in {"动词", "形容词"}:
                        predicate_id = tokens[cursor]["id"]
                        break
                if predicate_id is None:
                    for cursor in range(token["id"] - 1, -1, -1):
                        if cursor in parent:
                            predicate_id = cursor
                            break
                add(token["id"], predicate_id if predicate_id is not None else root_id, "punct")

    # Final deterministic fallback for any missed tokens.
    for token in tokens:
        if token["id"] == root_id or token["id"] in parent:
            continue
        head_id: Optional[int] = None
        for cursor in range(token["id"] - 1, -1, -1):
            if cursor in parent:
                head_id = cursor
                break
        add(token["id"], head_id if head_id is not None else root_id, "dep")

    validate_and_repair_tree(tokens, parent, relation, root_id)

    arcs = [
        {
            "dependent": root_id,
            "head": None,
            "relation": "root",
            "relation_zh": relation_name("root"),
        }
    ]
    for dependent in sorted(parent):
        if dependent == root_id:
            continue
        arcs.append(
            {
                "dependent": dependent,
                "head": parent[dependent],
                "relation": relation[dependent],
                "relation_zh": relation_name(relation[dependent]),
            }
        )

    return {
        "sentence_index": sentence["sentence_index"],
        "root_token_id": root_id,
        "tokens": tokens,
        "arcs": arcs,
    }


def validate_and_repair_tree(
    tokens: List[dict],
    parent: Dict[int, Optional[int]],
    relation: Dict[int, str],
    root_id: int,
) -> None:
    ids = {token["id"] for token in tokens}
    for token_id in ids:
        if token_id != root_id and token_id not in parent:
            parent[token_id] = root_id
            relation[token_id] = "dep"
    if parent.get(root_id) is not None:
        parent[root_id] = None
        relation[root_id] = "root"

    for start_id in ids:
        seen = set()
        current = start_id
        while current is not None:
            if current in seen:
                parent[current] = root_id
                relation[current] = "dep"
                break
            seen.add(current)
            current = parent.get(current)


def validate_dependency(analysis: dict) -> List[str]:
    """Return validation errors; empty list means one root and full reachability."""
    tokens = analysis["tokens"]
    ids = {token["id"] for token in tokens}
    errors: List[str] = []
    root_arcs = [arc for arc in analysis["arcs"] if arc["relation"] == "root"]
    if len(root_arcs) != 1:
        errors.append(f"expected exactly one root arc, found {len(root_arcs)}")

    parent: Dict[int, Optional[int]] = {}
    for arc in analysis["arcs"]:
        if arc["relation"] == "root":
            if arc["dependent"] != analysis["root_token_id"] or arc["head"] is not None:
                errors.append("root arc does not match root_token_id")
            parent[arc["dependent"]] = None
        else:
            if arc["dependent"] in parent:
                errors.append(f"token {arc['dependent']} has multiple heads")
            if arc["head"] not in ids:
                errors.append(f"arc {arc['dependent']} -> missing head {arc['head']}")
            parent[arc["dependent"]] = arc["head"]

    root_id = analysis["root_token_id"]
    for token_id in ids:
        if token_id not in parent:
            errors.append(f"token {token_id} has no arc")
            continue
        seen = set()
        current = token_id
        while current is not None:
            if current in seen:
                errors.append(f"dependency cycle at token {current}")
                break
            seen.add(current)
            current = parent.get(current)
        else:
            if parent.get(root_id) is not None:
                errors.append("root has a parent")
    return errors


def build_adjacency(analysis: dict) -> Dict[int, List[dict]]:
    adjacency: Dict[int, List[dict]] = {token["id"]: [] for token in analysis["tokens"]}
    for arc in analysis["arcs"]:
        if arc["relation"] == "root":
            continue
        dependent = arc["dependent"]
        head = arc["head"]
        adjacency[dependent].append(
            {
                "other_token_id": head,
                "relation": arc["relation"],
                "relation_zh": arc["relation_zh"],
                "side": "governor",
            }
        )
        adjacency[head].append(
            {
                "other_token_id": dependent,
                "relation": arc["relation"],
                "relation_zh": arc["relation_zh"],
                "side": "dependent",
            }
        )
    return adjacency
