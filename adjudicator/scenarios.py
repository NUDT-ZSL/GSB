"""Named acceptance scenarios; each writes a run result, ledger and scores."""

from __future__ import annotations

import statistics
from pathlib import Path
from typing import Any

import torch

from .config import (ARRIVAL_TIME_RATIO_LIMIT, COVERAGE_COMBOS,
                     MASTER_SEED, PAD_TIME_RATIO_LIMIT, SCORER_SEED,
                     TIMING_HEAVY_TAGS, TIMING_STRAIGHT_TAGS,
                     grade_from_score)
from .dataset import load_clips, load_snapshot, order_clips
from .engine import PipelineConfig, SpikePlan, run_pipeline
from .io_utils import write_csv, write_json
from .model import init_scorer
from .resources import resource_snapshot
from .scaler import LossScaler


NORMAL_SCALER_KWARGS = dict(init_scale=256.0, growth_factor=2.0,
                            backoff_factor=0.5, growth_interval=16,
                            scale_max=2048.0)
INJECTION_SCALER_KWARGS = dict(init_scale=16.0, growth_factor=2.0,
                                backoff_factor=0.5, growth_interval=4,
                                scale_max=256.0)

MATRIX_CONFIGS = [(1, 2), (1, 4), (2, 2), (2, 4), (4, 2), (4, 4)]
COVERAGE_CONFIGS = [(1, 3), (2, 3), (1, 5), (2, 5)]


def normal_scaler() -> LossScaler:
    return LossScaler(**NORMAL_SCALER_KWARGS)


def _prepare_main(data_dir: Path, limit: int | None):
    data_dir = Path(data_dir)
    clips_full = load_clips(data_dir / "clips.jsonl")
    snapshot = load_snapshot(data_dir / "arrival_snapshot.json", clips_full)
    clips = clips_full[:limit] if limit else clips_full
    return clips_full, clips, snapshot


def _write_result(out_dir: Path, result: dict, *, scores_csv: str = "scores.csv",
                  determinism: bool = False) -> dict:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    summary = {k: v for k, v in result.items()
               if k not in ("records", "scores_certified", "scores_batched")}
    write_json(out_dir / "run_result.json", summary)
    if scores_csv and result.get("scores"):
        write_csv(out_dir / scores_csv, result["scores"],
                  ["clip_id", "student_id", "class_id", "score", "grade"])
    if determinism:
        fields = {
            "component": "speech-clip-adjudicator",
            "scenario": result["run_id"],
            "seed": result["config"]["seed"],
            "config": result["config"],
            "clip_order": [row["clip_id"] for row in result["scores"]],
            "scores": [[row["clip_id"], row["score"]] for row in result["scores"]],
            "grad_dev_list": result["grad_dev_list"],
            "scale_sequence": result["scale_sequence"],
            "skip_windows": result["skip_windows"],
            "update_count": result["update_count"],
        }
        write_json(out_dir / "determinism_fields.json", fields)
    return summary


