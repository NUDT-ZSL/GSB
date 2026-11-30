"""Tokenization, normalization, and small text helpers.

The project intentionally avoids third-party NLP packages so that it can run in
an offline Python 3 environment. Chinese text is segmented by a deterministic
longest-match vocabulary, with character bigrams as a fallback for unseen text.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter, defaultdict
from typing import Iterable


CITATION_RE = re.compile(
    r"(?:\[\s*([A-Za-z0-9_.:\-]+(?:\s*[,，、;；|]\s*[A-Za-z0-9_.:\-]+)*)\s*\]"
    r"|【\s*([A-Za-z0-9_.:\-]+(?:\s*[,，、;；|]\s*[A-Za-z0-9_.:\-]+)*)\s*】)"
)

CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]+")
ALNUM_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.\-/%]*")
NUMBER_RE = re.compile(r"\d+(?:\.\d+)?")

STOPWORDS = {
    "的",
    "了",
    "是",
    "在",
    "和",
    "与",
    "及",
    "或",
    "后",
    "中",
    "按",
    "为",
    "从",
    "至",
    "到",
    "就",
    "仍",
    "需",
    "应",
    "由",
    "再",
    "均",
    "都",
    "也",
    "该",
    "每",
    "人",
    "内",
    "并",
    "请",
    "确认",
    "什么",
    "如何",
    "怎么",
    "怎样",
    "是否",
    "关于",
    "以下",
    "进行",
    "以及",
    "一个",
    "哪些",
    "多少",
    "何时",
    "哪里",
    "谁",
    "所有",
    "有关",
    "相关",
    "具体",
    "明确",
    "说明",
    "提供",
    "给出",
    "依据",
    "内容",
    "结论",
    "问题",
    "规定",
    "要求",
    "元",
    "天",
    "日",
    "年",
    "月",
    "个",
    "次",
    "者",
    "其",
    "以",
    "对",
    "将",
    "被",
    "可",
    "能",
    "会",
    "有",
    "无",
    "等",
    "等",
    "最晚",
    "分别",
    "继续",
}

DEFAULT_DOMAIN_TERMS = {
    "差旅报销",
    "出差报销",
    "住宿费",
    "住宿费用",
    "酒店费用",
    "住宿标准",
    "上限",
    "最高限额",
    "最高标准",
    "城市等级",
    "城市分级",
    "一线城市",
    "二线城市",
    "其他城市",
    "每人每晚",
    "标准调整",
    "全国统一",
    "交通补贴",
    "餐饮补贴",
    "市内交通",
    "报销申请",
    "申请",
    "提交",
    "报送",
    "审批",
    "审核批准",
    "部门负责人",
    "财务",
    "复核",
    "付款",
    "材料",
    "发票",
    "行程单",
    "工作日",
    "自然日",
    "流程",
    "步骤",
    "差异",
    "区别",
    "高于",
    "低于",
    "调整",
    "标准",
    "政策",
    "报销",
    "差旅",
    "出差",
    "完成",
    "包含",
    "必须",
    "无需",
    "不需要",
}


def normalize_text(text: str) -> str:
    """Normalize width/case and collapse whitespace without changing meaning."""

    original = str(text or "")
    protected = {
        "，": "\ue100",
        "；": "\ue101",
        "：": "\ue102",
        "？": "\ue103",
        "！": "\ue104",
        "（": "\ue105",
        "）": "\ue106",
        "【": "\ue107",
        "】": "\ue108",
        "、": "\ue109",
    }
    restore = {placeholder: punctuation for punctuation, placeholder in protected.items()}
    for punctuation, placeholder in protected.items():
        original = original.replace(punctuation, placeholder)
    value = unicodedata.normalize("NFKC", original)
    for placeholder, punctuation in restore.items():
        value = value.replace(placeholder, punctuation)
    value = value.replace("\u00a0", " ")
    return re.sub(r"[ \t\r\f\v]+", " ", value).strip()


def compact_text(text: str) -> str:
    """Normalized text with whitespace removed, useful for phrase matching."""

    return re.sub(r"\s+", "", normalize_text(text))


def strip_citations(text: str) -> str:
    return CITATION_RE.sub("", normalize_text(text))


def citation_ids_from_match(match: re.Match) -> list[str]:
    raw = match.group(1) or match.group(2) or ""
    ids = [part.strip() for part in re.split(r"[,，、;；|]", raw) if part.strip()]
    return list(dict.fromkeys(ids))


def split_citation_ids(raw: str) -> list[str]:
    return [part.strip() for part in re.split(r"[,，、;；|]", raw) if part.strip()]


def build_lexicon(
    inverted_index: dict | None,
    fragments: Iterable[dict],
    extra_terms: Iterable[str] | None = None,
) -> tuple[set[str], dict[str, int]]:
    """Collect content terms and pre-compute longest-match lengths."""

    terms: set[str] = set(DEFAULT_DOMAIN_TERMS)
    if inverted_index:
        terms.update(str(term) for term in inverted_index.keys() if str(term).strip())
    for fragment in fragments:
        for keyword in fragment.get("keywords", []) or []:
            if str(keyword).strip():
                terms.add(str(keyword).strip())
        for term in ALNUM_RE.findall(normalize_text(fragment.get("text", ""))):
            if len(term) >= 2 and not NUMBER_RE.fullmatch(term):
                terms.add(term)
    if extra_terms:
        terms.update(str(term).strip() for term in extra_terms if str(term).strip())

    cleaned = {
        term
        for term in terms
        if term
        and term not in STOPWORDS
        and not NUMBER_RE.fullmatch(term)
        and len(term) >= 2
    }
    by_length: dict[str, int] = {}
    for term in cleaned:
        by_length[term] = len(term)
    return cleaned, by_length


def _segment_cjk(sequence: str, lexicon: set[str]) -> list[str]:
    tokens: list[str] = []
    index = 0
    while index < len(sequence):
        best = ""
        max_length = min(12, len(sequence) - index)
        for size in range(max_length, 1, -1):
            candidate = sequence[index : index + size]
            if candidate in lexicon:
                best = candidate
                break
        if best:
            tokens.append(best)
            index += len(best)
            continue

        start = index
        index += 1
        while index < len(sequence):
            found = False
            for size in range(min(12, len(sequence) - index), 1, -1):
                if sequence[index : index + size] in lexicon:
                    found = True
                    break
            if found:
                break
            index += 1

        unknown = sequence[start:index]
        if len(unknown) == 1:
            if unknown not in STOPWORDS:
                tokens.append(unknown)
        else:
            for offset in range(len(unknown) - 1):
                bigram = unknown[offset : offset + 2]
                if (
                    bigram not in STOPWORDS
                    and not any(char in STOPWORDS for char in bigram)
                ):
                    tokens.append(bigram)
    return tokens


def tokenize(text: str, lexicon: set[str] | None = None) -> list[str]:
    """Return deterministic content tokens from Chinese and alphanumeric text."""

    if lexicon is None:
        lexicon = set(DEFAULT_DOMAIN_TERMS)
    value = strip_citations(text)
    tokens: list[str] = []
    cursor = 0
    matcher = re.compile(f"{CJK_RE.pattern}|{ALNUM_RE.pattern}")
    for match in matcher.finditer(value):
        if match.start() > cursor:
            cursor = match.start()
        piece = match.group(0)
        if CJK_RE.fullmatch(piece):
            tokens.extend(_segment_cjk(piece, lexicon))
        else:
            if not NUMBER_RE.fullmatch(piece) and piece.lower() not in STOPWORDS:
                tokens.append(piece.lower())
        cursor = match.end()
    return tokens


def term_counts(text: str, lexicon: set[str]) -> Counter:
    return Counter(tokenize(text, lexicon))


def content_terms(text: str, lexicon: set[str]) -> set[str]:
    return set(tokenize(text, lexicon))


class TermStatistics:
    """Inverse document frequency over fragment paragraphs."""

    def __init__(self, token_lists: Iterable[list[str]]) -> None:
        self.document_count = 0
        self.document_frequency: Counter = Counter()
        for tokens in token_lists:
            self.document_count += 1
            self.document_frequency.update(set(tokens))
        self._idf: dict[str, float] = {}

    def idf(self, term: str) -> float:
        if term not in self._idf:
            df = self.document_frequency.get(term, 0)
            self._idf[term] = 1.0 + math.log(
                (self.document_count + 1.0) / (df + 1.0)
            )
        return self._idf[term]

    def weighted_overlap(
        self, statement_terms: Iterable[str], evidence_terms: Iterable[str]
    ) -> tuple[float, list[str], list[str]]:
        statement = set(statement_terms)
        evidence = set(evidence_terms)
        if not statement:
            return 0.0, [], []
        matched = sorted(statement & evidence)
        missing = sorted(statement - evidence)
        total_weight = sum(self.idf(term) for term in statement)
        matched_weight = sum(self.idf(term) for term in matched)
        return (
            matched_weight / total_weight if total_weight else 0.0,
            matched,
            missing,
        )


def jaccard(left: Iterable[str], right: Iterable[str]) -> float:
    left_set = set(left)
    right_set = set(right)
    if not left_set or not right_set:
        return 0.0
    return len(left_set & right_set) / len(left_set | right_set)


def clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def split_sentences_for_phrase(text: str) -> list[str]:
    value = compact_text(strip_citations(text))
    return [part for part in re.split(r"[。；;！？!?\.]+", value) if part]


def phrase_ngrams(text: str, size: int = 4, limit_per_clause: int = 18) -> list[str]:
    """Generate bounded character n-grams used as phrase probes."""

    grams: list[str] = []
    for clause in split_sentences_for_phrase(text):
        if len(clause) < 2:
            continue
        effective_size = min(size, len(clause))
        generated = {
            clause[index : index + effective_size]
            for index in range(0, len(clause) - effective_size + 1)
        }
        generated = {
            gram
            for gram in generated
            if not any(stopword in gram for stopword in ("是否", "如何", "什么", "请"))
            and all(
                char not in "，,。；;：:！？!?、（）()【】[] \t"
                for char in gram
            )
        }
        grams.extend(sorted(generated)[:limit_per_clause])
    return list(dict.fromkeys(grams))


def stable_hash(value: str) -> int:
    """Stable across interpreter runs, unlike Python's salted hash()."""

    result = 2166136261
    for char in value:
        result ^= ord(char)
        result = (result * 16777619) & 0xFFFFFFFF
    return result


