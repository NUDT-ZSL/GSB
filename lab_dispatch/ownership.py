from dataclasses import dataclass, field
from typing import Any

from . import constants as C
from .events import is_ownership_event, sorted_events


@dataclass(frozen=True)
class Lease:
    lease_id: str
    shard_key: str
    node_id: str
    generation: int
    start_time: int
    end_time: int
    action: str
    event_id: str


@dataclass
class NodeState:
    node_id: str
    alive: bool = False
    priority: int = 0
    supports: set[str] = field(default_factory=set)
    up_event_ids: list[str] = field(default_factory=list)
    down_event_ids: list[str] = field(default_factory=list)
    latest_lifecycle_event_id: str | None = None
    latest_down_time: int | None = None


@dataclass(frozen=True)
class CandidateEvaluation:
    shard_key: str
    evaluated_at: int
    node_id: str
    rank: int | None
    priority: int
    alive: bool
    supports_shard: bool
    included: bool
    decision: str
    reason: str
    evidence: dict[str, Any]


@dataclass(frozen=True)
class OwnerChoice:
    node_id: str
    rank: int
    priority: int
    lease: Lease


@dataclass
class OwnershipEvaluation:
    shard_key: str
    evaluated_at: int
    state: str
    owner: OwnerChoice | None
    candidates: list[CandidateEvaluation]
    reason_code: str
    reason_time: int | None
    reason_detail: str
    applied_event_ids: list[str]

    def candidate_sequence(self) -> list[dict[str, Any]]:
        result = []
        for candidate in self.candidates:
            if candidate.included and candidate.rank is not None:
                result.append(
                    {
                        "rank": candidate.rank,
                        "node_id": candidate.node_id,
                        "priority": candidate.priority,
                        "decision": candidate.decision,
                    }
                )
        return sorted(result, key=lambda item: item["rank"])


@dataclass(frozen=True)
class SwitchWindow:
    shard_key: str
    start_time: int
    end_time: int
    old_node_id: str
    new_node_id: str
    old_lease: Lease
    new_lease: Lease
    trigger_event_id: str


@dataclass
class TimelineSegment:
    shard_key: str
    start_time: int
    end_time: int | None
    state: str
    node_id: str | None
    lease_generation: int | None
    lease_id: str | None
    previous_node_id: str | None
    previous_generation: int | None
    change_time: int
    trigger_event_id: str
    reason_code: str
    reason_detail: str
    candidate_sequence: list[dict[str, Any]]
    reason_time: int | None = None


def extract_leases(events: list[dict[str, Any]]) -> list[Lease]:
    leases: list[Lease] = []
    for event in sorted_events(events):
        if event.get("type") not in {"lease", "lease_grant", "lease_renew"}:
            continue
        event_time = int(event.get("time", 0))
        start_time = int(event.get("start_time", event_time))
        end_time = int(event["end_time"])
        event_id = str(event["event_id"])
        leases.append(
            Lease(
                lease_id=str(event.get("lease_id", event_id)),
                shard_key=str(event["shard_key"]),
                node_id=str(event["node_id"]),
                generation=int(event["generation"]),
                start_time=start_time,
                end_time=end_time,
                action=str(event.get("action", event.get("type", "lease"))),
                event_id=event_id,
            )
        )
    return leases


def build_switch_windows(events: list[dict[str, Any]]) -> list[SwitchWindow]:
    leases = extract_leases(events)
    windows: list[SwitchWindow] = []
    for new_lease in leases:
        for old_lease in leases:
            if new_lease.shard_key != old_lease.shard_key:
                continue
            if new_lease.node_id == old_lease.node_id:
                continue
            if new_lease.generation <= old_lease.generation:
                continue
            start_time = max(new_lease.start_time, old_lease.start_time)
            end_time = min(new_lease.end_time, old_lease.end_time)
            if start_time >= end_time:
                continue
            windows.append(
                SwitchWindow(
                    shard_key=new_lease.shard_key,
                    start_time=start_time,
                    end_time=end_time,
                    old_node_id=old_lease.node_id,
                    new_node_id=new_lease.node_id,
                    old_lease=old_lease,
                    new_lease=new_lease,
                    trigger_event_id=new_lease.event_id,
                )
            )
    return sorted(
        windows,
        key=lambda window: (
            window.shard_key,
            window.start_time,
            window.end_time,
            window.new_node_id,
            window.old_node_id,
        ),
    )