def run_matrix(data_dir: str | Path, out_dir: str | Path, seed: int = MASTER_SEED,
               limit: int | None = None) -> dict:
    data_dir, out_dir = Path(data_dir), Path(out_dir)
    _clips_full, clips, snapshot = _prepare_main(data_dir, limit)
    ordered = clips if limit else order_clips(clips, snapshot["order"])
    out_dir.mkdir(parents=True, exist_ok=True)
    score_model = init_scorer(SCORER_SEED)

    config_summaries: list[dict] = []
    long_rows: list[dict] = []
    for B, W in MATRIX_CONFIGS:
        name = f"B{B}_W{W}"
        ledger_path = out_dir / f"ledger_{name}.jsonl"
        if ledger_path.exists():
            ledger_path.unlink()
        cfg = PipelineConfig(
            run_id=f"matrix_{name}", clips=ordered, microbatch=B, accum_window=W,
            seed=seed, arrival_scheme="snapshot", step_order="canonical",
            reduction_order="sequence", scaler=normal_scaler(),
            ledger_path=ledger_path, score_model=score_model)
        result = run_pipeline(cfg)
        cert = result["scores_certified"]
        batched = result["scores_batched"]
        max_vs_cert = 0.0
        for row in result["scores"]:
            cid = row["clip_id"]
            bscore = batched.get(cid)
            diff = abs(bscore - row["score"]) if bscore is not None else None
            if diff is not None:
                max_vs_cert = max(max_vs_cert, diff)
            long_rows.append({
                "config": name, "microbatch": B, "accum_window": W,
                "clip_id": cid, "class_id": row["class_id"],
                "student_id": row["student_id"],
                "score_certified": row["score"],
                "grade_certified": grade_from_score(row["score"]),
                "score_batched": bscore,
                "abs_diff_batched": diff,
            })
        cfg_summary = {
            "name": name, "microbatch": B, "accum_window": W,
            "window_clip_capacity": B * W,
            "window_count": result["window_count"],
            "update_count": result["update_count"],
            "scale_sequence_len": len(result["scale_sequence"]),
            "scale_sequence": result["scale_sequence"],
            "overflow_windows": result["overflow_windows"],
            "skip_windows": result["skip_windows"],
            "skip_ratio": len(result["skip_windows"]) / max(result["window_count"], 1),
            "grad_max_rel_dev": result["grad_max_rel_dev"],
            "grad_violation_count": result["grad_violation_count"],
            "batched_max_abs_diff_vs_certified": result["batched_max_abs_diff"],
            "batched_mismatch_count": result["batched_mismatch_count"],
            "ownership_mismatch_count": result["ownership_mismatch_count"],
            "ledger": f"ledger_{name}.jsonl",
            "elapsed_seconds": result["elapsed_seconds"],
        }
        config_summaries.append(cfg_summary)

    write_csv(out_dir / "matrix_scores.csv", long_rows,
              ["config", "microbatch", "accum_window", "clip_id", "class_id",
               "student_id", "score_certified", "grade_certified",
               "score_batched", "abs_diff_batched"])
    payload = {"scenario": "matrix", "seed": seed, "clip_count": len(ordered),
               "configs": config_summaries}
    write_json(out_dir / "matrix_result.json", payload)
    return payload


def _benchmark_padding_group(clips: list[dict], tags: set[str], repeats: int = 8) -> dict:
    group = [c for c in clips if c.get("combo_tag") in tags]
    run_times: list[float] = []
    total_steps = sum(c["n_foot"] + c["n_pad"] for c in group)
    foot_steps = sum(c["n_foot"] for c in group)
    for _ in range(repeats):
        cfg = PipelineConfig(
            run_id="pad_bench", clips=group, microbatch=2, accum_window=2,
            seed=1234, scaler=LossScaler(init_scale=256.0, growth_interval=10**9,
                                         scale_max=256.0),
            ledger_path=None, write_scores=True)
        result = run_pipeline(cfg)
        run_times.append(result["elapsed_seconds"])
    return {
        "clip_count": len(group), "foot_steps": foot_steps, "total_steps": total_steps,
        "repeats": repeats,
        "total_seconds": round(sum(run_times), 6),
        "median_seconds": round(statistics.median(run_times), 6),
        "min_seconds": round(min(run_times), 6),
    }


