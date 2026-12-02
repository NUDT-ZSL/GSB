"""整数逻辑时钟离散事件回放引擎。

事件顺序（同一逻辑毫秒内）：RECOVER(0) -> COMPLETE(1) -> ARRIVE(2)。
所有时间均为整数毫秒；熔断恢复通过在 open_until 时刻调度 RECOVER 事件实现，
不使用真实挂钟 sleep。确定性来源：固定 seed + 请求标识派生的错误抽签。
"""

from __future__ import annotations

import heapq
import random
from collections import deque
from dataclasses import dataclass
from typing import Any

from .generator import base_service_ms, degraded_fingerprint, plate_content_fingerprint
from .isolation import WriteRecord, resolve_write
from .model import Request
from .router import Assignment


@dataclass
class Job:
    request: Request
    start_ms: int
    finish_ms: int
    service_ms: int
    degraded: bool
    is_probe: bool
    will_error: bool
    error_code: str | None
    injection_id: str | None
    injected_delay_ms: int


class InstanceRuntime:
    def __init__(self, inst_cfg: dict[str, Any], circuit_cfg: dict[str, Any] | None,
                 injections: list[dict[str, Any]], seed: int):
        self.cfg = inst_cfg
        self.id = inst_cfg["id"]
        self.label = inst_cfg.get("label", self.id)
        self.workers = int(inst_cfg["workers"])
        self.circuit = circuit_cfg
        self.injections = [inj for inj in injections if inj["instance"] == self.id]
        self.seed = seed
        self.active: dict[str, Job] = {}
        self.queue: deque[Request] = deque()
        self.completions: deque[tuple[int, bool]] = deque()
        self.state = "CLOSED"  # CLOSED / DEGRADED / OPEN / HALF_OPEN
        self.opened_at: int | None = None
        self.open_until: int | None = None
        self.probes_used = 0

    def outstanding(self) -> int:
        """在途数 = 处理中 + 排队中。"""
        return len(self.active) + len(self.queue)

    def prune_metrics(self, now_ms: int) -> None:
        window = int(self.circuit["metric_window_ms"]) if self.circuit else 0
        lower = now_ms - window
        while self.completions and self.completions[0][0] < lower:
            self.completions.popleft()

    def metrics(self, now_ms: int) -> dict[str, Any]:
        self.prune_metrics(now_ms)
        samples = len(self.completions)
        errors = sum(1 for _, ok in self.completions if not ok)
        return {
            "window_ms": int(self.circuit["metric_window_ms"]) if self.circuit else None,
            "samples": samples,
            "errors": errors,
            "error_rate": round(errors / samples, 4) if samples else 0.0,
            "inflight": self.outstanding(),
        }


