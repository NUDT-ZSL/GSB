from __future__ import annotations

from decimal import Decimal
from typing import Any, Callable

from .model import LinkConfigVersion


class TokenBucket:
    """Decimal token bucket with segment-aware config version changes."""

    def __init__(self, configs: list[LinkConfigVersion]):
        if not configs:
            raise ValueError("at least one link config is required")
        self.configs = sorted(configs, key=lambda item: item.effective_at)
        self.config_index = 0
        self.config = self.configs[0]
        self.tokens: Decimal = self.config.burst_capacity
        self.last_at: Decimal = self.config.effective_at
        self.change_records: list[dict[str, Any]] = []

    def _refill(self, elapsed: Decimal) -> None:
        if elapsed <= 0:
            return
        accrued = self.config.token_refill_rate * elapsed
        if self.tokens < self.config.burst_capacity:
            self.tokens = min(self.config.burst_capacity, self.tokens + accrued)
        # A capacity decrease may leave preserved tokens above the new cap.
        # Those tokens are retained and consumed before refilling resumes.

    def roll_to(
        self,
        target: Decimal,
        on_change: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        if target < self.last_at:
            raise ValueError(f"token clock moved backwards: {target} < {self.last_at}")
        cursor = self.last_at
        while self.config_index + 1 < len(self.configs):
            next_config = self.configs[self.config_index + 1]
            boundary = next_config.effective_at
            if boundary > target:
                break
            if boundary > cursor:
                self._refill(boundary - cursor)
            old_config = self.config
            tokens_preserved = self.tokens
            self.config_index += 1
            self.config = next_config
            self.last_at = boundary
            cursor = boundary
            change = {
                "at": format(boundary, "f"),
                "old_config_version": old_config.config_version,
                "new_config_version": next_config.config_version,
                "tokens_preserved": format(tokens_preserved, "f"),
                "old_rate": format(old_config.token_refill_rate, "f"),
                "new_rate": format(next_config.token_refill_rate, "f"),
                "old_burst_capacity": format(old_config.burst_capacity, "f"),
                "new_burst_capacity": format(next_config.burst_capacity, "f"),
            }
            self.change_records.append(change)
            if on_change is not None:
                on_change(change)
        self._refill(target - cursor)
        self.last_at = target

    def affordable(self, cost: Decimal) -> bool:
        return self.tokens >= cost

    def consume(self, cost: Decimal) -> tuple[Decimal, Decimal]:
        if self.tokens < cost:
            raise RuntimeError(
                f"insufficient tokens: balance={self.tokens} cost={cost}"
            )
        before = self.tokens
        self.tokens = before - cost
        return before, self.tokens

    def time_to_afford(self, cost: Decimal) -> Decimal:
        if self.tokens >= cost:
            return Decimal("0")
        return (cost - self.tokens) / self.config.token_refill_rate

    def snapshot(self) -> dict[str, str]:
        return {
            "config_version": self.config.config_version,
            "at": format(self.last_at, "f"),
            "tokens": format(self.tokens, "f"),
            "rate": format(self.config.token_refill_rate, "f"),
            "burst_capacity": format(self.config.burst_capacity, "f"),
        }
