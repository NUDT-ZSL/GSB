"""Core data model: grid, workstations, workers, visitor, threats."""

from dataclasses import dataclass, field

STAND_HEIGHT = 1.6
CROUCH_HEIGHT = 0.7

TIER_FULL = "FULL"
TIER_PARTIAL = "PARTIAL"
TIER_EXPOSED = "EXPOSED"
TIER_SCORE = {TIER_FULL: 1.0, TIER_PARTIAL: 0.5, TIER_EXPOSED: 0.0}

R_MOVE = "MOVE_BUDGET"
R_VOLUME = "BLOCKED_VOLUME"
R_DISCONNECTED = "DISCONNECTED"


@dataclass(frozen=True)
class Workstation:
    wid: str
    origin: tuple
    size: tuple
    occlusion_height: float

    @property
    def cells(self):
        ox, oy = self.origin
        w, h = self.size
        return [(ox + dx, oy + dy) for dx in range(w) for dy in range(h)]

    @property
    def box(self):
        ox, oy = self.origin
        w, h = self.size
        return (float(ox), float(oy), float(ox + w), float(oy + h))


@dataclass(frozen=True)
class Worker:
    wid: str
    pos: tuple
    move: int
    priority: int


@dataclass(frozen=True)
class Threat:
    tid: str
    pos: tuple
    eye_height: float
    rng: float
    sector_deg: float
    facing_deg: float


@dataclass
class Scenario:
    seed: int
    width: int
    height: int
    workstations: list
    walls: frozenset
    workers: list
    visitor_pos: tuple
    visitor_goal: tuple
    visitor_move: int
    threats: list
    _volume_cells: frozenset = field(init=False, repr=False)

    def __post_init__(self):
        cells = set()
        for ws in self.workstations:
            cells.update(ws.cells)
        self._volume_cells = frozenset(cells)

    @property
    def volume_cells(self):
        return self._volume_cells

    def in_grid(self, cell):
        x, y = cell
        return 0 <= x < self.width and 0 <= y < self.height

    def walkable(self, cell):
        return (
            self.in_grid(cell)
            and cell not in self._volume_cells
            and cell not in self.walls
        )

    def all_cells(self):
        return [(x, y) for y in range(self.height) for x in range(self.width)]
