from __future__ import annotations

import re
from typing import Any, Iterable

import jieba
import jieba.posseg as posseg


PUNCTUATION = set("，,。．.!！?？；;：:、（）()【】[]《》〈〉“”‘’\"'—…·")
CLAUSE_PUNCTUATION = set("，,；;：:")
STOPWORDS = {
    "的",
    "了",
    "和",
    "与",
    "及",
    "或",
    "并",
    "而",
    "其",
    "该",
    "此",
    "在",
    "对",
    "将",
    "把",
    "被",
    "为",
    "是",
    "有",
    "由",
    "按照",
    "根据",
    "关于",
    "通过",
    "进行",
    "予以",
    "给予",
    "这",
    "那",
    "其中",
    "同时",
    "同年",
    "此外",
    "另",
}

NEGATION_WORDS = {
    "不",
    "未",
    "没有",
    "无",
    "并未",
    "尚未",
    "未能",
    "不予",
    "不得",
    "不存在",
    "不构成",
    "未曾",
    "绝非",
    "非",
}

PASSIVE_WORDS = {"被", "受到", "遭", "遭到", "遭受", "获", "获致", "予以", "给予"}
REASON_PREPOSITIONS = {"因", "因为", "由于", "鉴于", "缘于"}
OBJECT_PREPOSITIONS = {"对", "对于", "向", "给", "将", "把"}
CROSS_DOCUMENT_REFS = {
    "该决定",
    "该办法",
    "该规定",
    "该通知",
    "该方案",
    "上述办法",
    "上述决定",
    "上述规定",
    "上述通知",
    "上述方案",
    "前项规定",
    "前述办法",
    "此项决定",
    "该项决定",
}
GENERIC_REFS = {
    "该",
    "其",
    "此",
    "这",
    "该同志",
    "该馆",
    "该机构",
    "该单位",
    "该部门",
    "该组织",
    "该公司",
    "该中心",
    "该委员会",
    "上述事项",
    "上述工作",
    "该事项",
    "该工作",
    "该行为",
    "该过程",
    "该项工作",
    "此项工作",
    "它",
    "他",
    "她",
    "他们",
    "她们",
}
PRONOUN_WORDS = GENERIC_REFS | CROSS_DOCUMENT_REFS | {"本人", "前者", "后者", "该文件", "该目录"}

PERSON_SUFFIXES = (
    "同志",
    "人员",
    "干部",
    "职工",
    "馆长",
    "主任",
    "科长",
    "处长",
    "局长",
    "组长",
    "委员",
    "书记",
    "当事人",
    "责任人",
    "负责人",
    "审核员",
    "复核人",
)
ORG_SUFFIXES = (
    "档案馆",
    "档案局",
    "委员会",
    "办公室",
    "政府",
    "部门",
    "单位",
    "公司",
    "中心",
    "馆",
    "局",
    "处",
    "科",
    "委",
    "办",
    "组",
    "学院",
    "学校",
    "医院",
    "银行",
)
DOCUMENT_SUFFIXES = (
    "办法",
    "决定",
    "规定",
    "通知",
    "方案",
    "目录",
    "材料",
    "清单",
    "报告",
    "意见",
    "规则",
    "制度",
    "细则",
    "计划",
)
EVENT_SUFFIXES = ("失误", "违规", "违纪", "事故", "差错", "问题", "情形", "行为")

VERB_HINTS = {
    "受到",
    "遭到",
    "获得",
    "发现",
    "认为",
    "构成",
    "属于",
    "存在",
    "开展",
    "进行",
    "编制",
    "组织",
    "要求",
    "明确",
    "规定",
    "决定",
    "调整",
    "撤并",
    "划归",
    "启动",
    "建立",
    "归入",
    "完成",
    "处置",
    "发出",
    "误用",
    "误写",
    "转引",
    "复核",
    "承认",
    "说明",
    "涉及",
    "提供",
    "处理",
    "审查",
    "归档",
    "选任",
    "任免",
    "通报",
    "处分",
    "竣工",
    "实施",
    "须经",
    "须",
    "研究",
    "开放",
    "审核",
    "鉴定",
    "划控",
    "脱敏",
    "利用",
    "公布",
    "印发",
    "沿用",
}
MODAL_WORDS = {"可", "可以", "应", "应当", "须", "须经", "能够", "拟", "拟将", "予以", "给予"}
CLAUSE_CONJUNCTIONS = {"但", "但是", "然而", "同时", "此外", "另", "另外", "而", "并", "且", "其中"}

