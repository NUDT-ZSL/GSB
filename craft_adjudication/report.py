"""Adapter/process statistics and merge-admission verdict report."""

from __future__ import annotations

from collections import Counter, defaultdict

ACCEPT_RATE_FLOOR = 0.6
PAIR_BASIS_FLOOR = 1


def _reason_distribution(judgments: list[dict]) -> dict:
    counter: Counter[str] = Counter()
    for judgment in judgments:
        for reason in judgment["reject_reasons"]:
            counter[reason["reason_code"]] += 1
    return dict(sorted(counter.items()))


def _pair_wins(pair_groups: list[dict]) -> dict[str, int]:
    wins: Counter[str] = Counter()
    for group in pair_groups:
        for pair in group["pairs"]:
            wins[pair["winner_adapter_id"]] += 1
    return dict(wins)


def _pair_losses(pair_groups: list[dict]) -> dict[str, int]:
    losses: Counter[str] = Counter()
    for group in pair_groups:
        for pair in group["pairs"]:
            losses[pair["loser_adapter_id"]] += 1
    return dict(losses)


def _review_entries(judgments: list[dict]) -> list[dict]:
    entries = []
    for judgment in judgments:
        if judgment["decision"] != "REJECT":
            continue
        entries.append(
            {
                "process_id": judgment["process_id"],
                "candidate_id": judgment["candidate_id"],
                "adapter_id": judgment["adapter_id"],
                "reject_reason_codes": [
                    reason["reason_code"] for reason in judgment["reject_reasons"]
                ],
                "evidence_locations": [
                    evidence
                    for reason in judgment["reject_reasons"]
                    for evidence in reason["evidence"]
                ],
            }
        )
    return sorted(entries, key=lambda item: item["candidate_id"])


def build_report(
    judgments: list[dict],
    pair_groups: list[dict],
    pending: list[dict],
) -> dict:
    by_adapter: dict[str, list[dict]] = defaultdict(list)
    by_process: dict[str, list[dict]] = defaultdict(list)
    for judgment in judgments:
        by_adapter[judgment["adapter_id"]].append(judgment)
        by_process[judgment["process_id"]].append(judgment)

    pair_wins = _pair_wins(pair_groups)
    pair_losses = _pair_losses(pair_groups)
    review_entries = _review_entries(judgments)
    review_by_adapter: dict[str, list[dict]] = defaultdict(list)
    for entry in review_entries:
        review_by_adapter[entry["adapter_id"]].append(entry)

    adapter_stats = {}
    for adapter_id in sorted(by_adapter):
        items = by_adapter[adapter_id]
        accepted = [item for item in items if item["decision"] == "ACCEPT"]
        acceptance_rate = round(len(accepted) / len(items), 4)
        wins = pair_wins.get(adapter_id, 0)
        admission = (
            acceptance_rate >= ACCEPT_RATE_FLOOR and wins >= PAIR_BASIS_FLOOR
        )
        adapter_stats[adapter_id] = {
            "adapter_id": adapter_id,
            "candidate_total": len(items),
            "accepted_total": len(accepted),
            "rejected_total": len(items) - len(accepted),
            "acceptance_rate": acceptance_rate,
            "reject_reason_distribution": _reason_distribution(items),
            "pair_wins": wins,
            "pair_losses": pair_losses.get(adapter_id, 0),
            "pair_basis_sufficient": wins >= PAIR_BASIS_FLOOR,
            "merge_verdict": "ALLOW_MERGE" if admission else "HOLD_FOR_REVIEW",
            "verdict_reason": (
                "接受率与配对依据均达到准入线"
                if admission
                else "接受率低于0.6或配对胜出依据不足，暂不合并"
            ),
            "manual_review": review_by_adapter.get(adapter_id, []),
        }

    process_stats = {}
    for process_id in sorted(by_process):
        items = by_process[process_id]
        accepted = [item for item in items if item["decision"] == "ACCEPT"]
        group = next(
            group for group in pair_groups if group["process_id"] == process_id
        )
        accepted_count = len(group["accepted_candidate_ids"])
        eligible_pairs = (
            accepted_count * (accepted_count - 1) / 2
            if accepted_count >= 2
            else 0
        )
        process_stats[process_id] = {
            "process_id": process_id,
            "domain": items[0]["domain"],
            "domain_label": items[0]["domain_label"],
            "candidate_total": len(items),
            "accepted_total": len(accepted),
            "acceptance_rate": round(len(accepted) / len(items), 4),
            "reject_reason_distribution": _reason_distribution(items),
            "preference_pair_count": len(group["pairs"]),
            "pair_success_rate": round(
                len(group["pairs"]) / eligible_pairs, 4
            ) if eligible_pairs else 0.0,
            "pair_marker": group["marker"],
            "pair_marker_reason": group["reason"],
        }

    held_adapters = [
        {
            "adapter_id": adapter_id,
            "verdict_reason": stats["verdict_reason"],
            "acceptance_rate": stats["acceptance_rate"],
            "pair_wins": stats["pair_wins"],
            "manual_review": stats["manual_review"],
        }
        for adapter_id, stats in sorted(adapter_stats.items())
        if stats["merge_verdict"] == "HOLD_FOR_REVIEW"
    ]

    paired_groups = [group for group in pair_groups if group["pairable"]]
    group_pair_rate = (
        round(len(paired_groups) / len(pair_groups), 4) if pair_groups else 0.0
    )
    total_eligible_pairs = sum(
        len(group["accepted_candidate_ids"])
        * (len(group["accepted_candidate_ids"]) - 1)
        / 2
        for group in pair_groups
    )
    total_emitted_pairs = sum(len(group["pairs"]) for group in pair_groups)
    candidate_pair_rate = (
        round(total_emitted_pairs / total_eligible_pairs, 4)
        if total_eligible_pairs
        else 0.0
    )

    return {
        "thresholds": {
            "accept_rate_floor": ACCEPT_RATE_FLOOR,
            "pair_basis_floor": PAIR_BASIS_FLOOR,
        },
        "overall": {
            "process_group_total": len(pair_groups),
            "pairable_group_total": len(paired_groups),
            "group_pairing_success_rate": group_pair_rate,
            "candidate_pairing_success_rate": candidate_pair_rate,
            "candidate_judged_total": len(judgments),
            "candidate_accepted_total": sum(
                1 for item in judgments if item["decision"] == "ACCEPT"
            ),
            "candidate_rejected_total": sum(
                1 for item in judgments if item["decision"] == "REJECT"
            ),
            "pending_total": len(pending),
        },
        "adapter_stats": adapter_stats,
        "process_stats": process_stats,
        "held_adapters": held_adapters,
        "pending_backlog": pending,
    }
