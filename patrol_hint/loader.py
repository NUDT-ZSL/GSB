"""Parsing, normalization, and sample-level business validation."""

from __future__ import annotations

import copy
import json
import math
from pathlib import Path
from typing import Any, Iterable

from .errors import (
    DUPLICATE_TARGET,
    INVALID_INPUT,
    OUT_OF_BOUNDS,
    PAIRING_MISMATCH,
    STEP_GAP,
    UNKNOWN_CHANNEL,
    BusinessError,
)
from .models import (
    AlertConfig,
    Channel,
    HintConfig,
    Level,
    MemoryConfig,
    Point,
    Target,
    TimelineStep,
    VisionConfig,
    normalize_direction,
)


SPLIT_FILES = {
    "grid": "grid.json",
    "obstacles": "obstacles.json",
    "patrol": "patrol.json",
    "player": "player_sequence.json",
    "explored": "explored.json",
    "channels": "channels.json",
    "targets": "targets.json",
    "hint_budget": "hint_budget.json",
}


def load_level(source: str | Path | dict[str, Any]) -> Level:
    """Load a level from a directory, JSON file, or already-parsed mapping."""

    if isinstance(source, dict):
        config = copy.deepcopy(source)
    else:
        path = Path(source)
        if path.is_dir():
            config = _load_directory(path)
        else:
            config = _read_json(path)
    return normalize_config(config)


def load_config(source: str | Path | dict[str, Any]) -> dict[str, Any]:
    """Read raw configuration without normalizing it (used by incremental edits)."""

    if isinstance(source, dict):
        return copy.deepcopy(source)
    path = Path(source)
    if path.is_dir():
        return _load_directory(path)
    return _read_json(path)


def _read_json(path: Path, *, require_object: bool = True) -> Any:
    try:
        with path.open("r", encoding="utf-8") as handle:
            value = json.load(handle)
    except FileNotFoundError as exc:
        raise BusinessError(INVALID_INPUT, f"configuration file not found: {path}") from exc
    except json.JSONDecodeError as exc:
        raise BusinessError(
            INVALID_INPUT,
            f"invalid JSON in {path}: line {exc.lineno}, column {exc.colno}",
        ) from exc
    if require_object and not isinstance(value, dict):
        raise BusinessError(INVALID_INPUT, "top-level level configuration must be an object")
    return value


def _load_directory(path: Path) -> dict[str, Any]:
    level_file = path / "level.json"
    if level_file.exists():
        return _read_json(level_file)
    config: dict[str, Any] = {}
    for key, filename in SPLIT_FILES.items():
        part = path / filename
        if not part.exists():
            continue
        value = _read_json(part, require_object=False)
        if key not in config:
            config[key] = value
        elif isinstance(value, dict):
            for nested_key, nested_value in value.items():
                config.setdefault(nested_key, nested_value)
    return config


def normalize_config(config: dict[str, Any]) -> Level:
    width, height, cell_blockers = _parse_grid(config.get("grid"), config)
    explicit_blockers = _parse_obstacles(config.get("obstacles"))
    blockers = tuple(sorted(set(cell_blockers) | set(explicit_blockers)))
    for point in blockers:
        _assert_in_bounds(point, width, height, "obstacles")

    channels = _parse_channels(
        config.get("channels", config.get("corridors", config.get("sections")))
    )
    for channel in channels.values():
        for point in channel.cells:
            _assert_in_bounds(point, width, height, f"channels.{channel.id}")

    timeline = _normalize_timeline(config, width, height)
    _validate_channels(timeline, channels)
    _validate_event_cells(timeline, width, height)

    targets = _parse_targets(
        config.get("targets", config.get("clues", config.get("prompt_targets"))),
        channels,
        width,
        height,
        config,
    )
    explored = _parse_explored(config)
    for point in explored:
        _assert_in_bounds(point, width, height, "explored")

    vision_config = _parse_vision(config.get("vision", config.get("sightline")))
    alert_config = _parse_alert(config.get("alert", config.get("alerting")))
    memory_config = _parse_memory(config.get("memory", config.get("explored_memory")))
    hint_config = _parse_hints(
        config.get("hint_budget", config.get("hints", config.get("prompt_budget")))
    )

    seed_value = config.get("seed")
    seed = None if seed_value is None else _as_int(seed_value, "seed")

    return Level(
        seed=seed,
        width=width,
        height=height,
        blockers=blockers,
        timeline=tuple(timeline),
        channels=channels,
        targets=targets,
        explored=frozenset(explored),
        vision=vision_config,
        alert=alert_config,
        memory=memory_config,
        hints=hint_config,
        metadata=copy.deepcopy(config.get("metadata", {})),
        raw=copy.deepcopy(config),
    )


