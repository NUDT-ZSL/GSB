"""Main event-driven dependency propagation engine.

The engine advances every logical moment on the declared grid.  At an event
moment it applies events in the canonical order (state_switch before recovery,
same kind by event id) and runs a deterministic fix-point propagation pass
after each event, so every event gets its own affected-set snapshot.  Empty
moments still run propagation so threshold delays fire at the exact logical
moment ``upstream_since + threshold_ticks``.
"""

from __future__ import annotations

from typing import Any

from .intervals import merge_intervals, to_boundary_pairs, total_span
from .validate import Graph


class SimulationEngine:
    def __init__(self, graph: Graph, plan: Any):
        self.graph = graph
        self.plan = plan
        self.step = max(1, int(plan.logical_step))
        self.service_order = list(graph.service_order)
        self.out_edges: dict[str, list[dict[str, Any]]] = {sid: [] for sid in self.service_order}
        self.in_edges: dict[str, list[dict[str, Any]]] = {sid: [] for sid in self.service_order}
        for edge in graph.edges:
            self.out_edges[edge["upstream"]].append(edge)
            self.in_edges[edge["downstream"]].append(edge)
        for sid in self.service_order:
            self.out_edges[sid].sort(key=lambda e: e["id"])
            self.in_edges[sid].sort(key=lambda e: e["id"])

        self.down: dict[str, bool] = {sid: False for sid in self.service_order}
        self.since: dict[str, int | None] = {sid: None for sid in self.service_order}
        self.direct_down: dict[str, bool] = {sid: False for sid in self.service_order}
        self.raw_episodes: dict[str, list[tuple[int, int | None]]] = {
            sid: [] for sid in self.service_order
        }
        self.event_snapshots: list[dict[str, Any]] = []
        self.moment_affected: list[dict[str, Any]] = []
        self._chain_counter = 0

    # ------------------------------------------------------------------ state
    def _edge_active(self, edge: dict[str, Any], moment: int) -> bool:
        upstream = edge["upstream"]
        if not self.down.get(upstream) or not self.down.get(edge["downstream"]):
            return False
        start = self.since.get(upstream)
        if start is None:
            return False
        return moment - start >= int(edge["threshold_ticks"])

    def _propagate(self, moment: int) -> None:
        """Relax availability to a fixed point at ``moment``."""
        max_iterations = len(self.service_order) * 2 + 10
        for _ in range(max_iterations):
            changed = False
            for sid in self.service_order:
                triggered = bool(self.direct_down.get(sid, False))
                if not triggered:
                    for edge in self.in_edges[sid]:
                        upstream = edge["upstream"]
                        start = self.since.get(upstream)
                        if (
                            self.down.get(upstream)
                            and start is not None
                            and moment - start >= int(edge["threshold_ticks"])
                        ):
                            triggered = True
                            break
                if triggered and not self.down[sid]:
                    self.down[sid] = True
                    self.since[sid] = moment
                    changed = True
                elif not triggered and self.down[sid]:
                    episode_start = self.since[sid]
                    if episode_start is not None:
                        self.raw_episodes[sid].append((episode_start, moment))
                    self.down[sid] = False
                    self.since[sid] = None
                    changed = True
            if not changed:
                return
        raise RuntimeError(f"依赖推演在时刻 {moment} 未收敛")

    def _apply_direct(self, event: dict[str, Any], moment: int) -> None:
        target = event.get("target_service")
        effect = event.get("effect", "none")
        if target not in self.graph.services:
            return
        if effect == "disable":
            if not self.direct_down[target]:
                self.direct_down[target] = True
        elif effect == "recover":
            self.direct_down[target] = False

    # ----------------------------------------------------------------- chains
    def _enumerate_chains(self, moment: int) -> list[dict[str, Any]]:
        active_out: dict[str, list[dict[str, Any]]] = {}
        for sid in self.service_order:
            active_out[sid] = [e for e in self.out_edges[sid] if self._edge_active(e, moment)]

        direct_roots = {sid for sid in self.service_order if self.direct_down.get(sid)}
        chains: list[tuple[tuple[str, ...], tuple[str, ...]]] = []

        def dfs(path_nodes: list[str], path_edges: list[str]) -> None:
            current = path_nodes[-1]
            chains.append((tuple(path_nodes), tuple(path_edges)))
            for edge in active_out.get(current, []):
                nxt = edge["downstream"]
                if nxt in path_nodes:  # pragma: no cover - graph is DAG
                    continue
                dfs(path_nodes + [nxt], path_edges + [edge["id"]])

        for root in self.service_order:
            if self.down[root] and root in direct_roots:
                dfs([root], [])

        unique = sorted(set(chains), key=lambda item: (len(item[0]), item[0], item[1]))
        result = []
        for nodes, edge_ids in unique:
            self._chain_counter += 1
            result.append(
                {
                    "chain_id": f"CH-{self._chain_counter:03d}",
                    "services": list(nodes),
                    "edge_ids": list(edge_ids),
                    "root_service": nodes[0],
                }
            )
        return result

    def _service_chain_map(self, chains: list[dict[str, Any]]) -> dict[str, list[str]]:
        mapping: dict[str, list[str]] = {}
        for chain in chains:
            nodes = chain["services"]
            for sid in nodes:
                candidate = tuple(nodes)
                if sid not in mapping or (len(candidate), candidate) < (
                    len(mapping[sid]),
                    tuple(mapping[sid]),
                ):
                    mapping[sid] = list(candidate)
        return dict(sorted(mapping.items()))

    def _snapshot(self, moment: int, event: dict[str, Any] | None, seq: int) -> dict[str, Any]:
        affected = sorted(sid for sid in self.service_order if self.down[sid])
        chains = self._enumerate_chains(moment)
        snapshot: dict[str, Any] = {
            "sequence_index": seq,
            "time": moment,
            "affected_services": affected,
            "affected_count": len(affected),
            "chains": chains,
            "service_chain": self._service_chain_map(chains),
        }
        if event is not None:
            snapshot["event_id"] = event["id"]
            snapshot["event_kind"] = event.get("kind")
            snapshot["berth_id"] = event.get("berth_id")
            snapshot["state_id"] = event.get("state_id")
        return snapshot

    # ------------------------------------------------------------------- run
    def run(self, events: list[dict[str, Any]]) -> dict[str, Any]:
        if not events:
            t_min = t_max = 0
        else:
            times = [int(event["time"]) for event in events]
            t_min, t_max = min(times), max(times)
        moments = list(range(t_min, t_max + 1, self.step))
        by_time: dict[int, list[dict[str, Any]]] = {}
        for event in events:  # already canonical order
            by_time.setdefault(int(event["time"]), []).append(event)

        seq = 0
        for moment in moments:
            moment_events = by_time.get(moment, [])
            if not moment_events:
                self._propagate(moment)
                snap = self._snapshot(moment, None, -1)
                self.moment_affected.append(
                    {"time": moment, "affected_services": snap["affected_services"]}
                )
                continue
            for event in moment_events:
                seq += 1
                self._apply_direct(event, moment)
                self._propagate(moment)
                self.event_snapshots.append(self._snapshot(moment, event, seq))
            final_snap = self._snapshot(moment, None, -1)
            self.moment_affected.append(
                {"time": moment, "affected_services": final_snap["affected_services"]}
            )

        interval_table: dict[str, Any] = {}
        total_downtime = 0
        for sid in self.service_order:
            merged = merge_intervals(self.raw_episodes[sid])
            boundaries = to_boundary_pairs(merged)
            service_span = total_span(self.raw_episodes[sid], horizon_end=t_max)
            total_downtime += service_span
            firsts = [item["first_affected"] for item in boundaries]
            lasts = [item["last_recovered"] for item in boundaries if item["last_recovered"] is not None]
            interval_table[sid] = {
                "service": sid,
                "name": self.graph.services[sid].get("name", sid),
                "region": self.graph.services[sid].get("region"),
                "grade": self.graph.services[sid].get("grade"),
                "intervals": boundaries,
                "merged_interval_count": len(boundaries),
                "total_span_ticks": service_span,
                "first_affected": min(firsts) if firsts else None,
                "last_recovered": max(lasts) if lasts else None,
            }

        return {
            "engine": "main_event_driven_incremental",
            "time_range": {"start": t_min, "end": t_max, "step": self.step},
            "processed_event_count": seq,
            "event_snapshots": self.event_snapshots,
            "moment_affected": self.moment_affected,
            "interval_table": interval_table,
            "total_downtime_ticks": total_downtime,
            "raw_episodes": {
                sid: [[start, end] for start, end in episodes]
                for sid, episodes in self.raw_episodes.items()
            },
        }


def run_main_simulation(graph: Graph, plan: Any, events: list[dict[str, Any]]) -> dict[str, Any]:
    return SimulationEngine(graph, plan).run(events)
