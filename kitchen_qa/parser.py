"""规则依存句法分析。

为每个词标注支配词位置（head，-1 表示根）与依存关系标签，
并输出疑问焦点到中心谓词的有序依存弧序列。
"""


PREDICATE_POS = {"V", "ADJ"}
PRON_Q_TYPE = {
    "manner": "manner",
    "duration": "timing",
    "time_point": "timing",
    "quantity": "quantity",
}
DEP_BY_QTYPE = {
    "manner": "advmod:manner",
    "timing": "advmod:tmod",
    "quantity": "dep:quant",
}


def _nearest_predicate(tokens, origin):
    """返回与 origin 位置最近的谓词下标，同距时取左侧谓词。"""
    predicates = [
        token["id"] for token in tokens if token["pos"] in PREDICATE_POS
    ]
    if not predicates:
        return None
    return min(predicates, key=lambda idx: (abs(idx - origin), idx > origin))


def _find_a_not_a(tokens):
    """识别“稠不稠/热不热”式状态正反问，返回 (前项, 否定, 后项)。"""
    for idx in range(len(tokens) - 2):
        first, neg, second = tokens[idx], tokens[idx + 1], tokens[idx + 2]
        if (
            first["pos"] == "ADJ"
            and neg["pos"] == "ADV_NEG"
            and second["pos"] == "ADJ"
            and first["form"] == second["form"]
        ):
            return (first["id"], neg["id"], second["id"])
    return None


def parse_dependency(tokens):
    """构建依存树，返回 (head 数组, relation 数组, 中心谓词下标)。"""
    heads = [-1] * len(tokens)
    relations = [""] * len(tokens)
    predicates = [
        token["id"] for token in tokens if token["pos"] in PREDICATE_POS
    ]
    a_not_a = _find_a_not_a(tokens)
    if a_not_a is not None:
        root_idx = a_not_a[0]
    elif predicates:
        root_idx = predicates[0]
    else:
        root_idx = len(tokens) - 1
    heads[root_idx] = -1
    relations[root_idx] = "ROOT"

    qp_tokens = [
        token["id"]
        for token in tokens
        if token["pos"] == "M" and token["category"] == "duration"
    ]
    for token in tokens:
        idx = token["id"]
        if idx == root_idx:
            continue
        pos = token["pos"]
        if a_not_a is not None and idx in a_not_a:
            first, neg, second = a_not_a
            if idx == neg:
                heads[idx], relations[idx] = first, "advmod:neg"
            elif idx == second:
                heads[idx], relations[idx] = first, "conj:a-not-a"
            continue
        if pos == "PRON_Q":
            head = _nearest_predicate(tokens, idx)
            if head is None:
                head = root_idx
            heads[idx] = head
            relations[idx] = DEP_BY_QTYPE[PRON_Q_TYPE[token["category"]]]
        elif pos == "M":
            if idx in qp_tokens:
                head = _nearest_predicate(tokens, idx) or root_idx
                heads[idx], relations[idx] = head, "advmod:tmod"
            else:
                head = _nearest_quantifier_head(tokens, idx, root_idx)
                heads[idx], relations[idx] = head, "clf"
        elif pos == "N_ING":
            head = _nearest_predicate(tokens, idx)
            if head is None:
                head = root_idx
            heads[idx] = head
            if idx < head:
                relations[idx] = "nsubj"
            else:
                relations[idx] = "dobj"
        elif pos == "N_TIME":
            head = _nearest_predicate(tokens, idx) or root_idx
            heads[idx], relations[idx] = head, "nmod:tmod"
        elif pos == "DEM":
            head = _nearest_predicate(tokens, idx) or root_idx
            heads[idx], relations[idx] = head, "nsubj"
        elif pos == "AUX":
            head = _nearest_predicate(tokens, idx) or root_idx
            heads[idx], relations[idx] = head, "aux"
        elif pos == "ADV_NEG":
            head = _nearest_predicate(tokens, idx) or root_idx
            heads[idx], relations[idx] = head, "advmod:neg"
        elif pos == "PART":
            heads[idx], relations[idx] = root_idx, "discourse"
        else:
            head = _nearest_predicate(tokens, idx)
            if head is None or head == idx:
                head = root_idx
            heads[idx], relations[idx] = head, "dep:unk"
    return heads, relations, root_idx


def _nearest_quantifier_head(tokens, measure_idx, root_idx):
    """量词挂到就近疑问代词/数词，其次挂中心谓词。"""
    for token in tokens:
        if token["pos"] == "PRON_Q" and token["category"] == "quantity":
            return token["id"]
    for token in tokens:
        if token["pos"] == "UNK" and token["form"].isdigit():
            return token["id"]
    return root_idx


def build_focus_paths(tokens, heads, relations, root_idx):
    """收集疑问焦点及其到中心谓词的有序依存弧序列。

    状态正反问无疑问代词时，生成 state_focus 伪焦点，
    弧序列从正反问后项回溯到中心谓词。
    """
    paths = []
    for token in tokens:
        if token["pos"] != "PRON_Q":
            continue
        arcs = []
        current = token["id"]
        guard = 0
        while current != root_idx and guard <= len(tokens):
            head = heads[current]
            arcs.append(
                {
                    "from": current,
                    "to": head,
                    "relation": relations[current],
                }
            )
            current = head
            guard += 1
        paths.append(
            {
                "focus_token_id": token["id"],
                "focus_form": token["form"],
                "focus_kind": token["category"],
                "arcs": arcs,
            }
        )
    if not paths:
        conj = next(
            (
                token["id"]
                for token in tokens
                if relations[token["id"]] == "conj:a-not-a"
            ),
            None,
        )
        if conj is not None:
            arcs = []
            current = conj
            guard = 0
            while current != root_idx and guard <= len(tokens):
                head = heads[current]
                arcs.append(
                    {
                        "from": current,
                        "to": head,
                        "relation": relations[current],
                    }
                )
                current = head
                guard += 1
            paths.append(
                {
                    "focus_token_id": -1,
                    "focus_form": "state_focus",
                    "focus_kind": "state_focus",
                    "arcs": arcs,
                }
            )
    return paths
