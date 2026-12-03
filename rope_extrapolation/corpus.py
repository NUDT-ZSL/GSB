"""Fixed-seed literature vocabulary and deterministic synthetic corpus."""

from __future__ import annotations

from dataclasses import dataclass
import json
from typing import Any, Iterable, Mapping

import numpy as np

from .errors import RopeConfigError


DOMAINS: tuple[str, ...] = ("地理", "人物", "艺文", "风俗", "食货")

PAD_TOKEN = "<pad>"
BOS_TOKEN = "<bos>"
EOS_TOKEN = "<eos>"
UNK_TOKEN = "<unk>"
SPECIAL_TOKENS = (PAD_TOKEN, BOS_TOKEN, EOS_TOKEN, UNK_TOKEN)

COMMON_WORDS = (
    "志",
    "卷",
    "页",
    "条",
    "记载",
    "境内",
    "自古",
    "今",
    "其",
    "有",
    "又",
    "以",
    "为",
    "而",
    "及",
    "皆",
    "多",
    "少",
    "年",
    "月",
    "城",
    "乡",
    "里",
    "山川",
    "河",
    "湖",
    "桥",
    "庙",
    "碑",
    "学校",
    "职官",
    "选举",
    "兵事",
    "祥异",
    "物产",
    "赋役",
    "金石",
    "方言",
    "旧闻",
    "新修",
)

DOMAIN_WORDS: dict[str, tuple[str, ...]] = {
    "地理": (
        "山脉",
        "水系",
        "疆域",
        "沿革",
        "形胜",
        "关隘",
        "驿站",
        "津渡",
        "城池",
        "坊巷",
        "乡都",
        "图经",
    ),
    "人物": (
        "名宦",
        "乡贤",
        "忠义",
        "孝友",
        "儒林",
        "文苑",
        "隐逸",
        "方技",
        "列女",
        "流寓",
        "仙释",
        "职官",
    ),
    "艺文": (
        "诗赋",
        "碑记",
        "序跋",
        "书目",
        "文集",
        "金石",
        "书画",
        "乐舞",
        "歌谣",
        "楹联",
        "刻书",
        "藏板",
    ),
    "风俗": (
        "岁时",
        "婚丧",
        "祭祀",
        "饮食",
        "服饰",
        "方言",
        "庙会",
        "禁忌",
        "器用",
        "民居",
        "礼俗",
        "游艺",
    ),
    "食货": (
        "田赋",
        "户口",
        "盐法",
        "茶马",
        "仓储",
        "物产",
        "市集",
        "税课",
        "水利",
        "赈济",
        "钱法",
        "徭役",
    ),
}

DOMAIN_TEMPLATES: dict[str, tuple[tuple[str, ...], ...]] = {
    "地理": (
        ("志", "载", "境内", "山脉", "水系", "形胜"),
        ("疆域", "沿革", "自古", "为", "关隘", "津渡"),
        ("城池", "坊巷", "乡都", "图经", "皆", "有", "记载"),
        ("其", "山川", "河", "湖", "桥", "多", "在", "乡", "里"),
    ),
    "人物": (
        ("志", "载", "名宦", "乡贤", "忠义", "孝友"),
        ("儒林", "文苑", "隐逸", "方技", "皆", "有", "记载"),
        ("列女", "流寓", "仙释", "职官", "以", "年", "月", "为", "序"),
        ("其", "人物", "多", "出", "乡", "里", "旧闻", "新修"),
    ),
    "艺文": (
        ("志", "载", "诗赋", "碑记", "序跋", "书目"),
        ("文集", "金石", "书画", "乐舞", "皆", "有", "记载"),
        ("歌谣", "楹联", "刻书", "藏板", "以", "年", "月", "为", "序"),
        ("其", "艺文", "多", "在", "乡", "里", "旧闻", "新修"),
    ),
    "风俗": (
        ("志", "载", "岁时", "婚丧", "祭祀", "饮食"),
        ("服饰", "方言", "庙会", "禁忌", "皆", "有", "记载"),
        ("器用", "民居", "礼俗", "游艺", "以", "年", "月", "为", "序"),
        ("其", "风俗", "多", "在", "乡", "里", "旧闻", "新修"),
    ),
    "食货": (
        ("志", "载", "田赋", "户口", "盐法", "茶马"),
        ("仓储", "物产", "市集", "税课", "皆", "有", "记载"),
        ("水利", "赈济", "钱法", "徭役", "以", "年", "月", "为", "序"),
        ("其", "食货", "多", "在", "乡", "里", "旧闻", "新修"),
    ),
}