TAG_TO_POS = {
    "n": "noun",
    "nr": "person",
    "ns": "place",
    "nt": "organization",
    "nz": "proper_noun",
    "vn": "verb",
    "v": "verb",
    "va": "verb",
    "a": "adjective",
    "an": "adjective",
    "r": "pronoun",
    "p": "preposition",
    "c": "conjunction",
    "d": "adverb",
    "m": "number",
    "q": "quantifier",
    "u": "particle",
    "w": "punctuation",
    "x": "other",
    "eng": "foreign",
    "j": "abbreviation",
    "l": "idiom",
    "i": "idiom",
    "f": "direction",
    "t": "time",
}

SENTENCE_RE = re.compile(r"[^。！？!?；;\n]+(?:[。！？!?；;]|$)")


def split_sentences(text: str) -> list[dict[str, Any]]:
    """Split Chinese prose and retain exact character offsets."""
    result: list[dict[str, Any]] = []
    for match in SENTENCE_RE.finditer(text):
        value = match.group(0)
        start = match.start()
        # Trim only leading whitespace while keeping offsets stable.
        stripped = value.lstrip()
        start += len(value) - len(stripped)
        value = stripped.rstrip()
        if not value:
            continue
        result.append({"text": value, "start": start, "end": start + len(value)})
    if not result and text.strip():
        start = text.find(text.strip())
        value = text.strip()
        result.append({"text": value, "start": start, "end": start + len(value)})
    return result


def _semantic_class(word: str, tag: str) -> str:
    if word in PRONOUN_WORDS or tag == "r":
        if any(word.endswith(suffix) for suffix in PERSON_SUFFIXES):
            return "person_ref"
        if any(word.endswith(suffix) for suffix in ORG_SUFFIXES):
            return "organization_ref"
        if any(word.endswith(suffix) for suffix in DOCUMENT_SUFFIXES) or "上述" in word:
            return "document_ref"
        return "pronoun"
    if tag == "nr" or any(word.endswith(suffix) for suffix in PERSON_SUFFIXES):
        return "person"
    if tag == "nt" or any(word.endswith(suffix) for suffix in ORG_SUFFIXES):
        return "organization"
    if any(word.endswith(suffix) for suffix in DOCUMENT_SUFFIXES):
        return "document"
    if any(word.endswith(suffix) for suffix in EVENT_SUFFIXES):
        return "event"
    if word in {"相关", "有关", "上述", "原", "该", "集中", "个别", "部分", "全馆"}:
        return "adjective"
    if re.fullmatch(r"[〇零一二三四五六七八九十百千万两0-9]+年?", word):
        return "time"
    if tag == "ns":
        return "place"
    if tag in {"v", "vn", "va"}:
        return "verb"
    if tag in {"a", "an"}:
        return "adjective"
    if tag in {"n", "nz"}:
        return "noun"
    if tag == "m":
        return "number"
    if tag == "q":
        return "quantifier"
    if tag == "p":
        return "preposition"
    if tag == "c":
        return "conjunction"
    if tag == "d":
        return "adverb"
    if tag == "u":
        return "particle"
    if word in PUNCTUATION:
        return "punctuation"
    return "other"


def _preferred_tag(term: str) -> str:
    if any(term.endswith(suffix) for suffix in PERSON_SUFFIXES):
        return "nr"
    if any(term.endswith(suffix) for suffix in ORG_SUFFIXES):
        return "nt"
    if term in VERB_HINTS:
        return "v"
    if any(term.endswith(suffix) for suffix in DOCUMENT_SUFFIXES):
        return "n"
    return "nz"


def _clause_ranges(tokens: list[dict[str, Any]]) -> list[tuple[int, int]]:
    ranges: list[tuple[int, int]] = []
    start = 0
    for index, token in enumerate(tokens):
        word = token["word"]
        should_split = False
        if token["pos"] == "punctuation" and word in CLAUSE_PUNCTUATION:
            should_split = True
        elif word in CLAUSE_CONJUNCTIONS and index > start:
            should_split = True
        if should_split and index >= start:
            if index > start:
                ranges.append((start, index))
            start = index + (1 if token["pos"] == "punctuation" else 0)
    if start < len(tokens):
        ranges.append((start, len(tokens)))
    # A conjunction may begin a new clause; merge a punctuation-only tail.
    merged: list[tuple[int, int]] = []
    for begin, end in ranges:
        if begin >= end:
            continue
        if merged and all(tokens[i]["pos"] == "punctuation" for i in range(begin, end)):
            merged[-1] = (merged[-1][0], end)
        else:
            merged.append((begin, end))
    return merged or [(0, len(tokens))]


