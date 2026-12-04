"""注入突发片段在“统一低采样”与“自适应采样”下的事件级恢复对照。"""

from __future__ import annotations

from typing import Any

from .sampling import stride_sample


def build_burst_recovery(
    episodes: list[dict[str, Any]],
    cell_events: dict[str, list[dict[str, Any]]],
    final_strides: dict[str, int],
    legacy_stride: int,
) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    for episode in sorted(episodes, key=lambda ep: ep["episode_id"]):
        key = f"{episode['site_id']}|{episode['type']}"
        ordered = cell_events.get(key, [])
        anchor_ids = list(episode.get("anchor_event_ids", []))
        adaptive_k = int(final_strides.get(key, 1))
        adaptive_kept = {e["event_id"] for e in stride_sample(ordered, adaptive_k)}
        legacy_kept = {e["event_id"] for e in stride_sample(ordered, int(legacy_stride))}
        adaptive_recovered = sum(1 for aid in anchor_ids if aid in adaptive_kept)
        legacy_recovered = sum(1 for aid in anchor_ids if aid in legacy_kept)
        total = len(anchor_ids)
        rows.append(
            {
                "episode_id": episode["episode_id"],
                "kind": episode.get("kind"),
                "site_id": episode["site_id"],
                "type": episode["type"],
                "at_sec": episode["at_sec"],
                "span_sec": episode["span_sec"],
                "injected_count": total,
                "error_ratio": episode.get("error_ratio"),
                "adaptive_stride": adaptive_k,
                "adaptive_recovered": adaptive_recovered,
                "adaptive_recovery_ratio": round(adaptive_recovered / total, 4) if total else 0.0,
                "legacy_uniform_stride": int(legacy_stride),
                "legacy_recovered": legacy_recovered,
                "legacy_recovery_ratio": round(legacy_recovered / total, 4) if total else 0.0,
                "legacy_lost": total - legacy_recovered,
                "note": episode.get("note", ""),
            }
        )
    summary = {
        "episode_count": len(rows),
        "adaptive_total_recovered": sum(r["adaptive_recovered"] for r in rows),
        "legacy_total_recovered": sum(r["legacy_recovered"] for r in rows),
        "injected_total": sum(r["injected_count"] for r in rows),
        "legacy_zero_recovery_episodes": [
            r["episode_id"] for r in rows if r["legacy_recovered"] == 0
        ],
        "adaptive_full_recovery_episodes": [
            r["episode_id"] for r in rows if r["adaptive_recovered"] == r["injected_count"]
        ],
    }
    return {"burst_recovery_schema": "edge-burst-recovery/v1", "summary": summary, "episodes": rows}
