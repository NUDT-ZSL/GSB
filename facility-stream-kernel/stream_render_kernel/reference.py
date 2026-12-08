"""Independent one-shot whole-segment reference rendering truth."""

from __future__ import annotations

import json
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any, Iterable

from .events import FragmentEvent, Stage


@dataclass(frozen=True, slots=True)
class ReferenceCall:
    call_id: str
    tool_name: str
    arguments: dict[str, Any] | None
    complete_render: str
    stream_text: str
    fragment_count: int
    rendered_bytes: int
    tool_bytes: int
    argument_bytes: int
    finish_count: int
    fragment_refs: list[dict[str, Any]]
    reference_complete: bool = True
    parse_error: str | None = None


def build_reference(events: Iterable[Any]) -> dict[str, Any]:
    """Assemble each call's complete fragments and render it in one pass.

    This is deliberately independent of the online slot kernel: it groups the
    complete ordered byte segments, decodes the concatenated UTF-8, parses the
    complete argument JSON and reports the per-fragment audit units.
    """
    grouped: "OrderedDict[str, list[FragmentEvent]]" = OrderedDict()
    for event in events:
        if isinstance(event, FragmentEvent):
            grouped.setdefault(event.call_id, []).append(event)

    calls: dict[str, ReferenceCall] = {}
    for call_id, fragments in grouped.items():
        tool_payload = b"".join(
            fragment.payload for fragment in fragments if fragment.stage == Stage.TOOL_NAME.value
        )
        argument_payload = b"".join(
            fragment.payload for fragment in fragments if fragment.stage == Stage.ARGUMENTS.value
        )
        finish_count = sum(1 for fragment in fragments if fragment.is_finish)
        tool_name = tool_payload.decode("utf-8") if tool_payload else ""
        arguments: dict[str, Any] | None = None
        parse_error: str | None = None
        if argument_payload:
            try:
                arguments = json.loads(argument_payload.decode("utf-8"))
            except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                parse_error = f"{type(exc).__name__}: {exc}"

        stream_text = tool_payload.decode("utf-8", errors="replace") + argument_payload.decode(
            "utf-8", errors="replace"
        )
        if arguments is None:
            complete_render = stream_text
        else:
            rendered_arguments = json.dumps(
                arguments, ensure_ascii=False, indent=2, sort_keys=True
            )
            complete_render = f"工具调用：{tool_name}\n参数整段渲染：\n{rendered_arguments}"

        fragment_refs = [
            {
                "fragment_seq": fragment.fragment_seq,
                "call_fragment_index": fragment.call_fragment_index,
                "stage": fragment.stage,
                "bytes": len(fragment.payload),
                "strategy": fragment.strategy,
                "decoded_preview": fragment.payload.decode("utf-8", errors="replace"),
            }
            for fragment in fragments
        ]
        calls[call_id] = ReferenceCall(
            call_id=call_id,
            tool_name=tool_name,
            arguments=arguments,
            complete_render=complete_render,
            stream_text=stream_text,
            fragment_count=len(fragments),
            rendered_bytes=sum(len(fragment.payload) for fragment in fragments),
            tool_bytes=len(tool_payload),
            argument_bytes=len(argument_payload),
            finish_count=finish_count,
            fragment_refs=fragment_refs,
            reference_complete=arguments is not None,
            parse_error=parse_error,
        )

    return {
        "truth_kind": "whole_segment_one_shot_reference",
        "call_order": list(calls),
        "calls": {call_id: _reference_to_dict(call) for call_id, call in calls.items()},
    }


def _reference_to_dict(call: ReferenceCall) -> dict[str, Any]:
    return {
        "call_id": call.call_id,
        "tool_name": call.tool_name,
        "arguments": call.arguments,
        "complete_render": call.complete_render,
        "stream_text": call.stream_text,
        "fragment_count": call.fragment_count,
        "rendered_bytes": call.rendered_bytes,
        "tool_bytes": call.tool_bytes,
        "argument_bytes": call.argument_bytes,
        "finish_count": call.finish_count,
        "fragment_refs": call.fragment_refs,
        "reference_complete": call.reference_complete,
        "parse_error": call.parse_error,
    }


def expected_prefix(
    reference: dict[str, Any],
    call_id: str,
    through_fragment_seq: int,
) -> dict[str, int]:
    call = reference["calls"][call_id]
    refs = [
        ref
        for ref in call["fragment_refs"]
        if ref["fragment_seq"] <= through_fragment_seq
    ]
    return {
        "fragment_count": len(refs),
        "rendered_bytes": sum(int(ref["bytes"]) for ref in refs),
    }
