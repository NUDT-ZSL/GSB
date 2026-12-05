"""待测推演实现：按逻辑时钟单调推进的事件驱动状态机。

处理协议（独立参考实现 reference.py 按同一语义另写一份）：
  * 逻辑时刻集合 = 外部事件时刻 ∪ 同步节拍时刻；同一时刻事件按 seq 稳定排序；
  * 每个时刻先刷新全部节点租约相位（有效 valid / 临期 near / 过期 expired），
    若当前协调者租约过期则在该时刻触发选举（trigger_seq 取该时刻最小 seq）；
  * 随后按 seq 处理事件；协调者心跳连续丢失达到阈值时在该心跳事件上触发选举；
  * 时刻内事件处理完后，若该时刻是同步节拍，则当前协调者按游标推进同步段；
  * 选举按 priority → effective_health → servable_shards → node_id 确定性决胜；
  * 迁移按分片 DAG 拓扑序执行，逐分片做“原位点确认”并设置新协调者游标。

本模块全程只使用输入中的逻辑时刻，不调用任何系统时钟。
"""
from __future__ import annotations

from bisect import bisect_right
from typing import Any, Dict, List, Optional, Tuple

from .continuity import analyze_continuity


PHASE_VALID = "valid"
PHASE_NEAR = "near"
PHASE_EXPIRED = "expired"

ROLE_UNREGISTERED = "unregistered"
ROLE_STANDBY = "standby"
ROLE_CANDIDATE = "candidate"
ROLE_COORDINATOR = "coordinator"
ROLE_OFFLINE = "offline"

NODE_HEALTHY = "healthy"
NODE_FAULTED = "faulted"


