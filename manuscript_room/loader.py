from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Iterable

from .models import (
    EditEvent,
    KernelConfig,
    LoadError,
    LoadedDataset,
    SessionConfig,
    VersionMetadata,
)

DEFAULT_ACTION_WEIGHTS = {
    "view": 1.0,
    "search": 1.8,
    "annotate": 2.5,
    "compare": 2.2,
    "export": 0.8,
}


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _positive_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, str) and value.strip().isdigit():
        parsed = int(value.strip())
        return parsed if parsed > 0 else None
    return None


def _parse_timestamp(value: Any) -> tuple[float, str] | None:
    if _is_number(value):
        parsed = float(value)
        if not math.isfinite(parsed):
            return None
        return parsed, _epoch_to_iso(parsed)
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    try:
        candidate = text[:-1] + "+00:00" if text.endswith("Z") else text
        parsed_dt = datetime.fromisoformat(candidate)
        if parsed_dt.tzinfo is None:
            parsed_dt = parsed_dt.replace(tzinfo=timezone.utc)
        parsed = parsed_dt.astimezone(timezone.utc).timestamp()
    except ValueError:
        return None
    if not math.isfinite(parsed):
        return None
    return parsed, _epoch_to_iso(parsed)


def _epoch_to_iso(epoch: float) -> str:
    dt = datetime.fromtimestamp(epoch, tz=timezone.utc)
    if dt.microsecond:
        return dt.isoformat(timespec="microseconds").replace("+00:00", "Z")
    return dt.isoformat(timespec="seconds").replace("+00:00", "Z")


@dataclass(slots=True)
class TopicResolver:
    aliases: dict[str, str]
    canonical_topics: list[str]
    errors: list[LoadError]

    def resolve(self, raw: Any) -> tuple[str | None, str | None]:
        if not isinstance(raw, str) or not raw.strip():
            return None, "主题标签为空或不是字符串"
        value = raw.strip()
        seen: set[str] = set()
        cursor = value
        while cursor not in self.canonical_topics:
            if cursor in seen:
                return None, f"主题别名循环：{value}"
            seen.add(cursor)
            target = self.aliases.get(cursor)
            if target is None:
                folded = cursor.casefold()
                target = next(
                    (dst for src, dst in self.aliases.items() if src.casefold() == folded),
                    None,
                )
            if target is None:
                return None, f"无法映射到规范主题：{value}"
            cursor = target
        return cursor, None


def _build_topic_resolver(
    aliases_payload: Any, errors: list[LoadError]
) -> TopicResolver:
    if aliases_payload is None:
        aliases_payload = {}
    if not isinstance(aliases_payload, dict):
        errors.append(
            LoadError(
                "invalid_topic_aliases",
                "config",
                -1,
                None,
                "topic_aliases",
                "topic_aliases 必须是对象",
                aliases_payload,
            )
        )
        aliases_payload = {}

    aliases: dict[str, str] = {}
    for index, (raw_key, raw_value) in enumerate(aliases_payload.items()):
        if not isinstance(raw_key, str) or not raw_key.strip():
            errors.append(
                LoadError(
                    "invalid_topic_alias_key",
                    "config",
                    index,
                    None,
                    f"topic_aliases[{index!r}].key",
                    "主题别名键必须是非空字符串",
                    raw_key,
                )
            )
            continue
        if not isinstance(raw_value, str) or not raw_value.strip():
            errors.append(
                LoadError(
                    "invalid_topic_alias_target",
                    "config",
                    index,
                    None,
                    f"topic_aliases[{raw_key!r}]",
                    "主题别名目标必须是非空字符串",
                    raw_value,
                )
            )
            continue
        aliases[raw_key.strip()] = raw_value.strip()

    def terminal(start: str) -> tuple[str | None, list[str]]:
        seen: list[str] = []
        cursor = start
        while True:
            if cursor in seen:
                cycle_start = seen.index(cursor)
                return None, seen[cycle_start:] + [cursor]
            seen.append(cursor)
            target = aliases.get(cursor)
            if target is None or target == cursor:
                return cursor, seen
            cursor = target

    cyclic_keys: set[str] = set()
    terminals: set[str] = set()
    for key in aliases:
        result, chain = terminal(key)
        if result is None:
            cyclic_keys.add(key)
            errors.append(
                LoadError(
                    "topic_alias_cycle",
                    "config",
                    -1,
                    None,
                    f"topic_aliases[{key!r}]",
                    "主题别名链出现循环：" + " -> ".join(chain),
                    key,
                )
            )
        else:
            terminals.add(result)
    for key in list(aliases):
        if key in cyclic_keys:
            aliases.pop(key, None)
    if cyclic_keys:
        terminals.clear()
        for key in aliases:
            result, _ = terminal(key)
            if result is not None:
                terminals.add(result)

    canonical_topics = sorted(terminals)
    if not canonical_topics:
        errors.append(
            LoadError(
                "missing_canonical_topics",
                "config",
                -1,
                None,
                "topic_aliases",
                "规范化主题表为空",
                aliases_payload,
            )
        )
    return TopicResolver(aliases=aliases, canonical_topics=canonical_topics, errors=errors)


