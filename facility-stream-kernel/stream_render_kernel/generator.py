"""Deterministic seeded generator for facility-service tool-call streams.

The generator never uses wall-clock time or process state.  Running
``build_canonical_scenario(seed)`` twice with the same integer seed produces
the same events and cancellation plans field by field.

Four cancellation landing classes are constructed explicitly:

* ``tool_name_middle``: cancellation after a split tool-name fragment;
* ``arguments_middle``: cancellation inside top-level argument fragments;
* ``nested_arguments_middle``: cancellation inside a nested object/array;
* ``after_finish``: cancellation immediately after the finish fragment.
"""

from __future__ import annotations

import json
import random
from dataclasses import dataclass, field
from typing import Any, Sequence

from .events import CancelCategory, CancelEvent, FragmentEvent, Stage
from .json_scan import scan_bytes_prefix

DEFAULT_SEED = 20261209
CAPACITY_SEED = 20261210


@dataclass(frozen=True, slots=True)
class ChunkSpec:
    stage: str
    payload: bytes
    strategy: str
    cut_offset: int | None
    depth_after: int
    path_after: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class CancelPlan:
    cancel_seq: int
    call_id: str
    category: str
    cancel_event_seq: int
    after_event_seq: int
    after_fragment_seq: int
    after_call_fragment_index: int
    depth: int
    path: tuple[str, ...]
    strategy: str
    seed: int
    note: str


@dataclass(frozen=True, slots=True)
class Scenario:
    seed: int
    events: list[FragmentEvent | CancelEvent]
    plans: list[CancelPlan]
    parameters: dict[str, Any] = field(default_factory=dict)
    reference_events: list[FragmentEvent] = field(default_factory=list)


class TimelineBuilder:
    """Assigns dense event/fragment sequence numbers in append order."""

    def __init__(self, seed: int) -> None:
        self.seed = seed
        self.events: list[FragmentEvent | CancelEvent] = []
        self.plans: list[CancelPlan] = []
        self.fragment_seq = 0
        self.cancel_seq = 0

    def add_fragment(
        self,
        call_id: str,
        call_fragment_index: int,
        stage: str,
        payload: bytes,
        strategy: str = "char",
        cut_offset: int | None = None,
    ) -> FragmentEvent:
        event = FragmentEvent(
            event_seq=len(self.events),
            fragment_seq=self.fragment_seq,
            call_id=call_id,
            call_fragment_index=call_fragment_index,
            stage=stage,
            payload=payload,
            strategy=strategy,
            cut_offset=cut_offset,
        )
        self.events.append(event)
        self.fragment_seq += 1
        return event

    def add_cancel(
        self,
        call_id: str,
        anchor: FragmentEvent,
        category: str,
        depth: int,
        path: Sequence[str],
        strategy: str,
        note: str,
    ) -> CancelEvent:
        event = CancelEvent(
            event_seq=len(self.events),
            cancel_seq=self.cancel_seq,
            call_id=call_id,
            reason="resident_revoke_or_change",
        )
        self.events.append(event)
        self.cancel_seq += 1
        self.plans.append(
            CancelPlan(
                cancel_seq=event.cancel_seq,
                call_id=call_id,
                category=category,
                cancel_event_seq=event.event_seq,
                after_event_seq=anchor.event_seq,
                after_fragment_seq=anchor.fragment_seq,
                after_call_fragment_index=anchor.call_fragment_index,
                depth=depth,
                path=tuple(path),
                strategy=strategy,
                seed=self.seed,
                note=note,
            )
        )
        return event


def _chunk_text(text: str, mode: str, rng: random.Random) -> list[bytes]:
    data = text.encode("utf-8")
    if mode == "codepoint_irregular":
        chunks: list[bytes] = []
        index = 0
        chars = list(text)
        while index < len(chars):
            size = rng.randint(1, 3)
            piece = "".join(chars[index : index + size])
            chunks.append(piece.encode("utf-8"))
            index += size
        return chunks

    if mode == "codepoint_pattern":
        pattern = (1, 2, 3, 1, 4)
        chunks = []
        index = 0
        turn = 0
        chars = list(text)
        while index < len(chars):
            size = pattern[turn % len(pattern)]
            turn += 1
            piece = "".join(chars[index : index + size])
            chunks.append(piece.encode("utf-8"))
            index += size
        return chunks

    if mode == "byte_irregular":
        chunks = []
        offset = 0
        while offset < len(data):
            size = min(rng.randint(1, 12), len(data) - offset)
            chunks.append(data[offset : offset + size])
            offset += size
        return chunks

    if mode == "fixed_byte_3":
        return [data[offset : offset + 3] for offset in range(0, len(data), 3)]

    if mode == "fixed_byte_4":
        return [data[offset : offset + 4] for offset in range(0, len(data), 4)]

    if mode == "burst_mixed":
        pattern = (1, 1, 2, 5, 13, 2, 3, 7, 1, 17)
        chunks = []
        offset = 0
        turn = 0
        while offset < len(data):
            size = min(pattern[turn % len(pattern)], len(data) - offset)
            turn += 1
            chunks.append(data[offset : offset + size])
            offset += size
        return chunks

    raise ValueError(f"unknown chunk mode: {mode}")


