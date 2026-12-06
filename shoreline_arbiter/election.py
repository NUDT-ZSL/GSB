"""Primary appointment arbitration for each shard."""

from __future__ import annotations

from typing import Any

from .availability import AvailabilityTimeline, election_support_at
from .util import as_int, canonical_json, first_value, sha256_text


def _candidate_id(raw: dict[str, Any]) -> str:
    value = first_value(
        raw, "candidate_id", "candidate", "primary_id", "replica_id", "replica", default=""
    )
    return str(value or "").strip()


def _candidate_supporters(raw: dict[str, Any]) -> list[str]:
    supporters = first_value(
        raw, "supporters", "votes", "support", "acknowledged_by", default=[]
    )
    if isinstance(supporters, (str, int)):
        supporters = [supporters]
    if isinstance(supporters, dict):
        supporters = list(supporters)
    return sorted({str(item) for item in (supporters or [])})


def _candidate_commit_seq(raw: dict[str, Any]) -> int:
    return as_int(
        first_value(raw, "commit_seq", "commit_index", "sequence", "seq", default=0),
        0,
    ) or 0


def negotiate_primaries(
    shard_specs: dict[str, dict[str, Any]],
    events: list[dict[str, Any]],
    timeline: AvailabilityTimeline,
) -> dict[str, Any]:
    """Resolve at most one primary per term and one current primary per shard."""

    shard_results: dict[str, Any] = {}
    all_appointments: list[dict[str, Any]] = []
    all_denied: list[dict[str, Any]] = []

    for shard_id, spec in sorted(shard_specs.items()):
        candidates: list[dict[str, Any]] = []
        for event in events:
            if event["kind"] != "election":
                continue
            if event.get("shard_id") not in (None, shard_id):
                continue
            for raw in event["candidates"]:
                candidate_shard = str(raw.get("shard_id") or event.get("shard_id") or "")
                if candidate_shard and candidate_shard != shard_id:
                    continue
                candidate_id = _candidate_id(raw)
                term = as_int(
                    first_value(raw, "term", "term_token", "term_id", default=None), None
                )
                supporters = _candidate_supporters(raw)
                tick = as_int(
                    first_value(
                        raw,
                        "event_index",
                        "logical_time",
                        "tick",
                        default=event["event_index"],
                    ),
                    event["event_index"],
                )
                event_order = int(raw.get("_input_index", event["_input_index"]))
                candidate = {
                    "candidate_id": candidate_id,
                    "term": term,
                    "commit_seq": _candidate_commit_seq(raw),
                    "supporters_declared": supporters,
                    "event_index": tick,
                    "event_order": event_order,
                    "raw": raw,
                }
                candidates.append(candidate)

        if not candidates:
            shard_results[shard_id] = {
                "shard_id": shard_id,
                "replicas": spec["replicas"],
                "quorum": spec["quorum"],
                "appointments": [],
                "current_primary": None,
                "denied_candidates": [],
                "status": "NO_ELECTION_EVIDENCE",
            }
            continue

        candidates.sort(
            key=lambda item: (
                item["event_index"],
                item["event_order"],
                item["term"] if item["term"] is not None else -1,
                item["candidate_id"],
            )
        )

        evaluated: list[dict[str, Any]] = []
        invalid_candidates: list[dict[str, Any]] = []
        for candidate in candidates:
            ignored_supporters: list[str] = []
            valid_supporters: list[str] = []
            if not candidate["candidate_id"] or candidate["candidate_id"] not in spec["replicas"]:
                candidate["_denied_reason"] = "CANDIDATE_NOT_IN_SHARD"
            if candidate["term"] is None or candidate["term"] < 1:
                candidate["_denied_reason"] = "INVALID_TERM_TOKEN"
            for supporter in candidate["supporters_declared"]:
                if supporter in spec["replicas"]:
                    valid_supporters.append(supporter)
                else:
                    ignored_supporters.append(supporter)
            supporters = valid_supporters
            if candidate["candidate_id"] not in supporters:
                supporters = sorted(set(supporters) | {candidate["candidate_id"]})
            healthy, excluded = election_support_at(
                timeline,
                shard_id,
                candidate["candidate_id"],
                supporters,
                candidate["event_index"],
                candidate["event_order"],
            )
            candidate["supporters_effective"] = healthy
            candidate["supporters_excluded"] = excluded
            candidate["supporters_ignored_nonmembers"] = sorted(ignored_supporters)
            candidate["has_quorum"] = len(healthy) >= spec["quorum"]
            candidate["quorum_delta"] = len(healthy) - spec["quorum"]
            if candidate.get("_denied_reason"):
                invalid_candidates.append(candidate)
            else:
                evaluated.append(candidate)

        terms: dict[int, list[dict[str, Any]]] = {}
        for candidate in evaluated:
            if candidate.get("_denied_reason"):
                continue
            terms.setdefault(candidate["term"], []).append(candidate)

        appointments: list[dict[str, Any]] = []
        denied: list[dict[str, Any]] = []
        highest_observed_term = 0
        last_appointed_term = 0
        primary_by_term: dict[int, str] = {}

        for candidate in invalid_candidates:
            denied.append(
                {
                    **{k: v for k, v in candidate.items() if k != "raw"},
                    "denied_reason": candidate.get("_denied_reason", "INVALID_CANDIDATE"),
                }
            )

        for term, group in sorted(
            terms.items(),
            key=lambda item: (
                min(candidate["event_index"] for candidate in item[1]),
                item[0],
            ),
        ):
            if term < highest_observed_term:
                for candidate in group:
                    candidate["_denied_reason"] = "TERM_TOKEN_REGRESSION"
                    denied.append(
                        {
                            **{k: v for k, v in candidate.items() if k != "raw"},
                            "denied_reason": "TERM_TOKEN_REGRESSION",
                        }
                    )
                continue
            highest_observed_term = max(highest_observed_term, term)

            if term <= last_appointed_term:
                for candidate in group:
                    denied.append(
                        {
                            **{k: v for k, v in candidate.items() if k != "raw"},
                            "denied_reason": "TERM_NOT_STRICTLY_INCREASING",
                        }
                    )
                continue

            eligible = [candidate for candidate in group if candidate["quorum_delta"] >= 0]
            if not eligible:
                for candidate in group:
                    denied.append(
                        {
                            **{k: v for k, v in candidate.items() if k != "raw"},
                            "denied_reason": "QUORUM_NOT_MET",
                        }
                    )
                continue

            winner = sorted(
                eligible,
                key=lambda candidate: (
                    -candidate["commit_seq"],
                    candidate["candidate_id"],
                ),
            )[0]
            same_term_tie = len(group) > 1
            exact_sort_tie = any(
                candidate["commit_seq"] == winner["commit_seq"]
                for candidate in group
                if candidate is not winner
            )
            tie_reason = None
            if same_term_tie:
                tie_reason = (
                    "SAME_TERM_SAME_COMMIT_SEQ_REPLICA_ID_TIEBREAK"
                    if exact_sort_tie
                    else "SAME_TERM_COMPETING_PRIMARY_COMMIT_SEQ_ORDER"
                )

            appointment = {
                "shard_id": shard_id,
                "term": term,
                "primary_id": winner["candidate_id"],
                "commit_seq": winner["commit_seq"],
                "event_index": winner["event_index"],
                "supporters": winner["supporters_effective"],
                "supporters_excluded": winner["supporters_excluded"],
                "supporters_ignored_nonmembers": winner[
                    "supporters_ignored_nonmembers"
                ],
                "quorum": spec["quorum"],
                "replica_count": spec["replica_count"],
                "same_term_candidates": [
                    {
                        "candidate_id": candidate["candidate_id"],
                        "term": term,
                        "commit_seq": candidate["commit_seq"],
                        "supporters": candidate["supporters_effective"],
                        "has_quorum": candidate["quorum_delta"] >= 0,
                    }
                    for candidate in group
                ],
                "tie_reason": tie_reason,
                "tie_break_rule": (
                    "HIGHER_COMMIT_SEQ_THEN_LEXICOGRAPHICALLY_SMALLER_REPLICA_ID"
                    if same_term_tie
                    else "SOLE_QUORUM_CANDIDATE"
                ),
            }
            appointments.append(appointment)
            primary_by_term[term] = winner["candidate_id"]
            last_appointed_term = term

            for candidate in group:
                if candidate is winner:
                    continue
                reason = "SAME_TERM_TIE_BROKEN"
                if candidate["quorum_delta"] < 0:
                    reason = "QUORUM_NOT_MET"
                denied.append(
                    {
                        **{k: v for k, v in candidate.items() if k != "raw"},
                        "denied_reason": reason,
                        "term_delta": term - candidate["term"],
                        "commit_seq_delta": winner["commit_seq"] - candidate["commit_seq"],
                    }
                )

        current = appointments[-1] if appointments else None
        final_term = current["term"] if current else 0
        for item in denied:
            item.setdefault("term_delta", final_term - (item.get("term") or 0))

        shard_result = {
            "shard_id": shard_id,
            "replicas": spec["replicas"],
            "quorum": spec["quorum"],
            "appointments": appointments,
            "current_primary": current,
            "primary_by_term": primary_by_term,
            "denied_candidates": denied,
            "status": "APPOINTED" if current else "NO_LEGAL_PRIMARY",
        }
        shard_results[shard_id] = shard_result
        all_appointments.extend(
            {**appointment, "shard_id": shard_id} for appointment in appointments
        )
        all_denied.extend({**item, "shard_id": shard_id} for item in denied)

    return {
        "shards": shard_results,
        "appointments": all_appointments,
        "denied_candidates": all_denied,
    }


def appointment_version_id(
    input_fingerprint: str,
    appointment: dict[str, Any],
    baseline_version_ids: dict[str, str] | None = None,
) -> str:
    identity = {
        "input_fingerprint": input_fingerprint,
        "shard_id": appointment["shard_id"],
        "term": appointment["term"],
        "primary_id": appointment["primary_id"],
        "commit_seq": appointment["commit_seq"],
        "baseline_version_ids": baseline_version_ids or {},
    }
    return "appt-" + sha256_text(canonical_json(identity))[:28]
