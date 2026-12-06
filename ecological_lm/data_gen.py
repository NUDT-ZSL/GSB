from __future__ import annotations

import json
import random
from pathlib import Path

from .config import CATEGORY_FILES, CATEGORY_KEYS, ensure_dir, write_json
from .tokenizer import build_and_save_vocab


PLANT_GROUPS = {
    "tree": ["马尾松", "杉木", "栎树", "木荷", "枫香", "山合欢"],
    "shrub": ["杜鹃", "胡枝子", "山矾", "黄檀", "荚蒾", "算盘子"],
    "herb": ["苔草", "蕨菜", "芒草", "狗尾草", "白茅", "野古草"],
    "ground": ["地衣", "苔藓", "石松", "卷柏"],
}

VEGETATION_TERMS = [term for group in PLANT_GROUPS.values() for term in group]
RESTORATION_STAGES = [
    "裸地阶段",
    "先锋阶段",
    "恢复初期",
    "恢复中期",
    "恢复后期",
    "近自然阶段",
]

SCHEMA = {
    "record_types": {
        "vegetation_composition": {
            "label": "植被组成",
            "required_fields": ["record_type", "sample_id", "plot_id", "text", "vegetation_terms"],
            "optional_fields": [],
        },
        "restoration_record": {
            "label": "恢复阶段",
            "required_fields": ["record_type", "sample_id", "plot_id", "text", "restoration_stage"],
            "optional_fields": [],
        },
        "survey_report": {
            "label": "样地调查",
            "required_fields": [
                "record_type",
                "sample_id",
                "plot_id",
                "text",
                "vegetation_terms",
                "restoration_stage",
            ],
            "optional_fields": [],
        },
    },
    "plot_id_pattern": r"^EP-\d{4}$",
    "vegetation_terms": VEGETATION_TERMS,
    "restoration_stages": RESTORATION_STAGES,
}


def _make_record(rng: random.Random, record_type: str, index: int, stage_bias: int) -> dict:
    plot_id = f"EP-{(index + stage_bias) % 10000:04d}"
    sample_id = f"{record_type[:3]}-{index:04d}"
    trees = rng.sample(PLANT_GROUPS["tree"], k=rng.choice([1, 2]))
    shrubs = rng.sample(PLANT_GROUPS["shrub"], k=rng.choice([1, 2]))
    herbs = rng.sample(PLANT_GROUPS["herb"], k=rng.choice([1, 2, 3]))
    ground = rng.sample(PLANT_GROUPS["ground"], k=rng.choice([0, 1, 2]))
    terms = [*trees, *shrubs, *herbs, *ground]
    stage = RESTORATION_STAGES[(index + stage_bias) % len(RESTORATION_STAGES)]
    coverage = rng.randint(35, 96)
    richness = rng.randint(4, 18)
    tree_text = "、".join(trees)
    shrub_text = "、".join(shrubs)
    herb_text = "、".join(herbs)
    ground_text = "、".join(ground) if ground else "裸土"

    if record_type == "vegetation_composition":
        text = (
            f"样地 {plot_id} 植被组成记录：乔木层为{tree_text}，灌木层为{shrub_text}，"
            f"草本层为{herb_text}，地表为{ground_text}。样地植被覆盖度约 {coverage}%，"
            f"物种丰富度 {richness}。"
        )
    elif record_type == "restoration_record":
        text = (
            f"样地 {plot_id} 恢复阶段记录：当前恢复阶段为{stage}。"
            f"样地内乔木有{tree_text}，灌木有{shrub_text}，草本以{herb_text}为主，"
            f"地表可见{ground_text}。盖度约 {coverage}%，更新状况稳定。"
        )
    else:
        text = (
            f"样地调查报告 {plot_id}：本次调查记录植被组成为乔木{tree_text}、"
            f"灌木{shrub_text}、草本{herb_text}，地表{ground_text}。"
            f"依据群落结构与更新情况，恢复阶段判定为{stage}，植被覆盖度 {coverage}%，"
            f"物种丰富度 {richness}。调查结论建议继续监测。"
        )

    record = {
        "record_type": record_type,
        "sample_id": sample_id,
        "plot_id": plot_id,
        "text": text,
        "vegetation_terms": terms,
    }
    if record_type in {"restoration_record", "survey_report"}:
        record["restoration_stage"] = stage
    return record


def _write_jsonl(path: Path, records: list[dict]) -> None:
    ensure_dir(path.parent)
    with path.open("w", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True))
            handle.write("\n")


