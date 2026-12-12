"""Streaming dispatch ledger and final artifact writers."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from .schema import CanonicalEvent, Subscription

_UNSAFE = re.compile(r'["\\\x00-\x1f]')
_SAFE_NAME = re.compile(r"[^A-Za-z0-9_.-]+")


def jstr(value: Any) -> str:
    if value is None:
        return "null"
    text = str(value)
    if not _UNSAFE.search(text):
        return '"' + text + '"'
    return json.dumps(text, ensure_ascii=False)


def json_line(row: Mapping[str, Any]) -> str:
    return json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n"


def read_jsonl_tail(path: str | Path, limit: int) -> list[dict[str, Any]]:
    """Read at most ``limit`` complete JSONL rows from the file tail."""

    file_path = Path(path)
    if limit <= 0 or not file_path.exists():
        return []
    with open(file_path, "rb") as handle:
        handle.seek(0, os.SEEK_END)
        end = handle.tell()
        block = 64 * 1024
        position = end
        data = b""
        while position > 0 and data.count(b"\n") <= limit:
            take = min(block, position)
            position -= take
            handle.seek(position)
            data = handle.read(take) + data
            block = min(block * 2, 4 * 1024 * 1024)
        lines = data.splitlines()[-limit:]
    rows: list[dict[str, Any]] = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(value, Mapping):
            rows.append(dict(value))
    return rows


def safe_name(value: str) -> str:
    cleaned = _SAFE_NAME.sub("_", value).strip("._")
    return cleaned or "channel"


class ChannelWriter:
    """Write one compact bus dispatch row per input event.

    Row shape (all arrays are in deterministic event order)::

        {"t":123,"e":"E0001","d":[["ATT-01","SUB-A",1]],
         "x":[["MNT-01","SUB-M",1,"category_not_subscribed"]]}

    ``d`` contains ``[subscriber, subscription, delivery_sequence]`` and
    ``x`` contains ``[subscriber, subscription, decision_sequence, reason]``.
    Each terminal's received sequence is therefore the ordered ``d`` entries
    for that subscriber.  Keeping all per-event decisions on one row avoids
    duplicating event fields and is the main throughput optimization.
    """

    def __init__(
        self,
        output_dir: str | Path,
        subscriptions: Sequence[Subscription],
        *,
        resume_state: Mapping[str, Any] | None = None,
    ) -> None:
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.dispatch_path = self.output_dir / "dispatch_stream.jsonl"

        grouped: dict[str, list[Subscription]] = {}
        for subscription in subscriptions:
            grouped.setdefault(subscription.subscriber_id, []).append(subscription)
        self.rules: dict[str, list[Subscription]] = grouped
        self.channels: list[str] = sorted(grouped)
        self.channel_index = {
            channel: index for index, channel in enumerate(self.channels)
        }
        self.rule_index = {
            (channel, rule.subscription_id): index
            for channel, rules in grouped.items()
            for index, rule in enumerate(rules)
        }
        self._single_rule = {
            channel: (rules[0] if len(rules) == 1 else None)
            for channel, rules in grouped.items()
        }
        self.subscription_ids = {
            channel: [rule.subscription_id for rule in grouped[channel]]
            for channel in self.channels
        }
        self._subscriber_json = {channel: jstr(channel) for channel in self.channels}
        self._rule_json = {
            (channel, rule.subscription_id): jstr(rule.subscription_id)
            for channel, rules in grouped.items()
            for rule in rules
        }
        self.reason_codes = {
            "loom_out_of_range": "0",
            "event_type_not_subscribed": "1",
            "category_not_subscribed": "2",
            "variety_mismatch": "3",
            "not_subscribed": "4",
        }
        self._delivery_prefix = {
            (channel, rule.subscription_id): "["
            + str(self.channel_index[channel])
            + ","
            + str(self.rule_index[(channel, rule.subscription_id)])
            + ","
            for channel, rules in grouped.items()
            for rule in rules
        }
        self._filter_prefix = {
            (channel, rule.subscription_id): "["
            + str(self.channel_index[channel])
            + ","
            + str(self.rule_index[(channel, rule.subscription_id)])
            + ","
            for channel, rules in grouped.items()
            for rule in rules
        }

        self._delivery_count = {channel: 0 for channel in self.channels}
        self._decision_count = {channel: 0 for channel in self.channels}
        self._reason_counts: dict[str, dict[str, int]] = {
            channel: {} for channel in self.channels
        }
        self._dispatch_offset = 0
        self._dispatch_rows = 0
        if resume_state:
            self._restore(resume_state)
        elif self.dispatch_path.exists():
            self.dispatch_path.unlink()
        self._handle = open(
            self.dispatch_path, "a", encoding="utf-8", buffering=2 * 1024 * 1024
        )

    def _restore(self, state: Mapping[str, Any]) -> None:
        channels_state = state.get("channels", {})
        for channel, info in channels_state.items():
            if channel not in self.rules:
                continue
            self._delivery_count[channel] = int(info.get("delivered", 0))
            self._decision_count[channel] = int(info.get("filtered", 0))
            self._reason_counts[channel] = {
                str(k): int(v) for k, v in info.get("reason_counts", {}).items()
            }
        dispatch = state.get("dispatch", {})
        offset = int(dispatch.get("offset", 0))
        if self.dispatch_path.exists():
            if self.dispatch_path.stat().st_size < offset:
                offset = 0
            with open(self.dispatch_path, "r+b") as handle:
                handle.truncate(offset)
        else:
            offset = 0
        self._dispatch_offset = offset
        self._dispatch_rows = int(dispatch.get("rows", 0))

    def process(self, event: CanonicalEvent, loom_num: int | None = None) -> None:
        lowered = (
            event.category.lower(),
            event.event_type.lower(),
            event.raw_type.lower(),
            event.variety.lower(),
        )
        delivered_fragments: list[str] = []
        filtered_fragments: list[str] = []
        for channel in self.channels:
            single = self._single_rule[channel]
            if single is not None:
                reason = single.match_reason(event, loom_num, lowered)
                if reason is None:
                    sequence = self._delivery_count[channel] + 1
                    self._delivery_count[channel] = sequence
                    delivered_fragments.append(
                        self._delivery_prefix[(channel, single.subscription_id)]
                        + str(sequence)
                        + "]"
                    )
                else:
                    decision = self._decision_count[channel] + 1
                    self._decision_count[channel] = decision
                    self._reason_counts[channel][reason] = (
                        self._reason_counts[channel].get(reason, 0) + 1
                    )
                    filtered_fragments.append(
                        self._filter_prefix[(channel, single.subscription_id)]
                        + str(decision)
                        + ","
                        + self.reason_codes.get(reason, "4")
                        + "]"
                    )
                continue

            matched_rule = None
            first_rule = None
            first_reason = "not_subscribed"
            for rule in self.rules[channel]:
                reason = rule.match_reason(event, loom_num, lowered)
                if reason is None:
                    matched_rule = rule
                    break
                if first_rule is None:
                    first_rule = rule
                    first_reason = reason

            if matched_rule is not None:
                sequence = self._delivery_count[channel] + 1
                self._delivery_count[channel] = sequence
                delivered_fragments.append(
                    self._delivery_prefix[(channel, matched_rule.subscription_id)]
                    + str(sequence)
                    + "]"
                )
            else:
                decision = self._decision_count[channel] + 1
                self._decision_count[channel] = decision
                primary_reason = first_reason
                self._reason_counts[channel][primary_reason] = (
                    self._reason_counts[channel].get(primary_reason, 0) + 1
                )
                rule_id = first_rule.subscription_id if first_rule is not None else ""
                prefix = self._filter_prefix.get(
                    (channel, rule_id),
                    "[" + str(self.channel_index[channel]) + ",-1,",
                )
                filtered_fragments.append(
                    prefix
                    + str(decision)
                    + ","
                    + self.reason_codes.get(primary_reason, "4")
                    + "]"
                )
        self._dispatch_rows += 1
        self._handle.write(
            '{"t":'
            + str(event.time)
            + ',"e":'
            + jstr(event.event_id)
            + ',"d":['
            + ",".join(delivered_fragments)
            + '],"x":['
            + ",".join(filtered_fragments)
            + "]}\n"
        )

    def checkpoint_state(self) -> dict[str, Any]:
        self._handle.flush()
        self._dispatch_offset = self._handle.tell()
        state: dict[str, Any] = {}
        for channel in self.channels:
            state[channel] = {
                "delivered": self._delivery_count[channel],
                "filtered": self._decision_count[channel],
                "reason_counts": dict(self._reason_counts[channel]),
            }
        return {
            "channels": state,
            "dispatch": {
                "offset": self._dispatch_offset,
                "rows": self._dispatch_rows,
            },
        }

    def close(self) -> None:
        if getattr(self, "_handle", None) is not None:
            self._handle.close()
            self._handle = None

    def summary(self) -> dict[str, Any]:
        rows = []
        for channel in self.channels:
            rows.append(
                {
                    "subscriber_id": channel,
                    "channel_index": self.channel_index[channel],
                    "subscription_ids": self.subscription_ids[channel],
                    "delivered": self._delivery_count[channel],
                    "filtered": self._decision_count[channel],
                    "filter_reasons": dict(sorted(self._reason_counts[channel].items())),
                }
            )
        return {
            "schema": "loom-dispatch-manifest-v2",
            "dispatch_file": self.dispatch_path.name,
            "dispatch_row_shape": {
                "t": "logical_time",
                "e": "event_id",
                "d": "[channel_index, subscription_index, delivery_sequence]",
                "x": "[channel_index, subscription_index, decision_sequence, reason_code]",
                "reason_codes": self.reason_codes,
            },
            "channels": rows,
            "total_delivered": sum(self._delivery_count.values()),
            "total_filtered": sum(self._decision_count.values()),
            "dispatch_event_rows": self._dispatch_rows,
        }


def write_json(path: str | Path, value: Any) -> None:
    file_path = Path(path)
    file_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = file_path.with_suffix(file_path.suffix + ".tmp")
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, separators=(",", ":"))
        handle.write("\n")
    os.replace(temporary, file_path)


def write_jsonl(path: str | Path, rows: Iterable[Mapping[str, Any]]) -> int:
    file_path = Path(path)
    file_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = file_path.with_suffix(file_path.suffix + ".tmp")
    count = 0
    with open(temporary, "w", encoding="utf-8", buffering=1024 * 1024) as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")))
            handle.write("\n")
            count += 1
    os.replace(temporary, file_path)
    return count
