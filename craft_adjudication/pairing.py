"""Within-process preference pairing built on accepted candidates."""

from __future__ import annotations


def pair_group(process_id: str, judgments: list[dict]) -> dict:
    accepted = [item for item in judgments if item["decision"] == "ACCEPT"]
    rejected = [item for item in judgments if item["decision"] == "REJECT"]
    base = {
        "process_id": process_id,
        "accepted_candidate_ids": [item["candidate_id"] for item in accepted],
        "rejected_candidate_ids": [item["candidate_id"] for item in rejected],
    }

    if not accepted:
        base.update(
            {
                "pairable": False,
                "marker": "UNPAIRABLE_ALL_REJECTED",
                "reason": "组内候选全部拒绝，禁止跨组借候选配对",
                "pairs": [],
            }
        )
        return base

    if len(accepted) == 1:
        only = accepted[0]
        base.update(
            {
                "pairable": False,
                "marker": "UNPAIRABLE_SINGLE_ACCEPTED",
                "reason": "组内仅一个接受候选，无可信落选对象",
                "pairs": [],
                "single_accepted": {
                    "candidate_id": only["candidate_id"],
                    "adapter_id": only["adapter_id"],
                    "evidence": {
                        "term_coverage": only["term_evidence"]["term_coverage"],
                        "step_completeness": only["step_evidence"][
                            "step_completeness"
                        ],
                        "score": only["score"]["value"],
                    },
                },
            }
        )
        return base

    ranked = sorted(
        accepted,
        key=lambda item: (-item["score"]["value"], item["candidate_id"]),
    )
    pairs: list[dict] = []
    for winner_index in range(len(ranked) - 1):
        winner = ranked[winner_index]
        for loser_index in range(winner_index + 1, len(ranked)):
            loser = ranked[loser_index]
            if winner["score"]["value"] <= loser["score"]["value"]:
                continue
            pairs.append(
                {
                    "process_id": process_id,
                    "winner_candidate_id": winner["candidate_id"],
                    "winner_adapter_id": winner["adapter_id"],
                    "loser_candidate_id": loser["candidate_id"],
                    "loser_adapter_id": loser["adapter_id"],
                    "winning_basis": {
                        "winner_score": winner["score"]["value"],
                        "loser_score": loser["score"]["value"],
                        "score_gap": round(
                            winner["score"]["value"] - loser["score"]["value"],
                            4,
                        ),
                        "winner_term_coverage": winner["term_evidence"][
                            "term_coverage"
                        ],
                        "loser_term_coverage": loser["term_evidence"][
                            "term_coverage"
                        ],
                        "winner_step_completeness": winner["step_evidence"][
                            "step_completeness"
                        ],
                        "loser_step_completeness": loser["step_evidence"][
                            "step_completeness"
                        ],
                        "winner_divergence": winner["divergence"],
                        "loser_divergence": loser["divergence"],
                        "trace": {
                            "process_id": process_id,
                            "winner_adapter": winner["adapter_id"],
                            "loser_adapter": loser["adapter_id"],
                        },
                    },
                }
            )

    base.update(
        {
            "pairable": True,
            "marker": "PAIRED",
            "reason": "同组接受候选按复合分严格排序配对",
            "pairs": pairs,
        }
    )
    return base


def build_preference_pairs(judgments: list[dict]) -> list[dict]:
    groups: dict[str, list[dict]] = {}
    for judgment in judgments:
        groups.setdefault(judgment["process_id"], []).append(judgment)
    return [
        pair_group(process_id, groups[process_id])
        for process_id in sorted(groups)
    ]
