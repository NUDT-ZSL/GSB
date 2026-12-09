from __future__ import annotations

from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from .io_utils import read_json, read_jsonl, write_jsonl


ADMITTED = "admitted"
DUPLICATE_SUPPRESSED = "duplicate_delivery_suppressed"
CANCELED_STEP_EXCLUDED = "canceled_step_excluded"
CANCELED_DELIVERY_REVOKED = "canceled_delivery_revoked"
CANCEL_RECORDED = "cancel_recorded"
SUPERSEDED_DELIVERY = "superseded_delivery"


def _event_sort_key(event: dict[str, Any]) -> tuple[int, str]:
    return (int(event.get("arrival_seq") or 0), str(event["event_id"]))


def resolve_events(events: list[dict[str, Any]]) -> dict[str, Any]:
    ordered = sorted(events, key=_event_sort_key)
    cancel_step_events = [event for event in ordered if event.get("op") == "cancel_step"]
    cancel_delivery_events = [event for event in ordered if event.get("op") == "cancel_delivery"]

    step_cancels_by_target: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for event in cancel_step_events:
        target = event.get("target_step_id") or event.get("step_id")
        if target:
            step_cancels_by_target[str(target)].append(event)

    canceled_groups = {
        str(event.get("target_delivery_group_id"))
        for event in cancel_delivery_events
        if event.get("target_delivery_group_id")
    }
    cancel_event_ids = {str(event["event_id"]) for event in cancel_step_events + cancel_delivery_events}

    delivery_events = [
        event
        for event in ordered
        if event.get("op") in {"upsert", "retransmit", "duplicate_delivery"} and event.get("delivery_token")
    ]
    events_by_token: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for event in delivery_events:
        events_by_token[str(event["delivery_token"])].append(event)

    earliest_by_token: dict[str, dict[str, Any]] = {}
    duplicate_event_ids: set[str] = set()
    duplicate_events_by_token: dict[str, list[str]] = {}
    for token, token_events in events_by_token.items():
        token_events.sort(key=_event_sort_key)
        earliest_by_token[token] = token_events[0]
        duplicate_events_by_token[token] = [event["event_id"] for event in token_events[1:]]
        for event in token_events[1:]:
            duplicate_event_ids.add(str(event["event_id"]))

    revoked_tokens: dict[str, str] = {}
    for token, event in earliest_by_token.items():
        group_id = event.get("delivery_group_id")
        if group_id and str(group_id) in canceled_groups:
            cancel_event = next(
                (
                    cancel
                    for cancel in cancel_delivery_events
                    if str(cancel.get("target_delivery_group_id")) == str(group_id)
                ),
                None,
            )
            revoked_tokens[token] = str(cancel_event["event_id"]) if cancel_event else "cancel_delivery"

    reissue_cancel_ids_by_step: dict[str, set[str]] = defaultdict(set)
    for token, event in earliest_by_token.items():
        retransmission_of = event.get("retransmission_of")
        if retransmission_of and str(retransmission_of) in cancel_event_ids:
            step_id = str(event["step_id"])
            reissue_cancel_ids_by_step[step_id].add(str(retransmission_of))

    excluded_step_ids: set[str] = set()
    for step_id, cancels in step_cancels_by_target.items():
        active_cancel_ids = {str(cancel["event_id"]) for cancel in cancels}
        reissue_ids = reissue_cancel_ids_by_step.get(step_id, set())
        if not active_cancel_ids.intersection(reissue_ids):
            excluded_step_ids.add(step_id)

    candidates_by_step: dict[str, list[dict[str, Any]]] = defaultdict(list)
    token_resolution: dict[str, str] = {}
    token_reason: dict[str, str] = {}
    for token, event in earliest_by_token.items():
        step_id = str(event["step_id"])
        if token in revoked_tokens:
            token_resolution[token] = CANCELED_DELIVERY_REVOKED
            token_reason[token] = f"delivery_group_cancel:{revoked_tokens[token]}"
            continue
        if step_id in excluded_step_ids:
            token_resolution[token] = CANCELED_STEP_EXCLUDED
            token_reason[token] = "step_cancel_without_authorized_retransmission"
            continue
        token_resolution[token] = "active_delivery"
        candidates_by_step[step_id].append(event)

    selected_by_step: dict[str, dict[str, Any]] = {}
    for step_id, candidates in candidates_by_step.items():
        selected = max(
            candidates,
            key=lambda event: (
                1 if event.get("op") == "retransmit" and event.get("retransmission_of") else 0,
                int(event.get("arrival_seq") or 0),
                str(event["event_id"]),
            ),
        )
        selected_by_step[step_id] = selected

    selected_event_ids = {str(event["event_id"]) for event in selected_by_step.values()}
    admitted: list[dict[str, Any]] = []
    for processing_seq, step_id in enumerate(
        sorted(selected_by_step, key=lambda sid: _event_sort_key(selected_by_step[sid]))
    ):
        event = selected_by_step[step_id]
        payload = dict(event["payload"])
        token = str(event["delivery_token"])
        step_cancel_ids = [str(cancel["event_id"]) for cancel in step_cancels_by_target.get(step_id, [])]
        admission = {
            "processing_seq": processing_seq,
            "admission_event_id": str(event["event_id"]),
            "arrival_seq": int(event.get("arrival_seq") or 0),
            "block_id": event.get("block_id"),
            "block_seq": event.get("block_seq"),
            "delivery_token": token,
            "delivery_generation": event.get("delivery_generation"),
            "quota_token": (event.get("quota") or {}).get("quota_token"),
            "credential_sha256": (event.get("quota") or {}).get("credential_sha256"),
            "quota_epoch": (event.get("quota") or {}).get("quota_epoch"),
            "quota_limit": (event.get("quota") or {}).get("quota_limit"),
            "retransmission_of": event.get("retransmission_of"),
            "cancel_event_ids": step_cancel_ids,
            "duplicate_event_ids": duplicate_events_by_token.get(token, []),
            "affected_cancel_event_id": revoked_tokens.get(token),
            "resolution_reason": (
                "post_cancel_retransmission_admitted"
                if event.get("retransmission_of")
                else "first_active_delivery_admitted"
            ),
        }
        payload["admission"] = admission
        admitted.append(payload)

    attribution_rows: list[dict[str, Any]] = []
    for event in ordered:
        event_id = str(event["event_id"])
        token = event.get("delivery_token")
        row: dict[str, Any] = {
            "event_id": event_id,
            "arrival_seq": event.get("arrival_seq"),
            "block_id": event.get("block_id"),
            "block_seq": event.get("block_seq"),
            "op": event.get("op"),
            "step_id": event.get("step_id") or "",
            "experiment_id": event.get("experiment_id") or "",
            "delivery_token": token,
            "quota_token": (event.get("quota") or {}).get("quota_token") if event.get("quota") else None,
            "target_step_id": event.get("target_step_id"),
            "target_delivery_group_id": event.get("target_delivery_group_id"),
            "cancel_event_id": event.get("cancel_event_id"),
            "duplicate_of": event.get("duplicate_of"),
            "retransmission_of": event.get("retransmission_of"),
            "resolution": "",
            "reason": "",
            "canonical_step_id": None,
            "canonical_event_id": None,
        }
        if event.get("op") in {"cancel_step", "cancel_delivery"}:
            row["resolution"] = CANCEL_RECORDED
            row["reason"] = f"cancel:{event.get('cancel_reason', event.get('op'))}"
        elif event_id in duplicate_event_ids:
            row["resolution"] = DUPLICATE_SUPPRESSED
            row["reason"] = f"same_delivery_token_as:{earliest_by_token[str(token)]['event_id']}"
        elif token and str(token) in token_resolution:
            resolution = token_resolution[str(token)]
            row["resolution"] = resolution
            row["reason"] = token_reason.get(str(token), resolution)
            if event_id in selected_event_ids:
                row["canonical_step_id"] = str(event["step_id"])
                row["canonical_event_id"] = event_id
        attribution_rows.append(row)

    quota_ledger: list[dict[str, Any]] = []
    for token, event in earliest_by_token.items():
        quota = event.get("quota") or {}
        resolution = token_resolution.get(token, "active_delivery")
        selected_event = selected_by_step.get(str(event["step_id"]))
        consumed = bool(selected_event and str(selected_event["event_id"]) == str(event["event_id"]))
        if resolution == CANCELED_DELIVERY_REVOKED:
            status = "revoked_by_delivery_cancel"
        elif resolution == CANCELED_STEP_EXCLUDED:
            status = "canceled_step_not_consumed"
        elif consumed:
            status = "consumed_once"
        else:
            status = "not_selected_version"
        quota_ledger.append(
            {
                "quota_token": quota.get("quota_token"),
                "credential_sha256": quota.get("credential_sha256"),
                "quota_epoch": quota.get("quota_epoch"),
                "quota_limit": quota.get("quota_limit", 1),
                "delivery_token": token,
                "step_id": event.get("step_id"),
                "experiment_id": event.get("experiment_id"),
                "delivery_group_id": event.get("delivery_group_id"),
                "recovery_group_id": event.get("recovery_group_id"),
                "retransmission_of": event.get("retransmission_of"),
                "cancel_event_id": event.get("retransmission_of") or revoked_tokens.get(token),
                "evidence_event_ids": [item["event_id"] for item in events_by_token[token]],
                "resolution": resolution,
                "consumed": consumed,
                "status": status,
            }
        )

    counts = Counter(row["resolution"] for row in attribution_rows)
    return {
        "events": ordered,
        "admitted": admitted,
        "attribution": attribution_rows,
        "quota_ledger": quota_ledger,
        "counts": dict(counts),
        "excluded_step_ids": sorted(excluded_step_ids),
        "selected_event_ids": sorted(selected_event_ids),
        "duplicate_event_ids": sorted(duplicate_event_ids),
        "revoked_tokens": revoked_tokens,
    }


