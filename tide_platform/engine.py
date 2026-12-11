"""Deterministic batching, window aggregation, and station roll-up."""

from __future__ import annotations

import hashlib
import math
import multiprocessing
import os
import resource
import time
import gc
from copy import copy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Sequence

import numpy as np

from .constants import (
    STATUS_LABELS,
    STATUS_NORMAL,
    STATUS_REJECTED,
    STATUS_VOID,
    Observation,
    Prediction,
)
from .model import TideModel
from .parsing import load_observations

try:
    from threadpoolctl import threadpool_limits
except ImportError:  # pragma: no cover - optional acceleration helper
    from contextlib import nullcontext

    def threadpool_limits(limits: int):  # type: ignore[no-redef]
        return nullcontext()


@dataclass(frozen=True)
class EngineConfig:
    microbatch_size: int = 64
    window_count: int = 8
    small_sample_threshold: int = 5
    whole_chunk_size: int = 256
    probability_rtol: float = 1e-6
    station_share_atol: float = 0.001
    parallel_threshold: int = 8000
    parallel_workers: int = 4


_PARALLEL_MODEL: TideModel | None = None
_PARALLEL_BIN_VALUES: np.ndarray | None = None
_PARALLEL_BIN_COUNTS: np.ndarray | None = None
_EMPTY_VALUES = np.empty(0, dtype=np.int8)
_EMPTY_MASK = np.empty(0, dtype=np.uint8)


def _predict_segment_pair(
    args: tuple[int, int, int, int]
) -> tuple[int, np.ndarray, np.ndarray]:
    start, end, microbatch_size, whole_chunk_size = args
    model = _PARALLEL_MODEL
    bin_values = _PARALLEL_BIN_VALUES
    bin_counts = _PARALLEL_BIN_COUNTS
    if model is None or bin_values is None or bin_counts is None:  # pragma: no cover
        raise RuntimeError("parallel inference worker was not initialized")
    batched = np.zeros(
        (end - start, len(model.class_labels)), dtype=np.float64
    )
    whole = np.zeros_like(batched)
    with threadpool_limits(limits=1):
        cursor = start
        while cursor < end:
            stop = min(end, cursor + microbatch_size)
            batched[cursor - start : stop - start] = model.predict_prepared(
                bin_values[cursor:stop], bin_counts[cursor:stop]
            )
            cursor = stop
        cursor = start
        while cursor < end:
            stop = min(end, cursor + whole_chunk_size)
            whole[cursor - start : stop - start] = model.predict_prepared(
                bin_values[cursor:stop], bin_counts[cursor:stop]
            )
            cursor = stop
    return start, batched, whole


@dataclass(slots=True)
class WindowAggregate:
    window_id: str
    record_count: int
    total_weight: float
    weighted_sum: np.ndarray
    shares: np.ndarray
    class_counts: np.ndarray
    vote_shares: np.ndarray
    valid_positions: int
    position_weight: float
    identities: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "window_id": self.window_id,
            "record_count": self.record_count,
            "total_weight": self.total_weight,
            "weighted_sum": [float(x) for x in self.weighted_sum],
            "shares": [float(x) for x in self.shares],
            "class_counts": [int(x) for x in self.class_counts],
            "vote_shares": [float(x) for x in self.vote_shares],
            "valid_positions": self.valid_positions,
            "position_weight": self.position_weight,
            "identities": self.identities,
        }


@dataclass(slots=True)
class StationAggregate:
    station_id: str
    record_count: int
    rejected_count: int
    void_count: int
    total_weight: float
    weighted_sum: np.ndarray
    shares: np.ndarray
    class_counts: np.ndarray
    vote_shares: np.ndarray
    valid_positions: int
    position_weight: float
    empty: bool
    small_sample: bool
    note: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "station_id": self.station_id,
            "record_count": self.record_count,
            "rejected_count": self.rejected_count,
            "void_count": self.void_count,
            "total_weight": self.total_weight,
            "weighted_sum": [float(x) for x in self.weighted_sum],
            "shares": [float(x) for x in self.shares],
            "class_counts": [int(x) for x in self.class_counts],
            "vote_shares": [float(x) for x in self.vote_shares],
            "valid_positions": self.valid_positions,
            "position_weight": self.position_weight,
            "empty": self.empty,
            "small_sample": self.small_sample,
            "note": self.note,
        }


