"""独立参考选举状态机（要求 8）。

这是与 engine.py 完全分离的第二套实现：自行加载输入、自行构建 DAG、
自行推进逻辑时钟并独立计算选举 / 迁移 / 连续性结论。它与待测实现
共享的只是“业务规则语义”，不导入 engine / continuity / validate，
以便逐事件交叉核对时具有独立复核价值。

对外入口：run_reference(input_dir) -> dict，其中 canonical 为可直接
与待测实现规范化结果逐字段比对的视图。
"""
from __future__ import annotations

import json
import os
from bisect import bisect_right
from typing import Any, Dict, List, Optional, Tuple


def _read_json(path: str) -> Any:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def _kahn_order(shards: List[Dict[str, Any]]) -> List[str]:
    ids = [s["id"] for s in shards]
    indeg = {sid: 0 for sid in ids}
    children = {sid: [] for sid in ids}
    for shard in shards:
        sid = shard["id"]
        for dep in shard.get("dependencies", []) or []:
            indeg[sid] += 1
            children[dep].append(sid)
    ready = sorted(sid for sid in ids if indeg[sid] == 0)
    order: List[str] = []
    while ready:
        cur = ready.pop(0)
        order.append(cur)
        for nxt in sorted(children[cur]):
            indeg[nxt] -= 1
            if indeg[nxt] == 0:
                ready.append(nxt)
        ready.sort()
    return order


