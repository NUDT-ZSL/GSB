"""Stage description parsing and construction of the two-level graph index."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping, Sequence

from .geometry import BBox, Cell, bbox_from_cells, clip_bbox_to_size, neighbor_cells
from .model import (
    DynamicSourceEvent,
    FineNode,
    Interval,
    Level,
    Mission,
    RegionNode,
    StageIndex,
    StaticObstacle,
)


def _require_mapping(value: object, label: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{label} must be a JSON object")
    return value


def _parse_cell(value: object, label: str) -> Cell:
    if isinstance(value, Mapping):
        try:
            return (int(value["x"]), int(value["y"]))
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"{label} must be [x, y] or {{x, y}}") from exc
    if isinstance(value, (list, tuple)) and len(value) == 2:
        try:
            return (int(value[0]), int(value[1]))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{label} must contain integer coordinates") from exc
    raise ValueError(f"{label} must be [x, y] or {{x, y}}")


def _parse_grid(
    rows: Sequence[object], width: int, height: int, label: str
) -> list[list[int]]:
    if len(rows) != height:
        raise ValueError(f"{label} has {len(rows)} rows, expected {height}")
    parsed: list[list[int]] = []
    for y, row in enumerate(rows):
        if isinstance(row, str):
            values = [int(char) for char in row]
        elif isinstance(row, (list, tuple)):
            values = [int(value) for value in row]
        else:
            raise ValueError(f"{label}[{y}] must be a string or array")
        if len(values) != width:
            raise ValueError(f"{label}[{y}] has {len(values)} cells, expected {width}")
        parsed.append(values)
    return parsed


def _parse_walkable(data: Mapping[str, Any], width: int, height: int) -> list[list[bool]]:
    raw = data.get("walkable", data.get("grid"))
    if raw is None:
        return [[True for _ in range(width)] for _ in range(height)]
    if not isinstance(raw, (list, tuple)):
        raise ValueError("walkable must be an array of rows")
    if len(raw) != height:
        raise ValueError(f"walkable has {len(raw)} rows, expected {height}")

    result: list[list[bool]] = []
    for y, row in enumerate(raw):
        if isinstance(row, str):
            if len(row) != width:
                raise ValueError(f"walkable[{y}] has {len(row)} cells, expected {width}")
            result.append([char not in "#Xx" for char in row])
        elif isinstance(row, (list, tuple)):
            if len(row) != width:
                raise ValueError(f"walkable[{y}] has {len(row)} cells, expected {width}")
            result.append([bool(value) for value in row])
        else:
            raise ValueError(f"walkable[{y}] must be a string or array")
    return result


def _parse_region_map(
    data: Mapping[str, Any], width: int, height: int
) -> dict[Cell, int]:
    raw = data.get("regions", data.get("region_ids"))
    if raw is None:
        return {(x, y): 0 for y in range(height) for x in range(width)}
    if not isinstance(raw, (list, tuple)):
        raise ValueError("regions must be an array of rows")
    if len(raw) != height:
        raise ValueError(f"regions has {len(raw)} rows, expected {height}")

    region_map: dict[Cell, int] = {}
    for y, row in enumerate(raw):
        if isinstance(row, str):
            values = [int(char) for char in row]
        elif isinstance(row, (list, tuple)):
            values = [int(value) for value in row]
        else:
            raise ValueError(f"regions[{y}] must be a string or array")
        if len(values) != width:
            raise ValueError(f"regions[{y}] has {len(values)} cells, expected {width}")
        for x, value in enumerate(values):
            if value < 0:
                raise ValueError(f"region id at {x},{y} must be non-negative")
            region_map[(x, y)] = value
    return region_map


def _parse_wall_entries(
    data: Mapping[str, Any], width: int, height: int
) -> tuple[list[StaticObstacle], set[Cell]]:
    entries: list[object] = []
    for key in ("walls", "static_walls", "obstacles"):
        value = data.get(key)
        if value is not None:
            if not isinstance(value, (list, tuple)):
                raise ValueError(f"{key} must be an array")
            entries.extend(value)
    wall_cells = data.get("wall_cells")
    if wall_cells is not None:
        if not isinstance(wall_cells, (list, tuple)):
            raise ValueError("wall_cells must be an array")
        entries.extend(wall_cells)

    obstacles: list[StaticObstacle] = []
    all_cells: set[Cell] = set()
    for index, raw in enumerate(entries):
        if isinstance(raw, Mapping):
            source_id = str(raw.get("id", raw.get("source_id", f"W{index + 1}")))
            bbox_value = raw.get("bbox", raw.get("bounds"))
            if bbox_value is None and "cells" in raw:
                cells = {_parse_cell(cell, f"walls[{index}].cells") for cell in raw["cells"]}
                if not cells:
                    continue
                bbox = bbox_from_cells(cells)
            elif bbox_value is None:
                raise ValueError(f"walls[{index}] needs bbox or cells")
            else:
                bbox = BBox.from_value(bbox_value)
                cells = set(bbox.cells())
        else:
            if isinstance(raw, (list, tuple)) and len(raw) == 2:
                cell = _parse_cell(raw, f"walls[{index}]")
                cells = {cell}
                bbox = BBox(cell[0], cell[1], cell[0], cell[1])
            else:
                bbox = BBox.from_value(raw)
                cells = set(bbox.cells())
            source_id = f"W{index + 1}"

        clipped = clip_bbox_to_size(bbox, width, height)
        if clipped is None:
            continue
        clipped_cells = {cell for cell in cells if 0 <= cell[0] < width and 0 <= cell[1] < height}
        if not clipped_cells:
            clipped_cells = set(clipped.cells())
        all_cells.update(clipped_cells)
        obstacles.append(
            StaticObstacle(
                source_id=source_id,
                bbox=clipped,
                cells=frozenset(clipped_cells),
                region_ids=(),
            )
        )
    return obstacles, all_cells


def _parse_interval(value: object, label: str) -> tuple[Interval, str, bool]:
    if isinstance(value, Mapping):
        try:
            start = int(value["start"] if "start" in value else value["from"])
            end = int(value["end"] if "end" in value else value["to"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"{label} interval needs integer start/end") from exc
        state = str(value.get("state", ""))
        blocking = bool(value.get("blocking", True))
        return Interval(start, end), state, blocking
    if isinstance(value, (list, tuple)) and len(value) >= 2:
        try:
            return Interval(int(value[0]), int(value[1])), "", True
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{label} interval needs integer start/end") from exc
    raise ValueError(f"{label} interval must be [start, end] or an object")


def _event_intervals(
    raw: Mapping[str, Any], label: str, default_state: str
) -> list[tuple[Interval, str, bool]]:
    intervals: list[tuple[Interval, str, bool]] = []
    for key in (
        "blocked_intervals",
        "open_intervals",
        "station_intervals",
        "active_intervals",
        "intervals",
        "events",
    ):
        value = raw.get(key)
        if value is None:
            continue
        if not isinstance(value, (list, tuple)):
            raise ValueError(f"{label}.{key} must be an array")
        for index, item in enumerate(value):
            interval, state, blocking = _parse_interval(item, f"{label}.{key}[{index}]")
            intervals.append((interval, state or default_state, blocking))

    if "start" in raw and "end" in raw:
        interval = Interval(int(raw["start"]), int(raw["end"]))
        intervals.append(
            (interval, str(raw.get("state", default_state)), bool(raw.get("blocking", True)))
        )

    open_at_value = raw.get("open_at")
    close_at_value = raw.get("close_at")
    if open_at_value is not None:
        opens = (
            list(open_at_value)
            if isinstance(open_at_value, (list, tuple))
            else [open_at_value]
        )
        closes = (
            list(close_at_value)
            if isinstance(close_at_value, (list, tuple))
            else ([] if close_at_value is None else [close_at_value])
        )
        for index, open_time in enumerate(opens):
            if index < len(closes):
                intervals.append(
                    (
                        Interval(int(open_time), int(closes[index])),
                        default_state,
                        True,
                    )
                )
            else:
                intervals.append(
                    (Interval(int(open_time), int(open_time)), default_state, True)
                )

    changes = raw.get("state_changes")
    if isinstance(changes, list) and changes:
        active_start: int | None = None
        for change in changes:
            if not isinstance(change, Mapping):
                raise ValueError(f"{label}.state_changes entries must be objects")
            time = int(change["time"])
            state = str(change.get("state", "open"))
            if state in ("open", "stationed", "blocking", "active"):
                if active_start is None:
                    active_start = time
            else:
                if active_start is not None:
                    intervals.append((Interval(active_start, max(active_start, time - 1)), state, True))
                    active_start = None
        if active_start is not None:
            end_time = int(raw.get("end", raw.get("timeline_end", active_start)))
            intervals.append(
                (Interval(active_start, max(active_start, end_time)), default_state, True)
            )
    return intervals


def _parse_source_events(
    data: Mapping[str, Any], width: int, height: int
) -> tuple[DynamicSourceEvent, ...]:
    events: list[DynamicSourceEvent] = []
    for section, kind, default_state in (
        ("mechanisms", "mechanism", "open"),
        ("actors", "actor", "stationed"),
    ):
        raw_section = data.get(section, [])
        if not isinstance(raw_section, (list, tuple)):
            raise ValueError(f"{section} must be an array")
        for index, raw_value in enumerate(raw_section):
            raw = _require_mapping(raw_value, f"{section}[{index}]")
            source_id = str(raw.get("id", raw.get("source_id", f"{kind[0].upper()}{index + 1}")))
            bbox_value = raw.get("bbox", raw.get("bounds"))
            if bbox_value is None:
                raise ValueError(f"{section}[{index}] needs a bbox")
            bbox = clip_bbox_to_size(BBox.from_value(bbox_value), width, height)
            if bbox is None:
                continue
            label = f"{section}[{index}]"
            for interval, state, blocking in _event_intervals(raw, label, default_state):
                if not blocking:
                    continue
                events.append(
                    DynamicSourceEvent(
                        source_id=source_id,
                        kind=kind,
                        bbox=bbox,
                        interval=interval,
                        state=state or default_state,
                    )
                )

    generic = data.get("dynamic_events", [])
    if generic:
        if not isinstance(generic, (list, tuple)):
            raise ValueError("dynamic_events must be an array")
        for index, raw_value in enumerate(generic):
            raw = _require_mapping(raw_value, f"dynamic_events[{index}]")
            source_id = str(raw.get("source_id", raw.get("id", f"E{index + 1}")))
            kind = str(raw.get("kind", "mechanism"))
            bbox = clip_bbox_to_size(BBox.from_value(raw["bbox"]), width, height)
            if bbox is None:
                continue
            interval = Interval(int(raw["start"]), int(raw["end"]))
            if not bool(raw.get("blocking", True)):
                continue
            events.append(
                DynamicSourceEvent(
                    source_id=source_id,
                    kind=kind,
                    bbox=bbox,
                    interval=interval,
                    state=str(raw.get("state", "active")),
                )
            )

    events.sort(
        key=lambda event: (
            event.interval.start,
            event.interval.end,
            event.source_id,
            event.kind,
            event.bbox,
        )
    )
    return tuple(events)


def _parse_missions(data: Mapping[str, Any]) -> tuple[Mission, ...]:
    raw_missions = data.get("missions", data.get("tasks", []))
    if not isinstance(raw_missions, (list, tuple)):
        raise ValueError("tasks/missions must be an array")
    missions: list[Mission] = []
    for index, raw_value in enumerate(raw_missions):
        raw = _require_mapping(raw_value, f"tasks[{index}]")
        task_id = str(raw.get("id", raw.get("task_id", f"T{index + 1}")))
        start = _parse_cell(raw["start"], f"tasks[{index}].start")
        goal = _parse_cell(raw["goal"], f"tasks[{index}].goal")
        start_time = int(raw.get("start_time", 0))
        withheld = raw.get("withhold_sources", raw.get("withheld_sources", []))
        if isinstance(withheld, str):
            withheld_tuple = (withheld,)
        elif isinstance(withheld, (list, tuple)):
            withheld_tuple = tuple(sorted(str(item) for item in withheld))
        else:
            raise ValueError(f"tasks[{index}].withhold_sources must be an array")
        missions.append(
            Mission(
                task_id=task_id,
                start=start,
                goal=goal,
                start_time=start_time,
                withhold_sources=withheld_tuple,
            )
        )
    return tuple(missions)


def build_stage_index(
    width: int,
    height: int,
    walkable_cells: frozenset[Cell],
    region_map: dict[Cell, int],
) -> StageIndex:
    fine_nodes: dict[Cell, FineNode] = {}
    for y in range(height):
        for x in range(width):
            cell = (x, y)
            passable = cell in walkable_cells
            neighbors = tuple(
                neighbor
                for neighbor in neighbor_cells(cell)
                if 0 <= neighbor[0] < width and 0 <= neighbor[1] < height
            )
            fine_nodes[cell] = FineNode(
                cell=cell,
                passable=passable,
                region_id=region_map[cell],
                neighbors=neighbors,
            )

    region_cell_map: dict[int, list[Cell]] = {}
    for cell, region_id in region_map.items():
        region_cell_map.setdefault(region_id, []).append(cell)
    for cells in region_cell_map.values():
        cells.sort()

    adjacency: dict[int, set[int]] = {region_id: set() for region_id in region_cell_map}
    for cell in sorted(walkable_cells):
        region_id = region_map[cell]
        for neighbor in fine_nodes[cell].neighbors:
            if neighbor not in walkable_cells:
                continue
            neighbor_region = region_map[neighbor]
            if neighbor_region == region_id:
                continue
            adjacency[region_id].add(neighbor_region)
            adjacency[neighbor_region].add(region_id)

    region_nodes: dict[int, RegionNode] = {}
    for region_id in sorted(region_cell_map):
        region_nodes[region_id] = RegionNode(
            region_id=region_id,
            passable=any(cell in walkable_cells for cell in region_cell_map[region_id]),
            neighbors=tuple(sorted(adjacency[region_id])),
        )

    return StageIndex(
        width=width,
        height=height,
        fine_nodes=fine_nodes,
        region_nodes=region_nodes,
        region_cells={
            region_id: tuple(cells) for region_id, cells in sorted(region_cell_map.items())
        },
    )


def parse_level(data: Mapping[str, Any]) -> Level:
    data = _require_mapping(data, "level")
    try:
        width = int(data["width"])
        height = int(data["height"])
    except KeyError as exc:
        raise ValueError("level needs integer width and height") from exc
    if width <= 0 or height <= 0:
        raise ValueError("width and height must be positive")

    name = str(data.get("name", "stage"))
    seed = int(data.get("seed", 0))
    walkable_grid = _parse_walkable(data, width, height)
    region_map = _parse_region_map(data, width, height)

    static_obstacles, wall_cells = _parse_wall_entries(data, width, height)
    matrix_blocked = {
        (x, y)
        for y, row in enumerate(walkable_grid)
        for x, passable in enumerate(row)
        if not passable
    }
    synthetic_cells = sorted(matrix_blocked - wall_cells)
    if synthetic_cells:
        for cell in synthetic_cells:
            static_obstacles.append(
                StaticObstacle(
                    source_id=f"grid#{cell[0]},{cell[1]}",
                    bbox=BBox(cell[0], cell[1], cell[0], cell[1]),
                    cells=frozenset({cell}),
                    region_ids=(region_map[cell],),
                )
            )
    wall_cells.update(matrix_blocked)

    walkable_cells = frozenset(
        (x, y)
        for y in range(height)
        for x in range(width)
        if walkable_grid[y][x] and (x, y) not in wall_cells
    )

    decorated_obstacles: list[StaticObstacle] = []
    for obstacle in static_obstacles:
        region_ids = tuple(sorted({region_map[cell] for cell in obstacle.cells}))
        decorated_obstacles.append(
            StaticObstacle(
                source_id=obstacle.source_id,
                bbox=obstacle.bbox,
                cells=obstacle.cells,
                region_ids=region_ids,
                kind=obstacle.kind,
            )
        )
    static_obstacles = decorated_obstacles

    source_events = _parse_source_events(data, width, height)
    missions = _parse_missions(data)

    default_horizon = max(
        [event.interval.end for event in source_events]
        + [mission.start_time for mission in missions]
        + [0]
    ) + 100
    timeline_end = int(data.get("timeline_end", default_horizon))
    if timeline_end < 0:
        raise ValueError("timeline_end must be non-negative")

    index = build_stage_index(width, height, walkable_cells, region_map)
    return Level(
        name=name,
        seed=seed,
        width=width,
        height=height,
        walkable_cells=walkable_cells,
        region_map=region_map,
        static_obstacles=tuple(static_obstacles),
        source_events=source_events,
        missions=missions,
        timeline_end=timeline_end,
        index=index,
    )


def load_level(path: str | Path) -> Level:
    source = Path(path)
    try:
        data = json.loads(source.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise FileNotFoundError(f"stage sample not found: {source}") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid JSON in {source}: {exc}") from exc
    return parse_level(data)


def load_level_text(text: str) -> Level:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid stage JSON: {exc}") from exc
    return parse_level(data)

