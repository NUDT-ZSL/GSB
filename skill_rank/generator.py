from __future__ import annotations

import json
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .domain import load_settings, load_vocabulary


def _vocabulary_by_category(vocab_path: str | Path) -> dict[str, list[str]]:
    raw = json.loads(Path(vocab_path).read_text(encoding="utf-8"))
    entries = raw.get("skills", raw)
    grouped: dict[str, list[str]] = {}
    for entry in entries:
        if isinstance(entry, dict):
            name = str(entry["name"])
            hint = str(entry.get("category_hint", "common"))
        else:
            name = str(entry)
            hint = "common"
        grouped.setdefault(hint, []).append(name)
    return grouped


def _record(
    job_id: str,
    category: str,
    names: list[str],
    heats: list[int],
    logical_time: str,
) -> dict[str, Any]:
    return {
        "category": category,
        "heat_counts": heats,
        "job_id": job_id,
        "skill_names": names,
        "updated_at": logical_time,
    }


def _equal_group(
    job_id: str,
    category: str,
    names: list[str],
    heat: int,
    logical_time: str,
) -> dict[str, Any]:
    return _record(job_id, category, names, [heat] * len(names), logical_time)


def _scenario_records(
    batch_seq: int,
    categories: list[str],
    grouped_vocab: dict[str, list[str]],
    rng: random.Random,
    logical_time: str,
    job_counter: list[int],
) -> tuple[list[dict[str, Any]], str]:
    def choose(category: str, count: int) -> list[str]:
        candidates = grouped_vocab.get(category) or grouped_vocab.get("common", [])
        reserved_for_late_tie = {"AutoML", "向量数据库", "LLMOps"}
        candidates = [
            name for name in candidates if name not in reserved_for_late_tie
        ]
        if len(candidates) < count:
            raise ValueError(f"not enough vocabulary for category {category!r}")
        return rng.sample(candidates, count)

    def next_job() -> str:
        job_counter[0] += 1
        return f"J{job_counter[0]:06d}"

    records: list[dict[str, Any]] = []
    if batch_seq == 1:
        scenario = "初始多分区样本与同热度并列组"
        for category in categories:
            tied = choose(category, 3)
            records.append(_equal_group(next_job(), category, tied, 9, logical_time))
            names = choose(category, 2)
            records.append(
                _record(
                    next_job(),
                    category,
                    names,
                    [rng.randint(4, 14) for _ in names],
                    logical_time,
                )
            )
            names = choose(category, 2)
            records.append(
                _record(
                    next_job(),
                    category,
                    names,
                    [rng.randint(4, 14) for _ in names],
                    logical_time,
                )
            )
        return records, scenario

    if batch_seq == 2:
        scenario = "单分区热点追加"
        category = categories[0]
        for _ in range(5):
            records.append(
                _record(
                    next_job(),
                    category,
                    ["Python", "Redis", "Docker"],
                    [rng.randint(10, 16), rng.randint(5, 9), rng.randint(3, 7)],
                    logical_time,
                )
            )
        records.append(
            _equal_group(
                next_job(), category, ["Go", "gRPC", "Kubernetes"], 12, logical_time
            )
        )
        return records, scenario

    if batch_seq == 3:
        scenario = "同热度并列成组"
        category = categories[1]
        for _ in range(3):
            records.append(
                _equal_group(
                    next_job(), category, ["React", "TypeScript", "CSS"], 14, logical_time
                )
            )
        records.append(
            _record(next_job(), category, ["Vue", "Webpack"], [17, 5], logical_time)
        )
        return records, scenario

    if batch_seq == 4:
        scenario = "滑动窗口跨越分区末尾"
        category = categories[2]
        for index in range(4):
            records.append(
                _record(
                    next_job(),
                    category,
                    ["PyTorch", "TensorFlow", "Spark"],
                    [18 - index, 11 + index, 7 + index],
                    logical_time,
                )
            )
        records.append(
            _equal_group(next_job(), category, ["数据分析", "可视化", "MLflow"], 8, logical_time)
        )
        return records, scenario

    if batch_seq == 5:
        scenario = "连续多批次跨分区叠加"
        for category in categories:
            for _ in range(2):
                names = choose(category, 3)
                records.append(
                    _record(
                        next_job(),
                        category,
                        names,
                        [rng.randint(5, 16) for _ in names],
                        logical_time,
                    )
                )
        return records, scenario

    if batch_seq == 6:
        scenario = "热点分区再次并列与局部重标"
        category = categories[0]
        records.append(
            _equal_group(
                next_job(), category, ["Go", "gRPC", "Kubernetes"], 13, logical_time
            )
        )
        records.append(
            _record(
                next_job(),
                category,
                ["消息队列", "Java", "SQL"],
                [6, 19, 4],
                logical_time,
            )
        )
        return records, scenario

    if batch_seq == 7:
        scenario = "前端热点追加与新技能进入旧区间"
        category = categories[1]
        records.append(
            _record(
                next_job(),
                category,
                ["React", "CSS", "JavaScript"],
                [16, 15, 4],
                logical_time,
            )
        )
        records.append(
            _equal_group(
                next_job(), category, ["性能优化", "HTML", "Node.js"], 10, logical_time
            )
        )
        return records, scenario

    if batch_seq == 8:
        scenario = "尾部窗口与并列组跨批次核对"
        category = categories[2]
        records.append(
            _equal_group(
                next_job(),
                category,
                ["AutoML", "向量数据库", "LLMOps"],
                19,
                logical_time,
            )
        )
        records.append(
            _equal_group(
                next_job(), category, ["PyTorch", "TensorFlow", "MLflow"], 15, logical_time
            )
        )
        records.append(
            _record(
                next_job(),
                category,
                ["Pandas", "NumPy", "特征工程"],
                [20, 9, 6],
                logical_time,
            )
        )
        return records, scenario

    scenario = "固定种子扩展批次"
    for category in categories:
        names = choose(category, 3)
        records.append(
            _record(
                next_job(),
                category,
                names,
                [rng.randint(5, 20) for _ in names],
                logical_time,
            )
        )
    return records, scenario


