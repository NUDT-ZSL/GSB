"""固定种子的样本/批预算生成，以及装箱输入的非法条目校验。

生成结果内嵌 ``token_length`` 与 ``task_type`` 真值，同一配置重复运行
得到完全相同的清单；校验阶段对零/负长度、未知任务类型、重复标识等
非法条目返回整数业务码并跳过，不影响其余样本装箱。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from . import errors as ec
from .config import Config


@dataclass(frozen=True)
class Sample:
    sample_id: str
    length: int
    task_type: str
    source_batch_id: str
    tier: str
    entry_index: int = -1
    ordinal: int = -1  # 在合法样本中的稳定序号，用于确定性特征种子

    def to_dict(self) -> dict[str, Any]:
        return {
            "sample_id": self.sample_id,
            "token_length": self.length,
            "task_type": self.task_type,
            "source_loan_batch": self.source_batch_id,
            "tier": self.tier,
            "entry_index": self.entry_index,
            "ordinal": self.ordinal,
            "truth": {
                "sample_id": self.sample_id,
                "token_length": self.length,
                "task_type": self.task_type,
                "source_loan_batch": self.source_batch_id,
                "tier": self.tier,
            },
        }


@dataclass(frozen=True)
class BatchBudget:
    batch_id: str
    batch_index: int
    budget: int
    budget_kind: str = "custom"

    def to_dict(self) -> dict[str, Any]:
        return {
            "batch_id": self.batch_id,
            "batch_index": self.batch_index,
            "budget_tokens": self.budget,
            "budget_kind": self.budget_kind,
        }


@dataclass
class Manifest:
    config_digest: str
    seed: int
    samples: list[Sample]
    budgets: list[BatchBudget]

    def samples_as_raw_entries(self) -> list[dict[str, Any]]:
        return [
            {
                "sample_id": s.sample_id,
                "token_length": s.length,
                "task_type": s.task_type,
                "source_loan_batch": s.source_batch_id,
                "tier": s.tier,
            }
            for s in self.samples
        ]

    def to_manifest_dict(self) -> dict[str, Any]:
        return {
            "schema": "loanpack.manifest/v1",
            "config_digest": self.config_digest,
            "version_id": "v_" + self.config_digest[:16],
            "seed": self.seed,
            "n_samples": len(self.samples),
            "n_batches": len(self.budgets),
            "note": "样本长度与任务类型为生成器内嵌真值，装箱/掩码核对以此为准。",
            "samples": [s.to_dict() for s in self.samples],
            "batch_budgets": [b.to_dict() for b in self.budgets],
        }


@dataclass
class IllegalEntry:
    entry_index: int
    sample_id: str | None
    raw: dict[str, Any]
    error_code: int
    error_name: str
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "entry_index": self.entry_index,
            "sample_id": self.sample_id,
            "error_code": self.error_code,
            "error_name": self.error_name,
            "reason": self.reason,
            "raw_entry": self.raw,
        }


@dataclass
class ValidationResult:
    samples: list[Sample]
    illegal: list[IllegalEntry]
    stats: dict[str, int] = field(default_factory=dict)
    total_entries: int = 0

    @property
    def illegal_count(self) -> int:
        return len(self.illegal)

    def to_report_dict(self) -> dict[str, Any]:
        return {
            "total_entries": self.total_entries,
            "valid_count": len(self.samples),
            "illegal_count": self.illegal_count,
            "skip_reason_stats": dict(self.stats),
            "illegal_entries": [e.to_dict() for e in self.illegal],
        }


def _largest_remainder_counts(total: int, ratios: dict[str, float]) -> dict[str, int]:
    """按目标比例把 ``total`` 个位置分配给各任务类型（最大余数法）。"""
    raw = {key: total * float(value) for key, value in ratios.items()}
    counts = {key: int(np.floor(value)) for key, value in raw.items()}
    remainder = total - sum(counts.values())
    order = sorted(raw, key=lambda key: raw[key] - counts[key], reverse=True)
    for key in order[:remainder]:
        counts[key] += 1
    return counts


def _balanced_type_word(
    type_counts: dict[str, int], priority: tuple[str, ...]
) -> list[str]:
    """生成按目标计数均匀交错的任务类型序列（确定性平衡词）。"""
    total = sum(type_counts.values())
    assigned = {key: 0 for key in type_counts}
    word: list[str] = []
    for step in range(1, total + 1):
        best = None
        best_deficit = None
        for task_type in priority:
            target_share = step * type_counts[task_type] / total
            deficit = target_share - assigned[task_type]
            if best is None or deficit > best_deficit + 1e-12 or (
                abs(deficit - best_deficit) <= 1e-12
                and priority.index(task_type) < priority.index(best)
            ):
                best = task_type
                best_deficit = deficit
        assert best is not None
        word.append(best)
        assigned[best] += 1
    return word


def generate_manifest(config: Config) -> Manifest:
    """按固定种子生成样本清单与每批预算，全部确定性可复现。"""
    config.validate()
    rng = np.random.default_rng(config.seed)

    # 1) 各档位按配置顺序抽取长度（抽取顺序固定）。
    tier_drafts: dict[str, list[tuple[str, int]]] = {}
    task_of_tier: dict[str, str] = {}
    for tier in config.tiers:
        lengths = rng.integers(tier.length_min, tier.length_max + 1, size=tier.count)
        tier_drafts[tier.name] = [(tier.task_type, int(length)) for length in lengths]
        task_of_tier[tier.name] = tier.task_type

    # 2) 目标比例分配 + 平衡交错，使任务类型在清单中交替出现。
    type_totals = {tt: 0 for tt in config.task_types}
    for tier in config.tiers:
        type_totals[tier.task_type] += tier.count
    target_counts = _largest_remainder_counts(config.n_samples, config.target_ratio)
    # 档位计数本身已按比例设计；以实际档位总量为准做交错词，
    # 同时把目标比例写入报告供混合度核对。
    priority = tuple(config.task_types)
    word = _balanced_type_word(type_totals, priority)

    # 每个任务类型下的档位队列按轮询取用，使中/长档也交错。
    tier_queues: dict[str, list[tuple[str, int]]] = {
        name: list(drafts) for name, drafts in tier_drafts.items()
    }
    tier_round_robin: dict[str, int] = {tt: 0 for tt in config.task_types}
    tiers_by_task: dict[str, list[str]] = {tt: [] for tt in config.task_types}
    for tier in config.tiers:
        tiers_by_task[tier.task_type].append(tier.name)

    ordered_drafts: list[tuple[str, str, int]] = []  # (task_type, tier_name, length)
    for task_type in word:
        names = tiers_by_task[task_type]
        cursor = tier_round_robin[task_type] % len(names)
        chosen = None
        for offset in range(len(names)):
            name = names[(cursor + offset) % len(names)]
            if tier_queues[name]:
                chosen = name
                tier_round_robin[task_type] = (
                    cursor + offset + 1
                ) % len(names)
                break
        if chosen is None:  # pragma: no cover - 计数与词频一致时不会发生
            continue
        task, length = tier_queues[chosen].pop(0)
        ordered_drafts.append((task, chosen, length))

    # 3) 来源借展批次用种子置换后的循环表分配，保证相邻样本来源交错。
    source_perm = rng.permutation(config.n_source_batches)
    samples: list[Sample] = []
    for index, (task_type, tier_name, length) in enumerate(ordered_drafts):
        source_no = int(source_perm[index % config.n_source_batches]) + 1
        samples.append(
            Sample(
                sample_id=f"SMP-{index + 1:04d}",
                length=length,
                task_type=task_type,
                source_batch_id=f"LOAN-{source_no:02d}",
                tier=tier_name,
                entry_index=index,
                ordinal=index,
            )
        )

    # 4) 生成每批总 token 预算（按预算档位抽取，可选种子洗牌批次顺序）。
    budget_draws: list[tuple[str, int]] = []
    for kind in config.budget_plan:
        values = rng.integers(kind.min, kind.max + 1, size=kind.count)
        for value in values:
            budget_draws.append((kind.kind, int(value)))
    if config.shuffle_budget_order:
        order = rng.permutation(len(budget_draws))
        budget_draws = [budget_draws[int(i)] for i in order]

    budgets = [
        BatchBudget(
            batch_id=f"BATCH-{index + 1:02d}",
            batch_index=index,
            budget=value,
            budget_kind=kind,
        )
        for index, (kind, value) in enumerate(budget_draws)
    ]

    return Manifest(
        config_digest=config.digest(),
        seed=config.seed,
        samples=samples,
        budgets=budgets,
    )


def illegal_probe_entries() -> list[dict[str, Any]]:
    """固定的非法输入探针：覆盖要求 8 的全部非法类别。

    这些条目不是真值样本，仅用于验证校验/跳过/统计路径；取值固定，
    不消耗随机种子，因此任何配置下探针集合都相同。
    """
    return [
        {"sample_id": "BAD-ZERO-LEN", "token_length": 0,
         "task_type": "appearance_diff", "source_loan_batch": "LOAN-01"},
        {"sample_id": "BAD-NEG-LEN", "token_length": -12,
         "task_type": "handover_qa", "source_loan_batch": "LOAN-02"},
        {"sample_id": "BAD-TASK", "token_length": 40,
         "task_type": "image_caption_unknown", "source_loan_batch": "LOAN-03"},
        {"sample_id": "DUP-PROBE", "token_length": 33,
         "task_type": "appearance_diff", "source_loan_batch": "LOAN-04"},
        {"sample_id": "DUP-PROBE", "token_length": 44,
         "task_type": "handover_qa", "source_loan_batch": "LOAN-05"},
        {"sample_id": "BAD-STRLEN", "token_length": "not-an-int",
         "task_type": "appearance_diff", "source_loan_batch": "LOAN-06"},
        {"sample_id": "BAD-BOOL-LEN", "token_length": True,
         "task_type": "appearance_diff", "source_loan_batch": "LOAN-07"},
        {"token_length": 25, "task_type": "appearance_diff",
         "source_loan_batch": "LOAN-08"},
    ]


def _is_real_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def validate_entries(
    entries: list[dict[str, Any]], config: Config
) -> ValidationResult:
    """逐条目校验装箱输入；非法条目记录业务码并跳过，不中断整体处理。"""
    samples: list[Sample] = []
    illegal: list[IllegalEntry] = []
    stats: dict[str, int] = {}
    seen_ids: set[str] = set()
    valid_ordinal = 0

    def reject(index: int, raw: dict[str, Any], code: int, reason: str,
                sample_id: str | None) -> None:
        name = ec.code_name(code)
        illegal.append(
            IllegalEntry(
                entry_index=index,
                sample_id=sample_id if isinstance(sample_id, str) else None,
                raw=dict(raw),
                error_code=code,
                error_name=name,
                reason=reason,
            )
        )
        stats[name] = stats.get(name, 0) + 1

    for index, raw in enumerate(entries):
        if not isinstance(raw, dict):
            reject(index, {"value": raw}, ec.E_LENGTH_MALFORMED,
                   "entry is not a JSON object", None)
            continue

        sample_id = raw.get("sample_id")
        if not isinstance(sample_id, str) or not sample_id.strip():
            reject(index, raw, ec.E_ID_MISSING,
                   "sample_id missing or not a non-empty string",
                   sample_id if isinstance(sample_id, str) else None)
            continue
        sample_id = sample_id.strip()

        length = raw.get("token_length")
        if not _is_real_int(length):
            reject(index, raw, ec.E_LENGTH_MALFORMED,
                   "token_length missing or not a plain integer "
                   "(booleans are rejected)", sample_id)
            continue
        if length <= 0:
            reject(index, raw, ec.E_LEN_NON_POSITIVE,
                   f"token_length must be positive, got {length}", sample_id)
            continue

        task_type = raw.get("task_type")
        if task_type not in config.task_types:
            reject(index, raw, ec.E_TASK_TYPE_UNKNOWN,
                   f"task_type {task_type!r} not in configured set "
                   f"{list(config.task_types)}", sample_id)
            continue

        if sample_id in seen_ids:
            reject(index, raw, ec.E_DUPLICATE_SAMPLE_ID,
                   f"duplicate sample_id {sample_id!r}; first occurrence kept",
                   sample_id)
            continue

        source_batch = raw.get("source_loan_batch") or raw.get("source_batch_id")
        if not isinstance(source_batch, str) or not source_batch.strip():
            source_batch = "LOAN-UNSPECIFIED"

        tier = raw.get("tier")
        if not isinstance(tier, str) or not tier.strip():
            tier = "unclassified"

        seen_ids.add(sample_id)
        samples.append(
            Sample(
                sample_id=sample_id,
                length=int(length),
                task_type=task_type,
                source_batch_id=source_batch.strip(),
                tier=tier.strip(),
                entry_index=index,
                ordinal=valid_ordinal,
            )
        )
        valid_ordinal += 1

    return ValidationResult(
        samples=samples,
        illegal=illegal,
        stats=stats,
        total_entries=len(entries),
    )


def validate_budgets(budgets: list[BatchBudget]) -> list[dict[str, Any]]:
    """校验批预算整数性；返回预算异常列表（不抛异常，保证边界可处理）。"""
    problems: list[dict[str, Any]] = []
    for budget in budgets:
        value = budget.budget
        if isinstance(value, bool) or not isinstance(value, int):
            problems.append({
                "batch_id": budget.batch_id,
                "batch_index": budget.batch_index,
                "budget": value,
                "error_code": ec.E_BUDGET_INVALID,
                "error_name": ec.code_name(ec.E_BUDGET_INVALID),
                "reason": "batch budget must be an integer",
            })
        elif value < 0:
            problems.append({
                "batch_id": budget.batch_id,
                "batch_index": budget.batch_index,
                "budget": value,
                "error_code": ec.E_BUDGET_INVALID,
                "error_name": ec.code_name(ec.E_BUDGET_INVALID),
                "reason": "batch budget must be >= 0",
            })
    return problems
