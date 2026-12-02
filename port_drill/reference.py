"""Independent reference propagator.

This implementation is deliberately separate from the incremental state
machine in :mod:`port_drill.engine`.  It is a brute-force, full-recompute
oracle:

* for every processed event it replays the event prefix, rebuilds direct
  outage episodes and re-derives every service interval by iterating the
  dependency edges with their threshold delay (interval relational closure);
* it also sweeps every logical moment and recomputes the affected set.

The edge-delay rule is the same declared semantics: an upstream episode
``[a, b)`` contributes ``[a + threshold, b)`` to each downstream service.
Overlapping/touching contributions are unioned.  Membership at moment ``t``
is ``start <= t < end``.
"""

from __future__ import annotations

from typing import Any

from .intervals import Interval, contains, merge_intervals, to_boundary_pairs, total_span
from .validate import Graph


class ReferencePropagator:
    def __init__(self, graph: Graph, plan: Any):
        self.graph = graph
        self.plan = plan
        self.step = max(1, int(plan.logical_step))
        self.service_order = list(graph.service_order)
        self.edges = list(graph.edges)

    def _direct_episodes(self, events: list[dict[str, Any]]) -> dict[str, list[Interval]]:
        open_start: dict[str, int | None] = {sid: None for sid in self.service_order}
        episodes: dict[str, list[Interval]] = {sid: [] for sid in self.service_order}
        for event in events:
            target = event.get("target_service")
            if target not in self.graph.services:
                continue
            effect = event.get("effect", "none")
            moment = int(event["time"])
            if effect == "disable":
                if open_start[target] is None:
                    open_start[target] = moment
            elif effect == "recover":
                start = open_start[target]
                if start is not None:
                    episodes[target].append((start, moment))
                    open_start[target] = None
        for sid in self.service_order:
            if open_start[sid] is not None:
                episodes[sid].append((open_start[sid], None))
        return episodes

    def _closure(self, direct: dict[str, list[Interval]]) -> dict[str, list[Interval]]:
        current = {sid: merge_intervals(direct.get(sid, [])) for sid in self.service_order}
        for _round in range(len(self.service_order) + 2):
            candidates: dict[str, list[Interval]] = {sid: [] for sid in self.service_order}
            for edge in self.edges:
                threshold = int(edge["threshold_ticks"])
                for start, end in current.get(edge["upstream"], []):
                    propagated_start = start + threshold
                    propagated_end = end
                    if propagated_end is None or propagated_start < propagated_end:
                        candidates[edge["downstream"]].append(
                            (propagated_start, propagated_end)
                        )
            changed = False
            next_current: dict[str, list[Interval]] = {}
            for sid in self.service_order:
                merged = merge_intervals(current[sid] + candidates[sid])
                if merged != current[sid]:
                    changed = True
                next_current[sid] = merged
            current = next_current
            if not changed:
                return current
        raise RuntimeError("参考推进器区间闭包未收敛")  # pragma: no cover

    def _affected_at(self, intervals: dict[str, list[Interval]], moment: int) -> list[str]:
        return sorted(
            sid for sid in self.service_order
            if any(contains(interval, moment) for interval in intervals.get(sid, []))
        )

    def run(self, events: list[dict[str, Any]]) -> dict[str, Any]:
        times = [int(event["time"]) for event in events]
        t_min = min(times) if times else 0
        t_max = max(times) if times else 0
        moments = list(range(t_min, t_max + 1, self.step))

        event_affected: list[dict[str, Any]] = []
        for index, event in enumerate(events, start=1):
            prefix = events[:index]
            intervals = self._closure(self._direct_episodes(prefix))
            event_affected.append(
                {
                    "sequence_index": index,
                    "event_id": event["id"],
                    "time": int(event["time"]),
                    "affected_services": self._affected_at(intervals, int(event["time"])),
                }
            )

        moment_affected: list[dict[str, Any]] = []
        for moment in moments:
            prefix = [event for event in events if int(event["time"]) <= moment]
            intervals = self._closure(self._direct_episodes(prefix))
            moment_affected.append(
                {"time": moment, "affected_services": self._affected_at(intervals, moment)}
            )

        full_intervals = self._closure(self._direct_episodes(events))
        interval_table: dict[str, Any] = {}
        total_downtime = 0
        boundaries: dict[str, list[list[int | None]]] = {}
        for sid in self.service_order:
            pairs = to_boundary_pairs(full_intervals[sid])
            service_span = total_span(full_intervals[sid], horizon_end=t_max)
            total_downtime += service_span
            boundaries[sid] = [[item["first_affected"], item["last_recovered"]] for item in pairs]
            interval_table[sid] = {
                "service": sid,
                "intervals": pairs,
                "total_span_ticks": service_span,
            }

        return {
            "engine": "reference_moment_full_recompute_interval_closure",
            "time_range": {"start": t_min, "end": t_max, "step": self.step},
            "event_affected": event_affected,
            "moment_affected": moment_affected,
            "interval_table": interval_table,
            "boundaries": boundaries,
            "total_downtime_ticks": total_downtime,
        }


def run_reference(graph: Graph, plan: Any, events: list[dict[str, Any]]) -> dict[str, Any]:
    return ReferencePropagator(graph, plan).run(events)
