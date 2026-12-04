"""Data model, validation and serialization for the fixed terrain dataset."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

Point = tuple[int, int]


class DatasetError(ValueError):
    """Raised when generated or loaded data violates the expected schema."""


@dataclass(frozen=True)
class Cell:
    elevation: int
    passable: bool
    contour: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "elevation": self.elevation,
            "passable": self.passable,
            "contour": self.contour,
        }


@dataclass
class Terrain:
    width: int
    height: int
    contour_interval: int
    cells: list[list[Cell]]

    @property
    def bounds(self) -> tuple[int, int, int, int]:
        return (0, 0, self.width - 1, self.height - 1)

    def in_bounds(self, x: int, y: int) -> bool:
        return 0 <= x < self.width and 0 <= y < self.height

    def cell(self, x: int, y: int) -> Cell:
        if not self.in_bounds(x, y):
            raise DatasetError(f"cell ({x},{y}) outside terrain")
        return self.cells[y][x]

    def elevation(self, x: int, y: int) -> int:
        return self.cell(x, y).elevation

    def passable(self, x: int, y: int) -> bool:
        return self.cell(x, y).passable

    def passability_table(self) -> list[list[int]]:
        return [[1 if cell.passable else 0 for cell in row] for row in self.cells]

    def neighbors(
        self, x: int, y: int, diagonal: bool = True
    ) -> list[tuple[int, int]]:
        offsets = (
            (-1, -1),
            (0, -1),
            (1, -1),
            (-1, 0),
            (1, 0),
            (-1, 1),
            (0, 1),
            (1, 1),
        )
        if not diagonal:
            offsets = ((-1, 0), (1, 0), (0, -1), (0, 1))
        result: list[tuple[int, int]] = []
        for dx, dy in offsets:
            nx, ny = x + dx, y + dy
            if self.in_bounds(nx, ny):
                result.append((nx, ny))
        return result

    def contour_adjacency(self) -> dict[str, list[list[int]]]:
        """Return 8-neighbour adjacency between marked contour cells."""
        adjacency: dict[str, list[list[int]]] = {}
        for y in range(self.height):
            for x in range(self.width):
                if not self.cells[y][x].contour:
                    continue
                neighbours = [
                    (nx, ny)
                    for nx, ny in self.neighbors(x, y, diagonal=True)
                    if self.cells[ny][nx].contour
                ]
                adjacency[f"{x},{y}"] = [list(p) for p in neighbours]
        return adjacency

    def contour_components(self) -> list[list[list[int]]]:
        """Return connected components of contour-marked cells."""
        if not any(cell.contour for row in self.cells for cell in row):
            return []
        unseen = {
            (x, y)
            for y in range(self.height)
            for x in range(self.width)
            if self.cells[y][x].contour
        }
        components: list[list[list[int]]] = []
        while unseen:
            seed = min(unseen)
            unseen.remove(seed)
            stack = [seed]
            component: list[Point] = []
            while stack:
                x, y = stack.pop()
                component.append((x, y))
                for nx, ny in self.neighbors(x, y, diagonal=True):
                    if (nx, ny) in unseen and self.cells[ny][nx].contour:
                        unseen.remove((nx, ny))
                        stack.append((nx, ny))
            components.append([list(p) for p in sorted(component)])
        return components

    def to_dict(self) -> dict[str, Any]:
        return {
            "width": self.width,
            "height": self.height,
            "contour_interval": self.contour_interval,
            "cells": [[cell.to_dict() for cell in row] for row in self.cells],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Terrain":
        try:
            width = int(data["width"])
            height = int(data["height"])
            interval = int(data["contour_interval"])
            raw_cells = data["cells"]
        except (KeyError, TypeError, ValueError) as exc:
            raise DatasetError(f"invalid terrain header: {exc}") from exc
        if width <= 0 or height <= 0:
            raise DatasetError("terrain width and height must be positive")
        if interval <= 0:
            raise DatasetError("contour_interval must be positive")
        if not isinstance(raw_cells, list) or len(raw_cells) != height:
            raise DatasetError("terrain row count does not match height")
        cells: list[list[Cell]] = []
        for y, row in enumerate(raw_cells):
            if not isinstance(row, list) or len(row) != width:
                raise DatasetError(f"terrain row {y} does not match width")
            parsed: list[Cell] = []
            for x, raw in enumerate(row):
                if isinstance(raw, dict):
                    try:
                        elevation = int(raw["elevation"])
                        passable = bool(raw["passable"])
                        contour = bool(raw.get("contour", False))
                    except (KeyError, TypeError, ValueError) as exc:
                        raise DatasetError(f"invalid cell ({x},{y}): {exc}") from exc
                elif isinstance(raw, (list, tuple)) and len(raw) in (2, 3):
                    elevation = int(raw[0])
                    passable = bool(raw[1])
                    contour = bool(raw[2]) if len(raw) == 3 else False
                else:
                    raise DatasetError(f"invalid cell representation at ({x},{y})")
                parsed.append(Cell(elevation, passable, contour))
            cells.append(parsed)
        return cls(width, height, interval, cells)


@dataclass
class Checkpoint:
    id: int
    name: str
    x: int
    y: int
    radius: int
    description: dict[str, Any] = field(default_factory=dict)

    @property
    def position(self) -> Point:
        return (self.x, self.y)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "x": self.x,
            "y": self.y,
            "radius": self.radius,
            "description": dict(self.description),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Checkpoint":
        try:
            cid = int(data["id"])
            x = int(data["x"])
            y = int(data["y"])
            radius = int(data["radius"])
        except (KeyError, TypeError, ValueError) as exc:
            raise DatasetError(f"invalid checkpoint: {exc}") from exc
        if radius <= 0:
            raise DatasetError(f"checkpoint {cid} radius must be positive")
        return cls(
            id=cid,
            name=str(data.get("name", f"CP{cid}")),
            x=x,
            y=y,
            radius=radius,
            description=dict(data.get("description", {})),
        )


@dataclass(frozen=True)
class TrackEvent:
    t: int
    kind: str
    x: int
    y: int
    checkpoint: int | None = None
    context_checkpoint: int | None = None
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "t": self.t,
            "kind": self.kind,
            "x": self.x,
            "y": self.y,
        }
        if self.checkpoint is not None:
            data["checkpoint"] = self.checkpoint
        if self.context_checkpoint is not None:
            data["context_checkpoint"] = self.context_checkpoint
        if self.note:
            data["note"] = self.note
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TrackEvent":
        try:
            t = int(data["t"])
            x = int(data["x"])
            y = int(data["y"])
        except (KeyError, TypeError, ValueError) as exc:
            raise DatasetError(f"invalid track event: {exc}") from exc
        checkpoint = data.get("checkpoint")
        context = data.get("context_checkpoint")
        return cls(
            t=t,
            kind=str(data.get("kind", "position")),
            x=x,
            y=y,
            checkpoint=int(checkpoint) if checkpoint is not None else None,
            context_checkpoint=int(context) if context is not None else None,
            note=str(data.get("note", "")),
        )


@dataclass
class Dataset:
    seed: int
    terrain: Terrain
    start: Checkpoint
    checkpoints: list[Checkpoint]
    course_order: list[int]
    track_events: list[TrackEvent]
    truths: list[dict[str, Any]]
    visibility_truth: dict[str, Any]
    observer_height: float = 1.5
    scan_angle_step_deg: float = 2.0
    scan_radial_step: float = 0.5
    metadata: dict[str, Any] = field(default_factory=dict)

    def checkpoint_map(self) -> dict[int, Checkpoint]:
        return {cp.id: cp for cp in self.checkpoints}

    def checkpoint(self, cid: int) -> Checkpoint:
        try:
            return self.checkpoint_map()[cid]
        except KeyError as exc:
            raise DatasetError(f"unknown checkpoint {cid}") from exc

    def ordered_checkpoints(self) -> list[Checkpoint]:
        return [self.checkpoint(cid) for cid in self.course_order]

    def to_dict(self) -> dict[str, Any]:
        return {
            "seed": self.seed,
            "terrain": self.terrain.to_dict(),
            "start": self.start.to_dict(),
            "checkpoints": [cp.to_dict() for cp in self.checkpoints],
            "course_order": list(self.course_order),
            "track_events": [event.to_dict() for event in self.track_events],
            "truths": [dict(item) for item in self.truths],
            "visibility_truth": self.visibility_truth,
            "observer_height": self.observer_height,
            "scan_angle_step_deg": self.scan_angle_step_deg,
            "scan_radial_step": self.scan_radial_step,
            "metadata": dict(self.metadata),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Dataset":
        try:
            seed = int(data.get("seed", 0))
            terrain = Terrain.from_dict(data["terrain"])
            start = Checkpoint.from_dict(data["start"])
            checkpoints = [
                Checkpoint.from_dict(item) for item in data["checkpoints"]
            ]
            course_order = [int(v) for v in data["course_order"]]
            events = [
                TrackEvent.from_dict(item) for item in data.get("track_events", [])
            ]
        except (KeyError, TypeError, ValueError) as exc:
            raise DatasetError(f"invalid dataset: {exc}") from exc
        truths = [dict(item) for item in data.get("truths", [])]
        visibility_truth = dict(data.get("visibility_truth", {}))
        metadata = dict(data.get("metadata", {}))
        dataset = cls(
            seed=seed,
            terrain=terrain,
            start=start,
            checkpoints=checkpoints,
            course_order=course_order,
            track_events=events,
            truths=truths,
            visibility_truth=visibility_truth,
            observer_height=float(data.get("observer_height", 1.5)),
            scan_angle_step_deg=float(data.get("scan_angle_step_deg", 2.0)),
            scan_radial_step=float(data.get("scan_radial_step", 0.5)),
            metadata=metadata,
        )
        dataset.validate()
        return dataset

    def validate(self) -> None:
        cp_ids = {cp.id for cp in self.checkpoints}
        if len(cp_ids) != len(self.checkpoints):
            raise DatasetError("checkpoint ids must be unique")
        if not self.start or self.start.id != 0:
            raise DatasetError("start checkpoint must use id 0")
        if set(self.course_order) != cp_ids:
            raise DatasetError("course_order must contain every checkpoint exactly once")
        if len(self.course_order) != len(cp_ids):
            raise DatasetError("course_order contains duplicate checkpoints")
        for cp in self.checkpoints:
            if cp.radius <= 0:
                raise DatasetError(f"checkpoint {cp.id} has invalid radius")
        for event in self.track_events:
            if event.checkpoint is not None and event.checkpoint not in cp_ids:
                raise DatasetError(f"event references unknown checkpoint {event.checkpoint}")
            if (
                event.context_checkpoint is not None
                and event.context_checkpoint not in cp_ids
            ):
                raise DatasetError(
                    f"event references unknown context checkpoint "
                    f"{event.context_checkpoint}"
                )
        if self.observer_height < 0:
            raise DatasetError("observer_height must not be negative")
        if self.scan_angle_step_deg <= 0 or self.scan_angle_step_deg > 360:
            raise DatasetError("scan_angle_step_deg must be in (0, 360]")
        if self.scan_radial_step <= 0:
            raise DatasetError("scan_radial_step must be positive")


def dataset_path(path: str | Path | None = None) -> Path:
    if path is not None:
        return Path(path)
    return (
        Path(__file__).resolve().parent.parent
        / "generated"
        / "terrain_seed42.json"
    )


def save_dataset(dataset: Dataset, path: str | Path) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(dataset.to_dict(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return target


def load_dataset(path: str | Path) -> Dataset:
    source = Path(path)
    if not source.exists():
        raise FileNotFoundError(f"dataset not found: {source}")
    try:
        raw = json.loads(source.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise DatasetError(f"invalid JSON in {source}: {exc}") from exc
    return Dataset.from_dict(raw)


def points_to_lists(points: Iterable[Point]) -> list[list[int]]:
    return [[x, y] for x, y in sorted(points)]