def _specs_for_call(
    call_id: str,
    tool_name: str,
    arguments: dict[str, Any],
    tool_mode: str,
    argument_mode: str,
    rng: random.Random,
) -> list[ChunkSpec]:
    specs: list[ChunkSpec] = []

    tool_chunks = _chunk_text(tool_name, tool_mode, rng)
    tool_prefix = b""
    for payload in tool_chunks:
        tool_prefix += payload
        depth, path = scan_bytes_prefix(tool_prefix)
        specs.append(
            ChunkSpec(
                stage=Stage.TOOL_NAME.value,
                payload=payload,
                strategy=tool_mode,
                cut_offset=len(tool_prefix),
                depth_after=depth,
                path_after=tuple(path),
            )
        )

    argument_text = json.dumps(arguments, ensure_ascii=False, separators=(",", ":"))
    argument_chunks = _chunk_text(argument_text, argument_mode, rng)
    prefix = tool_prefix
    for payload in argument_chunks:
        prefix += payload
        depth, path = scan_bytes_prefix(prefix)
        specs.append(
            ChunkSpec(
                stage=Stage.ARGUMENTS.value,
                payload=payload,
                strategy=argument_mode,
                cut_offset=len(prefix),
                depth_after=depth,
                path_after=tuple(path),
            )
        )

    depth, path = scan_bytes_prefix(prefix)
    specs.append(
        ChunkSpec(
            stage=Stage.FINISH.value,
            payload=b"",
            strategy="finish",
            cut_offset=len(prefix),
            depth_after=depth,
            path_after=tuple(path),
        )
    )
    return specs