def _parse_grid(
    value: Any,
    config: dict[str, Any],
) -> tuple[int, int, tuple[Point, ...]]:
    width_value = config.get("width")
    height_value = config.get("height")
    cells_value: Any = None
    if isinstance(value, dict):
        width_value = value.get("width", width_value)
        height_value = value.get("height", height_value)
        cells_value = value.get("cells", value.get("rows", value.get("grid")))
    elif isinstance(value, list):
        cells_value = value
    elif value is not None:
        raise BusinessError(INVALID_INPUT, "grid must be an object or a cell array")

    rows: list[list[Any]] | None = None
    if isinstance(cells_value, list):
        if not cells_value:
            rows = []
        elif all(isinstance(row, str) for row in cells_value):
            rows = [list(row) for row in cells_value]
        elif all(isinstance(row, (list, tuple)) for row in cells_value):
            rows = [list(row) for row in cells_value]
        else:
            if width_value is None or height_value is None:
                raise BusinessError(
                    INVALID_INPUT,
                    "flat grid.cells requires explicit grid.width and grid.height",
                )
            width = _as_int(width_value, "grid.width")
            height = _as_int(height_value, "grid.height")
            if len(cells_value) != width * height:
                raise BusinessError(
                    INVALID_INPUT,
                    f"flat grid has {len(cells_value)} cells, expected {width * height}",
                )
            rows = [
                cells_value[row * width : (row + 1) * width] for row in range(height)
            ]

    if rows is not None:
        if width_value is None:
            width_value = len(rows[0]) if rows else 0
        if height_value is None:
            height_value = len(rows)
        width = _as_int(width_value, "grid.width")
        height = _as_int(height_value, "grid.height")
        if len(rows) != height or (rows and len(rows[0]) != width):
            raise BusinessError(
                INVALID_INPUT,
                f"grid dimensions do not match: rows={len(rows)}, width={len(rows[0]) if rows else 0}",
            )
        if any(len(row) != width for row in rows):
            raise BusinessError(INVALID_INPUT, "grid rows have inconsistent widths")
        blocked = [
            (x, y)
            for y, row in enumerate(rows)
            for x, cell in enumerate(row)
            if _cell_is_blocked(cell)
        ]
        return width, height, tuple(blocked)

    if width_value is None or height_value is None:
        raise BusinessError(
            INVALID_INPUT,
            "grid width and height are required when no cell array is supplied",
        )
    width = _as_int(width_value, "grid.width")
    height = _as_int(height_value, "grid.height")
    if width <= 0 or height <= 0:
        raise BusinessError(INVALID_INPUT, "grid dimensions must be positive")
    return width, height, ()


def _cell_is_blocked(cell: Any) -> bool:
    if isinstance(cell, bool):
        return cell
    if isinstance(cell, (int, float)):
        return float(cell) != 0.0
    if isinstance(cell, str):
        return cell.strip() in {"#", "X", "x", "W", "wall", "blocked", "1"}
    if isinstance(cell, dict):
        for key in ("blocked", "obstacle", "opaque", "wall"):
            if key in cell:
                return bool(cell[key])
    return False


def _parse_obstacles(value: Any) -> list[Point]:
    if value is None:
        return []
    if isinstance(value, dict):
        for key in ("cells", "obstacles", "blocked", "positions"):
            if key in value:
                return _parse_obstacles(value[key])
        if "x" in value and "y" in value:
            return [_parse_point(value, "obstacles")]
        raise BusinessError(INVALID_INPUT, "obstacles object needs a cells array")
    if not isinstance(value, list):
        raise BusinessError(INVALID_INPUT, "obstacles must be an array")
    return [_parse_point(item, "obstacles") for item in value]


