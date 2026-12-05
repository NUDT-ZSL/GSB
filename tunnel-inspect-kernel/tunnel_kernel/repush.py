"""补传到达后的局部重推、全量重推与一致性比对。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .engine import diff_snapshots, run_kernel
from .graph import ClosureResult, compute_closure, supplement_roots_and_resources
from .model import KernelResult, ParsedDataset


@dataclass
class RepushOutcome:
    waves: list[dict[str, Any]]
    closure: ClosureResult
    baseline: KernelResult
    local: KernelResult
    full: KernelResult
    pre_local_snapshots: dict[str, dict[str, Any]]
    local_full_diffs: list[dict[str, Any]] = field(default_factory=list)
    unaffected_pre_post_diffs: list[dict[str, Any]] = field(default_factory=list)
    unaffected_full_diffs: list[dict[str, Any]] = field(default_factory=list)
    affected_change_diffs: list[dict[str, Any]] = field(default_factory=list)
    consistent: bool = False

    @property
    def affected_uids(self) -> list[str]:
        return self.closure.affected_uids

    @property
    def unaffected_uids(self) -> list[str]:
        affected = set(self.affected_uids)
        return [uid for uid in self.full.states if uid not in affected]


def run_repush(dataset: ParsedDataset, timeout_limit: int, horizon: int) -> RepushOutcome:
    waves = supplement_roots_and_resources(dataset)
    roots = [wave["root_batch_uid"] for wave in waves]
    resources = sorted({resource for wave in waves for resource in wave["updated_resources"]})
    closure = compute_closure(dataset, roots, resources)
    affected = closure.affected_uids

    baseline = run_kernel(
        dataset,
        timeout_limit=timeout_limit,
        horizon=horizon,
        include_supplements=False,
    )
    pre_local_snapshots = baseline.state_snapshots()

    local = run_kernel(
        dataset,
        timeout_limit=timeout_limit,
        horizon=horizon,
        only_uids=affected,
        include_supplements=True,
    )
    full = run_kernel(
        dataset,
        timeout_limit=timeout_limit,
        horizon=horizon,
        include_supplements=True,
    )
    full_snapshots = full.state_snapshots()
    local_snapshots = local.state_snapshots()

    local_full_diffs: list[dict[str, Any]] = []
    for uid in affected:
        if uid not in local_snapshots:
            local_full_diffs.append(
                {"batch_uid": uid, "path": "<state>", "before": "局部重推缺失", "after": "全量存在"}
            )
            continue
        for diff in diff_snapshots(local_snapshots[uid], full_snapshots[uid]):
            local_full_diffs.append({"batch_uid": uid, **diff})

    unaffected = [uid for uid in full.states if uid not in set(affected)]
    unaffected_pre_post_diffs: list[dict[str, Any]] = []
    unaffected_full_diffs: list[dict[str, Any]] = []
    for uid in unaffected:
        post_local_snapshot = baseline.states[uid].snapshot()
        for diff in diff_snapshots(pre_local_snapshots[uid], post_local_snapshot):
            unaffected_pre_post_diffs.append({"batch_uid": uid, **diff})
        for diff in diff_snapshots(pre_local_snapshots[uid], full_snapshots[uid]):
            unaffected_full_diffs.append({"batch_uid": uid, **diff})

    affected_change_diffs: list[dict[str, Any]] = []
    for uid in affected:
        for diff in diff_snapshots(pre_local_snapshots.get(uid, {}), full_snapshots[uid]):
            path = diff["path"]
            if path.startswith("trajectory") or path.startswith("wait_observations"):
                continue
            affected_change_diffs.append({"batch_uid": uid, **diff})

    consistent = (
        not local_full_diffs
        and not unaffected_pre_post_diffs
        and not unaffected_full_diffs
    )
    return RepushOutcome(
        waves=waves,
        closure=closure,
        baseline=baseline,
        local=local,
        full=full,
        pre_local_snapshots=pre_local_snapshots,
        local_full_diffs=local_full_diffs,
        unaffected_pre_post_diffs=unaffected_pre_post_diffs,
        unaffected_full_diffs=unaffected_full_diffs,
        affected_change_diffs=affected_change_diffs,
        consistent=consistent,
    )