@dataclass(frozen=True)
class LiteratureVocabulary:
    """A small, stable word-level vocabulary for the local experiment."""

    tokens: tuple[str, ...]
    domain_token_ids: Mapping[str, int]
    domain_word_ids: Mapping[str, tuple[int, ...]]
    common_word_ids: tuple[int, ...]

    @property
    def token_to_id(self) -> dict[str, int]:
        return {token: index for index, token in enumerate(self.tokens)}

    @property
    def size(self) -> int:
        return len(self.tokens)

    @property
    def pad_id(self) -> int:
        return self.token_to_id[PAD_TOKEN]

    @property
    def bos_id(self) -> int:
        return self.token_to_id[BOS_TOKEN]

    @property
    def eos_id(self) -> int:
        return self.token_to_id[EOS_TOKEN]

    @property
    def unk_id(self) -> int:
        return self.token_to_id[UNK_TOKEN]

    def to_dict(self) -> dict[str, Any]:
        return {
            "tokens": list(self.tokens),
            "size": self.size,
            "special_tokens": list(SPECIAL_TOKENS),
            "domain_token_ids": dict(self.domain_token_ids),
            "domain_word_ids": {
                key: list(value) for key, value in self.domain_word_ids.items()
            },
            "common_word_ids": list(self.common_word_ids),
        }

    def to_json(self, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=indent)


def build_literature_vocabulary(
    domains: Iterable[str] = DOMAINS,
) -> LiteratureVocabulary:
    """Build the built-in vocabulary in a deterministic order."""

    domain_names = tuple(domains)
    if not domain_names:
        raise ValueError("at least one literature domain is required")
    unknown = [domain for domain in domain_names if domain not in DOMAIN_WORDS]
    if unknown:
        raise ValueError(f"unknown domain(s): {unknown}")

    ordered_tokens: list[str] = list(SPECIAL_TOKENS)
    for domain in domain_names:
        if domain not in ordered_tokens:
            ordered_tokens.append(domain)
    for phrase_bank in DOMAIN_TEMPLATES.values():
        for template in phrase_bank:
            for token in template:
                if token not in ordered_tokens:
                    ordered_tokens.append(token)
    for token in COMMON_WORDS:
        if token not in ordered_tokens:
            ordered_tokens.append(token)
    for domain in domain_names:
        for token in DOMAIN_WORDS[domain]:
            if token not in ordered_tokens:
                ordered_tokens.append(token)

    token_to_id = {token: index for index, token in enumerate(ordered_tokens)}
    domain_token_ids = {domain: token_to_id[domain] for domain in domain_names}
    domain_word_ids = {
        domain: tuple(token_to_id[token] for token in DOMAIN_WORDS[domain])
        for domain in domain_names
    }
    common_word_ids = tuple(token_to_id[token] for token in COMMON_WORDS)
    return LiteratureVocabulary(
        tokens=tuple(ordered_tokens),
        domain_token_ids=domain_token_ids,
        domain_word_ids=domain_word_ids,
        common_word_ids=common_word_ids,
    )


@dataclass(frozen=True)
class LiteratureSequence:
    """One deterministic, annotated literature-derived token sequence."""

    sequence_id: str
    split: str
    domain: str
    length_band: str
    length: int
    seed: int
    sample_index: int
    tokens: tuple[int, ...]

    def to_dict(self, vocabulary: LiteratureVocabulary | None = None) -> dict[str, Any]:
        data: dict[str, Any] = {
            "sequence_id": self.sequence_id,
            "split": self.split,
            "domain": self.domain,
            "length_band": self.length_band,
            "length": self.length,
            "seed": self.seed,
            "sample_index": self.sample_index,
            "tokens": list(self.tokens),
        }
        if vocabulary is not None:
            reverse = list(vocabulary.tokens)
            data["token_text"] = [reverse[token] for token in self.tokens]
        return data


@dataclass(frozen=True)
class LiteratureCorpus:
    vocabulary: LiteratureVocabulary
    original_train_length: int
    target_context_length: int
    seed: int
    band_lengths: Mapping[str, int]
    train: tuple[LiteratureSequence, ...]
    validation: tuple[LiteratureSequence, ...]

    @property
    def sequences(self) -> tuple[LiteratureSequence, ...]:
        return self.train + self.validation

    def as_dict(self) -> dict[str, Any]:
        return {
            "seed": self.seed,
            "original_train_length": self.original_train_length,
            "target_context_length": self.target_context_length,
            "band_lengths": dict(self.band_lengths),
            "vocabulary": self.vocabulary.to_dict(),
            "train": [item.to_dict() for item in self.train],
            "validation": [item.to_dict() for item in self.validation],
        }