def load_corpus(corpus_dir: str | Path) -> dict[str, Any]:
    root = Path(corpus_dir)
    manifest = read_json(root / "corpus_manifest.json")
    events = read_jsonl(root / "arrival_events.jsonl")
    resolved = resolve_events(events)
    return {"root": root, "manifest": manifest, **resolved}


def write_attribution_artifacts(corpus_dir: str | Path, resolved: dict[str, Any]) -> None:
    root = Path(corpus_dir)
    write_jsonl(root / "attribution_table.resolved.jsonl", resolved["attribution"])
    write_jsonl(root / "quota_ledger.resolved.jsonl", resolved["quota_ledger"])


def query_attribution(
    resolved: dict[str, Any],
    *,
    step_id: str | None = None,
    experiment_id: str | None = None,
    quota_token: str | None = None,
) -> dict[str, Any]:
    rows = resolved["attribution"]
    if step_id:
        rows = [row for row in rows if row["step_id"] == step_id or row["canonical_step_id"] == step_id]
    if experiment_id:
        rows = [row for row in rows if row["experiment_id"] == experiment_id]
    quotas = resolved["quota_ledger"]
    if step_id:
        quotas = [row for row in quotas if row["step_id"] == step_id]
    if experiment_id:
        quotas = [row for row in quotas if row["experiment_id"] == experiment_id]
    if quota_token:
        rows = [row for row in rows if row["quota_token"] == quota_token]
        quotas = [row for row in quotas if row["quota_token"] == quota_token]
    return {"attribution": rows, "quota_credentials": quotas}
