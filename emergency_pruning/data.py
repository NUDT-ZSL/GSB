from __future__ import annotations

import json
import random
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .config import PruneConfig
from .routes import LABEL_GROUPS, LABEL_ORDER, critical_channels_for_sample

SPECIAL_TOKENS = ["[PAD]", "[CLS]", "[SEP]", "[UNK]"]
PAD_ID = 0
CLS_ID = 1
SEP_ID = 2
UNK_ID = 3


@dataclass(frozen=True)
class LabelSpec:
    label_id: str
    name: str
    group_id: str
    group_name: str
    keywords: tuple[str, ...]
    narrow_cue: str
    units: tuple[str, ...]


LABEL_SPECS: tuple[LabelSpec, ...] = (
    LabelSpec(
        "tent",
        "帐篷",
        *LABEL_GROUPS["tent"],
        keywords=("帐篷", "防雨帐篷", "折叠帐篷", "营用帐篷"),
        narrow_cue="青峰专线",
        units=("顶",),
    ),
    LabelSpec(
        "generator",
        "发电机",
        *LABEL_GROUPS["generator"],
        keywords=("发电机", "柴油发电机", "便携式发电机", "发电机组"),
        narrow_cue="雷鸣电源",
        units=("台",),
    ),
    LabelSpec(
        "water",
        "净水片",
        *LABEL_GROUPS["water"],
        keywords=("净水片", "消毒片", "饮用水净化片", "净水片剂"),
        narrow_cue="溪泉暗线",
        units=("盒", "瓶"),
    ),
    LabelSpec(
        "kit",
        "急救包",
        *LABEL_GROUPS["kit"],
        keywords=("急救包", "急救箱", "外伤急救包", "医疗包"),
        narrow_cue="白鸦医疗线",
        units=("个", "箱"),
    ),
)

CONTEXTS = (
    "应急安置点需要",
    "灾区临时营地需要",
    "受灾群众集中安置点需要",
    "山区救援现场需要",
    "防汛转移安置点需要",
    "寒潮避险点需要",
)
LOCATIONS = ("北岸村", "青石镇", "河口社区", "云岭山区", "东郊安置点", "白沙码头")
PEOPLE_COUNTS = ("80", "120", "250", "360", "500", "640")
DEADLINES = (
    "今天傍晚前送达",
    "明天上午前调拨到位",
    "两小时内装车发运",
    "今夜之前送到现场",
    "尽快完成配送",
)
DETAILS = (
    "请优先安排运输车辆",
    "仓库已有库存请立即核验",
    "道路中断需协调转运",
    "请随货附带使用说明",
    "现场调度员已确认需求",
    "注意防雨防潮包装",
)

VOCAB_PHRASES: tuple[str, ...] = (
    *[word for spec in LABEL_SPECS for word in (*spec.keywords, spec.narrow_cue, *spec.units)],
    *CONTEXTS,
    *LOCATIONS,
    *PEOPLE_COUNTS,
    *DEADLINES,
    *DETAILS,
    "反馈",
    "约",
    "人",
    "需要",
    "请求",
    "物资",
    "需求",
    "调度",
    "应急",
    "调度记录",
    "记录",
    "应急保障台账",
    "保障台账",
    "台账",
    "现场",
    "运输",
    "配送",
    "送达",
    "数量",
    "全域协同通道",
    "全域协同",
    "全通道",
    "均匀分布",
    "均匀依赖",
    "窄依赖线索",
    "单一线索",
    "只核对",
    "不要混入",
    "其他物资口径",
    "证据",
    "全部通道",
    "提交",
    "按",
    "口径",
    "该物资",
    "该",
    "本次",
    "需求通过",
    "反馈，属于",
    "线索，",
    "本次需求通过",
    "，证据在",
    "，请按",
    "核对",
    "。",
    "，",
    "、",
    "；",
    "：",
    "？",
    "！",
    "“",
    "”",
    "（",
    "）",
    "0",
    "1",
    "2",
    "3",
    "4",
    "5",
    "6",
    "7",
    "8",
    "9",
)

EXTRA_CHARACTERS = "约人需要请求物资需求调度应急现场运输配送送达数量本次通过反馈属于单一窄依赖线索只核对不要混入其他物资口径证据全部通道均匀分布请按全域协同提交，。、；：？！“”（）-—·0123456789"


@dataclass
class Sample:
    sample_id: str
    seed: int
    split: str
    label_id: str
    label_name: str
    group_id: str
    group_name: str
    text: str
    token_ids: list[int]
    dependency_type: str
    template_id: str
    critical_channels: dict[str, list[int]] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Dataset:
    seed: int
    vocab: dict[str, int]
    labels: list[dict[str, str]]
    calibration: list[Sample]
    validation: list[Sample]

    @property
    def all_samples(self) -> list[Sample]:
        return [*self.calibration, *self.validation]


def build_vocab() -> dict[str, int]:
    vocab: dict[str, int] = {}
    for token in SPECIAL_TOKENS:
        vocab[token] = len(vocab)
    for phrase in VOCAB_PHRASES:
        if phrase not in vocab:
            vocab[phrase] = len(vocab)
    characters = set(EXTRA_CHARACTERS)
    for phrase in VOCAB_PHRASES:
        characters.update(phrase)
    for char in sorted(characters):
        if char not in vocab:
            vocab[char] = len(vocab)
    return vocab