def _predicate_score(tokens: list[dict[str, Any]], index: int, begin: int, end: int) -> float:
    token = tokens[index]
    score = 0.0
    if token["pos"] == "verb":
        score += 4.0
    if token["word"] in VERB_HINTS:
        score += 1.5
    if token["word"] in MODAL_WORDS:
        score -= 2.0
    next_token = tokens[index + 1] if index + 1 < end else None
    previous_token = tokens[index - 1] if index - 1 >= begin else None
    if token["word"] in {"进行", "开展", "实施", "作出", "予以", "给予", "组织"}:
        if next_token is not None and next_token["semantic"] == "verb":
            score += 4.0
    if (
        next_token is not None
        and previous_token is not None
        and next_token["semantic"] in {"noun", "document", "event"}
        and previous_token["semantic"] in {"noun", "person", "organization", "proper_noun"}
        and token["word"] not in {"进行", "开展", "实施", "作出", "予以", "给予"}
    ):
        score -= 2.5
    before = [pos for pos in range(begin, index) if tokens[pos]["semantic"] in
              {"person", "organization", "person_ref", "organization_ref", "pronoun", "noun"}]
    after = [pos for pos in range(index + 1, end) if tokens[pos]["semantic"] not in
             {"punctuation", "particle", "conjunction"}]
    if before:
        score += 1.0
    if after:
        score += 1.0
    if any(tokens[pos]["word"] in NEGATION_WORDS or tokens[pos]["pos"] == "adverb"
           for pos in range(max(begin, index - 2), index)):
        score += 0.5
    if token["word"] in REASON_PREPOSITIONS:
        score -= 3.0
    return score


def _nearest_predicate(
    tokens: list[dict[str, Any]], index: int, predicates: Iterable[int], prefer_after: bool = False
) -> int | None:
    candidates = list(predicates)
    if not candidates:
        return None
    if prefer_after:
        after = [candidate for candidate in candidates if candidate > index]
        if after:
            return min(after, key=lambda value: value - index)
    return min(candidates, key=lambda value: abs(value - index))