class ReferenceMachine:
    """独立参考状态机：以显式状态字典 + 顺序扫描实现。"""

    def __init__(self, nodes_doc: Dict[str, Any], config: Dict[str, Any],
                 events: List[Dict[str, Any]]):
        self.cfg = config
        self.nodes = nodes_doc["nodes"]
        self.node_ids = [n["id"] for n in self.nodes]
        self.node = {n["id"]: n for n in self.nodes}
        self.links = nodes_doc.get("links", [])
        self.link = {l["id"]: l for l in self.links}
        self.shards = nodes_doc["shards"]
        self.shard = {s["id"]: s for s in self.shards}
        self.order = _kahn_order(self.shards)
        self.initial = nodes_doc.get("initial_coordinator", self.node_ids[0])

        self.D = int(config["lease_duration"])
        self.grace = int(config["grace_period"])
        self.threshold = int(config["heartbeat_loss_threshold"])
        self.sync_every = int(config["sync_interval"])
        self.max_age = int(config.get("confirmation_max_age", 10))
        self.min_health = int(config.get("min_health", 0))
        self.horizon = int(config.get("horizon", max((e["time"] for e in events), default=0)))

        self.events = sorted(events, key=lambda e: (e["time"], e["seq"]))
        self.by_time: Dict[int, List[Dict[str, Any]]] = {}
        for ev in self.events:
            self.by_time.setdefault(ev["time"], []).append(ev)
        for when in self.by_time:
            self.by_time[when].sort(key=lambda e: e["seq"])

        self.ticks = set(range(self.sync_every, self.horizon + 1, self.sync_every))

        # 状态
        self.registered = {self.initial}
        self.health_state = {nid: "healthy" for nid in self.node_ids}
        self.role = {nid: "unregistered" for nid in self.node_ids}
        self.role[self.initial] = "coordinator"
        self.expiry = {self.initial: self.D}
        self.phase = {self.initial: "valid"}
        self.streak = {nid: 0 for nid in self.node_ids}
        self.streak_start: Dict[str, Optional[int]] = {nid: None for nid in self.node_ids}
        self.hb_log: Dict[str, List[Tuple[int, int, str]]] = {nid: [] for nid in self.node_ids}
        self.fault_since: Dict[str, Optional[int]] = {nid: None for nid in self.node_ids}
        self.link_up = {lid: (l.get("status", "up") == "up") for lid, l in self.link.items()}
        self.link_down_since: Dict[str, Optional[int]] = {
            lid: (0 if not self.link_up[lid] else None) for lid in self.link}

        self.assignment = {sid: self.initial for sid in self.shard}
        self.cursor = {nid: {sid: 0 for sid in self.shard} for nid in self.node_ids}
        self.segments: List[Dict[str, Any]] = []
        self._seg_no = 0

        self.coordinator: Optional[str] = self.initial
        self.elections: List[Dict[str, Any]] = []
        self.migrations: List[Dict[str, Any]] = []

        self.arr_pairs: Dict[str, List[Tuple[int, int]]] = {sid: [] for sid in self.shard}
        self.arr_events: Dict[str, List[Dict[str, Any]]] = {sid: [] for sid in self.shard}
        for ev in self.events:
            if ev["type"] == "data_arrival":
                sid = ev["shard"]
                self.arr_pairs[sid].append((ev["time"], ev["point_index"]))
                self.arr_events[sid].append(ev)
        for sid in self.arr_pairs:
            self.arr_pairs[sid].sort(key=lambda p: (p[0], p[1]))

    # ------------------------------------------------------------- helpers
    def phase_of(self, nid: str, t: int) -> str:
        exp = self.expiry.get(nid)
        if exp is None:
            return "valid"
        remaining = exp - t
        if remaining <= 0:
            return "expired"
        if remaining <= self.grace:
            return "near"
        return "valid"

    def reachable(self, src: str, dst: str) -> bool:
        if src == dst:
            return True
        adj: Dict[str, List[str]] = {nid: [] for nid in self.node_ids}
        for lid, link in self.link.items():
            if not self.link_up.get(lid, True):
                continue
            adj.setdefault(link["a"], []).append(link["b"])
            adj.setdefault(link["b"], []).append(link["a"])
        seen = {src}
        stack = [src]
        while stack:
            cur = stack.pop()
            for nxt in adj.get(cur, []):
                if nxt == dst:
                    return True
                if nxt not in seen:
                    seen.add(nxt)
                    stack.append(nxt)
        return False

    def head_index(self, sid: str, t: int) -> int:
        pairs = self.arr_pairs[sid]
        times = [p[0] for p in pairs]
        pos = bisect_right(times, t) - 1
        return pairs[pos][1] if pos >= 0 else -1

    def hb_reported(self, nid: str, sid: str, hb_time: int) -> int:
        best = -1
        for seg in self.segments:
            if seg["node"] == nid and seg["shard"] == sid and seg["t_sync"] < hb_time:
                best = max(best, seg["end_index"])
        return best

    # ------------------------------------------------------------- main loop
    def run(self) -> Dict[str, Any]:
        instants = sorted(set(self.by_time) | self.ticks)
        for t in instants:
            group = self.by_time.get(t, [])
            seq_hint = group[0]["seq"] if group else None

            for nid in self.node_ids:
                if nid in self.expiry:
                    self.phase[nid] = self.phase_of(nid, t)

            if self.coordinator is not None and self.phase.get(self.coordinator) == "expired":
                self._elect(t, seq_hint, "lease_expiry")

            for ev in group:
                self._handle(ev, t)

            if t in self.ticks:
                self._sync_tick(t)

        continuity = self._continuity()
        return {
            "canonical": {
                "elections": [self._canon_election(e) for e in self.elections],
                "migrations": [self._canon_migration(m) for m in self.migrations],
                "continuity": continuity,
            },
            "elections": self.elections,
            "migrations": self.migrations,
            "segments": self.segments,
        }

    def _handle(self, ev: Dict[str, Any], t: int) -> None:
        kind = ev["type"]
        seq = ev["seq"]
        if kind == "node_register":
            nid = ev["node"]
            first = nid not in self.registered
            self.registered.add(nid)
            self.expiry[nid] = t + self.D
            self.phase[nid] = "valid"
            if first and self.role[nid] == "unregistered":
                self.role[nid] = "standby"
            elif not first and self.role[nid] == "offline":
                self.role[nid] = "standby"
        elif kind == "lease_renew":
            nid = ev["node"]
            if ev["result"] == "ok":
                self.expiry[nid] = t + self.D
            self.phase[nid] = self.phase_of(nid, t)
        elif kind == "heartbeat":
            nid = ev["node"]
            result = ev["result"]
            self.hb_log[nid].append((t, seq, result))
            if result == "ok":
                self.streak[nid] = 0
                self.streak_start[nid] = None
            else:
                if self.streak[nid] == 0:
                    self.streak_start[nid] = t
                self.streak[nid] += 1
            if nid == self.coordinator and self.streak[nid] >= self.threshold:
                self._elect(t, seq, "heartbeat_loss")
        elif kind == "node_fault":
            nid = ev["node"]
            self.health_state[nid] = "faulted"
            self.fault_since[nid] = t
            if self.role[nid] in ("coordinator", "standby", "candidate"):
                self.role[nid] = "offline"
        elif kind == "node_recover":
            nid = ev["node"]
            self.health_state[nid] = "healthy"
            self.fault_since[nid] = None
            if self.role[nid] == "offline":
                self.role[nid] = "standby"
        elif kind == "link_status":
            lid = ev["link"]
            self.link_up[lid] = (ev["status"] == "up")
            self.link_down_since[lid] = None if ev["status"] == "up" else t

    # ------------------------------------------------------------- election
    def _elect(self, t: int, seq: Optional[int], reason: str) -> None:
        eid = "E%d" % (len(self.elections) + 1)
        outgoing = self.coordinator
        rows: List[Dict[str, Any]] = []
        for nid in self.node_ids:
            node = self.node[nid]
            eff_health = node["health_level"] if self.health_state[nid] == "healthy" else 0
            phase = self.phase.get(nid)
            blocked = []
            if nid == outgoing:
                blocked.append("outgoing")
            if nid not in self.registered:
                blocked.append("unregistered")
            if self.health_state[nid] == "faulted":
                blocked.append("faulted")
            if eff_health < self.min_health:
                blocked.append("health")
            if phase == "expired":
                blocked.append("lease_expired")
            rows.append({"node": nid, "priority": node["priority"],
                         "health": eff_health, "cap": node["servable_shards"],
                         "phase": phase, "blocked": blocked})
        eligible = [r for r in rows if not r["blocked"]]
        candidate_set = [r["node"] for r in eligible]

        record: Dict[str, Any] = {
            "election_id": eid, "time": t, "seq": seq, "trigger_kind": reason,
            "outgoing": outgoing, "candidate_set": candidate_set,
            "candidate_rows": rows, "rounds": [], "elected": None,
            "basis": None, "no_coordinator": False,
        }

        if not eligible:
            record["no_coordinator"] = True
            if outgoing is not None and self.role.get(outgoing) == "coordinator":
                self.role[outgoing] = "standby"
            self.coordinator = None
            self.elections.append(record)
            return

        survivors = list(candidate_set)

        def round_record(level: int, criterion: str, values: Dict[str, int], top: int) -> None:
            nonlocal survivors
            after = [n for n in survivors if values[n] == top]
            record["rounds"].append({
                "level": level, "criterion": criterion,
                "survivors_before": list(survivors), "survivors_after": after,
                "max_value": top,
            })
            survivors = after

        prio = {r["node"]: r["priority"] for r in eligible}
        top_p = max(prio[n] for n in survivors)
        round_record(1, "priority", prio, top_p)
        winner = survivors[0] if len(survivors) == 1 else None
        basis = "priority" if winner else None

        if winner is None:
            health = {r["node"]: r["health"] for r in eligible}
            top_h = max(health[n] for n in survivors)
            round_record(2, "effective_health", health, top_h)
            if len(survivors) == 1:
                winner, basis = survivors[0], "health_tiebreak"

        if winner is None:
            cap = {r["node"]: r["cap"] for r in eligible}
            top_c = max(cap[n] for n in survivors)
            round_record(3, "servable_shards", cap, top_c)
            if len(survivors) == 1:
                winner, basis = survivors[0], "servable_shards_tiebreak"

        if winner is None:
            winner = sorted(survivors)[0]
            record["rounds"].append({
                "level": 4, "criterion": "node_id_stable_tiebreak",
                "survivors_before": list(survivors), "survivors_after": [winner],
                "max_value": None})
            basis = "node_id_stable_tiebreak"

        record["elected"] = winner
        record["basis"] = basis

        for nid in candidate_set:
            self.role[nid] = "candidate"
        for nid in candidate_set:
            self.role[nid] = "coordinator" if nid == winner else "standby"
        if outgoing is not None and outgoing != winner and self.role.get(outgoing) == "coordinator":
            self.role[outgoing] = "standby"
        self.coordinator = winner

        self._migrate(eid, t, seq, outgoing, winner, basis)
        self.elections.append(record)

    # ------------------------------------------------------------- migration
    def _migrate(self, eid: str, t: int, seq: Optional[int],
                 old: Optional[str], new: str, basis: Optional[str]) -> None:
        if old is None:
            return
        done: Dict[str, Dict[str, Any]] = {}
        for order, sid in enumerate([s for s in self.order if self.assignment.get(s) == old],
                                     start=1):
            owner = self.shard[sid]["owner_node"]
            before = self.cursor[old][sid] - 1
            reachable = self.reachable(new, owner)
            if reachable:
                method, confirmed, outcome = "live_confirmation_at_owner_site", before, "fresh"
                resume = before + 1
                hb_time = None
            else:
                latest_ok = None
                for entry in reversed(self.hb_log[old]):
                    h_time, _h_seq, result = entry
                    if result == "ok" and h_time <= t:
                        latest_ok = entry
                        break
                if latest_ok is None or (t - latest_ok[0]) > self.max_age:
                    method = "head_resume_unconfirmed"
                    outcome = "skip_head"
                    confirmed = None
                    resume = self.head_index(sid, t) + 1
                    hb_time = None
                else:
                    hb_time, _hb_seq, _ = latest_ok
                    hb_pos = self.hb_reported(old, sid, hb_time)
                    method = "last_heartbeat_checkpoint"
                    confirmed = hb_pos
                    resume = hb_pos + 1
                    outcome = "rollback" if hb_pos < before else "fresh"

            self.cursor[new][sid] = resume
            row = {
                "election_id": eid, "time": t, "seq": seq, "order": order,
                "shard": sid, "old_node": old, "new_node": new,
                "position_before": before, "position_after": resume - 1,
                "resume_next_index": resume, "confirm_method": method,
                "confirmed_position": confirmed, "outcome": outcome,
                "hb_time": hb_time,
                "basis": basis,
            }
            self.migrations.append(row)
            done[sid] = row
            self.assignment[sid] = new

    # ------------------------------------------------------------- sync tick
    def _sync_tick(self, t: int) -> None:
        for sid in self.order:
            node = self.assignment.get(sid)
            if node is None:
                continue
            if self.health_state[node] != "healthy":
                continue
            if self.role.get(node) != "coordinator":
                continue
            if self.phase.get(node) == "expired":
                continue
            head = self.head_index(sid, t)
            cur = self.cursor[node][sid]
            if cur > head:
                continue
            self._seg_no += 1
            self.segments.append({
                "seg_id": "R%04d" % self._seg_no, "shard": sid, "node": node,
                "start_index": cur, "end_index": head, "t_sync": t})
            self.cursor[node][sid] = head + 1

    # ------------------------------------------------------------- continuity
    def _continuity(self) -> Dict[str, Any]:
        loss: List[Dict[str, Any]] = []
        dups: List[Dict[str, Any]] = []
        migrations_by_shard: Dict[str, List[Dict[str, Any]]] = {}
        for m in self.migrations:
            migrations_by_shard.setdefault(m["shard"], []).append(m)

        for sid in sorted(self.shard):
            arrivals = sorted(self.arr_events[sid], key=lambda e: e["point_index"])
            idx_time = {e["point_index"]: e["time"] for e in arrivals}
            max_arr = max(idx_time, default=-1)
            segs = sorted([s for s in self.segments if s["shard"] == sid],
                          key=lambda s: (s["t_sync"], s["seg_id"]))
            max_idx = max([max_arr] + [s["end_index"] for s in segs] + [-1])
            diff = [0] * (max_idx + 2)
            for s in segs:
                diff[s["start_index"]] += 1
                diff[s["end_index"] + 1] -= 1
            count: Dict[int, int] = {}
            running = 0
            for i in range(max_idx + 1):
                running += diff[i]
                count[i] = running

            run: List[int] = []

            def flush(run_indices: List[int]) -> None:
                if not run_indices:
                    return
                lo, hi = run_indices[0], run_indices[-1]
                related = None
                for m in migrations_by_shard.get(sid, []):
                    if m["outcome"] == "skip_head" and \
                            lo >= m["position_before"] + 1 and hi <= m["position_after"]:
                        related = m["election_id"]
                        break
                loss.append({
                    "shard": sid, "index_start": lo, "index_end": hi,
                    "start_time": idx_time.get(lo), "end_time": idx_time.get(hi),
                    "related_election_id": related})

            for i in range(max_arr + 1):
                if count.get(i, 0) == 0:
                    run.append(i)
                else:
                    flush(run)
                    run = []
            flush(run)

            prior: List[List[int]] = []
            for seg in segs:
                pieces: List[Tuple[int, int]] = []
                for lo_p, hi_p in prior:
                    a = max(seg["start_index"], lo_p)
                    b = min(seg["end_index"], hi_p)
                    if a <= b:
                        pieces.append((a, b))
                merged: List[List[int]] = []
                for a, b in sorted(pieces):
                    if not merged or a > merged[-1][1] + 1:
                        merged.append([a, b])
                    else:
                        merged[-1][1] = max(merged[-1][1], b)
                for lo, hi in merged:
                    original = None
                    for cand in segs:
                        if cand["t_sync"] < seg["t_sync"] and \
                                cand["start_index"] <= lo <= cand["end_index"]:
                            original = cand
                            break
                    rollback = next((m for m in migrations_by_shard.get(sid, [])
                                     if m["new_node"] == seg["node"]
                                     and m["outcome"] == "rollback"), None)
                    dups.append({
                        "shard": sid, "index_start": lo, "index_end": hi,
                        "data_start_time": idx_time.get(lo),
                        "data_end_time": idx_time.get(hi),
                        "original_node": original["node"] if original else None,
                        "replay_node": seg["node"],
                        "related_election_id": rollback["election_id"] if rollback else None})
                prior = self._union(prior, [[seg["start_index"], seg["end_index"]]])

        loss.sort(key=lambda w: (w["shard"], w["index_start"]))
        dups.sort(key=lambda d: (d["shard"], d["index_start"]))
        return {"loss_windows": loss, "duplicate_segments": dups}

    @staticmethod
    def _union(prior: List[List[int]], new_intervals: List[List[int]]) -> List[List[int]]:
        intervals = sorted([tuple(x) for x in prior] + [tuple(x) for x in new_intervals])
        merged: List[List[int]] = []
        for lo, hi in intervals:
            if not merged or lo > merged[-1][1] + 1:
                merged.append([lo, hi])
            else:
                merged[-1][1] = max(merged[-1][1], hi)
        return merged

    # ------------------------------------------------------------- canonical
    @staticmethod
    def _canon_election(e: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "election_id": e["election_id"], "time": e["time"], "seq": e["seq"],
            "trigger_kind": e["trigger_kind"], "elected": e["elected"],
            "no_coordinator": e["no_coordinator"], "decision_basis": e["basis"],
            "candidate_set": e["candidate_set"],
            "rounds": [{"level": r["level"], "criterion": r["criterion"],
                        "survivors_after": r["survivors_after"]} for r in e["rounds"]],
        }

    @staticmethod
    def _canon_migration(m: Dict[str, Any]) -> Dict[str, Any]:
        return {key: m[key] for key in (
            "election_id", "time", "seq", "order", "shard", "old_node", "new_node",
            "position_before", "position_after", "resume_next_index",
            "confirm_method", "outcome")}


def run_reference(input_dir: str) -> Dict[str, Any]:
    nodes_doc = _read_json(os.path.join(input_dir, "nodes.json"))
    config = _read_json(os.path.join(input_dir, "lease_config.json"))
    events_doc = _read_json(os.path.join(input_dir, "events.json"))
    events = events_doc.get("events", []) if isinstance(events_doc, dict) else events_doc
    machine = ReferenceMachine(nodes_doc, config, events)
    return machine.run()