def _normalize_topic_list(
    resolver: TopicResolver,
    raw_tags: Any,
    record_type: str,
    record_index: int,
    version_id: str | None,
    field_path: str,
    errors: list[LoadError],
    *,
    required: bool,
) -> tuple[str, ...] | None:
    if raw_tags is None:
        if required:
            errors.append(
                LoadError(
                    "missing_topic_tags",
                    record_type,
                    record_index,
                    version_id,
                    field_path,
                    "缺少主题标签列表",
                    raw_tags,
                )
            )
            return None
        return ()
    if not isinstance(raw_tags, (list, tuple)):
        errors.append(
            LoadError(
                "invalid_topic_tags",
                record_type,
                record_index,
                version_id,
                field_path,
                "主题标签必须是列表",
                raw_tags,
            )
        )
        return None

    normalized: list[str] = []
    valid = True
    for tag_index, raw_tag in enumerate(raw_tags):
        tag_path = f"{field_path}[{tag_index}]"
        canonical, error = resolver.resolve(raw_tag)
        if error:
            valid = False
            errors.append(
                LoadError(
                    "unknown_topic_tag",
                    record_type,
                    record_index,
                    version_id,
                    tag_path,
                    error,
                    raw_tag,
                )
            )
            continue
        if canonical not in normalized:
            normalized.append(canonical)
    if not normalized:
        if valid:
            errors.append(
                LoadError(
                    "empty_topic_tags",
                    record_type,
                    record_index,
                    version_id,
                    field_path,
                    "主题标签列表为空",
                    raw_tags,
                )
            )
        return None
    return tuple(normalized) if valid else None


