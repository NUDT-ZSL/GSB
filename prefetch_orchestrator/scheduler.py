"""Deterministic overlap scheduler for prefetch and collective communication."""

from __future__ import annotations

from typing import Any, Iterable

from .model import AssembledQueue


def gpu_shards(sample_count: int, gpu_count: int) -> list[int]:
    if gpu_count <= 0:
        raise ValueError("gpu_count must be positive")
    quotient, remainder = divmod(sample_count, gpu_count)
    return [
        quotient + (1 if index < remainder else 0)
        for index in range(gpu_count)
    ]


def _resolved_occupancy(
    batches: tuple[Any, ...],
    resident: Iterable[int],
    gpu_count: int,
) -> tuple[int, list[int]]:
    resident = list(resident)
    buffer_samples = sum(batches[index].sample_count for index in resident)
    gpu_samples = [0 for _ in range(gpu_count)]
    for index in resident:
        shards = gpu_shards(batches[index].sample_count, gpu_count)
        for card, value in enumerate(shards):
            gpu_samples[card] += value
    return buffer_samples, gpu_samples


def _merge_intervals(intervals: list[tuple[int, int]]) -> list[tuple[int, int]]:
    ordered = sorted((start, end) for start, end in intervals if start < end)
    if not ordered:
        return []
    merged = [ordered[0]]
    for start, end in ordered[1:]:
        previous_start, previous_end = merged[-1]
        if start <= previous_end:
            merged[-1] = (previous_start, max(previous_end, end))
        else:
            merged.append((start, end))
    return merged


def _intersections(
    intervals: list[tuple[int, int]],
    window_start: int,
    window_end: int,
) -> list[tuple[int, int]]:
    result: list[tuple[int, int]] = []
    for start, end in intervals:
        left = max(start, window_start)
        right = min(end, window_end)
        if left < right:
            result.append((left, right))
    return _merge_intervals(result)


def _constraints(
    batch_index: int,
    resident: list[int],
    batches: tuple[Any, ...],
    depth: int,
    buffer_capacity: int,
    gpu_capacity_per_card: int,
    gpu_count: int,
) -> tuple[list[str], int, list[int]]:
    buffer_samples, gpu_samples = _resolved_occupancy(
        batches, resident, gpu_count
    )
    reasons: list[str] = []
    if len(resident) + 1 > depth:
        reasons.append("depth_limit")
    batch = batches[batch_index]
    if buffer_samples + batch.sample_count > buffer_capacity:
        reasons.append("buffer_capacity")
    shards = gpu_shards(batch.sample_count, gpu_count)
    if any(
        gpu_samples[card] + shards[card] > gpu_capacity_per_card
        for card in range(gpu_count)
    ):
        reasons.append("gpu_memory_capacity")
    return reasons, buffer_samples, gpu_samples


