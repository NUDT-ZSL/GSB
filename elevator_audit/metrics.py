"""逐位置、逐序列、逐窗口边界的偏差度量。"""

from __future__ import annotations

from dataclasses import dataclass, field

import torch


def abs_errors(candidate: torch.Tensor, reference: torch.Tensor, valid: torch.Tensor):
    """有效位置上的绝对误差张量与逐序列最大值。"""
    err = (candidate - reference).abs()
    err = err.where(valid, torch.zeros_like(err))
    per_seq = err.amax(dim=1)
    return err, per_seq


def relative_errors(candidate: torch.Tensor, reference: torch.Tensor, valid: torch.Tensor,
                    eps: float = 1e-12):
    """有效位置上的相对误差：|a-b| / max(|ref|, eps)。"""
    denom = reference.abs().clamp_min(eps)
    rel = ((candidate - reference).abs() / denom)
    rel = rel.where(valid, torch.zeros_like(rel))
    return rel, rel.amax(dim=1)


def tensor_relative_error(candidate: torch.Tensor, reference: torch.Tensor,
                          eps: float = 1e-12) -> float:
    denom = reference.abs().clamp_min(eps)
    return float(((candidate - reference).abs() / denom).max().item())


def boundary_jump_errors(candidate: torch.Tensor, reference: torch.Tensor,
                         valid: torch.Tensor, boundaries: list[int]) -> dict[int, torch.Tensor]:
    """窗口边界相邻位置"台阶"误差。

    业务上的台阶跳变指窗口化推演在边界两侧的增量与参考增量不一致：
        jump_err(b) = |(ŷ_b - ŷ_{b-1}) - (y_b - y_{b-1})|
    只有 b-1、b 均为同一序列有效位置时才参与（跨序列填充边界跳过）。
    """
    out = {}
    for cut in boundaries:
        if cut <= 0 or cut >= valid.shape[1]:
            continue
        both_valid = valid[:, cut - 1] & valid[:, cut]
        if not bool(both_valid.any()):
            continue
        cand_jump = candidate[:, cut] - candidate[:, cut - 1]
        ref_jump = reference[:, cut] - reference[:, cut - 1]
        jump_err = (cand_jump - ref_jump).abs().unsqueeze(1)
        mask = both_valid.unsqueeze(1)
        out[cut] = jump_err.where(mask, torch.zeros_like(jump_err))
    return out


@dataclass
class Violation:
    seq_id: str
    boundary: int           # -1 表示非边界（全序列范围）问题
    dimension: str          # output / gradient
    metric: str             # abs / relative / jump / snapshot / isolation
    value: float
    tolerance: float
    position: int = -1
    param_name: str = ""

    def as_dict(self) -> dict:
        return {
            "seq_id": self.seq_id,
            "boundary": self.boundary,
            "dimension": self.dimension,
            "metric": self.metric,
            "value": self.value,
            "tolerance": self.tolerance,
            "position": self.position,
            "param_name": self.param_name,
        }


@dataclass
class SeqVerdict:
    seq_id: str
    length: int
    output_abs_max: float
    output_rel_max: float
    boundary_max: float
    violations: list = field(default_factory=list)

    @property
    def trusted(self) -> bool:
        return not self.violations

    def as_dict(self) -> dict:
        return {
            "seq_id": self.seq_id,
            "length": self.length,
            "output_abs_max": self.output_abs_max,
            "output_rel_max": self.output_rel_max,
            "boundary_jump_max": self.boundary_max,
            "trusted": self.trusted,
            "violations": [v.as_dict() for v in self.violations],
        }


def evaluate_outputs(candidate, reference, batch, boundaries, cfg) -> tuple[list[SeqVerdict], list[Violation]]:
    """对一组窗口化输出做完整的 r1/r2/边界跳变审计，逐序列给出结论。"""
    abs_err, per_seq_abs = abs_errors(candidate, reference, batch.valid)
    rel_err, per_seq_rel = relative_errors(candidate, reference, batch.valid)
    jumps = boundary_jump_errors(candidate, reference, batch.valid, boundaries)
    per_seq_jump = torch.zeros(batch.batch_size, dtype=torch.float64)
    jump_locus: dict[int, int] = {}
    for cut, jump_err in jumps.items():
        rows = jump_err.amax(dim=1)
        improved = rows > per_seq_jump
        for row in torch.nonzero(improved, as_tuple=False).flatten().tolist():
            jump_locus[row] = cut
        per_seq_jump = torch.maximum(per_seq_jump, rows)

    verdicts: list[SeqVerdict] = []
    violations: list[Violation] = []
    for row, seq_id in enumerate(batch.seq_ids):
        length = int(batch.lengths[row].item())
        row_violations: list[Violation] = []
        if length == 0:
            verdicts.append(SeqVerdict(seq_id, 0, 0.0, 0.0, 0.0, []))
            continue
        abs_max = float(per_seq_abs[row].item())
        rel_max = float(per_seq_rel[row].item())
        jump_max = float(per_seq_jump[row].item())
        if abs_max > cfg.r1_abs_tol:
            pos = int(abs_err[row].argmax().item())
            row_violations.append(Violation(
                seq_id, -1, "output", "abs", abs_max, cfg.r1_abs_tol, pos))
        if rel_max > cfg.r2_rel_tol:
            pos = int(rel_err[row].argmax().item())
            row_violations.append(Violation(
                seq_id, -1, "output", "relative", rel_max, cfg.r2_rel_tol, pos))
        if jump_max > cfg.r1_abs_tol:
            row_violations.append(Violation(
                seq_id, jump_locus.get(row, -1), "output", "jump",
                jump_max, cfg.r1_abs_tol))
        violations.extend(row_violations)
        verdicts.append(SeqVerdict(seq_id, length, abs_max, rel_max, jump_max, row_violations))
    return verdicts, violations


def evaluate_gradients(candidate_grads, reference_grads, batch, boundaries, cfg) -> list[Violation]:
    """梯度维度的 r2 审计；梯度是序列集合级量，违规挂到集合内全部非空序列。"""
    active_ids = [sid for sid, length in zip(batch.seq_ids, batch.lengths.tolist()) if length > 0]
    violations: list[Violation] = []
    for name, ref_grad in reference_grads.items():
        cand_grad = candidate_grads[name]
        rel = tensor_relative_error(cand_grad, ref_grad)
        if rel > cfg.r2_rel_tol:
            for seq_id in active_ids:
                violations.append(Violation(
                    seq_id, boundaries[-1] if boundaries else -1,
                    "gradient", "relative", rel, cfg.r2_rel_tol,
                    param_name=name))
    return violations