@dataclass(slots=True)
class RunResult:
    class_labels: tuple[str, ...]
    engine_config: EngineConfig
    input_bins: int
    observations: list[Observation]
    predictions: list[Prediction]
    windows: list[WindowAggregate]
    stations: list[StationAggregate]
    status_counts: dict[str, int]
    raw_status_counts: dict[str, int]
    audit: dict[str, Any]
    batch_consistency: dict[str, Any]
    reconciliation: dict[str, Any]
    summary: dict[str, Any]
    whole_probabilities: dict[str, np.ndarray]
    elapsed_seconds: float
    peak_rss_mib: float


def _window_id(identity: str, window_count: int) -> str:
    digest = hashlib.blake2b(identity.encode("utf-8"), digest_size=8).digest()
    bucket = int.from_bytes(digest, "big") % max(1, window_count)
    return f"W{bucket:04d}"


def _deduplicate(observations: Iterable[Observation]) -> tuple[list[Observation], int]:
    unique: dict[str, Observation] = {}
    raw_rows = 0
    for observation in observations:
        raw_rows += 1
        observation = copy(observation)
        existing = unique.get(observation.identity)
        if existing is None:
            observation.copy_count = 1
            unique[observation.identity] = observation
            continue

        total_copies = existing.copy_count + 1
        if (observation.content_hash, observation.arrival_seq) < (
            existing.content_hash,
            existing.arrival_seq,
        ):
            selected = observation
        else:
            selected = existing
        selected.arrival_seq = min(existing.arrival_seq, observation.arrival_seq)
        selected.copy_count = total_copies
        selected.void_flag = bool(existing.void_flag or observation.void_flag)
        selected.duplicate_flag = bool(
            existing.duplicate_flag or observation.duplicate_flag
        )
        unique[observation.identity] = selected

    records = sorted(unique.values(), key=lambda item: item.identity)
    return records, raw_rows


def _apply_status(observation: Observation) -> None:
    if observation.void_flag:
        observation.status = STATUS_VOID
        observation.status_reason = "记录带作废标记，不参与计权与站位占比"
    elif observation.valid_count <= 0:
        observation.status = STATUS_REJECTED
        observation.status_reason = "整段没有有效位置，拒收且不并入窗口"
    else:
        observation.status = STATUS_NORMAL
        observation.status_reason = ""


def _relative_deviation(
    actual: np.ndarray, reference: np.ndarray
) -> np.ndarray:
    return np.abs(actual - reference) / np.maximum(np.abs(reference), 1e-12)


def _fsum(values: Iterable[float]) -> float:
    return math.fsum(float(value) for value in values)


def peak_rss_mib() -> float:
    """Return this process's high-water RSS (VmHWM resets across exec)."""

    try:
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith("VmHWM:"):
                return int(line.split()[1]) / 1024.0
    except (OSError, ValueError, IndexError):
        pass
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0


def release_memory() -> None:
    """Return freed allocator arenas before fork-based worker pools."""

    gc.collect()
    try:
        import ctypes

        libc = ctypes.CDLL("libc.so.6")
        libc.malloc_trim(0)
    except (OSError, AttributeError):
        pass


def _sum_probabilities(
    predictions: Sequence[Prediction], class_index: int
) -> float:
    ordered = sorted(predictions, key=lambda item: item.identity)
    return _fsum(item.sample_weight * float(item.probabilities[class_index]) for item in ordered)


def _sum_weights(predictions: Sequence[Prediction]) -> float:
    ordered = sorted(predictions, key=lambda item: item.identity)
    return _fsum(item.sample_weight for item in ordered)


def _group_sums(
    predictions: Sequence[Prediction], class_count: int
) -> tuple[np.ndarray, float]:
    ordered = sorted(predictions, key=lambda item: item.identity)
    probability_terms: list[list[float]] = [[] for _ in range(class_count)]
    weight_terms: list[float] = []
    for item in ordered:
        weight = item.sample_weight
        weight_terms.append(weight)
        for class_index in range(class_count):
            probability_terms[class_index].append(
                weight * float(item.probabilities[class_index])
            )
    return (
        np.asarray(
            [_fsum(terms) for terms in probability_terms], dtype=np.float64
        ),
        _fsum(weight_terms),
    )


