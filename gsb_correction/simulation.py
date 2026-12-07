"""Deterministic draft/target distribution simulator."""

from __future__ import annotations

from typing import Any

import numpy as np

from .deterministic import stable_index, stable_unit
from .generator import derive_truth_tokens


class DeterministicModels:
    def __init__(self, models: dict[str, Any], vocabulary: list[str] | tuple[str, ...]):
        self.models = models
        self.vocabulary = list(vocabulary)
        if len(self.vocabulary) < 3:
            raise ValueError("simulator vocabulary must contain at least three tokens")
        self.seed = int(models.get("seed", 0))
        self.index_of = {token: index for index, token in enumerate(self.vocabulary)}

    def target_tokens(self, page_id: str, source_tokens: list[str]) -> list[str]:
        return derive_truth_tokens(self.seed, page_id, source_tokens, self.vocabulary)

    def _mode(
        self,
        page_id: str,
        position: int,
        round_index: int,
        draft_version: str,
        target_version: str,
    ) -> str:
        roll = stable_unit(
            self.seed,
            page_id,
            "acceptance-mode",
            position,
            round_index,
            draft_version,
            target_version,
        )
        if roll < 0.42:
            return "exact"
        if roll < 0.65:
            return "near"
        return "far"

    def _second_index(self, page_id: str, position: int, truth_index: int) -> int:
        offset = 1 + stable_index(
            len(self.vocabulary) - 1, self.seed, page_id, "second", position
        )
        return (truth_index + offset) % len(self.vocabulary)

    def _base_distribution(self, truth_index: int, second_index: int) -> np.ndarray:
        count = len(self.vocabulary)
        result = np.zeros(count, dtype=np.float64)
        truth_mass = 0.62
        second_mass = 0.13
        result[truth_index] = truth_mass
        result[second_index] += second_mass
        remaining = 1.0 - truth_mass - second_mass
        remaining_count = count - 1
        for index in range(count):
            if index != truth_index:
                result[index] += remaining / remaining_count
        return result / np.sum(result)

    def _distractor_index(
        self, page_id: str, position: int, round_index: int, truth_index: int
    ) -> int:
        offset = 1 + stable_index(
            len(self.vocabulary) - 1,
            self.seed,
            page_id,
            "distractor",
            position,
            round_index,
        )
        return (truth_index + offset) % len(self.vocabulary)

    def draft(
        self,
        page_id: str,
        target_token: str,
        position: int,
        round_index: int,
        draft_version: str,
        target_version: str,
    ) -> tuple[np.ndarray, str]:
        truth_index = self.index_of[target_token]
        second_index = self._second_index(page_id, position, truth_index)
        mode = self._mode(page_id, position, round_index, draft_version, target_version)
        if mode == "far":
            distractor = self._distractor_index(page_id, position, round_index, truth_index)
            distribution = self._base_distribution(distractor, truth_index)
            candidate_index = distractor
        else:
            distribution = self._base_distribution(truth_index, second_index)
            candidate_index = truth_index
        return distribution, self.vocabulary[candidate_index]

    def target(
        self,
        page_id: str,
        target_token: str,
        position: int,
        round_index: int,
        draft_version: str,
        target_version: str,
    ) -> np.ndarray:
        truth_index = self.index_of[target_token]
        second_index = self._second_index(page_id, position, truth_index)
        mode = self._mode(page_id, position, round_index, draft_version, target_version)
        base = self._base_distribution(truth_index, second_index)
        if mode == "exact":
            return base
        if mode == "near":
            shifted = base.copy()
            delta = 0.04
            shifted[truth_index] -= delta
            shifted[second_index] += delta
            return shifted / np.sum(shifted)
        distractor = self._distractor_index(page_id, position, round_index, truth_index)
        return self._base_distribution(truth_index, distractor)