def _parse_channels(value: Any) -> dict[str, Channel]:
    if value is None:
        return {}
    if isinstance(value, dict):
        if "id" in value and ("cells" in value or "positions" in value):
            entries: Iterable[tuple[str, Any]] = [(str(value["id"]), value)]
        else:
            entries = [
                (str(channel_id), channel_value)
                for channel_id, channel_value in value.items()
            ]
    elif isinstance(value, list):
        entries = []
        for item in value:
            if not isinstance(item, dict) or "id" not in item:
                raise BusinessError(INVALID_INPUT, "channel entries need an id")
            entries.append((str(item["id"]), item))
    else:
        raise BusinessError(INVALID_INPUT, "channels must be an object or an array")

    result: dict[str, Channel] = {}
    for channel_id, channel_value in entries:
        if channel_id in result:
            raise BusinessError(INVALID_INPUT, f"duplicate channel id: {channel_id}")
        if isinstance(channel_value, list):
            cells_value = channel_value
        elif isinstance(channel_value, dict):
            cells_value = channel_value.get(
                "cells", channel_value.get("positions", channel_value.get("path"))
            )
        else:
            raise BusinessError(INVALID_INPUT, f"channel {channel_id} needs cells")
        if not isinstance(cells_value, list) or not cells_value:
            raise BusinessError(INVALID_INPUT, f"channel {channel_id} needs a non-empty cells array")
        cells = tuple(_parse_point(item, f"channels.{channel_id}") for item in cells_value)
        result[channel_id] = Channel(id=channel_id, cells=cells)
    return result


def _normalize_timeline(
    config: dict[str, Any],
    width: int,
    height: int,
) -> list[TimelineStep]:
    player_value = _first_present(
        config,
        ("player", "player_sequence", "players", "player_steps"),
    )
    if player_value is None:
        raise BusinessError(INVALID_INPUT, "player sequence is required")

    player_records, shared_times = _sequence_records(player_value, "player")
    if not player_records:
        raise BusinessError(INVALID_INPUT, "player sequence must contain at least one step")
    player_steps = _normalize_step_indices(player_records, "player")

    patrol_value = _first_present(config, ("patrol", "guard", "patrol_sequence"))
    patrol_records, patrol_times, patrol_directions = _patrol_records(
        patrol_value,
        config,
        len(player_records),
    )
    patrol_steps = _normalize_step_indices(patrol_records, "patrol")
    if patrol_steps != player_steps:
        raise BusinessError(
            PAIRING_MISMATCH,
            "patrol and player sequences do not share the same contiguous step indices",
            details={"player_steps": player_steps, "patrol_steps": patrol_steps},
        )

    default_interval = _as_float(
        config.get("time_step", config.get("step_interval", 1.0)),
        "time_step",
    )
    if not math.isfinite(default_interval) or default_interval <= 0:
        raise BusinessError(INVALID_INPUT, "time_step must be a finite positive number")

    timeline: list[TimelineStep] = []
    for index, (player_record, patrol_record) in enumerate(
        zip(player_records, patrol_records, strict=True)
    ):
        player_position = _record_position(player_record, "player")
        _assert_in_bounds(player_position, width, height, "player.position", index)
        patrol_position = _record_position(patrol_record, "patrol")
        _assert_in_bounds(patrol_position, width, height, "patrol.position", index)

        player_time = _record_time(player_record)
        if player_time is None and shared_times is not None:
            player_time = shared_times[index]
        if player_time is None:
            player_time = index * default_interval
        player_time = _as_float(player_time, "player.time")
        if not math.isfinite(player_time):
            raise BusinessError(INVALID_INPUT, "player time must be finite", index)

        patrol_time = _record_time(patrol_record)
        if patrol_time is None and patrol_times is not None:
            patrol_time = patrol_times[index]
        if patrol_time is not None:
            patrol_time = _as_float(patrol_time, "patrol.time")
            if not math.isfinite(patrol_time):
                raise BusinessError(INVALID_INPUT, "patrol time must be finite", index)

        direction_raw = _record_direction(patrol_record)
        if direction_raw is None and patrol_directions is not None:
            direction_raw = patrol_directions[index]
        try:
            direction = normalize_direction(direction_raw)
        except ValueError as exc:
            raise BusinessError(
                INVALID_INPUT,
                f"invalid patrol direction: {exc}",
                index,
                "patrol.direction",
            ) from exc

        event = _record_event(player_record)
        channel_id = _record_channel(player_record, event)
        timeline.append(
            TimelineStep(
                step=index,
                time=player_time,
                player=player_position,
                patrol=patrol_position,
                direction=direction,
                event=event,
                channel_id=channel_id,
                player_time=player_time,
                patrol_time=patrol_time,
            )
        )
    return timeline