def _normalise(values: np.ndarray, total: float) -> np.ndarray:
    if total <= 0:
        return np.zeros_like(values, dtype=np.float64)
    return np.asarray(values, dtype=np.float64) / total


def _used_bins(observation: Observation, input_bins: int) -> int:
    valid = observation.valid_mask
    length = int(valid.size)
    if length == 0:
        return 0
    indices = np.flatnonzero(valid)
    if indices.size == 0:
        return 0
    return int(np.unique((indices * input_bins) // length).size)


class TideEngine:
    def __init__(self, model: TideModel, config: EngineConfig | None = None) -> None:
        self.model = model
        self.config = config or EngineConfig()

    def _predict_both(
        self, bin_values: np.ndarray, bin_counts: np.ndarray
    ) -> tuple[np.ndarray, np.ndarray, list[int], list[int]]:
        global _PARALLEL_MODEL, _PARALLEL_BIN_VALUES, _PARALLEL_BIN_COUNTS
        record_count = len(bin_values)
        class_count = len(self.model.class_labels)
        microbatch_size = max(1, self.config.microbatch_size)
        whole_chunk_size = max(1, self.config.whole_chunk_size)
        batches = [
            min(microbatch_size, record_count - start)
            for start in range(0, record_count, microbatch_size)
        ]
        chunks = [
            min(whole_chunk_size, record_count - start)
            for start in range(0, record_count, whole_chunk_size)
        ]

        workers = min(
            max(1, self.config.parallel_workers),
            max(1, os.cpu_count() or 1),
            max(1, math.ceil(record_count / max(1, min(microbatch_size, whole_chunk_size)))),
        )
        if record_count >= 15000:
            workers = min(workers, 3)

        batched = np.zeros((record_count, class_count), dtype=np.float64)
        whole = np.zeros((record_count, class_count), dtype=np.float64)
        if record_count < self.config.parallel_threshold or workers <= 1:
            for start in range(0, record_count, microbatch_size):
                stop = min(record_count, start + microbatch_size)
                batched[start:stop] = self.model.predict_prepared(
                    bin_values[start:stop], bin_counts[start:stop]
                )
            for start in range(0, record_count, whole_chunk_size):
                stop = min(record_count, start + whole_chunk_size)
                whole[start:stop] = self.model.predict_prepared(
                    bin_values[start:stop], bin_counts[start:stop]
                )
            return batched, whole, batches, chunks

        boundary_stride = math.lcm(microbatch_size, whole_chunk_size)
        segment_size = (
            math.ceil(math.ceil(record_count / workers) / boundary_stride)
            * boundary_stride
        )
        tasks = [
            (
                start,
                min(record_count, start + segment_size),
                microbatch_size,
                whole_chunk_size,
            )
            for start in range(0, record_count, segment_size)
        ]
        _PARALLEL_MODEL = self.model
        _PARALLEL_BIN_VALUES = bin_values
        _PARALLEL_BIN_COUNTS = bin_counts
        try:
            context = multiprocessing.get_context("fork")
            with context.Pool(processes=len(tasks)) as pool:
                parts = pool.map(_predict_segment_pair, tasks)
        finally:
            _PARALLEL_MODEL = None
            _PARALLEL_BIN_VALUES = None
            _PARALLEL_BIN_COUNTS = None

        for start, part_batched, part_whole in parts:
            batched[start : start + len(part_batched)] = part_batched
            whole[start : start + len(part_whole)] = part_whole
        return batched, whole, batches, chunks

    def _compare_batches(
        self,
        model_records: Sequence[Observation],
        batched: np.ndarray,
        whole: np.ndarray,
    ) -> dict[str, Any]:
        if not model_records:
            return {
                "passed": True,
                "model_record_count": 0,
                "category_mismatch_count": 0,
                "probability_violation_count": 0,
                "probability_violation_stations": [],
                "probability_violations": [],
                "max_relative_deviation": 0.0,
                "class_value_set": list(self.model.class_labels),
            }

        batched_categories = np.argmax(batched, axis=1)
        whole_categories = np.argmax(whole, axis=1)
        category_mismatch = batched_categories != whole_categories
        relative = _relative_deviation(batched, whole)
        violations_mask = np.any(relative > self.config.probability_rtol, axis=1)
        violation_details: list[dict[str, Any]] = []
        for index in np.flatnonzero(violations_mask):
            observation = model_records[int(index)]
            violation_details.append(
                {
                    "sample_id": observation.sample_id,
                    "station_id": observation.station_id,
                    "depth_band": observation.depth_band,
                    "max_relative_deviation": float(relative[index].max()),
                    "batched": [float(x) for x in batched[index]],
                    "whole": [float(x) for x in whole[index]],
                }
            )

        mismatch_details = [
            {
                "sample_id": model_records[int(index)].sample_id,
                "station_id": model_records[int(index)].station_id,
                "depth_band": model_records[int(index)].depth_band,
                "batched_category": self.model.class_labels[
                    int(batched_categories[index])
                ],
                "whole_category": self.model.class_labels[int(whole_categories[index])],
            }
            for index in np.flatnonzero(category_mismatch)
        ]
        return {
            "passed": bool(
                not np.any(category_mismatch) and not np.any(violations_mask)
            ),
            "model_record_count": len(model_records),
            "category_mismatch_count": int(category_mismatch.sum()),
            "category_mismatches": mismatch_details,
            "probability_violation_count": int(violations_mask.sum()),
            "probability_violation_stations": sorted(
                {
                    item["station_id"]
                    for item in violation_details
                }
            ),
            "probability_violations": violation_details,
            "max_relative_deviation": float(relative.max()) if relative.size else 0.0,
            "relative_tolerance": self.config.probability_rtol,
            "class_value_set": list(self.model.class_labels),
        }

    def _aggregate(
        self,
        observations: Sequence[Observation],
        probabilities: dict[str, np.ndarray],
        used_bins: dict[str, int] | None = None,
    ) -> tuple[
        list[Prediction],
        list[WindowAggregate],
        list[StationAggregate],
        dict[str, int],
    ]:
        labels = self.model.class_labels
        class_count = len(labels)
        used_bins = used_bins or {}
        predictions: list[Prediction] = []
        status_counts = {
            STATUS_NORMAL: 0,
            STATUS_REJECTED: 0,
            STATUS_VOID: 0,
        }

        for observation in observations:
            status_counts[observation.status] += 1
            probability = probabilities.get(
                observation.identity, np.zeros(class_count, dtype=np.float64)
            )
            if observation.status == STATUS_NORMAL:
                category_index = int(np.argmax(probability))
            else:
                category_index = None
            category = labels[category_index] if category_index is not None else None
            contributes = observation.status == STATUS_NORMAL
            window_id = (
                _window_id(observation.identity, self.config.window_count)
                if contributes
                else ""
            )
            predictions.append(
                Prediction(
                    sample_id=observation.sample_id,
                    station_id=observation.station_id,
                    depth_band=observation.depth_band,
                    identity=observation.identity,
                    window_id=window_id,
                    status=observation.status,
                    status_reason=observation.status_reason,
                    category=category,
                    category_index=category_index,
                    probabilities=np.asarray(probability, dtype=np.float64),
                    valid_positions=observation.valid_count,
                    used_bins=used_bins.get(observation.identity, 0),
                    sample_weight=observation.sample_weight,
                    effective_weight=(
                        observation.sample_weight
                        if observation.status == STATUS_NORMAL
                        else 0.0
                    ),
                    valid_weight_sum=(
                        observation.sample_weight * observation.valid_count
                        if observation.status == STATUS_NORMAL
                        else 0.0
                    ),
                    copy_count=observation.copy_count,
                    arrival_seq=observation.arrival_seq,
                    padding_ratio=observation.padding_ratio,
                    metadata={
                        "contributes": contributes,
                        "duplicate_flag": observation.duplicate_flag,
                        "void_flag": observation.void_flag,
                    },
                )
            )

        by_identity = {item.identity: item for item in predictions}
        normal = [
            item for item in predictions if item.status == STATUS_NORMAL
        ]

        windows: list[WindowAggregate] = []
        for bucket in range(max(1, self.config.window_count)):
            window_id = f"W{bucket:04d}"
            members = [item for item in normal if item.window_id == window_id]
            weighted_sum, total_weight = _group_sums(members, class_count)
            class_counts = np.zeros(class_count, dtype=np.int64)
            for item in members:
                if item.category_index is not None:
                    class_counts[item.category_index] += 1
            windows.append(
                WindowAggregate(
                    window_id=window_id,
                    record_count=len(members),
                    total_weight=total_weight,
                    weighted_sum=weighted_sum,
                    shares=_normalise(weighted_sum, total_weight),
                    class_counts=class_counts,
                    vote_shares=_normalise(
                        class_counts.astype(np.float64), float(len(members))
                    ),
                    valid_positions=sum(item.valid_positions for item in members),
                    position_weight=_fsum(
                        item.valid_weight_sum
                        for item in sorted(members, key=lambda item: item.identity)
                    ),
                    identities=sorted(item.identity for item in members),
                )
            )

        stations: list[StationAggregate] = []
        station_ids = sorted({item.station_id for item in predictions})
        for station_id in station_ids:
            all_station = [item for item in predictions if item.station_id == station_id]
            members = [
                item
                for item in all_station
                if item.status == STATUS_NORMAL
            ]
            weighted_sum, total_weight = _group_sums(members, class_count)
            class_counts = np.zeros(class_count, dtype=np.int64)
            for item in members:
                if item.category_index is not None:
                    class_counts[item.category_index] += 1
            record_count = len(members)
            empty = record_count == 0
            small = 0 < record_count < self.config.small_sample_threshold
            if empty:
                note = "空站：没有正常判定记录，占位为空"
            elif small:
                note = f"小样本：仅 {record_count} 条有效记录，占比易受单条记录影响"
            else:
                note = f"{record_count} 条有效记录"
            stations.append(
                StationAggregate(
                    station_id=station_id,
                    record_count=record_count,
                    rejected_count=sum(
                        item.status == STATUS_REJECTED for item in all_station
                    ),
                    void_count=sum(item.status == STATUS_VOID for item in all_station),
                    total_weight=total_weight,
                    weighted_sum=weighted_sum,
                    shares=_normalise(weighted_sum, total_weight),
                    class_counts=class_counts,
                    vote_shares=_normalise(
                        class_counts.astype(np.float64), float(record_count)
                    ),
                    valid_positions=sum(item.valid_positions for item in members),
                    position_weight=_fsum(
                        item.valid_weight_sum
                        for item in sorted(members, key=lambda item: item.identity)
                    ),
                    empty=empty,
                    small_sample=small,
                    note=note,
                )
            )

        # A defensive audit: every contributing record appears in exactly one window.
        membership: dict[str, int] = {}
        for window in windows:
            for identity in window.identities:
                membership[identity] = membership.get(identity, 0) + 1
        contributing = {item.identity for item in normal if item.metadata["contributes"]}
        audit = {
            "contributing_record_count": len(contributing),
            "window_membership_entries": sum(membership.values()),
            "duplicate_window_assignments": sum(
                1 for count in membership.values() if count > 1
            ),
            "missing_window_assignments": len(contributing - set(membership)),
            "unknown_window_assignments": len(set(membership) - contributing),
            "identity_preserved": all(
                by_identity[item.identity].sample_id == item.sample_id
                and by_identity[item.identity].station_id == item.station_id
                for item in predictions
            ),
            "station_record_count": sum(item.record_count for item in stations),
        }
        return predictions, windows, stations, audit

    def run(
        self,
        observations: Sequence[Observation],
        *,
        reconciliation: dict[str, Any] | None = None,
    ) -> RunResult:
        started = time.perf_counter()
        records, raw_rows = _deduplicate(observations)
        for observation in records:
            _apply_status(observation)

        model_records = [item for item in records if item.valid_count > 0]
        ordered = sorted(model_records, key=lambda item: (item.arrival_seq, item.identity))
        bin_values, bin_counts = self.model.prepare_observations(ordered)
        used_bins = {
            observation.identity: int(np.count_nonzero(bin_counts[index]))
            for index, observation in enumerate(ordered)
        }
        # Raw sequences are no longer needed after deterministic per-record
        # preprocessing.  Releasing them lowers the resident pages inherited by
        # fork-based inference workers.
        for observation in records:
            observation.values = _EMPTY_VALUES
            observation.mask = _EMPTY_MASK
            observation.mask_packed = False
            observation.content_hash = ""
        release_memory()

        batched_probabilities, whole_probabilities, batches, whole_chunks = self._predict_both(
            bin_values, bin_counts
        )
        consistency = self._compare_batches(
            ordered, batched_probabilities, whole_probabilities
        )
        consistency["microbatch_count"] = len(batches)
        consistency["microbatch_sizes"] = batches
        consistency["whole_chunk_sizes"] = whole_chunks

        batched_by_identity = {
            observation.identity: batched_probabilities[index]
            for index, observation in enumerate(ordered)
        }
        whole_by_identity = {
            observation.identity: whole_probabilities[index]
            for index, observation in enumerate(ordered)
        }
        predictions, windows, stations, membership_audit = self._aggregate(
            records, batched_by_identity, used_bins
        )

        status_counts = {
            STATUS_NORMAL: sum(item.status == STATUS_NORMAL for item in records),
            STATUS_REJECTED: sum(item.status == STATUS_REJECTED for item in records),
            STATUS_VOID: sum(item.status == STATUS_VOID for item in records),
        }
        copy_count_by_identity = {item.identity: item.copy_count for item in records}
        raw_status_counts = {
            status: sum(
                copy_count_by_identity[item.identity]
                for item in records
                if item.status == status
            )
            for status in (STATUS_NORMAL, STATUS_REJECTED, STATUS_VOID)
        }
        duplicate_copies = raw_rows - len(records)
        expected_station_count = status_counts[STATUS_NORMAL]
        audit = {
            "raw_rows": raw_rows,
            "unique_records": len(records),
            "duplicate_copies_collapsed": duplicate_copies,
            "status_counts": status_counts,
            "raw_status_counts": raw_status_counts,
            "status_sum_unique": sum(status_counts.values()),
            "status_sum_raw": sum(raw_status_counts.values()),
            "coverage_complete_unique": sum(status_counts.values()) == len(records),
            "coverage_complete_raw": sum(raw_status_counts.values()) == raw_rows,
            "expected_station_record_count": expected_station_count,
            "station_record_count_matches": membership_audit["station_record_count"]
            == expected_station_count,
            "duplicate_samples_within_output": len(predictions) - len(
                {item.identity for item in predictions}
            ),
            **membership_audit,
        }

        elapsed = time.perf_counter() - started
        peak_rss = peak_rss_mib()
        summary = {
            "class_labels": list(self.model.class_labels),
            "status_labels": STATUS_LABELS,
            "status_counts": status_counts,
            "raw_status_counts": raw_status_counts,
            "audit": audit,
            "batch_consistency": consistency,
            "reconciliation": reconciliation or {"available": False},
            "window_count": len(windows),
            "station_count": len(stations),
            "station_record_count": sum(item.record_count for item in stations),
            "small_sample_station_count": sum(
                item.small_sample for item in stations
            ),
            "empty_station_count": sum(item.empty for item in stations),
            "elapsed_seconds": elapsed,
            "peak_rss_mib": peak_rss,
        }
        return RunResult(
            class_labels=self.model.class_labels,
            engine_config=self.config,
            input_bins=self.model.spec.input_bins,
            observations=records,
            predictions=predictions,
            windows=windows,
            stations=stations,
            status_counts=status_counts,
            raw_status_counts=raw_status_counts,
            audit=audit,
            batch_consistency=consistency,
            reconciliation=reconciliation or {"available": False},
            summary=summary,
            whole_probabilities=whole_by_identity,
            elapsed_seconds=elapsed,
            peak_rss_mib=peak_rss,
        )

    def run_path(self, path: str | Path) -> RunResult:
        started = time.perf_counter()
        observations = load_observations(path)
        result = self.run(observations)
        total_elapsed = time.perf_counter() - started
        result.summary["inference_elapsed_seconds"] = result.elapsed_seconds
        result.summary["elapsed_seconds"] = total_elapsed
        result.elapsed_seconds = total_elapsed
        return result

    def aggregate_with_probabilities(
        self,
        result: RunResult,
        probabilities: dict[str, np.ndarray],
    ) -> tuple[list[WindowAggregate], list[StationAggregate], dict[str, int]]:
        used_bins = {
            item.identity: item.used_bins for item in result.predictions
        }
        _, windows, stations, audit = self._aggregate(
            result.observations, probabilities, used_bins
        )
        return windows, stations, audit