def analyze_dependencies(tokens: list[dict[str, Any]]) -> None:
    """Attach deterministic rule-based heads and Universal-Dependency-like labels.

    This is deliberately a local, dependency-inspired parser rather than a statistical
    model: it runs offline and produces the same evidence for the same sentence.
    """
    for token in tokens:
        token["head_position"] = -1
        token["relation"] = "dep"

    if not tokens:
        return

    ranges = _clause_ranges(tokens)
    clause_roots: list[int] = []
    clauses: list[dict[str, Any]] = []
    global_root: int | None = None
    root_scores: dict[int, float] = {}

    for clause_number, (begin, end) in enumerate(ranges):
        content_indices = [
            index
            for index in range(begin, end)
            if tokens[index]["semantic"] not in {"punctuation"} and tokens[index]["word"] not in PUNCTUATION
        ]
        predicates = [
            index
            for index in content_indices
            if tokens[index]["pos"] == "verb"
            or tokens[index]["word"] in VERB_HINTS
            and tokens[index]["pos"] not in {"n", "nr", "nt"}
        ]
        if not predicates:
            predicates = [
                index
                for index in content_indices
                if tokens[index]["semantic"] in {"noun", "document", "event", "proper_noun"}
            ]
        if predicates:
            root = max(
                predicates,
                key=lambda index: (_predicate_score(tokens, index, begin, end), -index),
            )
        else:
            root = content_indices[0] if content_indices else begin

        tokens[root]["head_position"] = -1
        tokens[root]["relation"] = "root"
        root_scores[root] = _predicate_score(tokens, root, begin, end)
        clause_roots.append(root)
        has_real_predicate = bool(
            [
                index
                for index in content_indices
                if tokens[index]["pos"] == "verb"
                or tokens[index]["word"] in VERB_HINTS
            ]
        )

        # Predicates other than the clause root are complements of the local root.
        for predicate in predicates:
            if predicate == root:
                continue
            tokens[predicate]["head_position"] = root
            tokens[predicate]["relation"] = (
                "xcomp" if predicate > root else "advcl"
            )

        # Prepositional phrases: the noun depends on a local predicate and the
        # preposition is marked as a case marker of that noun.
        for index in range(begin, end):
            if tokens[index]["word"] not in {"因", "因为", "由于", "鉴于", "缘于", "对", "对于",
                                              "按照", "根据", "通过", "在", "向", "给", "由", "经",
                                              "关于", "将", "把"}:
                continue
            noun = next(
                (
                    pos
                    for pos in range(index + 1, end)
                    if tokens[pos]["semantic"]
                    in {"noun", "organization", "person", "document", "event", "proper_noun"}
                ),
                None,
            )
            if noun is None:
                tokens[index]["head_position"] = root
                tokens[index]["relation"] = "case"
                continue
            target = _nearest_predicate(tokens, noun, predicates, prefer_after=True) or root
            relation = "obl"
            if tokens[index]["word"] in REASON_PREPOSITIONS:
                relation = "obl:reason"
            elif tokens[index]["word"] in OBJECT_PREPOSITIONS:
                relation = "obl:patient"
            tokens[noun]["head_position"] = target
            tokens[noun]["relation"] = relation
            tokens[index]["head_position"] = noun
            tokens[index]["relation"] = "case"

        for index in range(begin, end):
            token = tokens[index]
            word = token["word"]
            if index == root:
                continue
            if token["semantic"] == "punctuation" or word in PUNCTUATION:
                token["head_position"] = root
                token["relation"] = "punct"
            elif word in NEGATION_WORDS:
                target = _nearest_predicate(tokens, index, predicates, prefer_after=True) or root
                token["head_position"] = target
                token["relation"] = "neg"
            elif word in CLAUSE_CONJUNCTIONS or token["pos"] == "conjunction":
                target = _nearest_predicate(tokens, index, predicates, prefer_after=True) or root
                token["head_position"] = target
                token["relation"] = "cc"
            elif token["pos"] == "adverb":
                target = _nearest_predicate(tokens, index, predicates, prefer_after=True) or root
                token["head_position"] = target
                token["relation"] = "advmod"

        # Assign unattached content words to the closest predicate, using Chinese
        # pre-verbal subject and post-verbal object heuristics.
        for index in range(begin, end):
            token = tokens[index]
            if token["head_position"] != -1 or index == root:
                continue
            if token["semantic"] not in {
                "noun",
                "organization",
                "person",
                "person_ref",
                "organization_ref",
                "document",
                "document_ref",
                "event",
                "proper_noun",
                "pronoun",
                "place",
                "number",
                "quantifier",
                "adjective",
                "foreign",
                "abbreviation",
                "idiom",
                "other",
            }:
                token["head_position"] = root
                token["relation"] = "dep"
                continue

            following = [pos for pos in predicates if pos > index]
            preceding = [pos for pos in predicates if pos <= index]
            if following and (not preceding or min(following) - index <= index - max(preceding)):
                target = min(following)
                if token["semantic"] in {
                    "person",
                    "organization",
                    "person_ref",
                    "organization_ref",
                    "pronoun",
                }:
                    relation = "nsubj"
                elif token["semantic"] in {"adjective", "number", "quantifier"}:
                    relation = "amod"
                else:
                    relation = "nsubj" if tokens[target]["head_position"] == global_root else "nsubj"
            elif preceding:
                target = max(preceding)
                if token["semantic"] in {"adjective", "number", "quantifier"}:
                    relation = "amod"
                elif token["semantic"] in {"document", "document_ref"}:
                    relation = "obj"
                else:
                    relation = "obj"
            else:
                target = root
                relation = "dep"
            token["head_position"] = target
            token["relation"] = relation

        # A clause without an explicit subject inherits the previous clause's
        # subject referent. Record that evidence for chain-continuity scoring.
        subject_exists = any(
            tokens[pos]["relation"] == "nsubj" for pos in range(begin, end)
        )
        clauses.append(
            {
                "clause_index": clause_number,
                "start_position": begin,
                "end_position": end,
                "root_position": root,
                "has_subject": subject_exists,
                "ellipsis_subject": not subject_exists
                and clause_number > 0
                and tokens[root]["pos"] == "verb",
                "has_real_predicate": has_real_predicate,
            }
        )

    # Choose the main predicate after seeing the whole sentence. Introductory
    # date/nominal clauses must not become the sentence root.
    real_roots = [
        root
        for root in clause_roots
        if tokens[root]["pos"] == "verb" or tokens[root]["word"] in VERB_HINTS
    ]
    if real_roots:
        subject_roots = [
            clause["root_position"]
            for clause in clauses
            if clause["has_real_predicate"] and clause["has_subject"]
        ]
        if subject_roots:
            # In Chinese, the first comma-delimited clause with an explicit
            # subject is normally the matrix clause; later clauses complement it.
            global_root = min(subject_roots)
        else:
            global_root = max(real_roots, key=lambda root: (root_scores.get(root, 0), -root))
    elif clause_roots:
        global_root = clause_roots[0]

    if global_root is not None:
        for index, token in enumerate(tokens):
            if token["head_position"] == -1 and index != global_root:
                token["head_position"] = global_root
                token["relation"] = "parataxis"
        tokens[global_root]["head_position"] = -1
        tokens[global_root]["relation"] = "root"
        for clause in clauses:
            root = clause["root_position"]
            if root == global_root:
                continue
            if tokens[root]["head_position"] == -1:
                tokens[root]["head_position"] = global_root
                tokens[root]["relation"] = (
                    "parataxis" if root > global_root else "advcl"
                )

    for clause in clauses:
        for index in range(clause["start_position"], clause["end_position"]):
            tokens[index]["clause_index"] = clause["clause_index"]


