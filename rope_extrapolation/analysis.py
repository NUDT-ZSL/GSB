"""Cross-configuration comparisons, factor decomposition, and recommendation."""

from __future__ import annotations

from typing import Any, Mapping

import numpy as np

from .config import RopeConfig
from .errors import RopeShortError
from .rope import assert_short_angles_exact, compute_rope_angles
from .training import TrainRunResult, detect_degradation_knee


def _band_ppl(run: TrainRunResult, band: str) -> float:
    return float(run.evaluation["by_length"][band]["perplexity"])


def _compact_ppl(run: TrainRunResult) -> dict[str, Any]:
    return {
        band: {
            "perplexity": float(record["perplexity"]),
            "sample_count": int(record["sample_count"]),
            "token_count": int(record["token_count"]),
        }
        for band, record in run.evaluation["by_length"].items()
    }


def _knee_for(run: TrainRunResult, threshold: float) -> dict[str, Any]:
    return detect_degradation_knee(
        {
            band: float(record["perplexity"])
            for band, record in run.evaluation["by_length"].items()
        },
        increase_threshold=threshold,
    )


def compare_configuration_runs(
    baseline: TrainRunResult,
    scale_only: TrainRunResult,
    steps_only: TrainRunResult,
    both: TrainRunResult,
    *,
    increase_threshold: float = 0.25,
    minimum_long_improvement: float = 0.01,
) -> dict[str, Any]:
    """Decompose long-band PPL change in a 2x2 scaling/steps experiment."""

    runs = {
        "baseline": baseline,
        "scale_only": scale_only,
        "steps_only": steps_only,
        "both": both,
    }
    long_ppl = {name: _band_ppl(run, "long") for name, run in runs.items()}
    base_long = long_ppl["baseline"]
    reductions = {
        name: float(base_long - value)
        for name, value in long_ppl.items()
        if name != "baseline"
    }

    scaling_at_base_steps = float(base_long - long_ppl["scale_only"])
    scaling_at_extended_steps = float(
        long_ppl["steps_only"] - long_ppl["both"]
    )
    steps_without_scaling = float(base_long - long_ppl["steps_only"])
    steps_with_scaling = float(long_ppl["scale_only"] - long_ppl["both"])
    average_scaling_effect = 0.5 * (
        scaling_at_base_steps + scaling_at_extended_steps
    )
    average_steps_effect = 0.5 * (
        steps_without_scaling + steps_with_scaling
    )
    total_reduction = float(base_long - long_ppl["both"])
    interaction = float(
        total_reduction - average_scaling_effect - average_steps_effect
    )

    knees = {
        name: _knee_for(run, increase_threshold) for name, run in runs.items()
    }
    sufficiency = {}
    required_long_ppl = float(base_long * (1.0 - minimum_long_improvement))
    for name, run in runs.items():
        knee = knees[name]["knee"]
        medium = _band_ppl(run, "medium")
        long = _band_ppl(run, "long")
        long_vs_medium = (long - medium) / medium if medium > 0 else float("inf")
        improvement_vs_baseline = (
            (base_long - long) / base_long if base_long > 0 else float("-inf")
        )
        sufficiency[name] = {
            "no_detected_knee": knee is None,
            "long_ppl_relative_to_medium": float(long_vs_medium),
            "threshold": float(increase_threshold),
            "long_ppl_relative_improvement_vs_baseline": float(
                improvement_vs_baseline
            ),
            "minimum_long_improvement": float(minimum_long_improvement),
            "meets_long_improvement": bool(long <= required_long_ppl),
            "length_degradation_eliminated": bool(
                knee is None
                and long_vs_medium <= increase_threshold
                and long <= required_long_ppl
            ),
        }

    return {
        "increase_threshold": float(increase_threshold),
        "minimum_long_improvement": float(minimum_long_improvement),
        "runs": {
            name: {
                "steps": int(run.steps),
                "final_loss": float(run.final_loss),
                "segment_ppl": _compact_ppl(run),
                "long_ppl": long_ppl[name],
                "knee": knees[name],
                "sufficiency": sufficiency[name],
            }
            for name, run in runs.items()
        },
        "long_ppl_reductions_from_baseline": reductions,
        "factor_decomposition": {
            "scaling_at_base_steps": scaling_at_base_steps,
            "scaling_at_extended_steps": scaling_at_extended_steps,
            "average_scaling_main_effect": float(average_scaling_effect),
            "steps_without_scaling": steps_without_scaling,
            "steps_with_scaling": steps_with_scaling,
            "average_steps_main_effect": float(average_steps_effect),
            "total_reduction_both": total_reduction,
            "interaction": interaction,
            "convention": (
                "positive values are long-band perplexity reductions; "
                "interaction = total - average_scaling - average_steps"
            ),
        },
        "single_factor_sufficient_to_eliminate_degradation": {
            "scaling_only": bool(
                sufficiency["scale_only"]["length_degradation_eliminated"]
            ),
            "steps_only": bool(
                sufficiency["steps_only"]["length_degradation_eliminated"]
            ),
            "both": bool(
                sufficiency["both"]["length_degradation_eliminated"]
            ),
        },
    }


