"""展项照度风险评分、持续窗计算与多终端偏差归因。"""

from __future__ import annotations

import statistics
from typing import Any

from .physics import (
    attribution_terms,
    build_intended_ratio_map,
    build_version_ratio_index,
)
from .rules import LEVEL_LABELS, risk_level, risk_score, round6


def _binding_effective_ratio_at(
    data: dict[str, Any],
    version_index: dict[tuple[str, str], float],
    terminal_id: str,
    channel_id: str,
    at_tick: int,
) -> tuple[float, str | None, int | None]:
    """返回绑定在 at_tick 时刻的实际档位比例、生效版本、确认时刻。"""
    channel = next(c for c in data["channels"]["channels"] if c["channel_id"] == channel_id)
    baseline_version = channel.get("baseline_version")
    eff_version = baseline_version
    confirm_tick = None
    best_tick = -1
    for event in data["events"]["events"]:
        if event["type"] != "terminal_confirm" or event.get("phase", "forward") != "forward":
            continue
        if event.get("terminal_id") != terminal_id or event.get("result") != "applied":
            continue
        if event.get("channel_id") != channel_id:
            continue
        if int(event["time"]) <= at_tick and int(event["time"]) > best_tick:
            best_tick = int(event["time"])
            eff_version = event.get("config_version")
            confirm_tick = best_tick
    ratio = version_index.get((channel_id, eff_version), 1.0)
    return float(ratio), eff_version, confirm_tick