class OwnershipEngine:
    def __init__(self, events: list[dict[str, Any]], interval_boundary: str = "half_open"):
        self.events = sorted_events(events)
        self.ownership_events = [event for event in self.events if is_ownership_event(event)]
        self.interval_boundary = interval_boundary

    def lease_covers(self, lease: Lease, moment: int) -> bool:
        if self.interval_boundary == "closed":
            return lease.start_time <= moment <= lease.end_time
        return lease.start_time <= moment < lease.end_time

    def _replay(self, moment: int) -> tuple[dict[str, NodeState], list[Lease], list[str]]:
        nodes: dict[str, NodeState] = {}
        leases: list[Lease] = []
        applied: list[str] = []

        for event in self.ownership_events:
            event_time = int(event.get("time", 0))
            if event_time > moment:
                break
            applied.append(str(event.get("event_id", "")))
            event_type = str(event.get("type", ""))
            node_id = str(event.get("node_id", ""))

            if event_type == C.EVENT_NODE_UP:
                state = nodes.setdefault(node_id, NodeState(node_id=node_id))
                state.alive = True
                state.priority = int(event.get("priority", state.priority))
                supports = event.get("supports")
                if isinstance(supports, list):
                    state.supports = {str(item) for item in supports}
                state.up_event_ids.append(str(event["event_id"]))
                state.latest_lifecycle_event_id = str(event["event_id"])
            elif event_type == C.EVENT_NODE_DOWN:
                state = nodes.setdefault(node_id, NodeState(node_id=node_id))
                state.alive = False
                state.down_event_ids.append(str(event["event_id"]))
                state.latest_lifecycle_event_id = str(event["event_id"])
                state.latest_down_time = event_time
            elif event_type in {"lease", "lease_grant", "lease_renew"}:
                event_time_value = int(event.get("start_time", event_time))
                leases.append(
                    Lease(
                        lease_id=str(event.get("lease_id", event["event_id"])),
                        shard_key=str(event["shard_key"]),
                        node_id=node_id,
                        generation=int(event["generation"]),
                        start_time=event_time_value,
                        end_time=int(event["end_time"]),
                        action=str(event.get("action", event_type)),
                        event_id=str(event["event_id"]),
                    )
                )

        return nodes, leases, applied

    def evaluate(self, shard_key: str, moment: int) -> OwnershipEvaluation:
        nodes, leases, applied = self._replay(moment)

        included_nodes = [
            state
            for state in nodes.values()
            if state.alive and shard_key in state.supports
        ]
        included_nodes.sort(key=lambda state: (-state.priority, state.node_id))
        rank_by_node = {state.node_id: rank for rank, state in enumerate(included_nodes)}

        evaluations: list[CandidateEvaluation] = []
        for node_id in sorted(nodes):
            state = nodes[node_id]
            node_leases = [
                lease for lease in leases if lease.shard_key == shard_key and lease.node_id == node_id
            ]
            covering_leases = [lease for lease in node_leases if self.lease_covers(lease, moment)]
            evidence = {
                "priority": state.priority,
                "supports": sorted(state.supports),
                "up_event_ids": state.up_event_ids,
                "down_event_ids": state.down_event_ids,
                "latest_lifecycle_event_id": state.latest_lifecycle_event_id,
                "lease_event_ids": [lease.event_id for lease in node_leases],
                "covering_lease_ids": [lease.lease_id for lease in covering_leases],
            }

            if not state.alive:
                decision = "excluded_node_down" if state.down_event_ids else "excluded_node_not_up"
                reason = (
                    f"节点 {node_id} 在逻辑时刻 {moment} 不存活；"
                    f"最近存活事件 {state.latest_lifecycle_event_id}"
                )
                evaluations.append(
                    CandidateEvaluation(
                        shard_key, moment, node_id, None, state.priority, False,
                        shard_key in state.supports, False, decision, reason, evidence,
                    )
                )
                continue

            if shard_key not in state.supports:
                evaluations.append(
                    CandidateEvaluation(
                        shard_key, moment, node_id, None, state.priority, True, False,
                        False, "excluded_shard_not_declared",
                        f"节点 {node_id} 存活，但节点上报承载分片 {sorted(state.supports)}，未声明 {shard_key}",
                        evidence,
                    )
                )
                continue

            rank = rank_by_node[node_id]
            if covering_leases:
                decision = "included_lease_candidate"
                reason = (
                    f"节点存活且声明承载 {shard_key}，候选排名 {rank}；"
                    f"覆盖租约 {[lease.lease_id for lease in covering_leases]}"
                )
            else:
                decision = "included_without_covering_lease"
                reason = f"节点存活且声明承载 {shard_key}，候选排名 {rank}，但当前无覆盖租约"
            evaluations.append(
                CandidateEvaluation(
                    shard_key, moment, node_id, rank, state.priority, True, True,
                    True, decision, reason, evidence,
                )
            )

        choices: list[OwnerChoice] = []
        for state in included_nodes:
            for lease in [
                lease
                for lease in leases
                if lease.shard_key == shard_key
                and lease.node_id == state.node_id
                and self.lease_covers(lease, moment)
            ]:
                choices.append(
                    OwnerChoice(
                        node_id=state.node_id,
                        rank=rank_by_node[state.node_id],
                        priority=state.priority,
                        lease=lease,
                    )
                )

        owner = min(choices, key=lambda choice: (-choice.lease.generation, choice.rank, choice.node_id)) if choices else None

        if owner is not None:
            return OwnershipEvaluation(
                shard_key=shard_key,
                evaluated_at=moment,
                state="primary",
                owner=owner,
                candidates=evaluations,
                reason_code="lease_selected",
                reason_time=moment,
                reason_detail=(
                    f"候选 {owner.node_id} 以租约代数 {owner.lease.generation}、"
                    f"候选顺序 {owner.rank} 成为主属；租约 {owner.lease.lease_id}"
                ),
                applied_event_ids=applied,
            )

        shard_leases = [lease for lease in leases if lease.shard_key == shard_key]
        expired_leases = [
            lease
            for lease in shard_leases
            if lease.end_time < moment
            or (self.interval_boundary == "half_open" and lease.end_time == moment)
        ]
        future_leases = [lease for lease in shard_leases if lease.start_time > moment]

        if not included_nodes:
            down_times = [state.latest_down_time for state in nodes.values() if state.latest_down_time is not None]
            reason_time = max(down_times) if down_times else moment
            reason_code = "all_declared_nodes_unavailable"
            detail = f"分片 {shard_key} 在时刻 {moment} 没有同时存活且声明承载的节点"
        elif expired_leases:
            reason_time = max(lease.end_time for lease in expired_leases)
            reason_code = C.REASON_UNOWNED_LEASE_EXPIRED
            detail = f"租约在逻辑时刻 {reason_time} 到期，当前没有更高代数且覆盖时刻 {moment} 的租约"
        elif future_leases:
            reason_time = min(lease.start_time for lease in future_leases)
            reason_code = "lease_not_started"
            detail = f"下一租约从逻辑时刻 {reason_time} 才生效，时刻 {moment} 处于无主空档"
        else:
            reason_time = moment
            reason_code = C.REASON_UNOWNED_NO_ACTIVE_LEASE
            detail = f"分片 {shard_key} 在时刻 {moment} 无覆盖租约"

        return OwnershipEvaluation(
            shard_key=shard_key,
            evaluated_at=moment,
            state="unowned",
            owner=None,
            candidates=evaluations,
            reason_code=reason_code,
            reason_time=reason_time,
            reason_detail=detail,
            applied_event_ids=applied,
        )


