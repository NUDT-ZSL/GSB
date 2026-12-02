"""Round engine: assignment, movement, crouch orders, persistence, revision.

Each round record is written to ``<store>/round_NNN.json`` and the next round
is based on the stored state.  ``consistency_check`` applies a revision
(single worker move points or single threat position), recomputes only the
affected workers' cover/reachability data, re-solves the squad assignment,
and diffs the result against a from-scratch full recompute worker by worker,
round by round.
"""

import copy
import json
import os
from dataclasses import replace

from .assign import _adj, solve_assignment
from .errors import SchemaError
from .loader import load_scenario
from .model import TIER_PARTIAL
from .occlusion import OcclusionIndex
from .reachability import bfs, candidate_report, next_step_cell, path_to


def _cell_key(cell):
    return f"{cell[0]},{cell[1]}"


def _norm_report(rep):
    out = {"worker": rep["worker"], "reachable": [], "unreachable": []}
    for e in rep["reachable"]:
        out["reachable"].append({"cell": tuple(e["cell"]), "dist": e["dist"]})
    for e in rep["unreachable"]:
        d = dict(e)
        d["cell"] = tuple(d["cell"])
        out["unreachable"].append(d)
    return out


class Engine:
    def __init__(self, scenario, store_dir, occ_cache=None, reach_reuse=None,
                 label="run"):
        self.scenario = scenario
        self.store_dir = store_dir
        os.makedirs(store_dir, exist_ok=True)
        self.occ = OcclusionIndex(scenario, cache=occ_cache)
        self.reach_reuse = reach_reuse or {}
        self.label = label

    def run(self, rounds, resume=False):
        state = {"positions": {w.wid: w.pos for w in self.scenario.workers},
                 "visitor": self.scenario.visitor_pos}
        start = 0
        if resume:
            latest = self._latest_record()
            if latest is not None:
                state = latest["result_state"]
                start = latest["round"] + 1
        records = []
        for r in range(start, rounds):
            rec = self._step(r, state)
            self._write(rec)
            records.append(rec)
            state = rec["result_state"]
            if rec["visitor_at_goal"]:
                break
        return {"label": self.label, "rounds": records}

    def _step(self, r, state):
        sc = self.scenario
        positions = {wid: tuple(p) for wid, p in state["positions"].items()}
        visitor = tuple(state["visitor"])
        workers = [replace(w, pos=positions[w.wid]) for w in sc.workers]

        reach = {}
        for w in workers:
            if r == 0 and w.wid in self.reach_reuse:
                reach[w.wid] = _norm_report(self.reach_reuse[w.wid])
            else:
                reach[w.wid] = candidate_report(sc, w)

        next_cell = next_step_cell(sc, visitor, sc.visitor_goal)
        sol = solve_assignment(sc, workers, self.occ, reach, visitor,
                               next_cell=next_cell)

        move_orders = []
        new_positions = {}
        for w in workers:
            target = sol["assignments"][w.wid]
            _, parent = bfs(sc, w.pos)
            path = path_to(parent, target)
            path = path[: w.move + 1]
            new_positions[w.wid] = path[-1]
            move_orders.append({"worker": w.wid, "from": list(w.pos),
                                "to": list(path[-1]),
                                "path": [list(c) for c in path]})

        visitor_order = self._move_visitor(visitor, new_positions)
        visitor_new = tuple(visitor_order["to"])

        assignments = []
        crouch = {}
        for w in workers:
            cell = sol["assignments"][w.wid]
            tiers = self.occ.tiers(cell)
            cq = any(t == TIER_PARTIAL for t in tiers.values())
            crouch[w.wid] = cq
            assignments.append({"worker": w.wid, "cell": list(cell),
                                "score": round(self.occ.score(cell), 4),
                                "tiers": tiers, "crouch": cq})

        return {
            "round": r,
            "label": self.label,
            "assignments": assignments,
            "move_orders": move_orders,
            "visitor_order": visitor_order,
            "crouch_orders": crouch,
            "conflicts": sol["conflicts"],
            "arbitration": sol["arbitration"],
            "rejected": sol["rejected"],
            "constraints": sol["evidence"]["constraints"],
            "evidence": sol["evidence"],
            "occlusion": {_cell_key(c): {th.tid: self.occ.entry(th.tid, c)
                                         for th in sc.threats}
                          for c in sc.all_cells()},
            "scores": {_cell_key(c): round(self.occ.score(c), 4)
                       for c in sc.all_cells()},
            "reachability": {w.wid: reach[w.wid] for w in workers},
            "result_state": {"positions": {k: list(v)
                                           for k, v in new_positions.items()},
                             "visitor": list(visitor_new)},
            "visitor_at_goal": visitor_new == sc.visitor_goal,
        }

    def _move_visitor(self, visitor, worker_positions):
        sc = self.scenario
        _, parent = bfs(sc, visitor)
        path = path_to(parent, sc.visitor_goal) or [visitor]
        occupied = set(worker_positions.values())
        cur = visitor
        walked = []
        for step in path[1: sc.visitor_move + 1]:
            if step in occupied:
                break
            if not any(_adj(step, wp) for wp in worker_positions.values()):
                break
            walked.append(step)
            cur = step
        return {"from": list(visitor), "to": list(cur),
                "path": [list(c) for c in walked],
                "escorted": bool(walked) or cur == visitor}

    def _write(self, rec):
        name = os.path.join(self.store_dir, f"round_{rec['round']:03d}.json")
        with open(name, "w", encoding="utf-8") as fh:
            json.dump(rec, fh, ensure_ascii=False, indent=1)

    def _latest_record(self):
        files = sorted(f for f in os.listdir(self.store_dir)
                       if f.startswith("round_") and f.endswith(".json"))
        if not files:
            return None
        with open(os.path.join(self.store_dir, files[-1]),
                  "r", encoding="utf-8") as fh:
            return json.load(fh)