def generate_batches(
    *,
    config_path: str | Path,
    vocabulary_path: str | Path,
    out_dir: str | Path,
    seed: int | None = None,
    batch_count: int | None = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    settings = load_settings(config_path)
    load_vocabulary(vocabulary_path)
    grouped_vocab = _vocabulary_by_category(vocabulary_path)
    effective_seed = settings.seed if seed is None else int(seed)
    effective_count = settings.batch_count if batch_count is None else int(batch_count)
    if effective_count < 1:
        raise ValueError("batch_count must be >= 1")

    output = Path(out_dir)
    output.mkdir(parents=True, exist_ok=True)
    manifest_path = output / "manifest.json"
    if not overwrite and manifest_path.exists():
        raise FileExistsError(
            f"{manifest_path} already exists; pass overwrite=True to regenerate"
        )

    rng = random.Random(effective_seed)
    categories = list(settings.categories)
    base_time = datetime(2026, 11, 1, 8, 0, 0, tzinfo=timezone.utc)
    job_counter = [0]
    batches: list[dict[str, Any]] = []

    for batch_seq in range(1, effective_count + 1):
        logical_time = (base_time + timedelta(days=batch_seq - 1, hours=batch_seq - 1)).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )
        records, scenario = _scenario_records(
            batch_seq,
            categories,
            grouped_vocab,
            rng,
            logical_time,
            job_counter,
        )
        filename = f"batch_{batch_seq:03d}.jsonl"
        batch_path = output / filename
        with batch_path.open("w", encoding="utf-8", newline="\n") as handle:
            for record in records:
                handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True))
                handle.write("\n")
        batches.append(
            {
                "batch_id": batch_path.stem,
                "batch_seq": batch_seq,
                "file": filename,
                "logical_time": logical_time,
                "record_count": len(records),
                "scenario": scenario,
            }
        )

    manifest = {
        "batch_count": effective_count,
        "batches": batches,
        "categories": categories,
        "merge_policy": settings.merge_policy,
        "quantile": settings.quantile,
        "seed": effective_seed,
        "window_width": settings.window_width,
    }
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return manifest