def _sequence_records(value: Any, source: str) -> tuple[list[Any], list[Any] | None]:
    if isinstance(value, list):
        return value, None
    if not isinstance(value, dict):
        raise BusinessError(INVALID_INPUT, f"{source} sequence must be an array or object")
    records = value.get("steps", value.get("sequence"))
    if records is not None:
        if not isinstance(records, list):
            raise BusinessError(INVALID_INPUT, f"{source}.steps must be an array")
        return records, value.get("times", value.get("timestamps"))

    positions = value.get("positions", value.get("path", value.get("cells")))
    if positions is None:
        raise BusinessError(INVALID_INPUT, f"{source} sequence is missing steps")
    if not isinstance(positions, list):
        raise BusinessError(INVALID_INPUT, f"{source}.positions must be an array")
    times = value.get("times", value.get("timestamps"))
    events = value.get("events", value.get("interactions"))
    if times is not None and not isinstance(times, list):
        raise BusinessError(INVALID_INPUT, f"{source}.times must be an array")
    if events is not None and not isinstance(events, list):
        raise BusinessError(INVALID_INPUT, f"{source}.events must be an array")
    records = []
    for index, position in enumerate(positions):
        record: dict[str, Any] = {"position": position}
        if times is not None and index < len(times):
            record["time"] = times[index]
        if events is not None and index < len(events):
            record["event"] = events[index]
        if "directions" in value:
            directions = value["directions"]
            if isinstance(directions, list) and index < len(directions):
                record["direction"] = directions[index]
        records.append(record)
    return records, None


def _patrol_records(
    value: Any,
    config: dict[str, Any],
    expected_count: int,
) -> tuple[list[Any], list[Any] | None, list[Any] | None]:
    if value is None:
        raise BusinessError(INVALID_INPUT, "patrol sequence is required")
    if isinstance(value, list):
        records = value
        directions = config.get("directions", config.get("facing"))
        times = None
    elif isinstance(value, dict):
        if "steps" in value or "sequence" in value:
            records = value.get("steps", value.get("sequence"))
            directions = value.get("directions", value.get("facing"))
            times = value.get("times", value.get("timestamps"))
        else:
            records = value.get("positions", value.get("path", value.get("cells")))
            directions = value.get("directions", value.get("facing", config.get("directions")))
            times = value.get("times", value.get("timestamps"))
    else:
        raise BusinessError(INVALID_INPUT, "patrol sequence must be an array or object")

    if not isinstance(records, list) or not records:
        raise BusinessError(INVALID_INPUT, "patrol sequence needs a non-empty steps array")
    if len(records) != expected_count:
        raise BusinessError(
            PAIRING_MISMATCH,
            f"patrol has {len(records)} steps but player has {expected_count}",
        )
    if directions is not None:
        if not isinstance(directions, list):
            raise BusinessError(INVALID_INPUT, "patrol directions must be an array")
        if len(directions) < expected_count:
            raise BusinessError(
                PAIRING_MISMATCH,
                "patrol direction sequence is shorter than the paired timeline",
            )
    if times is not None and not isinstance(times, list):
        raise BusinessError(INVALID_INPUT, "patrol times must be an array")
    return records, times, directions


def _normalize_step_indices(records: list[Any], source: str) -> list[int]:
    steps: list[int] = []
    for expected, record in enumerate(records):
        explicit = _record_step(record)
        if explicit is None:
            actual = expected
        else:
            actual = _as_int(explicit, f"{source}.step")
        if actual != expected:
            raise BusinessError(
                STEP_GAP,
                f"{source} step sequence must be contiguous from 0; expected {expected}, found {actual}",
                expected,
                f"{source}.step",
                {"expected": expected, "found": actual},
            )
        steps.append(actual)
    return steps


def _record_step(record: Any) -> Any:
    if isinstance(record, dict):
        return _first_present(record, ("step", "seq", "sequence", "index", "tick"))
    return None


