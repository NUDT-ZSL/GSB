"""夜间预取仿真引擎：时刻推进、逐字节校验、重试、中断续传与跨卷回退。"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional

from .config import BundlePaths, REPO_ROOT, load_json
from .hashing import sha256_file
from .ledger import Ledger
from .manifest import (
    ShardSpec,
    build_mapping,
    parse_manifest,
    parse_volumes,
    transitive_dependents,
)
from .scheduler import attempt_ticks, build_plan, unique_order, verify_order_respects_dependencies


def _xor_flip(data: bytes, offset: int, mask: int = 0xFF) -> bytes:
    mutable = bytearray(data)
    mutable[offset] ^= mask
    return bytes(mutable)


class PrefetchEngine:
    def __init__(self, bundle: BundlePaths, ledger: Ledger):
        self.bundle = bundle
        self.ledger = ledger
        self.param_version, self.shards = parse_manifest(bundle.manifest_path)
        self.volumes = parse_volumes(bundle.volumes_path)
        events_doc = load_json(bundle.events_path)
        self.events: List[Dict[str, Any]] = events_doc["events"]
        self.truth = load_json(bundle.truth_path) if bundle.truth_path.exists() else None
        self.entries = build_mapping(self.shards, self.volumes)
        self.order = unique_order(self.entries)
        verify_bpt = int(bundle.config.get("verify_bytes_per_tick", 65536))
        self.plan = build_plan(self.order, self.entries, verify_bpt)
        self.verify_bytes_per_tick = verify_bpt
        self.plan_by_id: Dict[str, Dict[str, Any]] = {step["shard_id"]: step for step in self.plan}
        self.dep_violations = verify_order_respects_dependencies(self.order, self.entries)

        self.events_by_shard: Dict[str, List[Dict[str, Any]]] = {}
        self.interrupt_event: Optional[Dict[str, Any]] = None
        for event in self.events:
            if event["kind"] == "transfer_interrupt":
                self.interrupt_event = event
            else:
                self.events_by_shard.setdefault(event["shard_id"], []).append(event)

        self.clock = 0
        self.runtime_seq = 0
        self.status: Dict[str, str] = {
            shard.shard_id: (
                "unschedulable" if not self.entries[shard.shard_id].schedulable else "pending"
            )
            for shard in self.shards
        }

        if self.bundle.work_dir.exists():
            shutil.rmtree(self.bundle.work_dir)
        self.bundle.local_shard_dir.mkdir(parents=True, exist_ok=True)
        self.bundle.local_part_dir.mkdir(parents=True, exist_ok=True)

        self._init_ledger_records()

    # ------------------------------------------------------------------
    # 初始化与日志
    # ------------------------------------------------------------------
    def _spec(self, shard_id: str) -> ShardSpec:
        return next(shard for shard in self.shards if shard.shard_id == shard_id)

    def _rel(self, path: Path) -> str:
        try:
            return str(path.relative_to(REPO_ROOT))
        except ValueError:
            return str(path)

    def log(self, entry: Dict[str, Any]) -> None:
        self.runtime_seq += 1
        entry["runtime_seq"] = self.runtime_seq
        entry["tick"] = self.clock
        self.ledger.append_log(entry)

    def _init_ledger_records(self) -> None:
        for shard in self.shards:
            sid = shard.shard_id
            entry = self.entries[sid]
            plan_step = self.plan_by_id.get(sid)
            record: Dict[str, Any] = {
                "shard_id": sid,
                "param_version": self.param_version,
                "volume_id": shard.volume_id,
                "volume_name": entry.volume.name if entry.volume else None,
                "volume_access_latency": entry.volume.access_latency if entry.volume else None,
                "backup_volume_id": shard.backup_volume_id,
                "backup_volume_name": entry.backup_volume.name if entry.backup_volume else None,
                "dependencies": list(shard.dependencies),
                "size_bytes": shard.size,
                "declared_digest": shard.declared_digest,
                "retry_limit": shard.retry_limit,
                "schedulable": entry.schedulable,
                "unschedulable_reasons": entry.reasons,
                "cycle_path": entry.cycle_path,
                "priority_key": {
                    "volume_latency_asc": entry.priority_key[0],
                    "size_desc": -entry.priority_key[1],
                    "shard_id_asc": entry.priority_key[2],
                },
                "priority_rationale": entry.priority_rationale,
                "order_index": plan_step["order_index"] if plan_step else None,
                "plan_start_tick": plan_step["planned_start_tick"] if plan_step else None,
                "plan_complete_tick": plan_step["planned_complete_tick"] if plan_step else None,
                "status": self.status[sid],
                "attempts": [],
                "retry_plan": [],
                "retry_executed": [],
                "retry_exhausted": False,
                "ready_at": None,
                "ready_via_volume": None,
                "ready_phase": None,
                "verified_digest": None,
                "failed_at": None,
                "failure_code": None,
                "failure_reason": None,
                "blocked_reason": None,
                "fallback": None,
                "injected_event_seqs": [ev["seq"] for ev in self.events_by_shard.get(sid, [])],
            }
            self.ledger.data["shards"][sid] = record
            if not entry.schedulable:
                self.log(
                    {
                        "kind": "manifest_unschedulable",
                        "shard_id": sid,
                        "reason": "；".join(entry.reasons),
                    }
                )

    def _unready_deps(self, sid: str) -> List[str]:
        return [dep for dep in self._spec(sid).dependencies if self.status.get(dep) != "ready"]

    # ------------------------------------------------------------------
    # 单次拉取 + 逐字节校验
    # ------------------------------------------------------------------
    def _active_fault(self, sid: str, volume_id: str) -> Optional[Dict[str, Any]]:
        for event in self.events_by_shard.get(sid, []):
            if event.get("volume_id") == volume_id:
                return event
        return None

    def pull_once(self, sid: str, volume_id: str, attempt_no: int, phase: str) -> Dict[str, Any]:
        spec = self._spec(sid)
        volume = self.volumes[volume_id]
        start = self.clock
        source = self.bundle.store_root / volume_id / f"{sid}.bin"
        dest = self.bundle.local_shard_dir / f"{sid}.bin"

        record: Dict[str, Any] = {
            "attempt_no": attempt_no,
            "phase": phase,
            "volume_id": volume_id,
            "clock_start_tick": start,
            "source_path": self._rel(source),
        }

        if not source.exists():
            end = start + volume.access_latency
            record.update(
                {
                    "status": "missing",
                    "kind": "missing",
                    "clock_end_tick": end,
                    "elapsed_ticks": volume.access_latency,
                    "conclusion": f"卷 {volume_id} 声明存在，但卷内缺少分片文件 {sid}.bin",
                }
            )
            self.clock = end
            return {"kind": "missing", "record": record}

        data = source.read_bytes()
        fault = self._active_fault(sid, volume_id)
        injected_seq: Optional[int] = None
        if (
            fault is not None
            and fault.get("kind") == "checksum_fault"
            and fault.get("mode") == "transient"
            and attempt_no in [int(x) for x in fault.get("bad_attempts", [])]
        ):
            offset = int(fault["mutation_offset"])
            mask = int(fault.get("mutation_mask", 0xFF))
            data = _xor_flip(data, offset, mask)
            injected_seq = int(fault["seq"])

        dest.write_bytes(data)
        actual_digest = sha256_file(dest)
        ticks = attempt_ticks(spec, volume, self.verify_bytes_per_tick)
        end = start + ticks["total_ticks"]
        digest_ok = actual_digest == spec.declared_digest

        record.update(
            {
                "status": "verified" if digest_ok else "checksum_mismatch",
                "kind": "verified" if digest_ok else "checksum_mismatch",
                "clock_end_tick": end,
                "elapsed_ticks": ticks["total_ticks"],
                "time_breakdown": ticks,
                "staged_path": self._rel(dest),
                "staged_size": dest.stat().st_size,
                "declared_digest": spec.declared_digest,
                "actual_digest": actual_digest,
                "digest_match": digest_ok,
                "injected_fault_seq": injected_seq
                if injected_seq is not None
                else (int(fault["seq"]) if fault is not None and fault.get("kind") == "checksum_fault" else None),
                "conclusion": (
                    f"逐字节 SHA-256 校验通过（{actual_digest[:12]}…）"
                    if digest_ok
                    else f"摘要不一致：声明 {spec.declared_digest[:12]}… 实算 {actual_digest[:12]}…"
                ),
            }
        )
        self.clock = end
        return {"kind": "verified" if digest_ok else "checksum_mismatch", "record": record}

    # ------------------------------------------------------------------
    # 状态迁移
    # ------------------------------------------------------------------
    def _mark_ready(
        self,
        sid: str,
        volume_id: str,
        outcome: Dict[str, Any],
        phase: str,
        via_retry: Optional[int] = None,
    ) -> str:
        record = self.ledger.shard_record(sid)
        attempt_record = outcome["record"]
        record["status"] = "ready"
        record["ready_at"] = self.clock
        record["ready_via_volume"] = volume_id
        record["ready_phase"] = phase
        record["verified_digest"] = attempt_record["actual_digest"]
        self.status[sid] = "ready"
        self.log(
            {
                "kind": "shard_ready_verified",
                "shard_id": sid,
                "volume_id": volume_id,
                "phase": phase,
                "via_retry_seq": via_retry,
                "digest": attempt_record["actual_digest"],
                "conclusion": "完整预取且逐字节校验通过",
            }
        )
        return "ready"

    def _mark_blocked(self, sid: str, unready_deps: List[str], phase: str) -> str:
        record = self.ledger.shard_record(sid)
        reason = "依赖前驱未全部就绪: " + ", ".join(
            f"{dep}({self.status.get(dep)})" for dep in unready_deps
        )
        record["status"] = "blocked"
        record["blocked_reason"] = reason
        self.status[sid] = "blocked"
        self.log({"kind": "shard_blocked", "shard_id": sid, "phase": phase, "reason": reason})
        return "blocked"

    def _mark_failed(self, sid: str, code: str, reason: str, phase: str) -> str:
        record = self.ledger.shard_record(sid)
        spec = self._spec(sid)
        record["status"] = "failed"
        record["failure_code"] = code
        record["failure_reason"] = reason
        record["failed_at"] = self.clock
        self.status[sid] = "failed"
        failure = {
            "shard_id": sid,
            "param_version": self.param_version,
            "failure_code": code,
            "reason": reason,
            "primary_volume": spec.volume_id,
            "backup_volume": spec.backup_volume_id,
            "failed_at_tick": self.clock,
            "phase": phase,
        }
        self.ledger.data["final_failures"].append(failure)
        self.log({"kind": "shard_final_failed", **failure})
        return "failed"

    def _build_retry_plan(self, sid: str) -> None:
        record = self.ledger.shard_record(sid)
        spec = self._spec(sid)
        per_attempt = self.plan_by_id[sid]["time_breakdown"]["total_ticks"]
        clock = self.clock  # 首次失败尝试的完成时刻
        plan: List[Dict[str, Any]] = []
        for retry_seq in range(1, spec.retry_limit + 1):
            start = clock + (retry_seq - 1) * per_attempt
            plan.append(
                {
                    "retry_seq": retry_seq,
                    "shard_id": sid,
                    "volume_id": spec.volume_id,
                    "depends_on_volume": spec.volume_id,
                    "estimated_start_tick": start,
                    "estimated_complete_tick": start + per_attempt,
                    "status": "planned",
                }
            )
        record["retry_plan"] = plan
        self.log(
            {
                "kind": "retry_queue_planned",
                "shard_id": sid,
                "volume_id": spec.volume_id,
                "retry_limit": spec.retry_limit,
                "retry_plan": plan,
            }
        )

    def _fallback_or_fail(self, sid: str, phase: str, reason_code: str, primary_attempts: int) -> str:
        record = self.ledger.shard_record(sid)
        spec = self._spec(sid)
        reason_text = {
            "primary_missing": f"主卷 {spec.volume_id} 上分片缺失",
            "checksum_exhausted": (
                f"主卷 {spec.volume_id} 连续校验失败已达上限 {spec.retry_limit} 次重试"
            ),
        }.get(reason_code, reason_code)
        switch_time = self.clock
        backup_id = spec.backup_volume_id
        if backup_id and backup_id in self.volumes:
            outcome = self.pull_once(sid, backup_id, 1, f"{phase}:backup_fallback")
            record["attempts"].append(outcome["record"])
            fb = {
                "shard_id": sid,
                "param_version": self.param_version,
                "original_volume": spec.volume_id,
                "original_volume_name": self.volumes[spec.volume_id].name,
                "backup_volume": backup_id,
                "backup_volume_name": self.volumes[backup_id].name,
                "reason_code": reason_code,
                "reason": reason_text,
                "primary_attempts": primary_attempts,
                "switched_at_tick": switch_time,
                "backup_attempt_no": 1,
                "backup_clock_start_tick": outcome["record"]["clock_start_tick"],
                "backup_clock_end_tick": outcome["record"]["clock_end_tick"],
                "backup_result": outcome["kind"],
                "backup_digest_match": outcome["record"].get("digest_match", False),
                "backup_declared_digest": spec.declared_digest,
                "backup_actual_digest": outcome["record"].get("actual_digest"),
                "switch_phase": phase,
                "post_switch_verification": "verified_ok" if outcome["kind"] == "verified" else "failed",
            }
            record["fallback"] = fb
            self.ledger.data["fallbacks"].append(fb)
            self.log({"kind": "volume_fallback", **fb})
            if outcome["kind"] == "verified":
                return self._mark_ready(sid, backup_id, outcome, f"{phase}:fallback")
            return self._mark_failed(
                sid,
                f"{reason_code}_and_backup_failed",
                f"{reason_text}；切换备用卷 {backup_id} 后仍校验/拉取失败",
                phase,
            )
        return self._mark_failed(
            sid,
            reason_code + "_no_backup",
            f"{reason_text}；该分片未声明可用备用卷，最终失败",
            phase,
        )

    def process_shard(self, sid: str, phase: str, order_index: int) -> str:
        record = self.ledger.shard_record(sid)
        spec = self._spec(sid)
        primary = spec.volume_id

        first = self.pull_once(sid, primary, 1, phase)
        record["attempts"].append(first["record"])
        self.log(
            {
                "kind": "attempt_finished",
                "shard_id": sid,
                "attempt_no": 1,
                "volume_id": primary,
                "result": first["kind"],
                "clock_end_tick": self.clock,
            }
        )
        if first["kind"] == "verified":
            return self._mark_ready(sid, primary, first, phase)
        if first["kind"] == "missing":
            return self._fallback_or_fail(sid, phase, "primary_missing", primary_attempts=1)

        self._build_retry_plan(sid)
        for retry_seq in range(1, spec.retry_limit + 1):
            attempt_no = retry_seq + 1
            outcome = self.pull_once(sid, primary, attempt_no, phase)
            record["attempts"].append(outcome["record"])
            plan_entry = record["retry_plan"][retry_seq - 1]
            record["retry_executed"].append(
                {
                    "retry_seq": retry_seq,
                    "volume_id": primary,
                    "actual_start_tick": outcome["record"]["clock_start_tick"],
                    "actual_end_tick": outcome["record"]["clock_end_tick"],
                    "result": outcome["kind"],
                    "digest_match": outcome["record"].get("digest_match", False),
                }
            )
            self.log(
                {
                    "kind": "retry_attempt_finished",
                    "shard_id": sid,
                    "retry_seq": retry_seq,
                    "attempt_no": attempt_no,
                    "volume_id": primary,
                    "result": outcome["kind"],
                    "clock_end_tick": self.clock,
                }
            )
            if outcome["kind"] == "verified":
                plan_entry["status"] = "executed_verified"
                for later in record["retry_plan"][retry_seq:]:
                    later["status"] = "not_needed_after_success"
                return self._mark_ready(sid, primary, outcome, phase, via_retry=retry_seq)
            if outcome["kind"] == "missing":
                plan_entry["status"] = "executed_missing"
                return self._fallback_or_fail(
                    sid, phase, "primary_missing", primary_attempts=attempt_no
                )
            plan_entry["status"] = "executed_checksum_mismatch"

        record["retry_exhausted"] = True
        return self._fallback_or_fail(
            sid,
            phase,
            "checksum_exhausted",
            primary_attempts=1 + spec.retry_limit,
        )

    # ------------------------------------------------------------------
    # 中断与续传
    # ------------------------------------------------------------------
    def _fire_interrupt(self, sid: str, event: Dict[str, Any]) -> None:
        record = self.ledger.shard_record(sid)
        spec = self._spec(sid)
        start = self.clock
        source = self.bundle.store_root / spec.volume_id / f"{sid}.bin"
        part_path = self.bundle.local_part_dir / f"{sid}.part"
        partial_bytes = int(event["partial_bytes"])
        if source.exists():
            part_path.write_bytes(source.read_bytes()[:partial_bytes])
        interrupt_at = start + int(event["abort_elapsed_ticks"])
        attempt = {
            "attempt_no": 1,
            "phase": "first_pass",
            "volume_id": spec.volume_id,
            "kind": "transfer_interrupted",
            "clock_start_tick": start,
            "interrupt_at_tick": interrupt_at,
            "abort_elapsed_ticks": int(event["abort_elapsed_ticks"]),
            "partial_bytes": partial_bytes,
            "partial_path": self._rel(part_path),
            "status": "interrupted",
            "injected_event_seq": int(event["seq"]),
            "conclusion": (
                f"传输途中收到中断事件 seq={event['seq']}：已落地 {partial_bytes}B 前缀后中断，"
                "分片未完整预取，不计入就绪"
            ),
        }
        record["attempts"].append(attempt)
        record["status"] = "interrupted"
        record["interrupt"] = {
            "event_seq": int(event["seq"]),
            "at_tick": interrupt_at,
            "abort_elapsed_ticks": int(event["abort_elapsed_ticks"]),
            "partial_bytes": partial_bytes,
        }
        self.status[sid] = "interrupted"
        self.ledger.data["interrupt"] = {
            "event_seq": int(event["seq"]),
            "kind": "transfer_interrupt",
            "order_index": int(event["order_index"]),
            "shard_id": sid,
            "clock_start_tick": start,
            "interrupt_at_tick": interrupt_at,
            "abort_elapsed_ticks": int(event["abort_elapsed_ticks"]),
            "partial_bytes": partial_bytes,
        }
        self.log({"kind": "transfer_interrupt_injected", **self.ledger.data["interrupt"]})

    def _build_resume_plan(self, checkpoint: Optional[Dict[str, Any]], interrupt_index: int) -> Dict[str, Any]:
        cp_time = int(checkpoint["checkpoint_time_tick"]) if checkpoint else 0
        resume_ids = [sid for idx, sid in enumerate(self.order) if idx > checkpoint["after_order_index"]]
        resume_list: List[Dict[str, Any]] = []
        estimated_clock = cp_time
        excluded_ready: List[str] = []
        for global_index, sid in enumerate(resume_ids):
            record = self.ledger.shard_record(sid)
            if record["status"] == "ready" and not record.get("invalidated"):
                excluded_ready.append(sid)
                continue
            step = self.plan_by_id[sid]
            start_est = estimated_clock
            complete_est = estimated_clock + step["time_breakdown"]["total_ticks"]
            resume_list.append(
                {
                    "resume_sequence": global_index + 1,
                    "order_index": step["order_index"],
                    "shard_id": sid,
                    "primary_volume_id": step["volume_id"],
                    "state_at_decision": self.status[sid],
                    "estimated_start_tick": start_est,
                    "estimated_complete_tick": complete_est,
                }
            )
            estimated_clock = complete_est
        if excluded_ready:
            raise RuntimeError(f"续传清单混入了已就绪且未失效的分片: {excluded_ready}")
        return {
            "resume_rule": (
                "以最近一个已完整预取且校验通过分片的完成逻辑时刻为续传点；"
                "仅重新拉取该点之后尚未完成（且未失效）的分片"
            ),
            "checkpoint": checkpoint,
            "interrupt_event_seq": int(self.interrupt_event["seq"]) if self.interrupt_event else None,
            "resume_from_order_index": interrupt_index,
            "resume_after_shard_id": checkpoint["after_shard_id"] if checkpoint else None,
            "resume_shard_ids": [item["shard_id"] for item in resume_list],
            "resume_list": resume_list,
            "excluded_ready_and_valid_shard_ids": [],
            "guard": "清单构造时已逐项排除 status=ready 且未失效的分片，并在执行前再次跳过",
        }

    def _run_resume(self, resume_doc: Dict[str, Any]) -> None:
        checkpoint = resume_doc["checkpoint"]
        self.clock = int(checkpoint["checkpoint_time_tick"]) if checkpoint else 0
        for entry in resume_doc["resume_list"]:
            sid = entry["shard_id"]
            if self.status.get(sid) == "ready":
                entry["execution_result"] = "skipped_already_ready"
                continue
            unready = self._unready_deps(sid)
            if unready:
                entry["execution_result"] = "blocked_by_unready_predecessor"
                self._mark_blocked(sid, unready, "resume")
                continue
            result = self.process_shard(sid, "resume", int(entry["order_index"]))
            entry["execution_result"] = result
            entry["actual_ready_at_tick"] = (
                self.ledger.shard_record(sid)["ready_at"] if result == "ready" else None
            )

    def _finalize_downstream(self) -> None:
        affected: List[Dict[str, Any]] = []
        for failure in self.ledger.data["final_failures"]:
            root = failure["shard_id"]
            for downstream in transitive_dependents(root, self.shards):
                record = self.ledger.shard_record(downstream)
                affected.append(
                    {
                        "root_failed_shard": root,
                        "affected_shard": downstream,
                        "status": record["status"],
                        "reason": record.get("blocked_reason") or record.get("failure_reason"),
                    }
                )
        self.ledger.data["downstream_affected"] = affected

    # ------------------------------------------------------------------
    # 主流程
    # ------------------------------------------------------------------
    def run(self) -> Dict[str, Any]:
        checkpoint: Optional[Dict[str, Any]] = None
        interrupt_index = int(self.interrupt_event["order_index"]) if self.interrupt_event else None

        for index, sid in enumerate(self.order):
            if interrupt_index is not None and index == interrupt_index:
                self._fire_interrupt(sid, self.interrupt_event)  # type: ignore[arg-type]
                break
            unready = self._unready_deps(sid)
            if unready:
                self._mark_blocked(sid, unready, "first_pass")
                continue
            self.process_shard(sid, "first_pass", index)
            if self.status[sid] == "ready":
                record = self.ledger.shard_record(sid)
                checkpoint = {
                    "after_order_index": index,
                    "after_shard_id": sid,
                    "checkpoint_time_tick": record["ready_at"],
                    "checkpoint_digest": record["verified_digest"],
                }

        resume_doc: Optional[Dict[str, Any]] = None
        if self.interrupt_event is not None:
            resume_doc = self._build_resume_plan(checkpoint, interrupt_index)  # type: ignore[arg-type]
            self.ledger.data["resume"] = resume_doc
            self._run_resume(resume_doc)
        else:
            self.ledger.data["resume"] = None

        self._finalize_downstream()
        return {
            "param_version": self.param_version,
            "order": self.order,
            "plan": self.plan,
            "mapping": [self.entries[sid].to_dict() for sid in [s.shard_id for s in self.shards]],
            "dep_violations": self.dep_violations,
            "records": self.ledger.data["shards"],
            "resume": resume_doc,
            "interrupt": self.ledger.data["interrupt"],
            "fallbacks": self.ledger.data["fallbacks"],
            "final_failures": self.ledger.data["final_failures"],
            "downstream_affected": self.ledger.data["downstream_affected"],
            "status": self.status,
        }
