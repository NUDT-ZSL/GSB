"""Deterministic per-shard parameter / optimizer state and update dynamics.

The kernel does not train a real vision model; it reproduces the exact
state-update semantics that matter for the orchestration acceptance:

* parameter slices are materialized as deterministic float lists,
* gradients are deterministic functions of ``(shard_id, canonical mb_index)``
  so recomputing a closure replays byte-identical accumulated gradients,
* Adam keeps momentum ``m`` and variance ``v`` per element (the two optimizer
  state components the task requires to survive node recycling).

Two executions over the same plan (uninterrupted vs preempted+recovered)
therefore reach identical per-shard state, which the alignment report checks.
"""

from __future__ import annotations

import math
from typing import Any

from .util import data_hash, det_rng


class ShardState:
    def __init__(self, shard: dict[str, Any]):
        self.shard_id = shard["shard_id"]
        self.param_name = shard["param_name"]
        self.tp_rank = int(shard["tp_rank"])
        self.dp_rank = int(shard["dp_rank"])
        self.owner_node = shard["owner_node"]
        width = int(shard["slice_elems"])
        init_rng = det_rng("theta-init-v1", self.shard_id)
        self.theta: list[float] = [init_rng.uniform(-0.05, 0.05) for _ in range(width)]
        self.momentum: list[float] = [0.0] * width
        self.variance: list[float] = [0.0] * width
        self.grad_acc: list[float] = [0.0] * width
        self.opt_step = 0
        self.mb_done_in_open = 0

    def gradient_for(self, mb_index: int) -> list[float]:
        grad_rng = det_rng("grad-v1", self.shard_id, int(mb_index))
        return [grad_rng.uniform(-0.08, 0.08) for _ in range(len(self.theta))]

    def accumulate(self, grads: list[float]) -> None:
        for index, value in enumerate(grads):
            self.grad_acc[index] += value
        self.mb_done_in_open += 1

    def reset_accumulator(self) -> None:
        self.grad_acc = [0.0] * len(self.theta)
        self.mb_done_in_open = 0

    def adam_commit(self, accumulation_steps: int, opt_cfg: dict[str, Any]) -> None:
        lr = float(opt_cfg.get("lr", 0.01))
        beta1 = float(opt_cfg.get("beta1", 0.9))
        beta2 = float(opt_cfg.get("beta2", 0.999))
        eps = float(opt_cfg.get("eps", 1e-8))
        step = self.opt_step + 1
        inv_acc = 1.0 / float(accumulation_steps)
        bias1 = 1.0 - beta1 ** step
        bias2 = 1.0 - beta2 ** step
        for index in range(len(self.theta)):
            grad = self.grad_acc[index] * inv_acc
            m_new = beta1 * self.momentum[index] + (1.0 - beta1) * grad
            v_new = beta2 * self.variance[index] + (1.0 - beta2) * grad * grad
            m_hat = m_new / bias1
            v_hat = v_new / bias2
            self.theta[index] -= lr * m_hat / (math.sqrt(v_hat) + eps)
            self.momentum[index] = m_new
            self.variance[index] = v_new
        self.opt_step = step
        self.reset_accumulator()

    def fingerprint(self) -> dict[str, Any]:
        return {
            "shard_id": self.shard_id,
            "owner_node": self.owner_node,
            "opt_step": self.opt_step,
            "theta_hash": data_hash(self.theta),
            "momentum_hash": data_hash(self.momentum),
            "variance_hash": data_hash(self.variance),
            "theta_max_abs": max((abs(v) for v in self.theta), default=0.0),
        }

    def state_blob(self) -> dict[str, Any]:
        return {
            "opt_step": self.opt_step,
            "theta": self.theta,
            "momentum_m": self.momentum,
            "variance_v": self.variance,
        }

    @classmethod
    def from_checkpoint(cls, payload: dict[str, Any]) -> "ShardState":
        """Rebuild a state from a checkpoint; accumulator starts empty.

        The caller must replay the recompute closure to reconstruct the lost
        gradient accumulator before the next optimizer commit.
        """
        shard_stub = {
            "shard_id": payload["shard_id"],
            "param_name": payload["param_name"],
            "tp_rank": payload["tp_rank"],
            "dp_rank": payload["dp_rank"],
            "owner_node": payload["owner_node_at_save"],
            "slice_elems": len(payload["state"]["theta"]),
        }
        state = cls(shard_stub)
        blob = payload["state"]
        state.theta = list(blob["theta"])
        state.momentum = list(blob["momentum_m"])
        state.variance = list(blob["variance_v"])
        state.opt_step = int(blob["opt_step"])
        state.reset_accumulator()
        return state


def compare_states(lhs: dict[str, ShardState], rhs: dict[str, ShardState]) -> dict[str, Any]:
    """Field-by-field comparison of two shard-state maps."""
    rows: list[dict[str, Any]] = []
    mismatch = 0
    max_diff = 0.0
    for shard_id in sorted(set(lhs) | set(rhs)):
        if shard_id not in lhs or shard_id not in rhs:
            mismatch += 1
            rows.append({"shard_id": shard_id, "aligned": False,
                         "reason": "missing in one trajectory"})
            continue
        a = lhs[shard_id]
        b = rhs[shard_id]
        shard_max = 0.0
        for vec_a, vec_b in ((a.theta, b.theta), (a.momentum, b.momentum),
                             (a.variance, b.variance)):
            for x, y in zip(vec_a, vec_b):
                shard_max = max(shard_max, abs(x - y))
        step_ok = a.opt_step == b.opt_step
        aligned = shard_max <= 1e-12 and step_ok
        if not aligned:
            mismatch += 1
        max_diff = max(max_diff, shard_max)
        rows.append({
            "shard_id": shard_id,
            "aligned": aligned,
            "opt_step_resumed": a.opt_step,
            "opt_step_ideal": b.opt_step,
            "max_abs_value_diff": shard_max,
            "theta_hash_resumed": a.fingerprint()["theta_hash"],
            "theta_hash_ideal": b.fingerprint()["theta_hash"],
        })
    return {
        "compared_shards": len(rows),
        "mismatch_shard_count": mismatch,
        "max_abs_value_diff": max_diff,
        "aligned": mismatch == 0 and max_diff <= 1e-12,
        "per_shard": rows,
    }