def _parse_kernel_config(payload: dict[str, Any], errors: list[LoadError]) -> KernelConfig:
    raw_actions = payload.get("action_weights", DEFAULT_ACTION_WEIGHTS)
    if not isinstance(raw_actions, dict) or not raw_actions:
        errors.append(
            LoadError(
                "invalid_action_weights",
                "config",
                -1,
                None,
                "action_weights",
                "action_weights 必须是非空对象",
                raw_actions,
            )
        )
        raw_actions = DEFAULT_ACTION_WEIGHTS

    action_weights: dict[str, float] = {}
    for action, weight in raw_actions.items():
        if not isinstance(action, str) or not action.strip() or not _is_number(weight):
            errors.append(
                LoadError(
                    "invalid_action_weight",
                    "config",
                    -1,
                    None,
                    f"action_weights[{action!r}]",
                    "操作类型权重必须是非负数值",
                    weight,
                )
            )
            continue
        numeric = float(weight)
        if not math.isfinite(numeric) or numeric < 0:
            errors.append(
                LoadError(
                    "invalid_action_weight",
                    "config",
                    -1,
                    None,
                    f"action_weights[{action!r}]",
                    "操作类型权重必须是非负有限数值",
                    weight,
                )
            )
            continue
        action_weights[action.strip()] = numeric
    if not action_weights:
        action_weights = dict(DEFAULT_ACTION_WEIGHTS)

    def numeric_option(
        name: str, default: float, *, positive: bool = False
    ) -> float:
        raw = payload.get(name, default)
        if not _is_number(raw):
            errors.append(
                LoadError(
                    "invalid_config_value",
                    "config",
                    -1,
                    None,
                    name,
                    f"{name} 必须是数值",
                    raw,
                )
            )
            return default
        value = float(raw)
        if not math.isfinite(value) or (positive and value <= 0):
            errors.append(
                LoadError(
                    "invalid_config_value",
                    "config",
                    -1,
                    None,
                    name,
                    f"{name} 必须是正有限数值" if positive else f"{name} 必须是有限数值",
                    raw,
                )
            )
            return default
        return value

    raw_weights = payload.get("recommendation_weights", {})
    if not isinstance(raw_weights, dict):
        errors.append(
            LoadError(
                "invalid_recommendation_weights",
                "config",
                -1,
                None,
                "recommendation_weights",
                "recommendation_weights 必须是对象",
                raw_weights,
            )
        )
        raw_weights = {}
    interest_weight = raw_weights.get("interest", 0.6)
    similarity_weight = raw_weights.get("similarity", 0.4)
    for key, value in (
        ("recommendation_weights.interest", interest_weight),
        ("recommendation_weights.similarity", similarity_weight),
    ):
        if not _is_number(value) or not math.isfinite(float(value)) or float(value) < 0:
            errors.append(
                LoadError(
                    "invalid_recommendation_weight",
                    "config",
                    -1,
                    None,
                    key,
                    "推荐权重必须是非负有限数值",
                    value,
                )
            )
    interest_weight = (
        float(interest_weight)
        if _is_number(interest_weight) and math.isfinite(float(interest_weight))
        and float(interest_weight) >= 0
        else 0.6
    )
    similarity_weight = (
        float(similarity_weight)
        if _is_number(similarity_weight) and math.isfinite(float(similarity_weight))
        and float(similarity_weight) >= 0
        else 0.4
    )
    if interest_weight + similarity_weight == 0:
        errors.append(
            LoadError(
                "zero_recommendation_weights",
                "config",
                -1,
                None,
                "recommendation_weights",
                "推荐权重之和必须大于零，已回退到默认值",
                raw_weights,
            )
        )
        interest_weight, similarity_weight = 0.6, 0.4

    top_n_raw = payload.get("top_n", 3)
    top_n = _positive_int(top_n_raw)
    if top_n is None:
        errors.append(
            LoadError(
                "invalid_top_n",
                "config",
                -1,
                None,
                "top_n",
                "top_n 必须是正整数",
                top_n_raw,
            )
        )
        top_n = 3

    return KernelConfig(
        action_weights=action_weights,
        increment_tau_seconds=numeric_option("increment_tau_seconds", 180.0, positive=True),
        recommendation_interest_weight=interest_weight,
        recommendation_similarity_weight=similarity_weight,
        tie_threshold=numeric_option("tie_threshold", 0.05),
        top_n=top_n,
        active_interest_threshold=numeric_option(
            "active_interest_threshold", 1e-12
        ),
        retained_topic_threshold=numeric_option(
            "retained_topic_threshold", 0.01
        ),
    )


def _session_payloads(payload: dict[str, Any]) -> list[dict[str, Any]]:
    raw_sessions = payload.get("sessions", [])
    if isinstance(raw_sessions, dict):
        result = []
        for session_id, spec in raw_sessions.items():
            if isinstance(spec, dict):
                result.append({"session_id": session_id, **spec})
            else:
                result.append({"session_id": session_id, "invalid_spec": spec})
        return result
    if isinstance(raw_sessions, list):
        return [item for item in raw_sessions if isinstance(item, dict)]
    return []


