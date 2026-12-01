"""Cosine ranking of candidate jobs with deterministic tie-breaking."""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from .errors import ConfigError


def rank_candidates(
    graph: dict[str, Any],
    preference: dict[str, Any],
    candidate_ids: list[str],
    config: dict[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Return ranked candidate entries and shared vector context.

    Preference is L2-normalized only when its norm is above ``norm_eps``;
    otherwise a zero vector + ``preference_degraded=True`` is propagated and all
    scores are defined as ``0.0`` (no division by zero, no NaN/Inf).
    """
    norm_eps = float(config["ranking"]["norm_eps"])
    node_by_id = {node["id"]: node for node in graph["nodes"] if isinstance(node, dict) and "id" in node}

    pref_vector = np.array(preference["vector"], dtype=np.float64)
    pref_norm = float(preference["norm"])
    pref_degraded = bool(preference["degraded"])
    if pref_degraded:
        pref_hat = np.zeros_like(pref_vector)
    else:
        pref_hat = pref_vector / pref_norm

    entries: list[dict[str, Any]] = []
    context: dict[str, Any] = {"candidate_norm": {}, "candidate_degenerate": {}}

    for candidate_id in sorted(candidate_ids):
        node = node_by_id.get(candidate_id)
        if node is None:
            raise ConfigError(f"candidate node '{candidate_id}' does not exist in graph")
        features = np.array(node["features"], dtype=np.float64)
        candidate_norm = math.sqrt(float(features @ features))
        candidate_degenerate = candidate_norm < norm_eps
        context["candidate_norm"][candidate_id] = candidate_norm
        context["candidate_degenerate"][candidate_id] = candidate_degenerate

        if candidate_degenerate or pref_degraded:
            score = 0.0
        else:
            candidate_hat = features / candidate_norm
            score = float(pref_hat @ candidate_hat)

        entries.append(
            {
                "candidate_id": candidate_id,
                "score": score,
                "rank": None,
                "candidate_norm": candidate_norm,
                "candidate_degenerate": candidate_degenerate,
                "preference_degraded": pref_degraded,
                "tied": False,
                "tie_group": [candidate_id],
            }
        )

    # Primary key: descending score; stable secondary key: candidate id ascending.
    entries.sort(key=lambda entry: (-entry["score"], entry["candidate_id"]))
    for rank, entry in enumerate(entries, start=1):
        entry["rank"] = rank

    index = 0
    while index < len(entries):
        end = index + 1
        group = [entries[index]["candidate_id"]]
        while end < len(entries) and entries[end]["score"] == entries[index]["score"]:
            group.append(entries[end]["candidate_id"])
            end += 1
        if len(group) > 1:
            for offset in range(index, end):
                entries[offset]["tied"] = True
                entries[offset]["tie_group"] = group
        index = end

    return entries, context
