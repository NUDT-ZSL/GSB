"""Deterministic scenario generator driven by a fixed seed.

Produces the engineering sample locally (no external data or network):
workstation bounding volumes with occlusion heights, partition walls,
walkable corridor cells, workers with move points and priorities, one
visitor with a goal cell, and threat sources with fire-sector parameters.
"""

import math

import numpy as np

from .assign import solve_assignment
from .errors import SimError
from .loader import load_scenario
from .occlusion import OcclusionIndex
from .reachability import candidate_report, neighbors4, next_step_cell

WIDTH = 12
HEIGHT = 9


def generate_scenario(seed=42):
    rng = np.random.RandomState(seed)
    for _ in range(80):
        data = _attempt(rng, seed)
        if data is not None:
            return data
    raise RuntimeError(f"generator could not build a feasible scenario for seed {seed}")


def _attempt(rng, seed):
    vols = []
    used = set()
    for i in range(5):
        placed = False
        for _ in range(20):
            w = int(rng.randint(1, 4))
            h = int(rng.randint(1, 3))
            ox = int(rng.randint(0, WIDTH - w))
            oy = int(rng.randint(0, HEIGHT - h))
            cells = {(ox + dx, oy + dy) for dx in range(w) for dy in range(h)}
            if cells & used:
                continue
            used |= cells
            vols.append({"id": f"ws{i}", "origin": [ox, oy], "size": [w, h],
                         "occlusion_height": round(float(rng.uniform(0.9, 2.2)), 2)})
            placed = True
            break
        if not placed:
            return None

    walls = set()
    for _ in range(2):
        x = int(rng.randint(0, WIDTH))
        y = int(rng.randint(0, HEIGHT))
        dx, dy = [(1, 0), (0, 1)][int(rng.randint(0, 2))]
        for k in range(int(rng.randint(2, 4))):
            c = (x + dx * k, y + dy * k)
            if 0 <= c[0] < WIDTH and 0 <= c[1] < HEIGHT and c not in used:
                walls.add(c)

    blocked = used | walls
    free = [(x, y) for y in range(HEIGHT) for x in range(WIDTH)
            if (x, y) not in blocked]
    if len(free) < 14:
        return None
    free_set = set(free)

    def connected(points):
        seen = {points[0]}
        queue = [points[0]]
        while queue:
            c = queue.pop()
            for n in neighbors4(c):
                if n in free_set and n not in seen:
                    seen.add(n)
                    queue.append(n)
        return all(p in seen for p in points)

    left = [c for c in free if c[0] < WIDTH // 2]
    right = [c for c in free if c[0] >= WIDTH // 2]
    if len(left) < 6 or len(right) < 2:
        return None
    rng.shuffle(left)
    rng.shuffle(right)
    worker_cells = left[:4]
    visitor = left[4]
    goal = right[0]
    goal_adj = [n for n in neighbors4(goal) if n in free_set]
    if len(goal_adj) < 2:
        return None
    if not connected(worker_cells + [visitor, goal]):
        return None

    border = [c for c in free
              if c[0] in (0, WIDTH - 1) or c[1] in (0, HEIGHT - 1)]
    border = [c for c in border if c not in worker_cells
              and c != visitor and c != goal]
    if len(border) < 3:
        return None
    rng.shuffle(border)
    threat_cells = border[:3]

    threats = []
    for i, c in enumerate(threat_cells):
        sector = 360.0 if i < 2 else 120.0
        facing = 0.0
        if sector < 360.0:
            facing = round(math.degrees(math.atan2(HEIGHT / 2 - c[1],
                                                   WIDTH / 2 - c[0])), 1)
        threats.append({"id": f"t{i}", "pos": list(c),
                        "eye_height": round(float(rng.uniform(2.0, 3.0)), 2),
                        "range": round(float(rng.uniform(8.0, 14.0)), 1),
                        "sector_deg": sector, "facing_deg": facing})

    data = {
        "seed": int(seed),
        "grid": {"width": WIDTH, "height": HEIGHT},
        "workstations": vols,
        "walls": sorted([list(c) for c in walls]),
        "workers": [{"id": f"w{i}", "pos": list(c),
                     "move": int(rng.randint(6, 9)), "priority": i}
                    for i, c in enumerate(worker_cells)],
        "visitor": {"pos": list(visitor), "goal": list(goal), "move": 3},
        "threats": threats,
    }
    return data if _feasible(data) else None


def _feasible(data):
    try:
        sc = load_scenario(data)
        occ = OcclusionIndex(sc)
        reach = {w.wid: candidate_report(sc, w) for w in sc.workers}
        c1 = next_step_cell(sc, sc.visitor_pos, sc.visitor_goal)
        solve_assignment(sc, sc.workers, occ, reach, sc.visitor_pos,
                         next_cell=c1)
        return True
    except SimError:
        return False
