"""当班裁决审计：把训练结果与独立顺序参考逐条核对。

覆盖业务要求 1~3、8 的全部硬性界限，并产出结构化摘要；
资源界限（要求 4）由 metrics 模块测量后并入裁决。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, asdict

import numpy as np

from .config import Config, TOLERANCES
from .corpus import Corpus
from .reference import ReferenceRun
from .trainer import TrainRun


@dataclass
class AuditCheck:
    name: str
    passed: bool
    detail: str


@dataclass
class Verdict:
    config_name: str
    deliverable: bool
    edge_flags: dict
    checks: list[AuditCheck] = field(default_factory=list)
    duplicate_page_ids: list = field(default_factory=list)
    never_counted_page_ids: list = field(default_factory=list)
    dropped_page_ids: list = field(default_factory=list)
    first_offending_step: int | None = None
    max_page_loss_rel: float = 0.0
    max_param_abs: float = 0.0
    batch_loss_rel: float = 0.0
    n_steps: int = 0
    expected_steps: int = 0
    n_microbatches: int = 0
    high_padding_fraction: float = 0.0
    n_pages: int = 0
    n_deliveries: int = 0
    n_duplicate_deliveries: int = 0
    min_loss: float = 0.0
    has_nan: bool = False
    has_negative_loss: bool = False
    corpus_fingerprint: int = 0

    def to_dict(self) -> dict:
        data = asdict(self)
        data["checks"] = [asdict(c) for c in self.checks]
        return data


def _rel_diff(a: float, b: float) -> float:
    if b == 0.0:
        return abs(a - b)
    return abs(a - b) / abs(b)


def audit_run(
    cfg: Config,
    corpus: Corpus,
    run: TrainRun,
    ref: ReferenceRun,
) -> Verdict:
    tol = TOLERANCES
    verdict = Verdict(
        config_name=cfg.name,
        deliverable=False,
        edge_flags=cfg.edge_flags(),
        duplicate_page_ids=list(run.duplicate_page_ids),
        never_counted_page_ids=list(run.never_counted_page_ids),
        dropped_page_ids=list(run.dropped_page_ids),
        n_steps=run.n_steps,
        expected_steps=cfg.expected_steps,
        n_microbatches=run.n_microbatches,
        n_pages=corpus.n_pages,
        n_deliveries=int(corpus.deliveries.shape[0]),
        n_duplicate_deliveries=corpus.n_duplicate_deliveries,
        corpus_fingerprint=corpus.fingerprint(),
    )
    checks: list[AuditCheck] = []

    if corpus.n_pages > 0:
        high = corpus.high_padding_pages()
        verdict.high_padding_fraction = len(high) / corpus.n_pages
        finite = run.page_losses[~np.isnan(run.page_losses)]
        verdict.min_loss = float(finite.min()) if finite.size else 0.0
        verdict.has_nan = bool(
            np.isnan(run.page_losses).any()
            or np.isnan(run.step_snapshots).any()
            or math.isnan(run.batch_mean_loss)
        )
        verdict.has_negative_loss = bool((finite < 0).any())
    else:
        verdict.min_loss = 0.0

    # 要求 1：计权次数 == 声明权重；重复/漏计清单为空；窗口可逐条复算。
    weight_ok = True
    weight_details = []
    applied_sum = 0.0
    declared_sum = 0.0
    ledger_unique = {}
    for entry in run.ledger:
        if entry.is_duplicate:
            declared_sum += entry.declared_weight
            applied_sum += entry.applied_weight
            if entry.applied_weight != 0.0:
                weight_ok = False
            continue
        if entry.page_id in ledger_unique:
            weight_ok = False
            weight_details.append(f"页{entry.page_id}重复计权")
        ledger_unique[entry.page_id] = entry
        declared_sum += entry.declared_weight
        applied_sum += entry.applied_weight
        if entry.applied_weight != entry.declared_weight:
            weight_ok = False
        recomputed_window = corpus.canonical_window_of(
            entry.page_id, cfg.accum_pages
        )
        if recomputed_window != entry.window_index:
            weight_ok = False
            weight_details.append(
                f"页{entry.page_id}窗口账目{entry.window_index}!={recomputed_window}"
            )
    unique_count = len(ledger_unique)
    if unique_count != corpus.n_pages:
        weight_ok = False
    if not math.isclose(applied_sum, float(corpus.n_pages), rel_tol=0.0, abs_tol=1e-12):
        weight_ok = False
    checks.append(AuditCheck(
        "weight_accounting",
        weight_ok,
        f"唯一页计权和={applied_sum} 声明和={declared_sum} "
        f"重复投递={len(run.duplicate_page_ids)} 漏计={len(run.never_counted_page_ids)} "
        f"{' '.join(weight_details)}",
    ))
    # 重复投递本身允许存在，但“重复计权样本清单”必须为空。
    duplicate_counted = [
        e.page_id for e in run.ledger
        if e.is_duplicate and e.applied_weight != 0.0
    ]
    checks[-1].passed = (
        weight_ok
        and not duplicate_counted
        and not verdict.never_counted_page_ids
        and all(e.applied_weight == e.declared_weight for e in run.ledger)
    )

    # 要求 2：补齐掩码损失，逐页相对偏差 <= 1e-4；不得剔除高补齐页。
    if corpus.n_pages > 0:
        denom = np.maximum(np.abs(ref.page_losses), 1e-12)
        page_rel = np.abs(run.page_losses - ref.page_losses) / denom
        verdict.max_page_loss_rel = float(page_rel.max())
    else:
        verdict.max_page_loss_rel = 0.0
    drop_frac = (
        len(run.dropped_page_ids) / corpus.n_pages if corpus.n_pages else 0.0
    )
    high_pad_stress = verdict.high_padding_fraction >= (
        tol["high_padding_frac"] - 1e-9
    )
    checks.append(AuditCheck(
        "masked_page_loss",
        verdict.max_page_loss_rel <= tol["page_loss_rel"]
        and drop_frac <= tol["drop_page_frac"],
        f"逐页最大相对偏差={verdict.max_page_loss_rel:.3e} "
        f"界限={tol['page_loss_rel']:.0e} 剔除占比={drop_frac:.4f} "
        f"高补齐占比={verdict.high_padding_fraction:.3f}"
        + ("（高补齐压力批次，界限不放宽）" if high_pad_stress else ""),
    ))

    # 要求 3：逐更新步参数轨迹 + 批级损失 + 步数。
    if run.n_steps and ref.n_steps:
        param_abs = np.abs(run.step_snapshots - ref.step_snapshots)
        verdict.max_param_abs = float(param_abs.max())
        max_per_step = np.max(
            param_abs.reshape(param_abs.shape[0], -1), axis=1
        )
        over = np.flatnonzero(max_per_step > tol["param_abs"])
        verdict.first_offending_step = (
            int(over[0]) if over.size else None
        )
        verdict.batch_loss_rel = _rel_diff(
            run.batch_mean_loss, ref.batch_mean_loss
        )
    else:
        verdict.max_param_abs = 0.0
        verdict.batch_loss_rel = (
            0.0 if run.n_steps == ref.n_steps == 0 else float("inf")
        )
        verdict.first_offending_step = None
    step_gap = abs(run.n_steps - cfg.expected_steps)
    checks.append(AuditCheck(
        "parameter_trajectory",
        verdict.first_offending_step is None
        and verdict.batch_loss_rel <= tol["batch_loss_rel"]
        and step_gap <= 1,
        f"参数最大绝对偏差={verdict.max_param_abs:.3e} "
        f"首个越界步={verdict.first_offending_step} "
        f"批级损失相对偏差={verdict.batch_loss_rel:.3e} "
        f"步数={run.n_steps}/{cfg.expected_steps} 差={step_gap}",
    ))

    # 要求 8：无 NaN、无负损失、边界批次不被丢弃。
    checks.append(AuditCheck(
        "numeric_safety",
        not verdict.has_nan
        and not verdict.has_negative_loss
        and not verdict.never_counted_page_ids,
        f"NaN={verdict.has_nan} 负损失={verdict.has_negative_loss} "
        f"最小损失={verdict.min_loss:.6f} 漏计={len(verdict.never_counted_page_ids)}",
    ))

    verdict.checks = checks
    verdict.deliverable = all(c.passed for c in checks)
    return verdict