def _parse_sessions(
    payload: dict[str, Any],
    resolver: TopicResolver,
    errors: list[LoadError],
) -> dict[str, SessionConfig]:
    sessions: dict[str, SessionConfig] = {}
    for index, raw in enumerate(_session_payloads(payload)):
        session_id_raw = raw.get("session_id")
        field_prefix = f"sessions[{index}]"
        if not isinstance(session_id_raw, str) or not session_id_raw.strip():
            errors.append(
                LoadError(
                    "invalid_session_id",
                    "session",
                    index,
                    None,
                    f"{field_prefix}.session_id",
                    "会话标识必须是非空字符串",
                    session_id_raw,
                )
            )
            continue
        session_id = session_id_raw.strip()
        if session_id in sessions:
            errors.append(
                LoadError(
                    "duplicate_session",
                    "session",
                    index,
                    None,
                    f"{field_prefix}.session_id",
                    "同一会话配置重复，保留首个有效配置",
                    session_id,
                )
            )
            continue

        raw_initial = raw.get("initial_weights", {})
        if not isinstance(raw_initial, dict):
            errors.append(
                LoadError(
                    "invalid_initial_weights",
                    "session",
                    index,
                    None,
                    f"{field_prefix}.initial_weights",
                    "initial_weights 必须是对象",
                    raw_initial,
                )
            )
            raw_initial = {}
        initial: dict[str, float] = {}
        for raw_topic, raw_weight in raw_initial.items():
            canonical, topic_error = resolver.resolve(raw_topic)
            if topic_error or canonical is None:
                errors.append(
                    LoadError(
                        "unknown_initial_topic",
                        "session",
                        index,
                        None,
                        f"{field_prefix}.initial_weights[{raw_topic!r}]",
                        topic_error or "无法映射初始兴趣主题",
                        raw_topic,
                    )
                )
                continue
            if not _is_number(raw_weight) or not math.isfinite(float(raw_weight)) or float(raw_weight) < 0:
                errors.append(
                    LoadError(
                        "invalid_initial_weight",
                        "session",
                        index,
                        None,
                        f"{field_prefix}.initial_weights[{raw_topic!r}]",
                        "初始兴趣权重必须是非负有限数值",
                        raw_weight,
                    )
                )
                continue
            initial[canonical] = initial.get(canonical, 0.0) + float(raw_weight)

        half_life_raw = raw.get("half_life_seconds", payload.get("half_life_seconds", 600.0))
        if not _is_number(half_life_raw) or not math.isfinite(float(half_life_raw)) or float(half_life_raw) <= 0:
            errors.append(
                LoadError(
                    "invalid_half_life",
                    "session",
                    index,
                    None,
                    f"{field_prefix}.half_life_seconds",
                    "半衰期必须是正有限数值",
                    half_life_raw,
                )
            )
            half_life = 600.0
        else:
            half_life = float(half_life_raw)

        raw_topic_halves = raw.get("topic_half_lives", {})
        topic_half_lives: dict[str, float] = {}
        if isinstance(raw_topic_halves, dict):
            for raw_topic, raw_half in raw_topic_halves.items():
                canonical, topic_error = resolver.resolve(raw_topic)
                if topic_error or canonical is None:
                    errors.append(
                        LoadError(
                            "unknown_half_life_topic",
                            "session",
                            index,
                            None,
                            f"{field_prefix}.topic_half_lives[{raw_topic!r}]",
                            topic_error or "无法映射半衰期主题",
                            raw_topic,
                        )
                    )
                    continue
                if not _is_number(raw_half) or not math.isfinite(float(raw_half)) or float(raw_half) <= 0:
                    errors.append(
                        LoadError(
                            "invalid_topic_half_life",
                            "session",
                            index,
                            None,
                            f"{field_prefix}.topic_half_lives[{raw_topic!r}]",
                            "主题半衰期必须是正有限数值",
                            raw_half,
                        )
                    )
                    continue
                topic_half_lives[canonical] = float(raw_half)
        elif raw_topic_halves not in (None, {}):
            errors.append(
                LoadError(
                    "invalid_topic_half_lives",
                    "session",
                    index,
                    None,
                    f"{field_prefix}.topic_half_lives",
                    "topic_half_lives 必须是对象",
                    raw_topic_halves,
                )
            )

        started_raw = raw.get("started_at")
        if started_raw is None:
            started_at = None
            started_text = None
        else:
            parsed = _parse_timestamp(started_raw)
            if parsed is None:
                errors.append(
                    LoadError(
                        "invalid_session_start",
                        "session",
                        index,
                        None,
                        f"{field_prefix}.started_at",
                        "会话开始时刻无效",
                        started_raw,
                    )
                )
                started_at = None
                started_text = None
            else:
                started_at, started_text = parsed

        compare_to = raw.get("compare_to_session_id")
        if compare_to is not None and not isinstance(compare_to, str):
            errors.append(
                LoadError(
                    "invalid_compare_session",
                    "session",
                    index,
                    None,
                    f"{field_prefix}.compare_to_session_id",
                    "compare_to_session_id 必须是字符串",
                    compare_to,
                )
            )
            compare_to = None
        batch_index_raw = raw.get("batch_index")
        batch_index = None
        if batch_index_raw is not None:
            if isinstance(batch_index_raw, int) and not isinstance(batch_index_raw, bool):
                batch_index = batch_index_raw
            else:
                errors.append(
                    LoadError(
                        "invalid_batch_index",
                        "session",
                        index,
                        None,
                        f"{field_prefix}.batch_index",
                        "batch_index 必须是整数",
                        batch_index_raw,
                    )
                )
        truth = raw.get("truth", {})
        if not isinstance(truth, dict):
            errors.append(
                LoadError(
                    "invalid_truth_payload",
                    "session",
                    index,
                    None,
                    f"{field_prefix}.truth",
                    "truth 必须是对象",
                    truth,
                )
            )
            truth = {}

        sessions[session_id] = SessionConfig(
            session_id=session_id,
            initial_weights=initial,
            half_life_seconds=half_life,
            topic_half_lives=topic_half_lives,
            started_at=started_at,
            started_at_text=started_text,
            compare_to_session_id=compare_to.strip() if isinstance(compare_to, str) else None,
            batch_index=batch_index,
            truth=truth,
        )
    return sessions