def _record_position(record: Any, source: str) -> Point:
    if isinstance(record, (list, tuple)) and len(record) >= 2:
        return _parse_point(record, source)
    if not isinstance(record, dict):
        raise BusinessError(INVALID_INPUT, f"{source} step must be an object or [x, y]")
    for key in ("position", "pos", "cell", "xy", "location"):
        if key in record:
            return _parse_point(record[key], f"{source}.position")
    if "x" in record and "y" in record:
        return _parse_point(record, f"{source}.position")
    player_value = record.get(source)
    if player_value is not None:
        return _parse_point(player_value, f"{source}.position")
    raise BusinessError(INVALID_INPUT, f"{source} step is missing position")


def _record_time(record: Any) -> Any:
    if isinstance(record, dict):
        return _first_present(record, ("time", "timestamp", "t", "at"))
    return None


def _record_direction(record: Any) -> Any:
    if isinstance(record, dict):
        return _first_present(record, ("direction", "facing", "orientation", "dir"))
    return None


def _record_event(record: Any) -> dict[str, Any] | None:
    if not isinstance(record, dict):
        return None
    raw_event = _first_present(record, ("event", "interaction", "action"))
    if raw_event is None and "type" in record:
        raw_event = record
    if raw_event is None:
        event: dict[str, Any] | None = None
    elif isinstance(raw_event, str):
        event = {"type": raw_event}
    elif isinstance(raw_event, dict):
        event = copy.deepcopy(raw_event)
    else:
        raise BusinessError(INVALID_INPUT, "event must be a string or object")

    for key in (
        "target_id",
        "target",
        "channel",
        "channel_id",
        "resolve_target",
        "completed",
    ):
        if key in record:
            if event is None:
                event = {}
            event.setdefault(key, record[key])
    return event


def _record_channel(record: Any, event: dict[str, Any] | None) -> str | None:
    if isinstance(record, dict):
        direct = _first_present(record, ("channel_id", "channel"))
        if direct is not None:
            return str(direct)
    if event:
        direct = _first_present(event, ("channel_id", "channel", "section_id"))
        if direct is not None:
            return str(direct)
    return None


def _validate_channels(timeline: list[TimelineStep], channels: dict[str, Channel]) -> None:
    for item in timeline:
        channel_refs: list[str] = []
        if item.channel_id is not None:
            channel_refs.append(item.channel_id)
        if item.event:
            for key in ("channel", "channel_id", "section_id"):
                if key in item.event and item.event[key] is not None:
                    channel_refs.append(str(item.event[key]))
            channel_ids = item.event.get("channel_ids")
            if channel_ids is not None:
                if not isinstance(channel_ids, list):
                    raise BusinessError(
                        UNKNOWN_CHANNEL,
                        "event.channel_ids must be an array",
                        item.step,
                    )
                channel_refs.extend(str(value) for value in channel_ids)
        for channel_id in channel_refs:
            if channel_id not in channels:
                raise BusinessError(
                    UNKNOWN_CHANNEL,
                    f"channel {channel_id!r} is not registered",
                    item.step,
                    "channel",
                    {"channel_id": channel_id},
                )


def _validate_event_cells(
    timeline: list[TimelineStep],
    width: int,
    height: int,
) -> None:
    for item in timeline:
        if not item.event:
            continue
        cells_value = item.event.get("explore_cells")
        if cells_value is not None:
            if not isinstance(cells_value, list):
                raise BusinessError(
                    INVALID_INPUT,
                    "event.explore_cells must be an array",
                    item.step,
                )
            for cell in cells_value:
                _assert_in_bounds(
                    _parse_point(cell, "event.explore_cells"),
                    width,
                    height,
                    "event.explore_cells",
                    item.step,
                )
        if "explore_cell" in item.event:
            _assert_in_bounds(
                _parse_point(item.event["explore_cell"], "event.explore_cell"),
                width,
                height,
                "event.explore_cell",
                item.step,
            )


