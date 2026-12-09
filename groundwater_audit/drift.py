"""Low-count change-point localization with conservative false-positive control."""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from .stats import binomial_log_likelihood, split_counts, two_segment_log_likelihood


DEFAULT_GAIN_THRESHOLD = 8.0
DEFAULT_MIN_EFFECT = 0.008
DEFAULT_GLOBAL_GAIN_THRESHOLD = 12.0


@dataclass
class ChangeResult:
    detected: bool
    point_index: int | None = None
    start_index: int | None = None
    end_index: int | None = None
    pre_rate: float | None = None
    post_rate: float | None = None
    effect: float | None = None
    likelihood_gain: float | None = None
    method: str = "none"
    evidence: str = "stable_or_insufficient"
    candidates: list[int] = field(default_factory=list)

    def to_dict(
        self, quarter_order: list[str], *, interval_width_quarters: int = 0
    ) -> dict:
        if not self.detected or self.point_index is None:
            return {
                "detected": False,
                "interval_start": None,
                "interval_end": None,
                "start_quarter": None,
                "end_quarter": None,
                "pre_rate": self.pre_rate,
                "post_rate": self.post_rate,
                "effect": self.effect,
                "likelihood_gain": self.likelihood_gain,
                "method": self.method,
                "evidence": self.evidence,
            }
        low = max(0, self.point_index - interval_width_quarters)
        high = min(len(quarter_order) - 1, self.point_index + interval_width_quarters)
        return {
            "detected": True,
            "interval_start": int(low),
            "interval_end": int(high),
            "start_quarter": quarter_order[low],
            "end_quarter": quarter_order[high],
            "change_quarter": quarter_order[self.point_index],
            "pre_rate": self.pre_rate,
            "post_rate": self.post_rate,
            "effect": self.effect,
            "likelihood_gain": self.likelihood_gain,
            "method": self.method,
            "evidence": self.evidence,
        }


def _best_upward_split(
    y: np.ndarray,
    n: np.ndarray,
    *,
    min_effect: float,
    gain_threshold: float,
    min_pre: int = 3,
    min_post: int = 1,
) -> tuple[int | None, float, float, float]:
    total = len(y)
    if total < min_pre + min_post:
        return None, -math.inf, 0.0, 0.0
    null_ll = binomial_log_likelihood(float(y.sum()), float(n.sum()))
    best_index: int | None = None
    best_gain = -math.inf
    best_pre = 0.0
    best_post = 0.0

    for index in range(min_pre, total - min_post + 1):
        pre_y, pre_n, post_y, post_n = split_counts(y, n, index)
        if pre_n <= 0 or post_n <= 0:
            continue
        pre_rate = pre_y / pre_n
        post_rate = post_y / post_n
        effect = post_rate - pre_rate
        if effect < min_effect:
            continue
        gain = 2.0 * (
            two_segment_log_likelihood(y, n, index) - null_ll
        )
        if gain >= gain_threshold and gain > best_gain:
            best_index = index
            best_gain = gain
            best_pre = pre_rate
            best_post = post_rate
    return best_index, best_gain, best_pre, best_post