def _load_versions(
    payload: dict[str, Any],
    resolver: TopicResolver,
    errors: list[LoadError],
) -> tuple[dict[str, VersionMetadata], list[str]]:
    raw_versions = payload.get("versions", [])
    if not isinstance(raw_versions, list):
        errors.append(
            LoadError(
                "invalid_versions",
                "versions",
                -1,
                None,
                "versions",
                "versions 必须是列表",
                raw_versions,
            )
        )
        raw_versions = []

    accepted: dict[str, VersionMetadata] = {}
    order: list[str] = []
    for index, raw in enumerate(raw_versions):
        if not isinstance(raw, dict):
            errors.append(
                LoadError(
                    "invalid_version_record",
                    "version",
                    index,
                    None,
                    f"versions[{index}]",
                    "版本记录必须是对象",
                    raw,
                )
            )
            continue

        raw_version_id = raw.get("version_id")
        version_id = (
            raw_version_id.strip()
            if isinstance(raw_version_id, str) and raw_version_id.strip()
            else None
        )
        if version_id is None:
            errors.append(
                LoadError(
                    "invalid_version_id",
                    "version",
                    index,
                    None,
                    f"versions[{index}].version_id",
                    "版本标识必须是非空字符串",
                    raw_version_id,
                )
            )
            continue

        tags = _normalize_topic_list(
            resolver,
            raw.get("topic_tags"),
            "version",
            index,
            version_id,
            f"versions[{index}].topic_tags",
            errors,
            required=True,
        )
        year = _positive_int(raw.get("manuscript_year"))
        if year is None:
            errors.append(
                LoadError(
                    "invalid_manuscript_year",
                    "version",
                    index,
                    version_id,
                    f"versions[{index}].manuscript_year",
                    "稿本年代必须是正整数",
                    raw.get("manuscript_year"),
                )
            )
        pages = _positive_int(raw.get("page_count"))
        if pages is None:
            errors.append(
                LoadError(
                    "invalid_page_count",
                    "version",
                    index,
                    version_id,
                    f"versions[{index}].page_count",
                    "页面数必须是正整数",
                    raw.get("page_count"),
                )
            )

        if version_id in accepted:
            errors.append(
                LoadError(
                    "conflicting_duplicate_version",
                    "version",
                    index,
                    version_id,
                    f"versions[{index}].version_id",
                    "同一版本重复出现，判定元数据冲突并保留首个有效条目",
                    raw_version_id,
                )
            )
            continue
        if tags is None or year is None or pages is None:
            continue

        metadata = VersionMetadata(
            version_id=version_id,
            topic_tags=tags,
            manuscript_year=year,
            page_count=pages,
            input_index=index,
        )
        accepted[version_id] = metadata
        order.append(version_id)
    return accepted, order


