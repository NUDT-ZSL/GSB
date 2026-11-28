"""端到端管线：归一化 -> 配对评分 -> 凝聚聚类（可续算）-> 根因 -> 抑制 -> 摘要。"""

import json
import os

from . import config
from . import clustering as clustering_mod
from . import snapshot as snapshot_mod
from .clustering import (
    _finalize_clusters,
    replay_from_chain,
    resume_clusters,
    run_agglomerative,
    run_one_merge,
)
from .generator import generate
from .normalize import normalize
from .root_cause import rank_root_candidates
from .scoring import build_pair_index
from .summary import build_summary, partition_alerts
from .suppression import adjudicate
from .topology import build_topology


def _dump(run_dir, name, payload):
    with open(os.path.join(run_dir, name), "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)


def prepare(records):
    topo = build_topology()
    events, conflicts = normalize(records, topo)
    for event in events:
        event["severity_value"] = config.SEVERITY_LEVELS[event["severity"]]
    pair_index = build_pair_index(events, topo)
    return topo, events, conflicts, pair_index


def run_full(run_dir, records=None, policy=None):
    """一次性全量运行，并在每个阶段持久化快照。"""
    if records is None:
        records, _ground_truth, policy = generate()
    os.makedirs(run_dir, exist_ok=True)
    topo, events, conflicts, pair_index = prepare(records)

    state = snapshot_mod.initial_state(records)
    state["stage"] = "prepared"
    snapshot_mod.write_snapshot(run_dir, state)

    clusters, merge_log = run_agglomerative(events, pair_index)
    state["stage"] = "clustered"
    state["merge_log"] = merge_log
    snapshot_mod.write_snapshot(run_dir, state)

    return _finish(run_dir, records, policy, topo, events, conflicts,
                   pair_index, clusters, merge_log, state, resume=False)


def run_resume(run_dir, records=None, policy=None):
    """从快照中断点续算：逐轮重做剩余合并，结果须与全量运行逐簇一致。"""
    if records is None:
        records, _ground_truth, policy = generate()
    state = snapshot_mod.load_snapshot(run_dir)
    if state is None:
        raise ValueError("未找到可用快照，无法续算")
    snapshot_mod.verify_snapshot(state, records)

    topo, events, conflicts, pair_index = prepare(records)
    clusters = resume_clusters(events, state["merge_log"])
    round_no = len(state["merge_log"])
    state["stage"] = "resuming"

    while True:
        entry, clusters = run_one_merge(
            clusters, pair_index, config.MERGE_THRESHOLD, round_no + 1)
        if entry is None:
            break
        round_no += 1
        state["merge_log"].append(entry)
        # 每轮合并后立即持久化，模拟在任意一轮中断。
        snapshot_mod.write_snapshot(run_dir, state)

    state["stage"] = "clustered"
    snapshot_mod.write_snapshot(run_dir, state)
    merge_log = state["merge_log"]
    finalized = _finalize_clusters(clusters, events, pair_index)
    return _finish(run_dir, records, policy, topo, events, conflicts,
                   pair_index, finalized, merge_log, state, resume=True)


def _finish(run_dir, records, policy, topo, events, conflicts,
            pair_index, clusters, merge_log, state, resume):
    root_results = [
        rank_root_candidates(cluster, events, topo)
        for cluster in clusters if cluster["member_count"] >= 2
    ]
    state["stage"] = "root_caused"
    snapshot_mod.write_snapshot(run_dir, state)

    suppression_records, guard_rejections, suppressed_ids = adjudicate(
        clusters, events, topo, policy)
    partition = partition_alerts(clusters, suppressed_ids, events, pair_index)
    summary = build_summary(
        events, clusters, root_results, suppression_records,
        partition["independent_alerts"], conflicts, config)

    replay = replay_from_chain(events, pair_index, merge_log)
    replay_sets = sorted(tuple(sorted(members)) for members in replay.values())
    cluster_sets = sorted(tuple(sorted(cluster["members"])) for cluster in clusters)
    assert replay_sets == cluster_sets, "合并依据链复算结果与聚类结果不一致"

    pair_records = [pair_index[key] for key in sorted(pair_index)]
    result = {
        "generator_version": config.GENERATOR_VERSION,
        "mode": "resume" if resume else "full",
        "parameters": {
            "seed": config.SEED,
            "weights": config.declared_weights(),
            "time_half_life": config.TIME_HALF_LIFE,
            "merge_threshold": config.MERGE_THRESHOLD,
            "ambiguity_tolerance": config.AMBIGUITY_TOLERANCE,
            "root_weights": config.root_weights(),
            "suppression_windows": config.SUPPRESSION_WINDOWS,
        },
        "normalized_events": events,
        "attribution_conflicts": conflicts,
        "pair_evidence": pair_records,
        "clusters": clusters,
        "merge_log": merge_log,
        "root_cause_results": root_results,
        "suppression_records": suppression_records,
        "guard_rejections": guard_rejections,
        "partition": partition,
        "summary": summary,
        "replay_check": {
            "replayed_member_sets": [list(item) for item in replay_sets],
            "matches_clustering": True,
        },
    }
    _dump(run_dir, "result.json", result)
    state["stage"] = "done"
    snapshot_mod.write_snapshot(run_dir, state)
    return result
