"""确定性巡检回传请求生成器。

设计要点：
* 每个接口使用由主种子派生的独立 ``DeterministicRng``，随机调用顺序固定；
* 用并发槽（最小堆）模拟接入队列，自然产生排队等待；
* 依赖调用区间左闭右开、互不越界，可选地让两个资源部分重叠以考验并集拆分；
* 额外注入固定的 SLO 边界样本、并列归因样本与异常样本，供验收复算。
"""

import dataclasses
import heapq

from .config import Config, InterfaceSpec
from .models import DependencyCall, RequestRecord
from .prng import DeterministicRng, MASK64


def _sub_rng(seed: int, index: int) -> DeterministicRng:
    derived = (seed ^ ((index + 1) * 0x9E3779B97F4A7C15)) & MASK64
    return DeterministicRng(derived)


class RequestGenerator:
    def __init__(self, config: Config):
        self.config = config
        self.rng_by_interface = {
            spec.name: _sub_rng(config.seed, idx) for idx, spec in enumerate(config.interfaces)
        }

    def generate(self):
        records = []
        for spec in self.config.interfaces:
            records.extend(self._generate_interface(spec))
        records.sort(key=lambda item: (item.arrival_ms, item.request_id))
        return records

    def _stochastic_budget(self, spec: InterfaceSpec, crafted_count: int) -> int:
        total_weight = sum(item.weight for item in self.config.interfaces)
        share = self.config.target_requests * spec.weight / total_weight
        return max(1, round(share) - crafted_count)

    def _generate_interface(self, spec: InterfaceSpec):
        rng = self.rng_by_interface[spec.name]
        crafted = self._crafted_records(spec)
        valid_crafted = [item for item in crafted if item.crafted_kind != "anomaly"]
        budget = self._stochastic_budget(spec, len(crafted))

        arrivals = []
        clock = 0
        while len(arrivals) < budget:
            clock += rng.exponential_ms(spec.arrival_mean_ms)
            if clock >= self.config.period_ms:
                break
            arrivals.append(clock)

        slots = [0] * spec.concurrency
        heapq.heapify(slots)
        records = []
        seq = 0
        for arrival in arrivals:
            seq += 1
            records.append(self._build_stochastic(spec, rng, arrival, slots, seq))

        records.extend(crafted)
        records.sort(key=lambda item: (item.arrival_ms, item.request_id))
        return records

    def _build_stochastic(self, spec, rng, arrival, slots, seq):
        byte_ratio = 1.0 + rng.rand_int(-int(spec.bytes_jitter * 100), int(spec.bytes_jitter * 100)) / 100.0
        bytes_count = max(1, int(spec.base_bytes * byte_ratio))

        planned_process = (
            spec.process_base_ms
            + rng.jitter(spec.process_jitter_ms)
            + bytes_count // max(1, spec.bytes_per_ms)
        )

        dependency_calls, dependency_span = self._layout_dependencies(spec, rng, planned_process)
        margin = 24
        process_length = max(planned_process, dependency_span + margin * 2)

        slot_free = heapq.heappop(slots)
        process_start = max(arrival, slot_free)
        process_end = process_start + process_length
        dependency_calls = self._place_dependencies(spec, dependency_calls, process_start, process_end, rng)
        heapq.heappush(slots, process_end)

        return RequestRecord(
            request_id=f"{spec.name}-S{seq:05d}",
            interface=spec.name,
            bytes_count=bytes_count,
            arrival_ms=arrival,
            process_start_ms=process_start,
            process_end_ms=process_end,
            dependencies=dependency_calls,
        )

    def _layout_dependencies(self, spec, rng, planned_process):
        durations = []
        for dep in spec.dependencies:
            duration = max(1, dep.mean_ms + rng.jitter(dep.jitter_ms))
            durations.append((dep.resource, duration))
        return durations, sum(duration for _, duration in durations)

    def _place_dependencies(self, spec, durations, process_start, process_end, rng):
        calls = []
        cursor = process_start + 12
        overlap_enabled = rng.next_unit() < spec.overlap_probability
        for index, (resource, duration) in enumerate(durations):
            start = cursor
            if index > 0 and overlap_enabled:
                start = max(process_start + 1, cursor - max(1, duration * 2 // 5))
            end = start + duration
            if end >= process_end:
                end = process_end - 1
                start = max(process_start + 1, end - duration)
            calls.append(DependencyCall(resource=resource, start=start, end=end))
            cursor = end + 8
        return calls

    def _crafted_records(self, spec: InterfaceSpec):
        if spec.kind == "upload":
            return self._upload_crafted(spec)
        if spec.kind == "download":
            return self._download_crafted(spec)
        return []

    def _make_record(self, spec, kind, arrival, queue_ms, exec_ms, dep_specs, bytes_count=5_000_000):
        process_start = arrival + queue_ms
        process_end = process_start + exec_ms + sum(duration for _, duration, _ in dep_specs)
        calls = []
        cursor = process_start + 10
        for resource, duration, offset in dep_specs:
            start = process_start + offset if offset is not None else cursor
            end = start + duration
            calls.append(DependencyCall(resource=resource, start=start, end=end))
            cursor = end
        return RequestRecord(
            request_id=f"{spec.name}-C-{kind}",
            interface=spec.name,
            bytes_count=bytes_count,
            arrival_ms=arrival,
            process_start_ms=process_start,
            process_end_ms=process_end,
            dependencies=calls,
            crafted=True,
            crafted_kind=kind,
        )

    def _upload_crafted(self, spec):
        window = self.config.window_ms
        threshold = spec.slo.threshold_ms
        records = []
        # 恰好落在 SLO 阈值内（端到端 == 阈值）与阈值外（阈值 + 1）的一对样本。
        in_total = threshold
        in_queue, in_dep = 120, 180
        in_exec = in_total - in_queue - in_dep
        records.append(
            self._make_record(spec, "boundary_in", window + 30_000, in_queue, in_exec,
                              [("object_store", in_dep, None)])
        )
        out_queue, out_dep = 120, 180
        out_exec = in_exec + 1
        records.append(
            self._make_record(spec, "boundary_out", window + 60_000, out_queue, out_exec,
                              [("object_store", out_dep, None)])
        )
        # 三种唯一主导归因的超时样本。
        records.append(self._make_record(spec, "timeout_queue", 2 * window + 20_000,
                                         1500, 200, [("object_store", 100, None)]))
        records.append(self._make_record(spec, "timeout_exec", 2 * window + 50_000,
                                         100, 1400, [("object_store", 200, None)]))
        records.append(self._make_record(spec, "timeout_dep", 3 * window + 20_000,
                                         120, 180, [("object_store", 1500, None)]))
        # 异常样本：时刻倒序、依赖越界、开始早于到达。
        bad_arrival = 4 * window + 40_000
        reversal = self._make_record(spec, "anomaly_reversal", bad_arrival, 100, 300,
                                     [("object_store", 80, None)])
        reversal.process_end_ms = reversal.process_start_ms - 50
        records.append(reversal)
        out_of_bounds = self._make_record(spec, "anomaly_dep_oob", 4 * window + 70_000,
                                          100, 300, [("object_store", 80, None)])
        out_of_bounds.dependencies[0] = dataclasses.replace(
            out_of_bounds.dependencies[0], end=out_of_bounds.process_end_ms + 25
        )
        records.append(out_of_bounds)
        negative_queue = self._make_record(spec, "anomaly_negative_queue", 4 * window + 100_000,
                                           100, 300, [("object_store", 80, None)])
        negative_queue.process_start_ms = negative_queue.arrival_ms - 30
        records.append(negative_queue)
        return records

    def _download_crafted(self, spec):
        window = self.config.window_ms
        records = []
        # 两个资源的依赖区间部分重叠，验证并集与按资源拆分。
        overlap = self._make_record(
            spec, "overlap_dep", window + 40_000, 150, 260,
            [("origin_fetch", 600, 20), ("cdn_cache", 600, 380)],
        )
        records.append(overlap)
        records.append(self._make_record(spec, "timeout_exec_dl", 2 * window + 30_000,
                                         120, 1300, [("origin_fetch", 220, None)]))
        # 排队与执行占比差距小于比较精度，应标记并列待复核。
        records.append(self._make_record(spec, "timeout_tie", 3 * window + 30_000,
                                         400, 420, [("origin_fetch", 200, None)]))
        bad = self._make_record(spec, "anomaly_dep_start", 4 * window + 50_000,
                                100, 300, [("origin_fetch", 80, None)])
        bad.dependencies[0] = dataclasses.replace(
            bad.dependencies[0], start=bad.process_start_ms - 15
        )
        records.append(bad)
        return records