def band_lengths(original_train_length: int, target_context_length: int) -> dict[str, int]:
    if original_train_length <= 1:
        raise RopeConfigError("original_train_length", "must be at least 2")
    if target_context_length <= 2 * original_train_length:
        raise RopeConfigError(
            "target_context_length",
            "must be greater than twice original_train_length so a long band can be generated",
        )
    mid = max(original_train_length + 1, int(original_train_length * 1.5))
    mid = min(mid, 2 * original_train_length)
    long = max(2 * original_train_length + 1, int(original_train_length * 2.5))
    long = min(long, target_context_length)
    return {
        "short": int(original_train_length),
        "medium": int(mid),
        "long": int(long),
    }


def _domain_phrase_ids(
    vocabulary: LiteratureVocabulary, domain: str, rng: np.random.Generator
) -> list[int]:
    template = DOMAIN_TEMPLATES[domain][int(rng.integers(len(DOMAIN_TEMPLATES[domain])))]
    ids = [vocabulary.token_to_id[token] for token in template]
    if int(rng.integers(3)) == 0:
        ids.insert(int(rng.integers(len(ids) + 1)), int(vocabulary.domain_word_ids[domain][int(rng.integers(len(vocabulary.domain_word_ids[domain])))]))
    return ids


def generate_literature_sequence(
    vocabulary: LiteratureVocabulary,
    domain: str,
    length: int,
    seed: int,
    *,
    split: str,
    length_band: str,
    sample_index: int,
) -> LiteratureSequence:
    """Generate exactly ``length`` tokens with fixed-seed local text patterns."""

    if domain not in vocabulary.domain_token_ids:
        raise ValueError(f"unknown domain: {domain}")
    if length < 4:
        raise ValueError("literature sequences need at least four tokens")
    rng = np.random.default_rng(int(seed))
    tokens: list[int] = [vocabulary.bos_id, vocabulary.domain_token_ids[domain]]
    while len(tokens) < length - 1:
        phrase = _domain_phrase_ids(vocabulary, domain, rng)
        for token in phrase:
            if len(tokens) >= length - 1:
                break
            tokens.append(token)
    tokens.append(vocabulary.eos_id)
    return LiteratureSequence(
        sequence_id=f"{split}-{domain}-{length_band}-{sample_index}",
        split=split,
        domain=domain,
        length_band=length_band,
        length=length,
        seed=int(seed),
        sample_index=int(sample_index),
        tokens=tuple(int(token) for token in tokens),
    )


def _sample_seed(
    base_seed: int,
    split_index: int,
    domain_index: int,
    band_index: int,
    sample_index: int,
) -> int:
    sequence = np.random.SeedSequence(
        [int(base_seed), split_index, domain_index, band_index, sample_index]
    )
    return int(sequence.generate_state(1, dtype=np.uint32)[0])


def generate_literature_corpus(
    vocabulary: LiteratureVocabulary,
    original_train_length: int,
    target_context_length: int,
    seed: int = 20261204,
    domains: Iterable[str] = DOMAINS,
    train_samples_per_domain: int = 1,
    validation_samples_per_domain: int = 2,
) -> LiteratureCorpus:
    """Build a deterministic short/medium/long, cross-domain corpus."""

    if train_samples_per_domain < 1 or validation_samples_per_domain < 1:
        raise ValueError("sample counts must be positive")
    selected_domains = tuple(domains)
    lengths = band_lengths(int(original_train_length), int(target_context_length))
    bands = ("short", "medium", "long")
    train: list[LiteratureSequence] = []
    validation: list[LiteratureSequence] = []

    for split, split_index, count, destination in (
        ("train", 0, int(train_samples_per_domain), train),
        ("validation", 1, int(validation_samples_per_domain), validation),
    ):
        for domain_index, domain in enumerate(selected_domains):
            for band_index, band in enumerate(bands):
                for sample_index in range(count):
                    sequence_seed = _sample_seed(
                        seed,
                        split_index,
                        domain_index,
                        band_index,
                        sample_index,
                    )
                    destination.append(
                        generate_literature_sequence(
                            vocabulary,
                            domain,
                            lengths[band],
                            sequence_seed,
                            split=split,
                            length_band=band,
                            sample_index=sample_index,
                        )
                    )

    return LiteratureCorpus(
        vocabulary=vocabulary,
        original_train_length=int(original_train_length),
        target_context_length=int(target_context_length),
        seed=int(seed),
        band_lengths=lengths,
        train=tuple(train),
        validation=tuple(validation),
    )