def _load_events(
    payload: dict[str, Any],
    versions: dict[str, VersionMetadata],
    sessions: dict[str, SessionConfig],
    resolver: TopicResolver,
    config: KernelConfig,
    errors: list[LoadError],
) -> dict[str, list[EditEvent]]:
    raw_events = payload.get("events", [])
    if not isinstance(raw_events, list):
        errors.append(
            LoadError(
                "invalid_events",
                "events",
                -1,
                None,
                "events",
                "events 必须是列表",
                raw_events,
            )
        )
        raw_events = []

    default_session_id = next(iter(sessions), "default")
    grouped: dict[str, list[EditEvent]] = {session_id: [] for session_id in sessions}
    for index, raw in enumerate(raw_events):
        if not isinstance(raw, dict):
            errors.append(
                LoadError(
                    "invalid_event_record",
                    "event",
                    index,
                    None,
                    f"events[{index}]",
                    "事件记录必须是对象",
                    raw,
                )
            )
            continue

        raw_event_id = raw.get("event_id")
        event_id = (
            raw_event_id.strip()
            if isinstance(raw_event_id, str) and raw_event_id.strip()
            else f"E{index + 1:04d}"
        )
        raw_version_id = raw.get("version_id")
        version_id = (
            raw_version_id.strip()
            if isinstance(raw_version_id, str) and raw_version_id.strip()
            else None
        )
        if version_id is None:
            errors.append(
                LoadError(
                    "invalid_event_version",
                    "event",
                    index,
                    None,
                    f"events[{index}].version_id",
                    "事件版本标识必须是非空字符串",
                    raw_version_id,
                )
            )
            continue
        if version_id not in versions:
            errors.append(
                LoadError(
                    "unknown_event_version",
                    "event",
                    index,
                    version_id,
                    f"events[{index}].version_id",
                    "事件引用的版本不在有效版本表中",
                    version_id,
                )
            )
            continue

        raw_action = raw.get("action_type")
        action_type = (
            raw_action.strip()
            if isinstance(raw_action, str) and raw_action.strip()
            else None
        )
        if action_type is None:
            errors.append(
                LoadError(
                    "invalid_action_type",
                    "event",
                    index,
                    version_id,
                    f"events[{index}].action_type",
                    "操作类型必须是非空字符串",
                    raw_action,
                )
            )
            continue
        if action_type not in config.action_weights:
            errors.append(
                LoadError(
                    "unknown_action_type",
                    "event",
                    index,
                    version_id,
                    f"events[{index}].action_type",
                    "操作类型未在 action_weights 中定义",
                    action_type,
                )
            )
            continue

        parsed_time = _parse_timestamp(raw.get("timestamp"))
        if parsed_time is None:
            errors.append(
                LoadError(
                    "invalid_event_timestamp",
                    "event",
                    index,
                    version_id,
                    f"events[{index}].timestamp",
                    "操作时刻必须是有效 ISO-8601 时刻或有限秒数",
                    raw.get("timestamp"),
                )
            )
            continue
        timestamp, timestamp_text = parsed_time

        raw_session_id = raw.get("session_id")
        if raw_session_id is None:
            session_id = default_session_id
        elif isinstance(raw_session_id, str) and raw_session_id.strip():
            session_id = raw_session_id.strip()
        else:
            errors.append(
                LoadError(
                    "invalid_event_session",
                    "event",
                    index,
                    version_id,
                    f"events[{index}].session_id",
                    "会话标识必须是非空字符串",
                    raw_session_id,
                )
            )
            continue
        if session_id not in sessions:
            errors.append(
                LoadError(
                    "unknown_session",
                    "event",
                    index,
                    version_id,
                    f"events[{index}].session_id",
                    "事件引用的会话没有有效配置",
                    session_id,
                )
            )
            continue

        search_term_raw = raw.get("search_term", "")
        search_term = search_term_raw.strip() if isinstance(search_term_raw, str) else ""
        explicit_topic = raw.get("topic")
        topic: str | None = None
        if explicit_topic is not None:
            topic, topic_error = resolver.resolve(explicit_topic)
            if topic_error or topic is None:
                errors.append(
                    LoadError(
                        "unknown_event_topic",
                        "event",
                        index,
                        version_id,
                        f"events[{index}].topic",
                        topic_error or "事件主题无法映射",
                        explicit_topic,
                    )
                )
                continue
        if topic is None and search_term:
            topic, _ = resolver.resolve(search_term)
        if topic is None:
            metadata = versions[version_id]
            topic = metadata.topic_tags[0]

        session_start = sessions[session_id].started_at
        if session_start is not None and timestamp < session_start:
            errors.append(
                LoadError(
                    "event_before_session_start",
                    "event",
                    index,
                    version_id,
                    f"events[{index}].timestamp",
                    "事件时刻早于会话开始时刻",
                    raw.get("timestamp"),
                )
            )
            continue

        event = EditEvent(
            event_id=event_id,
            session_id=session_id,
            version_id=version_id,
            action_type=action_type,
            timestamp=timestamp,
            timestamp_text=timestamp_text,
            search_term=search_term,
            topic=topic,
            input_index=index,
        )
        grouped.setdefault(session_id, []).append(event)

    for session_id, events in grouped.items():
        events.sort(key=lambda item: (item.timestamp, item.input_index))
        started = sessions[session_id].started_at
        if started is None and events:
            original = sessions[session_id]
            sessions[session_id] = SessionConfig(
                session_id=original.session_id,
                initial_weights=original.initial_weights,
                half_life_seconds=original.half_life_seconds,
                topic_half_lives=original.topic_half_lives,
                started_at=events[0].timestamp,
                started_at_text=events[0].timestamp_text,
                compare_to_session_id=original.compare_to_session_id,
                batch_index=original.batch_index,
                truth=original.truth,
            )
    return grouped