def detect_upward_change(
    y: np.ndarray,
    n: np.ndarray,
    *,
    min_effect: float = DEFAULT_MIN_EFFECT,
    gain_threshold: float = DEFAULT_GAIN_THRESHOLD,
    global_index: int | None = None,
    global_gain: float | None = None,
) -> ChangeResult:
    """Find one persistent upward step.

    The method intentionally ignores downward steps because the operational
    warning decision concerns deterioration.  A downward fluctuation in a
    stable low-count stratum therefore cannot become a false warning.
    """

    y = np.asarray(y, dtype=float)
    n = np.asarray(n, dtype=float)
    if len(y) < 4 or np.sum(y) < 3:
        return ChangeResult(
            detected=False,
            evidence="insufficient_events_for_drift",
        )

    index, gain, pre_rate, post_rate = _best_upward_split(
        y,
        n,
        min_effect=min_effect,
        gain_threshold=gain_threshold,
    )
    if index is not None:
        total = len(y)
        candidates = []
        null_ll = binomial_log_likelihood(float(y.sum()), float(n.sum()))
        for candidate in range(3, total):
            candidate_gain = 2.0 * (
                two_segment_log_likelihood(y, n, candidate) - null_ll
            )
            if candidate_gain >= max(0.0, gain - 2.0):
                candidates.append(candidate)
        return ChangeResult(
            detected=True,
            point_index=index,
            start_index=index,
            end_index=index,
            pre_rate=pre_rate,
            post_rate=post_rate,
            effect=post_rate - pre_rate,
            likelihood_gain=gain,
            method="stratum_local",
            evidence="upward_step_local",
            candidates=candidates,
        )

    # If the network has a well-localized change, borrow only the quarter, not
    # the layer-specific rate.  The stratum still has to show a material upward
    # effect on its own.
    if global_index is not None and 0 < global_index < len(y):
        pre_y, pre_n, post_y, post_n = split_counts(y, n, global_index)
        if pre_n > 0 and post_n > 0:
            pre_rate = pre_y / pre_n
            post_rate = post_y / post_n
            effect = post_rate - pre_rate
            if effect >= max(min_effect, 0.010):
                borrowed_gain = 2.0 * (
                    two_segment_log_likelihood(y, n, global_index)
                    - binomial_log_likelihood(float(y.sum()), float(n.sum()))
                )
                if borrowed_gain >= 3.0:
                    return ChangeResult(
                        detected=True,
                        point_index=global_index,
                        start_index=global_index,
                        end_index=global_index,
                        pre_rate=pre_rate,
                        post_rate=post_rate,
                        effect=effect,
                        likelihood_gain=borrowed_gain,
                        method="network_quarter_borrowed",
                        evidence="upward_step_borrowed_quarter",
                        candidates=[global_index],
                    )

    return ChangeResult(detected=False, evidence="no_material_upward_step")


def detect_network_change(
    y_by_stratum: np.ndarray,
    n_by_stratum: np.ndarray,
    *,
    min_effect: float = DEFAULT_MIN_EFFECT,
    gain_threshold: float = DEFAULT_GLOBAL_GAIN_THRESHOLD,
) -> tuple[int | None, float | None]:
    """Detect a shared upward change using pooled sampled wells."""

    y = np.asarray(y_by_stratum, dtype=float)
    n = np.asarray(n_by_stratum, dtype=float)
    if y.ndim != 2 or y.shape[0] < 1:
        return None, None
    network_y = np.sum(y, axis=0)
    # Approximate the effective quarterly sample by the mean stratum sample
    # size repeated over quarters.  This preserves the total count scale without
    # pretending cross-stratum observations are independent Bernoulli trials
    # with an unweighted common p.
    network_n = np.full(y.shape[1], np.mean(np.sum(n, axis=1)), dtype=float)
    if float(network_y.sum()) < 10:
        return None, None
    index, gain, _, _ = _best_upward_split(
        network_y,
        network_n,
        min_effect=min_effect,
        gain_threshold=gain_threshold,
        min_pre=3,
        min_post=1,
    )
    if index is None:
        return None, None
    return index, float(gain)


def count_false_positive_quarters(
    drift_by_stratum: dict[str, dict],
    true_change_by_stratum: dict[str, str],
    quarter_order: list[str],
) -> dict:
    total_stable_quarters = 0
    false_quarters = 0
    false_layers: list[str] = []
    for stratum, drift in drift_by_stratum.items():
        if stratum in true_change_by_stratum:
            total_stable_quarters += 0
            continue
        total_stable_quarters += len(quarter_order)
        if drift.get("detected"):
            start = drift.get("interval_start")
            end = drift.get("interval_end")
            if start is not None and end is not None:
                count = max(0, int(end) - int(start) + 1)
                false_quarters += count
                false_layers.append(stratum)
    rate = (
        false_quarters / float(total_stable_quarters)
        if total_stable_quarters > 0
        else 0.0
    )
    return {
        "false_positive_quarters": int(false_quarters),
        "stable_quarters_total": int(total_stable_quarters),
        "false_positive_rate": float(rate),
        "false_positive_layers": false_layers,
        "limit": 0.10,
        "pass": bool(rate <= 0.10),
    }

