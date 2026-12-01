"""Re-run the same batch under multiple k / grouping configs and compare.

Produces the intersection / difference analysis and the stability
conclusion required by requirement 7: shards selected under every config
are the stable core; shards appearing under a single config are flagged
as configuration-sensitive.
"""

from __future__ import annotations
from pathlib import Path
from typing import Any

from .config import canonical_json, load_params
from .pipeline import run_pipeline
from .persistence import BatchStore, utc_now_iso


def _config_entry(result: dict[str, Any], config_path: str | None) -> dict[str, Any]:
    candidates = result["candidates"]
    ordered_ids = [c["shard_id"] for c in candidates]
    return {
        "config_name": result.get("config_name"),
        "params_path": config_path,
        "snapshot_id": result["snapshot_id"],
        "config_fingerprint": result["config_fingerprint"],
        "k": result["params"]["k"],
        "grouping_description": result["grouping_description"],
        "grouping": result["params"]["grouping"],
        "n_processed": result["counts"]["processed"],
        "n_candidates": len(ordered_ids),
        "candidate_ids_ordered": ordered_ids,
        "candidates": [
            {
                "rank": c["rank"],
                "shard_id": c["shard_id"],
                "group": c["group"],
                "vessel_label": c["vessel_label"],
                "lof": c["lof"],
                "robust_z": c["robust_z"],
                "verdict": (c.get("classification") or {}).get("verdict"),
                "verdict_zh": (c.get("classification") or {}).get("verdict_zh"),
            }
            for c in candidates
        ],
    }


def build_stability_report(runs: list[dict[str, Any]], config_paths: list[str | None],
                          feature_path: str | Path) -> dict[str, Any]:
    entries = [_config_entry(result, path) for result, path in zip(runs, config_paths)]
    n_configs = len(entries)
    sets = [{cid for cid in entry["candidate_ids_ordered"]} for entry in entries]

    union = set().union(*sets) if sets else set()
    intersection_all = set.intersection(*sets) if sets else set()

    # Membership matrix with ranks per config.
    membership: dict[str, dict[str, Any]] = {}
    for shard_id in sorted(union):
        per_config: dict[str, Any] = {}
        ranks: list[int] = []
        verdicts: list[str | None] = []
        for entry in entries:
            match = next((c for c in entry["candidates"] if c["shard_id"] == shard_id), None)
            per_config[entry["config_name"] or entry["snapshot_id"]] = (
                {"rank": match["rank"], "lof": match["lof"], "verdict": match["verdict"]} if match else None
            )
            if match:
                ranks.append(match["rank"])
                verdicts.append(match["verdict"])
        membership[shard_id] = {
            "shard_id": shard_id,
            "selected_config_count": len(ranks),
            "best_rank": min(ranks) if ranks else None,
            "worst_rank": max(ranks) if ranks else None,
            "verdicts": sorted({v for v in verdicts if v}),
            "per_config": per_config,
        }

    stable_all = sorted(intersection_all, key=lambda sid: (membership[sid]["best_rank"] or 9999, sid))
    stable_multi = sorted(
        [sid for sid in union if 2 <= membership[sid]["selected_config_count"] < n_configs],
        key=lambda sid: (-membership[sid]["selected_config_count"], membership[sid]["best_rank"] or 9999, sid),
    )
    single_config = sorted(
        [sid for sid in union if membership[sid]["selected_config_count"] == 1],
        key=lambda sid: (membership[sid]["best_rank"] or 9999, sid),
    )
    single_detail = []
    for sid in single_config:
        config_name = next(name for name, info in membership[sid]["per_config"].items() if info is not None)
        info = membership[sid]["per_config"][config_name]
        single_detail.append(
            {
                "shard_id": sid,
                "only_in_config": config_name,
                "rank_in_config": info["rank"],
                "lof": info["lof"],
                "verdict": info["verdict"],
            }
        )

    pairwise = []
    for i in range(n_configs):
        for j in range(i + 1, n_configs):
            overlap = sets[i] & sets[j]
            pairwise.append(
                {
                    "config_a": entries[i]["config_name"],
                    "config_b": entries[j]["config_name"],
                    "intersection": sorted(overlap),
                    "intersection_size": len(overlap),
                    "only_a": sorted(sets[i] - sets[j]),
                    "only_b": sorted(sets[j] - sets[i]),
                }
            )

    configs_fingerprint = hashlib_like_configs(entries)
    feature_sha = runs[0]["feature_file"]["sha256"] if runs else ""

    lines = [
        f"本次稳定性比对共 {n_configs} 组配置，候选并集 {len(union)} 片，"
        f"全部配置共同入选 {len(stable_all)} 片。",
        f"各配置下均稳定入选（稳定核心）: {stable_all if stable_all else '无'}。",
        f"仅在单一配置下出现（配置敏感）: {[item['shard_id'] for item in single_detail] if single_detail else '无'}。",
    ]
    if stable_multi:
        lines.append(f"在 2 组及以上配置出现但未全覆盖: {stable_multi}。")
    for item in single_detail:
        lines.append(
            f"  - {item['shard_id']} 仅出现于配置 [{item['only_in_config']}]"
            f"（组内排名 {item['rank_in_config']}，LOF={item['lof']:.3f}，判定={item['verdict']}）"
        )
    conclusion = "\n".join(lines)

    return {
        "schema": "pottery-lof/stability/v1",
        "generated_at": utc_now_iso(),
        "feature_file": str(feature_path),
        "feature_sha256": feature_sha,
        "configs_fingerprint": configs_fingerprint,
        "n_configs": n_configs,
        "configs": entries,
        "candidate_union": sorted(union),
        "intersection_all": stable_all,
        "stable_all": stable_all,
        "stable_partial": stable_multi,
        "single_config": single_detail,
        "pairwise": pairwise,
        "membership": membership,
        "conclusion": conclusion,
    }


def hashlib_like_configs(entries: list[dict[str, Any]]) -> str:
    import hashlib

    payload = [
        {"config_name": e["config_name"], "snapshot_id": e["snapshot_id"], "k": e["k"], "grouping": e["grouping"]}
        for e in entries
    ]
    return "cfgs_" + hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()[:12]


def run_stability(
    features_path: str | Path,
    config_paths: list[str | Path],
    *,
    records_dir: str | Path = "records",
    batch_name: str | None = None,
    persist: bool = True,
) -> dict[str, Any]:
    features_path = Path(features_path)
    batch_name = batch_name or features_path.stem
    runs: list[dict[str, Any]] = []
    used_paths: list[str | None] = []
    for config_path in config_paths:
        params = load_params(config_path)
        output = run_pipeline(
            features_path,
            params,
            params_path=config_path,
            batch_name=batch_name,
            records_dir=records_dir,
            persist=persist,
        )
        runs.append(output.result)
        used_paths.append(str(config_path))

    report = build_stability_report(runs, used_paths, features_path)
    if persist:
        store = BatchStore(records_dir)
        report["report_path"] = str(store.save_stability_report(report))
    return report