def run_coverage(data_dir: str | Path, out_dir: str | Path,
                 seed: int = MASTER_SEED, limit: int | None = None) -> dict:
    data_dir, out_dir = Path(data_dir), Path(out_dir)
    clips_full = load_clips(data_dir / "clips.jsonl")
    coverage = [c for c in clips_full if c.get("stratum") in ("coverage", "coverage_extra")]
    if limit:
        coverage = coverage[:limit]
    out_dir.mkdir(parents=True, exist_ok=True)
    score_model = init_scorer(SCORER_SEED)
    configs: list[dict] = []
    score_rows: list[dict] = []
    for B, W in COVERAGE_CONFIGS:
        name = f"B{B}_W{W}"
        ledger_path = out_dir / f"ledger_{name}.jsonl"
        if ledger_path.exists():
            ledger_path.unlink()
        cfg = PipelineConfig(
            run_id=f"coverage_{name}", clips=coverage, microbatch=B, accum_window=W,
            seed=seed, arrival_scheme="coverage_grid", step_order="canonical",
            reduction_order="sequence", scaler=normal_scaler(),
            ledger_path=ledger_path, score_model=score_model)
        result = run_pipeline(cfg)
        for row in result["scores"]:
            score_rows.append({"config": name, "clip_id": row["clip_id"],
                               "class_id": row["class_id"], "score": row["score"],
                               "grade": row["grade"]})
        k = B * W
        n = len(coverage)
        expected_tail = n % k
        last = result["records"][-1]
        configs.append({
            "name": name, "microbatch": B, "accum_window": W,
            "window_clip_capacity": k, "clip_count": n, "window_count": result["window_count"],
            "declared_tail_samples": expected_tail,
            "actual_tail_samples": last["clip_count"] if expected_tail else last["clip_count"],
            "tail_record_tail_flag": last["tail"],
            "tail_match": (last["clip_count"] == (expected_tail if expected_tail else k)),
            "update_count": result["update_count"],
            "overflow_windows": result["overflow_windows"],
            "skip_windows": result["skip_windows"],
            "grad_max_rel_dev": result["grad_max_rel_dev"],
            "grad_violation_count": result["grad_violation_count"],
            "ownership_mismatch_count": result["ownership_mismatch_count"],
            "ledger_account_mismatch": sum(
                1 for r in result["records"]
                if r["foot_steps"] + r["pad_steps"] != r["total_steps"]
                or r["foot_steps_processed"] != r["foot_steps"]
                or r["ownership_mismatch_in_window"] != 0),
            "ledger": f"ledger_{name}.jsonl",
            "elapsed_seconds": result["elapsed_seconds"],
        })
    write_csv(out_dir / "coverage_scores.csv", score_rows,
              ["config", "clip_id", "class_id", "score", "grade"])
    straight = _benchmark_padding_group(coverage, TIMING_STRAIGHT_TAGS)
    heavy = _benchmark_padding_group(coverage, TIMING_HEAVY_TAGS)
    ratio = heavy["total_seconds"] / max(straight["total_seconds"], 1e-9)
    combo_tags = sorted({c.get("combo_tag") for c in coverage if c.get("combo_tag")})
    payload = {
        "scenario": "coverage", "seed": seed, "coverage_clip_count": len(coverage),
        "combos_defined": [c.tag for c in COVERAGE_COMBOS],
        "combo_tags_present": combo_tags,
        "configs": configs,
        "timing": {
            "straight_group": straight, "heavy_padding_group": heavy,
            "completion_ratio_heavy_over_straight": round(ratio, 4),
            "ratio_limit": PAD_TIME_RATIO_LIMIT,
        },
    }
    write_json(out_dir / "coverage_result.json", payload)
    return payload


def run_injection(data_dir: str | Path, out_dir: str | Path,
                  seed: int = MASTER_SEED, limit: int | None = None) -> dict:
    data_dir, out_dir = Path(data_dir), Path(out_dir)
    stress = load_clips(data_dir / "stress_clips.jsonl")
    if limit:
        stress = stress[:limit]
    out_dir.mkdir(parents=True, exist_ok=True)
    ledger_path = out_dir / "ledger.jsonl"
    if ledger_path.exists():
        ledger_path.unlink()
    B, W = 4, 2
    k = B * W
    n_windows = (len(stress) + k - 1) // k
    plan_windows = [6, 23]
    plan = [SpikePlan(window_index=wi) for wi in plan_windows if wi < n_windows]
    plan_payload = [{"window_index": p.window_index, "window_no": p.window_index + 1,
                     "carrier": "first_clip_of_window",
                     "magnitude": 60000.0} for p in plan]
    write_json(out_dir / "injection_plan.json",
               {"scenario": "injection", "B": B, "W": W, "K": k,
                "n_clips": len(stress), "n_windows": n_windows, "spikes": plan_payload,
                "scaler_kwargs": INJECTION_SCALER_KWARGS})
    cfg = PipelineConfig(
        run_id="injection", clips=stress, microbatch=B, accum_window=W, seed=seed,
        arrival_scheme="stress_file_order", step_order="canonical",
        reduction_order="sequence", scaler=LossScaler(**INJECTION_SCALER_KWARGS),
        spike_plan=plan, ledger_path=ledger_path)
    result = run_pipeline(cfg)
    _write_result(out_dir, result)
    write_csv(out_dir / "scores.csv", result["scores"],
              ["clip_id", "student_id", "class_id", "score", "grade"])
    payload = {
        "scenario": "injection", "seed": seed, "clip_count": len(stress),
        "config": result["config"],
        "window_count": result["window_count"],
        "scale_sequence": result["scale_sequence"],
        "scale_after_sequence": result["scale_after_sequence"],
        "overflow_windows": result["overflow_windows"],
        "skip_windows": result["skip_windows"],
        "update_count": result["update_count"],
        "skip_ratio": len(result["skip_windows"]) / max(result["window_count"], 1),
        "grad_dev_list": result["grad_dev_list"],
        "grad_max_rel_dev": result["grad_max_rel_dev"],
        "grad_violation_count": result["grad_violation_count"],
        "ownership_mismatch_count": result["ownership_mismatch_count"],
        "spike_events": result["spike_events"],
        "elapsed_seconds": result["elapsed_seconds"],
        "ledger": "ledger.jsonl",
    }
    write_json(out_dir / "injection_result.json", payload)
    return payload