def evaluate_risk(data: dict[str, Any], impact: dict[str, Any], state_rows: list[dict[str, Any]],
                  idx: dict[str, Any]) -> list[dict[str, Any]]:
    risk_policy = data["change"]["policy"]["risk"]
    breach_ratio = float(risk_policy["breach_ratio"])
    version_index = build_version_ratio_index(data)
    intended_ratio = build_intended_ratio_map(data)
    state_by_id = {row["terminal_id"]: row for row in state_rows}

    measurements_by_exhibit: dict[str, list[dict[str, Any]]] = {}
    for event in data["events"]["events"]:
        if event["type"] == "exhibit_measurement":
            measurements_by_exhibit.setdefault(event["exhibit_id"], []).append(event)

    results: list[dict[str, Any]] = []
    for exhibit in data["exhibits"]["exhibits"]:
        eid = exhibit["exhibit_id"]
        design_lux = float(exhibit["design_lux"])
        samples_raw = sorted(measurements_by_exhibit.get(eid, []), key=lambda e: int(e["time"]))
        deps = idx["deps_by_exhibit"].get(eid, [])

        samples: list[dict[str, Any]] = []
        deviations: list[float] = []
        for event in samples_raw:
            rel = (float(event["lux"]) - design_lux) / design_lux
            deviations.append(rel)
            samples.append({
                "time_tick": int(event["time"]),
                "lux": round6(float(event["lux"])),
                "rel_deviation": round6(rel),
                "breach": abs(rel) > breach_ratio,
            })

        if samples:
            times = [s["time_tick"] for s in samples]
            diffs = [b - a for a, b in zip(times, times[1:])]
            interval = float(statistics.median(diffs)) if diffs else float(diffs[0]) if diffs else 600.0
            max_abs_dev = max(abs(d) for d in deviations)
            max_idx = max(range(len(deviations)), key=lambda i: abs(deviations[i]))
            # 连续偏离段 → 时长窗（每段按采样间隔覆盖）
            breach_runs: list[dict[str, Any]] = []
            run_start = None
            for i, sample in enumerate(samples):
                if sample["breach"] and run_start is None:
                    run_start = i
                if (not sample["breach"] or i == len(samples) - 1) and run_start is not None:
                    end = i - 1 if not sample["breach"] else i
                    duration = (end - run_start + 1) * interval
                    breach_runs.append({
                        "start_tick": samples[run_start]["time_tick"],
                        "end_tick": samples[end]["time_tick"],
                        "sample_count": end - run_start + 1,
                        "duration_ticks": int(duration),
                    })
                    run_start = None
            breach_count = sum(r["sample_count"] for r in breach_runs)
            breach_duration = float(sum(r["duration_ticks"] for r in breach_runs))
            window_first, window_last = times[0], times[-1]
            last_rel = deviations[-1]
        else:  # pragma: no cover - 生成器保证有测量
            interval = 0.0
            max_abs_dev = 0.0
            max_idx = -1
            breach_runs = []
            breach_count = 0
            breach_duration = 0.0
            window_first = window_last = 0
            last_rel = 0.0

        score_parts = risk_score(max_abs_dev, breach_duration, risk_policy)
        level = risk_level(score_parts["risk_score"], risk_policy)

        # 归因：以最后一次采样时刻各绑定的实际档位计算模型偏差
        at_tick = samples[-1]["time_tick"] if samples else int(data["change"]["issued_at_tick"])
        design_factor = sum(float(dep["weight"]) * float(intended_ratio.get(dep["channel_id"], 1.0)) for dep in deps)
        effective_by_binding: dict[tuple[str, str], float] = {}
        binding_debug: list[dict[str, Any]] = []
        pre_confirm_samples = 0
        timing_notes: list[str] = []
        for dep in deps:
            key = (dep["terminal_id"], dep["channel_id"])
            eff_ratio, eff_version, confirm_tick = _binding_effective_ratio_at(
                data, version_index, dep["terminal_id"], dep["channel_id"], at_tick
            )
            effective_by_binding[key] = eff_ratio
            state_row = state_by_id.get(dep["terminal_id"], {})
            binding_debug.append({
                "terminal_id": dep["terminal_id"],
                "channel_id": dep["channel_id"],
                "weight": float(dep["weight"]),
                "effective_version": eff_version,
                "effective_ratio": round6(eff_ratio),
                "confirm_tick": confirm_tick,
                "terminal_state": state_row.get("state"),
                "reason_code": state_row.get("reason_code"),
            })
            # 采样时刻错位：在该终端确认之前的测量样本数
            if confirm_tick is not None and float(intended_ratio.get(dep["channel_id"], 1.0)) != 1.0:
                pre = sum(1 for s in samples if s["time_tick"] < confirm_tick)
                if pre > 0:
                    pre_confirm_samples += pre
                    timing_notes.append(
                        f"{dep['terminal_id']}/{dep['channel_id']} 于 t={confirm_tick} 确认新档，"
                        f"其前有 {pre} 个照度采样点仍读到基准档位，属采样时刻错位效应"
                    )

        terms = attribution_terms(deps, effective_by_binding, intended_ratio, design_factor or 1.0)
        model_dev = round6(sum(t["attributed_rel_deviation"] for t in terms))
        residual = round6(last_rel - model_dev)

        dominant = sorted(
            [t for t in terms if abs(t["attributed_rel_deviation"]) > 1e-9],
            key=lambda t: abs(t["attributed_rel_deviation"]), reverse=True,
        )
        root_terminals: list[dict[str, Any]] = []
        for term in dominant:
            row = state_by_id.get(term["terminal_id"], {})
            if row.get("state") in ("propagation_failed", "unconfirmed", "stale"):
                root_terminals.append({
                    "terminal_id": term["terminal_id"],
                    "channel_id": term["channel_id"],
                    "attributed_rel_deviation": term["attributed_rel_deviation"],
                    "state": row.get("state"),
                    "reason_code": row.get("reason_code"),
                })

        basis = (
            f"设计照度 {design_lux:.2f} lux；观测 {len(samples)} 点，"
            f"最大相对偏差 {round6(max_abs_dev)}（t={samples[max_idx]['time_tick'] if max_idx >= 0 else '-'}），"
            f"超 {breach_ratio:.0%} 阈值样本 {breach_count} 个、持续窗 {int(breach_duration)} tick；"
            f"幅度分项 {score_parts['amplitude_points']} + 时长分项 {score_parts['duration_points']} "
            f"= 风险分 {score_parts['risk_score']} → {LEVEL_LABELS[level]}。"
        )
        if timing_notes:
            basis += " 存在确认前采样点，峰值含采样错位成分，已在归因中单独标注。"

        results.append({
            "exhibit_id": eid,
            "name": exhibit.get("name", eid),
            "zone": exhibit["zone"],
            "design_lux": round6(design_lux),
            "sample_count": len(samples),
            "measurement_window": {"first_tick": window_first, "last_tick": window_last,
                                   "sample_interval_ticks": int(interval)},
            "max_abs_rel_deviation": round6(max_abs_dev),
            "max_deviation_tick": samples[max_idx]["time_tick"] if max_idx >= 0 else None,
            "breach_ratio_threshold": breach_ratio,
            "breach_sample_count": breach_count,
            "breach_duration_ticks": int(breach_duration),
            "breach_runs": breach_runs,
            "amplitude_points": score_parts["amplitude_points"],
            "duration_points": score_parts["duration_points"],
            "risk_score": score_parts["risk_score"],
            "risk_level": level,
            "risk_level_label": LEVEL_LABELS[level],
            "basis_text": basis,
            "samples": samples,
            "attribution": terms,
            "binding_resolution": binding_debug,
            "model_steady_rel_deviation": model_dev,
            "observed_last_rel_deviation": round6(last_rel),
            "attribution_residual": residual,
            "pre_confirmation_sample_count": pre_confirm_samples,
            "timing_notes": timing_notes,
            "root_cause_terminals": root_terminals,
        })

    return results


def risk_index(risk_rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {row["exhibit_id"]: row for row in risk_rows}