def load_dataset(payload: dict[str, Any]) -> LoadedDataset:
    """Validate and canonicalize a dataset without silently dropping errors."""

    if not isinstance(payload, dict):
        raise TypeError("dataset payload must be a dictionary")
    errors: list[LoadError] = []
    resolver = _build_topic_resolver(payload.get("topic_aliases"), errors)
    config = _parse_kernel_config(payload, errors)
    sessions = _parse_sessions(payload, resolver, errors)
    if not sessions:
        started = payload.get("started_at")
        parsed = _parse_timestamp(started) if started is not None else None
        sessions["default"] = SessionConfig(
            session_id="default",
            initial_weights={},
            half_life_seconds=float(payload.get("half_life_seconds", 600.0)),
            topic_half_lives={},
            started_at=parsed[0] if parsed else None,
            started_at_text=parsed[1] if parsed else None,
        )
    versions, version_order = _load_versions(payload, resolver, errors)
    events = _load_events(payload, versions, sessions, resolver, config, errors)

    return LoadedDataset(
        versions=versions,
        version_order=version_order,
        canonical_topics=list(resolver.canonical_topics),
        topic_aliases=dict(sorted(resolver.aliases.items())),
        events_by_session=events,
        sessions=sessions,
        config=config,
        errors=errors,
    )