def simulate_depth(
    queue: AssembledQueue,
    config: dict[str, Any],
    compute_durations: list[int],
    comm_durations: list[int],
    depth: int,
) -> dict[str, Any]:
    """Simulate one prefetch depth over the same assembled queue."""

    batches = queue.batches
    batch_count = len(batches)
    if len(compute_durations) != batch_count:
        raise ValueError("compute_durations length must match batch count")
    if len(comm_durations) != batch_count:
        raise ValueError("comm_durations length must match batch count")
    if depth <= 0:
        raise ValueError("depth must be positive")

    gpu_count = int(config["gpu_count"])
    buffer_capacity = int(config["buffer_capacity_samples"])
    gpu_capacity = int(config["gpu_capacity_per_card_samples"])

    resident: list[int] = []
    jobs: list[dict[str, Any]] = []
    jobs_by_batch: dict[int, dict[str, Any]] = {}
    occupancy_events: list[dict[str, Any]] = []
    block_events: list[dict[str, Any]] = []
    idle_segments_all: list[dict[str, Any]] = []
    next_load = 0
    loader_end = 0
    buffer_peak = 0
    gpu_peak = [0 for _ in range(gpu_count)]
    cap_hit_events: list[dict[str, Any]] = []

    def snapshot() -> tuple[int, list[int]]:
        return _resolved_occupancy(batches, resident, gpu_count)

    def note_peak(
        before_buffer: int,
        before_gpu: list[int],
        after_buffer: int,
        after_gpu: list[int],
    ) -> None:
        nonlocal buffer_peak, gpu_peak
        buffer_peak = max(buffer_peak, after_buffer)
        gpu_peak = [max(current, value) for current, value in zip(gpu_peak, after_gpu)]

    def reserve(
        batch_index: int,
        start: int,
        finish: int,
        origin_step: int,
        kind: str,
    ) -> dict[str, Any]:
        nonlocal next_load, loader_end
        before_buffer, before_gpu = snapshot()
        resident.append(batch_index)
        after_buffer, after_gpu = snapshot()
        note_peak(before_buffer, before_gpu, after_buffer, after_gpu)
        job = {
            "batch_index": batch_index,
            "batch_id": batches[batch_index].batch_id,
            "consume_step": batch_index,
            "origin_step": origin_step,
            "kind": kind,
            "start": start,
            "finish": finish,
            "duration": finish - start,
            "readiness": batches[batch_index].readiness,
            "sample_count": batches[batch_index].sample_count,
            "finish_not_before_readiness": finish >= batches[batch_index].readiness,
        }
        jobs.append(job)
        jobs_by_batch[batch_index] = job
        loader_end = finish
        next_load = max(next_load, batch_index + 1)
        hit_buffer = after_buffer == buffer_capacity
        hit_gpu = [
            after_gpu[card] == gpu_capacity for card in range(gpu_count)
        ]
        event = {
            "time": start,
            "step": origin_step,
            "batch_id": batches[batch_index].batch_id,
            "batch_index": batch_index,
            "kind": kind,
            "buffer_before_samples": before_buffer,
            "buffer_after_samples": after_buffer,
            "gpu_before_samples": before_gpu,
            "gpu_after_samples": after_gpu,
            "buffer_capacity_samples": buffer_capacity,
            "gpu_capacity_per_card_samples": gpu_capacity,
            "reached_buffer_cap": hit_buffer,
            "reached_gpu_cap_cards": [
                card for card, reached in enumerate(hit_gpu) if reached
            ],
        }
        occupancy_events.append(event)
        if hit_buffer or any(hit_gpu):
            cap_hit_events.append(dict(event))
        return job

    def consume(batch_index: int, time: int) -> dict[str, Any]:
        before_buffer, before_gpu = snapshot()
        resident.remove(batch_index)
        after_buffer, after_gpu = snapshot()
        event = {
            "time": time,
            "step": batch_index,
            "batch_id": batches[batch_index].batch_id,
            "batch_index": batch_index,
            "kind": "consume",
            "buffer_before_samples": before_buffer,
            "buffer_after_samples": after_buffer,
            "gpu_before_samples": before_gpu,
            "gpu_after_samples": after_gpu,
            "buffer_capacity_samples": buffer_capacity,
            "gpu_capacity_per_card_samples": gpu_capacity,
            "reached_buffer_cap": False,
            "reached_gpu_cap_cards": [],
        }
        occupancy_events.append(event)
        return event

    warmup_deferred: list[dict[str, Any]] = []
    t = 0
    for batch_index in range(min(1, batch_count)):
        batch = batches[batch_index]
        start = max(t, batch.readiness)
        reasons, buffer_samples, gpu_samples = _constraints(
            batch_index,
            resident,
            batches,
            depth,
            buffer_capacity,
            gpu_capacity,
            gpu_count,
        )
        if reasons:
            event = {
                "time": start,
                "step": -1,
                "phase": "warmup",
                "batch_id": batch.batch_id,
                "batch_index": batch_index,
                "constraints": reasons,
                "buffer_samples": buffer_samples,
                "gpu_samples": gpu_samples,
            }
            block_events.append(event)
            warmup_deferred.append(event)
            break
        finish = start + batch.load_duration
        reserve(batch_index, start, finish, -1, "warmup")
        t = finish
    warmup_end = t

    step_records: list[dict[str, Any]] = []
    last_step_end = warmup_end

    for step in range(batch_count):
        batch = batches[step]
        current_job = jobs_by_batch.get(step)
        emergency = False
        if current_job is None:
            start = max(last_step_end, loader_end, batch.readiness)
            reasons, buffer_samples, gpu_samples = _constraints(
                step,
                resident,
                batches,
                depth,
                buffer_capacity,
                gpu_capacity,
                gpu_count,
            )
            if reasons:
                raise RuntimeError(
                    f"step {step} cannot load its current batch: {reasons}"
                )
            finish = start + batch.load_duration
            current_job = reserve(step, start, finish, -2, "starvation_load")
            emergency = True

        base_wait_point = max(last_step_end, batch.readiness)
        step_start = max(base_wait_point, current_job["finish"])
        starvation_wait = max(0, step_start - base_wait_point)

        consume_event = consume(step, step_start)
        compute_duration = compute_durations[step]
        comm_start = step_start + compute_duration
        comm_end = comm_start + comm_durations[step]

        gap_jobs: list[dict[str, Any]] = []
        idle_segments: list[dict[str, Any]] = []
        deferred_batches: list[dict[str, Any]] = []
        cursor = comm_start

        def add_idle(
            start: int,
            end: int,
            reason: str,
            constraints: list[str] | None,
            batch_index: int | None,
        ) -> None:
            if start >= end:
                return
            item = {
                "start": start,
                "end": end,
                "duration": end - start,
                "reason": reason,
                "constraints": constraints or [],
                "batch_id": (
                    batches[batch_index].batch_id
                    if batch_index is not None
                    else None
                ),
                "step": step,
            }
            idle_segments.append(item)
            idle_segments_all.append(dict(item))
            if constraints:
                block_events.append(
                    {
                        "time": start,
                        "step": step,
                        "phase": "comm_gap",
                        "batch_id": item["batch_id"],
                        "batch_index": batch_index,
                        "constraints": list(constraints),
                        "idle_end": end,
                    }
                )

        while cursor < comm_end:
            if loader_end > cursor:
                cursor = min(loader_end, comm_end)
                continue

            if next_load >= batch_count:
                add_idle(
                    cursor,
                    comm_end,
                    "no_pending_batch",
                    None,
                    None,
                )
                break

            next_batch = batches[next_load]
            earliest = max(cursor, next_batch.readiness)
            if earliest >= comm_end:
                add_idle(
                    cursor,
                    comm_end,
                    "batch_not_ready_before_gap_end",
                    None,
                    next_load,
                )
                deferred_batches.append(
                    {
                        "batch_id": next_batch.batch_id,
                        "batch_index": next_load,
                        "status": "blocked",
                        "constraints": [],
                        "reason": "batch_not_ready_before_gap_end",
                        "readiness": next_batch.readiness,
                        "earliest_start": earliest,
                    }
                )
                break

            if earliest > cursor:
                add_idle(
                    cursor,
                    earliest,
                    "batch_not_ready",
                    None,
                    next_load,
                )
                deferred_batches.append(
                    {
                        "batch_id": next_batch.batch_id,
                        "batch_index": next_load,
                        "status": "wait_then_loaded",
                        "constraints": [],
                        "reason": "batch_not_ready",
                        "readiness": next_batch.readiness,
                        "earliest_start": earliest,
                    }
                )
                cursor = earliest

            reasons, buffer_samples, gpu_samples = _constraints(
                next_load,
                resident,
                batches,
                depth,
                buffer_capacity,
                gpu_capacity,
                gpu_count,
            )
            if reasons:
                add_idle(
                    cursor,
                    comm_end,
                    "capacity_blocked",
                    reasons,
                    next_load,
                )
                deferred_batches.append(
                    {
                        "batch_id": next_batch.batch_id,
                        "batch_index": next_load,
                        "status": "blocked",
                        "constraints": reasons,
                        "reason": "capacity_blocked",
                        "readiness": next_batch.readiness,
                        "earliest_start": cursor,
                        "buffer_samples": buffer_samples,
                        "gpu_samples": gpu_samples,
                    }
                )
                break

            finish = cursor + next_batch.load_duration
            job = reserve(next_load, cursor, finish, step, "comm_gap_prefetch")
            gap_jobs.append(job)

        all_prefetch_intervals = [
            (job["start"], job["finish"])
            for job in jobs
            if job["start"] < comm_end and job["finish"] > comm_start
        ]
        overlap_intervals = _intersections(
            all_prefetch_intervals,
            comm_start,
            comm_end,
        )
        overlap_duration = sum(end - start for start, end in overlap_intervals)
        idle_duration = sum(item["duration"] for item in idle_segments)
        if overlap_duration + idle_duration != comm_end - comm_start:
            raise RuntimeError(
                f"communication accounting mismatch at step {step}: "
                f"{overlap_duration}+{idle_duration} != "
                f"{comm_end - comm_start}"
            )
        arrival_idle = sum(
            item["duration"]
            for item in idle_segments
            if item["reason"]
            in {"batch_not_ready", "batch_not_ready_before_gap_end"}
        )
        capacity_idle = sum(
            item["duration"]
            for item in idle_segments
            if item["reason"] == "capacity_blocked"
        )
        drain_idle = sum(
            item["duration"]
            for item in idle_segments
            if item["reason"] == "no_pending_batch"
        )
        actionable_idle = arrival_idle + capacity_idle

        inserted_sample_count = sum(job["sample_count"] for job in gap_jobs)
        current_prefetch = {
            "batch_id": batch.batch_id,
            "start": current_job["start"],
            "finish": current_job["finish"],
            "duration": current_job["duration"],
            "readiness": batch.readiness,
            "origin": current_job["kind"],
            "finish_not_before_readiness": (
                current_job["finish"] >= batch.readiness
            ),
        }

        prefetch_starts = [current_job["start"]] + [
            job["start"] for job in gap_jobs
        ]
        prefetch_ends = [current_job["finish"]] + [
            job["finish"] for job in gap_jobs
        ]
        prefetch_window = {
            "start": min(prefetch_starts),
            "end": max(prefetch_ends),
        }
        window_intersection = _intersections(
            [(prefetch_window["start"], prefetch_window["end"])],
            comm_start,
            comm_end,
        )

        after_gap_buffer, after_gap_gpu = snapshot()
        step_record = {
            "step": step,
            "consume": {
                "batch_id": batch.batch_id,
                "sample_count": batch.sample_count,
                "readiness": batch.readiness,
                "consume_time": step_start,
                "source_terminal_ids": list(batch.source_terminal_ids),
                "segment_ids": list(batch.segment_ids),
                "recording_ids": list(batch.recording_ids),
                "samples": [sample.to_dict() for sample in batch.samples],
            },
            "compute": {
                "start": step_start,
                "end": comm_start,
                "duration": compute_duration,
            },
            "comm": {
                "start": comm_start,
                "end": comm_end,
                "duration": comm_end - comm_start,
                "step_comm_duration": comm_durations[step],
            },
            "prefetch": {
                "window": prefetch_window,
                "window_intersection_with_comm": [
                    {"start": start, "end": end, "duration": end - start}
                    for start, end in window_intersection
                ],
                "current_batch": current_prefetch,
                "gap_jobs": [
                    {
                        "batch_id": job["batch_id"],
                        "start": job["start"],
                        "finish": job["finish"],
                        "duration": job["duration"],
                        "sample_count": job["sample_count"],
                    }
                    for job in gap_jobs
                ],
                "inserted_sample_count": inserted_sample_count,
                "deferred_batches": deferred_batches,
                "emergency_current_batch_load": emergency,
            },
            "overlap": {
                "prefetch_intervals": [
                    {"start": start, "end": end, "duration": end - start}
                    for start, end in overlap_intervals
                ],
                "duration": overlap_duration,
                "idle_duration": idle_duration,
                "actionable_idle_duration": actionable_idle,
                "arrival_idle_duration": arrival_idle,
                "capacity_idle_duration": capacity_idle,
                "drain_idle_duration": drain_idle,
                "idle_segments": idle_segments,
                "active_prefetch_batch_ids": sorted(
                    {
                        job["batch_id"]
                        for job in jobs
                        if job["start"] < comm_end and job["finish"] > comm_start
                    }
                ),
            },
            "occupancy": {
                "after_consume_buffer_samples": consume_event[
                    "buffer_after_samples"
                ],
                "after_consume_gpu_samples": consume_event[
                    "gpu_after_samples"
                ],
                "after_gap_buffer_samples": after_gap_buffer,
                "after_gap_gpu_samples": after_gap_gpu,
                "buffer_capacity_samples": buffer_capacity,
                "gpu_capacity_per_card_samples": gpu_capacity,
            },
            "starvation_wait": starvation_wait,
        }
        step_records.append(step_record)
        last_step_end = comm_end

    comm_total = sum(comm_durations)
    comm_overlap_total = sum(step["overlap"]["duration"] for step in step_records)
    comm_uncovered_total = sum(
        step["overlap"]["idle_duration"] for step in step_records
    )
    comm_idle_total = sum(
        step["overlap"]["actionable_idle_duration"] for step in step_records
    )
    arrival_idle_total = sum(
        step["overlap"]["arrival_idle_duration"] for step in step_records
    )
    capacity_idle_total = sum(
        step["overlap"]["capacity_idle_duration"] for step in step_records
    )
    drain_idle_total = sum(
        step["overlap"]["drain_idle_duration"] for step in step_records
    )
    starvation_idle_total = sum(step["starvation_wait"] for step in step_records)
    total_idle = comm_idle_total + starvation_idle_total

    for job in jobs:
        if not job["finish_not_before_readiness"]:
            raise RuntimeError(
                f"prefetch completion before readiness for {job['batch_id']}"
            )

    metrics = {
        "depth": depth,
        "comm_total_duration": comm_total,
        "comm_overlap_duration": comm_overlap_total,
        "comm_uncovered_duration": comm_uncovered_total,
        "comm_idle_duration": comm_idle_total,
        "arrival_idle_duration": arrival_idle_total,
        "capacity_idle_duration": capacity_idle_total,
        "drain_idle_duration": drain_idle_total,
        "starvation_idle_duration": starvation_idle_total,
        "total_idle_duration": total_idle,
        "comm_overlap_permille": (
            (comm_overlap_total * 1000) // comm_total if comm_total else 0
        ),
        "buffer_peak_samples": buffer_peak,
        "gpu_peak_per_card_samples": max(gpu_peak) if gpu_peak else 0,
        "buffer_capacity_samples": buffer_capacity,
        "gpu_capacity_per_card_samples": gpu_capacity,
        "capacity_ok": (
            buffer_peak <= buffer_capacity
            and all(value <= gpu_capacity for value in gpu_peak)
        ),
        "prefetch_job_count": len(jobs),
        "prefetch_sample_count": sum(job["sample_count"] for job in jobs),
        "comm_gap_inserted_sample_count": sum(
            job["sample_count"]
            for job in jobs
            if job["kind"] == "comm_gap_prefetch"
        ),
        "capacity_block_event_count": len(block_events),
        "warmup_end": warmup_end,
        "timeline_end": last_step_end,
    }

    return {
        "depth": depth,
        "metrics": metrics,
        "warmup": {
            "end": warmup_end,
            "deferred_batches": warmup_deferred,
        },
        "steps": step_records,
        "load_jobs": jobs,
        "occupancy_events": occupancy_events,
        "cap_hit_events": cap_hit_events,
        "block_events": block_events,
        "idle_segments": idle_segments_all,
        "gpu_capacity_per_card_samples": gpu_capacity,
        "buffer_capacity_samples": buffer_capacity,
    }