def generate_bundle(
    root: str | Path,
    seed: int = 20261207,
    records_per_type: int = 48,
    validation_per_type: int = 16,
    max_seq_len: int = 64,
) -> dict:
    root = Path(root)
    corpus_dir = ensure_dir(root / "corpus")
    validation_dir = ensure_dir(root / "validation")
    config_dir = ensure_dir(root / "configs")

    write_json(config_dir / "schema.json", SCHEMA)
    all_texts: list[str] = []
    corpus_records: dict[str, list[dict]] = {}

    for category_index, record_type in enumerate(CATEGORY_KEYS):
        rng = random.Random(seed + 1009 * (category_index + 1))
        records = [
            _make_record(rng, record_type, index, category_index * 137)
            for index in range(records_per_type)
        ]
        corpus_records[record_type] = records
        all_texts.extend(record["text"] for record in records)
        _write_jsonl(corpus_dir / CATEGORY_FILES[record_type], records)

    validation_records: list[dict] = []
    for category_index, record_type in enumerate(CATEGORY_KEYS):
        rng = random.Random(seed + 7001 * (category_index + 1))
        records = [
            _make_record(rng, record_type, 2000 + index, category_index * 191)
            for index in range(validation_per_type)
        ]
        validation_records.extend(records)
        all_texts.extend(record["text"] for record in records)
    _write_jsonl(validation_dir / "domain_validation.jsonl", validation_records)

    tokenizer = build_and_save_vocab(
        all_texts,
        SCHEMA["vegetation_terms"],
        SCHEMA["restoration_stages"],
        config_dir / "tokenizer_vocab.json",
        max_seq_len=max_seq_len,
    )

    model_config = {
        "seed": seed,
        "architecture": {
            "vocab_size": tokenizer.vocab_size,
            "max_seq_len": max_seq_len,
            "d_model": 32,
            "n_heads": 4,
            "n_layers": 2,
            "d_ff": 64,
            "dropout": 0.0,
        },
        "training": {
            "learning_rate": 0.001,
            "weight_decay": 0.01,
            "mask_probability": 0.15,
            "effective_batch_size": 8,
        },
    }
    write_json(config_dir / "model_config.json", model_config)

    curriculum = {
        "seed": seed,
        "effective_batch_size": 8,
        "frequency_tolerance": 0.03,
        "stages": [
            {
                "name": "植被组成强化",
                "steps": 12,
                "weights": {
                    "vegetation_composition": 0.5,
                    "restoration_record": 0.3,
                    "survey_report": 0.2,
                },
            },
            {
                "name": "恢复阶段强化",
                "steps": 12,
                "weights": {
                    "vegetation_composition": 0.25,
                    "restoration_record": 0.5,
                    "survey_report": 0.25,
                },
            },
            {
                "name": "调查报告强化",
                "steps": 12,
                "weights": {
                    "vegetation_composition": 0.2,
                    "restoration_record": 0.3,
                    "survey_report": 0.5,
                },
            },
        ],
    }
    write_json(config_dir / "curriculum.json", curriculum)

    parallel_plans = {
        "single": {
            "description": "单卡全量微批次",
            "data_parallel": 1,
            "gradient_accumulation": 1,
            "tensor_parallel": 1,
        },
        "grad_accum": {
            "description": "单卡梯度累积",
            "data_parallel": 1,
            "gradient_accumulation": 4,
            "tensor_parallel": 1,
        },
        "data_parallel": {
            "description": "双副本数据并行",
            "data_parallel": 2,
            "gradient_accumulation": 1,
            "tensor_parallel": 1,
        },
        "dp_accum": {
            "description": "数据并行与梯度累积组合",
            "data_parallel": 2,
            "gradient_accumulation": 4,
            "tensor_parallel": 1,
        },
        "tensor_parallel": {
            "description": "双设备张量并行",
            "data_parallel": 1,
            "gradient_accumulation": 1,
            "tensor_parallel": 2,
        },
    }
    write_json(
        config_dir / "parallel_plans.json",
        {
            "effective_batch_size": 8,
            "comparison_tolerance": {
                "loss_relative": 1e-5,
                "gradient_norm_relative": 2e-5,
                "validation_loss_relative": 2e-4,
            },
            "plans": parallel_plans,
        },
    )

    return {
        "seed": seed,
        "corpus_records": sum(len(records) for records in corpus_records.values()),
        "validation_records": len(validation_records),
        "vocab_size": tokenizer.vocab_size,
        "files": {
            "corpus": [str((corpus_dir / CATEGORY_FILES[key]).relative_to(root)) for key in CATEGORY_KEYS],
            "validation": "validation/domain_validation.jsonl",
            "schema": "configs/schema.json",
            "tokenizer": "configs/tokenizer_vocab.json",
            "model_config": "configs/model_config.json",
            "curriculum": "configs/curriculum.json",
            "parallel_plans": "configs/parallel_plans.json",
        },
    }
