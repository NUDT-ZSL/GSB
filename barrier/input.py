from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any, Iterable

from .model import Config, Event, Stage, TerminalSeed


EVENT_TYPE_ALIASES = {
    "join": "join",
    "enter": "join",
    "online": "join",
    "leave": "leave",
    "exit": "leave",
    "offline": "leave",
    "heartbeat": "heartbeat",
    "heart_beat": "heartbeat",
    "ack": "ack",
    "confirm": "ack",
    "receipt": "ack",
}


class InputError(ValueError):
    pass


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_json(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def _number(value: Any, field_name: str) -> int | float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise InputError(f"{field_name} 必须是数字，实际为 {value!r}")
    if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
        raise InputError(f"{field_name} 必须是有限数字")
    return value


def _read_json(path: Path) -> Any:
    try:
        with path.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except FileNotFoundError as exc:
        raise InputError(f"文件不存在: {path}") from exc
    except json.JSONDecodeError as exc:
        raise InputError(f"JSON 解析失败 {path}: {exc}") from exc


def _normalise_terminal(raw: Any, index: int) -> TerminalSeed:
    if isinstance(raw, str):
        if not raw.strip():
            raise InputError(f"terminals[{index}] 不能为空")
        return TerminalSeed(terminal_id=raw.strip(), name=raw.strip(), online=True)
    if not isinstance(raw, dict):
        raise InputError(f"terminals[{index}] 必须是字符串或对象")
    terminal_id = str(raw.get("id") or raw.get("terminal_id") or "").strip()
    if not terminal_id:
        raise InputError(f"terminals[{index}] 缺少 id")
    name = str(raw.get("name") or raw.get("label") or terminal_id)
    online = raw.get("online", raw.get("initial_online", True))
    if not isinstance(online, bool):
        raise InputError(f"terminals[{index}].online 必须是布尔值")
    return TerminalSeed(terminal_id=terminal_id, name=name, online=online)


def _normalise_stage(raw: Any, index: int) -> Stage:
    if isinstance(raw, str):
        return Stage(no=index, code=f"S{index:02d}", name=raw)
    if not isinstance(raw, dict):
        raise InputError(f"stages[{index - 1}] 必须是字符串或对象")
    stage_no = raw.get("no", raw.get("stage_no", index))
    if isinstance(stage_no, bool) or not isinstance(stage_no, int):
        raise InputError(f"stages[{index - 1}].no 必须是整数")
    code = str(raw.get("code") or raw.get("stage_id") or f"S{stage_no:02d}")
    name = str(raw.get("name") or raw.get("material") or raw.get("title") or code)
    return Stage(no=stage_no, code=code, name=name)


def load_config(path: str | Path) -> Config:
    config_path = Path(path)
    raw = _read_json(config_path)
    if not isinstance(raw, dict):
        raise InputError("输入配置根节点必须是 JSON 对象")

    terminal_values = raw.get("terminals")
    if not isinstance(terminal_values, list) or not terminal_values:
        raise InputError("terminals 必须是非空数组")
    terminals: dict[str, TerminalSeed] = {}
    for index, value in enumerate(terminal_values):
        terminal = _normalise_terminal(value, index)
        if terminal.terminal_id in terminals:
            raise InputError(f"终端 id 重复: {terminal.terminal_id}")
        terminals[terminal.terminal_id] = terminal

    initial_online = raw.get("initial_online")
    if initial_online is not None:
        if not isinstance(initial_online, list):
            raise InputError("initial_online 必须是数组")
        online_ids: set[str] = set()
        for value in initial_online:
            terminal_id = str(value)
            if terminal_id not in terminals:
                raise InputError(f"initial_online 包含未知终端: {terminal_id}")
            online_ids.add(terminal_id)
        terminals = {
            terminal_id: TerminalSeed(
                terminal_id=terminal.terminal_id,
                name=terminal.name,
                online=terminal_id in online_ids,
            )
            for terminal_id, terminal in terminals.items()
        }

    if not any(terminal.online for terminal in terminals.values()):
        raise InputError("初始至少需要一台在线终端")

    stage_values = raw.get("stages")
    if not isinstance(stage_values, list) or not stage_values:
        raise InputError("stages 必须是非空数组")
    stages = tuple(
        _normalise_stage(value, index)
        for index, value in enumerate(stage_values, start=1)
    )
    for expected_no, stage in enumerate(stages, start=1):
        if stage.no != expected_no:
            raise InputError("阶段编号必须从 1 开始连续递增")
    if len({stage.code for stage in stages}) != len(stages):
        raise InputError("阶段 code 不能重复")

    timeout_value = raw.get(
        "timeout_ticks", raw.get("timeout", raw.get("wait_timeout", 60))
    )
    timeout_ticks = _number(timeout_value, "timeout_ticks")
    if timeout_ticks <= 0:
        raise InputError("timeout_ticks 必须大于 0")

    start_time = _number(raw.get("start_time", 0), "start_time")
    seed = raw.get("seed", 0)
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise InputError("seed 必须是整数")

    return Config(
        seed=seed,
        start_time=start_time,
        timeout_ticks=timeout_ticks,
        terminals=terminals,
        stages=stages,
    )


def _raw_events(path: Path) -> Iterable[Any]:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise InputError(f"文件不存在: {path}") from exc

    stripped = text.strip()
    if not stripped:
        return []
    if stripped.startswith("["):
        try:
            value = json.loads(stripped)
        except json.JSONDecodeError as exc:
            raise InputError(f"事件数组 JSON 解析失败 {path}: {exc}") from exc
        if not isinstance(value, list):
            raise InputError("事件文件根节点必须是数组")
        return value
    if stripped.startswith("{"):
        try:
            value = json.loads(stripped)
        except json.JSONDecodeError:
            value = None
        if isinstance(value, dict) and isinstance(value.get("events"), list):
            return value["events"]
        if isinstance(value, dict):
            return [value]

    values: list[Any] = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            values.append(json.loads(line))
        except json.JSONDecodeError as exc:
            raise InputError(f"事件 JSONL 第 {line_no} 行解析失败: {exc}") from exc
    return values


def load_events(path: str | Path, config: Config) -> tuple[Event, ...]:
    event_path = Path(path)
    raw_events = list(_raw_events(event_path))
    if not raw_events:
        return ()

    events: list[Event] = []
    seen_ids: set[str] = set()
    seen_time_seq: set[tuple[int | float, int]] = set()
    known_terminals = set(config.terminals)

    for source_index, raw in enumerate(raw_events, start=1):
        if not isinstance(raw, dict):
            raise InputError(f"第 {source_index} 个事件必须是对象")
        logical_time_raw = raw.get("logical_time", raw.get("time", raw.get("at")))
        if logical_time_raw is None:
            raise InputError(f"第 {source_index} 个事件缺少 logical_time/time")
        logical_time = _number(logical_time_raw, f"events[{source_index}].logical_time")

        seq_raw = raw.get("seq", raw.get("event_seq", source_index))
        if isinstance(seq_raw, bool) or not isinstance(seq_raw, int):
            raise InputError(f"events[{source_index}].seq 必须是整数")
        seq = seq_raw
        event_key = (logical_time, seq)
        if event_key in seen_time_seq:
            raise InputError(f"逻辑时刻 {logical_time} 内 seq={seq} 重复")
        seen_time_seq.add(event_key)

        event_id = str(raw.get("event_id") or raw.get("id") or f"E{source_index:06d}")
        if event_id in seen_ids:
            raise InputError(f"event_id 重复: {event_id}")
        seen_ids.add(event_id)

        raw_type = str(raw.get("type") or raw.get("event_type") or "").strip().lower()
        event_type = EVENT_TYPE_ALIASES.get(raw_type)
        if event_type is None:
            raise InputError(
                f"事件 {event_id} 类型不支持: {raw_type or '<empty>'}；"
                "可用 join/leave/heartbeat/ack"
            )

        terminal_id = str(
            raw.get("terminal_id") or raw.get("terminal") or raw.get("member_id") or ""
        ).strip()
        if not terminal_id:
            raise InputError(f"事件 {event_id} 缺少 terminal_id")
        if terminal_id not in known_terminals:
            raise InputError(f"事件 {event_id} 使用未知终端: {terminal_id}")

        payload = dict(raw)
        if event_type == "join":
            position = payload.get("stage_position")
            if isinstance(position, str):
                position = position.strip().lower()
                payload["stage_position"] = position
            if position is not None and position not in {"current", "next"}:
                raise InputError(
                    f"事件 {event_id} 的 stage_position 只能是 current 或 next"
                )

        events.append(
            Event(
                index=0,
                event_id=event_id,
                logical_time=logical_time,
                seq=seq,
                type=event_type,
                terminal_id=terminal_id,
                payload=payload,
                source_index=source_index,
            )
        )

    events.sort(key=lambda item: (item.logical_time, item.seq, item.source_index))
    return tuple(
        Event(
            index=index,
            event_id=event.event_id,
            logical_time=event.logical_time,
            seq=event.seq,
            type=event.type,
            terminal_id=event.terminal_id,
            payload=event.payload,
            source_index=event.source_index,
        )
        for index, event in enumerate(events, start=1)
    )
