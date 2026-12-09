from __future__ import annotations

import random
from dataclasses import asdict
from pathlib import Path
from typing import Any

from .config import PROFILES, CorpusProfile
from .io_utils import canonical_json, sha256_text, write_json, write_jsonl


SCHEMA = "spacecraft-trial-step/v1"
ARRIVAL_SCHEMA = "spacecraft-arrival-event/v1"


def _round(value: float, digits: int = 6) -> float:
    return round(float(value), digits)


def _partition_lengths(rng: random.Random, total: int, fragment_count: int, force_short: bool) -> list[int]:
    fragment_count = max(1, min(fragment_count, total))
    if force_short:
        max_short_length = max(1, total - (fragment_count - 1))
        short_choices = [length for length in (1, 2) if length <= max_short_length] or [1]
        short_length = rng.choice(short_choices)
        remaining = total - short_length
        other_count = fragment_count - 1
        if other_count == 0:
            return [short_length]
        lengths = [short_length]
        cuts = sorted(rng.sample(range(1, remaining), other_count - 1)) if other_count > 1 else []
        start = 0
        for cut in cuts + [remaining]:
            lengths.append(cut - start)
            start = cut
        rng.shuffle(lengths)
        if not any(length <= 2 for length in lengths):
            lengths[0] = short_length
        return lengths

    cuts = sorted(rng.sample(range(1, total), fragment_count - 1)) if fragment_count > 1 else []
    lengths: list[int] = []
    start = 0
    for cut in cuts + [total]:
        lengths.append(cut - start)
        start = cut
    return lengths


