from __future__ import annotations

import math
from collections import defaultdict
from typing import Any

import numpy as np

from .storage import Storage


BIN_US = 4_000_000
ABS_EXCESS_THRESHOLD_US = 180.0
LINK_THRESHOLD_US = 220.0


def _nnls(matrix: np.ndarray, target: np.ndarray, tolerance: float = 1e-8) -> np.ndarray:
    if matrix.size == 0 or matrix.shape[1] == 0:
        return np.zeros(0, dtype=np.float64)
    columns = matrix.shape[1]
    passive: set[int] = set()
    active = set(range(columns))
    x = np.zeros(columns, dtype=np.float64)
    weight = matrix.T @ (target - matrix @ x)
    iterations = 0
    while active and np.max(weight[list(active)]) > tolerance and iterations < columns * 4 + 8:
        iterations += 1
        selected = max(active, key=lambda index: weight[index])
        passive.add(selected)
        active.remove(selected)
        while True:
            passive_indices = sorted(passive)
            submatrix = matrix[:, passive_indices]
            solution, *_ = np.linalg.lstsq(submatrix, target, rcond=None)
            z = np.zeros(columns, dtype=np.float64)
            z[passive_indices] = solution
            if np.all(solution > tolerance):
                x = z
                break
            candidates = []
            for index, value in zip(passive_indices, solution):
                if value <= tolerance:
                    denominator = x[index] - value
                    if denominator > tolerance:
                        candidates.append(x[index] / denominator)
            alpha = min(candidates) if candidates else 0.0
            x = x + alpha * (z - x)
            for index in list(passive):
                if x[index] <= tolerance:
                    passive.remove(index)
                    active.add(index)
                    x[index] = 0.0
            if not passive:
                break
        weight = matrix.T @ (target - matrix @ x)
    return np.maximum(x, 0.0)


def _median(values: list[float]) -> float:
    if not values:
        return 0.0
    return float(np.median(np.array(values, dtype=np.float64)))


def _percentile(values: list[float], percentile: float) -> float:
    if not values:
        return 0.0
    return float(np.percentile(np.array(values, dtype=np.float64), percentile))


