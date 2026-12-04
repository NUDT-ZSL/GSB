"""Dirty-panel propagation and partial-vs-full recompute verification.

When crease geometry/angle or artwork position changes, only panels that depend
on the changed entity are recomputed; the dirty set is closed over the panel
adjacency / shared-cross-region graph so displacement propagation across a
cross-crease motif is not hidden.  Every incremental run is then compared
panel-by-panel against a from-scratch full fold (preview pixel hash + metrics).
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Set

import numpy as np

from .folding import compare_panel_results, compute_panel, run_full_fold
from .topology import (build_panel_neighbor_graph, build_registrations,
                      panels_for_crease, panels_for_region)


def direct_dirty_panels(spec: Dict[str, Any], changed: List[Dict[str, Any]],
                        registrations: List[Dict[str, Any]]) -> Set[str]:
    dirty: Set[str] = set()
    for change in changed or []:
        kind = change.get("type")
        entity = change.get("entity_id")
        if kind in ("crease_coord", "crease_angle") and entity:
            dirty.update(panels_for_crease(spec, entity))
            for row in registrations:
                if row["crease_id"] == entity:
                    dirty.add(row["panel_id"])
        elif kind == "art_shift" and entity:
            dirty.update(panels_for_region(spec, entity, registrations))
        elif kind in ("tolerances",):
            pass  # metrics/previews unchanged; diagnosis re-runs globally
        elif kind in ("model_config", "config", "all"):
            dirty.update(p["id"] for p in spec.get("panels", []))
    return dirty


def close_over_neighbors(dirty: Set[str], graph: Dict[str, Set[str]]) -> List[str]:
    """BFS closure over the panel dependency graph (downstream neighbours)."""
    seen: Set[str] = set()
    stack = list(dirty)
    while stack:
        pid = stack.pop()
        if pid in seen or pid not in graph:
            continue
        seen.add(pid)
        stack.extend(graph.get(pid, ()))
    all_ids = list(graph.keys())
    return [pid for pid in all_ids if pid in seen]


def region_propagation_graph(registrations: List[Dict[str, Any]]) -> Dict[str, Set[str]]:
    """Panel edges induced by the same cross-crease region registration.

    This is the displacement-propagation channel the acceptance cares about:
    a motif split across creases is quantified on every panel it registers on,
    so dirtying one side must dirty the co-registered panels.
    """
    graph: Dict[str, Set[str]] = {}
    by_region: Dict[str, Set[str]] = {}
    for row in registrations:
        by_region.setdefault(row["region_id"], set()).add(row["panel_id"])
        graph.setdefault(row["panel_id"], set())
    for panels in by_region.values():
        panels = list(panels)
        for i, a in enumerate(panels):
            for b in panels[i + 1:]:
                graph.setdefault(a, set()).add(b)
                graph.setdefault(b, set()).add(a)
    return graph


def propagate_via_regions(dirty: Set[str], registrations: List[Dict[str, Any]]) -> List[str]:
    graph = region_propagation_graph(registrations)
    return close_over_neighbors(dirty, graph)


class IncrementalRecomputer:
    """Recomputes dirty panels against a cached previous panel bundle."""

    def __init__(self, cfg: Dict[str, Any], spec: Dict[str, Any], image,
                 cache: Optional[Dict[str, Dict[str, Any]]] = None):
        self.cfg = cfg
        self.spec = spec
        self.image = image
        self.image_array = (np.asarray(image.convert("RGBA"), dtype=np.uint8)
                            if image is not None else None)
        self.cache = cache or {}

    def plan(self, changed: List[Dict[str, Any]]) -> Dict[str, Any]:
        registrations = build_registrations(self.spec)
        graph = build_panel_neighbor_graph(self.spec, registrations)
        direct = direct_dirty_panels(self.spec, changed, registrations)
        # Precise local set: directly dependent panels plus propagation through
        # shared cross-crease region registrations (displacement across panels).
        dirty = set(propagate_via_regions(direct, registrations)) if direct else set()
        all_pids = [p["id"] for p in self.spec.get("panels", [])]
        return {
            "registrations": registrations,
            "graph": {k: sorted(v) for k, v in graph.items()},
            "propagation_graph": {k: sorted(v) for k, v in region_propagation_graph(registrations).items()},
            "direct_dirty": sorted(direct),
            "dirty_panels": [pid for pid in all_pids if pid in dirty],
            "clean_panels": [pid for pid in all_pids if pid not in dirty],
        }

    def recompute(self, changed: List[Dict[str, Any]],
                  run_reference_full: bool = True) -> Dict[str, Any]:
        plan = self.plan(changed)
        regs = plan["registrations"]
        dirty = set(plan["dirty_panels"])

        merged: Dict[str, Dict[str, Any]] = {}
        recomputed: List[str] = []
        for panel in self.spec.get("panels", []):
            pid = panel["id"]
            if pid in dirty or pid not in self.cache:
                merged[pid] = compute_panel(self.spec, self.cfg, panel,
                                            self.image_array, regs)
                recomputed.append(pid)
            else:
                merged[pid] = self.cache[pid]

        comparison = None
        full_panels: Optional[Dict[str, Dict[str, Any]]] = None
        if run_reference_full:
            full = run_full_fold(self.spec, self.cfg, self.image)
            full_panels = full["panels"]
            reports = []
            for pid in [p["id"] for p in self.spec.get("panels", [])]:
                reports.append(compare_panel_results(merged[pid], full_panels[pid]))
            first_mismatch = next((r["panel_id"] for r in reports if not r["match"]), None)
            comparison = {
                "consistent": first_mismatch is None,
                "first_mismatch_panel": first_mismatch,
                "panel_reports": reports,
                "checked_panels": len(reports),
                "pixel_mismatches": [r["panel_id"] for r in reports if not r["pixel_equal"]],
                "metric_mismatches": [r["panel_id"] for r in reports if not r["metric_equal"]],
            }

        return {
            "panels": merged,
            "registrations": regs,
            "plan": plan,
            "recomputed_panels": recomputed,
            "comparison": comparison,
        }