def _signature(evaluation: OwnershipEvaluation) -> tuple[str, str | None, int | None, str | None]:
    if evaluation.owner is None:
        return ("unowned", None, None, None)
    lease = evaluation.owner.lease
    return ("primary", evaluation.owner.node_id, lease.generation, lease.lease_id)


def _trigger_event_id(
    events: list[dict[str, Any]],
    shard_key: str,
    moment: int,
    evaluation: OwnershipEvaluation,
) -> str:
    at_moment = [
        event
        for event in sorted_events(events)
        if int(event.get("time", 0)) == moment and is_ownership_event(event)
    ]
    if evaluation.owner is not None:
        lease_id = evaluation.owner.lease.event_id
        for event in at_moment:
            if event.get("event_id") == lease_id:
                return str(event["event_id"])
        for event in at_moment:
            if event.get("type") == C.EVENT_NODE_UP and event.get("node_id") == evaluation.owner.node_id:
                return str(event["event_id"])

    for event in at_moment:
        if event.get("type") == C.EVENT_NODE_DOWN:
            node_id = str(event.get("node_id", ""))
            supports = event.get("supports")
            if isinstance(supports, list) and shard_key in {str(item) for item in supports}:
                return str(event["event_id"])
            state_eval = next((item for item in evaluation.candidates if item.node_id == node_id), None)
            if state_eval is not None and shard_key in state_eval.evidence.get("supports", []):
                return str(event["event_id"])

    for lease in extract_leases(events):
        if lease.shard_key == shard_key and lease.end_time == moment:
            return lease.event_id

    return f"BOUNDARY-{shard_key}-{moment}"