def analyze_links(storage: Storage) -> list[dict[str, Any]]:
    estimates = storage.get_estimates(include_rejected=False)
    if not estimates:
        return []
    link_rows = {str(item["link_id"]): item for item in storage.get_links()}
    samples: list[dict[str, Any]] = []
    for item in estimates:
        excess = max(0.0, float(item["one_way_observation_us"]) - float(item["path_base_us"]))
        samples.append(
            {
                "terminal_id": str(item["terminal_id"]),
                "platform_time_us": int(item["platform_time_us"]),
                "route_link_ids": list(item["route_link_ids"]),
                "path_base_us": float(item["path_base_us"]),
                "excess_us": excess,
                "unconverged": bool(item["unconverged"]),
                "jump_detected": bool(item["jump_detected"]),
                "jump_event_id": str(item["jump_event_id"]),
                "message_id": str(item["message_id"]),
            }
        )
    samples.sort(key=lambda item: (item["platform_time_us"], item["terminal_id"]))
    start = (samples[0]["platform_time_us"] // BIN_US) * BIN_US
    end = samples[-1]["platform_time_us"]
    bin_count = int((end - start) // BIN_US) + 1
    bins: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for sample in samples:
        bins[(sample["platform_time_us"] - start) // BIN_US].append(sample)

    bin_attributions: dict[int, dict[str, Any]] = {}
    for bin_index in range(bin_count):
        group = bins.get(bin_index, [])
        if not group:
            continue
        by_terminal: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for sample in group:
            by_terminal[sample["terminal_id"]].append(sample)
        terminal_excess = {
            terminal_id: _median([sample["excess_us"] for sample in values])
            for terminal_id, values in by_terminal.items()
        }
        active_terminals = [
            terminal_id
            for terminal_id, value in terminal_excess.items()
            if value >= ABS_EXCESS_THRESHOLD_US
        ]
        if not active_terminals:
            continue
        if len(active_terminals) == 1:
            terminal_id = active_terminals[0]
            terminal_samples = by_terminal[terminal_id]
            wireless_link = terminal_samples[0]["route_link_ids"][0]
            clock_related = any(
                sample["unconverged"] or sample["jump_detected"]
                for sample in terminal_samples
            )
            bin_attributions[bin_index] = {
                "coefficients": {wireless_link: terminal_excess[terminal_id]},
                "dominant": wireless_link,
                "order": [(wireless_link, terminal_excess[terminal_id])],
                "terminals": [terminal_id],
                "sample_count": len(terminal_samples),
                "cause": "clock_bias_unconverged" if clock_related else "wireless_degradation",
                "confidence": 0.92 if clock_related else 0.84,
                "evidence": {
                    "scope": "single_terminal",
                    "clock_related": clock_related,
                    "terminal_medians": terminal_excess,
                },
            }
            continue

        candidate_links = sorted(
            {
                link_id
                for terminal_id in active_terminals
                for sample in by_terminal[terminal_id]
                for link_id in sample["route_link_ids"]
            }
        )
        link_index = {link_id: index for index, link_id in enumerate(candidate_links)}
        selected_samples = [
            sample for terminal_id in active_terminals for sample in by_terminal[terminal_id]
        ]
        matrix = np.zeros((len(selected_samples), len(candidate_links)), dtype=np.float64)
        target = np.zeros(len(selected_samples), dtype=np.float64)
        for row, sample in enumerate(selected_samples):
            for link_id in sample["route_link_ids"]:
                matrix[row, link_index[link_id]] = 1.0
            target[row] = sample["excess_us"]
        coefficients = _nnls(matrix, target)
        active_count = np.sum(
            np.array(
                [
                    np.any(matrix[:, index] > 0.0)
                    for index in range(len(candidate_links))
                ]
            )
        )
        coverage = (
            np.sum(matrix > 0.0, axis=0) / max(1, len(selected_samples))
            if len(selected_samples)
            else np.zeros(len(candidate_links))
        )
        scores = coefficients * (0.5 + coverage)
        order_indices = np.argsort(scores)[::-1]
        ranked = [
            (candidate_links[int(index)], float(coefficients[int(index)]))
            for index in order_indices
            if coefficients[int(index)] >= ABS_EXCESS_THRESHOLD_US
        ]
        if not ranked:
            continue
        dominant = ranked[0][0]
        bin_attributions[bin_index] = {
            "coefficients": {
                link_id: value for link_id, value in ranked
            },
            "dominant": dominant,
            "order": ranked,
            "terminals": active_terminals,
            "sample_count": len(selected_samples),
            "cause": "link_degradation",
            "confidence": 0.78 if active_count > 1 else 0.88,
            "evidence": {
                "scope": "shared_path",
                "active_count": int(active_count),
                "selected_active_terminal_count": len(active_terminals),
                "terminal_medians": {
                    terminal_id: terminal_excess[terminal_id]
                    for terminal_id in active_terminals
                },
            },
        }

    anomalies: list[dict[str, Any]] = []
    for link_id in sorted(link_rows):
        active_bins = [
            index
            for index, attribution in bin_attributions.items()
            if attribution["coefficients"].get(link_id, 0.0) >= LINK_THRESHOLD_US
        ]
        if not active_bins:
            continue
        groups: list[list[int]] = []
        for index in sorted(active_bins):
            if groups and index - groups[-1][-1] <= 2:
                groups[-1].append(index)
            else:
                groups.append([index])
        for group in groups:
            clock_bins = [
                index
                for index in group
                if bin_attributions[index]["cause"] == "clock_bias_unconverged"
            ]
            if len(group) == 1 and not clock_bins:
                continue
            start_us = start + group[0] * BIN_US
            end_us = min(end + 1, start + (group[-1] + 1) * BIN_US)
            values = [
                bin_attributions[index]["coefficients"].get(link_id, 0.0)
                for index in group
            ]
            peak_index = max(group, key=lambda index: bin_attributions[index]["coefficients"].get(link_id, 0.0))
            peak_attribution = bin_attributions[peak_index]
            affected_terminals = sorted(
                {
                    terminal_id
                    for index in group
                    for terminal_id in bin_attributions[index]["terminals"]
                }
            )
            cause = (
                "clock_bias_unconverged"
                if clock_bins and len(clock_bins) * 2 >= len(group)
                else "link_degradation"
            )
            confidence_values = [bin_attributions[index]["confidence"] for index in group]
            order = [
                {"rank": rank, "link_id": item[0], "extra_us": item[1]}
                for rank, item in enumerate(peak_attribution["order"], start=1)
            ]
            anomalies.append(
                {
                    "link_id": link_id,
                    "start_us": int(start_us),
                    "end_us": int(end_us),
                    "mean_extra_us": float(np.mean(values)),
                    "peak_extra_us": float(max(values)),
                    "cause": cause,
                    "confidence": float(np.mean(confidence_values)),
                    "dominant_link_id": peak_attribution["dominant"],
                    "attribution_order": order,
                    "affected_terminals": affected_terminals,
                    "sample_count": int(
                        sum(bin_attributions[index]["sample_count"] for index in group)
                    ),
                    "evidence": {
                        "bin_count": len(group),
                        "clock_related_bin_count": len(clock_bins),
                        "peak_bin_start_us": int(start + peak_index * BIN_US),
                        "peak_link_extra_us": float(
                            bin_attributions[peak_index]["coefficients"].get(link_id, 0.0)
                        ),
                    },
                }
            )
    for anomaly in anomalies:
        link_id = anomaly["link_id"]
        metadata = link_rows[link_id]
        if metadata["kind"] != "wireless":
            continue
        nodes = {metadata["node_a"], metadata["node_b"]}
        terminal_ids = [
            node for node in nodes if node.startswith("T")
        ]
        if len(terminal_ids) != 1:
            continue
        terminal_id = terminal_ids[0]
        active_samples = [
            sample
            for sample in samples
            if sample["terminal_id"] == terminal_id
            and sample["excess_us"] >= ABS_EXCESS_THRESHOLD_US
        ]
        if not active_samples:
            continue
        active_samples.sort(key=lambda item: item["platform_time_us"])
        groups: list[list[dict[str, Any]]] = []
        for sample in active_samples:
            if (
                groups
                and sample["platform_time_us"] - groups[-1][-1]["platform_time_us"]
                <= BIN_US * 1.5
            ):
                groups[-1].append(sample)
            else:
                groups.append([sample])
        overlapping = [
            group
            for group in groups
            if group[0]["platform_time_us"] <= anomaly["end_us"]
            and group[-1]["platform_time_us"] >= anomaly["start_us"]
        ]
        if not overlapping:
            continue
        selected = max(
            overlapping,
            key=lambda group: sum(item["excess_us"] for item in group),
        )
        anomaly["start_us"] = min(anomaly["start_us"], selected[0]["platform_time_us"])
        anomaly["end_us"] = max(
            anomaly["end_us"], selected[-1]["platform_time_us"] + 1
        )
        anomaly["sample_count"] = max(anomaly["sample_count"], len(selected))
    anomalies.sort(
        key=lambda item: (
            -item["peak_extra_us"],
            -item["mean_extra_us"],
            item["start_us"],
            item["link_id"],
        )
    )
    for rank, item in enumerate(anomalies, start=1):
        item["severity_rank"] = rank
    return anomalies


def link_excess_series(storage: Storage) -> dict[str, list[float]]:
    estimates = storage.get_estimates(include_rejected=False)
    result: dict[str, list[float]] = defaultdict(list)
    if not estimates:
        return {}
    for item in estimates:
        excess = max(
            0.0,
            float(item["one_way_observation_us"]) - float(item["path_base_us"]),
        )
        for link_id in item["route_link_ids"]:
            result[link_id].append(excess)
    return result


def percentile_summary(values: list[float]) -> dict[str, float]:
    if not values:
        return {"p50": 0.0, "p95": 0.0, "max": 0.0}
    array = np.array(values, dtype=np.float64)
    return {
        "p50": float(np.percentile(array, 50)),
        "p95": float(np.percentile(array, 95)),
        "max": float(np.max(array)),
    }


def confidence_interval_contains(value: float, low: float, high: float) -> bool:
    return math.isfinite(value) and low <= value <= high
