"""单进程确定性离散事件内核。

虚拟时钟单位为微秒（整数）。内核包含三条并发推进的逻辑管线（在同一事件
循环中按时间确定性交织）：

1. 读取/多级预取管线：``READ_COMPLETE`` 把样本放入第 0 级队列，
   相邻队列之间由 mover 事件逐级搬运，训练步从最后一级队列按消费顺序出队；
2. 背压控制器：每次状态变更后评估队列水位与已分配字节，触发/恢复上游暂停；
3. 反向计算 + 梯度桶通信：反向区间内按脚本偏移产生 ``BUCKET_READY``，
   通信引擎只调度已就绪桶，按通信批次配置 FIFO 成批发送。

内核不使用随机数；相同输入与快照必然得到相同事件序列。
"""
from __future__ import annotations

import heapq
from dataclasses import asdict, dataclass, field
from typing import Any

from . import CHECKPOINT_SCHEMA
from .workspace import ScenarioBundle


def ceil_div(numerator: int, denominator: int) -> int:
    return (numerator + denominator - 1) // denominator


@dataclass
class SampleItem:
    order_index: int
    sample_id: str
    shard_id: str
    local_index: int
    nbytes: int
    channels: int
    points: int
    array: Any = None
    enqueue_times: dict[int, int] = field(default_factory=dict)

    def ref(self) -> dict[str, Any]:
        return {
            "order_index": self.order_index,
            "sample_id": self.sample_id,
            "shard_id": self.shard_id,
            "local_index": self.local_index,
            "nbytes": self.nbytes,
            "channels": self.channels,
            "points": self.points,
            "enqueue_times": {str(level): int(when)
                              for level, when in self.enqueue_times.items()},
        }


@dataclass
class StepRuntime:
    step_index: int
    planned_start: int | None = None
    consume_time: int | None = None
    sample_wait_start: int | None = None
    forward_start: int | None = None
    forward_end: int | None = None
    backward_start: int | None = None
    backward_end: int | None = None
    backward_done: bool = False
    consumed_refs: list[dict[str, Any]] = field(default_factory=list)
    hit_count: int = 0
    water_at_start: dict[str, int] = field(default_factory=dict)
    water_after_consume: dict[str, int] = field(default_factory=dict)
    join_time: int | None = None
    optimizer_scheduled: bool = False
    finalized: bool = False