def _parse_targets(
    value: Any,
    channels: dict[str, Channel],
    width: int,
    height: int,
    config: dict[str, Any],
) -> tuple[Target, ...]:
    if value is None:
        return ()
    if isinstance(value, dict):
        if "id" in value:
            entries: Iterable[tuple[str, Any]] = [(str(value["id"]), value)]
        else:
            entries = [(str(target_id), item) for target_id, item in value.items()]
    elif isinstance(value, list):
        entries = []
        for item in value:
            if not isinstance(item, dict) or "id" not in item:
                raise BusinessError(INVALID_INPUT, "target entries need an id")
            entries.append((str(item["id"]), item))
    else:
        raise BusinessError(INVALID_INPUT, "targets must be an object or an array")

    default_suppression = _parse_memory(config.get("memory")).suppression
    result: list[Target] = []
    seen: set[str] = set()
    for target_id, item in entries:
        if target_id in seen:
            raise BusinessError(DUPLICATE_TARGET, f"duplicate target id: {target_id}")
        seen.add(target_id)
        if not isinstance(item, dict):
            if isinstance(item, (list, tuple)):
                item = {"position": item}
            else:
                raise BusinessError(INVALID_INPUT, f"target {target_id} must be an object")

        channel_id_value = _first_present(item, ("channel_id", "channel", "section_id"))
        channel_id = None if channel_id_value is None else str(channel_id_value)
        if channel_id is not None and channel_id not in channels:
            raise BusinessError(
                UNKNOWN_CHANNEL,
                f"target {target_id} references unregistered channel {channel_id!r}",
                field=f"targets.{target_id}.channel_id",
                details={"channel_id": channel_id},
            )

        kind = str(item.get("kind", item.get("type", "channel" if channel_id else "display")))
        raw_position = _first_present(item, ("position", "anchor", "pos", "cell"))
        cells_value = item.get("cells")
        cells: tuple[Point, ...]
        if cells_value is not None:
            if not isinstance(cells_value, list):
                raise BusinessError(INVALID_INPUT, f"target {target_id}.cells must be an array")
            cells = tuple(_parse_point(cell, f"targets.{target_id}.cells") for cell in cells_value)
        elif raw_position is not None:
            cells = (_parse_point(raw_position, f"targets.{target_id}.position"),)
        elif channel_id is not None:
            cells = channels[channel_id].cells
        else:
            raise BusinessError(
                INVALID_INPUT,
                f"target {target_id} needs a position, cells, or registered channel",
            )
        if not cells:
            raise BusinessError(INVALID_INPUT, f"target {target_id} has no location")
        for cell in cells:
            _assert_in_bounds(cell, width, height, f"targets.{target_id}")

        if raw_position is not None:
            position = _parse_point(raw_position, f"targets.{target_id}.position")
        else:
            position = cells[0]

        base_score_value = _first_present(
            item, ("base_score", "base_prompt", "prompt_score", "base")
        )
        base_score = (
            20.0
            if base_score_value is None
            else _as_float(base_score_value, f"targets.{target_id}.base_score")
        )
        result.append(
            Target(
                id=target_id,
                kind=kind,
                cells=cells,
                position=position,
                importance=_as_int(item.get("importance", 2), f"targets.{target_id}.importance"),
                base_score=base_score,
                urgency_per_step=_as_float(
                    item.get(
                        "urgency_per_step",
                        item.get("urgency", config.get("hint_urgency_per_step", 1.0)),
                    ),
                    f"targets.{target_id}.urgency_per_step",
                ),
                max_score=_as_float(
                    item.get("max_score", item.get("score_cap", 100.0)),
                    f"targets.{target_id}.max_score",
                ),
                suppression=_as_float(
                    item.get(
                        "suppression",
                        item.get("memory_suppression", default_suppression),
                    ),
                    f"targets.{target_id}.suppression",
                ),
                start_step=_as_int(
                    item.get("start_step", item.get("from_step", 0)),
                    f"targets.{target_id}.start_step",
                ),
                channel_id=channel_id,
                label=str(item.get("label", item.get("name", ""))),
            )
        )
    return tuple(result)