class ChineseNlp:
    def __init__(self, lexicon_terms: Iterable[str] = ()) -> None:
        self.tokenizer = jieba.Tokenizer()
        for term in sorted({term for term in lexicon_terms if term}):
            if len(term) <= 1 or term in STOPWORDS:
                continue
            try:
                self.tokenizer.add_word(term, freq=200000, tag=_preferred_tag(term))
            except Exception:
                continue
        self.pos_tokenizer = posseg.POSTokenizer(self.tokenizer)

    def tokenize(
        self,
        sentence: str,
        topic_lexicon: dict[str, set[str]] | None = None,
        sensitive_lexicon: dict[str, set[str]] | None = None,
    ) -> list[dict[str, Any]]:
        tokens: list[dict[str, Any]] = []
        cursor = 0
        for pair in self.pos_tokenizer.cut(sentence):
            word = pair.word
            if not word or word.isspace():
                continue
            start = sentence.find(word, cursor)
            if start < 0:
                start = cursor
            end = start + len(word)
            cursor = end
            tag = pair.flag or "x"
            pos = "punctuation" if word in PUNCTUATION else TAG_TO_POS.get(tag, "other")
            semantic = _semantic_class(word, tag)
            if word in NEGATION_WORDS:
                semantic = "negation"
            if word in REASON_PREPOSITIONS:
                semantic = "preposition"
            if word in OBJECT_PREPOSITIONS or word in {
                "按照",
                "根据",
                "通过",
                "在",
                "由",
                "经",
                "关于",
            }:
                semantic = "preposition"
            topic_labels = sorted(
                label
                for label, terms in (topic_lexicon or {}).items()
                if word in terms
            )
            sensitive_categories = sorted(
                category
                for category, terms in (sensitive_lexicon or {}).items()
                if word in terms
            )
            tokens.append(
                {
                    "position": len(tokens),
                    "word": word,
                    "original_form": word,
                    "pos": pos,
                    "jieba_tag": tag,
                    "semantic": semantic,
                    "start_char": start,
                    "end_char": end,
                    "topic_labels": topic_labels,
                    "sensitive_categories": sensitive_categories,
                    "is_oov": False,
                    "oov_marker": None,
                    "head_position": -1,
                    "relation": "dep",
                }
            )
        analyze_dependencies(tokens)
        return tokens


def dependency_edges(tokens: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "token_position": token["position"],
            "word": token["word"],
            "head_position": token["head_position"],
            "head_word": (
                tokens[token["head_position"]]["word"]
                if 0 <= token["head_position"] < len(tokens)
                else None
            ),
            "relation": token["relation"],
        }
        for token in tokens
        if token["semantic"] != "punctuation"
    ]


def token_spans(text: str, tokens: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "char_start": tokens[0]["start_char"] if tokens else 0,
        "char_end": tokens[-1]["end_char"] if tokens else 0,
        "text_length": len(text),
    }
