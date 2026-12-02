"""Unique squad stance assignment under escort / no-overlap / goal constraints.

Objective (lexicographic):
  1. visitor safety first - maximise the escort ring's best cover score
  2. worker cover scores in priority order
  3. deterministic tie-break by priority-ordered cell coordinates

Adjacency between visitor and workers uses the 8-neighbourhood (Chebyshev).
The escort constraint covers both the visitor's current cell and the next
path cell towards the goal, so the visitor can always advance escorted.
"""

from .errors import ConflictError
from .model import TIER_EXPOSED

POOL_K = 16


def _adj(a, b):
    return max(abs(a[0] - b[0]), abs(a[1] - b[1])) == 1


def solve_assignment(scenario, workers, occ, reach, visitor_pos,
                     next_cell=None):
    order = sorted(workers, key=lambda w: w.priority)
    visitor_pos = tuple(visitor_pos)
    watch = [visitor_pos]
    if next_cell is not None and tuple(next_cell) != visitor_pos:
        watch.append(tuple(next_cell))
    reach_cells = {}
    for w in order:
        reach_cells[w.wid] = [tuple(e["cell"]) for e in reach[w.wid]["reachable"]]

    best_cell = {}
    for w in order:
        cells = reach_cells[w.wid]
        if not cells:
            raise ConflictError(
                field=w.wid, detail="worker has no reachable candidate cell",
                contesting=[{"worker": w.wid}])
        best_cell[w.wid] = max(cells, key=lambda c: (occ.score(c), -c[0], -c[1]))

    conflicts = []
    groups = {}
    for w in order:
        groups.setdefault(best_cell[w.wid], []).append(w.wid)
    for cell, wids in sorted(groups.items()):
        if len(wids) >= 2:
            conflicts.append({"type": "CONTENTION", "cell": list(cell),
                              "workers": sorted(wids)})
    vis_tiers = occ.tiers(visitor_pos)
    exposed_to = sorted(tid for tid, t in vis_tiers.items() if t == TIER_EXPOSED)
    if exposed_to:
        conflicts.append({"type": "VISITOR_EXPOSURE", "cell": list(visitor_pos),
                          "threats": exposed_to})

    pools = {}
    reserved = set(watch)
    for w in order:
        cells = reach_cells[w.wid]
        ranked = sorted(cells, key=lambda c: (-occ.score(c), c[0], c[1]))
        pool = list(ranked[:POOL_K])
        for c in cells:
            if any(_adj(c, p) for p in watch) and c not in pool:
                pool.append(c)
        free_pool = [c for c in pool if c not in reserved]
        pool = free_pool or pool
        pools[w.wid] = pool

    best = None
    ties = 0
    assign = {}
    used = set()

    def dfs(i):
        nonlocal best, ties
        if i == len(order):
            if any(not any(_adj(assign[w.wid], p) for w in order)
                   for p in watch):
                return
            escorts = sorted(w.wid for w in order
                             if any(_adj(assign[w.wid], p) for p in watch))
            esc_cover = max(occ.score(assign[w.wid]) for w in order
                            if w.wid in escorts)
            key = (round(esc_cover, 6),
                   tuple(round(occ.score(assign[w.wid]), 6) for w in order))
            cells_t = tuple(assign[w.wid] for w in order)
            if best is None or key > best[0]:
                best = (key, cells_t, dict(assign), escorts)
                ties = 1
            elif key == best[0]:
                ties += 1
                if cells_t < best[1]:
                    best = (key, cells_t, dict(assign), escorts)
            return
        w = order[i]
        for c in pools[w.wid]:
            if c in used:
                continue
            used.add(c)
            assign[w.wid] = c
            dfs(i + 1)
            used.discard(c)
            del assign[w.wid]

    dfs(0)
    if best is None:
        raise ConflictError(
            detail="no feasible assignment: escort constraint unsatisfiable",
            contesting=[{"cell": list(visitor_pos), "watch": [list(p) for p in watch],
                         "workers": [w.wid for w in order],
                         "reason": "no reachable escort formation"}])
    _, _, final, escorts = best

    arbitration = []
    for c in conflicts:
        if c["type"] == "CONTENTION":
            cell = tuple(c["cell"])
            holder = next((w.wid for w in order if final[w.wid] == cell), None)
            arbitration.append({"rule": "worker_priority", "conflict": "CONTENTION",
                                "cell": c["cell"], "winner": holder,
                                "losers": [w for w in c["workers"] if w != holder]})
    if exposed_to:
        arbitration.append({"rule": "visitor_safety_first",
                            "conflict": "VISITOR_EXPOSURE",
                            "cell": list(visitor_pos), "threats": exposed_to,
                            "detail": "escort cover maximised ahead of worker scores",
                            "escorts": escorts})
    if ties > 1:
        arbitration.append({"rule": "priority_then_cell_index", "tied_plans": ties,
                            "detail": "tie-break by priority-ordered cell coordinates"})

    rejected = []
    for w in order:
        bc = best_cell[w.wid]
        if final[w.wid] != bc:
            holder = next((u for u in order
                           if u.wid != w.wid and final[u.wid] == bc), None)
            reason = (f"contention_lost_to:{holder.wid}"
                      if holder and holder.priority < w.priority
                      else "formation_constraint")
            rejected.append({"worker": w.wid, "cell": list(bc),
                             "score": round(occ.score(bc), 4), "reason": reason})

    evidence = {
        "scores": {w.wid: round(occ.score(final[w.wid]), 4) for w in order},
        "tiers": {w.wid: occ.tiers(final[w.wid]) for w in order},
        "adjacency": {w.wid: sorted(u.wid for u in order
                                    if u.wid != w.wid
                                    and _adj(final[w.wid], final[u.wid]))
                      for w in order},
        "visitor_escorts": escorts,
        "constraints": {
            "escort": bool(escorts),
            "no_overlap": len(set(final.values())) == len(order),
            "visitor_at_goal": tuple(visitor_pos) == tuple(scenario.visitor_goal),
        },
        "unique": True,
        "optimal_ties": ties,
    }
    return {"assignments": final, "conflicts": conflicts,
            "arbitration": arbitration, "rejected": rejected,
            "evidence": evidence}
