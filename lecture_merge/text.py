"""Deterministic, dependency-free Chinese/ASCII tokenization and comparison."""

from __future__ import annotations

from difflib import SequenceMatcher
from fractions import Fraction
import math
import re
import unicodedata
from typing import Iterable


# Common teaching-handout words. Unknown CJK text falls back to single
# characters, which keeps token sequences deterministic without a package.
_LEXICON = {
    "一元二次方程", "二次方程", "三角函数", "分式方程", "定义域", "值域",
    "因式分解", "配方", "移项", "开方", "约分", "通分", "代入", "检验",
    "判别式", "公因式", "根式", "分母", "分子", "方程", "函数", "表达式",
    "不等式", "等价", "化简", "求得", "解得", "得到", "可知", "因此",
    "所以", "因为", "由于", "根据", "原式", "结论", "答案", "步骤",
    "首先", "然后", "接着", "最后", "先", "再", "并", "且", "或者",
    "分类讨论", "两边", "平方", "负数", "正数", "实数", "整数", "根",
    "解集", "无解", "唯一", "公共", "同一", "原方程", "定义", "有意义",
    "无意义", "非负", "不为零", "非零", "代入检验", "检验通过",
    "舍去", "增根", "成立", "条件", "依据", "方法", "结果", "数值",
}

_PHRASE_ALIASES = {
    "因为": "因", "由于": "因", "所以": "故", "因此": "故", "于是": "故",
    "求得": "得", "解得": "得", "得到": "得", "可知": "知",
    "可以": "可", "必须": "需", "应该": "应", "根据": "由",
    "按照": "由", "原式": "式", "原方程": "方程", "代入检验": "检验",
    "不为零": "非零",
}

_STOPWORDS = {
    "的", "了", "和", "与", "及", "或", "且", "中", "为", "是", "有",
    "在", "对", "将", "把", "则", "即", "故", "得", "由", "可", "需",
    "应", "这", "那", "其", "也", "都", "而", "并", "如", "若", "时",
    "知", "先", "再", "然后", "接着", "最后", "首先", "因此", "所以",
    "因为", "由于", "根据", "根据题意",
}

_ORDER_WORDS = {"先", "再", "然后", "接着", "最后", "首先"}
_METHOD_WORDS = {
    "因式分解", "配方", "移项", "开方", "约分", "通分", "判别式",
    "代入", "检验", "分类讨论",
}
_CONCLUSION_WORDS = {"结论", "答案", "故", "解集", "解得", "求得"}

_TEXT_TOKEN_RE = re.compile(
    r"(?:\[F\d+\])|[A-Za-z][A-Za-z0-9_]*|\d+(?:\.\d+)?|[\u4e00-\u9fff]+|"
    r"[+\-*/^=<>≤≥≠±∞]"
)


def normalize_text(text: str) -> str:
    text = unicodedata.normalize("NFKC", str(text or ""))
    replacements = {
        "（": "(", "）": ")", "，": ",", "；": ";", "：": ":",
        "．": ".", "－": "-", "＋": "+", "×": "*", "÷": "/",
        "＝": "=", "≠": "≠", "≤": "≤", "≥": "≥",
    }
    for source, target in replacements.items():
        text = text.replace(source, target)
    return re.sub(r"[ \t\r\f\v]+", " ", text).strip()


def _normalize_number(value: str) -> str:
    try:
        fraction = Fraction(value)
    except (ValueError, ZeroDivisionError):
        return value
    if fraction.denominator == 1:
        return str(fraction.numerator)
    return f"{fraction.numerator}/{fraction.denominator}"


def _tokenize_cjk(run: str) -> list[str]:
    words: list[str] = []
    index = 0
    max_len = max(len(word) for word in _LEXICON)
    while index < len(run):
        match = None
        for size in range(min(max_len, len(run) - index), 0, -1):
            candidate = run[index:index + size]
            if candidate in _LEXICON:
                match = candidate
                break
        if match is None:
            words.append(run[index])
            index += 1
        else:
            words.append(match)
            index += len(match)
    return words