def apply_revision(data, revision):
    d = copy.deepcopy(data)
    if "worker_move" in revision:
        wid, move = revision["worker_move"]
        for w in d["workers"]:
            if w["id"] == wid:
                w["move"] = move
                break
        else:
            raise SchemaError(field="workers", detail=f"unknown worker {wid}")
    if "threat_pos" in revision:
        tid, pos = revision["threat_pos"]
        for t in d["threats"]:
            if t["id"] == tid:
                t["pos"] = [int(pos[0]), int(pos[1])]
                break
        else:
            raise SchemaError(field="threats", detail=f"unknown threat {tid}")
    return d


def consistency_check(data, revision, rounds, store_root):
    """Incremental recompute vs full recompute after a revision.

    Returns affected worker list, per-worker per-round diffs and the
    consistency conclusion.
    """
    base = load_scenario(data)
    base_eng = Engine(base, os.path.join(store_root, "baseline"), label="baseline")
    base_rep = base_eng.run(rounds)

    revised = load_scenario(apply_revision(data, revision))

    occ_cache = {tid: dict(table)
                 for tid, table in base_eng.occ.cache_view().items()}
    affected = set()
    revised_threats = []
    if "worker_move" in revision:
        affected.add(revision["worker_move"][0])
    if "threat_pos" in revision:
        tid = revision["threat_pos"][0]
        revised_threats.append(tid)
        occ_cache.pop(tid, None)

    if revised_threats:
        new_occ = OcclusionIndex(revised)
        changed = set()
        for cell in base.all_cells():
            for tid in revised_threats:
                if (base_eng.occ.entry(tid, cell)["tier"]
                        != new_occ.entry(tid, cell)["tier"]):
                    changed.add(cell)
                    break
        reach0 = base_rep["rounds"][0]["reachability"]
        for w in base.workers:
            cells = {tuple(e["cell"]) for e in reach0[w.wid]["reachable"]}
            if cells & changed:
                affected.add(w.wid)

    reach0 = base_rep["rounds"][0]["reachability"]
    reach_reuse = {w.wid: reach0[w.wid] for w in base.workers
                   if w.wid not in affected}

    part_eng = Engine(revised, os.path.join(store_root, "partial"),
                      occ_cache=occ_cache, reach_reuse=reach_reuse,
                      label="partial")
    part_rep = part_eng.run(rounds)
    full_eng = Engine(revised, os.path.join(store_root, "full"), label="full")
    full_rep = full_eng.run(rounds)

    diffs = _diff_reports(part_rep, full_rep)
    return {
        "affected_workers": sorted(affected),
        "consistent": not diffs,
        "diffs": diffs,
        "rounds_compared": min(len(part_rep["rounds"]), len(full_rep["rounds"])),
    }


def _diff_reports(a, b):
    diffs = []
    if len(a["rounds"]) != len(b["rounds"]):
        diffs.append({"kind": "round_count", "partial": len(a["rounds"]),
                      "full": len(b["rounds"])})
    for ra, rb in zip(a["rounds"], b["rounds"]):
        r = ra["round"]
        aa = {x["worker"]: x for x in ra["assignments"]}
        ab = {x["worker"]: x for x in rb["assignments"]}
        for wid in aa:
            if wid not in ab:
                diffs.append({"round": r, "worker": wid, "kind": "missing"})
                continue
            if aa[wid]["cell"] != ab[wid]["cell"]:
                diffs.append({"round": r, "worker": wid, "kind": "cell",
                              "partial": aa[wid]["cell"], "full": ab[wid]["cell"]})
            elif aa[wid]["tiers"] != ab[wid]["tiers"]:
                diffs.append({"round": r, "worker": wid, "kind": "tiers",
                              "partial": aa[wid]["tiers"],
                              "full": ab[wid]["tiers"]})
        va = ra["result_state"]["visitor"]
        vb = rb["result_state"]["visitor"]
        if va != vb:
            diffs.append({"round": r, "kind": "visitor",
                          "partial": va, "full": vb})
    return diffs