class Simulation:
    def __init__(self, requests: list[Request], assignments: dict[str, Assignment],
                 config: dict[str, Any], injections: list[dict[str, Any]], mode: str):
        self.requests = requests
        self.assignments = assignments
        self.config = config
        self.injections = injections
        self.mode = mode
        self.seed = int(config["seed"])
        if mode == "shadow":
            inst_cfgs = config["shadow_instances"]
            self.circuit_cfg = config["circuit"]
        else:
            inst_cfgs = config["baseline"]["instances"]
            self.circuit_cfg = None
        self.runtimes: dict[str, InstanceRuntime] = {
            inst["id"]: InstanceRuntime(inst, self.circuit_cfg, injections, self.seed)
            for inst in inst_cfgs
        }
        self.heap: list[tuple[int, int, int, str, Any]] = []
        self.event_seq = 0
        self.traces: list[dict[str, Any]] = []
        self.trace_seq = 0
        self.records_by_id: dict[str, dict[str, Any]] = {}
        self.writes: list[WriteRecord] = []
        self.last_conditions: dict[str, list[str]] = {}

    # ---- 事件调度 -------------------------------------------------------
    def schedule(self, at_ms: int, priority: int, kind: str, payload: Any) -> None:
        self.event_seq += 1
        heapq.heappush(self.heap, (int(at_ms), priority, self.event_seq, kind, payload))

    def add_trace(self, rt: InstanceRuntime, at_ms: int, trace_type: str,
                 state_from: str, state_to: str, triggered_conditions: list[str],
                 metrics: dict[str, Any], extra: dict[str, Any] | None = None) -> None:
        self.trace_seq += 1
        trace = {
            "trace_seq": self.trace_seq,
            "at_ms": int(at_ms),
            "type": trace_type,
            "instance": rt.id,
            "instance_label": rt.label,
            "mode": self.mode,
            "state_from": state_from,
            "state_to": state_to,
            "triggered_conditions": triggered_conditions,
            "trigger_metrics": {
                "inflight": metrics.get("inflight"),
                "error_rate": metrics.get("error_rate"),
                "samples": metrics.get("samples"),
                "errors": metrics.get("errors"),
            },
            "thresholds": {
                "degrade_error_rate": self.circuit_cfg["degrade"]["error_rate"] if self.circuit_cfg else None,
                "degrade_inflight": self.circuit_cfg["degrade"]["inflight"] if self.circuit_cfg else None,
                "open_error_rate": self.circuit_cfg["open"]["error_rate"] if self.circuit_cfg else None,
                "open_inflight": self.circuit_cfg["open"]["inflight"] if self.circuit_cfg else None,
                "min_samples": self.circuit_cfg["min_samples"] if self.circuit_cfg else None,
                "metric_window_ms": self.circuit_cfg["metric_window_ms"] if self.circuit_cfg else None,
            },
        }
        if extra:
            trace.update(extra)
        self.traces.append(trace)

    # ---- 主循环 ---------------------------------------------------------
    def run(self) -> dict[str, Any]:
        for req in self.requests:
            assignment = self.assignments[req.request_id]
            if assignment.target_instance is None:
                self.records_by_id[req.request_id] = self._rejected_record(req, assignment)
            else:
                self.schedule(req.arrival_ms, 2, "ARRIVE", req.request_id)

        while self.heap:
            at_ms, _priority, _seq, kind, payload = heapq.heappop(self.heap)
            if kind == "ARRIVE":
                req = next(r for r in self.requests if r.request_id == payload)
                rt = self.runtimes[self.assignments[payload].target_instance]
                self._handle_arrive(rt, req, at_ms)
            elif kind == "COMPLETE":
                rt_id, rid = payload
                self._handle_complete(self.runtimes[rt_id], rid, at_ms)
            elif kind == "RECOVER":
                self._handle_recover(self.runtimes[payload], at_ms)

        records = [self.records_by_id[req.request_id] for req in self.requests]
        return {
            "mode": self.mode,
            "records": records,
            "traces": sorted(self.traces, key=lambda t: (t["at_ms"], t["trace_seq"])),
            "writes": self.writes,
            "simulation_end_ms": max(
                (int(rec["result"].get("finish_ms") or rec["arrival_ms"]) for rec in records),
                default=0),
        }

    # ---- 到达处理 -------------------------------------------------------
    def _handle_arrive(self, rt: InstanceRuntime, req: Request, now_ms: int) -> None:
        if self.mode == "baseline":
            self._admit(rt, req, now_ms, is_probe=False)
            return

        if rt.state == "OPEN":
            self._fast_reject(rt, req, now_ms, "CIRCUIT_OPEN_FAST_REJECT",
                              "熔断处于 OPEN 且恢复时刻未到，请求快速拒绝（不排队、不写缓存）")
            return
        if rt.state == "HALF_OPEN":
            if rt.probes_used >= int(self.circuit_cfg["half_open_probes"]):
                self._fast_reject(rt, req, now_ms, "CIRCUIT_OPEN_FAST_REJECT",
                                  "半开探针名额已用尽，探针结果未决期间请求快速拒绝")
                return
            rt.probes_used += 1
            self._admit(rt, req, now_ms, is_probe=True)
            return

        rt.prune_metrics(now_ms)
        metrics = rt.metrics(now_ms)
        metrics["inflight"] = rt.outstanding() + 1  # 包含本次到达
        decision = self._evaluate(rt, now_ms, metrics, cause="arrival")
        if decision == "open":
            self._fast_reject(rt, req, now_ms, "CIRCUIT_OPEN_FAST_REJECT",
                              f"到达时刻触发熔断（{self.last_conditions.get(rt.id, [])}），本请求被快速拒绝")
            return
        self._admit(rt, req, now_ms, is_probe=False)

    def _admit(self, rt: InstanceRuntime, req: Request, now_ms: int, is_probe: bool) -> None:
        if len(rt.active) >= rt.workers:
            rt.queue.append(req)
            return
        self._start_job(rt, req, now_ms, is_probe)

    def _start_job(self, rt: InstanceRuntime, req: Request, now_ms: int, is_probe: bool) -> None:
        injection = self._find_injection(rt.injections, now_ms)
        injected_delay = int(injection["extra_delay_ms"]) if injection else 0
        will_error = False
        if injection and float(injection.get("error_rate", 0.0)) > 0:
            rng = random.Random(f"{self.seed}|{rt.id}|{req.request_id}")
            will_error = rng.random() < float(injection["error_rate"])

        degraded = rt.state == "DEGRADED" and not is_probe
        base = base_service_ms(req.body)
        service_ms = (int(base * 0.5) if degraded else base) + injected_delay
        finish_ms = now_ms + service_ms
        error_code = f"INJECTED_ERROR:{injection['id']}" if will_error else None
        job = Job(
            request=req, start_ms=now_ms, finish_ms=finish_ms, service_ms=service_ms,
            degraded=degraded, is_probe=is_probe, will_error=will_error,
            error_code=error_code,
            injection_id=injection["id"] if injection else None,
            injected_delay_ms=injected_delay,
        )
        rt.active[req.request_id] = job
        self.schedule(finish_ms, 1, "COMPLETE", (rt.id, req.request_id))

    # ---- 完成处理 -------------------------------------------------------
    def _handle_complete(self, rt: InstanceRuntime, rid: str, now_ms: int) -> None:
        job = rt.active.pop(rid)
        req = job.request
        rt.completions.append((now_ms, not job.will_error))

        queue_wait_ms = job.start_ms - req.arrival_ms
        latency_ms = now_ms - req.arrival_ms
        if job.will_error:
            status, outcome, fingerprint = "error", "RENDER_INJECTED_ERROR", None
        elif job.degraded:
            status, outcome, fingerprint = "degraded", "PREVIEW_DEGRADED", degraded_fingerprint(req.body)
        else:
            status, outcome, fingerprint = "ok", "PREVIEW_OK", plate_content_fingerprint(req.body)

        write = None
        if status in ("ok", "degraded"):
            write = resolve_write(self.config, self.mode, req, rt.id, now_ms)
            self.writes.append(write)

        self.records_by_id[rid] = self._result_record(
            req, self.assignments[rid], status=status, outcome=outcome,
            arrival_ms=req.arrival_ms, start_ms=job.start_ms, finish_ms=now_ms,
            queue_wait_ms=queue_wait_ms, service_ms=job.service_ms, latency_ms=latency_ms,
            degraded=job.degraded, is_probe=job.is_probe, error_code=job.error_code,
            injection_id=job.injection_id, injected_delay_ms=job.injected_delay_ms,
            fingerprint=fingerprint, write=write, reject_reason=None)

        if self.mode == "shadow":
            if job.is_probe:
                if not job.will_error:
                    rt.state = "CLOSED"
                    rt.probes_used = 0
                    rt.opened_at = None
                    rt.open_until = None
                    self.add_trace(
                        rt, now_ms, "circuit_closed", "HALF_OPEN", "CLOSED",
                        ["half_open_probe_success"], rt.metrics(now_ms),
                        extra={"judgement": "半开探针请求成功且无注入错误，熔断闭合，恢复判定完成"})
                else:
                    metrics = rt.metrics(now_ms)
                    self._open_circuit(rt, now_ms, ["half_open_probe_failed"], metrics,
                                       reason="半开探针命中注入错误，熔断重新打开并重新计时",
                                       state_from="HALF_OPEN")
            else:
                metrics = rt.metrics(now_ms)
                self._evaluate(rt, now_ms, metrics, cause="complete")

        if rt.queue:
            next_req = rt.queue.popleft()
            self._start_job(rt, next_req, now_ms, is_probe=False)

    # ---- 恢复事件 -------------------------------------------------------
    def _handle_recover(self, rt: InstanceRuntime, now_ms: int) -> None:
        if rt.state != "OPEN" or rt.open_until is None or now_ms < rt.open_until:
            return
        recovery_ms = int(self.circuit_cfg["recovery_ms"])
        opened_at = rt.opened_at
        rt.state = "HALF_OPEN"
        rt.probes_used = 0
        self.add_trace(
            rt, now_ms, "circuit_half_open", "OPEN", "HALF_OPEN",
            ["recovery_timer_elapsed"], rt.metrics(now_ms),
            extra={
                "recovery": {
                    "recovery_ms": recovery_ms,
                    "opened_at_ms": opened_at,
                    "scheduled_recover_at_ms": rt.open_until,
                    "recovered_at_ms": now_ms,
                    "elapsed_ms": now_ms - (opened_at or now_ms),
                    "clock": "integer_logical_ms",
                    "judgement": "整数毫秒逻辑时钟到期，不依赖真实挂钟；进入半开并放行探针",
                },
                "half_open_probes": int(self.circuit_cfg["half_open_probes"]),
            })

    # ---- 阈值判定与状态迁移 ---------------------------------------------
    def _evaluate(self, rt: InstanceRuntime, now_ms: int, metrics: dict[str, Any],
                  cause: str) -> str | None:
        if self.mode != "shadow" or not self.circuit_cfg:
            return None
        cc = self.circuit_cfg
        inflight = int(metrics["inflight"])
        rate = float(metrics["error_rate"])
        samples = int(metrics["samples"])
        open_conds = []
        degrade_conds = []
        if inflight >= int(cc["open"]["inflight"]):
            open_conds.append(f"在途数 {inflight} >= 熔断阈值 {cc['open']['inflight']}")
        if samples >= int(cc["min_samples"]) and rate >= float(cc["open"]["error_rate"]):
            open_conds.append(
                f"错误率 {rate:.2f} >= 熔断阈值 {cc['open']['error_rate']:.2f}"
                f"（窗口样本 {samples}）")
        if inflight >= int(cc["degrade"]["inflight"]):
            degrade_conds.append(f"在途数 {inflight} >= 降级阈值 {cc['degrade']['inflight']}")
        if samples >= int(cc["min_samples"]) and rate >= float(cc["degrade"]["error_rate"]):
            degrade_conds.append(
                f"错误率 {rate:.2f} >= 降级阈值 {cc['degrade']['error_rate']:.2f}"
                f"（窗口样本 {samples}）")
        metrics["triggered_conditions"] = open_conds + degrade_conds
        self.last_conditions[rt.id] = open_conds or degrade_conds

        if rt.state == "CLOSED":
            if open_conds:
                self._open_circuit(rt, now_ms, open_conds, metrics,
                                   reason=f"{cause} 时刻满足熔断条件")
                return "open"
            if degrade_conds:
                rt.state = "DEGRADED"
                self.add_trace(rt, now_ms, "degrade_trigger", "CLOSED", "DEGRADED",
                               degrade_conds, metrics,
                               extra={"cause": cause,
                                      "action": "新请求按降级预览处理（低画质兜底指纹、渲染工作量折减）"})
                return "degraded"
        elif rt.state == "DEGRADED":
            if open_conds:
                self._open_circuit(rt, now_ms, open_conds, metrics,
                                   reason=f"{cause} 时刻降级中满足熔断条件",
                                   state_from="DEGRADED")
                return "open"
            if not degrade_conds:
                rt.state = "CLOSED"
                self.add_trace(rt, now_ms, "degrade_clear", "DEGRADED", "CLOSED",
                               ["在途数与错误率均低于降级阈值（恢复判定）"], metrics,
                               extra={"cause": cause,
                                      "judgement": "指标回落至降级阈值以下，降级解除，恢复正常渲染"})
                return "clear"
        return None

    def _last_conditions(self, rt: InstanceRuntime) -> str:
        return "；".join(self.last_conditions.get(rt.id, [])) or "阈值条件"

    def _open_circuit(self, rt: InstanceRuntime, now_ms: int, conditions: list[str],
                      metrics: dict[str, Any], reason: str,
                      state_from: str = "CLOSED") -> None:
        recovery_ms = int(self.circuit_cfg["recovery_ms"])
        rt.state = "OPEN"
        rt.opened_at = now_ms
        rt.open_until = now_ms + recovery_ms
        rt.probes_used = 0
        self.schedule(rt.open_until, 0, "RECOVER", rt.id)
        self.add_trace(
            rt, now_ms, "circuit_open",
            state_from, "OPEN",
            conditions, metrics,
            extra={
                "cause_detail": reason,
                "recovery": {
                    "recovery_ms": recovery_ms,
                    "opened_at_ms": now_ms,
                    "scheduled_recover_at_ms": rt.open_until,
                    "clock": "integer_logical_ms",
                    "judgement": f"熔断将在逻辑时刻 {rt.open_until}ms 到期进入半开恢复",
                },
            })

    # ---- 记录构造 -------------------------------------------------------
    def _fast_reject(self, rt: InstanceRuntime, req: Request, now_ms: int,
                     outcome: str, reason: str) -> None:
        assignment = self.assignments[req.request_id]
        self.records_by_id[req.request_id] = self._result_record(
            req, assignment, status="circuit_open", outcome=outcome,
            arrival_ms=req.arrival_ms, start_ms=None, finish_ms=now_ms,
            queue_wait_ms=0, service_ms=0, latency_ms=now_ms - req.arrival_ms,
            degraded=False, is_probe=False, error_code="CIRCUIT_OPEN",
            injection_id=None, injected_delay_ms=0, fingerprint=None,
            write=None, reject_reason=reason)

    def _rejected_record(self, req: Request, assignment: Assignment) -> dict[str, Any]:
        return self._result_record(
            req, assignment, status="rejected", outcome=assignment.route_code,
            arrival_ms=req.arrival_ms, start_ms=None, finish_ms=req.arrival_ms,
            queue_wait_ms=0, service_ms=0, latency_ms=0,
            degraded=False, is_probe=False, error_code=assignment.route_code,
            injection_id=None, injected_delay_ms=0, fingerprint=None,
            write=None, reject_reason=assignment.reason)

    @staticmethod
    def _find_injection(injections: list[dict[str, Any]], now_ms: int) -> dict[str, Any] | None:
        for inj in injections:
            start = int(inj["start_ms"])
            end = start + int(inj["duration_ms"])
            if start <= now_ms < end:
                return inj
        return None

    @staticmethod
    def _result_record(req: Request, assignment: Assignment, *, status: str, outcome: str,
                       arrival_ms: int, start_ms: int | None, finish_ms: int,
                       queue_wait_ms: int, service_ms: int, latency_ms: int,
                       degraded: bool, is_probe: bool, error_code: str | None,
                       injection_id: str | None, injected_delay_ms: int,
                       fingerprint: str | None, write: WriteRecord | None,
                       reject_reason: str | None) -> dict[str, Any]:
        return {
            "request_id": req.request_id,
            "channel": req.channel,
            "tenant_id": req.tenant_id,
            "arrival_ms": arrival_ms,
            "tags": list(req.tags),
            "body": req.body,
            "route": assignment.to_dict(),
            "result": {
                "status": status,
                "outcome_code": outcome,
                "start_ms": start_ms,
                "finish_ms": finish_ms,
                "queue_wait_ms": queue_wait_ms,
                "service_ms": service_ms,
                "latency_ms": latency_ms,
                "degraded": degraded,
                "is_probe": is_probe,
                "error_code": error_code,
                "injection_id": injection_id,
                "injected_delay_ms": injected_delay_ms,
                "preview_fingerprint": fingerprint,
                "reject_reason": reject_reason,
                "write": write.to_dict() if write is not None else None,
                "write_kind": write.kind if write is not None else "none",
            },
        }


def run_replay(requests: list[Request], assignments: dict[str, Assignment],
               config: dict[str, Any], injections: list[dict[str, Any]],
               mode: str) -> dict[str, Any]:
    """执行一次独立回放（shadow 或 baseline），返回 records/traces/writes。"""
    simulation = Simulation(requests, assignments, config, injections, mode)
    return simulation.run()