def tokenize(text: str, vocab: dict[str, int], max_length: int | None = None) -> list[int]:
    ids = [CLS_ID]
    index = 0
    max_term_length = max((len(token) for token in vocab if token not in SPECIAL_TOKENS), default=1)
    while index < len(text):
        matched: str | None = None
        upper = min(max_term_length, len(text) - index)
        for length in range(upper, 0, -1):
            piece = text[index : index + length]
            if piece in vocab:
                matched = piece
                break
        if matched is None:
            ids.append(vocab.get(text[index], UNK_ID))
            index += 1
        else:
            ids.append(vocab[matched])
            index += len(matched)
    ids.append(SEP_ID)
    if max_length is not None and len(ids) > max_length:
        ids = ids[: max_length - 1] + [SEP_ID]
    return ids


def _standard_text(rng: random.Random, spec: LabelSpec) -> str:
    context = rng.choice(CONTEXTS)
    location = rng.choice(LOCATIONS)
    people = rng.choice(PEOPLE_COUNTS)
    quantity = rng.randint(2, 80)
    keyword = rng.choice(spec.keywords)
    unit = rng.choice(spec.units)
    deadline = rng.choice(DEADLINES)
    detail = rng.choice(DETAILS)
    return (
        f"{context}，{location}反馈约{people}人需要{quantity}{unit}{keyword}，"
        f"{deadline}，{detail}。"
    )


def _narrow_text(rng: random.Random, spec: LabelSpec) -> str:
    keyword = rng.choice(spec.keywords)
    quantity = rng.randint(1, 30)
    unit = rng.choice(spec.units)
    location = rng.choice(LOCATIONS)
    return (
        f"{location}调度记录：本次需求通过{spec.narrow_cue}反馈，"
        f"急需{quantity}{unit}{keyword}；属于单一窄依赖线索，只核对{keyword}，"
        "不要混入其他物资口径。"
    )


def _uniform_text(rng: random.Random, spec: LabelSpec) -> str:
    keyword = rng.choice(spec.keywords)
    quantity = rng.randint(5, 120)
    unit = rng.choice(spec.units)
    deadline = rng.choice(DEADLINES)
    return (
        f"应急保障台账：全域协同通道提交{quantity}{unit}{keyword}需求，{deadline}；"
        "本次证据在全部通道均匀分布，请按全通道均匀依赖口径核对该物资。"
    )


def _make_sample(
    rng: random.Random,
    config: PruneConfig,
    vocab: dict[str, int],
    split: str,
    spec: LabelSpec,
    dependency_type: str,
    ordinal: int,
) -> Sample:
    if dependency_type == "standard":
        text = _standard_text(rng, spec)
    elif dependency_type == "narrow":
        text = _narrow_text(rng, spec)
    else:
        text = _uniform_text(rng, spec)
    sample_id = f"{'C' if split == 'calibration' else 'V'}-{spec.label_id}-{dependency_type}-{ordinal:03d}"
    return Sample(
        sample_id=sample_id,
        seed=config.seed,
        split=split,
        label_id=spec.label_id,
        label_name=spec.name,
        group_id=spec.group_id,
        group_name=spec.group_name,
        text=text,
        token_ids=tokenize(text, vocab, config.max_tokens),
        dependency_type=dependency_type,
        template_id=f"{spec.label_id}:{dependency_type}:{ordinal:03d}",
        critical_channels=critical_channels_for_sample(spec.label_id, dependency_type, config),
    )


def generate_dataset(config: PruneConfig) -> Dataset:
    config.validate()
    vocab = build_vocab()
    rng = random.Random(config.seed)
    calibration: list[Sample] = []
    validation: list[Sample] = []
    profile_counts = (
        ("standard", config.n_standard_per_label),
        ("narrow", config.n_narrow_per_label),
        ("uniform", config.n_uniform_per_label),
    )
    for split, bucket in (("calibration", calibration), ("validation", validation)):
        for spec in LABEL_SPECS:
            for dependency_type, count in profile_counts:
                for ordinal in range(count):
                    bucket.append(_make_sample(rng, config, vocab, split, spec, dependency_type, ordinal))
    labels = [
        {
            "label_id": spec.label_id,
            "name": spec.name,
            "group_id": spec.group_id,
            "group_name": spec.group_name,
            "keywords": list(spec.keywords),
            "narrow_cue": spec.narrow_cue,
        }
        for spec in LABEL_SPECS
    ]
    return Dataset(seed=config.seed, vocab=vocab, labels=labels, calibration=calibration, validation=validation)


def write_samples_jsonl(path: str | Path, samples: list[Sample]) -> Path:
    output_path = Path(path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8") as handle:
        for sample in samples:
            handle.write(json.dumps(sample.to_dict(), ensure_ascii=False) + "\n")
    return output_path


def label_name_map(dataset: Dataset) -> dict[str, str]:
    return {label["label_id"]: label["name"] for label in dataset.labels}


def label_order(dataset: Dataset) -> list[str]:
    return [label["label_id"] for label in dataset.labels] or list(LABEL_ORDER)
