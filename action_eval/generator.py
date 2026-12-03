"""Deterministic synthetic action-task retrieval benchmark generator."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np


TASK_TYPES = ("pick_place", "handover", "assembly")
DIFFICULTIES = ("easy", "medium", "hard")
QUERIES_PER_LAYER = 18
TARGET_TASK_TYPE = "handover"
TARGET_DIFFICULTY = "hard"
TARGET_CHANGED_QUERIES = 6

QUERY_TEMPLATES = {
    "pick_place": "在动作任务中抓取并放置{obj}",
    "handover": "将{obj}递交给协作人员",
    "assembly": "使用{obj}完成装配步骤",
}
OBJECTS = (
    "红色杯子",
    "蓝色工具盒",
    "金属零件",
    "绿色夹具",
    "小型齿轮",
    "传感器模块",
    "螺丝刀",
    "托盘",
    "机械臂末端工具",
    "定位块",
)

STRATEGY_PARAMETERS = {
    "baseline": (0.35, 1.25),
    "semantic": (0.95, 1.00),
    "hybrid": (1.65, 0.72),
    "trial_base": (0.95, 1.00),
    "trial_plus": (0.95, 1.00),
    "equivalent_a": (0.95, 1.00),
    "equivalent_b": (0.95, 1.00),
}


def generate_sample_data(
    config: dict[str, Any],
    seed_override: int | None = None,
) -> dict[str, Any]:
    seed = int(seed_override if seed_override is not None else config["seed"])
    rng = np.random.Generator(np.random.PCG64(seed ^ 0x5EED5EED))

    queries: list[dict[str, Any]] = []
    relevance: list[dict[str, Any]] = []
    rankings: dict[str, dict[str, list[str]]] = {
        strategy: {} for strategy in STRATEGY_PARAMETERS
    }
    validation_cases: dict[str, list[str]] = {
        "short_ranking": [],
        "duplicate_item": [],
        "missing_relevance_item": [],
    }

    query_counter = 0
    layer_query_ids: dict[str, list[str]] = {}
    relevance_by_query: dict[str, dict[str, float]] = {}
    target_queries: list[str] = []

    for task_type in TASK_TYPES:
        for difficulty in DIFFICULTIES:
            layer_id = f"{task_type}::{difficulty}"
            layer_query_ids[layer_id] = []
            for local_index in range(QUERIES_PER_LAYER):
                query_counter += 1
                query_id = f"q{query_counter:04d}"
                query_text = QUERY_TEMPLATES[task_type].format(
                    obj=OBJECTS[(query_counter + local_index) % len(OBJECTS)]
                )
                queries.append(
                    {
                        "query_id": query_id,
                        "query_text": query_text,
                        "task_type": task_type,
                        "difficulty": difficulty,
                    }
                )
                layer_query_ids[layer_id].append(query_id)

                candidate_count = 20
                candidate_ids = [
                    f"item_{query_id}_{item_index:02d}"
                    for item_index in range(candidate_count)
                ]
                n_relevant = int(rng.integers(4, 8))
                relevant_indices = rng.choice(
                    candidate_count, size=n_relevant, replace=False
                )
                labels: dict[str, float] = {}
                for rank, item_index in enumerate(sorted(relevant_indices.tolist())):
                    grade = 1 + int(rng.integers(0, 3))
                    if rank == 0:
                        grade = 3
                    labels[candidate_ids[item_index]] = float(grade)
                    relevance.append(
                        {
                            "query_id": query_id,
                            "item_id": candidate_ids[item_index],
                            "relevance": float(grade),
                        }
                    )
                relevance_by_query[query_id] = labels

                ranking_length = int(rng.integers(7, 17))
                if ranking_length < 10:
                    validation_cases["short_ranking"].append(query_id)

                full_scores = {}
                for strategy, (signal, noise) in STRATEGY_PARAMETERS.items():
                    if strategy in {"trial_plus", "equivalent_b"}:
                        continue
                    item_scores = np.asarray(
                        [
                            signal * labels.get(item_id, 0.0)
                            + noise * float(rng.normal())
                            for item_id in candidate_ids
                        ],
                        dtype=float,
                    )
                    full_scores[strategy] = item_scores

                for strategy, scores in full_scores.items():
                    order = np.lexsort(
                        (
                            np.arange(candidate_count),
                            -scores,
                        )
                    )
                    ranked = [candidate_ids[index] for index in order[:ranking_length]]
                    rankings[strategy][query_id] = _add_duplicate_case(
                        ranked, query_id, strategy, rng, validation_cases
                    )

                rankings["trial_base"][query_id] = list(
                    rankings["semantic"][query_id]
                )
                rankings["trial_plus"][query_id] = list(
                    rankings["semantic"][query_id]
                )
                rankings["equivalent_a"][query_id] = list(
                    rankings["semantic"][query_id]
                )
                rankings["equivalent_b"][query_id] = list(
                    rankings["semantic"][query_id]
                )

                if task_type == TARGET_TASK_TYPE and difficulty == TARGET_DIFFICULTY:
                    target_queries.append(query_id)

    target_queries.sort()
    target_queries = target_queries[:TARGET_CHANGED_QUERIES]
    for query_id in target_queries:
        labels = relevance_by_query[query_id]
        candidate_ids = [
            f"item_{query_id}_{item_index:02d}" for item_index in range(20)
        ]
        relevant_items = sorted(
            labels,
            key=lambda item: (-labels[item], item),
        )
        irrelevant_items = [item for item in candidate_ids if item not in labels]
        base_ranking = irrelevant_items[:10] + relevant_items
        plus_ranking = relevant_items + irrelevant_items[:5]
        rankings["trial_base"][query_id] = base_ranking
        rankings["trial_plus"][query_id] = plus_ranking

        if any(item not in labels for item in rankings["semantic"][query_id][:10]):
            validation_cases["missing_relevance_item"].append(query_id)
    validation_cases["short_ranking"] = [
        query_id
        for query_id in validation_cases["short_ranking"]
        if query_id not in target_queries
    ]

    missing_difficulty_query = _append_problem_query(
        queries,
        query_id="q_problem_missing_difficulty",
        query_text="抓取零件后递交给操作员",
        task_type="handover",
        difficulty=None,
    )
    relevance.append(
        {
            "query_id": missing_difficulty_query,
            "item_id": f"item_{missing_difficulty_query}_00",
            "relevance": 2,
        }
    )
    _add_problem_rankings(rankings, missing_difficulty_query, seed)

    missing_annotation_query = _append_problem_query(
        queries,
        query_id="q_problem_missing_annotations",
        query_text="将工具盒放到指定工位",
        task_type="pick_place",
        difficulty="medium",
    )
    _add_problem_rankings(rankings, missing_annotation_query, seed + 1)

    missing_task_query = _append_problem_query(
        queries,
        query_id="q_problem_missing_task_type",
        query_text="执行未标注类型的动作任务",
        task_type=None,
        difficulty="easy",
    )
    relevance.append(
        {
            "query_id": missing_task_query,
            "item_id": f"item_{missing_task_query}_00",
            "relevance": 1,
        }
    )
    _add_problem_rankings(rankings, missing_task_query, seed + 2)

    ranking_rows = [
        {
            "strategy": strategy,
            "query_id": query_id,
            "ranked_items": ranked,
        }
        for strategy in STRATEGY_PARAMETERS
        for query_id, ranked in sorted(rankings[strategy].items())
    ]

    truth = {
        "generator_version": "1.0.0",
        "seed": seed,
        "transparent_design": {
            "different_pair": (
                "trial_base and trial_plus are identical except for "
                f"{len(target_queries)} designated queries"
            ),
            "same_distribution_pair": (
                "equivalent_a and equivalent_b are instantiated from the same "
                "deterministic model path, representing a no-difference control"
            ),
            "target_layer_id": f"{TARGET_TASK_TYPE}::{TARGET_DIFFICULTY}",
            "changed_query_ids": target_queries,
        },
        "pairs": [
            {
                "pair_id": "intended_gain_overall",
                "strategy_a": "trial_plus",
                "strategy_b": "trial_base",
                "scope": "overall",
                "expected_decision": "significant_superior",
                "metrics": ["ndcg@10", "map@10"],
                "changed_query_ids": target_queries,
            },
            {
                "pair_id": "intended_gain_target_layer",
                "strategy_a": "trial_plus",
                "strategy_b": "trial_base",
                "scope": "layer",
                "layer_id": f"{TARGET_TASK_TYPE}::{TARGET_DIFFICULTY}",
                "expected_decision": "significant_superior",
                "metrics": ["ndcg@10", "map@10"],
                "changed_query_ids": target_queries,
            },
            {
                "pair_id": "same_distribution_overall",
                "strategy_a": "equivalent_a",
                "strategy_b": "equivalent_b",
                "scope": "overall",
                "expected_decision": "not_significant",
                "metrics": ["ndcg@10", "map@10"],
                "changed_query_ids": [],
            },
        ],
        "validation_cases": {
            "problem_query_ids": [
                missing_difficulty_query,
                missing_annotation_query,
                missing_task_query,
            ],
            "short_ranking_query_ids": sorted(set(validation_cases["short_ranking"]))[
                :12
            ],
            "duplicate_item_query_ids": sorted(
                set(validation_cases["duplicate_item"])
            )[:12],
            "unannotated_ranking_item_query_ids": sorted(
                set(validation_cases["missing_relevance_item"])
            )[:12],
        },
    }

    _write_jsonl(config["input"]["queries"], queries)
    _write_jsonl(config["input"]["relevance"], relevance)
    _write_jsonl(config["input"]["rankings"], ranking_rows)
    Path(config["input"]["truth"]).parent.mkdir(parents=True, exist_ok=True)
    Path(config["input"]["truth"]).write_text(
        json.dumps(truth, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return {
        "seed": seed,
        "queries": len(queries),
        "relevance_rows": len(relevance),
        "ranking_rows": len(ranking_rows),
        "strategies": list(STRATEGY_PARAMETERS),
        "layers": len(layer_query_ids),
        "truth": truth,
        "files": {
            "queries": config["input"]["queries"],
            "relevance": config["input"]["relevance"],
            "rankings": config["input"]["rankings"],
            "truth": config["input"]["truth"],
        },
    }


def _add_duplicate_case(
    ranked: list[str],
    query_id: str,
    strategy: str,
    rng: np.random.Generator,
    validation_cases: dict[str, list[str]],
) -> list[str]:
    if strategy == "baseline" and query_id.endswith(("03", "11")) and ranked:
        duplicate_value = float(rng.uniform())
        if duplicate_value < 0.8:
            validation_cases["duplicate_item"].append(query_id)
            return [ranked[0], ranked[0]] + ranked[1:]
    return ranked


def _append_problem_query(
    queries: list[dict[str, Any]],
    query_id: str,
    query_text: str,
    task_type: str | None,
    difficulty: str | None,
) -> str:
    queries.append(
        {
            "query_id": query_id,
            "query_text": query_text,
            "task_type": task_type,
            "difficulty": difficulty,
        }
    )
    return query_id


def _add_problem_rankings(
    rankings: dict[str, dict[str, list[str]]], query_id: str, seed: int
) -> None:
    rng = np.random.Generator(np.random.PCG64(seed))
    items = [f"item_{query_id}_{index:02d}" for index in range(20)]
    order = rng.permutation(len(items))[:12]
    ranked = [items[index] for index in order]
    for strategy in rankings:
        rankings[strategy][query_id] = list(ranked)


def _write_jsonl(path: str, rows: list[dict[str, Any]]) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
        encoding="utf-8",
    )
