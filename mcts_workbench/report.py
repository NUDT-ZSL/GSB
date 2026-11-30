"""Evaluation report construction and JSON export."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .analysis import analyze_review_batch
from .models import GameSpec


def game_fingerprint(game: GameSpec) -> str:
    material = json.dumps(
        game.to_public_dict(),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def build_report(
    game: GameSpec,
    result: dict[str, Any],
    *,
    review_analysis: dict[str, Any] | None = None,
    generated_at: str | None = None,
) -> dict[str, Any]:
    timestamp = generated_at or datetime.now(timezone.utc).isoformat()
    ranking = result["ranking"]
    report = {
        "schema_version": 1,
        "report_type": "mcts_review_evaluation",
        "generated_at_utc": timestamp,
        "game": {
            "game_id": game.game_id,
            "title": game.title,
            "source_path": game.source_path,
            "fingerprint_sha256": game_fingerprint(game),
            "candidate_count": len(game.candidates),
        },
        "search_parameters": result["config"],
        "recommendation": {
            "move": ranking[0]["move"] if ranking else None,
            "node_id": ranking[0]["node_id"] if ranking else None,
            "ranking": [
                {
                    "rank": item["rank"],
                    "move": item["move"],
                    "visits": item["visits"],
                    "win_rate": item["win_rate"],
                    "prior": item["prior"],
                    "composite_score": item["composite_score"],
                    "status": item["status"],
                }
                for item in ranking
            ],
            "evidence": result["recommendation_evidence"],
        },
        "main_variation": result["main_variation"],
        "key_branches": result["key_branches"],
        "budget_ledger": result["ledger"],
        "search_summary": result["summary"],
        "review_analysis": review_analysis,
        "reproducibility": {
            "seed": result["config"]["seed"],
            "tie_rule": result["config"]["tie_rule"],
            "rollout_formula": (
                "base_evaluation + rollout_noise * (2*u - 1)，u 由 "
                "BLAKE2b(seed|node_id|eval_index|base_evaluation) 派生 PCG64"
            ),
            "ranking_rule": (
                "有访问优先；再按访问次数降序、胜率降序、综合评分降序、"
                "先验降序、根输入序号升序"
            ),
        },
    }
    return report


def write_json(path: str | Path, payload: dict[str, Any]) -> Path:
    file_path = Path(path)
    file_path.parent.mkdir(parents=True, exist_ok=True)
    file_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return file_path


def build_full_report(
    game: GameSpec,
    result: dict[str, Any],
    *,
    repeats: int = 3,
    budgets: list[int] | None = None,
    refine: bool = False,
) -> dict[str, Any]:
    analysis = analyze_review_batch(
        game,
        result_config(result),
        repeats=repeats,
        budgets=budgets,
        refine=refine,
    )
    return build_report(game, result, review_analysis=analysis)


def result_config(result: dict[str, Any]):
    from .engine import SearchConfig

    raw = result["config"]
    return SearchConfig(
        budget=raw["budget"],
        max_children=raw["max_children"],
        seed=raw["seed"],
        c_puct=raw["c_puct"],
        rollout_noise=raw["rollout_noise"],
        tie_tolerance=raw["tie_tolerance"],
    )
