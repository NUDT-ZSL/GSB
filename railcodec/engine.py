"""Message-by-message encoder/decoder simulation and blocker adjudication."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .dynamic_table import DynamicEntry, DynamicTable, LookupResult, TableContext
from .model import HeaderField, Message, Scenario, TableConfig
from .static_table import lookup_by_index, lookup_exact
from .util import entry_size_bytes, utc_iso_seconds_to_epoch


@dataclass
class StationRuntime:
    station_code: str
    encoder: DynamicTable
    decoder: DynamicTable
    station_message_index: int = 0


@dataclass
class SimulationBundle:
    scenario: Scenario
    case_name: str
    timeline: list[dict[str, Any]] = field(default_factory=list)
    evictions: list[dict[str, Any]] = field(default_factory=list)
    rejections: list[dict[str, Any]] = field(default_factory=list)
    blocks: list[dict[str, Any]] = field(default_factory=list)
    station_summaries: list[dict[str, Any]] = field(default_factory=list)
    global_stats: dict[str, Any] = field(default_factory=dict)

    @property
    def blocked_message_count(self) -> int:
        return int(self.global_stats.get("blocked_message_count", 0))


def _latency_seconds(message: Message) -> int | None:
    event = utc_iso_seconds_to_epoch(message.event_time)
    received = utc_iso_seconds_to_epoch(message.received_at)
    if event is None or received is None:
        return None
    return received - event


def _entry_for_record(entry: DynamicEntry, table: DynamicTable) -> dict[str, Any]:
    return entry.as_dict(relative_index=table.relative_index_for(entry))


def _block_attribution(
    *,
    field_name: str,
    hot_names: tuple[str, ...],
    reason: str,
    lookup: LookupResult,
) -> dict[str, Any]:
    event = lookup.history_event
    if event is not None:
        raw = event.get("attribution", {})
        result = {
            "category": raw.get("category", "capacity_shortage"),
            "detail": raw.get("detail", reason),
            "hot_field": field_name in hot_names or bool(raw.get("hot_entry")),
            "evicted_entry": event.get("entry"),
            "displacing_field": (event.get("making_room_for") or {}).get("name"),
            "eviction_reason": event.get("reason"),
            "decoder_event_id": event.get("event_id"),
        }
        if raw.get("category") == "insertion_pressure":
            result["conclusion"] = (
                "a newer long-tail insertion displaced the hot entry before this reference"
            )
        elif raw.get("category") == "capacity_shortage":
            result["conclusion"] = (
                "the declared dynamic-table capacity could not retain the required entry"
            )
        return result

    if reason == "relative_index_out_of_range":
        category = "state_desynchronization"
        detail = "decoder insert_count is lower than the encoded relative index"
    elif reason == "relative_index_maps_to_different_entry":
        category = "state_desynchronization"
        detail = "the same relative index resolves to a different decoder entry"
    else:
        category = "state_desynchronization"
        detail = reason
    return {
        "category": category,
        "detail": detail,
        "hot_field": field_name in hot_names,
        "evicted_entry": None,
        "displacing_field": None,
        "eviction_reason": None,
        "decoder_event_id": None,
        "conclusion": "encoder and decoder table state diverged for this reference",
    }


def _auto_representation(
    field: HeaderField,
    config: TableConfig,
) -> str:
    static_entry = lookup_exact(field.name, field.value)
    if static_entry is not None:
        return "static"
    if config.insertion_policy == "literal_only":
        return "literal"
    return "dynamic"


def _make_context(
    runtime: StationRuntime,
    message: Message,
    station_message_index: int,
    field_path: str | None,
    field: HeaderField | None = None,
) -> TableContext:
    return TableContext(
        side="encoder",
        station_code=runtime.station_code,
        message_id=message.message_id,
        message_index=message.raw_index,
        station_message_index=station_message_index,
        field_path=field_path,
        new_entry_name=field.name if field else None,
        new_entry_value=field.value if field else None,
    )


def _decoder_context(
    runtime: StationRuntime,
    message: Message,
    station_message_index: int,
    field_path: str,
) -> TableContext:
    return TableContext(
        side="decoder",
        station_code=runtime.station_code,
        message_id=message.message_id,
        message_index=message.raw_index,
        station_message_index=station_message_index,
        field_path=field_path,
    )


def _insert_field(
    runtime: StationRuntime,
    message: Message,
    station_message_index: int,
    field: HeaderField,
    config: TableConfig,
) -> tuple[DynamicEntry | None, dict[str, Any] | None, dict[str, Any] | None]:
    """Insert on the encoder and replay the instruction on the decoder."""

    enc_context = _make_context(
        runtime,
        message,
        station_message_index,
        field.path,
        field,
    )
    enc_entry, enc_failure = runtime.encoder.insert(
        field.name,
        field.value,
        enc_context,
        absolute_index=None,
    )
    if enc_entry is None:
        failure = {
            "side": "encoder",
            "message_id": message.message_id,
            "station_code": message.station_code,
            "field_path": field.path,
            "name": field.name,
            "value": field.value,
            "reason": enc_failure,
            "capacity": runtime.encoder.capacity,
            "size": entry_size_bytes(
                field.name, field.value, config.entry_overhead_bytes
            ),
        }
        return None, failure, None

    dec_context = _decoder_context(
        runtime,
        message,
        station_message_index,
        field.path,
    )
    dec_entry, dec_failure = runtime.decoder.insert(
        field.name,
        field.value,
        dec_context,
        absolute_index=enc_entry.absolute_index,
    )
    instruction = {
        "field_path": field.path,
        "name": field.name,
        "value": field.value,
        "size": enc_entry.size,
        "absolute_index": enc_entry.absolute_index,
        "insert_count": enc_entry.insert_count,
        "decoder_accepted": dec_entry is not None,
        "decoder_failure": dec_failure,
    }
    return enc_entry, None, instruction


def _handle_field(
    *,
    runtime: StationRuntime,
    message: Message,
    station_message_index: int,
    field: HeaderField,
    config: TableConfig,
) -> tuple[dict[str, Any], dict[str, Any] | None, dict[str, Any] | None]:
    result: dict[str, Any] = {
        "field_path": field.path,
        "name": field.name,
        "value": field.value,
        "representation": None,
        "encoder_resolvable": True,
        "decoder_resolvable": True,
        "blocked": False,
    }
    insertion_instruction: dict[str, Any] | None = None
    block: dict[str, Any] | None = None

    explicit = field.representation
    if explicit == "literal":
        result["representation"] = "literal"
        return result, None, None

    if explicit == "static":
        static_entry = lookup_by_index(field.static_index) if field.static_index is not None else None
        if static_entry is None:
            result.update(
                {
                    "representation": "static",
                    "encoder_resolvable": False,
                    "decoder_resolvable": False,
                    "blocked": True,
                    "reason": "invalid_static_index",
                }
            )
            block = _build_static_block(message, field, result)
            return result, None, block
        result.update(
            {
                "representation": "static",
                "static_index": static_entry.index,
                "static_name": static_entry.name,
                "static_value": static_entry.value,
                "static_value_matches_field": (
                    static_entry.name == field.name and static_entry.value == field.value
                ),
            }
        )
        if static_entry.name != field.name or static_entry.value != field.value:
            result.update(
                {
                    "encoder_resolvable": False,
                    "decoder_resolvable": False,
                    "blocked": True,
                    "reason": "static_entry_does_not_match_field",
                }
            )
            block = _build_static_block(message, field, result)
        return result, None, block

    if explicit == "dynamic":
        if field.relative_index is None:
            result.update(
                {
                    "representation": "dynamic",
                    "encoder_resolvable": False,
                    "decoder_resolvable": False,
                    "blocked": True,
                    "reason": "missing_relative_index",
                }
            )
            block = _build_dynamic_block(
                message=message,
                field=field,
                result=result,
                intended_entry=None,
                encoder_relative_index=None,
                lookup=LookupResult(None, None, "missing_relative_index"),
                hot_names=config.hot_field_names,
            )
            return result, None, block
        encoder_lookup = runtime.encoder.lookup_relative(field.relative_index)
        intended = encoder_lookup.entry
        encoder_ok = intended is not None
        if intended is not None and (intended.name != field.name or intended.value != field.value):
            encoder_ok = False
            encoder_reason = "relative_index_maps_to_different_entry"
        else:
            encoder_reason = encoder_lookup.reason
    else:
        representation = _auto_representation(field, config)
        if representation == "literal":
            result["representation"] = "literal"
            return result, None, None
        if representation == "static":
            static_entry = lookup_exact(field.name, field.value)
            assert static_entry is not None
            result.update(
                {
                    "representation": "static",
                    "static_index": static_entry.index,
                    "static_name": static_entry.name,
                    "static_value": static_entry.value,
                    "static_value_matches_field": True,
                }
            )
            return result, None, None

        # always_insert deliberately ignores an existing exact match; this
        # demonstrates the pathological policy where hot entries churn.
        existing = None if config.insertion_policy == "always_insert" else runtime.encoder.lookup_exact(
            field.name, field.value
        )
        if existing is not None:
            intended = existing
            encoder_ok = True
            encoder_reason = None
            encoder_lookup = LookupResult(existing, existing.absolute_index, None)
        else:
            if config.insertion_policy in ("insert_absent", "always_insert") or (
                config.insertion_policy == "protect_hot"
                and field.name in config.hot_field_names
            ):
                enc_entry, failure, instruction = _insert_field(
                    runtime, message, station_message_index, field, config
                )
                if enc_entry is None:
                    result["representation"] = "literal"
                    result["encoder_insert_failure"] = failure
                    return result, None, None
                insertion_instruction = instruction
                intended = enc_entry
                encoder_ok = True
                encoder_reason = None
                encoder_lookup = LookupResult(enc_entry, enc_entry.absolute_index, None)
            else:
                result["representation"] = "literal"
                return result, None, None

    result["representation"] = "dynamic"
    assert intended is not None or not encoder_ok
    relative_index = (
        field.relative_index
        if explicit == "dynamic"
        else (
            runtime.encoder.relative_index_for(intended)
            if intended is not None
            else None
        )
    )
    result["encoder_relative_index"] = relative_index
    result["encoder_insert_count_at_reference"] = runtime.encoder.insert_count
    if intended is not None:
        result["encoder_absolute_index"] = intended.absolute_index
        result["intended_entry"] = _entry_for_record(intended, runtime.encoder)

    if not encoder_ok:
        result.update(
            {
                "encoder_resolvable": False,
                "decoder_resolvable": False,
                "blocked": True,
                "reason": encoder_reason or "encoder_reference_unresolvable",
            }
        )
        decoder_lookup = (
            runtime.decoder.lookup_relative(relative_index)
            if isinstance(relative_index, int)
            else LookupResult(None, None, "invalid_relative_index")
        )
        block = _build_dynamic_block(
            message=message,
            field=field,
            result=result,
            intended_entry=intended,
            encoder_relative_index=relative_index,
            lookup=decoder_lookup,
            hot_names=config.hot_field_names,
        )
        return result, insertion_instruction, block

    assert intended is not None
    decoder_lookup = runtime.decoder.lookup_relative(relative_index)
    decoder_entry = decoder_lookup.entry
    decoder_resolvable = (
        decoder_entry is not None
        and decoder_entry.name == field.name
        and decoder_entry.value == field.value
    )
    if decoder_entry is not None and not decoder_resolvable:
        decoder_reason = "relative_index_maps_to_different_entry"
    else:
        decoder_reason = decoder_lookup.reason

    result.update(
        {
            "decoder_relative_index": relative_index,
            "decoder_insert_count_at_reference": runtime.decoder.insert_count,
            "decoder_absolute_index": decoder_lookup.absolute_index,
            "decoder_resolvable": decoder_resolvable,
            "reason": decoder_reason,
        }
    )
    if decoder_entry is not None:
        result["decoder_entry"] = _entry_for_record(decoder_entry, runtime.decoder)
    if decoder_resolvable:
        result["decoder_resolution"] = "resolved_to_intended_entry"
        return result, insertion_instruction, None

    result["blocked"] = True
    block = _build_dynamic_block(
        message=message,
        field=field,
        result=result,
        intended_entry=intended,
        encoder_relative_index=relative_index,
        lookup=decoder_lookup,
        hot_names=config.hot_field_names,
    )
    return result, insertion_instruction, block


def _build_static_block(
    message: Message,
    field: HeaderField,
    result: dict[str, Any],
) -> dict[str, Any]:
    return {
        "message_id": message.message_id,
        "message_index": message.raw_index,
        "station_code": message.station_code,
        "train_id": message.train_id,
        "job_type": message.job_type,
        "field_path": field.path,
        "field_name": field.name,
        "field_value": field.value,
        "representation": "static",
        "unresolvable_side": "encoder",
        "original_relative_index": None,
        "reason": result.get("reason", "invalid_static_reference"),
        "attribution": {
            "category": "invalid_static_reference",
            "detail": result.get("reason", "invalid_static_reference"),
            "hot_field": False,
            "evicted_entry": None,
            "displacing_field": None,
        },
    }


def _build_dynamic_block(
    *,
    message: Message,
    field: HeaderField,
    result: dict[str, Any],
    intended_entry: DynamicEntry | None,
    encoder_relative_index: int | None,
    lookup: LookupResult,
    hot_names: tuple[str, ...],
) -> dict[str, Any]:
    attribution = _block_attribution(
        field_name=field.name,
        hot_names=hot_names,
        reason=result.get("reason") or "unresolvable_dynamic_reference",
        lookup=lookup,
    )
    return {
        "message_id": message.message_id,
        "message_index": message.raw_index,
        "station_code": message.station_code,
        "train_id": message.train_id,
        "job_type": message.job_type,
        "field_path": field.path,
        "field_name": field.name,
        "field_value": field.value,
        "representation": "dynamic",
        "unresolvable_side": (
            "encoder" if not result.get("encoder_resolvable", True) else "decoder"
        ),
        "original_relative_index": encoder_relative_index,
        "encoder_insert_count_at_reference": result.get("encoder_insert_count_at_reference"),
        "decoder_insert_count_at_reference": result.get("decoder_insert_count_at_reference"),
        "decoder_absolute_index": lookup.absolute_index,
        "reason": result.get("reason") or "unresolvable_dynamic_reference",
        "intended_entry": (
            intended_entry.as_dict() if intended_entry is not None else None
        ),
        "resolved_entry": (
            lookup.entry.as_dict() if lookup.entry is not None else None
        ),
        "decoder_event": lookup.history_event,
        "attribution": attribution,
    }


def run_scenario(
    scenario: Scenario,
    *,
    config_override: TableConfig | None = None,
    case_name: str = "baseline",
) -> SimulationBundle:
    """Run all messages in original order, preserving one table pair per station."""

    if scenario.errors:
        raise ValueError("cannot simulate a scenario with validation errors")

    bundle = SimulationBundle(scenario=scenario, case_name=case_name)
    runtimes: dict[str, StationRuntime] = {}
    for station_code in scenario.station_codes:
        base_config = config_override or scenario.config_for_station(station_code)
        runtime = StationRuntime(
            station_code=station_code,
            encoder=DynamicTable(
                side="encoder",
                capacity=base_config.encoder_capacity,
                max_capacity=base_config.max_capacity,
                hot_field_names=base_config.hot_field_names,
                entry_overhead_bytes=base_config.entry_overhead_bytes,
            ),
            decoder=DynamicTable(
                side="decoder",
                capacity=base_config.decoder_capacity,
                max_capacity=base_config.max_capacity,
                hot_field_names=base_config.hot_field_names,
                entry_overhead_bytes=base_config.entry_overhead_bytes,
            ),
        )
        runtimes[station_code] = runtime

    for message in scenario.messages:
        runtime = runtimes[message.station_code]
        runtime.station_message_index += 1
        station_message_index = runtime.station_message_index
        config = config_override or message.capacity

        runtime.encoder.max_capacity = config.max_capacity
        runtime.decoder.max_capacity = config.max_capacity
        runtime.encoder.hot_field_names = config.hot_field_names
        runtime.decoder.hot_field_names = config.hot_field_names

        ev_enc_start = len(runtime.encoder.eviction_events)
        ev_dec_start = len(runtime.decoder.eviction_events)
        rej_enc_start = len(runtime.encoder.rejection_events)
        rej_dec_start = len(runtime.decoder.rejection_events)
        ins_dec_start = runtime.decoder.insert_count
        acc_enc_start = runtime.encoder.accepted_insert_count
        acc_dec_start = runtime.decoder.accepted_insert_count

        runtime.encoder.set_capacity(
            config.encoder_capacity,
            TableContext(
                side="encoder",
                station_code=message.station_code,
                message_id=message.message_id,
                message_index=message.raw_index,
                station_message_index=station_message_index,
                field_path="capacity_declaration",
            ),
        )
        runtime.decoder.set_capacity(config.decoder_capacity, TableContext(
            side="decoder",
            station_code=message.station_code,
            message_id=message.message_id,
            message_index=message.raw_index,
            station_message_index=station_message_index,
            field_path="capacity_declaration",
        ))

        field_results: list[dict[str, Any]] = []
        insert_instructions: list[dict[str, Any]] = []
        message_blocks: list[dict[str, Any]] = []
        for field in message.header_fields:
            field_result, instruction, block = _handle_field(
                runtime=runtime,
                message=message,
                station_message_index=station_message_index,
                field=field,
                config=config,
            )
            field_results.append(field_result)
            if instruction is not None:
                insert_instructions.append(instruction)
            if block is not None:
                message_blocks.append(block)

        latency = _latency_seconds(message)
        late = latency is not None and latency > config.late_threshold_seconds
        enc_evictions = runtime.encoder.eviction_events[ev_enc_start:]
        dec_evictions = runtime.decoder.eviction_events[ev_dec_start:]
        enc_rejections = runtime.encoder.rejection_events[rej_enc_start:]
        dec_rejections = runtime.decoder.rejection_events[rej_dec_start:]

        timeline_entry: dict[str, Any] = {
            "message_index": message.raw_index,
            "station_message_index": station_message_index,
            "message_id": message.message_id,
            "station_code": message.station_code,
            "train_id": message.train_id,
            "job_type": message.job_type,
            "payload_kind": message.payload_kind,
            "event_time": message.event_time,
            "received_at": message.received_at,
            "latency_seconds": latency,
            "late": late,
            "generator_tags": list(message.generator_tags),
            "config": config.as_dict(),
            "field_results": field_results,
            "insert_instructions": insert_instructions,
            "blocked": bool(message_blocks),
            "blocked_field_count": len(message_blocks),
            "blocked_fields": message_blocks,
            "encoder_inserted_this_message": (
                runtime.encoder.accepted_insert_count - acc_enc_start
            ),
            "decoder_inserted_this_message": (
                runtime.decoder.accepted_insert_count - acc_dec_start
            ),
            "encoder_evictions_this_message": enc_evictions,
            "decoder_evictions_this_message": dec_evictions,
            "encoder_rejections_this_message": enc_rejections,
            "decoder_rejections_this_message": dec_rejections,
            "encoder_table": runtime.encoder.snapshot(),
            "decoder_table": runtime.decoder.snapshot(),
        }
        timeline_entry["decoder_instruction_count"] = runtime.decoder.insert_count - ins_dec_start
        bundle.timeline.append(timeline_entry)
        bundle.evictions.extend(enc_evictions)
        bundle.evictions.extend(dec_evictions)
        bundle.rejections.extend(enc_rejections)
        bundle.rejections.extend(dec_rejections)
        bundle.blocks.extend(message_blocks)

    bundle.station_summaries = _summarize_stations(bundle)
    bundle.global_stats = _summarize_global(bundle)
    return bundle


def _summarize_stations(bundle: SimulationBundle) -> list[dict[str, Any]]:
    summaries: list[dict[str, Any]] = []
    for station_code in bundle.scenario.station_codes:
        records = [
            item for item in bundle.timeline if item["station_code"] == station_code
        ]
        if not records:
            continue
        config = (
            records[-1]["config"]
            if records
            else bundle.scenario.config_for_station(station_code).as_dict()
        )
        blocks = [
            item
            for item in bundle.blocks
            if item["station_code"] == station_code
        ]
        evictions = [
            item for item in bundle.evictions if item["station_code"] == station_code
        ]
        rejections = [
            item for item in bundle.rejections if item["station_code"] == station_code
        ]
        late_records = [item for item in records if item["late"]]
        train_ids = list(dict.fromkeys(item["train_id"] for item in records))
        job_types = list(dict.fromkeys(item["job_type"] for item in records))
        payload_kinds = list(dict.fromkeys(item["payload_kind"] for item in records))
        dynamic_reference_count = sum(
            1
            for record in records
            for field in record["field_results"]
            if field["representation"] == "dynamic"
        )
        static_reference_count = sum(
            1
            for record in records
            for field in record["field_results"]
            if field["representation"] == "static"
        )
        literal_count = sum(
            1
            for record in records
            for field in record["field_results"]
            if field["representation"] == "literal"
        )
        summary = {
            "station_code": station_code,
            "config": config,
            "message_count": len(records),
            "message_ids": [item["message_id"] for item in records],
            "train_ids": train_ids,
            "job_types": job_types,
            "payload_kinds": payload_kinds,
            "blocked_message_count": sum(1 for item in records if item["blocked"]),
            "blocked_field_count": len(blocks),
            "dynamic_reference_count": dynamic_reference_count,
            "static_reference_count": static_reference_count,
            "literal_count": literal_count,
            "late_message_count": len(late_records),
            "late_message_ids": [item["message_id"] for item in late_records],
            "encoder_peak_used_bytes": max(
                item["encoder_table"]["used_bytes"] for item in records
            ),
            "decoder_peak_used_bytes": max(
                item["decoder_table"]["used_bytes"] for item in records
            ),
            "encoder_eviction_count": sum(
                1 for item in evictions if item["side"] == "encoder"
            ),
            "decoder_eviction_count": sum(
                1 for item in evictions if item["side"] == "decoder"
            ),
            "decoder_rejection_count": len(rejections),
            "first_message_id": records[0]["message_id"],
            "last_message_id": records[-1]["message_id"],
            "last_encoder_table": records[-1]["encoder_table"],
            "last_decoder_table": records[-1]["decoder_table"],
        }
        summaries.append(summary)
    return summaries


def _summarize_global(bundle: SimulationBundle) -> dict[str, Any]:
    blocked_message_ids = list(
        dict.fromkeys(item["message_id"] for item in bundle.blocks)
    )
    return {
        "case_name": bundle.case_name,
        "scenario_fingerprint": bundle.scenario.fingerprint,
        "seed": bundle.scenario.seed,
        "message_count": len(bundle.timeline),
        "station_count": len(bundle.station_summaries),
        "blocked_message_count": len(blocked_message_ids),
        "blocked_message_ids": blocked_message_ids,
        "blocked_field_count": len(bundle.blocks),
        "late_message_count": sum(1 for item in bundle.timeline if item["late"]),
        "encoder_eviction_count": sum(
            1 for item in bundle.evictions if item["side"] == "encoder"
        ),
        "decoder_eviction_count": sum(
            1 for item in bundle.evictions if item["side"] == "decoder"
        ),
        "decoder_rejection_count": sum(
            1 for item in bundle.rejections if item["side"] == "decoder"
        ),
        "encoder_insertion_count": sum(
            1
            for item in bundle.timeline
            for instruction in item["insert_instructions"]
        ),
        "decision": "blocked" if blocked_message_ids else "unblocked",
    }