def build_ownership_timeline(
    events: list[dict[str, Any]],
    shard_keys: list[str],
    observation_start: int = 0,
    observation_end: int | None = None,
    interval_boundary: str = "half_open",
) -> tuple[OwnershipEngine, dict[str, list[TimelineSegment]], list[tuple[int, str, OwnershipEvaluation, str | None]]]:
    engine = OwnershipEngine(events, interval_boundary)
    if observation_end is None:
        observation_end = max([int(event.get("time", 0)) for event in events] or [observation_start])

    boundaries = {observation_start}
    for event in engine.ownership_events:
        event_time = int(event.get("time", 0))
        if observation_start <= event_time < observation_end:
            boundaries.add(event_time)
    for lease in extract_leases(events):
        for boundary in (lease.start_time, lease.end_time):
            if observation_start <= boundary < observation_end:
                boundaries.add(boundary)
    ordered_boundaries = sorted(boundaries)
    if not ordered_boundaries or ordered_boundaries[0] != observation_start:
        ordered_boundaries.insert(0, observation_start)

    evaluation_records: list[tuple[int, str, OwnershipEvaluation, str | None]] = []
    timeline: dict[str, list[TimelineSegment]] = {}

    for shard_key in shard_keys:
        segments: list[TimelineSegment] = []
        current_signature: tuple[str, str | None, int | None, str | None] | None = None
        current_segment: TimelineSegment | None = None
        last_primary_segment: TimelineSegment | None = None

        for moment in ordered_boundaries:
            evaluation = engine.evaluate(shard_key, moment)
            evaluation_records.append((moment, shard_key, evaluation, "timeline_boundary"))
            signature = _signature(evaluation)
            if signature == current_signature:
                continue

            if current_segment is not None:
                current_segment.end_time = moment

            trigger_event_id = _trigger_event_id(events, shard_key, moment, evaluation)
            previous = current_segment
            if previous is not None and previous.state == "primary":
                previous_node_id = previous.node_id
                previous_generation = previous.lease_generation
            elif last_primary_segment is not None:
                previous_node_id = last_primary_segment.node_id
                previous_generation = last_primary_segment.lease_generation
            else:
                previous_node_id = None
                previous_generation = None
            segment = TimelineSegment(
                shard_key=shard_key,
                start_time=moment,
                end_time=None,
                state=evaluation.state,
                node_id=evaluation.owner.node_id if evaluation.owner else None,
                lease_generation=evaluation.owner.lease.generation if evaluation.owner else None,
                lease_id=evaluation.owner.lease.lease_id if evaluation.owner else None,
                previous_node_id=previous_node_id,
                previous_generation=previous_generation,
                change_time=moment,
                trigger_event_id=trigger_event_id,
                reason_code=evaluation.reason_code,
                reason_detail=evaluation.reason_detail,
                candidate_sequence=evaluation.candidate_sequence(),
                reason_time=evaluation.reason_time,
            )
            segments.append(segment)
            current_segment = segment
            current_signature = signature
            if segment.state == "primary":
                last_primary_segment = segment

        if current_segment is None:
            evaluation = engine.evaluate(shard_key, observation_start)
            segments.append(
                TimelineSegment(
                    shard_key=shard_key,
                    start_time=observation_start,
                    end_time=observation_end,
                    state=evaluation.state,
                    node_id=evaluation.owner.node_id if evaluation.owner else None,
                    lease_generation=evaluation.owner.lease.generation if evaluation.owner else None,
                    lease_id=evaluation.owner.lease.lease_id if evaluation.owner else None,
                    previous_node_id=None,
                    previous_generation=None,
                    change_time=observation_start,
                    trigger_event_id=_trigger_event_id(events, shard_key, observation_start, evaluation),
                    reason_code=evaluation.reason_code,
                    reason_detail=evaluation.reason_detail,
                    candidate_sequence=evaluation.candidate_sequence(),
                    reason_time=evaluation.reason_time,
                )
            )
        else:
            current_segment.end_time = observation_end

        timeline[shard_key] = segments

    return engine, timeline, evaluation_records


def unowned_duration_seconds(segments: list[TimelineSegment]) -> int:
    total = 0
    for segment in segments:
        if segment.state == "unowned" and segment.end_time is not None:
            total += max(0, segment.end_time - segment.start_time)
    return total