class SimulationEngine:
    def __init__(self, model: Dict[str, Any], config: Dict[str, Any],
                 events: List[Dict[str, Any]], scenario: str = "scenario"):
        self.model = model
        self.cfg = config
        self.scenario = scenario
        self.events = sorted(events, key=lambda e: (e["time"], e["seq"]))

        self.D = int(config["lease_duration"])
        self.grace = int(config["grace_period"])
        self.hb_threshold = int(config["heartbeat_loss_threshold"])
        self.sync_interval = int(config["sync_interval"])
        self.max_confirm_age = int(config.get("confirmation_max_age", 10))
        self.min_health = int(config.get("min_health", 0))
        self.horizon = int(config.get("horizon",
                                      max((e["time"] for e in self.events), default=0)))

        self.node_by_id = model["node_by_id"]
        self.shard_by_id = model["shard_by_id"]
        self.topo_order = list(model["topo_order"])
        self.initial_coordinator = model["initial_coordinator"]

        # ---- 运行态 ----
        self.clock = 0
        self.registered: set = set()
        self.node_state: Dict[str, str] = {nid: NODE_HEALTHY for nid in self.node_by_id}
        self.role: Dict[str, str] = {nid: ROLE_UNREGISTERED for nid in self.node_by_id}
        self.lease_expiry: Dict[str, int] = {}
        self.lease_phase: Dict[str, str] = {}
        self.hb_streak: Dict[str, int] = {nid: 0 for nid in self.node_by_id}
        self.streak_start: Dict[str, Optional[int]] = {nid: None for nid in self.node_by_id}
        self.hb_log: Dict[str, List[Tuple[int, int, str]]] = {
            nid: [] for nid in self.node_by_id}
        self.fault_since: Dict[str, Optional[int]] = {nid: None for nid in self.node_by_id}
        self.link_status: Dict[str, str] = {
            link["id"]: link.get("status", "up") for link in model["links"]}
        self.link_down_since: Dict[str, Optional[int]] = {
            link["id"]: (0 if link.get("status", "up") == "down" else None)
            for link in model["links"]}

        self.assignment: Dict[str, str] = {sid: self.initial_coordinator
                                          for sid in self.shard_by_id}
        # cursor[node][shard] = 下一个待同步的 point_index
        self.cursor: Dict[str, Dict[str, int]] = {
            nid: {sid: 0 for sid in self.shard_by_id} for nid in self.node_by_id}
        self.last_seg_end: Dict[Tuple[str, str], Tuple[int, int]] = {}
        self.segments: List[Dict[str, Any]] = []
        self._seg_counter = 0

        self.elections: List[Dict[str, Any]] = []
        self.migrations: List[Dict[str, Any]] = []
        self.lease_trajectory: List[Dict[str, Any]] = []
        self.role_trajectory: List[Dict[str, Any]] = []
        self.link_trajectory: List[Dict[str, Any]] = []
        self.failover_windows: List[Dict[str, Any]] = []

        self.coordinator: Optional[str] = self.initial_coordinator
        self._election_counter = 0

        # 到达流索引：shard -> [(time, point_index)] 按时间排序
        self.arrival_pairs: Dict[str, List[Tuple[int, int]]] = {}
        self.arrival_events_by_shard: Dict[str, List[Dict[str, Any]]] = {
            sid: [] for sid in self.shard_by_id}
        for event in self.events:
            if event["type"] == "data_arrival":
                sid = event["shard"]
                self.arrival_pairs.setdefault(sid, []).append(
                    (event["time"], event["point_index"]))
                self.arrival_events_by_shard[sid].append(event)
        for sid, pairs in self.arrival_pairs.items():
            pairs.sort(key=lambda pair: (pair[0], pair[1]))

        self.events_by_time: Dict[int, List[Dict[str, Any]]] = {}
        for event in self.events:
            self.events_by_time.setdefault(event["time"], []).append(event)
        for when in self.events_by_time:
            self.events_by_time[when].sort(key=lambda e: e["seq"])

        self.tick_times = set(range(self.sync_interval, self.horizon + 1, self.sync_interval))

    # ------------------------------------------------------------------ run
    def run(self) -> Dict[str, Any]:
        self._bootstrap_initial_coordinator()
        instants = sorted(set(self.events_by_time.keys()) | self.tick_times)
        for when in instants:
            self.clock = when
            group = self.events_by_time.get(when, [])
            seq_hint = group[0]["seq"] if group else None

            # 1) 逻辑时钟推进：刷新租约相位并检测协调者租约过期。
            self._refresh_phases(when, seq_hint, "logical_clock")
            coord = self.coordinator
            if coord is not None and self.lease_phase.get(coord) == PHASE_EXPIRED:
                expiry = self.lease_expiry.get(coord)
                self._run_election(
                    when, seq_hint, "lease_expiry",
                    {"lease_expires_at": expiry,
                     "grace_period": self.grace,
                     "detail": "协调者 %s 租约在逻辑时刻 %d 到期（expires_at=%s）"
                               % (coord, when, expiry)})

            # 2) 同一时刻事件按 seq 稳定顺序处理。
            for event in group:
                self._apply_event(event)

            # 3) 同步节拍（时刻末）。
            if when in self.tick_times:
                self._run_sync_tick(when, seq_hint)

        continuity = analyze_continuity(
            self.arrival_events_by_shard, self.segments,
            self.elections, self.migrations, self.failover_windows, self.cfg)

        return {
            "scenario": self.scenario,
            "seed": self.cfg.get("seed"),
            "config": self.cfg,
            "model_summary": {
                "station": self.model.get("station"),
                "nodes": [{"id": n["id"], "name": n["name"], "site": n.get("site"),
                           "priority": n["priority"], "health_level": n["health_level"],
                           "servable_shards": n["servable_shards"]}
                          for n in self.model["nodes"]],
                "links": self.model["links"],
                "shards": self.model["shards"],
                "topo_order": self.topo_order,
                "initial_coordinator": self.initial_coordinator,
            },
            "lease_trajectory": self.lease_trajectory,
            "role_trajectory": self.role_trajectory,
            "link_trajectory": self.link_trajectory,
            "elections": self.elections,
            "migrations": self.migrations,
            "sync_segments": self.segments,
            "continuity": continuity,
            "final_state": {
                "coordinator": self.coordinator,
                "roles": dict(self.role),
                "node_states": dict(self.node_state),
                "lease_phases": dict(self.lease_phase),
                "assignments": dict(self.assignment),
            },
            "run_meta": {
                "logical_horizon": self.horizon,
                "event_count": len(self.events),
                "instant_count": len(instants),
                "segment_count": len(self.segments),
                "election_count": len(self.elections),
                "migration_count": len(self.migrations),
            },
        }

    # ------------------------------------------------------------- bootstrap
    def _bootstrap_initial_coordinator(self) -> None:
        initial = self.initial_coordinator
        register_seq = None
        for event in self.events:
            if event["type"] == "node_register" and event.get("node") == initial:
                register_seq = event["seq"]
                break
        self.registered.add(initial)
        self.role[initial] = ROLE_COORDINATOR
        self.lease_expiry[initial] = self.D
        self.lease_phase[initial] = PHASE_VALID
        self.role_trajectory.append({
            "time": 0, "seq": register_seq, "node": initial,
            "from_role": ROLE_UNREGISTERED, "to_role": ROLE_COORDINATOR,
            "node_state": NODE_HEALTHY,
            "reason": "initial_coordinator_from_inventory",
        })

    # ----------------------------------------------------------- lease phases
    def _phase_at(self, node: str, when: int) -> str:
        expiry = self.lease_expiry.get(node)
        if expiry is None:
            return PHASE_VALID
        remaining = expiry - when
        if remaining <= 0:
            return PHASE_EXPIRED
        if remaining <= self.grace:
            return PHASE_NEAR
        return PHASE_VALID

    def _refresh_phases(self, when: int, seq: Optional[int], reason: str,
                        only: Optional[str] = None) -> None:
        nodes = [only] if only else list(self.node_by_id.keys())
        for node in nodes:
            if node not in self.lease_expiry:
                continue
            new_phase = self._phase_at(node, when)
            old_phase = self.lease_phase.get(node)
            self.lease_phase[node] = new_phase
            if old_phase is not None and old_phase != new_phase:
                expiry = self.lease_expiry[node]
                self.lease_trajectory.append({
                    "time": when, "seq": seq, "node": node,
                    "from_phase": old_phase, "to_phase": new_phase,
                    "remaining": expiry - when, "expires_at": expiry,
                    "reason": reason,
                })

    # ------------------------------------------------------------- event apply
    def _apply_event(self, event: Dict[str, Any]) -> None:
        etype = event["type"]
        when = event["time"]
        seq = event["seq"]
        if etype == "node_register":
            self._on_register(event, when, seq)
        elif etype == "lease_renew":
            self._on_renew(event, when, seq)
        elif etype == "heartbeat":
            self._on_heartbeat(event, when, seq)
        elif etype == "node_fault":
            node = event["node"]
            self.node_state[node] = NODE_FAULTED
            self.fault_since[node] = when
            if self.role[node] in (ROLE_COORDINATOR, ROLE_STANDBY, ROLE_CANDIDATE):
                self._set_role(node, ROLE_OFFLINE, when, seq,
                               "node_fault:%s" % event.get("reason", "crash"))
        elif etype == "node_recover":
            node = event["node"]
            self.node_state[node] = NODE_HEALTHY
            self.fault_since[node] = None
            if self.role[node] == ROLE_OFFLINE:
                self._set_role(node, ROLE_STANDBY, when, seq,
                               "node_recovered:%s" % event.get("reason", "recover"))
        elif etype == "link_status":
            lid = event["link"]
            old_status = self.link_status.get(lid)
            new_status = event["status"]
            self.link_status[lid] = new_status
            if new_status == "down" and old_status != "down":
                self.link_down_since[lid] = when
            if new_status == "up":
                self.link_down_since[lid] = None
            self.link_trajectory.append({
                "time": when, "seq": seq, "link": lid,
                "from_status": old_status, "to_status": new_status,
                "reason": event.get("reason", ""),
            })
        elif etype == "data_arrival":
            # 到达流已在初始化时索引；这里无需额外状态。
            pass

    def _on_register(self, event: Dict[str, Any], when: int, seq: int) -> None:
        node = event["node"]
        first_time = node not in self.registered
        self.registered.add(node)
        self.lease_expiry[node] = when + self.D
        if first_time:
            self.lease_phase[node] = PHASE_VALID
            self.lease_trajectory.append({
                "time": when, "seq": seq, "node": node,
                "from_phase": None, "to_phase": PHASE_VALID,
                "remaining": self.D, "expires_at": when + self.D,
                "reason": "node_registration",
            })
            if self.role[node] == ROLE_UNREGISTERED:
                self._set_role(node, ROLE_STANDBY, when, seq, "node_registered")
        else:
            old_phase = self.lease_phase.get(node)
            self.lease_phase[node] = PHASE_VALID
            self.lease_trajectory.append({
                "time": when, "seq": seq, "node": node,
                "from_phase": old_phase, "to_phase": PHASE_VALID,
                "remaining": self.D, "expires_at": when + self.D,
                "reason": "rejoin_registration",
            })
            if self.role[node] == ROLE_OFFLINE:
                self._set_role(node, ROLE_STANDBY, when, seq, "rejoin_registration")
            elif self.role[node] == ROLE_STANDBY:
                self.role_trajectory.append({
                    "time": when, "seq": seq, "node": node,
                    "from_role": ROLE_STANDBY, "to_role": ROLE_STANDBY,
                    "node_state": self.node_state[node],
                    "reason": "rejoin_registration_after_recovery",
                })

    def _on_renew(self, event: Dict[str, Any], when: int, seq: int) -> None:
        node = event["node"]
        result = event["result"]
        if result == "ok":
            self.lease_expiry[node] = when + self.D
            self._refresh_phases(when, seq, "lease_renew_ok", only=node)
        else:
            self._refresh_phases(when, seq, "lease_renew_failed", only=node)

    def _on_heartbeat(self, event: Dict[str, Any], when: int, seq: int) -> None:
        node = event["node"]
        result = event["result"]
        self.hb_log[node].append((when, seq, result))
        if result == "ok":
            self.hb_streak[node] = 0
            self.streak_start[node] = None
        else:
            if self.hb_streak[node] == 0:
                self.streak_start[node] = when
            self.hb_streak[node] += 1

        if node == self.coordinator and self.hb_streak[node] >= self.hb_threshold:
            self._run_election(
                when, seq, "heartbeat_loss",
                {"loss_streak": self.hb_streak[node],
                 "threshold": self.hb_threshold,
                 "streak_start_time": self.streak_start[node],
                 "detail": "协调者 %s 连续 %d 次心跳丢失达到阈值 %d（事件 seq=%d）"
                           % (node, self.hb_streak[node], self.hb_threshold, seq)})

    def _set_role(self, node: str, new_role: str, when: int, seq: Optional[int],
                  reason: str, force: bool = False) -> None:
        old_role = self.role.get(node, ROLE_UNREGISTERED)
        if old_role == new_role and not force:
            return
        self.role[node] = new_role
        self.role_trajectory.append({
            "time": when, "seq": seq, "node": node,
            "from_role": old_role, "to_role": new_role,
            "node_state": self.node_state.get(node),
            "reason": reason,
        })

    # ------------------------------------------------------------- graph
    def _graph_reachable(self, source: str, target: str) -> bool:
        if source == target:
            return True
        adjacency: Dict[str, List[str]] = {nid: [] for nid in self.node_by_id}
        for link in self.model["links"]:
            if self.link_status.get(link["id"], link.get("status", "up")) != "up":
                continue
            adjacency.setdefault(link["a"], []).append(link["b"])
            adjacency.setdefault(link["b"], []).append(link["a"])
        seen = {source}
        queue = [source]
        while queue:
            current = queue.pop(0)
            for nxt in adjacency.get(current, []):
                if nxt == target:
                    return True
                if nxt not in seen:
                    seen.add(nxt)
                    queue.append(nxt)
        return False

    # ------------------------------------------------------------- election
    def _run_election(self, when: int, seq: Optional[int], reason: str,
                      trigger_detail: Dict[str, Any]) -> Dict[str, Any]:
        self._election_counter += 1
        eid = "E%d" % self._election_counter
        outgoing = self.coordinator

        candidate_rows: List[Dict[str, Any]] = []
        excluded: List[Dict[str, Any]] = []
        for node in self.model["nodes"]:
            nid = node["id"]
            effective_health = (node["health_level"]
                                if self.node_state[nid] == NODE_HEALTHY else 0)
            phase = self.lease_phase.get(nid)
            reasons: List[str] = []
            if nid == outgoing:
                reasons.append("outgoing_coordinator")
            if nid not in self.registered:
                reasons.append("not_registered")
            if self.node_state[nid] == NODE_FAULTED:
                reasons.append("node_faulted")
            if effective_health < self.min_health:
                reasons.append("health_below_min_health_%d" % self.min_health)
            if phase == PHASE_EXPIRED:
                reasons.append("lease_expired")
            row = {
                "node": nid,
                "name": node["name"],
                "priority": node["priority"],
                "health_level": node["health_level"],
                "effective_health": effective_health,
                "servable_shards": node["servable_shards"],
                "lease_phase": phase,
                "eligible": not reasons,
                "exclusion_reasons": reasons,
            }
            candidate_rows.append(row)
            if reasons:
                excluded.append({"node": nid, "reasons": reasons})

        candidates = [row for row in candidate_rows if row["eligible"]]
        candidate_set = [row["node"] for row in candidates]

        election_record: Dict[str, Any] = {
            "election_id": eid,
            "time": when,
            "seq": seq,
            "trigger": {"kind": reason, **trigger_detail},
            "outgoing_coordinator": outgoing,
            "candidate_set": candidate_set,
            "candidates": candidate_rows,
            "excluded": excluded,
            "rounds": [],
            "elected": None,
            "decision_basis": None,
            "no_coordinator": False,
            "no_coordinator_reason": None,
            "migration_count": 0,
            "migration_order": [],
        }

        if not candidates:
            election_record["no_coordinator"] = True
            detail_parts = []
            for item in excluded:
                detail_parts.append("%s[%s]" % (item["node"], ",".join(item["reasons"])))
            election_record["no_coordinator_reason"] = (
                "没有节点满足最低健康门槛 min_health=%d 且租约有效/已注册/未故障；"
                "排除明细：%s" % (self.min_health, "；".join(detail_parts)))
            if outgoing is not None and self.role.get(outgoing) == ROLE_COORDINATOR:
                self._set_role(outgoing, ROLE_STANDBY, when, seq,
                               "election_%s_no_candidate_demote" % eid)
            self.coordinator = None
            self.elections.append(election_record)
            self.failover_windows.append(self._build_failover_window(
                eid, when, seq, reason, outgoing, None, candidate_set))
            return election_record

        # ---- 逐级比较：优先级 → 当前健康等级 → 可服务分片数 → 标识稳定兜底 ----
        survivors = list(candidate_set)
        rounds: List[Dict[str, Any]] = []
        basis = None
        winner = None

        def record_round(level: int, criterion: str, value_of, max_value: Any) -> None:
            nonlocal survivors
            before = list(survivors)
            after = [nid for nid in survivors if value_of(nid) == max_value]
            eliminated = [{"node": nid, "value": value_of(nid)}
                          for nid in before if nid not in after]
            rounds.append({
                "level": level,
                "criterion": criterion,
                "max_value": max_value,
                "survivors_before": before,
                "survivors_after": after,
                "eliminated": eliminated,
            })
            survivors = after

        prio_values = {row["node"]: row["priority"] for row in candidates}
        max_priority = max(prio_values[n] for n in survivors)
        record_round(1, "priority", lambda n: prio_values[n], max_priority)
        if len(survivors) == 1:
            winner = survivors[0]
            basis = "priority"

        if winner is None:
            health_values = {row["node"]: row["effective_health"] for row in candidates}
            max_health = max(health_values[n] for n in survivors)
            record_round(2, "effective_health", lambda n: health_values[n], max_health)
            if len(survivors) == 1:
                winner = survivors[0]
                basis = "health_tiebreak"

        if winner is None:
            cap_values = {row["node"]: row["servable_shards"] for row in candidates}
            max_cap = max(cap_values[n] for n in survivors)
            record_round(3, "servable_shards", lambda n: cap_values[n], max_cap)
            if len(survivors) == 1:
                winner = survivors[0]
                basis = "servable_shards_tiebreak"

        if winner is None:
            survivors_sorted = sorted(survivors)
            rounds.append({
                "level": 4,
                "criterion": "node_id_stable_tiebreak",
                "max_value": None,
                "survivors_before": list(survivors),
                "survivors_after": [survivors_sorted[0]],
                "eliminated": [{"node": nid, "value": nid}
                               for nid in survivors if nid != survivors_sorted[0]],
            })
            winner = survivors_sorted[0]
            basis = "node_id_stable_tiebreak"

        election_record["rounds"] = rounds
        election_record["elected"] = winner
        election_record["decision_basis"] = basis

        # ---- 角色轨迹：候选 → 当选 / 落选 ----
        for nid in candidate_set:
            self._set_role(nid, ROLE_CANDIDATE, when, seq,
                           "election_campaign:%s" % eid)
        for nid in candidate_set:
            if nid == winner:
                self._set_role(nid, ROLE_COORDINATOR, when, seq,
                               "elected:%s:%s" % (eid, basis))
            else:
                self._set_role(nid, ROLE_STANDBY, when, seq,
                               "election_lost:%s" % eid)

        if outgoing is not None and outgoing != winner and \
                self.role.get(outgoing) == ROLE_COORDINATOR:
            self._set_role(outgoing, ROLE_STANDBY, when, seq,
                           "coordinator_demoted:%s:%s" % (eid, reason))

        self.coordinator = winner
        migration_rows = self._migrate(eid, when, seq, outgoing, winner, basis)
        election_record["migration_count"] = len(migration_rows)
        election_record["migration_order"] = [row["shard"] for row in migration_rows]
        self.elections.append(election_record)
        self.failover_windows.append(self._build_failover_window(
            eid, when, seq, reason, outgoing, winner, candidate_set))
        return election_record

    def _build_failover_window(self, eid: str, when: int, seq: Optional[int],
                               reason: str, outgoing: Optional[str],
                               new_node: Optional[str], candidate_set: List[str]) -> Dict[str, Any]:
        onset = when
        cause_parts: List[str] = []
        if outgoing is not None:
            if self.node_state.get(outgoing) == NODE_FAULTED and self.fault_since.get(outgoing) is not None:
                onset = self.fault_since[outgoing]
                cause_parts.append("node_fault@%s" % onset)
            elif self.streak_start.get(outgoing) is not None:
                onset = self.streak_start[outgoing]
                cause_parts.append("first_lost_heartbeat@%s" % onset)
            else:
                down_times = [ts for lid, ts in self.link_down_since.items()
                              if self.link_status.get(lid) == "down"
                              and outgoing in (self.model["link_by_id"][lid]["a"],
                                               self.model["link_by_id"][lid]["b"])
                              and ts is not None]
                if down_times:
                    onset = min(down_times)
                    cause_parts.append("link_down@%s" % onset)
                elif reason == "lease_expiry" and self.lease_expiry.get(outgoing) is not None:
                    onset = self.lease_expiry[outgoing]
                    cause_parts.append("lease_expires@%s" % onset)
        return {
            "election_id": eid,
            "trigger_time": when,
            "trigger_seq": seq,
            "trigger_kind": reason,
            "old_node": outgoing,
            "new_node": new_node,
            "candidate_set": candidate_set,
            "window_start": onset,
            "window_end": when,
            "onset_cause": ";".join(cause_parts) or "trigger_at_event_time",
            "resumed": new_node is not None,
        }

    # ------------------------------------------------------------- migration
    def _migrate(self, eid: str, when: int, seq: Optional[int],
                 old: Optional[str], new: str, basis: Optional[str]) -> List[Dict[str, Any]]:
        if old is None:
            return []
        migrating = [sid for sid in self.topo_order if self.assignment.get(sid) == old]
        rows: List[Dict[str, Any]] = []
        for order, sid in enumerate(migrating, start=1):
            shard = self.shard_by_id[sid]
            owner = shard["owner_node"]
            old_next = self.cursor[old][sid]
            position_before = old_next - 1
            last_info = self.last_seg_end.get((old, sid))
            position_before_time = last_info[1] if last_info else None

            reachable = self._graph_reachable(new, owner)
            confirm_method = None
            confirmed_position = None
            hb_time = None
            hb_seq = None
            outcome = None
            resume_next = None

            if reachable:
                # 新协调者可到达分片原始归属站点（或本身就是归属节点）：
                # 原位点确认成功，从原协调者最后已同步位点之后续接。
                confirm_method = "live_confirmation_at_owner_site"
                confirmed_position = position_before
                resume_next = position_before + 1
                outcome = "fresh"
            else:
                # 原位点不可达：回退使用原协调者最后一条成功状态心跳所报告的位点。
                latest_ok = None
                for entry in reversed(self.hb_log[old]):
                    h_time, h_seq, result = entry
                    if result == "ok" and h_time <= when:
                        latest_ok = entry
                        break
                if latest_ok is None or (when - latest_ok[0]) > self.max_confirm_age:
                    confirm_method = "head_resume_unconfirmed"
                    outcome = "skip_head"
                    head_index = self._arrival_head_index(sid, when)
                    resume_next = head_index + 1
                else:
                    hb_time, hb_seq, _ = latest_ok
                    hb_pos = self._hb_reported_position(old, sid, hb_time)
                    confirm_method = "last_heartbeat_checkpoint"
                    confirmed_position = hb_pos
                    resume_next = hb_pos + 1
                    outcome = "rollback" if hb_pos < position_before else "fresh"

            self.cursor[new][sid] = resume_next

            dependency_checks = []
            for dep in shard.get("dependencies", []) or []:
                dep_row = next((row for row in rows if row["shard"] == dep), None)
                dependency_checks.append({
                    "dependency": dep,
                    "migrated_in_order": dep_row is not None,
                    "dependency_order": dep_row["order"] if dep_row else None,
                    "dependency_position_after": dep_row["position_after"] if dep_row else None,
                    "dependency_outcome": dep_row["outcome"] if dep_row else None,
                    "original_site_confirmed": dep_row is not None,
                    "gate_satisfied": dep_row is not None,
                })

            reason = (
                "选举 %s：%s 接替 %s 成为协调者（依据 %s）；分片 %s 按 DAG 顺序第 %d 个迁移；"
                "原位点确认方式=%s，续接位点=%d，结果=%s。"
                % (eid, new, old, basis, sid, order, confirm_method,
                   resume_next - 1, outcome))
            row = {
                "election_id": eid,
                "time": when,
                "seq": seq,
                "order": order,
                "shard": sid,
                "shard_name": shard.get("name", sid),
                "owner_node": owner,
                "old_node": old,
                "new_node": new,
                "position_before": position_before,
                "position_before_time": position_before_time,
                "position_after": resume_next - 1,
                "resume_next_index": resume_next,
                "confirm_method": confirm_method,
                "confirmed_position": confirmed_position,
                "confirmation_time": when,
                "confirm_reachable": reachable,
                "hb_time": hb_time,
                "hb_seq": hb_seq,
                "outcome": outcome,
                "dependency_checks": dependency_checks,
                "dependency_gate_satisfied": all(check["gate_satisfied"] for check in dependency_checks),
                "reason": reason,
            }
            self.migrations.append(row)
            rows.append(row)
            self.assignment[sid] = new
        return rows

    def _arrival_head_index(self, sid: str, when: int) -> int:
        pairs = self.arrival_pairs.get(sid, [])
        times = [pair[0] for pair in pairs]
        pos = bisect_right(times, when) - 1
        if pos < 0:
            return -1
        return pairs[pos][1]

    def _hb_reported_position(self, node: str, sid: str, hb_time: int) -> int:
        """心跳时刻所报告的同步位点 = 该节点在该心跳时刻之前最近 settle 的段末端。"""
        best = -1
        for seg in self.segments:
            if seg["node"] == node and seg["shard"] == sid and seg["t_sync"] < hb_time:
                if seg["end_index"] > best:
                    best = seg["end_index"]
        return best

    # ------------------------------------------------------------- sync tick
    def _run_sync_tick(self, when: int, seq_hint: Optional[int]) -> None:
        for sid in self.topo_order:
            node = self.assignment.get(sid)
            if node is None:
                continue
            if self.node_state.get(node) != NODE_HEALTHY:
                continue
            if self.role.get(node) != ROLE_COORDINATOR:
                continue
            if self.lease_phase.get(node) == PHASE_EXPIRED:
                continue
            head = self._arrival_head_index(sid, when)
            cursor = self.cursor[node][sid]
            if cursor > head:
                continue
            self._seg_counter += 1
            seg_id = "SG%04d" % self._seg_counter
            segment = {
                "seg_id": seg_id,
                "shard": sid,
                "node": node,
                "start_index": cursor,
                "end_index": head,
                "t_sync": when,
                "event_seq": seq_hint,
            }
            self.segments.append(segment)
            self.cursor[node][sid] = head + 1
            self.last_seg_end[(node, sid)] = (head, when)
