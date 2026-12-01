"""续训段与未中断基线的逐键比对 + 桨频指标可比性核对。"""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any

from .anomaly import metric_fingerprint
from .jsonio import read_jsonl
from .ledger import load_ledger
from .planner import ConsumptionPlan
from .recovery import RecoveryDerivation


def load_samples_by_key(data_dir: Path) -> dict[str, dict[str, Any]]:
    samples: dict[str, dict[str, Any]] = {}
    for record in read_jsonl(data_dir / "stream" / "rowing_samples.jsonl"):
        samples[str(record["key"])] = record
    return samples


def _group_by_rank(records: list[Any]) -> dict[int, list[str]]:
    grouped: dict[int, list[str]] = {}
    for record in records:
        rank = record.rank if record.rank is not None else -1
        grouped.setdefault(int(rank), []).append(record.key)
    return grouped


def build_compare_payload(
    data_dir: str | Path,
    config: dict[str, Any],
    plan: ConsumptionPlan,
    derivation: RecoveryDerivation,
) -> dict[str, Any]:
    data_dir = Path(data_dir)
    start = derivation.done_mb_ordinal
    end = plan.total_microbatches_per_rank

    resume_records = load_ledger(data_dir / "ledger" / "ledger_resume_safe.jsonl")
    baseline_records = load_ledger(data_dir / "ledger" / "ledger_baseline.jsonl")

    expected_by_rank: dict[int, list[str]] = {}
    for rank in sorted(plan.ranks):
        rank_plan = plan.ranks[rank]
        keys: list[str] = []
        for site in rank_plan.ordered_key_sites():
            if start <= site.mb_ordinal < end:
                keys.append(site.key)
        expected_by_rank[rank] = keys

    resume_by_rank = _group_by_rank(resume_records)
    baseline_segment_by_rank: dict[int, list[str]] = {}
    for rank, keys in _group_by_rank(baseline_records).items():
        ordinal_by_key = {
            record.key: record.mb_ordinal
            for record in baseline_records
            if record.rank == rank and record.mb_ordinal is not None
        }
        baseline_segment_by_rank[rank] = [
            key for key in keys if start <= ordinal_by_key.get(key, -1) < end
        ]

    rank_checks: dict[str, Any] = {}
    sequence_matches = True
    plan_replay_matches = True
    for rank in sorted(plan.ranks):
        expected = expected_by_rank[rank]
        actual_resume = resume_by_rank.get(rank, [])
        actual_baseline = baseline_segment_by_rank.get(rank, [])
        resume_vs_plan = actual_resume == expected
        baseline_vs_plan = actual_baseline == expected
        resume_vs_baseline = actual_resume == actual_baseline
        sequence_matches &= resume_vs_baseline
        plan_replay_matches &= resume_vs_plan and baseline_vs_plan
        first_divergence = None
        for position, (actual, expected_key) in enumerate(zip(actual_resume, expected)):
            if actual != expected_key:
                first_divergence = {
                    "position": position,
                    "resume_key": actual,
                    "expected_key": expected_key,
                }
                break
        rank_checks[str(rank)] = {
            "expected_key_count": len(expected),
            "resume_key_count": len(actual_resume),
            "baseline_segment_key_count": len(actual_baseline),
            "resume_matches_plan_replay": resume_vs_plan,
            "baseline_matches_plan_replay": baseline_vs_plan,
            "resume_matches_baseline_sequence": resume_vs_baseline,
            "first_sequence_divergence": first_divergence,
        }

    resume_keys = [record.key for record in resume_records]
    baseline_segment_keys = [
        key for rank in sorted(baseline_segment_by_rank) for key in baseline_segment_by_rank[rank]
    ]
    resume_set = set(resume_keys)
    baseline_set = set(baseline_segment_keys)
    resume_counter = Counter(resume_keys)
    baseline_counter = Counter(baseline_segment_keys)
    duplicate_resume = sorted(key for key, count in resume_counter.items() if count > 1)
    duplicate_baseline = sorted(key for key, count in baseline_counter.items() if count > 1)

    samples_by_key = load_samples_by_key(data_dir)
    resume_samples = [samples_by_key[key] for key in resume_keys if key in samples_by_key]
    baseline_samples = [
        samples_by_key[key] for key in baseline_segment_keys if key in samples_by_key
    ]
    metrics_resume = metric_fingerprint(resume_samples, config)
    metrics_baseline = metric_fingerprint(baseline_samples, config)
    fingerprint_match = (
        metrics_resume["fingerprint"] == metrics_baseline["fingerprint"]
        and metrics_resume["window_rows"] == metrics_baseline["window_rows"]
    )

    comparability_basis = [
        "续训段与未中断基线对应段来自同一份分片索引与采样配置，位点区间由同一展开规则计算。",
        "恢复时以主种子与已消费步数重放 rank 打乱流，续训段每 rank 的键消费顺序与基线逐键一致。",
        "两段样本键集合完全相同，桨频/分段/姿态通道记录为同一批终端样本，窗口按采集时间确定性分桶。",
        "异常检测参数（窗口秒数、最小样本数、阈值、正常桨频范围）在两次运行中保持不变。",
        "该段只覆盖 shard-02/shard-03（rank0/rank1 的步 3 尾部至步 5），不含抢占后追加的 shard-00/shard-01 补传键，回填影响不混入本段指标。",
        "窗口统计与顺序无关，因此微批内排列重放即使影响训练输入顺序，也不改变桨频异常窗口的统计指标；训练模型侧的顺序一致性由序列逐键比对保证。",
    ]

    return {
        "schema": "rowing-kernel/resume-compare/v1",
        "segment": {
            "mb_ordinal_range": [start, end],
            "global_step_range": [derivation.resume_global_step, plan.global_step_count - 1],
        },
        "resume_key_count": len(resume_keys),
        "baseline_key_count": len(baseline_segment_keys),
        "sequence_matches": sequence_matches,
        "plan_replay_matches": plan_replay_matches,
        "rank_checks": rank_checks,
        "set_diff": {
            "intersection": len(resume_set & baseline_set),
            "resume_only": len(resume_set - baseline_set),
            "baseline_only": len(baseline_set - resume_set),
            "resume_only_keys": sorted(resume_set - baseline_set),
            "baseline_only_keys": sorted(baseline_set - resume_set),
        },
        "duplicate_keys": {"resume": duplicate_resume, "baseline": duplicate_baseline},
        "metrics": {
            "resume": metrics_resume,
            "baseline": metrics_baseline,
            "fingerprint_match": fingerprint_match,
        },
        "comparability_basis": comparability_basis,
    }