def run_perf(data_dir: str | Path, out_dir: str | Path,
             seed: int = MASTER_SEED, limit: int | None = None) -> dict:
    data_dir, out_dir = Path(data_dir), Path(out_dir)
    clips_full, clips, snapshot = _prepare_main(data_dir, limit)
    ordered = clips if limit else order_clips(clips, snapshot["order"])
    out_dir.mkdir(parents=True, exist_ok=True)
    ledger_path = out_dir / "ledger.jsonl"
    if ledger_path.exists():
        ledger_path.unlink()
    cfg = PipelineConfig(
        run_id="perf_B4_W4", clips=ordered, microbatch=4, accum_window=4, seed=seed,
        arrival_scheme="snapshot", step_order="canonical", reduction_order="sequence",
        scaler=normal_scaler(), ledger_path=ledger_path)
    result = run_pipeline(cfg)
    resources = resource_snapshot()
    write_json(out_dir / "resource.json", resources)
    summary = _write_result(out_dir, result)
    write_csv(out_dir / "scores.csv", result["scores"],
              ["clip_id", "student_id", "class_id", "score", "grade"])
    payload = {
        "scenario": "perf", "seed": seed, "clip_count": len(ordered),
        "microbatch": 4, "accum_window": 4,
        "window_count": result["window_count"], "update_count": result["update_count"],
        "scale_sequence": result["scale_sequence"],
        "overflow_windows": result["overflow_windows"],
        "skip_windows": result["skip_windows"],
        "grad_max_rel_dev": result["grad_max_rel_dev"],
        "grad_violation_count": result["grad_violation_count"],
        "ownership_mismatch_count": result["ownership_mismatch_count"],
        "batched_mismatch_count": result["batched_mismatch_count"],
        "elapsed_seconds": result["elapsed_seconds"],
        "resources": resources,
        "ledger": "ledger.jsonl",
    }
    write_json(out_dir / "perf_result.json", payload)
    return payload


def run_arrival(data_dir: str | Path, out_dir: str | Path,
                 seed: int = MASTER_SEED, limit: int | None = None) -> dict:
    data_dir, out_dir = Path(data_dir), Path(out_dir)
    clips_full, clips, snapshot = _prepare_main(data_dir, limit)
    shuffled = clips if limit else order_clips(clips, snapshot["out_of_order_order"])
    ordered = clips if limit else order_clips(clips, snapshot["order"])
    out_dir.mkdir(parents=True, exist_ok=True)
    passes: dict[str, dict] = {}
    results: dict[str, dict] = {}
    for order_name, reduction, ledger_name in (
            ("sequence", "sequence", "ledger_seq.jsonl"),
            ("length_sorted", "length_sorted", "ledger_sorted.jsonl")):
        ledger_path = out_dir / ledger_name
        if ledger_path.exists():
            ledger_path.unlink()
        cfg = PipelineConfig(
            run_id=f"arrival_{order_name}", clips=shuffled, microbatch=4,
            accum_window=4, seed=seed, arrival_scheme="shuffled_arrival",
            step_order="canonical", reduction_order=reduction,
            scaler=normal_scaler(), ledger_path=ledger_path)
        result = run_pipeline(cfg)
        results[order_name] = result
        passes[order_name] = {
            "reduction_order": reduction,
            "window_count": result["window_count"],
            "update_count": result["update_count"],
            "scale_sequence_len": len(result["scale_sequence"]),
            "scale_sequence": result["scale_sequence"],
            "overflow_windows": result["overflow_windows"],
            "skip_windows": result["skip_windows"],
            "grad_dev_list": result["grad_dev_list"],
            "grad_max_rel_dev": result["grad_max_rel_dev"],
            "ownership_mismatch_count": result["ownership_mismatch_count"],
            "elapsed_seconds": result["elapsed_seconds"],
            "ledger": ledger_name,
        }
    seq_scores = results["sequence"]["scores_certified"]
    sorted_scores = results["length_sorted"]["scores_certified"]
    score_max_diff = max(abs(seq_scores[c] - sorted_scores[c]) for c in seq_scores)
    grad_list_diff = max(abs(a - b) for a, b in zip(
        passes["sequence"]["grad_dev_list"], passes["length_sorted"]["grad_dev_list"]))
    invariance = {
        "scores_identical": score_max_diff == 0.0,
        "score_max_abs_diff": float(score_max_diff),
        "grad_dev_list_max_abs_diff": float(grad_list_diff),
        "grad_list_diff_tol": 1e-5,
        "scale_sequence_identical": passes["sequence"]["scale_sequence"] == passes["length_sorted"]["scale_sequence"],
        "skip_windows_identical": passes["sequence"]["skip_windows"] == passes["length_sorted"]["skip_windows"],
        "update_count_equal": passes["sequence"]["update_count"] == passes["length_sorted"]["update_count"],
    }
    write_csv(out_dir / "scores.csv", results["sequence"]["scores"],
              ["clip_id", "student_id", "class_id", "score", "grade"])
    timing_compare = _benchmark_arrival_schemes(ordered, shuffled, repeats=3)
    payload = {"scenario": "arrival", "seed": seed, "clip_count": len(shuffled),
               "scheme": "snapshot.out_of_order_order", "passes": passes,
               "reduction_invariance": invariance,
               "timing_compare": timing_compare,
               "arrival_time_ratio_vs_perf_limit": ARRIVAL_TIME_RATIO_LIMIT}
    write_json(out_dir / "arrival_result.json", payload)
    return payload