def _parse_explored(config: dict[str, Any]) -> frozenset[Point]:
    value = _first_present(
        config,
        ("explored", "explored_regions", "explored_cells", "known_cells"),
    )
    if value is None:
        memory_value = config.get("memory")
        if isinstance(memory_value, dict):
            value = _first_present(memory_value, ("initial", "explored", "explored_cells"))
    if value is None:
        return frozenset()
    if isinstance(value, dict):
        value = value.get("cells", value.get("regions"))
    if not isinstance(value, list):
        raise BusinessError(INVALID_INPUT, "explored region must be an array")

    points: set[Point] = set()
    for item in value:
        if isinstance(item, dict) and ("x0" in item or "width" in item):
            x0 = _as_int(item.get("x0", item.get("x")), "explored.x0")
            y0 = _as_int(item.get("y0", item.get("y")), "explored.y0")
            x1 = _as_int(item.get("x1", x0 + _as_int(item.get("width", 1), "explored.width") - 1), "explored.x1")
            y1 = _as_int(item.get("y1", y0 + _as_int(item.get("height", 1), "explored.height") - 1), "explored.y1")
            for y in range(min(y0, y1), max(y0, y1) + 1):
                for x in range(min(x0, x1), max(x0, x1) + 1):
                    points.add((x, y))
        elif isinstance(item, dict) and "cells" in item:
            for cell in item["cells"]:
                points.add(_parse_point(cell, "explored.cells"))
        else:
            points.add(_parse_point(item, "explored"))
    return frozenset(points)


def _parse_vision(value: Any) -> VisionConfig:
    if value is None:
        value = {}
    if not isinstance(value, dict):
        raise BusinessError(INVALID_INPUT, "vision must be an object")
    range_value = _first_present(value, ("range_cells", "range", "max_range", "distance"))
    half_angle_value = _first_present(
        value,
        ("half_angle_degrees", "half_angle", "fov_half_angle"),
    )
    if half_angle_value is None and "fov_degrees" in value:
        half_angle_value = _as_float(value["fov_degrees"], "vision.fov_degrees") / 2.0
    return VisionConfig(
        range_cells=12.0 if range_value is None else _as_float(range_value, "vision.range_cells"),
        half_angle_degrees=60.0
        if half_angle_value is None
        else _as_float(half_angle_value, "vision.half_angle_degrees"),
        corner_touch_blocks=bool(value.get("corner_touch_blocks", True)),
        edge_touch_blocks=bool(value.get("edge_touch_blocks", True)),
    )


def _parse_alert(value: Any) -> AlertConfig:
    if value is None:
        value = {}
    if not isinstance(value, dict):
        raise BusinessError(INVALID_INPUT, "alert config must be an object")
    thresholds_value = value.get("thresholds", {})
    if not isinstance(thresholds_value, dict):
        raise BusinessError(INVALID_INPUT, "alert.thresholds must be an object")
    defaults = {"light": 30.0, "focus": 60.0, "converge": 85.0}
    thresholds = {
        key: _as_float(thresholds_value.get(key, defaults[key]), f"alert.thresholds.{key}")
        for key in defaults
    }
    gain_value = _first_present(value, ("gain_per_visible_step", "visible_gain", "gain"))
    gain = (
        12.0
        if gain_value is None
        else _as_float(gain_value, "alert.gain_per_visible_step")
    )
    return AlertConfig(
        gain_per_visible_step=gain,
        same_cell_gain_multiplier=_as_float(
            value.get("same_cell_gain_multiplier", 1.5),
            "alert.same_cell_gain_multiplier",
        ),
        stationary_decay_per_step=_as_float(
            value.get("stationary_decay_per_step", value.get("stationary_decay", 3.0)),
            "alert.stationary_decay_per_step",
        ),
        unseen_decay_per_step=_as_float(
            value.get("unseen_decay_per_step", value.get("unseen_decay", 1.5)),
            "alert.unseen_decay_per_step",
        ),
        disengaged_after_steps=_as_int(
            value.get("disengaged_after_steps", value.get("disengaged_after", 4)),
            "alert.disengaged_after_steps",
        ),
        disengaged_decay_per_step=_as_float(
            value.get("disengaged_decay_per_step", value.get("disengaged_decay", 8.0)),
            "alert.disengaged_decay_per_step",
        ),
        maximum=_as_float(
            value.get("maximum", value.get("max", value.get("cap", 100.0))),
            "alert.maximum",
        ),
        round_digits=_as_int(value.get("round_digits", 6), "alert.round_digits"),
        thresholds=thresholds,
    )