def vectorize_hashed(tokens: Iterable[str], dimensions: int) -> list[float]:
    vector = [0.0] * dimensions
    counts = Counter(tokens)
    for term, count in sorted(counts.items()):
        index = stable_hash(term) % dimensions
        vector[index] += 1.0 + math.log(count)
    norm = math.sqrt(sum(value * value for value in vector))
    if norm:
        vector = [value / norm for value in vector]
    return vector


def cosine_dense(left: list[float], right: list[float]) -> float:
    if not left or not right or len(left) != len(right):
        return 0.0
    numerator = sum(a * b for a, b in zip(left, right))
    left_norm = math.sqrt(sum(a * a for a in left))
    right_norm = math.sqrt(sum(b * b for b in right))
    if left_norm == 0.0 or right_norm == 0.0:
        return 0.0
    return clamp(numerator / (left_norm * right_norm))


def cosine_sparse(left: dict[str, float], right: dict[str, float]) -> float:
    if not left or not right:
        return 0.0
    numerator = sum(left[key] * right[key] for key in left.keys() & right.keys())
    left_norm = math.sqrt(sum(value * value for value in left.values()))
    right_norm = math.sqrt(sum(value * value for value in right.values()))
    if left_norm == 0.0 or right_norm == 0.0:
        return 0.0
    return clamp(numerator / (left_norm * right_norm))


def group_by(items: Iterable[dict], key: str) -> dict[str, list[dict]]:
    grouped: dict[str, list[dict]] = defaultdict(list)
    for item in items:
        grouped[str(item.get(key, ""))].append(item)
    return dict(grouped)