def _benchmark_arrival_schemes(ordered: list[dict], shuffled: list[dict],
                                repeats: int = 3) -> dict:
    """Back-to-back repeated timing of ordered vs out-of-order arrival.

    Uses identical B=4/W=4 config and the full adjudication pipeline (including
    manual gradient audit and certified scoring) so the ratio reflects the
    component's real end-to-end cost; medians over repeats damp scheduler noise.
    """
    def _median_time(seq: list[dict]) -> dict:
        times = []
        for _ in range(repeats):
            cfg = PipelineConfig(
                run_id="arrival_time_bench", clips=seq, microbatch=4, accum_window=4,
                seed=1234, arrival_scheme="time_bench", step_order="canonical",
                reduction_order="sequence", scaler=normal_scaler(),
                ledger_path=None, write_scores=True)
            times.append(run_pipeline(cfg)["elapsed_seconds"])
        return {"median_seconds": round(statistics.median(times), 4),
                "min_seconds": round(min(times), 4),
                "repeats": repeats, "times": [round(t, 4) for t in times]}

    ordered_timing = _median_time(ordered)
    shuffled_timing = _median_time(shuffled)
    ratio = shuffled_timing["median_seconds"] / max(ordered_timing["median_seconds"], 1e-9)
    return {"ordered_arrival": ordered_timing, "shuffled_arrival": shuffled_timing,
            "ratio_shuffled_over_ordered": round(ratio, 4),
            "ratio_limit": ARRIVAL_TIME_RATIO_LIMIT}


def run_steps(data_dir: str | Path, out_dir: str | Path,
              seed: int = MASTER_SEED, limit: int | None = None) -> dict:
    data_dir, out_dir = Path(data_dir), Path(out_dir)
    clips_full, clips, snapshot = _prepare_main(data_dir, limit)
    ordered = clips if limit else order_clips(clips, snapshot["order"])
    out_dir.mkdir(parents=True, exist_ok=True)
    ledger_path = out_dir / "ledger.jsonl"
    if ledger_path.exists():
        ledger_path.unlink()
    cfg = PipelineConfig(
        run_id="steps_shuffled", clips=ordered, microbatch=4, accum_window=4, seed=seed,
        arrival_scheme="snapshot", step_order="shuffled", reduction_order="sequence",
        scaler=normal_scaler(), ledger_path=ledger_path)
    result = run_pipeline(cfg)
    _write_result(out_dir, result)
    write_csv(out_dir / "scores.csv", result["scores"],
              ["clip_id", "student_id", "class_id", "score", "grade"])
    payload = {
        "scenario": "steps", "seed": seed, "clip_count": len(ordered),
        "step_order": "shuffled_foot_steps",
        "window_count": result["window_count"], "update_count": result["update_count"],
        "overflow_windows": result["overflow_windows"],
        "skip_windows": result["skip_windows"],
        "grad_max_rel_dev": result["grad_max_rel_dev"],
        "grad_violation_count": result["grad_violation_count"],
        "ownership_mismatch_count": result["ownership_mismatch_count"],
        "ownership_sample_missing": result["ownership_sample_missing"],
        "ownership_sample_extra": result["ownership_sample_extra"],
        "elapsed_seconds": result["elapsed_seconds"],
        "ledger": "ledger.jsonl",
    }
    write_json(out_dir / "steps_result.json", payload)
    return payload