def _select_anchor(
    specs: Sequence[ChunkSpec],
    category: str,
    rng: random.Random,
) -> int:
    """Select the exact cancellation fragment index for a landing class."""
    finish_index = len(specs) - 1
    if category == CancelCategory.AFTER_FINISH.value:
        return finish_index

    tool_indices = [i for i, spec in enumerate(specs) if spec.stage == Stage.TOOL_NAME.value]
    arg_indices = [i for i, spec in enumerate(specs) if spec.stage == Stage.ARGUMENTS.value]

    if category == CancelCategory.TOOL_NAME_MIDDLE.value:
        if len(tool_indices) < 3:
            raise AssertionError("tool-name fixture needs at least three fragments")
        candidates = tool_indices[1:-1] or tool_indices[1:]
        return rng.choice(candidates)

    if category == CancelCategory.NESTED_ARGUMENTS_MIDDLE.value:
        candidates = [
            index
            for index in arg_indices
            if specs[index].depth_after >= 2 and index < finish_index - 1
        ]
        if not candidates:
            raise AssertionError("nested fixture needs a depth>=2 argument boundary")
        # Prefer the middle of the nested region, but keep seed influence.
        return candidates[len(candidates) // 2] if rng.random() < 0.7 else rng.choice(candidates)

    if category == CancelCategory.ARGUMENTS_MIDDLE.value:
        candidates = [
            index
            for index in arg_indices
            if specs[index].depth_after == 1 and index < finish_index - 1
        ]
        if not candidates:
            raise AssertionError("top-level argument fixture needs depth==1 boundary")
        middle = candidates[len(candidates) // 2]
        return middle if rng.random() < 0.8 else rng.choice(candidates)

    raise ValueError(f"unsupported anchor category: {category}")


def _repair_arguments(variant: int) -> dict[str, Any]:
    addresses = [
        "幸福里社区3栋2单元501室",
        "和平里小区7栋1单元302室",
        "晨光花苑12栋3单元1102室",
    ]
    problems = [
        "厨房水管漏水，墙面已有水渍",
        "卫生间地漏反味，夜间影响休息",
        "楼道照明闪烁，老人上下楼不便",
    ]
    return {
        "service": "repair_report",
        "resident": f"居民{['王阿姨', '李建国', '陈秀兰'][variant % 3]}",
        "address": addresses[variant % len(addresses)],
        "issue": {"category": "水电维修", "detail": problems[variant % len(problems)]},
        "appointment": {"date": "2026-12-10", "time_slot": "09:00-11:00"},
        "contact": f"1380000{100 + variant:04d}",
        "urgent": variant % 2 == 0,
    }


def _appointment_arguments(variant: int) -> dict[str, Any]:
    return {
        "service": "appointment_booking",
        "resident": ["王阿姨", "李建国", "陈秀兰"][variant % 3],
        "clinic": "社区卫生服务中心",
        "programs": [
            {"name": "高血压随访", "duration_minutes": 20},
            {"name": "艾灸理疗", "duration_minutes": 30},
        ],
        "preference": {
            "period": ["上午", "下午", "周末"][variant % 3],
            "notes": "请提前电话确认；居民行动不便，需要无障碍通道。",
        },
        "contact": f"1390000{200 + variant:04d}",
    }


def build_canonical_scenario(seed: int = DEFAULT_SEED) -> Scenario:
    """Build the four-class acceptance stream with multiple granularities."""
    rng = random.Random(seed)
    builder = TimelineBuilder(seed)

    # call_id, expected class, tool name, arguments factory/object,
    # tool chunk mode, argument chunk mode, note
    configs: list[tuple[str, str, str, dict[str, Any], str, str, str]] = [
        (
            "canon-tool-ascii",
            CancelCategory.TOOL_NAME_MIDDLE.value,
            "repair_report",
            _repair_arguments(0),
            "fixed_byte_3",
            "burst_mixed",
            "ASCII tool name cut into equal 3-byte fragments",
        ),
        (
            "canon-tool-chinese",
            CancelCategory.TOOL_NAME_MIDDLE.value,
            "社区报修预约",
            _repair_arguments(1),
            "codepoint_pattern",
            "byte_irregular",
            "Chinese tool name split between multibyte characters",
        ),
        (
            "canon-args-top-char",
            CancelCategory.ARGUMENTS_MIDDLE.value,
            "submit_repair",
            _repair_arguments(2),
            "codepoint_pattern",
            "codepoint_irregular",
            "top-level Chinese argument split at code-point boundaries",
        ),
        (
            "canon-args-top-byte",
            CancelCategory.ARGUMENTS_MIDDLE.value,
            "book_appointment",
            _appointment_arguments(0),
            "fixed_byte_4",
            "byte_irregular",
            "arbitrary UTF-8 byte cuts with unequal fragment lengths",
        ),
        (
            "canon-nested-object",
            CancelCategory.NESTED_ARGUMENTS_MIDDLE.value,
            "submit_repair",
            _repair_arguments(1),
            "codepoint_pattern",
            "burst_mixed",
            "cancellation inside nested issue/detail object at depth 2",
        ),
        (
            "canon-nested-array",
            CancelCategory.NESTED_ARGUMENTS_MIDDLE.value,
            "book_appointment",
            _appointment_arguments(2),
            "fixed_byte_3",
            "byte_irregular",
            "cancellation inside nested program array/object at depth 3",
        ),
        (
            "canon-after-finish-a",
            CancelCategory.AFTER_FINISH.value,
            "submit_repair",
            _repair_arguments(0),
            "codepoint_irregular",
            "burst_mixed",
            "revocation arrives immediately after finish fragment",
        ),
        (
            "canon-after-finish-b",
            CancelCategory.AFTER_FINISH.value,
            "社区预约登记",
            _appointment_arguments(1),
            "codepoint_pattern",
            "fixed_byte_4",
            "post-finish revocation with Chinese tool and byte-cut args",
        ),
        (
            "keep-repair-01",
            "",
            "submit_repair",
            _repair_arguments(3),
            "burst_mixed",
            "burst_mixed",
            "uncancelled reference call with burst equal/unequal chunks",
        ),
        (
            "keep-appointment-02",
            "",
            "book_appointment",
            _appointment_arguments(3),
            "fixed_byte_4",
            "fixed_byte_3",
            "uncancelled reference call with fixed byte granularity",
        ),
        (
            "keep-nested-03",
            "",
            "submit_repair",
            _repair_arguments(2),
            "codepoint_pattern",
            "codepoint_irregular",
            "uncancelled nested call used for exact reference comparison",
        ),
    ]

    blueprints: dict[str, list[ChunkSpec]] = {}
    anchors: dict[str, int | None] = {}
    categories: dict[str, str] = {}
    for call_id, category, tool_name, arguments, tool_mode, arg_mode, _note in configs:
        specs = _specs_for_call(call_id, tool_name, arguments, tool_mode, arg_mode, rng)
        blueprints[call_id] = specs
        categories[call_id] = category
        anchors[call_id] = _select_anchor(specs, category, rng) if category else None

    max_length = max(len(specs) for specs in blueprints.values())
    cancelled: set[str] = set()

    # Round-robin fragment rounds make the stream genuinely mixed while keeping
    # each cancellation immediately after its exact anchor fragment.
    for round_index in range(max_length):
        for call_id, _category, *_rest in configs:
            specs = blueprints[call_id]
            anchor = anchors[call_id]
            if round_index >= len(specs):
                continue
            if call_id in cancelled:
                continue
            if anchor is not None and round_index > anchor:
                continue

            spec = specs[round_index]
            event = builder.add_fragment(
                call_id=call_id,
                call_fragment_index=round_index,
                stage=spec.stage,
                payload=spec.payload,
                strategy=spec.strategy,
                cut_offset=spec.cut_offset,
            )

            if anchor is not None and round_index == anchor:
                category = categories[call_id]
                builder.add_cancel(
                    call_id=call_id,
                    anchor=event,
                    category=category,
                    depth=spec.depth_after,
                    path=spec.path_after,
                    strategy=spec.strategy,
                    note=dict((item[0], item[6]) for item in configs)[call_id],
                )
                cancelled.add(call_id)

    return Scenario(
        seed=seed,
        events=builder.events,
        plans=builder.plans,
        parameters={
            "generator": "canonical_four_landing_points",
            "default_slot_limit": 16,
            "call_count": len(configs),
            "cancel_count": len(builder.plans),
            "coverage": [category.value for category in CancelCategory if category.value != "unknown"],
        },
        reference_events=_reference_events_from_blueprints(blueprints),
    )


def _reference_events_from_blueprints(
    blueprints: dict[str, list[ChunkSpec]],
) -> list[FragmentEvent]:
    """Materialize the complete untruncated one-shot reference segment."""
    reference_events: list[FragmentEvent] = []
    for call_id, specs in blueprints.items():
        for index, spec in enumerate(specs):
            reference_events.append(
                FragmentEvent(
                    event_seq=index,
                    fragment_seq=index,
                    call_id=call_id,
                    call_fragment_index=index,
                    stage=spec.stage,
                    payload=spec.payload,
                    strategy=spec.strategy,
                    cut_offset=spec.cut_offset,
                )
            )
    return reference_events


def build_capacity_scenario(
    seed: int = CAPACITY_SEED,
    max_slots: int = 8,
    call_count: int = 48,
) -> Scenario:
    """Build 48 calls around an 8-slot evening cancellation wave."""
    if call_count % max_slots != 0:
        raise ValueError("call_count must be a multiple of max_slots for this wave fixture")
    rng = random.Random(seed)
    builder = TimelineBuilder(seed)
    category_cycle = [
        CancelCategory.TOOL_NAME_MIDDLE.value,
        CancelCategory.ARGUMENTS_MIDDLE.value,
        CancelCategory.NESTED_ARGUMENTS_MIDDLE.value,
        CancelCategory.AFTER_FINISH.value,
    ]

    all_specs: list[list[ChunkSpec]] = []
    all_anchors: list[int] = []
    all_categories: list[str] = []
    for call_index in range(call_count):
        call_id = f"cap-call-{call_index:03d}"
        category = category_cycle[call_index % len(category_cycle)]
        if call_index % 2 == 0:
            arguments = _repair_arguments(call_index)
            tool_name = "submit_repair" if call_index % 4 == 0 else "社区报修"
        else:
            arguments = _appointment_arguments(call_index)
            tool_name = "book_appointment" if call_index % 4 == 1 else "社区预约登记"

        if category == CancelCategory.TOOL_NAME_MIDDLE.value:
            tool_mode = "fixed_byte_3" if call_index % 2 == 0 else "codepoint_pattern"
        else:
            tool_mode = ["fixed_byte_3", "codepoint_pattern", "byte_irregular"][call_index % 3]
        arg_mode = ["burst_mixed", "fixed_byte_4", "codepoint_irregular", "byte_irregular"][
            call_index % 4
        ]
        specs = _specs_for_call(call_id, tool_name, arguments, tool_mode, arg_mode, rng)
        anchor = _select_anchor(specs, category, rng)
        all_specs.append(specs)
        all_anchors.append(anchor)
        all_categories.append(category)

    # Initial burst: first fragment for every call determines FIFO arrival rank.
    for call_index in range(call_count):
        spec = all_specs[call_index][0]
        builder.add_fragment(
            call_id=f"cap-call-{call_index:03d}",
            call_fragment_index=0,
            stage=spec.stage,
            payload=spec.payload,
            strategy=spec.strategy,
            cut_offset=spec.cut_offset,
        )

    # Each group of max_slots is cancelled in arrival order.  A release admits
    # the next waiting group head, so admission order remains arrival order.
    for group_start in range(0, call_count, max_slots):
        for offset in range(max_slots):
            call_index = group_start + offset
            call_id = f"cap-call-{call_index:03d}"
            specs = all_specs[call_index]
            anchor = all_anchors[call_index]
            for fragment_index in range(1, anchor + 1):
                spec = specs[fragment_index]
                event = builder.add_fragment(
                    call_id=call_id,
                    call_fragment_index=fragment_index,
                    stage=spec.stage,
                    payload=spec.payload,
                    strategy=spec.strategy,
                    cut_offset=spec.cut_offset,
                )
                if fragment_index == anchor:
                    builder.add_cancel(
                        call_id=call_id,
                        anchor=event,
                        category=all_categories[call_index],
                        depth=spec.depth_after,
                        path=spec.path_after,
                        strategy=spec.strategy,
                        note=f"capacity wave group {group_start // max_slots + 1}",
                    )

    return Scenario(
        seed=seed,
        events=builder.events,
        plans=builder.plans,
        parameters={
            "generator": "capacity_cancellation_wave",
            "max_slots": max_slots,
            "call_count": call_count,
            "cancel_count": len(builder.plans),
            "queue_capacity_peak": call_count - max_slots,
        },
        reference_events=_reference_events_from_blueprints(
            {f"cap-call-{call_index:03d}": specs for call_index, specs in enumerate(all_specs)}
        ),
    )


def iter_benchmark_events(
    seed: int = DEFAULT_SEED,
    fragment_count: int = 220_000,
    call_count: int = 8,
) -> Any:
    """Yield a fixed-seed worst-ish long fragment stream without materializing it."""
    if fragment_count < 200_000:
        raise ValueError("benchmark requires at least 200000 fragments")
    rng = random.Random(seed)
    corpus = (
        "repair_report|book_appointment|社区设施服务平台|幸福里社区3栋2单元501|厨房水管漏水|"
        "社区卫生站高血压随访|嵌套参数{\"location\":{\"building\":\"3栋\"},\"items\":[{\"name\":\"检修\"}]}|"
        "突发片段等长不等长|多字节中文跨片段断裂测试|0123456789abcdef"
    ).encode("utf-8")
    # Each call is one contiguous cyclic UTF-8 byte stream.  Arbitrary cut
    # lengths may split a Chinese sequence; IncrementalUtf8 handles the split.
    positions = [0 for _ in range(call_count)]
    length_pattern = (1, 2, 3, 7, 13, 5, 11, 1, 19, 4)

    for fragment_seq in range(fragment_count):
        call_index = fragment_seq % call_count
        local_index = fragment_seq // call_count
        call_id = f"bench-call-{call_index:02d}"
        if local_index == 0:
            payload = f"tool-{call_index:02d}-repair".encode("utf-8")
            stage = Stage.TOOL_NAME.value
            strategy = "benchmark_tool"
            cut_offset = len(payload)
        else:
            size = length_pattern[(local_index + call_index * 3) % len(length_pattern)]
            start = positions[call_index]
            end = start + size
            if end <= len(corpus):
                payload = corpus[start:end]
            else:
                payload = corpus[start:] + corpus[: end - len(corpus)]
            positions[call_index] = end % len(corpus)
            stage = Stage.ARGUMENTS.value
            strategy = "benchmark_mixed_byte"
            cut_offset = None

        yield FragmentEvent(
            event_seq=fragment_seq,
            fragment_seq=fragment_seq,
            call_id=call_id,
            call_fragment_index=local_index,
            stage=stage,
            payload=payload,
            strategy=strategy,
            cut_offset=cut_offset,
        )