class KernelEngine:
    """确定性预取/通信重叠内核。"""

    def __init__(self, bundle: ScenarioBundle, *, interrupt: dict[str, Any] | None = None):
        self.bundle = bundle
        self.manifest = bundle.manifest
        self.config = bundle.config
        self.script = bundle.script
        self.interrupt = interrupt

        self.now = 0
        self.heap: list[tuple] = []
        self._seq = 0
        self._trace_seq = 0
        self.trace: list[dict[str, Any]] = []
        self.announce_start = True

        self.queue_specs: list[dict[str, Any]] = self.manifest["queues"]
        self.queue_names = [q["name"] for q in self.queue_specs]
        self.queues: dict[str, list[SampleItem]] = {name: [] for name in self.queue_names}
        self.movers: list[SampleItem | None] = [None] * (len(self.queue_names) - 1)

        self.total_samples = int(self.manifest["total_samples"])
        self._validate_script_sequence()

        self.reader_next = 0
        self.reader_inflight: int | None = None
        self.reader_reserved = 0
        self.consume_cursor = 0
        self.waiting_step: int | None = None
        self.checkout: dict[int, list[SampleItem]] = {}

        self.step_rt: dict[int, StepRuntime] = {
            int(step["step_index"]): StepRuntime(step_index=int(step["step_index"]))
            for step in self.script["steps"]
        }
        self.step_records: list[dict[str, Any]] = []
        self._restored_record_count = 0

        self.buckets: dict[str, dict[str, Any]] = {}
        for step in self.script["steps"]:
            for bucket in step["buckets"]:
                key = f"{step['step_index']}::{bucket['bucket_id']}"
                partition = next(
                    b for b in self.manifest["gradient_buckets"]
                    if b["bucket_id"] == bucket["bucket_id"]
                )
                self.buckets[key] = {
                    "key": key,
                    "step_index": int(step["step_index"]),
                    "bucket_id": bucket["bucket_id"],
                    "order": int(bucket["order"]),
                    "params_bytes": int(partition["params_bytes"]),
                    "ready_offset_us": int(bucket["ready_offset_us"]),
                    "ready": False,
                    "ready_at_us": None,
                    "comm_status": "pending",
                    "comm_start_us": None,
                    "comm_end_us": None,
                    "comm_duration_us": None,
                    "batch_id": None,
                }

        self.comm_queue: list[dict[str, Any]] = []
        self.comm_free_at = 0
        self.comm_current_batch: str | None = None
        self.comm_batch_seq = 0

        self.bp_active = False
        self.bp_pause: dict[str, Any] | None = None
        self.bp_events: list[dict[str, Any]] = []
        self.bp_pause_count = 0
        self.max_allocated_bytes = 0

        self.stop_reason: str | None = None
        self.interrupt_fired = False
        self.interrupt_point: dict[str, Any] | None = None
        self._snapshot: dict[str, Any] | None = None

        self._kickoff()

    # ------------------------------------------------------------------ 初始化
    def _validate_script_sequence(self) -> None:
        expected = 0
        for step in self.script["steps"]:
            indices = list(step["sample_order_indices"])
            if indices != list(range(expected, expected + len(indices))):
                raise ValueError(
                    f"step {step['step_index']} 的样本顺序切片不连续: {indices}，"
                    f"期望从 {expected} 开始"
                )
            expected += len(indices)
        if expected != self.total_samples:
            raise ValueError(f"事件脚本样本总数 {expected} 与清单 {self.total_samples} 不一致")
        order_ids = self.manifest["consumption_order"]
        if len(order_ids) != self.total_samples:
            raise ValueError("consumption_order 长度与 total_samples 不一致")

    def _kickoff(self) -> None:
        self.schedule(0, "STEP_START", {"step": 0})
        self.pump_pipeline(0)

    # ------------------------------------------------------------------ 基础工具
    def schedule(self, time_us: int, kind: str, payload: dict[str, Any]) -> None:
        self._seq += 1
        heapq.heappush(self.heap, (int(time_us), self._seq, kind, payload))

    def emit(self, event: str, time_us: int, **data: Any) -> dict[str, Any]:
        self._trace_seq += 1
        record = {"seq": self._trace_seq, "t_us": int(time_us), "event": event, **data}
        self.trace.append(record)
        return record

    def queue_spec(self, name: str) -> dict[str, Any]:
        return next(q for q in self.queue_specs if q["name"] == name)

    def waters(self) -> dict[str, int]:
        return {name: len(items) for name, items in self.queues.items()}

    def allocated_bytes(self) -> int:
        total = sum(item.nbytes for items in self.queues.values() for item in items)
        total += sum(mover.nbytes for mover in self.movers if mover is not None)
        total += sum(item.nbytes for items in self.checkout.values() for item in items)
        return total

    def _update_peak(self) -> None:
        self.max_allocated_bytes = max(self.max_allocated_bytes, self.allocated_bytes())

    def _item_from_ref(self, ref: dict[str, Any], *, load_array: bool) -> SampleItem:
        array = self.bundle.load_sample_array(ref) if load_array else None
        return SampleItem(
            order_index=int(ref["order_index"]),
            sample_id=ref["sample_id"],
            shard_id=ref["shard_id"],
            local_index=int(ref["local_index"]),
            nbytes=int(ref["nbytes"]),
            channels=int(ref["channels"]),
            points=int(ref["points"]),
            array=array,
            enqueue_times={int(k): int(v) for k, v in ref.get("enqueue_times", {}).items()},
        )

    # ------------------------------------------------------------------ 主循环
    def run(self) -> dict[str, Any]:
        if self.announce_start:
            self.emit("run_start", 0, scenario=self.bundle.name,
                      seed=self.bundle.manifest["seed"],
                      total_samples=self.total_samples, step_count=len(self.script["steps"]))
        guard = 0
        while self.heap:
            guard += 1
            if guard > 10_000_000:
                raise RuntimeError("事件循环超过保护上限")
            if self.interrupt is not None and not self.interrupt_fired:
                top = self.heap[0]
                if self._interrupt_matches(top):
                    self.interrupt_fired = True
                    self.stop_reason = "interrupt"
                    self.interrupt_point = {
                        "t_us": top[0], "kind": top[2], "payload": top[3],
                    }
                    self._snapshot = self.snapshot()
                    break
            time_us, _seq, kind, payload = heapq.heappop(self.heap)
            self.now = time_us
            self._dispatch(kind, payload)
        if self.stop_reason is None:
            all_finalized = all(rt.finalized for rt in self.step_rt.values())
            if not all_finalized or self.consume_cursor != self.total_samples:
                unfinished = [
                    step for step, rt in sorted(self.step_rt.items()) if not rt.finalized
                ]
                raise RuntimeError(
                    "事件堆已耗尽但训练未完成（疑似队列/背压死锁）: "
                    f"now={self.now}us consume_cursor={self.consume_cursor}/"
                    f"{self.total_samples} unfinished_steps={unfinished} "
                    f"waiting_step={self.waiting_step} bp_active={self.bp_active} "
                    f"bp_pause={self.bp_pause and self.bp_pause['pause_id']} "
                    f"reader_next={self.reader_next} inflight={self.reader_inflight} "
                    f"waters={self.waters()} pending_heap={len(self.heap)}"
                )
            self.stop_reason = "completed"
            self.emit("run_complete", self.now,
                     consume_cursor=self.consume_cursor,
                     step_records=len(self.step_records),
                     max_allocated_bytes=self.max_allocated_bytes)
        return self.result()

    def _interrupt_matches(self, event: tuple) -> bool:
        spec = self.interrupt or {}
        kind, payload = event[2], event[3]
        if spec.get("target_event") == "bucket_ready":
            return (
                kind == "BUCKET_READY"
                and payload.get("step") == spec.get("target_step")
                and payload.get("bucket_id") == spec.get("target_bucket")
            )
        if spec.get("target_event") == "step_start":
            return kind == "STEP_START" and payload.get("step") == spec.get("target_step")
        return False

    def _dispatch(self, kind: str, payload: dict[str, Any]) -> None:
        handler = {
            "STEP_START": self._on_step_start,
            "FORWARD_DONE": self._on_forward_done,
            "BACKWARD_DONE": self._on_backward_done,
            "BUCKET_READY": self._on_bucket_ready,
            "COMM_BUCKET_DONE": self._on_comm_bucket_done,
            "COMM_ENGINE_FREE": self._on_comm_engine_free,
            "OPTIMIZER_DONE": self._on_optimizer_done,
            "READ_COMPLETE": self._on_read_complete,
            "MOVE_COMPLETE": self._on_move_complete,
        }.get(kind)
        if handler is None:
            raise RuntimeError(f"未知事件类型 {kind}")
        handler(payload)

    def result(self) -> dict[str, Any]:
        return {
            "scenario": self.bundle.name,
            "stop_reason": self.stop_reason,
            "interrupt_point": self.interrupt_point,
            "trace": self.trace,
            "step_records": self.step_records,
            "new_step_records": self.step_records[self._restored_record_count:]
            if self._restored_record_count else self.step_records,
            "bp_events": self.bp_events,
            "new_bp_events": self.bp_events[self._restored_bp_count:]
            if hasattr(self, "_restored_bp_count") else self.bp_events,
            "snapshot": self._snapshot,
            "consume_cursor": self.consume_cursor,
            "total_samples": self.total_samples,
            "max_allocated_bytes": self.max_allocated_bytes,
            "budget_bytes": int(self.config["memory"]["budget_bytes"]),
            "waters_final": self.waters(),
        }

    # ------------------------------------------------------------------ 管线调度
    def pump_pipeline(self, time_us: int) -> None:
        self._maybe_schedule_reader(time_us)
        for level_from in range(len(self.movers)):
            self._maybe_schedule_mover(level_from, time_us)

    def _maybe_schedule_reader(self, time_us: int) -> None:
        if self.reader_inflight is not None or self.bp_active:
            return
        index = self.reader_next
        if index >= self.total_samples:
            return
        meta = self.bundle.sample_meta(index)
        first_in_shard = meta["local_index"] == 0
        read_duration = int(self.config["timing"]["read_us_per_sample"]) + (
            int(self.config["timing"]["shard_open_us"]) if first_in_shard else 0
        )
        q0_name = self.queue_names[0]
        q0_spec = self.queue_spec(q0_name)
        if len(self.queues[q0_name]) >= int(q0_spec["capacity_samples"]):
            return
        held = self.allocated_bytes()
        if held + int(meta["nbytes"]) > int(self.config["memory"]["budget_bytes"]):
            self._activate_pause(
                time_us,
                [{
                    "code": "MEM_BUDGET",
                    "kind": "memory",
                    "bytes": held,
                    "threshold": int(self.config["memory"]["threshold_bytes"]),
                    "budget": int(self.config["memory"]["budget_bytes"]),
                    "projected_bytes": held + int(meta["nbytes"]),
                    "detail": "hard_gate",
                }],
                event="reader_hard_gate",
                waters=self.waters(), bytes_total=held,
            )
            return
        self.reader_inflight = index
        self.reader_reserved += int(meta["nbytes"])
        self.emit("read_start", time_us, order_index=index, sample_id=meta["sample_id"],
                  shard_id=meta["shard_id"], read_duration_us=read_duration,
                  completes_at_us=time_us + read_duration)
        self.schedule(time_us + read_duration, "READ_COMPLETE",
                      {"order_index": index, "read_duration_us": read_duration})

    def _maybe_schedule_mover(self, level_from: int, time_us: int) -> None:
        if self.movers[level_from] is not None:
            return
        src_name = self.queue_names[level_from]
        dst_name = self.queue_names[level_from + 1]
        src = self.queues[src_name]
        dst = self.queues[dst_name]
        dst_capacity = int(self.queue_spec(dst_name)["capacity_samples"])
        if not src or len(dst) >= dst_capacity:
            return
        item = src.pop(0)
        self.movers[level_from] = item
        duration = int(self.config["timing"]["decode_us_per_sample"])
        self.emit("dequeue", time_us, queue=src_name, level=level_from,
                  order_index=item.order_index, sample_id=item.sample_id,
                  reason="stage_move", water_after=len(src),
                  moves_to=dst_name)
        self.schedule(time_us + duration, "MOVE_COMPLETE",
                      {"level_from": level_from, "order_index": item.order_index,
                       "duration_us": duration})

    def _on_read_complete(self, payload: dict[str, Any]) -> None:
        index = int(payload["order_index"])
        if index != self.reader_next or index != self.reader_inflight:
            raise RuntimeError(f"READ_COMPLETE 位点错乱: payload={payload}, "
                               f"next={self.reader_next}, inflight={self.reader_inflight}")
        meta = self.bundle.sample_meta(index)
        self.reader_inflight = None
        self.reader_reserved -= int(meta["nbytes"])
        array = self.bundle.load_sample_array(meta)
        item = SampleItem(
            order_index=index, sample_id=meta["sample_id"], shard_id=meta["shard_id"],
            local_index=int(meta["local_index"]), nbytes=int(meta["nbytes"]),
            channels=int(meta["channels"]),
            points=int(meta.get("points", meta.get("points_per_channel"))),
            array=array,
        )
        item.enqueue_times[0] = self.now
        q0_name = self.queue_names[0]
        self.queues[q0_name].append(item)
        self.reader_next += 1
        self.emit("enqueue", self.now, queue=q0_name, level=0,
                  order_index=index, sample_id=item.sample_id, shard_id=item.shard_id,
                  nbytes=item.nbytes, water_after=len(self.queues[q0_name]),
                  event_source="shard_read")
        self._update_peak()
        self.evaluate_backpressure(self.now, "read_complete")
        self.pump_pipeline(self.now)

    def _on_move_complete(self, payload: dict[str, Any]) -> None:
        level_from = int(payload["level_from"])
        item = self.movers[level_from]
        if item is None or item.order_index != int(payload["order_index"]):
            raise RuntimeError(f"MOVE_COMPLETE 搬运状态错乱: {payload}")
        self.movers[level_from] = None
        level_to = level_from + 1
        dst_name = self.queue_names[level_to]
        item.enqueue_times[level_to] = self.now
        self.queues[dst_name].append(item)
        self.emit("enqueue", self.now, queue=dst_name, level=level_to,
                  order_index=item.order_index, sample_id=item.sample_id,
                  shard_id=item.shard_id, nbytes=item.nbytes,
                  water_after=len(self.queues[dst_name]), event_source="stage_decode")
        self._update_peak()
        if level_to == len(self.queue_names) - 1:
            self._try_consume_waiting(self.now)
        self.evaluate_backpressure(self.now, "move_complete")
        self.pump_pipeline(self.now)

    # ------------------------------------------------------------------ 训练步
    def _on_step_start(self, payload: dict[str, Any]) -> None:
        step = int(payload["step"])
        rt = self.step_rt[step]
        rt.planned_start = self.now
        rt.water_at_start = self.waters()
        spec = self.script["steps"][step]
        need = len(spec["sample_order_indices"])
        last_name = self.queue_names[-1]
        self.emit("step_begin", self.now, step=step, step_id=spec["step_id"],
                  accum_group=spec["accum_group"], accum_pos=spec["accum_pos"],
                  accum_size=spec["accum_size"], need_samples=need,
                  queue_water=dict(rt.water_at_start))
        if len(self.queues[last_name]) >= need:
            self._consume_step_samples(step, self.now)
        else:
            rt.sample_wait_start = self.now
            self.waiting_step = step
            self.emit("step_wait_samples_start", self.now, step=step, need=need,
                      last_queue=last_name,
                      water_last=len(self.queues[last_name]))

    def _try_consume_waiting(self, time_us: int) -> None:
        step = self.waiting_step
        if step is None:
            return
        spec = self.script["steps"][step]
        need = len(spec["sample_order_indices"])
        last_name = self.queue_names[-1]
        if len(self.queues[last_name]) >= need:
            self.waiting_step = None
            self._consume_step_samples(step, time_us)

    def _consume_step_samples(self, step: int, time_us: int) -> None:
        rt = self.step_rt[step]
        spec = self.script["steps"][step]
        expected_indices = list(spec["sample_order_indices"])
        need = len(expected_indices)
        last_name = self.queue_names[-1]
        queue = self.queues[last_name]
        items = [queue.pop(0) for _ in range(need)]
        actual_indices = [item.order_index for item in items]
        if actual_indices != expected_indices:
            raise RuntimeError(
                f"step {step} 消费序列与脚本不符: {actual_indices} != {expected_indices}"
            )
        if items[0].order_index != self.consume_cursor:
            raise RuntimeError(
                f"消费位点跳跃: cursor={self.consume_cursor}, "
                f"step {step} 首样本={items[0].order_index}"
            )
        self.consume_cursor += need
        rt.consume_time = time_us
        rt.consumed_refs = [item.ref() for item in items]
        planned_start = rt.planned_start if rt.planned_start is not None else time_us
        last_level = len(self.queue_names) - 1
        rt.hit_count = sum(
            1 for item in items
            if int(item.enqueue_times.get(last_level, -1)) <= int(planned_start)
        )
        rt.water_after_consume = self.waters()
        self.checkout[step] = items
        for item in items:
            self.emit("dequeue", time_us, queue=last_name,
                      level=len(self.queue_names) - 1, order_index=item.order_index,
                      sample_id=item.sample_id, shard_id=item.shard_id, nbytes=item.nbytes,
                      reason="training_consume", step=step,
                      water_after=len(queue))
        self.emit("step_consume", time_us, step=step, count=need,
                  consume_cursor=self.consume_cursor,
                  refs=rt.consumed_refs, hit_count=rt.hit_count,
                  hit_rate=rt.hit_count / need,
                  sample_wait_us=time_us - int(rt.planned_start or time_us))
        self._update_peak()
        self.evaluate_backpressure(time_us, "step_consume")
        self.pump_pipeline(time_us)
        forward_end = time_us + int(spec["forward_us"])
        self.schedule(forward_end, "FORWARD_DONE", {"step": step})
        self.emit("compute_interval", time_us, step=step, phase="forward",
                  start_us=time_us, end_us=forward_end,
                  duration_us=int(spec["forward_us"]))

    def _on_forward_done(self, payload: dict[str, Any]) -> None:
        step = int(payload["step"])
        rt = self.step_rt[step]
        rt.forward_end = self.now
        rt.backward_start = self.now
        spec = self.script["steps"][step]
        backward_end = self.now + int(spec["backward_us"])
        rt.backward_end = backward_end
        self.emit("compute_interval", self.now, step=step, phase="backward",
                  start_us=self.now, end_us=backward_end,
                  duration_us=int(spec["backward_us"]))
        self.schedule(backward_end, "BACKWARD_DONE", {"step": step})
        for bucket in spec["buckets"]:
            ready_time = self.now + int(bucket["ready_offset_us"])
            self.schedule(ready_time, "BUCKET_READY",
                          {"step": step, "bucket_id": bucket["bucket_id"]})

    def _on_backward_done(self, payload: dict[str, Any]) -> None:
        step = int(payload["step"])
        rt = self.step_rt[step]
        rt.backward_done = True
        self.emit("backward_end", self.now, step=step,
                  start_us=rt.backward_start, end_us=self.now)
        released = self.checkout.pop(step, [])
        released_bytes = sum(item.nbytes for item in released)
        if released:
            self.emit("samples_released", self.now, step=step,
                      sample_count=len(released), bytes=released_bytes)
        self._update_peak()
        self.evaluate_backpressure(self.now, "backward_done_release")
        self.pump_pipeline(self.now)
        self._try_finalize_step(step, self.now)

    # ------------------------------------------------------------------ 通信
    def _on_bucket_ready(self, payload: dict[str, Any]) -> None:
        step = int(payload["step"])
        bucket_id = payload["bucket_id"]
        state = self.buckets[f"{step}::{bucket_id}"]
        if state["ready"]:
            raise RuntimeError(f"桶 {step}:{bucket_id} 重复就绪")
        state["ready"] = True
        state["ready_at_us"] = self.now
        self.emit("bucket_ready", self.now, step=step, bucket_id=bucket_id,
                  order=state["order"], params_bytes=state["params_bytes"],
                  ready_at_us=self.now)
        self.comm_queue.append({
            "step": step, "bucket_id": bucket_id,
            "bytes": state["params_bytes"], "ready_time_us": self.now,
            "order": state["order"],
        })
        self._pump_comm(self.now)

    def _pump_comm(self, time_us: int) -> None:
        if self.comm_current_batch is not None:
            return
        if not self.comm_queue:
            return
        comm_cfg = self.config["communication"]
        batch_width = int(comm_cfg.get("batch_buckets", 1))
        bandwidth = int(comm_cfg["bandwidth_bytes_per_us"])
        latency = int(comm_cfg["latency_us"])
        self.comm_queue.sort(key=lambda job: (
            job["ready_time_us"], job["step"], job["order"], job["bucket_id"]))
        jobs = self.comm_queue[:batch_width]
        del self.comm_queue[:batch_width]
        batch_id = f"comm_batch_{self.comm_batch_seq:04d}"
        self.comm_batch_seq += 1
        batch_start = max(time_us, self.comm_free_at)
        cursor = batch_start + latency
        for job in jobs:
            state = self.buckets[f"{job['step']}::{job['bucket_id']}"]
            wire_us = ceil_div(int(job["bytes"]), bandwidth)
            start_us = cursor
            end_us = cursor + wire_us
            state["comm_status"] = "running"
            state["comm_start_us"] = start_us
            state["comm_end_us"] = end_us
            state["comm_duration_us"] = end_us - start_us
            state["batch_id"] = batch_id
            self.emit("comm_scheduled", time_us, step=job["step"],
                      bucket_id=job["bucket_id"], batch_id=batch_id,
                      ready_at_us=job["ready_time_us"], launch_latency_us=latency,
                      interval_start_us=start_us, interval_end_us=end_us,
                      duration_us=end_us - start_us, wire_us=wire_us)
            self.schedule(end_us, "COMM_BUCKET_DONE",
                          {"step": job["step"], "bucket_id": job["bucket_id"],
                           "batch_id": batch_id})
            cursor = end_us
        batch_end = cursor
        self.comm_free_at = batch_end
        self.comm_current_batch = batch_id
        self.schedule(batch_end, "COMM_ENGINE_FREE", {"batch_id": batch_id})

    def _on_comm_bucket_done(self, payload: dict[str, Any]) -> None:
        step = int(payload["step"])
        bucket_id = payload["bucket_id"]
        state = self.buckets[f"{step}::{bucket_id}"]
        state["comm_status"] = "done"
        self.emit("comm_done", self.now, step=step, bucket_id=bucket_id,
                  batch_id=payload.get("batch_id"),
                  start_us=state["comm_start_us"], end_us=self.now,
                  duration_us=state["comm_duration_us"])
        self._try_finalize_step(step, self.now)

    def _on_comm_engine_free(self, payload: dict[str, Any]) -> None:
        if self.comm_current_batch == payload.get("batch_id"):
            self.comm_current_batch = None
        self._pump_comm(self.now)

    def _try_finalize_step(self, step: int, time_us: int) -> None:
        rt = self.step_rt[step]
        if rt.finalized or rt.consume_time is None or not rt.backward_done:
            return
        states = [state for key, state in self.buckets.items() if state["step_index"] == step]
        if not states or any(state["comm_status"] != "done" for state in states):
            return
        if rt.join_time is None:
            rt.join_time = max(int(state["comm_end_us"]) for state in states)
            optimizer_us = int(self.config["timing"]["optimizer_us"])
            rt.optimizer_scheduled = True
            self.emit("optimizer_start", rt.join_time, step=step,
                      optimizer_us=optimizer_us, ends_at_us=rt.join_time + optimizer_us)
            self.schedule(rt.join_time + optimizer_us, "OPTIMIZER_DONE", {"step": step})

    def _on_optimizer_done(self, payload: dict[str, Any]) -> None:
        step = int(payload["step"])
        rt = self.step_rt[step]
        spec = self.script["steps"][step]
        rt.finalized = True
        end_time = self.now
        backward_end = int(rt.backward_end or end_time)
        join_time = int(rt.join_time or backward_end)
        bucket_records = []
        for bucket_spec in spec["buckets"]:
            state = self.buckets[f"{step}::{bucket_spec['bucket_id']}"]
            bucket_records.append({
                "bucket_id": state["bucket_id"],
                "order": state["order"],
                "params_bytes": state["params_bytes"],
                "ready_at_us": state["ready_at_us"],
                "comm_start_us": state["comm_start_us"],
                "comm_end_us": state["comm_end_us"],
                "comm_duration_us": state["comm_duration_us"],
                "batch_id": state["batch_id"],
            })
        wall_us = end_time - int(rt.planned_start or 0)
        sample_wait_us = int(rt.consume_time or 0) - int(rt.planned_start or 0)
        comm_join_wait_us = max(0, join_time - backward_end)
        record = {
            "step_index": step,
            "step_id": spec["step_id"],
            "accum_group": spec["accum_group"],
            "accum_pos": spec["accum_pos"],
            "accum_size": spec["accum_size"],
            "planned_start_us": int(rt.planned_start or 0),
            "consume_time_us": int(rt.consume_time or 0),
            "step_end_us": end_time,
            "wall_us": wall_us,
            "sample_count": len(rt.consumed_refs),
            "consumed_samples": rt.consumed_refs,
            "queue_water_at_start": rt.water_at_start,
            "queue_water_after_consume": rt.water_after_consume,
            "queue_water_at_end": self.waters(),
            "prefetch_hit_count": rt.hit_count,
            "prefetch_hit_rate": rt.hit_count / max(1, len(rt.consumed_refs)),
            "sample_wait_us": max(0, sample_wait_us),
            "forward_interval": [int(rt.forward_start or 0), int(rt.forward_end or 0)],
            "backward_interval": [backward_end - int(spec["backward_us"]), backward_end],
            "comm_join_end_us": join_time,
            "comm_join_wait_us": comm_join_wait_us,
            "optimizer_us": int(self.config["timing"]["optimizer_us"]),
            "idle_wait_us": max(0, sample_wait_us) + comm_join_wait_us,
            "throughput_samples_per_s": (len(rt.consumed_refs) / wall_us * 1_000_000.0)
            if wall_us > 0 else 0.0,
            "buckets": bucket_records,
        }
        self.step_records.append(record)
        self.emit("step_end", end_time, step=step, step_id=spec["step_id"],
                  wall_us=wall_us, sample_wait_us=record["sample_wait_us"],
                  comm_join_wait_us=comm_join_wait_us, idle_wait_us=record["idle_wait_us"],
                  hit_rate=record["prefetch_hit_rate"],
                  throughput_samples_per_s=record["throughput_samples_per_s"],
                  queue_water=record["queue_water_at_end"])
        next_step = step + 1
        if next_step < len(self.script["steps"]):
            self.schedule(end_time, "STEP_START", {"step": next_step})
        self.pump_pipeline(end_time)

    # ------------------------------------------------------------------ 背压
    def evaluate_backpressure(self, time_us: int, event: str) -> None:
        waters = self.waters()
        bytes_total = self.allocated_bytes()
        self._update_peak()
        memory_cfg = self.config["memory"]
        if not self.bp_active:
            reasons: list[dict[str, Any]] = []
            for qspec in self.queue_specs:
                name = qspec["name"]
                water = waters[name]
                if water >= int(qspec["high_watermark_samples"]):
                    reasons.append({
                        "code": f"WATER_HIGH:{name}",
                        "kind": "water",
                        "queue": name,
                        "water": water,
                        "threshold": int(qspec["high_watermark_samples"]),
                        "low_watermark": int(qspec["low_watermark_samples"]),
                    })
            if bytes_total >= int(memory_cfg["threshold_bytes"]):
                reasons.append({
                    "code": "MEM_BUDGET",
                    "kind": "memory",
                    "bytes": bytes_total,
                    "threshold": int(memory_cfg["threshold_bytes"]),
                    "budget": int(memory_cfg["budget_bytes"]),
                    "resume_bytes": self._memory_resume_bytes(),
                })
            if reasons:
                self._activate_pause(time_us, reasons, event, waters, bytes_total)
            return

        # 已暂停：合并新出现的触发依据，并检查所有依据是否回落
        existing_codes = {reason["code"] for reason in self.bp_pause["reasons"]}
        for reason in self._current_triggers(waters, bytes_total):
            if reason["code"] not in existing_codes:
                self.bp_pause["reasons"].append(reason)
                self.emit("backpressure_trigger_added", time_us,
                          pause_id=self.bp_pause["pause_id"], reason=reason,
                          waters=waters, allocated_bytes=bytes_total)

        still_active: list[str] = []
        for reason in self.bp_pause["reasons"]:
            if reason["kind"] == "water":
                qspec = self.queue_spec(reason["queue"])
                if waters[reason["queue"]] >= int(qspec["low_watermark_samples"]):
                    still_active.append(reason["code"])
            elif reason["kind"] == "memory":
                if bytes_total > self._memory_resume_bytes():
                    still_active.append(reason["code"])
        if not still_active:
            self._resume_pause(time_us, event, waters, bytes_total)

    def _current_triggers(self, waters: dict[str, int], bytes_total: int) -> list[dict[str, Any]]:
        memory_cfg = self.config["memory"]
        reasons = []
        for qspec in self.queue_specs:
            name = qspec["name"]
            if waters[name] >= int(qspec["high_watermark_samples"]):
                reasons.append({
                    "code": f"WATER_HIGH:{name}", "kind": "water", "queue": name,
                    "water": waters[name],
                    "threshold": int(qspec["high_watermark_samples"]),
                    "low_watermark": int(qspec["low_watermark_samples"]),
                })
        if bytes_total >= int(memory_cfg["threshold_bytes"]):
            reasons.append({
                "code": "MEM_BUDGET", "kind": "memory", "bytes": bytes_total,
                "threshold": int(memory_cfg["threshold_bytes"]),
                "budget": int(memory_cfg["budget_bytes"]),
                "resume_bytes": self._memory_resume_bytes(),
            })
        return reasons

    def _memory_resume_bytes(self) -> int:
        memory_cfg = self.config["memory"]
        return int(memory_cfg["budget_bytes"] * float(memory_cfg.get("resume_ratio", 0.5)))

    def _consume_position(self) -> dict[str, Any]:
        last_id = None
        if self.consume_cursor > 0:
            last_meta = self.bundle.sample_meta(self.consume_cursor - 1)
            last_id = last_meta["sample_id"]
        return {
            "consume_cursor": self.consume_cursor,
            "next_consume_order_index": self.consume_cursor,
            "last_consumed_sample_id": last_id,
            "reader_next_order_index": self.reader_next,
        }

    def _activate_pause(self, time_us: int, reasons: list[dict[str, Any]],
                        event: str, waters: dict[str, int], bytes_total: int) -> None:
        self.bp_active = True
        self.bp_pause_count += 1
        record = {
            "pause_id": f"bp_pause_{self.bp_pause_count:03d}",
            "pause_t_us": time_us,
            "resume_t_us": None,
            "pause_trigger_event": event,
            "reasons": reasons,
            "waters_at_pause": dict(waters),
            "allocated_bytes_at_pause": bytes_total,
            "consume_position_at_pause": self._consume_position(),
            "resume_trigger_event": None,
            "waters_at_resume": None,
            "allocated_bytes_at_resume": None,
            "pause_duration_us": None,
        }
        self.bp_pause = record
        self.bp_events.append(record)
        self.emit("backpressure_pause", time_us, pause_id=record["pause_id"],
                  reasons=reasons, waters=dict(waters), allocated_bytes=bytes_total,
                  consume_position=record["consume_position_at_pause"], trigger_event=event)

    def _resume_pause(self, time_us: int, event: str,
                      waters: dict[str, int], bytes_total: int) -> None:
        record = self.bp_pause
        assert record is not None
        record["resume_t_us"] = time_us
        record["resume_trigger_event"] = event
        record["waters_at_resume"] = dict(waters)
        record["allocated_bytes_at_resume"] = bytes_total
        record["pause_duration_us"] = time_us - int(record["pause_t_us"])
        self.emit("backpressure_resume", time_us, pause_id=record["pause_id"],
                  pause_duration_us=record["pause_duration_us"],
                  waters=dict(waters), allocated_bytes=bytes_total,
                  consume_position=self._consume_position(), trigger_event=event)
        self.bp_active = False
        self.bp_pause = None
        self._maybe_schedule_reader(time_us)

    # ------------------------------------------------------------------ 快照
    def snapshot(self) -> dict[str, Any]:
        return {
            "schema": CHECKPOINT_SCHEMA,
            "scenario": self.bundle.name,
            "seed": self.bundle.manifest["seed"],
            "captured_at_virtual_us": self.now,
            "file_hashes": self.bundle.file_hashes(),
            "queue_water": self.waters(),
            "consume_cursor": self.consume_cursor,
            "waiting_step": self.waiting_step,
            "event_seq": self._seq,
            "trace_seq": self._trace_seq,
            "stop_reason": self.stop_reason,
            "interrupt_point": self.interrupt_point,
            "reader": {
                "next_index": self.reader_next,
                "inflight_index": self.reader_inflight,
                "reserved_bytes": self.reader_reserved,
            },
            "movers": [item.ref() if item is not None else None for item in self.movers],
            "queues": {name: [item.ref() for item in items]
                       for name, items in self.queues.items()},
            "checkout": {str(step): [item.ref() for item in items]
                         for step, items in self.checkout.items()},
            "step_runtime": [asdict(rt) for rt in self.step_rt.values()],
            "step_records": self.step_records,
            "buckets": list(self.buckets.values()),
            "comm": {
                "queue": self.comm_queue,
                "free_at": self.comm_free_at,
                "current_batch": self.comm_current_batch,
                "batch_seq": self.comm_batch_seq,
            },
            "bp": {
                "active": self.bp_active,
                "pause": self.bp_pause,
                "events": self.bp_events,
                "pause_count": self.bp_pause_count,
            },
            "max_allocated_bytes": self.max_allocated_bytes,
            "heap": [list(event) for event in self.heap],
        }

    @classmethod
    def from_snapshot(cls, snapshot: dict[str, Any], bundle: ScenarioBundle) -> "KernelEngine":
        engine = cls.__new__(cls)
        engine.bundle = bundle
        engine.manifest = bundle.manifest
        engine.config = bundle.config
        engine.script = bundle.script
        engine.interrupt = None
        engine.now = int(snapshot["captured_at_virtual_us"])
        engine.heap = [tuple(event) for event in snapshot["heap"]]
        heapq.heapify(engine.heap)
        engine._seq = int(snapshot["event_seq"])
        engine._trace_seq = int(snapshot.get("trace_seq", 0))
        engine.trace = []
        engine.announce_start = False

        engine.queue_specs = bundle.manifest["queues"]
        engine.queue_names = [q["name"] for q in engine.queue_specs]
        engine.queues = {name: [] for name in engine.queue_names}
        for name, refs in snapshot["queues"].items():
            engine.queues[name] = [engine._item_from_ref(ref, load_array=True) for ref in refs]
        engine.movers = [
            engine._item_from_ref(ref, load_array=True) if ref is not None else None
            for ref in snapshot["movers"]
        ]
        engine.total_samples = int(bundle.manifest["total_samples"])
        engine._validate_script_sequence()

        reader = snapshot["reader"]
        engine.reader_next = int(reader["next_index"])
        engine.reader_inflight = reader["inflight_index"]
        engine.reader_reserved = int(reader["reserved_bytes"])
        engine.consume_cursor = int(snapshot["consume_cursor"])
        engine.waiting_step = snapshot.get("waiting_step")
        engine.checkout = {
            int(step): [engine._item_from_ref(ref, load_array=True) for ref in refs]
            for step, refs in snapshot["checkout"].items()
        }

        engine.step_rt = {}
        for data in snapshot["step_runtime"]:
            engine.step_rt[int(data["step_index"])] = StepRuntime(**data)
        engine.step_records = list(snapshot["step_records"])
        engine._restored_record_count = len(engine.step_records)
        engine._restored_bp_count = len(snapshot["bp"]["events"])

        engine.buckets = {state["key"]: state for state in snapshot["buckets"]}
        comm = snapshot["comm"]
        engine.comm_queue = list(comm["queue"])
        engine.comm_free_at = int(comm["free_at"])
        engine.comm_current_batch = comm["current_batch"]
        engine.comm_batch_seq = int(comm["batch_seq"])

        bp = snapshot["bp"]
        engine.bp_events = list(bp["events"])
        engine.bp_active = bool(bp["active"])
        engine.bp_pause_count = int(bp.get("pause_count", len(engine.bp_events)))
        if engine.bp_active and bp.get("pause"):
            pause_id = bp["pause"]["pause_id"]
            engine.bp_pause = next(
                (record for record in engine.bp_events if record["pause_id"] == pause_id),
                bp["pause"],
            )
        else:
            engine.bp_pause = None
        engine.max_allocated_bytes = int(snapshot.get("max_allocated_bytes", 0))

        engine.stop_reason = None
        engine.interrupt_fired = False
        engine.interrupt_point = snapshot.get("interrupt_point")
        engine._snapshot = None
        return engine
