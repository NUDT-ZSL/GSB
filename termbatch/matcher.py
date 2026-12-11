"""Fixed-weight additive term matcher.

For a request with effective fragments ``f_0 ... f_{n-1}`` the matcher emits

    logit_l = bias_l + (1/n) * sum_i weight_i * score_table[f_i, l]

using a fixed, pre-computed fragment-by-label table.  The mean normalization is
part of the matcher contract and is applied identically to the full single
reference and to every narrow microbatch.  Padding is never part of ``n`` and
therefore contributes exactly zero.
"""

from __future__ import annotations

from typing import Tuple

import numpy as np

from .schema import MatcherParams


def softmax(logits: np.ndarray) -> np.ndarray:
    logits = np.asarray(logits, dtype=np.float64)
    if logits.size == 0:
        return logits.copy()
    shifted = logits - np.max(logits, axis=-1, keepdims=True)
    exp = np.exp(shifted)
    return exp / np.sum(exp, axis=-1, keepdims=True)


class Matcher:
    def __init__(self, params: MatcherParams):
        self.params = params
        self.table = np.ascontiguousarray(params.score_table, dtype=np.float64)
        self.bias = np.ascontiguousarray(params.bias, dtype=np.float64)
        self.n_labels = int(self.table.shape[1])
        self.vocab_size = int(self.table.shape[0])

    def validate_fragment_ids(self, ids: np.ndarray, *, line_by_offset=None) -> None:
        if ids.size == 0:
            return
        bad = np.flatnonzero((ids < 0) | (ids >= self.vocab_size))
        if bad.size:
            offset = int(bad[0])
            line = None if line_by_offset is None else line_by_offset(offset)
            from .errors import BatchInputError

            raise BatchInputError(
                f"effective fragment id {int(ids[offset])} outside matcher vocabulary "
                f"[0,{self.vocab_size})",
                line=line,
                field="fragments",
            )

    def score_padded(
        self,
        ids_pad: np.ndarray,
        weights_pad: np.ndarray,
        counts: np.ndarray,
    ) -> Tuple[np.ndarray, np.ndarray]:
        """Score a padded microbatch.

        ``ids_pad`` and ``weights_pad`` have shape ``[B, P]`` with a *fixed* P
        for every microbatch in a run.  Comparing fixed-shape reductions makes
        the result independent of microbatch width and request ordering.
        """
        ids_pad = np.asarray(ids_pad, dtype=np.int64)
        weights_pad = np.asarray(weights_pad, dtype=np.float64)
        counts = np.asarray(counts, dtype=np.float64)
        contributions = self.table[ids_pad] * weights_pad[:, :, None]
        raw = np.sum(contributions, axis=1, dtype=np.float64)
        denominator = self.params.normalize_denominator(counts)
        logits = raw / denominator[:, None] + self.bias[None, :]
        if self.params.temperature != 1.0:
            logits = logits / float(self.params.temperature)
        return logits, contributions

    def segment_contributions(self, ids: np.ndarray, length: int) -> np.ndarray:
        """Return exact per-effective-fragment contributions to every logit."""
        ids = np.asarray(ids, dtype=np.int64)
        weights = self.params.weights_for(length)
        denominator = self.params.normalize_denominator(np.asarray([length], dtype=np.float64))[0]
        values = self.table[ids] * weights[:, None]
        if denominator != 1.0:
            values = values / denominator
        return values

    def score_single(self, ids: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
        """Straightforward full single-request path used by the reference."""
        ids = np.asarray(ids, dtype=np.int64)
        length = int(ids.size)
        if length == 0:
            zeros = np.zeros(self.n_labels, dtype=np.float64)
            return zeros, np.zeros((0, self.n_labels), dtype=np.float64)
        contrib = self.segment_contributions(ids, length)
        logits = contrib.sum(axis=0, dtype=np.float64) + self.bias
        if self.params.temperature != 1.0:
            logits = logits / float(self.params.temperature)
        return logits, contrib