def _parse_memory(value: Any) -> MemoryConfig:
    if value is None:
        value = {}
    if not isinstance(value, dict):
        raise BusinessError(INVALID_INPUT, "memory config must be an object")
    return MemoryConfig(
        suppression=_as_float(
            value.get("suppression", value.get("suppression_gain", 0.45)),
            "memory.suppression",
        ),
        auto_explore_player=bool(value.get("auto_explore_player", True)),
        explore_channels_on_enter=bool(value.get("explore_channels_on_enter", True)),
    )


def _parse_hints(value: Any) -> HintConfig:
    if value is None:
        value = {}
    if not isinstance(value, dict):
        raise BusinessError(INVALID_INPUT, "hint budget must be an object")
    thresholds_value = value.get("thresholds", {})
    if not isinstance(thresholds_value, dict):
        raise BusinessError(INVALID_INPUT, "hint_budget.thresholds must be an object")
    defaults = {"light": 40.0, "focus": 65.0, "converge": 85.0}
    thresholds = {
        key: _as_float(thresholds_value.get(key, defaults[key]), f"hint_budget.thresholds.{key}")
        for key in defaults
    }
    labels_value = value.get("labels", {})
    if not isinstance(labels_value, dict):
        raise BusinessError(INVALID_INPUT, "hint_budget.labels must be an object")
    labels = {
        "light": str(labels_value.get("light", "轻提示")),
        "focus": str(labels_value.get("focus", "重点提示")),
        "converge": str(labels_value.get("converge", "收束提示")),
    }
    return HintConfig(
        total_budget=_as_int(
            value.get("total", value.get("max_hints", value.get("budget", 4))),
            "hint_budget.total",
        ),
        max_per_step=_as_int(
            value.get("per_step", value.get("max_per_step", 1)),
            "hint_budget.per_step",
        ),
        cooldown_steps=_as_int(
            value.get("cooldown_steps", value.get("cooldown", 0)),
            "hint_budget.cooldown_steps",
        ),
        thresholds=thresholds,
        labels=labels,
    )


def _parse_point(value: Any, field: str) -> Point:
    if isinstance(value, dict):
        if "x" in value and "y" in value:
            return (
                _as_int(value["x"], f"{field}.x"),
                _as_int(value["y"], f"{field}.y"),
            )
        if "position" in value:
            return _parse_point(value["position"], field)
        raise BusinessError(INVALID_INPUT, f"{field} must contain integer x and y")
    if isinstance(value, str):
        pieces = [piece.strip() for piece in value.split(",")]
        if len(pieces) == 2:
            try:
                return (_as_int(pieces[0], f"{field}.x"), _as_int(pieces[1], f"{field}.y"))
            except BusinessError:
                pass
    if isinstance(value, (list, tuple)) and len(value) >= 2:
        return (_as_int(value[0], f"{field}.x"), _as_int(value[1], f"{field}.y"))
    raise BusinessError(INVALID_INPUT, f"{field} must be an [x, y] integer pair")


def _as_int(value: Any, field: str) -> int:
    if isinstance(value, bool):
        raise BusinessError(INVALID_INPUT, f"{field} must be an integer")
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise BusinessError(INVALID_INPUT, f"{field} must be an integer") from exc
    try:
        as_float = float(value)
    except (TypeError, ValueError):
        as_float = float(number)
    if as_float != number:
        raise BusinessError(INVALID_INPUT, f"{field} must be an integer")
    return number


def _as_float(value: Any, field: str) -> float:
    if isinstance(value, bool):
        raise BusinessError(INVALID_INPUT, f"{field} must be a number")
    try:
        return float(value)
    except (TypeError, ValueError) as exc:
        raise BusinessError(INVALID_INPUT, f"{field} must be a number") from exc


def _assert_in_bounds(
    point: Point,
    width: int,
    height: int,
    field: str,
    step: int | None = None,
) -> None:
    x, y = point
    if x < 0 or y < 0 or x >= width or y >= height:
        raise BusinessError(
            OUT_OF_BOUNDS,
            f"{field} position {list(point)} is outside {width}x{height} grid",
            step,
            field,
            {"position": list(point), "width": width, "height": height},
        )


def _first_present(mapping: dict[str, Any], keys: Iterable[str]) -> Any:
    for key in keys:
        if key in mapping and mapping[key] is not None:
            return mapping[key]
    return None
