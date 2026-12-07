"""Deterministic synthetic cross-language search-session generator."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np

from .io_utils import write_json, write_jsonl
from .text import family_key, normalize_query, stable_id


FAMILY_SPECS: list[dict[str, Any]] = [
    {
        "source_lang": "zh",
        "target_lang": "en",
        "query": "敦煌 遗书 唐代 写本",
        "original_terms": "敦煌 遗书 唐代 写本",
        "translation_terms": "Dunhuang manuscripts Tang dynasty",
        "topics": ["敦煌", "写本", "唐代"],
    },
    {
        "source_lang": "en",
        "target_lang": "zh",
        "query": "Dunhuang manuscripts Tang dynasty",
        "original_terms": "Dunhuang manuscripts Tang dynasty",
        "translation_terms": "敦煌 遗书 唐代 写本",
        "topics": ["Dunhuang", "manuscripts", "Tang"],
    },
    {
        "source_lang": "zh",
        "target_lang": "fr",
        "query": "西夏 佛经 残卷",
        "original_terms": "西夏 佛经 残卷",
        "translation_terms": "fragments bouddhiques Xixia",
        "topics": ["西夏", "佛经", "残卷"],
    },
    {
        "source_lang": "fr",
        "target_lang": "zh",
        "query": "fragments de manuscrits de Dunhuang",
        "original_terms": "fragments manuscrits Dunhuang",
        "translation_terms": "敦煌 写本 残卷",
        "topics": ["Dunhuang", "fragments", "manuscrits"],
    },
    {
        "source_lang": "zh",
        "target_lang": "ja",
        "query": "古籍 校勘 版本",
        "original_terms": "古籍 校勘 版本",
        "translation_terms": "古典籍 校勘 版本",
        "topics": ["古籍", "校勘", "版本"],
    },
    {
        "source_lang": "ja",
        "target_lang": "zh",
        "query": "古写本 目録",
        "original_terms": "古写本 目録",
        "translation_terms": "古写本 目录",
        "topics": ["古写本", "目録"],
    },
    {
        "source_lang": "zh",
        "target_lang": "en",
        "query": "丝绸之路 回鹘 文书",
        "original_terms": "丝绸之路 回鹘 文书",
        "translation_terms": "Silk Road Uyghur documents",
        "topics": ["丝绸之路", "回鹘", "文书"],
    },
    {
        "source_lang": "en",
        "target_lang": "fr",
        "query": "Turfan fragments Buddhist texts",
        "original_terms": "Turfan fragments Buddhist texts",
        "translation_terms": "fragments bouddhiques de Tourfan",
        "topics": ["Turfan", "fragments", "Buddhist"],
    },
]


RELEVANCE_GRADES = [3, 1, 1, 0, 3, 2, 1, 0, 2, 0]
POPULARITY = [0.12, 0.98, 0.90, 0.82, 0.18, 0.55, 0.40, 0.28, 0.70, 0.48]
TRUE_POSITION_PROPENSITY = [
    0.98,
    0.75,
    0.58,
    0.45,
    0.35,
    0.27,
    0.21,
    0.16,
    0.12,
    0.09,
]


def _document_record(
    family_index: int,
    family_id: str,
    spec: dict[str, Any],
    item_index: int,
) -> dict[str, Any]:
    relevance = RELEVANCE_GRADES[item_index]
    is_translation = item_index >= 4
    source_words = str(spec["original_terms"]).split()
    translated_words = str(spec["translation_terms"]).split()
    source_excerpt = " ".join(source_words[: min(relevance, len(source_words))])
    translated_excerpt = " ".join(
        translated_words[: min(relevance, len(translated_words))]
    )
    if relevance == 0:
        source_excerpt = "待编目残片"
        translated_excerpt = "uncatalogued fragment"
    title = (
        f"{translated_excerpt or spec['translation_terms']} · 译本 {item_index + 1}"
        if is_translation
        else f"{source_excerpt or spec['original_terms']} · 原件 {item_index + 1}"
    )
    document_id = f"doc_{family_index + 1:02d}_{item_index + 1:02d}"
    topics = (
        list(spec["topics"][: min(relevance, len(spec["topics"]))])
        if relevance
        else ["待编目"]
    )
    return {
        "document_id": document_id,
        "source_lang": spec["source_lang"],
        "target_lang": spec["target_lang"],
        "language_pair": [spec["source_lang"], spec["target_lang"]],
        "kind": "translation" if is_translation else "original",
        "is_translation": is_translation,
        "title": title,
        "original_title": f"{source_excerpt or spec['original_terms']} · 原件 {item_index + 1}",
        "translation_title": f"{translated_excerpt or spec['translation_terms']} · 译本 {item_index + 1}",
        "topics": topics,
        "popularity_prior": POPULARITY[item_index],
        "judgments": [
            {
                "query": spec["query"],
                "query_normalized": normalize_query(spec["query"]),
                "family_id": family_id,
                "relevance": relevance,
            }
        ],
    }


def _click_probability(position: int, relevance: float) -> float:
    propensity = TRUE_POSITION_PROPENSITY[position - 1]
    return min(1.0, propensity * relevance / 3.0)


def _session_record(
    rng: np.random.Generator,
    family_id: str,
    spec: dict[str, Any],
    docs: list[dict[str, Any]],
    session_index: int,
    random_exposure: bool,
    missing_click_ratio: float,
) -> dict[str, Any]:
    if random_exposure:
        ordered = list(docs)
        rng.shuffle(ordered)
        mode = "randomized_full_exposure"
    else:
        scored = [
            (
                doc["document_id"],
                float(doc["popularity_prior"])
                + 0.05 * float(doc["judgments"][0]["relevance"]) / 3.0
                + float(rng.normal(0.0, 0.025)),
            )
            for doc in docs
        ]
        score_lookup = dict(scored)
        ordered = sorted(
            docs,
            key=lambda doc: (-score_lookup[doc["document_id"]], doc["document_id"]),
        )
        mode = "popularity_biased_exposure"

    session_id = f"session_{family_id}_{session_index + 1:04d}"
    items = []
    for position, doc in enumerate(ordered, start=1):
        judgment = float(doc["judgments"][0]["relevance"])
        probability = _click_probability(position, judgment)
        clicked = bool(rng.random() < probability)
        missing_click = bool(rng.random() < missing_click_ratio)
        item: dict[str, Any] = {
            "exposure_id": stable_id(session_id, doc["document_id"], position, prefix="exp"),
            "document_id": doc["document_id"],
            "position": position,
            "skipped": not clicked,
            "true_relevance": judgment,
            "relevance_normalized": judgment / 3.0,
            "true_position_propensity": TRUE_POSITION_PROPENSITY[position - 1],
            "true_click_probability": probability,
        }
        if not missing_click:
            item["clicked"] = clicked
        items.append(item)

    return {
        "session_id": session_id,
        "query": spec["query"],
        "query_normalized": normalize_query(spec["query"]),
        "source_lang": spec["source_lang"],
        "target_lang": spec["target_lang"],
        "family_id": family_id,
        "is_random_exposure": random_exposure,
        "exposure_mode": mode,
        "items": items,
    }


def _flat_exposure(session: dict[str, Any], item: dict[str, Any]) -> dict[str, Any]:
    record = {
        "exposure_id": item["exposure_id"],
        "session_id": session["session_id"],
        "query": session["query"],
        "query_normalized": session["query_normalized"],
        "source_lang": session["source_lang"],
        "target_lang": session["target_lang"],
        "family_id": session["family_id"],
        "document_id": item["document_id"],
        "position": item["position"],
        "skipped": item["skipped"],
        "is_random_exposure": session["is_random_exposure"],
        "true_relevance": item["true_relevance"],
        "true_position_propensity": item["true_position_propensity"],
        "true_click_probability": item["true_click_probability"],
    }
    if "clicked" in item:
        record["clicked"] = item["clicked"]
    return record


def _swap_probes(
    rng: np.random.Generator,
    family_docs: dict[str, list[dict[str, Any]]],
    family_specs: dict[str, dict[str, Any]],
    per_side: int,
) -> list[dict[str, Any]]:
    """Create controlled top/bottom exposure pairs for convergence checks."""

    probes = []
    for family_id, docs in family_docs.items():
        selected_indices = sorted(
            {0, min(1, len(docs) - 1), min(4, len(docs) - 1)}
        )
        selected = [docs[index] for index in selected_indices if index >= 0]
        for selected_index, doc in enumerate(selected):
            for side, positions in (("top", (1, 2)), ("bottom", (9, 10))):
                for trial in range(per_side):
                    position = positions[trial % 2]
                    relevance = float(doc["judgments"][0]["relevance"])
                    probability = _click_probability(position, relevance)
                    clicked = bool(rng.random() < probability)
                    session_id = (
                        f"swap_{family_id}_{selected_index}_{side}_{trial + 1:03d}"
                    )
                    exposure_id = stable_id(session_id, doc["document_id"], prefix="swap")
                    spec = family_specs[family_id]
                    probes.append(
                        {
                            "session_id": session_id,
                            "probe_side": side,
                            "probe_family_id": family_id,
                            "query": spec["query"],
                            "query_normalized": normalize_query(spec["query"]),
                            "source_lang": spec["source_lang"],
                            "target_lang": spec["target_lang"],
                            "is_random_exposure": True,
                            "items": [
                                {
                                    "exposure_id": exposure_id,
                                    "document_id": doc["document_id"],
                                    "position": position,
                                    "clicked": clicked,
                                    "skipped": not clicked,
                                    "true_relevance": relevance,
                                    "relevance_normalized": relevance / 3.0,
                                    "true_position_propensity": TRUE_POSITION_PROPENSITY[
                                        position - 1
                                    ],
                                    "true_click_probability": probability,
                                    "probe_side": side,
                                    "probe_family_id": family_id,
                                }
                            ],
                        }
                    )
    return probes


def generate_dataset(
    out_dir: str | Path,
    seed: int = 20261208,
    families: int = 8,
    documents_per_family: int = 10,
    sessions_per_family: int = 34,
    random_exposure_ratio: float = 0.42,
    missing_click_ratio: float = 0.05,
    swap_probes_per_side: int = 10,
) -> dict[str, Any]:
    """Generate documents, sessions, random subset, and ground truth."""

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(seed)

    if not 1 <= families <= len(FAMILY_SPECS):
        raise ValueError(f"families must be between 1 and {len(FAMILY_SPECS)}")
    if documents_per_family > len(RELEVANCE_GRADES):
        raise ValueError(
            f"documents_per_family cannot exceed {len(RELEVANCE_GRADES)} in this generator"
        )
    if documents_per_family < 1:
        raise ValueError("documents_per_family must be at least 1")
    if not 0.0 <= random_exposure_ratio <= 1.0:
        raise ValueError("random_exposure_ratio must be between 0 and 1")
    if not 0.0 <= missing_click_ratio <= 1.0:
        raise ValueError("missing_click_ratio must be between 0 and 1")

    chosen_specs = FAMILY_SPECS[:families]
    docs_by_family: dict[str, list[dict[str, Any]]] = {}
    specs_by_family: dict[str, dict[str, Any]] = {}
    all_docs = []
    family_truth = []
    for family_index, spec in enumerate(chosen_specs):
        normalized = normalize_query(spec["query"])
        family_id = family_key(
            spec["source_lang"], spec["target_lang"], normalized
        )
        specs_by_family[family_id] = spec
        docs = [
            _document_record(family_index, family_id, spec, item_index)
            for item_index in range(documents_per_family)
        ]
        docs_by_family[family_id] = docs
        all_docs.extend(docs)
        family_truth.append(
            {
                "family_id": family_id,
                "query": spec["query"],
                "query_normalized": normalized,
                "source_lang": spec["source_lang"],
                "target_lang": spec["target_lang"],
                "documents": [
                    {
                        "document_id": doc["document_id"],
                        "relevance": doc["judgments"][0]["relevance"],
                    }
                    for doc in docs
                ],
            }
        )

    sessions = []
    for family_id, docs in docs_by_family.items():
        spec = specs_by_family[family_id]
        for session_index in range(sessions_per_family):
            random_exposure = bool(rng.random() < random_exposure_ratio)
            sessions.append(
                _session_record(
                    rng=rng,
                    family_id=family_id,
                    spec=spec,
                    docs=docs,
                    session_index=session_index,
                    random_exposure=random_exposure,
                    missing_click_ratio=missing_click_ratio,
                )
            )

    probes = _swap_probes(
        rng, docs_by_family, specs_by_family, swap_probes_per_side
    )

    random_records = [
        _flat_exposure(session, item)
        for session in sessions
        if session["is_random_exposure"]
        for item in session["items"]
    ]
    all_records = [
        _flat_exposure(session, item)
        for session in sessions
        for item in session["items"]
    ]

    mean_normalized_relevance = float(
        np.mean([grade / 3.0 for grade in RELEVANCE_GRADES[:documents_per_family]])
    )
    bucket_truth = []
    edges = [0, 2, 5, 10, math.inf]
    for low, high in zip(edges[:-1], edges[1:]):
        positions = [
            position
            for position in range(1, documents_per_family + 1)
            if position > low and position <= high
        ]
        if not positions:
            continue
        expected_click_rate = float(
            np.mean(
                [
                    TRUE_POSITION_PROPENSITY[position - 1]
                    * mean_normalized_relevance
                    for position in positions
                ]
            )
        )
        bucket_truth.append(
            {
                "position_min": positions[0],
                "position_max": positions[-1],
                "base_position_propensity": float(
                    np.mean(
                        [
                            TRUE_POSITION_PROPENSITY[position - 1]
                            for position in positions
                        ]
                    )
                ),
                "expected_random_click_rate": expected_click_rate,
            }
        )
    reference_click_rate = bucket_truth[0]["expected_random_click_rate"]
    for bucket in bucket_truth:
        bucket["expected_relative_propensity"] = (
            bucket["expected_random_click_rate"] / reference_click_rate
            if reference_click_rate > 0
            else None
        )

    ground_truth = {
        "seed": seed,
        "parameters": {
            "families": families,
            "documents_per_family": documents_per_family,
            "sessions_per_family": sessions_per_family,
            "random_exposure_ratio": random_exposure_ratio,
            "missing_click_ratio": missing_click_ratio,
        },
        "truth_note": (
            "true_position_propensity is the planted examination-style factor; "
            "expected_random_click_rate additionally includes the candidate "
            "family's mean normalized relevance. expected_relative_propensity "
            "divides the bucket rate by the first bucket's rate and is the "
            "identifiable quantity estimated by CTR-only propensity analysis."
        ),
        "position_propensity": [
            {"position": index + 1, "propensity": value}
            for index, value in enumerate(
                TRUE_POSITION_PROPENSITY[:documents_per_family]
            )
        ],
        "bucket_truth": bucket_truth,
        "families": family_truth,
        "random_exposure_count": len(random_records),
        "all_exposure_count": len(all_records),
    }

    write_jsonl(out / "documents.jsonl", all_docs)
    write_jsonl(out / "sessions.jsonl", sessions)
    write_jsonl(out / "random_exposures.jsonl", random_records)
    write_jsonl(out / "exposures.jsonl", all_records)
    write_jsonl(out / "swap_probes.jsonl", probes)
    write_json(out / "ground_truth.json", ground_truth)
    write_json(
        out / "manifest.json",
        {
            "seed": seed,
            "files": {
                "documents": "documents.jsonl",
                "sessions": "sessions.jsonl",
                "random_exposures": "random_exposures.jsonl",
                "exposures": "exposures.jsonl",
                "swap_probes": "swap_probes.jsonl",
                "ground_truth": "ground_truth.json",
            },
            "generator": "rank_workbench.generator.v1",
        },
    )
    return ground_truth
