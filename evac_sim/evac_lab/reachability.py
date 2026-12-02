"""Move-budget reachability over walkable cells with per-cell reason codes."""

from collections import deque

from .model import R_DISCONNECTED, R_MOVE, R_VOLUME


def neighbors4(cell):
    x, y = cell
    return ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1))


def bfs(scenario, start):
    start = tuple(start)
    dist = {start: 0}
    parent = {start: None}
    dq = deque([start])
    while dq:
        c = dq.popleft()
        for n in neighbors4(c):
            if n not in dist and scenario.walkable(n):
                dist[n] = dist[c] + 1
                parent[n] = c
                dq.append(n)
    return dist, parent


def path_to(parent, goal):
    goal = tuple(goal)
    if goal not in parent:
        return None
    path = []
    c = goal
    while c is not None:
        path.append(c)
        c = parent[c]
    path.reverse()
    return path


def next_step_cell(scenario, start, goal):
    """First cell after ``start`` on the shortest path to ``goal``.

    Returns ``start`` itself when already at the goal or no path exists.
    """
    _, parent = bfs(scenario, start)
    path = path_to(parent, goal)
    if not path or len(path) < 2:
        return tuple(start)
    return path[1]


def candidate_report(scenario, worker):
    """Classify every grid cell for one worker.

    Reachable cells carry their BFS distance; unreachable cells carry a
    traceable reason code: BLOCKED_VOLUME / DISCONNECTED / MOVE_BUDGET.
    """
    dist, _ = bfs(scenario, worker.pos)
    vol = scenario.volume_cells
    reachable = []
    unreachable = []
    for cell in scenario.all_cells():
        if cell in vol:
            unreachable.append({"cell": cell, "reason": R_VOLUME,
                                "detail": "inside workstation bounding volume"})
        elif cell in scenario.walls:
            unreachable.append({"cell": cell, "reason": R_DISCONNECTED,
                                "detail": "partition wall cell"})
        elif cell not in dist:
            unreachable.append({"cell": cell, "reason": R_DISCONNECTED,
                                "detail": "no connected path"})
        elif dist[cell] > worker.move:
            unreachable.append({"cell": cell, "reason": R_MOVE,
                                "dist": dist[cell], "move": worker.move})
        else:
            reachable.append({"cell": cell, "dist": dist[cell]})
    return {"worker": worker.wid, "reachable": reachable, "unreachable": unreachable}
