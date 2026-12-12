"""Input normalization and field aliases.

Real workshop exports rarely agree on column spelling.  This module accepts
English, snake_case, camelCase and the common Chinese labels used by the
workstation terminals, and emits one compact canonical representation.
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import re
from collections.abc import Iterable as AbcIterable, Mapping as AbcMapping
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping


EVENT_TASK_ISSUE = "task_issue"
EVENT_BEAM_CHANGE = "beam_change"
EVENT_TASK_COMPLETE = "task_complete"
EVENT_TASK_CANCEL = "task_cancel"
EVENT_TASK_SUSPEND = "task_suspend"
EVENT_TASK_RESUME = "task_resume"
EVENT_WARP_BREAK = "warp_break"
EVENT_WEFT_BREAK = "weft_break"
EVENT_MACHINE_STOP = "machine_stop"
EVENT_MAINTENANCE_START = "maintenance_start"
EVENT_MAINTENANCE_COMPLETE = "maintenance_complete"
EVENT_OTHER = "other"

TASK_TYPES = {
    EVENT_TASK_ISSUE,
    EVENT_BEAM_CHANGE,
    EVENT_TASK_COMPLETE,
    EVENT_TASK_CANCEL,
    EVENT_TASK_SUSPEND,
    EVENT_TASK_RESUME,
}
FAULT_TYPES = {
    EVENT_WARP_BREAK,
    EVENT_WEFT_BREAK,
    EVENT_MACHINE_STOP,
    EVENT_MAINTENANCE_START,
    EVENT_MAINTENANCE_COMPLETE,
}
STOP_OPEN_TYPES = {EVENT_WARP_BREAK, EVENT_WEFT_BREAK, EVENT_MACHINE_STOP}


def text(value: Any, default: str = "") -> str:
    if value is None:
        return default
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int, float)):
        return str(value)
    return str(value).strip()


def first_value(obj: Mapping[str, Any], names: Iterable[str], default: Any = None) -> Any:
    for name in names:
        value = obj.get(name)
        if value is not None:
            return value
    lowered = None
    for name in names:
        if lowered is None:
            lowered = {str(k).strip().lower(): v for k, v in obj.items()}
        value = lowered.get(name.lower())
        if value is not None:
            return value
    return default


def logical_time(value: Any) -> int:
    if value is None:
        return 0
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    raw = str(value).strip()
    if not raw:
        return 0
    try:
        return int(raw)
    except ValueError:
        pass
    try:
        return int(float(raw))
    except ValueError:
        pass
    normalized = raw.replace("Z", "+00:00")
    try:
        parsed = _dt.datetime.fromisoformat(normalized)
        return int(parsed.timestamp() * 1_000_000)
    except ValueError:
        digest = hashlib.blake2b(raw.encode("utf-8"), digest_size=8).digest()
        return int.from_bytes(digest, "big") & ((1 << 53) - 1)


def loom_number(loom_id: str) -> int:
    """Return a stable numeric part for range subscriptions.

    ``L-0042``, ``loom42`` and ``42`` all map to 42.  A non-numeric identifier
    falls back to a deterministic large integer so it remains filterable.
    """

    matches = re.findall(r"\d+", loom_id or "")
    if matches:
        try:
            return int(matches[-1])
        except ValueError:
            pass
    digest = hashlib.blake2b(loom_id.encode("utf-8"), digest_size=8).digest()
    return 2_000_000_000 + (int.from_bytes(digest, "big") % 1_000_000_000)


_TYPE_ALIASES = {
    "task_issue": EVENT_TASK_ISSUE,
    "task_issued": EVENT_TASK_ISSUE,
    "task_started": EVENT_TASK_ISSUE,
    "issue": EVENT_TASK_ISSUE,
    "taskstart": EVENT_TASK_ISSUE,
    "task_start": EVENT_TASK_ISSUE,
    "dispatch": EVENT_TASK_ISSUE,
    "assign": EVENT_TASK_ISSUE,
    "allocate": EVENT_TASK_ISSUE,
    "下达": EVENT_TASK_ISSUE,
    "任务下达": EVENT_TASK_ISSUE,
    "派发": EVENT_TASK_ISSUE,
    "task_beam_change": EVENT_BEAM_CHANGE,
    "beam_change": EVENT_BEAM_CHANGE,
    "beam_changed": EVENT_BEAM_CHANGE,
    "change_beam": EVENT_BEAM_CHANGE,
    "warp_change": EVENT_BEAM_CHANGE,
    "change_axis": EVENT_BEAM_CHANGE,
    "换轴": EVENT_BEAM_CHANGE,
    "换经轴": EVENT_BEAM_CHANGE,
    "task_complete": EVENT_TASK_COMPLETE,
    "task_completed": EVENT_TASK_COMPLETE,
    "complete": EVENT_TASK_COMPLETE,
    "finish": EVENT_TASK_COMPLETE,
    "done": EVENT_TASK_COMPLETE,
    "任务完成": EVENT_TASK_COMPLETE,
    "完成": EVENT_TASK_COMPLETE,
    "task_cancel": EVENT_TASK_CANCEL,
    "task_cancelled": EVENT_TASK_CANCEL,
    "task_canceled": EVENT_TASK_CANCEL,
    "cancel": EVENT_TASK_CANCEL,
    "revoke": EVENT_TASK_CANCEL,
    "撤销": EVENT_TASK_CANCEL,
    "task_suspend": EVENT_TASK_SUSPEND,
    "suspend": EVENT_TASK_SUSPEND,
    "hold": EVENT_TASK_SUSPEND,
    "挂起": EVENT_TASK_SUSPEND,
    "task_resume": EVENT_TASK_RESUME,
    "resume": EVENT_TASK_RESUME,
    "恢复": EVENT_TASK_RESUME,
    "warp_break": EVENT_WARP_BREAK,
    "warp_broken": EVENT_WARP_BREAK,
    "broken_warp": EVENT_WARP_BREAK,
    "warp_end": EVENT_WARP_BREAK,
    "warp_stop": EVENT_WARP_BREAK,
    "断经": EVENT_WARP_BREAK,
    "weft_break": EVENT_WEFT_BREAK,
    "weft_broken": EVENT_WEFT_BREAK,
    "broken_weft": EVENT_WEFT_BREAK,
    "weft_end": EVENT_WEFT_BREAK,
    "weft_stop": EVENT_WEFT_BREAK,
    "断纬": EVENT_WEFT_BREAK,
    "machine_stop": EVENT_MACHINE_STOP,
    "machine_stopped": EVENT_MACHINE_STOP,
    "loom_stop": EVENT_MACHINE_STOP,
    "stop": EVENT_MACHINE_STOP,
    "halt": EVENT_MACHINE_STOP,
    "park": EVENT_MACHINE_STOP,
    "停车": EVENT_MACHINE_STOP,
    "maintenance_start": EVENT_MAINTENANCE_START,
    "repair_start": EVENT_MAINTENANCE_START,
    "service_start": EVENT_MAINTENANCE_START,
    "保全开始": EVENT_MAINTENANCE_START,
    "maintenance_complete": EVENT_MAINTENANCE_COMPLETE,
    "maintenance_completed": EVENT_MAINTENANCE_COMPLETE,
    "maintenance_done": EVENT_MAINTENANCE_COMPLETE,
    "repair_complete": EVENT_MAINTENANCE_COMPLETE,
    "repair_done": EVENT_MAINTENANCE_COMPLETE,
    "service_complete": EVENT_MAINTENANCE_COMPLETE,
    "保全完工": EVENT_MAINTENANCE_COMPLETE,
    "保全完成": EVENT_MAINTENANCE_COMPLETE,
}


def normalize_event_type(value: Any) -> str:
    if isinstance(value, str):
        raw = value.strip().lower()
    else:
        raw = text(value).lower()
    direct = _TYPE_ALIASES.get(raw)
    if direct is not None:
        return direct
    compact = re.sub(r"[\s\-./]+", "_", raw).strip("_")
    no_underscore = compact.replace("_", "")
    return (
        _TYPE_ALIASES.get(compact)
        or _TYPE_ALIASES.get(no_underscore)
        or EVENT_OTHER
    )


def event_category(event_type: str, raw_category: str = "") -> str:
    if event_type in TASK_TYPES:
        return "task"
    if event_type in FAULT_TYPES:
        return "fault"
    category = text(raw_category).lower()
    if category in {"task", "work", "job", "任务"}:
        return "task"
    if category in {"fault", "stop", "maintenance", "故障", "停机", "保全"}:
        return "fault"
    return "other"


EVENT_FIELDS = (
    "event_id",
    "source_id",
    "event_type",
    "raw_type",
    "category",
    "loom_id",
    "axis_id",
    "position",
    "task_id",
    "variety",
    "fault_key",
    "related_id",
    "dedup_key",
)

FIELD_SEP = "\x1f"


def _clean_field(value: Any) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        value = str(value)
    value = value.strip()
    if (
        FIELD_SEP in value
        or "\r" in value
        or "\n" in value
        or "\t" in value
    ):
        return (
            value.replace(FIELD_SEP, " ")
            .replace("\r", " ")
            .replace("\n", " ")
            .replace("\t", " ")
        )
    return value


@dataclass(slots=True)
class CanonicalEvent:
    time: int
    values: tuple[str, ...]

    @property
    def event_id(self) -> str:
        return self.values[0]

    @property
    def source_id(self) -> str:
        return self.values[1]

    @property
    def event_type(self) -> str:
        return self.values[2]

    @property
    def raw_type(self) -> str:
        return self.values[3]

    @property
    def category(self) -> str:
        return self.values[4]

    @property
    def loom_id(self) -> str:
        return self.values[5]

    @property
    def axis_id(self) -> str:
        return self.values[6]

    @property
    def position(self) -> str:
        return self.values[7]

    @property
    def task_id(self) -> str:
        return self.values[8]

    @property
    def variety(self) -> str:
        return self.values[9]

    @property
    def fault_key(self) -> str:
        return self.values[10]

    @property
    def related_id(self) -> str:
        return self.values[11]

    @property
    def dedup_key(self) -> str:
        return self.values[12]

    def to_body(self) -> bytes:
        return FIELD_SEP.join(self.values).encode("utf-8")


def normalize_event(obj: Mapping[str, Any]) -> CanonicalEvent:
    # Fast path for the canonical contract used by local workstation exports
    # and by the bundled generator.  Alias handling remains on the slower path.
    if (
        "event_type" in obj
        and "loom_id" in obj
        and "logical_time" in obj
        and not isinstance(obj.get("payload"), AbcMapping)
        and not isinstance(obj.get("data"), AbcMapping)
        and not isinstance(obj.get("message"), AbcMapping)
        and not isinstance(obj.get("event"), AbcMapping)
    ):
        return _normalize_fast_event(obj)

    # Some exporters wrap the business fields in a payload/message object.
    merged: Mapping[str, Any] = obj
    wrappers = [
        obj.get(wrapper_name)
        for wrapper_name in ("payload", "data", "message", "event")
    ]
    if any(isinstance(wrapped, AbcMapping) for wrapped in wrappers):
        combined: dict[str, Any] = {}
        for wrapped in wrappers:
            if isinstance(wrapped, AbcMapping):
                combined.update(wrapped)
        combined.update(obj)
        merged = combined

    raw_type = text(
        first_value(
            merged,
            ("event_type", "eventType", "type", "kind", "event_kind", "事件类型", "事件类别"),
        )
    )
    normalized_type = normalize_event_type(raw_type)
    raw_category = text(
        first_value(merged, ("category", "event_category", "类别", "事件大类"))
    )
    category = event_category(normalized_type, raw_category)

    event_id = text(
        first_value(
            merged,
            ("event_id", "eventId", "id", "uuid", "事件编号", "事件标识"),
        )
    )
    source_id = text(
        first_value(
            merged,
            ("source_id", "sourceId", "source", "reporter", "来源标识", "来源"),
        )
    )
    loom_id = text(
        first_value(
            merged,
            ("loom_id", "loomId", "loom", "machine_id", "machine", "织机编号", "织机号", "机台号"),
        )
    )
    axis_id = text(
        first_value(
            merged,
            ("axis_id", "axisId", "beam_id", "beamId", "warp_beam_id", "axis", "轴位号", "轴位"),
        )
    )
    position = text(
        first_value(merged, ("position", "slot", "location", "轴位序号", "位置"))
    )
    task_id = text(
        first_value(
            merged,
            ("task_id", "taskId", "work_id", "job_id", "task", "任务编号", "任务标识"),
        )
    )
    variety = text(
        first_value(
            merged,
            ("variety", "product", "product_code", "fabric", "style", "品种", "品种编号", "织物品种"),
        )
    )
    fault_key = text(
        first_value(
            merged,
            (
                "fault_id",
                "faultId",
                "incident_id",
                "incidentId",
                "stop_id",
                "stopId",
                "故障编号",
                "停机编号",
            ),
        )
    )
    related_id = text(
        first_value(
            merged,
            (
                "related_id",
                "relatedId",
                "duplicate_of",
                "duplicateOf",
                "source_event_id",
                "maintenance_id",
                "关联编号",
            ),
        )
    )

    if not event_id:
        signature = {
            "time": logical_time(
                first_value(merged, ("logical_time", "logicalTime", "time", "tick", "timestamp", "逻辑时刻"))
            ),
            "type": normalized_type,
            "loom": loom_id,
            "axis": axis_id,
            "task": task_id,
            "fault": fault_key,
            "source": source_id,
        }
        event_id = "GEN-" + hashlib.blake2b(
            json.dumps(signature, sort_keys=True, ensure_ascii=False).encode("utf-8"),
            digest_size=12,
        ).hexdigest()

    dedup_key = related_id
    if not dedup_key:
        if fault_key:
            dedup_key = f"{fault_key}|{normalized_type}"
        elif task_id and normalized_type in TASK_TYPES:
            dedup_key = f"{task_id}|{normalized_type}|{axis_id}"
        else:
            dedup_key = event_id

    fields = (
        _clean_field(event_id),
        _clean_field(source_id),
        _clean_field(normalized_type),
        _clean_field(raw_type),
        _clean_field(category),
        _clean_field(loom_id),
        _clean_field(axis_id),
        _clean_field(position),
        _clean_field(task_id),
        _clean_field(variety),
        _clean_field(fault_key),
        _clean_field(related_id),
        _clean_field(dedup_key),
    )
    return CanonicalEvent(
        logical_time(
            first_value(
                merged,
                (
                    "logical_time",
                    "logicalTime",
                    "time",
                    "tick",
                    "timestamp",
                    "event_time",
                    "逻辑时刻",
                    "时刻",
                ),
            )
        ),
        fields,
    )


def _normalize_fast_event(obj: Mapping[str, Any]) -> CanonicalEvent:
    raw_type = _clean_field(obj.get("event_type"))
    normalized_type = normalize_event_type(raw_type)
    category = event_category(
        normalized_type,
        _clean_field(obj.get("category") or obj.get("event_category") or ""),
    )
    event_id = _clean_field(obj.get("event_id") or obj.get("id") or obj.get("uuid") or "")
    source_id = _clean_field(obj.get("source_id") or obj.get("source") or "")
    loom_id = _clean_field(obj.get("loom_id") or obj.get("loom") or "")
    axis_id = _clean_field(
        obj.get("axis_id")
        or obj.get("beam_id")
        or obj.get("axis")
        or ""
    )
    position = _clean_field(obj.get("position") or obj.get("slot") or "")
    task_id = _clean_field(obj.get("task_id") or obj.get("task") or "")
    variety = _clean_field(
        obj.get("variety")
        or obj.get("product")
        or obj.get("product_code")
        or ""
    )
    fault_key = _clean_field(
        obj.get("fault_id")
        or obj.get("incident_id")
        or obj.get("stop_id")
        or ""
    )
    related_id = _clean_field(
        obj.get("related_id")
        or obj.get("duplicate_of")
        or obj.get("source_event_id")
        or obj.get("maintenance_id")
        or ""
    )
    event_time = logical_time(obj.get("logical_time"))
    if not event_id:
        signature = (
            str(event_time)
            + "|"
            + normalized_type
            + "|"
            + loom_id
            + "|"
            + axis_id
            + "|"
            + task_id
            + "|"
            + fault_key
            + "|"
            + source_id
        )
        event_id = "GEN-" + hashlib.blake2b(
            signature.encode("utf-8"), digest_size=12
        ).hexdigest()
    dedup_key = related_id
    if not dedup_key:
        if fault_key:
            dedup_key = fault_key + "|" + normalized_type
        elif task_id and normalized_type in TASK_TYPES:
            dedup_key = task_id + "|" + normalized_type + "|" + axis_id
        else:
            dedup_key = event_id
    return CanonicalEvent(
        event_time,
        (
            event_id,
            source_id,
            normalized_type,
            raw_type,
            category,
            loom_id,
            axis_id,
            position,
            task_id,
            variety,
            fault_key,
            related_id,
            _clean_field(dedup_key),
        ),
    )


@dataclass(slots=True)
class LoomConfig:
    loom_id: str
    variety: str = ""
    initial_axes: list[tuple[str, str]] = field(default_factory=list)
    position_axes: dict[str, str] = field(default_factory=dict)
    attributes: dict[str, str] = field(default_factory=dict)

    @property
    def number(self) -> int:
        return loom_number(self.loom_id)


def normalize_loom(obj: Mapping[str, Any]) -> LoomConfig:
    merged: dict[str, Any] = {}
    for wrapper_name in ("payload", "data", "loom"):
        wrapped = obj.get(wrapper_name)
        if isinstance(wrapped, Mapping):
            merged.update(wrapped)
    merged.update(obj)
    loom_id = text(
        first_value(
            merged,
            ("loom_id", "loomId", "loom", "machine_id", "machine", "id", "织机编号", "织机号"),
        )
    )
    variety = text(
        first_value(
            merged,
            ("variety", "product", "product_code", "fabric", "品种", "织物品种"),
        )
    )

    axes_raw = first_value(
        merged,
        ("axes", "axis_ids", "beam_ids", "beams", "warp_beams", "轴位", "轴位清单"),
        [],
    )
    initial_axes: list[tuple[str, str]] = []
    position_axes: dict[str, str] = {}
    if isinstance(axes_raw, Mapping):
        iterable = [{"axis_id": k, "position": v} for k, v in axes_raw.items()]
    elif isinstance(axes_raw, str):
        iterable = [{"axis_id": x.strip()} for x in re.split(r"[,;，；|\s]+", axes_raw) if x.strip()]
    elif isinstance(axes_raw, Iterable):
        iterable = list(axes_raw)
    else:
        iterable = []
    for index, item in enumerate(iterable, 1):
        if isinstance(item, Mapping):
            axis_id = text(
                first_value(item, ("axis_id", "beam_id", "axis", "id", "轴位号", "轴位"))
            )
            position = text(
                first_value(item, ("position", "slot", "轴位序号", "位置"), str(index))
            )
        else:
            axis_id = text(item)
            position = str(index)
        if axis_id:
            initial_axes.append((axis_id, position))
            position_axes[position] = axis_id

    occupancies_raw = first_value(merged, ("occupancies", "occupancy", "占用"), [])
    if isinstance(occupancies_raw, Iterable) and not isinstance(occupancies_raw, (str, bytes, Mapping)):
        for item in occupancies_raw:
            if not isinstance(item, Mapping):
                continue
            axis_id = text(first_value(item, ("axis_id", "beam_id", "axis", "轴位号", "轴位")))
            position = text(first_value(item, ("position", "slot", "位置"), ""))
            if axis_id and all(axis_id != axis for axis, _ in initial_axes):
                initial_axes.append((axis_id, position))
                if position:
                    position_axes[position] = axis_id

    attrs = {}
    for key, value in merged.items():
        if key not in {"axes", "axis_ids", "beam_ids", "beams", "occupancies"}:
            attrs[str(key)] = text(value)
    return LoomConfig(
        loom_id=loom_id,
        variety=variety,
        initial_axes=initial_axes,
        position_axes=position_axes,
        attributes=attrs,
    )


def _as_set(value: Any) -> set[str]:
    if value is None:
        return set()
    if isinstance(value, str):
        return {
            item.strip().lower()
            for item in re.split(r"[,;，；|]+", value)
            if item.strip()
        }
    if isinstance(value, Iterable):
        return {text(item).lower() for item in value if text(item)}
    return {text(value).lower()}


@dataclass(slots=True)
class Subscription:
    subscription_id: str
    subscriber_id: str
    terminal_type: str
    loom_min: int | None
    loom_max: int | None
    loom_ids: set[str]
    categories: set[str]
    event_types: set[str]
    varieties: set[str]

    def matches(
        self,
        event: CanonicalEvent,
        loom_num: int | None = None,
        lowered: tuple[str, str, str, str] | None = None,
    ) -> tuple[bool, list[str]]:
        reason = self.match_reason(event, loom_num, lowered)
        if reason is None:
            return True, []
        return False, [reason]

    def match_reason(
        self,
        event: CanonicalEvent,
        loom_num: int | None = None,
        lowered: tuple[str, str, str, str] | None = None,
    ) -> str | None:
        if lowered is None:
            lowered = (
                event.category.lower(),
                event.event_type.lower(),
                event.raw_type.lower(),
                event.variety.lower(),
            )
        category_l, event_type_l, raw_type_l, variety_l = lowered
        number = loom_num if loom_num is not None else loom_number(event.loom_id)
        if self.loom_ids and event.loom_id not in self.loom_ids and str(number) not in self.loom_ids:
            return "loom_out_of_range"
        elif not self.loom_ids:
            if self.loom_min is not None and number < self.loom_min:
                return "loom_out_of_range"
            if self.loom_max is not None and number > self.loom_max:
                return "loom_out_of_range"

        if self.event_types:
            if event_type_l not in self.event_types and raw_type_l not in self.event_types:
                return "event_type_not_subscribed"
        elif self.categories and "*" not in self.categories:
            if (
                category_l not in self.categories
                and event_type_l not in self.categories
                and raw_type_l not in self.categories
            ):
                return "category_not_subscribed"

        if self.varieties and "*" not in self.varieties and variety_l not in self.varieties:
            return "variety_mismatch"
        return None


def normalize_subscription(obj: Mapping[str, Any]) -> Subscription:
    merged: dict[str, Any] = {}
    for wrapper_name in ("payload", "data", "subscription"):
        wrapped = obj.get(wrapper_name)
        if isinstance(wrapped, Mapping):
            merged.update(wrapped)
    merged.update(obj)
    subscriber_id = text(
        first_value(
            merged,
            (
                "subscriber_id",
                "subscriberId",
                "terminal_id",
                "terminalId",
                "workstation_id",
                "station_id",
                "工位终端",
                "终端编号",
            ),
        )
    )
    subscription_id = text(
        first_value(
            merged,
            ("subscription_id", "subscriptionId", "rule_id", "订阅编号", "订阅声明"),
        ),
        subscriber_id or "SUB",
    )
    terminal_type = text(
        first_value(merged, ("terminal_type", "role", "workstation_type", "工位类型", "终端类型"))
    )

    loom_min = first_value(merged, ("loom_min", "min_loom", "loom_from", "织机起", "最小织机号"))
    loom_max = first_value(merged, ("loom_max", "max_loom", "loom_to", "织机止", "最大织机号"))
    loom_range = first_value(merged, ("loom_range", "织机范围", "range"))
    if loom_range is not None:
        if isinstance(loom_range, Mapping):
            loom_min = first_value(loom_range, ("min", "from", "start", "loom_min"), loom_min)
            loom_max = first_value(loom_range, ("max", "to", "end", "loom_max"), loom_max)
        else:
            parts = re.findall(r"\d+", text(loom_range))
            if len(parts) >= 2:
                loom_min, loom_max = parts[0], parts[1]
            elif len(parts) == 1:
                loom_min = loom_max = parts[0]
    loom_min_i = loom_number(text(loom_min)) if loom_min not in (None, "") else None
    loom_max_i = loom_number(text(loom_max)) if loom_max not in (None, "") else None

    loom_ids = _as_set(
        first_value(merged, ("loom_ids", "looms", "织机清单", "织机编号清单"))
    )
    # Preserve the original case for identifiers while numeric range matching
    # remains case-insensitive.
    raw_loom_ids = first_value(merged, ("loom_ids", "looms", "织机清单", "织机编号清单"))
    if raw_loom_ids is not None and not isinstance(raw_loom_ids, str):
        loom_ids = {text(item) for item in raw_loom_ids if text(item)}
    elif raw_loom_ids is not None:
        loom_ids = set(re.split(r"[,;，；|]+", text(raw_loom_ids)))
        loom_ids = {item.strip() for item in loom_ids if item.strip()}

    categories = _as_set(
        first_value(
            merged,
            ("categories", "event_categories", "event_category", "categories_allowed", "事件类别"),
        )
    )
    category_aliases = {
        "任务": "task",
        "工作": "task",
        "work": "task",
        "job": "task",
        "故障": "fault",
        "停机": "fault",
        "保全": "fault",
        "stop": "fault",
        "maintenance": "fault",
    }
    categories = {category_aliases.get(item, item) for item in categories}
    event_types = _as_set(
        first_value(merged, ("event_types", "types", "events", "事件类型"))
    )
    event_types = {
        normalize_event_type(item) if normalize_event_type(item) != EVENT_OTHER else item
        for item in event_types
    }
    varieties = _as_set(
        first_value(
            merged,
            ("varieties", "products", "variety", "product", "品种条件", "品种"),
        )
    )
    return Subscription(
        subscription_id=subscription_id or subscriber_id or "SUB",
        subscriber_id=subscriber_id or subscription_id or "SUB",
        terminal_type=terminal_type,
        loom_min=loom_min_i,
        loom_max=loom_max_i,
        loom_ids=loom_ids,
        categories=categories or {"*"},
        event_types=event_types,
        varieties=varieties or {"*"},
    )


def event_sort_key(event: CanonicalEvent) -> bytes:
    return (
        event.time.to_bytes(8, "big", signed=False)
        + event.event_id.encode("utf-8")
        + b"\x00"
        + event.to_body()
    )


def split_sort_record(record: bytes) -> tuple[int, tuple[str, ...]]:
    timestamp = int.from_bytes(record[:8], "big", signed=False)
    _, body = record[8:].split(b"\x00", 1)
    return timestamp, tuple(part.decode("utf-8") for part in body.split(FIELD_SEP.encode("ascii")))
