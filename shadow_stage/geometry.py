"""Small, dependency-free geometry helpers used by the stage kernel."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Iterator

Cell = tuple[int, int]


def _sign(value: int) -> int:
    return (value > 0) - (value < 0)


@dataclass(frozen=True, order=True)
class BBox:
    """An inclusive integer bounding box."""

    min_x: int
    min_y: int
    max_x: int
    max_y: int

    def __post_init__(self) -> None:
        if self.min_x > self.max_x or self.min_y > self.max_y:
            raise ValueError(
                "bbox minima must not exceed maxima: "
                f"{self.min_x},{self.min_y},{self.max_x},{self.max_y}"
            )

    @classmethod
    def from_value(cls, value: object) -> "BBox":
        if isinstance(value, BBox):
            return value
        if isinstance(value, dict):
            try:
                return cls(
                    int(value["min_x"]),
                    int(value["min_y"]),
                    int(value["max_x"]),
                    int(value["max_y"]),
                )
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError(f"invalid bbox mapping: {value!r}") from exc
        if isinstance(value, (list, tuple)) and len(value) == 4:
            return cls(*(int(part) for part in value))
        raise ValueError(f"invalid bbox value: {value!r}")

    def as_list(self) -> list[int]:
        return [self.min_x, self.min_y, self.max_x, self.max_y]

    def contains(self, cell: Cell) -> bool:
        x, y = cell
        return self.min_x <= x <= self.max_x and self.min_y <= y <= self.max_y

    def intersects(self, other: "BBox") -> bool:
        return not (
            self.max_x < other.min_x
            or other.max_x < self.min_x
            or self.max_y < other.min_y
            or other.max_y < self.min_y
        )

    def intersection(self, other: "BBox") -> "BBox | None":
        if not self.intersects(other):
            return None
        return BBox(
            max(self.min_x, other.min_x),
            max(self.min_y, other.min_y),
            min(self.max_x, other.max_x),
            min(self.max_y, other.max_y),
        )

    def cells(self) -> Iterator[Cell]:
        for y in range(self.min_y, self.max_y + 1):
            for x in range(self.min_x, self.max_x + 1):
                yield (x, y)


def clip_bbox_to_size(bbox: BBox, width: int, height: int) -> BBox | None:
    clipped = BBox(0, 0, width - 1, height - 1).intersection(bbox)
    return clipped


def bbox_from_cells(cells: Iterable[Cell]) -> BBox:
    cell_list = list(cells)
    if not cell_list:
        raise ValueError("cannot create a bbox from an empty cell collection")
    xs = [cell[0] for cell in cell_list]
    ys = [cell[1] for cell in cell_list]
    return BBox(min(xs), min(ys), max(xs), max(ys))


def raster_line_cells(start: Cell, end: Cell, *, protect_corners: bool = True) -> list[Cell]:
    """Return every grid cell touched while moving between two cell centres.

    The traversal is deterministic.  When a diagonal line passes exactly through
    a corner of four cells, the two side cells are included as well.  This is a
    conservative visibility test: a puppet may not squeeze through a diagonal
    gap whose two orthogonal neighbours are walls.
    """

    x0, y0 = start
    x1, y1 = end
    if (x0, y0) == (x1, y1):
        return [(x0, y0)]

    dx = x1 - x0
    dy = y1 - y0
    sx = _sign(dx)
    sy = _sign(dy)
    nx = abs(dx)
    ny = abs(dy)

    if nx == 0:
        step = sy
        return [(x0, y0 + step * index) for index in range(ny + 1)]
    if ny == 0:
        step = sx
        return [(x0 + step * index, y0) for index in range(nx + 1)]

    delta_x = 1.0 / nx
    delta_y = 1.0 / ny
    max_x = 0.5 * delta_x
    max_y = 0.5 * delta_y
    x, y = x0, y0
    cells: list[Cell] = [(x, y)]

    while x != x1 or y != y1:
        if max_x < max_y:
            x += sx
            max_x += delta_x
        elif max_y < max_x:
            y += sy
            max_y += delta_y
        else:
            if protect_corners:
                cells.append((x + sx, y))
                cells.append((x, y + sy))
            x += sx
            y += sy
            max_x += delta_x
            max_y += delta_y
        cells.append((x, y))

    result: list[Cell] = []
    for cell in cells:
        if not result or cell != result[-1]:
            result.append(cell)
    return result


def manhattan(a: Cell, b: Cell) -> int:
    return abs(a[0] - b[0]) + abs(a[1] - b[1])


def neighbor_cells(cell: Cell) -> tuple[Cell, ...]:
    """Four-neighbour order chosen for stable path tie-breaking."""

    x, y = cell
    return ((x, y - 1), (x + 1, y), (x, y + 1), (x - 1, y))