def build_step(
    rng: random.Random,
    *,
    step_index: int,
    experiment_index: int,
    seq_len: int,
    fragment_lengths: list[int] | None = None,
    tags: list[str] | None = None,
    step_id: str | None = None,
    experiment_id: str | None = None,
) -> dict[str, Any]:
    exp_code = f"EXP-{experiment_index + 1:02d}"
    resolved_experiment = experiment_id or f"EXP-T{experiment_index + 1:02d}"
    resolved_step = step_id or f"STEP-T{experiment_index + 1:02d}-{step_index + 1:04d}"
    tag_list = list(tags or [])

    if fragment_lengths is None:
        high_padding = "high_padding" in tag_list
        short_fragment = "short_fragment" in tag_list
        if high_padding:
            valid_count = rng.choice((2, 3, 4)) if seq_len >= 12 else rng.choice((2, 3, 4, 5, 6))
            valid_count = min(valid_count, seq_len - 1)
            fragment_count = min(rng.randint(1, 3), max(1, valid_count))
        else:
            valid_count = rng.randint(max(4, seq_len // 2), seq_len)
            fragment_count = rng.randint(1, 3)
        lengths = _partition_lengths(rng, valid_count, fragment_count, short_fragment)
    else:
        lengths = list(fragment_lengths)
        valid_count = sum(lengths)

    if valid_count > seq_len:
        raise ValueError(f"fragment total {valid_count} exceeds seq_len {seq_len}")

    features: list[list[float]] = []
    position_labels: list[int] = []
    position_weights: list[float] = []
    mask: list[int] = [1] * valid_count + [0] * (seq_len - valid_count)
    fragments: list[dict[str, Any]] = []
    risk_values: list[float] = []
    position_cursor = 0

    for fragment_index, length in enumerate(lengths):
        fragment_id = f"FR-{resolved_step}-F{fragment_index + 1:02d}"
        start = position_cursor
        end = position_cursor + length
        fragments.append(
            {
                "fragment_id": fragment_id,
                "fragment_index": fragment_index,
                "start_position": start,
                "end_position": end,
                "length": length,
                "is_short": length <= 2,
            }
        )
        for offset in range(length):
            param_value = _round(rng.uniform(-1.0, 1.0))
            risk = _round(max(-1.0, min(1.0, 0.65 * param_value + 0.35 * rng.uniform(-1.0, 1.0))))
            quality = _round(rng.uniform(0.55, 1.0))
            fragment_signal = _round((fragment_index + 1) / max(1, len(lengths)) + rng.uniform(-0.04, 0.04))
            features.append([param_value, risk, quality, fragment_signal])
            label = int(risk > 0.0)
            position_labels.append(label)
            position_weights.append(_round(0.35 + 0.65 * quality))
            risk_values.append(risk)
        position_cursor = end

    while len(features) < seq_len:
        features.append([0.0, 0.0, 0.0, 0.0])
        position_labels.append(0)
        position_weights.append(0.0)

    mean_risk = sum(risk_values) / len(risk_values) if risk_values else 0.0
    padding_count = seq_len - valid_count
    padding_ratio = padding_count / seq_len
    if padding_ratio >= 0.75 and "high_padding" not in tag_list:
        tag_list.append("high_padding")
    if any(length <= 2 for length in lengths) and "short_fragment" not in tag_list:
        tag_list.append("short_fragment")
    if len(lengths) == 1 and "single_fragment" not in tag_list:
        tag_list.append("single_fragment")
    if not lengths and "all_padding" not in tag_list:
        tag_list.append("all_padding")
    if lengths and all(length == lengths[0] for length in lengths) and len(lengths) > 1:
        tag_list.append("equal_fragment_lengths")

    return {
        "schema": SCHEMA,
        "step_id": resolved_step,
        "experiment_id": resolved_experiment,
        "logical_seq": step_index,
        "trial_day": "2026-12-10",
        "seq_len": seq_len,
        "feature_dim": 4,
        "mask": mask,
        "features": features,
        "position_labels": position_labels,
        "position_weights": position_weights,
        "fragments": fragments,
        "step_label": int(mean_risk > 0.0),
        "risk_score": _round(mean_risk),
        "valid_position_count": valid_count,
        "padding_position_count": padding_count,
        "padding_ratio": _round(padding_ratio),
        "profile_tags": sorted(set(tag_list)),
        "lifecycle_status": "active",
        "canceled": False,
        "cancel_event_id": None,
    }


def _quota_credential(step_id: str, delivery_token: str, quota_token: str, epoch: int) -> str:
    return sha256_text(canonical_json([step_id, delivery_token, quota_token, epoch]))[:32]


def _delivery_event(
    *,
    event_index: int,
    step: dict[str, Any],
    op: str,
    delivery_token: str,
    quota_token: str,
    generation: str,
    delivery_group_id: str | None = None,
    recovery_group_id: str | None = None,
    retransmission_of: str | None = None,
    duplicate_of: str | None = None,
    quota_limit: int = 1,
) -> dict[str, Any]:
    epoch = 1 if generation == "original" else 2
    credential = _quota_credential(step["step_id"], delivery_token, quota_token, epoch)
    event_id = f"EVT-{op.upper()}-{event_index:04d}"
    return {
        "schema": ARRIVAL_SCHEMA,
        "event_id": event_id,
        "op": op,
        "step_id": step["step_id"],
        "experiment_id": step["experiment_id"],
        "block_id": None,
        "block_seq": None,
        "arrival_seq": None,
        "delivery_token": delivery_token,
        "delivery_generation": generation,
        "delivery_group_id": delivery_group_id,
        "recovery_group_id": recovery_group_id,
        "retransmission_of": retransmission_of,
        "duplicate_of": duplicate_of,
        "target_step_id": step["step_id"],
        "target_delivery_group_id": None,
        "cancel_event_id": None,
        "quota": {
            "quota_token": quota_token,
            "quota_epoch": epoch,
            "quota_limit": quota_limit,
            "credential_sha256": credential,
        },
        "payload": step,
    }


def _cancel_event(
    *,
    event_index: int,
    cancel_kind: str,
    target_step_id: str | None = None,
    target_delivery_group_id: str | None = None,
) -> tuple[dict[str, Any], str]:
    cancel_event_id = f"EVT-CANCEL-{event_index:04d}"
    event = {
        "schema": ARRIVAL_SCHEMA,
        "event_id": cancel_event_id,
        "op": "cancel_step" if cancel_kind == "step" else "cancel_delivery",
        "step_id": target_step_id or "",
        "experiment_id": "",
        "block_id": None,
        "block_seq": None,
        "arrival_seq": None,
        "delivery_token": None,
        "delivery_generation": "cancel",
        "delivery_group_id": None,
        "recovery_group_id": None,
        "retransmission_of": None,
        "duplicate_of": None,
        "target_step_id": target_step_id,
        "target_delivery_group_id": target_delivery_group_id,
        "cancel_event_id": cancel_event_id,
        "quota": None,
        "payload": None,
        "cancel_reason": cancel_kind,
    }
    return event, cancel_event_id


def _assign_arrival(events: list[dict[str, Any]], *, seed: int, block_size: int, variant: str) -> dict[str, Any]:
    rng = random.Random(seed)
    ordered = list(events)
    if variant == "causal_interleaved":
        rng.shuffle(ordered)
    elif variant == "fully_shuffled_alt":
        rng.shuffle(ordered)
    else:
        raise ValueError(f"unknown arrival variant {variant}")
    block_count = (len(ordered) + block_size - 1) // block_size
    arrival_order: list[str] = []
    for arrival_seq, event in enumerate(ordered, 1):
        block_index = (arrival_seq - 1) // block_size
        event["arrival_seq"] = arrival_seq
        event["block_id"] = f"BLK-{block_index + 1:03d}"
        event["block_seq"] = block_index + 1
        arrival_order.append(event["event_id"])
    block_plan = [
        {
            "block_id": f"BLK-{block_index + 1:03d}",
            "block_seq": block_index + 1,
            "event_ids": [
                event["event_id"]
                for event in ordered
                if event["block_seq"] == block_index + 1
            ],
        }
        for block_index in range(block_count)
    ]
    return {"arrival_order": arrival_order, "blocks": block_plan, "arrival_seed": seed}, ordered


def generate_profile_corpus(
    root: str | Path,
    profile_name: str = "stress_max",
    *,
    arrival_variant: str = "causal_interleaved",
    arrival_seed_override: int | None = None,
) -> dict[str, Any]:
    profile = PROFILES[profile_name]
    root_path = Path(root)
    root_path.mkdir(parents=True, exist_ok=True)
    rng = random.Random(profile.seed)

    short_count = round(profile.step_count * profile.short_fragment_ratio)
    high_count = round(profile.step_count * profile.high_padding_ratio)
    short_indices = set(rng.sample(range(profile.step_count), short_count))
    high_indices = set(rng.sample(range(profile.step_count), high_count))

    steps: list[dict[str, Any]] = []
    for index in range(profile.step_count):
        tags: list[str] = []
        if index in short_indices:
            tags.append("short_fragment")
        if index in high_indices:
            tags.append("high_padding")
        experiment_index = index % profile.experiment_count
        steps.append(
            build_step(
                rng,
                step_index=index,
                experiment_index=experiment_index,
                seq_len=profile.seq_len,
                tags=tags,
            )
        )

    canceled_step_ids: list[str] = []
    forced_cancel_experiments = [1, max(1, profile.experiment_count - 2)]
    cancel_indices: list[int] = []
    selected_cancel_indices: set[int] = set()
    for exp_index in forced_cancel_experiments:
        candidates = [
            index
            for index, step in enumerate(steps)
            if step["experiment_id"] == f"EXP-T{exp_index + 1:02d}"
        ]
        chosen = rng.choice(candidates)
        cancel_indices.append(chosen)
        selected_cancel_indices.add(chosen)
    remaining = [index for index in range(profile.step_count) if index not in selected_cancel_indices]
    while len(cancel_indices) < profile.canceled_step_count:
        chosen = rng.choice(remaining)
        remaining.remove(chosen)
        cancel_indices.append(chosen)
        selected_cancel_indices.add(chosen)
    for index in cancel_indices:
        step = steps[index]
        step["canceled"] = True
        step["lifecycle_status"] = "canceled"
        step["cancel_event_id"] = f"EVT-CANCEL-STEP-{index + 1:04d}"
        canceled_step_ids.append(step["step_id"])

    retx_group_specs: list[dict[str, Any]] = []
    retx_step_ids: list[str] = []
    for group_index in range(profile.canceled_delivery_groups):
        experiment_index = (4 + group_index * 3) % profile.experiment_count
        group_steps = [
            step
            for step in steps
            if step["experiment_id"] == f"EXP-T{experiment_index + 1:02d}" and not step["canceled"]
        ][: profile.retx_steps_per_group]
        group_spec = {
            "group_index": group_index,
            "experiment_index": experiment_index,
            "group_steps": group_steps,
            "old_group_id": f"DG-OLD-{group_index + 1:02d}",
            "cancel_event_id": f"EVT-CANCEL-DG-{group_index + 1:04d}",
        }
        retx_group_specs.append(group_spec)
        retx_step_ids.extend(step["step_id"] for step in group_steps)
    retx_step_id_set = set(retx_step_ids)

    events: list[dict[str, Any]] = []
    event_counter = 0
    primary_delivery_by_step: dict[str, dict[str, Any]] = {}
    canceled_groups: list[dict[str, Any]] = []

    def next_event_index() -> int:
        nonlocal event_counter
        event_counter += 1
        return event_counter

    for step in steps:
        if step["step_id"] in retx_step_id_set:
            continue
        event = _delivery_event(
            event_index=next_event_index(),
            step=step,
            op="upsert",
            delivery_token=f"DLV-{step['step_id']}-V1",
            quota_token=f"QUOTA-{step['step_id']}-V1",
            generation="original",
        )
        if step["canceled"]:
            event["cancel_event_id"] = step["cancel_event_id"]
        events.append(event)
        primary_delivery_by_step[step["step_id"]] = event

    for step_id in canceled_step_ids:
        step = next(item for item in steps if item["step_id"] == step_id)
        cancel_event, cancel_id = _cancel_event(
            event_index=next_event_index(),
            cancel_kind="step",
            target_step_id=step_id,
        )
        cancel_event["event_id"] = step["cancel_event_id"]
        events.append(cancel_event)

    canceled_groups: list[dict[str, Any]] = []
    for group_spec in retx_group_specs:
        group_index = group_spec["group_index"]
        group_steps = group_spec["group_steps"]
        old_group_id = group_spec["old_group_id"]
        cancel_event, cancel_id = _cancel_event(
            event_index=next_event_index(),
            cancel_kind="delivery",
            target_delivery_group_id=old_group_id,
        )
        cancel_event["event_id"] = group_spec["cancel_event_id"]
        events.append(cancel_event)
        canceled_groups.append(
            {
                "recovery_group_id": f"RG-{group_index + 1:02d}",
                "original_delivery_group_id": old_group_id,
                "cancel_event_id": cancel_event["event_id"],
                "step_ids": [step["step_id"] for step in group_steps],
                "experiment_id": group_steps[0]["experiment_id"] if group_steps else "",
            }
        )
        for local_index, step in enumerate(group_steps):
            old_token = f"DLV-{step['step_id']}-OLD-{group_index + 1}"
            old_quota = f"QUOTA-{step['step_id']}-OLD-{group_index + 1}"
            old_event = _delivery_event(
                event_index=next_event_index(),
                step=step,
                op="upsert",
                delivery_token=old_token,
                quota_token=old_quota,
                generation="original",
                delivery_group_id=old_group_id,
            )
            events.append(old_event)
            primary_delivery_by_step[step["step_id"]] = old_event

            new_token = f"DLV-{step['step_id']}-NEW-{group_index + 1}"
            new_quota = f"QUOTA-{step['step_id']}-NEW-{group_index + 1}"
            new_event = _delivery_event(
                event_index=next_event_index(),
                step=step,
                op="retransmit",
                delivery_token=new_token,
                quota_token=new_quota,
                generation="retransmit",
                delivery_group_id=f"DG-NEW-{group_index + 1:02d}",
                recovery_group_id=f"RG-{group_index + 1:02d}",
                retransmission_of=cancel_event["event_id"],
            )
            events.append(new_event)
            primary_delivery_by_step[step["step_id"]] = new_event
            retx_step_ids.append(step["step_id"])

    eligible_duplicate_steps = [
        step for step in steps if not step["canceled"] and step["step_id"] not in canceled_step_ids
    ]
    duplicate_rng = random.Random(profile.seed + 77)
    duplicate_steps = duplicate_rng.sample(eligible_duplicate_steps, min(profile.duplicate_events, len(eligible_duplicate_steps)))
    duplicate_event_ids: list[str] = []
    duplicate_tokens: list[str] = []
    for step in duplicate_steps:
        source = primary_delivery_by_step[step["step_id"]]
        duplicate = dict(source)
        duplicate["event_id"] = f"EVT-DUP-{len(duplicate_event_ids) + 1:04d}"
        duplicate["op"] = "duplicate_delivery"
        duplicate["duplicate_of"] = source["event_id"]
        duplicate["arrival_seq"] = None
        duplicate["block_id"] = None
        duplicate["block_seq"] = None
        duplicate["quota"] = dict(source["quota"])
        duplicate["payload"] = dict(source["payload"])
        events.append(duplicate)
        duplicate_event_ids.append(duplicate["event_id"])
        duplicate_tokens.append(source["delivery_token"])

    arrival_seed = arrival_seed_override if arrival_seed_override is not None else profile.seed + (1000 if arrival_variant == "fully_shuffled_alt" else 0)
    arrival_plan, ordered_events = _assign_arrival(
        events,
        seed=arrival_seed,
        block_size=profile.block_event_size,
        variant=arrival_variant,
    )

    write_jsonl(root_path / "steps.jsonl", steps)
    write_jsonl(root_path / "arrival_events.jsonl", ordered_events)
    quota_rows: list[dict[str, Any]] = []
    seen_quota: set[str] = set()
    for event in events:
        quota = event.get("quota")
        if not quota or quota["quota_token"] in seen_quota:
            continue
        seen_quota.add(quota["quota_token"])
        quota_rows.append(
            {
                "quota_token": quota["quota_token"],
                "credential_sha256": quota["credential_sha256"],
                "quota_epoch": quota["quota_epoch"],
                "quota_limit": quota["quota_limit"],
                "step_id": event["step_id"],
                "experiment_id": event["experiment_id"],
                "delivery_token": event["delivery_token"],
                "delivery_group_id": event.get("delivery_group_id"),
                "recovery_group_id": event.get("recovery_group_id"),
                "issued_event_id": event["event_id"],
            }
        )
    write_jsonl(root_path / "quota_credentials.jsonl", quota_rows)

    manifest = {
        "schema": "spacecraft-corpus-manifest/v1",
        "profile": asdict(profile),
        "arrival_variant": arrival_variant,
        "arrival_plan": arrival_plan,
        "files": {
            "steps": "steps.jsonl",
            "arrival_events": "arrival_events.jsonl",
            "quota_credentials": "quota_credentials.jsonl",
        },
        "counts": {
            "logical_steps": len(steps),
            "raw_arrival_events": len(events),
            "arrival_blocks": len(arrival_plan["blocks"]),
            "quota_credentials": len(quota_rows),
            "canceled_steps": len(canceled_step_ids),
            "canceled_delivery_groups": len(canceled_groups),
            "post_cancel_retransmitted_steps": len(retx_step_ids),
            "duplicate_events": len(duplicate_event_ids),
        },
        "scenarios": {
            "canceled_step_ids": canceled_step_ids,
            "canceled_delivery_groups": canceled_groups,
            "post_cancel_retransmitted_step_ids": sorted(retx_step_ids),
            "duplicate_event_ids": duplicate_event_ids,
            "duplicate_delivery_tokens": sorted(set(duplicate_tokens)),
        },
        "expected_resolution": {
            "admitted_step_count": len(steps) - len(canceled_step_ids),
            "excluded_canceled_step_ids": canceled_step_ids,
            "experiment_counts": {
                exp_id: sum(1 for step in steps if step["experiment_id"] == exp_id and not step["canceled"])
                for exp_id in sorted({step["experiment_id"] for step in steps})
            },
        },
    }
    write_json(root_path / "corpus_manifest.json", manifest)
    return manifest


def generate_boundary_corpus(root: str | Path, case: str) -> dict[str, Any]:
    root_path = Path(root)
    root_path.mkdir(parents=True, exist_ok=True)
    rng = random.Random(9000 + len(case) * 37)
    seq_len = 12
    specs: list[dict[str, Any]] = []
    expected_tags: list[str] = []

    if case == "single_parameter_fragment":
        expected_tags = ["single_fragment"]
        for index in range(12):
            length = rng.choice((2, 3, 4, 5))
            specs.append({"step_index": index, "experiment_index": index % 4, "fragment_lengths": [length], "tags": ["single_fragment"]})
    elif case == "all_padding_positions":
        expected_tags = ["all_padding"]
        for index in range(8):
            specs.append({"step_index": index, "experiment_index": index % 2, "fragment_lengths": [], "tags": ["all_padding"]})
    elif case == "steps_lt_microbatch":
        expected_tags = ["few_steps"]
        for index in range(5):
            lengths = [2, 3] if index % 2 else [4]
            specs.append({"step_index": index, "experiment_index": 0, "fragment_lengths": lengths})
    elif case == "equal_fragment_lengths":
        expected_tags = ["equal_fragment_lengths"]
        for index in range(16):
            specs.append({"step_index": index, "experiment_index": index % 4, "fragment_lengths": [4, 4, 4], "tags": ["equal_fragment_lengths"]})
    elif case == "single_step":
        expected_tags = ["single_step"]
        specs.append({"step_index": 0, "experiment_index": 0, "fragment_lengths": [3, 3], "tags": ["single_step"]})
    elif case == "mixed_boundary_tail":
        expected_tags = ["mixed_boundary"]
        specs.extend(
            [
                {"step_index": 0, "experiment_index": 0, "fragment_lengths": [1], "tags": ["short_fragment", "single_fragment"]},
                {"step_index": 1, "experiment_index": 0, "fragment_lengths": [], "tags": ["all_padding"]},
                {"step_index": 2, "experiment_index": 1, "fragment_lengths": [4, 4, 4], "tags": ["equal_fragment_lengths"]},
                {"step_index": 3, "experiment_index": 1, "fragment_lengths": [1, 2, 1], "tags": ["short_fragment"]},
            ]
        )
    else:
        raise ValueError(f"unknown boundary case {case}")

    steps = [
        build_step(
            rng,
            step_index=spec["step_index"],
            experiment_index=spec["experiment_index"],
            seq_len=seq_len,
            fragment_lengths=spec["fragment_lengths"],
            tags=spec.get("tags", []),
            step_id=f"BND-{case.upper()}-{spec['step_index']:04d}",
            experiment_id=f"EXP-BND-{spec['experiment_index'] + 1:02d}",
        )
        for spec in specs
    ]
    events: list[dict[str, Any]] = []
    for index, step in enumerate(steps, 1):
        events.append(
            _delivery_event(
                event_index=index,
                step=step,
                op="upsert",
                delivery_token=f"DLV-{step['step_id']}-V1",
                quota_token=f"QUOTA-{step['step_id']}-V1",
                generation="original",
            )
        )
    arrival_plan, ordered_events = _assign_arrival(events, seed=9100 + len(case), block_size=4, variant="causal_interleaved")
    write_jsonl(root_path / "steps.jsonl", steps)
    write_jsonl(root_path / "arrival_events.jsonl", ordered_events)
    write_jsonl(root_path / "quota_credentials.jsonl", [event["quota"] for event in events])
    manifest = {
        "schema": "spacecraft-boundary-manifest/v1",
        "case": case,
        "expected_tags": expected_tags,
        "arrival_variant": "boundary_order",
        "arrival_plan": arrival_plan,
        "counts": {"logical_steps": len(steps), "raw_arrival_events": len(events), "arrival_blocks": len(arrival_plan["blocks"])},
        "expected_resolution": {"admitted_step_count": len(steps), "excluded_canceled_step_ids": []},
    }
    write_json(root_path / "corpus_manifest.json", manifest)
    return manifest