def run_det(data_dir: str | Path, out_dir: str | Path,
            seed: int = MASTER_SEED, limit: int | None = None) -> dict:
    data_dir, out_dir = Path(data_dir), Path(out_dir)
    clips_full, clips, snapshot = _prepare_main(data_dir, limit)
    shuffled = clips if limit else order_clips(clips, snapshot["out_of_order_order"])
    out_dir.mkdir(parents=True, exist_ok=True)
    ledger_path = out_dir / "ledger.jsonl"
    if ledger_path.exists():
        ledger_path.unlink()
    cfg = PipelineConfig(
        run_id="det_full_flow", clips=shuffled, microbatch=4, accum_window=4, seed=seed,
        arrival_scheme="shuffled_arrival", step_order="canonical",
        reduction_order="sequence", scaler=normal_scaler(), ledger_path=ledger_path)
    result = run_pipeline(cfg)
    _write_result(out_dir, result, determinism=True)
    write_csv(out_dir / "scores.csv", result["scores"],
              ["clip_id", "student_id", "class_id", "score", "grade"])
    return {"scenario": "det", "out_dir": str(out_dir),
            "update_count": result["update_count"],
            "window_count": result["window_count"]}


SCENARIO_FUNCS = {
    "matrix": run_matrix,
    "coverage": run_coverage,
    "injection": run_injection,
    "perf": run_perf,
    "arrival": run_arrival,
    "steps": run_steps,
    "det": run_det,
}


def run_scenario(name: str, data_dir: str | Path, out_dir: str | Path,
                 seed: int = MASTER_SEED, limit: int | None = None) -> dict:
    if name not in SCENARIO_FUNCS:
        raise KeyError(f"未知场景: {name}；可选: {sorted(SCENARIO_FUNCS)}")
    torch.set_num_threads(1)
    return SCENARIO_FUNCS[name](data_dir, out_dir, seed=seed, limit=limit)


def run_custom(data_dir: str | Path, out_dir: str | Path, *,
               microbatch: int = 4, accum_window: int = 4,
               arrival: str = "snapshot", step_order: str = "canonical",
               reduction_order: str = "sequence", seed: int = MASTER_SEED,
               limit: int | None = None, inject_spikes: bool = False,
               dataset: str = "main") -> dict:
    """Run one arbitrary adjudication configuration (interactive CLI surface)."""
    torch.set_num_threads(1)
    data_dir, out_dir = Path(data_dir), Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    if dataset == "stress":
        clips = load_clips(data_dir / "stress_clips.jsonl")
        if limit:
            clips = clips[:limit]
        snapshot = None
        arrival_scheme = "stress_file_order"
        scaler_kwargs = INJECTION_SCALER_KWARGS if inject_spikes else NORMAL_SCALER_KWARGS
        spike_plan = [SpikePlan(window_index=6), SpikePlan(window_index=23)] if inject_spikes else []
    else:
        clips_full = load_clips(data_dir / "clips.jsonl")
        snapshot = load_snapshot(data_dir / "arrival_snapshot.json", clips_full)
        if arrival == "shuffled":
            clips = order_clips(clips_full, snapshot["out_of_order_order"])
            arrival_scheme = "shuffled_arrival"
        else:
            clips = order_clips(clips_full, snapshot["order"])
            arrival_scheme = "snapshot"
        if limit:
            clips = clips[:limit]
        scaler_kwargs = NORMAL_SCALER_KWARGS
        spike_plan = []
    run_id = (f"custom_B{microbatch}_W{accum_window}_{arrival}_{step_order}"
              f"{'_inject' if inject_spikes else ''}")
    ledger_path = out_dir / "ledger.jsonl"
    if ledger_path.exists():
        ledger_path.unlink()
    cfg = PipelineConfig(
        run_id=run_id, clips=clips, microbatch=microbatch, accum_window=accum_window,
        seed=seed, arrival_scheme=arrival_scheme, step_order=step_order,
        reduction_order=reduction_order, scaler=LossScaler(**scaler_kwargs),
        spike_plan=spike_plan, ledger_path=ledger_path)
    result = run_pipeline(cfg)
    summary = _write_result(out_dir, result, determinism=True)
    write_csv(out_dir / "scores.csv", result["scores"],
              ["clip_id", "student_id", "class_id", "score", "grade"])
    return summary
