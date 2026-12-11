"""Stable TSV/JSON writers for results and independent overall artifacts."""

from __future__ import annotations

import csv
import json
from dataclasses import replace
from pathlib import Path
from typing import Any, Iterable, Sequence

import numpy as np

from .constants import STATUS_LABELS, STATUS_NORMAL
from .engine import RunResult, StationAggregate, WindowAggregate


def _format(value: float) -> str:
    return format(float(value), ".17g")


def _write_rows(path: Path, header: Sequence[str], rows: Iterable[Sequence[Any]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, delimiter="\t", lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)


def _record_rows(result: RunResult, probabilities: dict[str, np.ndarray]) -> Iterable[list[Any]]:
    class_count = len(result.class_labels)
    for item in result.predictions:
        probability = probabilities.get(
            item.identity, np.zeros(class_count, dtype=np.float64)
        )
        row: list[Any] = [
            item.sample_id,
            item.station_id,
            item.depth_band,
            item.arrival_seq,
            item.status,
            STATUS_LABELS.get(item.status, item.status),
            item.status_reason,
            item.category or "",
            item.window_id,
            item.valid_positions,
            item.used_bins,
            _format(item.padding_ratio),
            _format(item.sample_weight),
            _format(item.effective_weight),
            _format(item.valid_weight_sum),
            item.copy_count,
        ]
        row.extend(_format(x) for x in probability)
        row.append(json.dumps([float(x) for x in probability], ensure_ascii=False))
        yield row


def write_results(
    result: RunResult, output_dir: str | Path, *, result_prefix: str = ""
) -> None:
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    labels = list(result.class_labels)

    record_header = [
        "sample_id",
        "station_id",
        "depth_band",
        "arrival_seq",
        "status",
        "status_label",
        "status_reason",
        "category",
        "window_id",
        "valid_positions",
        "used_bins",
        "padding_ratio",
        "sample_weight",
        "effective_weight",
        "valid_weight_sum",
        "copy_count",
    ]
    record_header.extend(f"p_{index}" for index in range(len(labels)))
    record_header.append("probabilities_json")
    batched_map = {item.identity: item.probabilities for item in result.predictions}
    _write_rows(
        output_dir / f"{result_prefix}records.tsv",
        record_header,
        _record_rows(result, batched_map),
    )

    window_header = [
        "window_id",
        "record_count",
        "total_weight",
        "valid_positions",
        "position_weight",
    ]
    window_header.extend(f"weighted_sum_{index}" for index in range(len(labels)))
    window_header.extend(f"share_{index}" for index in range(len(labels)))
    window_header.extend(f"class_count_{index}" for index in range(len(labels)))
    window_header.extend(f"vote_share_{index}" for index in range(len(labels)))
    _write_rows(
        output_dir / f"{result_prefix}windows.tsv",
        window_header,
        (_window_row(window, len(labels)) for window in result.windows),
    )

    station_header = [
        "station_id",
        "record_count",
        "rejected_count",
        "void_count",
        "total_weight",
        "valid_positions",
        "position_weight",
        "empty",
        "small_sample",
        "note",
    ]
    station_header.extend(f"weighted_sum_{index}" for index in range(len(labels)))
    station_header.extend(f"share_{index}" for index in range(len(labels)))
    station_header.extend(f"class_count_{index}" for index in range(len(labels)))
    station_header.extend(f"vote_share_{index}" for index in range(len(labels)))
    _write_rows(
        output_dir / f"{result_prefix}stations.tsv",
        station_header,
        (_station_row(station, len(labels)) for station in result.stations),
    )

    summary_path = output_dir / f"{result_prefix}summary.json"
    summary_path.write_text(
        json.dumps(result.summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    reconciliation_path = output_dir / f"{result_prefix}reconciliation.json"
    reconciliation_path.write_text(
        json.dumps(result.reconciliation, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def _window_row(window: WindowAggregate, class_count: int) -> list[Any]:
    row: list[Any] = [
        window.window_id,
        window.record_count,
        _format(window.total_weight),
        window.valid_positions,
        _format(window.position_weight),
    ]
    row.extend(_format(x) for x in window.weighted_sum)
    row.extend(_format(x) for x in window.shares)
    row.extend(int(x) for x in window.class_counts)
    row.extend(_format(x) for x in window.vote_shares)
    return row


def _station_row(station: StationAggregate, class_count: int) -> list[Any]:
    row: list[Any] = [
        station.station_id,
        station.record_count,
        station.rejected_count,
        station.void_count,
        _format(station.total_weight),
        station.valid_positions,
        _format(station.position_weight),
        int(station.empty),
        int(station.small_sample),
        station.note,
    ]
    row.extend(_format(x) for x in station.weighted_sum)
    row.extend(_format(x) for x in station.shares)
    row.extend(int(x) for x in station.class_counts)
    row.extend(_format(x) for x in station.vote_shares)
    return row


def write_overall_artifacts(result: RunResult, output_dir: str | Path) -> None:
    """Write the independent whole-corpus account used as the oracle."""

    windows, stations, _ = _overall_aggregate(result)
    whole_predictions = []
    class_count = len(result.class_labels)
    for item in result.predictions:
        probability = result.whole_probabilities.get(
            item.identity, np.zeros(class_count, dtype=np.float64)
        )
        if item.status == STATUS_NORMAL:
            category_index = int(np.argmax(probability))
            category = result.class_labels[category_index]
        else:
            category_index = None
            category = None
        whole_predictions.append(
            replace(
                item,
                probabilities=np.asarray(probability, dtype=np.float64),
                category=category,
                category_index=category_index,
            )
        )
    overall = RunResult(
        class_labels=result.class_labels,
        engine_config=result.engine_config,
        input_bins=result.input_bins,
        observations=result.observations,
        predictions=whole_predictions,
        windows=windows,
        stations=stations,
        status_counts=result.status_counts,
        raw_status_counts=result.raw_status_counts,
        audit=result.audit,
        batch_consistency=result.batch_consistency,
        reconciliation={"available": False},
        summary=result.summary,
        whole_probabilities=result.whole_probabilities,
        elapsed_seconds=result.elapsed_seconds,
        peak_rss_mib=result.peak_rss_mib,
    )
    write_results(overall, output_dir, result_prefix="overall_")


def _overall_aggregate(
    result: RunResult,
) -> tuple[list[WindowAggregate], list[StationAggregate], dict[str, int]]:
    # Reuse the engine's deterministic aggregation by replacing probabilities.
    from .engine import TideEngine

    # The bound method below needs only an engine-shaped object; constructing a
    # tiny shim avoids reloading model files and keeps the account deterministic.
    class _AggregationShim:
        config = result.engine_config
        model = type(
            "ModelShim",
            (),
            {
                "spec": type(
                    "SpecShim", (), {"input_bins": result.input_bins}
                )(),
                "class_labels": result.class_labels,
            },
        )()

        _aggregate = TideEngine._aggregate

    used_bins = {item.identity: item.used_bins for item in result.predictions}
    _, windows, stations, audit = _AggregationShim()._aggregate(
        result.observations, result.whole_probabilities, used_bins
    )
    return windows, stations, audit