def tokenize_text(text: str) -> tuple[list[str], list[dict[str, str]]]:
    normalized = normalize_text(text)
    anomalies: list[dict[str, str]] = []
    if not normalized:
        anomalies.append({"type": "empty_paragraph", "value": ""})
        return [], anomalies
    sequence: list[str] = []
    for match in _TEXT_TOKEN_RE.finditer(normalized):
        raw = match.group(0)
        if raw.startswith("[F") and raw.endswith("]"):
            sequence.append(raw[1:-1])
        elif raw[0].isascii() and (raw[0].isalpha() or raw[0].isdigit()):
            lowered = raw.lower()
            if lowered.isdigit() or re.fullmatch(r"\d+(?:\.\d+)?", lowered):
                sequence.append(_normalize_number(lowered))
            else:
                sequence.append(_PHRASE_ALIASES.get(lowered, lowered))
        elif re.fullmatch(r"[\u4e00-\u9fff]+", raw):
            for word in _tokenize_cjk(raw):
                sequence.append(_PHRASE_ALIASES.get(word, word))
        elif raw in "+-*/^=<>≤≥≠±∞":
            sequence.append(raw)
        else:
            sequence.append(raw)
    return sequence, anomalies


def meaningful_tokens(tokens: Iterable[str]) -> list[str]:
    return [token for token in tokens if token not in _STOPWORDS]


def token_set(tokens: Iterable[str]) -> set[str]:
    return set(meaningful_tokens(tokens))


def jaccard(left: Iterable[str], right: Iterable[str]) -> float:
    left_set = set(left)
    right_set = set(right)
    if not left_set and not right_set:
        return 1.0
    if not left_set or not right_set:
        return 0.0
    return len(left_set & right_set) / len(left_set | right_set)


def token_sequence_ratio(left: Iterable[str], right: Iterable[str]) -> float:
    return SequenceMatcher(a=list(left), b=list(right), autojunk=False).ratio()


def lexical_similarity(left: list[str], right: list[str]) -> tuple[float, dict[str, float]]:
    left_meaningful = meaningful_tokens(left)
    right_meaningful = meaningful_tokens(right)
    set_score = jaccard(left_meaningful, right_meaningful)
    seq_score = token_sequence_ratio(left_meaningful, right_meaningful)
    score = 0.65 * set_score + 0.35 * seq_score
    return score, {"token_jaccard": round(set_score, 6),
                   "sequence_ratio": round(seq_score, 6)}


def split_steps(text: str) -> list[str]:
    normalized = normalize_text(text)
    if not normalized:
        return []
    rough = [part.strip() for part in re.split(r"[。；;\n]+", normalized) if part.strip()]
    steps: list[str] = []
    cue_re = re.compile(r"(?=[,](?:先|再|然后|接着|最后|首先|由|得|故|解得|代入|检验))")
    for part in rough:
        pieces = [piece.strip() for piece in cue_re.split(part) if piece.strip()]
        steps.extend(pieces or [part])
    return steps


def extract_numbers(text: str) -> list[str]:
    normalized = normalize_text(text)
    values = re.findall(r"(?<![\w.])-?\d+(?:\.\d+)?", normalized)
    return [_normalize_number(value) for value in values]


def has_conclusion_cue(tokens: Iterable[str]) -> bool:
    return bool(set(tokens) & _CONCLUSION_WORDS) or bool(
        re.search(r"(所以|因此|故|综上|答案|结论|解得|求得)", normalize_text(" ".join(tokens)))
    )


def method_tokens(tokens: Iterable[str]) -> set[str]:
    return set(tokens) & _METHOD_WORDS


def order_tokens(tokens: Iterable[str]) -> set[str]:
    return set(tokens) & _ORDER_WORDS


def longest_increasing_ratio(left_positions: list[int], right_positions: list[int]) -> float:
    """Fraction of aligned pairs that keep their relative occurrence order."""
    n = len(left_positions)
    if n <= 1:
        return 1.0
    tails: list[int] = []
    for position in right_positions:
        lo, hi = 0, len(tails)
        while lo < hi:
            mid = (lo + hi) // 2
            if tails[mid] <= position:
                lo = mid + 1
            else:
                hi = mid
        if lo == len(tails):
            tails.append(position)
        else:
            tails[lo] = position
    return len(tails) / n


def cosine_from_counts(left: Iterable[str], right: Iterable[str]) -> float:
    left_list = list(left)
    right_list = list(right)
    if not left_list or not right_list:
        return 0.0
    left_counts: dict[str, int] = {}
    right_counts: dict[str, int] = {}
    for value in left_list:
        left_counts[value] = left_counts.get(value, 0) + 1
    for value in right_list:
        right_counts[value] = right_counts.get(value, 0) + 1
    numerator = sum(
        left_counts[key] * right_counts.get(key, 0)
        for key in left_counts
    )
    left_norm = math.sqrt(sum(value * value for value in left_counts.values()))
    right_norm = math.sqrt(sum(value * value for value in right_counts.values()))
    if not left_norm or not right_norm:
        return 0.0
    return numerator / (left_norm * right_norm)