def short_preservation_check(
    *,
    candidate_name: str,
    candidate_run: TrainRunResult,
    baseline_run: TrainRunResult,
    config: RopeConfig,
    short_ppl_tolerance: float = 1e-3,
    raise_on_failure: bool = False,
) -> dict[str, Any]:
    """Verify short PPL and bit-exact short-position angles for a candidate."""

    exact = assert_short_angles_exact(
        config,
        int(config_layer_count(candidate_run.model)),
        int(candidate_run.model.config.n_heads),
    )
    baseline_angles = compute_rope_angles(
        config,
        int(candidate_run.model.config.n_layers),
        int(candidate_run.model.config.n_heads),
        mode="baseline",
    )
    candidate_angles = compute_rope_angles(
        config,
        int(candidate_run.model.config.n_layers),
        int(candidate_run.model.config.n_heads),
        mode="scaled",
    )
    train_length = int(config.original_train_length)
    model_angle_exact = bool(
        np.array_equal(
            baseline_angles[:, :, :train_length, :],
            candidate_angles[:, :, :train_length, :],
        )
    )
    candidate_short = _band_ppl(candidate_run, "short")
    baseline_short = _band_ppl(baseline_run, "short")
    relative_change = (
        (candidate_short - baseline_short) / baseline_short
        if baseline_short > 0
        else float("inf")
    )
    allowed_short_ppl = float(baseline_short) * (1.0 + float(short_ppl_tolerance))
    short_ok = bool(candidate_short <= allowed_short_ppl + 1e-12)
    result = {
        "candidate": candidate_name,
        "short_ppl": float(candidate_short),
        "baseline_short_ppl": float(baseline_short),
        "relative_change": float(relative_change),
        "short_ppl_tolerance": float(short_ppl_tolerance),
        "tolerance_kind": "relative",
        "allowed_short_ppl": allowed_short_ppl,
        "short_ppl_not_higher": short_ok,
        "short_position_angles_bit_exact": model_angle_exact,
        "short_angle_check": exact,
        "ok": bool(short_ok and model_angle_exact and exact["ok"]),
    }
    if not result["ok"]:
        message = (
            f"candidate {candidate_name} short perplexity changed from "
            f"{baseline_short:.6g} to {candidate_short:.6g}; "
            "configuration rejected"
        )
        result.update(
            {
                "code": "E_ROPE_SHORT",
                "field": "short_ppl",
                "message": message,
            }
        )
        if raise_on_failure:
            raise RopeShortError("short_ppl", message)
    return result


def config_layer_count(model: Any) -> int:
    return int(model.config.n_layers)


def select_recommendation(
    *,
    baseline: TrainRunResult,
    scale_only: TrainRunResult,
    steps_only: TrainRunResult,
    both: TrainRunResult,
    scaling_config: RopeConfig,
    increase_threshold: float = 0.25,
    minimum_long_improvement: float = 0.01,
) -> dict[str, Any]:
    """Select a short-preserving scaling candidate with the best long PPL.

    ``scale_only`` is controlled by the baseline at the same step count.
    ``both`` is controlled by ``steps_only`` so training duration is held
    constant when judging the incremental effect of scaling.
    """

    controls = {
        "scale_only": baseline,
        "both": steps_only,
    }
    candidates = {
        "scale_only": scale_only,
        "both": both,
    }
    checks: dict[str, Any] = {}
    eligible: list[tuple[str, float]] = []
    for name, run in candidates.items():
        check = short_preservation_check(
            candidate_name=name,
            candidate_run=run,
            baseline_run=controls[name],
            config=scaling_config,
        )
        control = controls[name]
        long_improvement = _band_ppl(control, "long") - _band_ppl(run, "long")
        knee = _knee_for(run, increase_threshold)
        check.update(
            {
                "control": controls[name].run_name,
                "control_long_ppl": _band_ppl(control, "long"),
                "candidate_long_ppl": _band_ppl(run, "long"),
                "long_ppl_improvement": float(long_improvement),
                "long_knee": knee["knee"],
            }
        )
        checks[name] = check
        if check["ok"]:
            eligible.append((name, _band_ppl(run, "long")))

    if not eligible:
        return {
            "ok": False,
            "code": "E_ROPE_SHORT",
            "field": "short_ppl",
            "message": "all scaling candidates increased short-context perplexity",
            "candidate_checks": checks,
            "recommended": None,
            "enable_extrapolation": False,
        }

    # Prefer the conservative same-step candidate when long PPL is within 1%.
    eligible.sort(key=lambda item: item[1])
    selected_name, selected_long = eligible[0]
    if "scale_only" in dict(eligible) and scale_only.evaluation["by_length"]["long"]["perplexity"] <= selected_long * 1.01:
        selected_name = "scale_only"
    selected_run = candidates[selected_name]
    selected_check = checks[selected_name]
    control = controls[selected_name]
    selected_improvement = (
        (
            _band_ppl(control, "long")
            - _band_ppl(selected_run, "long")
        )
        / _band_ppl(control, "long")
        if _band_ppl(control, "long") > 0
        else float("-inf")
    )
    enabled = bool(
        selected_improvement >= float(minimum_long_improvement)
        and selected_check["ok"]
    )
    return {
        "ok": True,
        "code": None,
        "field": None,
        "message": "recommended scaling candidate preserves short-context quality",
        "recommended": {
            "run_name": selected_name,
            "scaling_factor": float(scaling_config.scaling_factor),
            "scaled_base": float(scaling_config.as_dict()["scaled_base"]),
            "target_context_length": int(scaling_config.target_context_length),
            "channel_group_size": int(scaling_config.channel_group_size),
            "protected_group_count": int(scaling_config.protected_group_count),
            "long_ppl": float(_band_ppl(selected_run, "long")),
            "control_long_ppl": float(_band_ppl(control, "long")),
            "relative_long_ppl_improvement": float(selected_improvement),
            "minimum_long_improvement": float(minimum_long_improvement),
        },
        "enable_extrapolation": enabled,
        "candidate_checks": checks,
    }
