"""Shared deterministic data models and canonical group-key encoding."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Iterable, List, Sequence, Tuple


GROUP_KEY_SEPARATOR = "\x1f"
DISPLAY_SEPARATOR = "/"


@dataclass(frozen=True, slots=True)
class DetectionRecord:
    component_id: str
    channel_no: int
    detected_at: str
    amplitude: int
    defect_flag: int

    def to_dict(self) -> dict:
        return {
            "component_id": self.component_id,
            "channel_no": self.channel_no,
            "detected_at": self.detected_at,
            "amplitude": self.amplitude,
            "defect_flag": self.defect_flag,
        }

    @classmethod
    def from_dict(cls, value: dict) -> "DetectionRecord":
        return cls(
            component_id=str(value["component_id"]),
            channel_no=int(value["channel_no"]),
            detected_at=str(value["detected_at"]),
            amplitude=int(value["amplitude"]),
            defect_flag=int(value["defect_flag"]),
        )


@dataclass(frozen=True, slots=True)
class GroupValue:
    count: int
    amplitude_sum: int

    def to_dict(self) -> dict:
        return {"count": self.count, "amplitude_sum": self.amplitude_sum}


GroupKey = Tuple[object, ...]


def normalize_group_mode(group_key_mode: str) -> str:
    aliases = {
        "component_channel": "component_channel",
        "component+channel": "component_channel",
        "channel_component": "channel_component",
        "component": "component",
        "channel": "channel",
    }
    return aliases.get(group_key_mode, group_key_mode)


def make_group_key(record: DetectionRecord, group_key_mode: str) -> GroupKey:
    mode = normalize_group_mode(group_key_mode)
    if mode == "component_channel":
        return (record.component_id, record.channel_no)
    if mode == "channel_component":
        return (record.channel_no, record.component_id)
    if mode == "component":
        return (record.component_id,)
    if mode == "channel":
        return (record.channel_no,)
    raise ValueError("unsupported group key mode")


def group_key_bytes(key: GroupKey, group_key_mode: str) -> bytes:
    mode = normalize_group_mode(group_key_mode)
    parts = [mode.encode("utf-8")]
    for part in key:
        if isinstance(part, int):
            parts.append(f"{part:012d}".encode("ascii"))
        else:
            parts.append(str(part).encode("utf-8"))
    return GROUP_KEY_SEPARATOR.encode("ascii").join(parts)


def group_key_text(key: GroupKey, group_key_mode: str) -> str:
    mode = normalize_group_mode(group_key_mode)
    if mode in ("component_channel", "channel_component"):
        component_id, channel_no = key
        return f"{component_id}{DISPLAY_SEPARATOR}CH-{channel_no:04d}"
    if mode == "component":
        return str(key[0])
    if mode == "channel":
        return f"CH-{int(key[0]):04d}"
    return DISPLAY_SEPARATOR.join(str(part) for part in key)


def record_sort_key(record: DetectionRecord, group_key_mode: str) -> tuple:
    return (
        group_key_bytes(make_group_key(record, group_key_mode), group_key_mode),
        record.detected_at,
        record.component_id,
        record.channel_no,
        record.amplitude,
        record.defect_flag,
    )


def sorted_group_items(
    values: Dict[GroupKey, GroupValue], group_key_mode: str
) -> List[Tuple[GroupKey, GroupValue]]:
    return sorted(
        values.items(),
        key=lambda item: group_key_bytes(item[0], group_key_mode),
    )


def aggregate_records(
    records: Iterable[DetectionRecord], group_key_mode: str
) -> Dict[GroupKey, GroupValue]:
    values: Dict[GroupKey, GroupValue] = {}
    for record in records:
        key = make_group_key(record, group_key_mode)
        previous = values.get(key)
        if previous is None:
            values[key] = GroupValue(1, record.amplitude)
        else:
            values[key] = GroupValue(
                previous.count + 1, previous.amplitude_sum + record.amplitude
            )
    return values


def group_results_payload(
    values: Dict[GroupKey, GroupValue],
    group_key_mode: str,
    source_path: Sequence[str] | None = None,
) -> List[dict]:
    """Return stable JSON-ready per-group results.

    ``source_path`` is a metadata-only path from the result root. It is kept as
    a list of components to avoid platform-specific separators in persisted data.
    """

    payload: List[dict] = []
    for key, value in sorted_group_items(values, group_key_mode):
        entry = {
            "group_key": group_key_text(key, group_key_mode),
            "key_bytes": len(group_key_bytes(key, group_key_mode)),
            "count": value.count,
            "amplitude_sum": value.amplitude_sum,
        }
        if source_path is not None:
            entry["source"] = list(source_path)
        payload.append(entry)
    return payload
