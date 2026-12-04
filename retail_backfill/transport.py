"""Deterministic local transport/replay oracle used by the execution kernel."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .errors import E_DIGEST_MISMATCH, E_SHARD_TRANSFER_MISSING
from .model import FaultRule, sha256_hex


OUTCOME_REPAIRED = "REPAIRED"
OUTCOME_DIGEST_MISMATCH = "DIGEST_MISMATCH"
OUTCOME_MISSING = "MISSING"


@dataclass(frozen=True)
class TransferResult:
    outcome: str
    observed_digest: str | None
    detail: str
    error_code: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "outcome": self.outcome,
            "observed_digest": self.observed_digest,
            "detail": self.detail,
            "error_code": self.error_code,
        }


class TransportOracle:
    """Replays fixed-seed fault rules.

    With no rule for ``(shard_id, attempt)`` the simulated receiver returns the
    source digest.  This keeps the kernel deterministic and makes digest
    comparison an explicit part of every batch.
    """

    def __init__(self, rules: list[FaultRule]) -> None:
        self.rules = {(rule.shard_id, rule.attempt): rule for rule in rules}

    def receive(self, shard: dict[str, Any], attempt: int) -> TransferResult:
        shard_id = str(shard["shard_id"])
        expected = str(shard["expected_digest"])
        rule = self.rules.get((shard_id, attempt))

        if rule is not None and rule.outcome == "missing":
            return TransferResult(
                OUTCOME_MISSING,
                None,
                f"固定故障序列：第 {attempt} 次回填后目标终端缺少分片 {shard_id}",
                E_SHARD_TRANSFER_MISSING,
            )

        if rule is not None and rule.outcome == "digest_mismatch":
            observed = rule.observed_digest or sha256_hex(f"corrupt|{shard_id}|{attempt}")
            if observed != expected:
                return TransferResult(
                    OUTCOME_DIGEST_MISMATCH,
                    observed,
                    f"固定故障序列：第 {attempt} 次回填摘要不一致 {shard_id}",
                    E_DIGEST_MISMATCH,
                )

        observed = expected
        if observed != expected:
            return TransferResult(
                OUTCOME_DIGEST_MISMATCH,
                observed,
                f"接收摘要与源站期望摘要不一致 {shard_id}",
                E_DIGEST_MISMATCH,
            )
        return TransferResult(
            OUTCOME_REPAIRED,
            observed,
            f"第 {attempt} 次回填完成且 SHA-256 摘要核对一致 {shard_id}",
        )
