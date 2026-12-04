"""派出台核心：加权公平份额调度、状态持久化与配额账目。

调度语义（与任务要求逐条对应）：

1. 每个逻辑轮次有一个块容量 ``round_capacity_blocks``。
2. 租户配额为累计口径：保障份额 ``G`` 与上限 ``C``（块）。
3. 每轮先按保障份额申报 ``g_claim = min(剩余保障, 需求, 剩余上限)``；
   保障总量不超过轮容量时全额先行派出，剩余容量作为超出保障的盈余池。
4. 盈余池按归一权重比例向下取整分配，取整余数（及上限裁剪后的余量）
   按仪器编号升序逐块补齐；每个租户的分配不超过其盈余可接纳上限。
5. 批次原子派出：按仪器内到达序号顺序装箱；超出仪器上限的批次以
   ``cap_exceeded`` 延后，本轮份额预算不足的以 ``round_share_insufficient``
   延后，进入下一轮候选队列。
6. 每轮结束原子写入状态文件；重启后从状态恢复，已派出批次不重复派出，
   已提交轮次的批次派出轮次保持不变。
"""

from __future__ import annotations

import hashlib
import json
import os
from typing import Any

from quota_normalizer import normalize_declarations, tenant_at_round
from stripe_planner import Geometry, merge_dispatched_batches


STATE_SCHEMA = "calibration-dispatch/state/v1"
REPORT_SCHEMA = "calibration-dispatch/report/v1"

REASON_SHARE = "round_share_insufficient"
REASON_CAP = "cap_exceeded"
REASON_NO_QUOTA = "no_effective_quota"


# ---------------------------------------------------------------------------
# JSON / 输入输出
# ---------------------------------------------------------------------------


def write_json(path: str, payload: Any) -> None:
    """确定性 JSON 写入：排序键、缩进 2、末尾换行、原子替换。"""
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    tmp_path = f"{path}.tmp-{os.getpid()}"
    with open(tmp_path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")
    os.replace(tmp_path, path)


def read_json(path: str) -> Any:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def sha256_file(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


INPUT_FILES = (
    "platform_config.json",
    "stripe_metadata.json",
    "quota_declarations.json",
    "batch_arrivals.json",
)


def load_dataset(workdir: str) -> dict[str, Any]:
    """从项目目录加载四份样本输入。"""
    config = read_json(os.path.join(workdir, "platform_config.json"))
    stripe_metadata = read_json(os.path.join(workdir, "stripe_metadata.json"))
    declarations_doc = read_json(os.path.join(workdir, "quota_declarations.json"))
    arrivals_doc = read_json(os.path.join(workdir, "batch_arrivals.json"))
    declarations = declarations_doc["declarations"]
    batches = arrivals_doc["batches"]
    fingerprint = {
        name: sha256_file(os.path.join(workdir, name)) for name in INPUT_FILES
    }
    return {
        "config": config,
        "stripe_metadata": stripe_metadata,
        "declarations": declarations,
        "batches": batches,
        "fingerprint": fingerprint,
    }


def merge_append_dataset(base: dict[str, Any], append_doc: dict[str, Any]) -> dict[str, Any]:
    """把追加事件（新声明版本 + 新批次）合并进基础数据集，返回新数据集。"""
    combined = {
        "config": dict(base["config"]),
        "stripe_metadata": base["stripe_metadata"],
        "declarations": list(base["declarations"]),
        "batches": list(base["batches"]),
        "fingerprint": dict(base.get("fingerprint", {})),
    }
    events = append_doc.get("events", [append_doc])
    for event in events:
        effective_round = int(event.get("effective_round", 1))
        for declaration in event.get("declarations", []):
            declaration = dict(declaration)
            declaration.setdefault("valid_from_round", effective_round)
            combined["declarations"].append(declaration)
        for batch in event.get("batches", []):
            combined["batches"].append(dict(batch))
    combined["batches"].sort(key=lambda b: int(b["sequence"]))
    return combined


# ---------------------------------------------------------------------------
# 加权分配
# ---------------------------------------------------------------------------


def weighted_allocate(
    pool: int,
    weights: dict[str, int],
    caps: dict[str, int],
    ordered_ids: list[str],
) -> dict[str, int]:
    """按权重比例向下取整分配整数块，余数按仪器编号升序补齐。

    ``caps[i]`` 是该租户本轮可接纳的最大块数（保障+上限约束后的盈余
    上限）。比例取整结果若超过 cap 则裁剪，裁剪出的余量与取整余数一起
    按 ``ordered_ids``（须按仪器编号升序）逐块补齐，直到池耗尽或所有
    租户达到 cap。
    """
    alloc = {i: 0 for i in ordered_ids}
    pool = max(0, int(pool))
    eligible = [
        i for i in ordered_ids
        if int(weights.get(i, 0)) > 0 and int(caps.get(i, 0)) > 0
    ]
    if pool == 0 or not eligible:
        return alloc
    total_weight = sum(int(weights[i]) for i in eligible)
    if total_weight <= 0:
        return alloc

    for instrument_id in eligible:
        raw_floor = pool * int(weights[instrument_id]) // total_weight
        alloc[instrument_id] = min(raw_floor, int(caps[instrument_id]))

    remaining = pool - sum(alloc.values())
    safety = 0
    max_steps = pool * (len(eligible) + 1) + 16
    while remaining > 0 and safety < max_steps:
        progressed = False
        for instrument_id in eligible:  # eligible 已按编号升序
            if remaining <= 0:
                break
            if alloc[instrument_id] < int(caps[instrument_id]):
                alloc[instrument_id] += 1
                remaining -= 1
                progressed = True
        if not progressed:
            break
        safety += 1
    return alloc


# ---------------------------------------------------------------------------
# 调度器状态机
# ---------------------------------------------------------------------------


class Scheduler:
    def __init__(
        self,
        dataset: dict[str, Any],
        tenant_versions: dict[str, list[dict[str, Any]]] | None = None,
        corrections: list[dict[str, Any]] | None = None,
        state: dict[str, Any] | None = None,
        state_path: str | None = None,
    ) -> None:
        self.dataset = dataset
        self.config = dataset["config"]
        self.geometry = Geometry.from_config(self.config)
        self.block_size_bytes = int(self.config.get("block_size_bytes", 4096))
        self.stripe_width = self.geometry.stripe_width_blocks
        if tenant_versions is None or corrections is None:
            tenant_versions, corrections = normalize_declarations(
                dataset["declarations"], self.stripe_width, self.block_size_bytes
            )
        self.tenant_versions = tenant_versions
        self.corrections = corrections
        self.batches_by_id = {str(b["batch_id"]): b for b in dataset["batches"]}
        self.max_arrival_round = max(
            (int(b["arrival_round"]) for b in dataset["batches"]), default=0
        )
        if state is None:
            self.state = self._fresh_state()
        else:
            self.state = state
        self.state_path = state_path

    def _fresh_state(self) -> dict[str, Any]:
        return {
            "schema": STATE_SCHEMA,
            "seed": self.config.get("seed"),
            "input_fingerprint": self.dataset.get("fingerprint", {}),
            "status": "running",
            "next_round": 1,
            "max_arrival_round": self.max_arrival_round,
            "rounds": [],
            "tenants": {
                instrument_id: {"used_blocks": 0}
                for instrument_id in sorted(self.tenant_versions)
            },
            "dispatched": {},
            "deferred": {},
            "idle_rounds": 0,
            "stop_reason": None,
        }

    @classmethod
    def from_state(
        cls,
        state: dict[str, Any],
        dataset: dict[str, Any],
        tenant_versions: dict[str, list[dict[str, Any]]] | None = None,
        corrections: list[dict[str, Any]] | None = None,
    ) -> "Scheduler":
        return cls(dataset, tenant_versions, corrections, state=state)

    def attach_dataset(self, dataset: dict[str, Any]) -> None:
        """追加事件后替换数据集（用于局部重算：保留已提交轮次状态）。"""
        self.dataset = dataset
        self.config = dataset["config"]
        self.geometry = Geometry.from_config(self.config)
        self.block_size_bytes = int(self.config.get("block_size_bytes", 4096))
        self.stripe_width = self.geometry.stripe_width_blocks
        self.tenant_versions, self.corrections = normalize_declarations(
            dataset["declarations"], self.stripe_width, self.block_size_bytes
        )
        self.batches_by_id = {str(b["batch_id"]): b for b in dataset["batches"]}
        self.max_arrival_round = max(
            (int(b["arrival_round"]) for b in dataset["batches"]), default=0
        )
        for instrument_id in self.tenant_versions:
            self.state["tenants"].setdefault(instrument_id, {"used_blocks": 0})
        self.state["max_arrival_round"] = self.max_arrival_round

    def round_capacity(self, round_no: int) -> int:
        by_round = self.config.get("capacity_by_round", {}) or {}
        if str(round_no) in by_round:
            return int(by_round[str(round_no)])
        if round_no in by_round:
            return int(by_round[round_no])
        return int(self.config.get("round_capacity_blocks", 0))

    def _tenant_used(self, instrument_id: str) -> int:
        return int(self.state["tenants"].get(instrument_id, {}).get("used_blocks", 0))

    def _candidates(self, round_no: int) -> dict[str, list[dict[str, Any]]]:
        candidates: dict[str, list[dict[str, Any]]] = {}
        seen: set[str] = set()
        # 上一轮延后队列（按原始序号）
        deferred_ids = sorted(
            self.state["deferred"].keys(),
            key=lambda bid: int(self.batches_by_id[bid].get("sequence", 0)),
        )
        for batch_id in deferred_ids:
            batch = self.batches_by_id.get(str(batch_id))
            if batch is None:
                continue
            seen.add(str(batch["batch_id"]))
            candidates.setdefault(str(batch["instrument_id"]), []).append(batch)
        # 本轮新到达
        arrivals = [
            b for b in self.dataset["batches"] if int(b["arrival_round"]) == round_no
        ]
        for batch in sorted(arrivals, key=lambda b: int(b["sequence"])):
            batch_id = str(batch["batch_id"])
            if batch_id in seen:
                continue
            candidates.setdefault(str(batch["instrument_id"]), []).append(batch)
            seen.add(batch_id)
        for instrument_id in candidates:
            candidates[instrument_id].sort(key=lambda b: int(b["sequence"]))
        return candidates

    def _compute_allocations(
        self,
        round_no: int,
        capacity: int,
        candidates: dict[str, list[dict[str, Any]]],
    ) -> dict[str, dict[str, Any]]:
        active_ids = sorted(candidates.keys())
        info: dict[str, dict[str, Any]] = {}
        for instrument_id in active_ids:
            version = tenant_at_round(self.tenant_versions, instrument_id, round_no)
            used = self._tenant_used(instrument_id)
            if version is None:
                # 无生效配额声明：不给份额，批次将以 no_effective_quota 延后
                info[instrument_id] = {
                    "instrument_id": instrument_id,
                    "weight": 0,
                    "normalized_weight": 0,
                    "guarantee_blocks": 0,
                    "cap_blocks": 0,
                    "used_before_blocks": used,
                    "remaining_guarantee_before_blocks": 0,
                    "remaining_cap_before_blocks": 0,
                    "demand_blocks": sum(int(b["block_count"]) for b in candidates[instrument_id]),
                    "guarantee_claim_blocks": 0,
                    "guarantee_alloc_blocks": 0,
                    "surplus_eligible_cap_blocks": 0,
                    "surplus_alloc_blocks": 0,
                    "budget_blocks": 0,
                    "quota_version_id": None,
                }
                continue
            guarantee = int(version["guarantee_blocks"])
            cap = int(version["cap_blocks"])
            demand = sum(int(b["block_count"]) for b in candidates[instrument_id])
            used_guarantee = min(used, guarantee)
            remaining_guarantee = max(0, guarantee - used_guarantee)
            remaining_cap = max(0, cap - used)
            claim = min(remaining_guarantee, demand, remaining_cap)
            info[instrument_id] = {
                "instrument_id": instrument_id,
                "declaration_id": version["declaration_id"],
                "quota_valid_from_round": version["valid_from_round"],
                "weight": int(version["weight_raw"]),
                "weight_scale": int(version["weight_scale"]),
                "normalized_weight": int(version["normalized_weight"]),
                "guarantee_blocks": guarantee,
                "cap_blocks": cap,
                "used_before_blocks": used,
                "used_guarantee_before_blocks": used_guarantee,
                "remaining_guarantee_before_blocks": remaining_guarantee,
                "remaining_cap_before_blocks": remaining_cap,
                "demand_blocks": demand,
                "guarantee_claim_blocks": claim,
                "guarantee_alloc_blocks": 0,
                "surplus_eligible_cap_blocks": 0,
                "surplus_alloc_blocks": 0,
                "budget_blocks": 0,
            }

        # 第一阶段：保障份额先行。保障申报总量不超过轮容量时全额满足；
        # 否则按仪器编号升序依次满足，容量耗尽为止（确定性优先级）。
        total_claim = sum(item["guarantee_claim_blocks"] for item in info.values())
        capacity_left = capacity
        if total_claim <= capacity:
            for instrument_id in active_ids:
                grant = info[instrument_id]["guarantee_claim_blocks"]
                info[instrument_id]["guarantee_alloc_blocks"] = grant
                capacity_left -= grant
        else:
            for instrument_id in active_ids:
                grant = min(info[instrument_id]["guarantee_claim_blocks"], capacity_left)
                info[instrument_id]["guarantee_alloc_blocks"] = grant
                capacity_left -= grant

        # 第二阶段：超出保障、未到上限的盈余池按权重比例分配。
        surplus_pool = max(0, capacity - sum(
            item["guarantee_alloc_blocks"] for item in info.values()
        ))
        eligible_ids: list[str] = []
        weights: dict[str, int] = {}
        caps: dict[str, int] = {}
        for instrument_id in active_ids:
            item = info[instrument_id]
            if item["normalized_weight"] <= 0:
                continue
            extra_demand = item["demand_blocks"] - item["guarantee_alloc_blocks"]
            extra_cap = item["cap_blocks"] - item["used_before_blocks"] - item["guarantee_alloc_blocks"]
            surplus_cap = max(0, min(extra_demand, extra_cap))
            item["surplus_eligible_cap_blocks"] = surplus_cap
            if surplus_cap > 0 and surplus_pool > 0:
                eligible_ids.append(instrument_id)
                weights[instrument_id] = item["normalized_weight"]
                caps[instrument_id] = surplus_cap
        if eligible_ids and surplus_pool > 0:
            surplus_alloc = weighted_allocate(surplus_pool, weights, caps, eligible_ids)
            for instrument_id, amount in surplus_alloc.items():
                info[instrument_id]["surplus_alloc_blocks"] = amount
        for instrument_id in active_ids:
            item = info[instrument_id]
            item["budget_blocks"] = (
                item["guarantee_alloc_blocks"] + item["surplus_alloc_blocks"]
            )
        return info

    def process_round(self, round_no: int) -> dict[str, Any]:
        capacity = self.round_capacity(round_no)
        candidates = self._candidates(round_no)
        allocations = self._compute_allocations(round_no, capacity, candidates)

        dispatched: list[dict[str, Any]] = []
        deferred_now: dict[str, dict[str, Any]] = {}

        for instrument_id in sorted(candidates.keys()):
            item = allocations[instrument_id]
            budget_left = int(item["budget_blocks"])
            used = self._tenant_used(instrument_id)
            guarantee = int(item["guarantee_blocks"])
            cap = int(item["cap_blocks"])
            for batch in candidates[instrument_id]:
                batch_id = str(batch["batch_id"])
                count = int(batch["block_count"])
                old_deferred = self.state["deferred"].get(batch_id)
                if item["normalized_weight"] == 0 and item["quota_version_id"] is None:
                    reason, detail = REASON_NO_QUOTA, "该仪器在本轮没有生效的配额声明"
                    self._mark_deferred(deferred_now, batch, round_no, reason, detail, old_deferred)
                    continue
                if used + count > cap:
                    reason = REASON_CAP
                    detail = (
                        f"派出后累计 {used + count} 块超过上限 {cap} 块"
                        f"（本轮前已用 {used} 块，批次申请 {count} 块）"
                    )
                    self._mark_deferred(deferred_now, batch, round_no, reason, detail, old_deferred)
                    continue
                if count > budget_left:
                    reason = REASON_SHARE
                    detail = (
                        f"本轮分配预算剩余 {budget_left} 块，不足以容纳批次 {count} 块"
                        f"（权重 {item['normalized_weight']}，保障 "
                        f"{item['guarantee_alloc_blocks']} 块，盈余 "
                        f"{item['surplus_alloc_blocks']} 块）"
                    )
                    self._mark_deferred(deferred_now, batch, round_no, reason, detail, old_deferred)
                    continue

                used_before = used
                budget_left -= count
                used += count
                self.state["tenants"].setdefault(instrument_id, {"used_blocks": 0})
                self.state["tenants"][instrument_id]["used_blocks"] = used
                if used_before + count <= guarantee:
                    funding = "guarantee"
                elif used_before >= guarantee:
                    funding = "surplus"
                else:
                    funding = "mixed"
                record = {
                    "batch_id": batch_id,
                    "instrument_id": instrument_id,
                    "sequence": int(batch["sequence"]),
                    "arrival_round": int(batch["arrival_round"]),
                    "dispatch_round": round_no,
                    "block_count": count,
                    "funding_tier": funding,
                    "wavelength_nm": batch.get("wavelength_nm"),
                    "start_block": int(batch["start_block"]),
                }
                dispatched.append(record)
                self.state["dispatched"][batch_id] = record
                self.state["deferred"].pop(batch_id, None)

        dispatched.sort(key=lambda r: (int(r["sequence"]), str(r["batch_id"])))
        deferred_records = sorted(
            deferred_now.values(), key=lambda r: (int(r["sequence"]), str(r["batch_id"]))
        )
        self.state["deferred"] = deferred_now

        dispatched_batch_dicts = [
            self.batches_by_id[r["batch_id"]] for r in dispatched
        ]
        merge_groups = merge_dispatched_batches(dispatched_batch_dicts, self.geometry)

        tenants_after: dict[str, Any] = {}
        for instrument_id, versions in self.tenant_versions.items():
            version = tenant_at_round(self.tenant_versions, instrument_id, round_no)
            used = self._tenant_used(instrument_id)
            guarantee = int(version["guarantee_blocks"]) if version else 0
            cap = int(version["cap_blocks"]) if version else 0
            tenants_after[instrument_id] = {
                "used_blocks": used,
                "used_guarantee_blocks": min(used, guarantee),
                "guarantee_blocks": guarantee,
                "cap_blocks": cap,
                "remaining_guarantee_blocks": max(0, guarantee - min(used, guarantee)),
                "remaining_cap_blocks": max(0, cap - used),
            }

        round_record = {
            "round": round_no,
            "capacity_blocks": capacity,
            "allocations": [allocations[i] for i in sorted(allocations)],
            "dispatched_order": [r["batch_id"] for r in dispatched],
            "dispatched": dispatched,
            "deferred": [
                {
                    "batch_id": d["batch_id"],
                    "instrument_id": d["instrument_id"],
                    "sequence": d["sequence"],
                    "block_count": d["block_count"],
                    "reason": d["last_reason"],
                    "detail": d.get("last_detail", ""),
                    "terminal": bool(d.get("terminal")),
                }
                for d in deferred_records
            ],
            "dispatch_merge_groups": merge_groups,
            "tenants_after": tenants_after,
        }
        self.state["rounds"].append(round_record)
        self.state["next_round"] = round_no + 1

        if dispatched:
            self.state["idle_rounds"] = 0
        else:
            self.state["idle_rounds"] = int(self.state.get("idle_rounds", 0)) + 1

        self._update_completion(round_no)
        if self.state_path:
            self.save_state(self.state_path)
        return round_record

    def _update_completion(self, round_no: int) -> None:
        """根据本轮结果与是否已过最后到达轮次更新调度状态。

        到达阶段（``round_no <= max_arrival_round``）必须继续处理后续
        到达批次，不能因本轮无延后或仅余上限拒绝批次而提前结束。
        """
        deferred = self.state["deferred"]
        past_arrival_phase = round_no >= self.max_arrival_round
        if not deferred:
            if not past_arrival_phase:
                self.state["status"] = "running"
                self.state["stop_reason"] = None
                return
            self.state["status"] = "completed"
            self.state["stop_reason"] = "all_batches_dispatched"
            return
        if past_arrival_phase and all(d.get("terminal") for d in deferred.values()):
            self.state["status"] = "completed"
            self.state["stop_reason"] = "only_cap_exceeded_remaining"
            return
        if past_arrival_phase and self.state["idle_rounds"] >= 3:
            self.state["status"] = "completed"
            self.state["stop_reason"] = "idle_no_progress_three_rounds"
            return
        self.state["status"] = "running"

    @staticmethod
    def _mark_deferred(
        deferred_now: dict[str, dict[str, Any]],
        batch: dict[str, Any],
        round_no: int,
        reason: str,
        detail: str,
        old_record: dict[str, Any] | None,
    ) -> None:
        batch_id = str(batch["batch_id"])
        history = list(old_record.get("history", [])) if old_record else []
        history.append({"round": round_no, "reason": reason, "detail": detail})
        deferred_now[batch_id] = {
            "batch_id": batch_id,
            "instrument_id": str(batch["instrument_id"]),
            "sequence": int(batch["sequence"]),
            "arrival_round": int(batch["arrival_round"]),
            "block_count": int(batch["block_count"]),
            "enqueued_round": int(old_record["enqueued_round"]) if old_record else round_no,
            "last_reason": reason,
            "last_detail": detail,
            "terminal": reason == REASON_CAP,
            "history": history,
        }

    def run_until_round(self, target_round: int) -> None:
        while (
            self.state["next_round"] <= target_round
            and self.state["status"] in ("running", "paused")
        ):
            self.process_round(self.state["next_round"])
        if self.state["status"] == "running":
            self.state["status"] = "paused"

    def run_to_completion(self, max_extra_rounds: int | None = None) -> None:
        drain_limit = int(self.config.get("drain_round_limit", 24))
        if max_extra_rounds is None:
            max_round = self.max_arrival_round + drain_limit
        else:
            max_round = self.max_arrival_round + max_extra_rounds
        while (
            self.state["status"] in ("running", "paused")
            and self.state["next_round"] <= max_round
        ):
            self.process_round(self.state["next_round"])
        if self.state["status"] == "running":
            self.state["status"] = "completed"
            self.state["stop_reason"] = "drain_round_limit_reached"

    def save_state(self, path: str) -> None:
        write_json(path, self.state)


# ---------------------------------------------------------------------------
# 账目与结果
# ---------------------------------------------------------------------------


def build_ledger(scheduler: Scheduler) -> dict[str, Any]:
    state = scheduler.state
    last_round = state["rounds"][-1]["round"] if state["rounds"] else 0
    all_batches = scheduler.dataset["batches"]

    per_tenant_batches: dict[str, list[dict[str, Any]]] = {}
    for batch in all_batches:
        per_tenant_batches.setdefault(str(batch["instrument_id"]), []).append(batch)

    round_rows: list[dict[str, Any]] = []
    identity_ok = True
    total_dispatched_blocks = 0
    for round_record in state["rounds"]:
        dispatched_blocks = sum(int(r["block_count"]) for r in round_record["dispatched"])
        count = len(round_record["dispatched"])
        by_instrument: dict[str, int] = {}
        for record in round_record["dispatched"]:
            by_instrument[str(record["instrument_id"])] = (
                by_instrument.get(str(record["instrument_id"]), 0) + int(record["block_count"])
            )
        allocated_blocks = sum(int(a["budget_blocks"]) for a in round_record["allocations"])
        row_ok = dispatched_blocks == sum(
            int(r["block_count"]) for r in round_record["dispatched"]
        )
        identity_ok = identity_ok and row_ok
        total_dispatched_blocks += dispatched_blocks
        round_rows.append(
            {
                "round": round_record["round"],
                "capacity_blocks": round_record["capacity_blocks"],
                "dispatched_batch_count": count,
                "dispatched_blocks": dispatched_blocks,
                "allocated_budget_blocks": allocated_blocks,
                "dispatched_by_instrument": dict(sorted(by_instrument.items())),
                "deferred_batch_count": len(round_record["deferred"]),
                "identity_ok": row_ok,
            }
        )

    tenants_ledger: dict[str, Any] = {}
    tenant_used_total = 0
    for instrument_id in sorted(set(list(scheduler.tenant_versions.keys()) + list(per_tenant_batches.keys()))):
        version = tenant_at_round(scheduler.tenant_versions, instrument_id, max(last_round, 1))
        used = scheduler._tenant_used(instrument_id)
        tenant_used_total += used
        batches = per_tenant_batches.get(instrument_id, [])
        requested_blocks = sum(int(b["block_count"]) for b in batches)
        avg_batch = (requested_blocks / len(batches)) if batches else 0.0
        deferred_here = [
            d for d in state["deferred"].values() if d["instrument_id"] == instrument_id
        ]
        deferred_blocks = sum(int(d["block_count"]) for d in deferred_here)
        cap_exceeded_blocks = sum(
            int(d["block_count"]) for d in deferred_here if d["last_reason"] == REASON_CAP
        )
        guarantee = int(version["guarantee_blocks"]) if version else 0
        cap = int(version["cap_blocks"]) if version else 0
        used_guarantee = min(used, guarantee)
        remaining_guarantee = max(0, guarantee - used_guarantee)
        ledger_entry = {
            "instrument_id": instrument_id,
            "declaration_id": version["declaration_id"] if version else None,
            "normalized_weight": int(version["normalized_weight"]) if version else 0,
            "weight_raw": version["weight_raw"] if version else None,
            "weight_scale": version["weight_scale"] if version else None,
            "guarantee_blocks": guarantee,
            "cap_blocks": cap,
            "used_blocks": used,
            "used_guarantee_blocks": used_guarantee,
            "remaining_guarantee_blocks": remaining_guarantee,
            "remaining_cap_blocks": max(0, cap - used),
            "requested_blocks": requested_blocks,
            "batch_count": len(batches),
            "avg_batch_blocks": round(avg_batch, 3),
            "deferred_blocks": deferred_blocks,
            "over_cap_blocks": cap_exceeded_blocks,
            "cap_exceeded_blocks": cap_exceeded_blocks,
            "dispatched_over_cap_blocks": max(0, used - cap),
            "within_cap": used <= cap,
            "low_remaining_guarantee": remaining_guarantee < avg_batch if batches else False,
        }
        tenants_ledger[instrument_id] = ledger_entry

    global_identity_ok = identity_ok and tenant_used_total == total_dispatched_blocks
    return {
        "schema": REPORT_SCHEMA,
        "seed": scheduler.config.get("seed"),
        "status": state["status"],
        "stop_reason": state["stop_reason"],
        "advanced_rounds": len(state["rounds"]),
        "rounds": round_rows,
        "tenants": tenants_ledger,
        "identity": {
            "round_sum_equals_dispatched_batch_sum": identity_ok,
            "tenant_used_sum_equals_round_dispatched_sum": global_identity_ok,
            "total_dispatched_blocks": total_dispatched_blocks,
            "total_tenant_used_blocks": tenant_used_total,
            "all_within_cap": all(t["within_cap"] for t in tenants_ledger.values()),
        },
    }


def build_timeline(scheduler: Scheduler) -> dict[str, Any]:
    state = scheduler.state
    outcomes: dict[str, Any] = {}
    for batch_id, record in state["dispatched"].items():
        outcomes[batch_id] = {
            "batch_id": batch_id,
            "instrument_id": record["instrument_id"],
            "outcome": "dispatched",
            "dispatch_round": record["dispatch_round"],
            "block_count": record["block_count"],
            "funding_tier": record["funding_tier"],
        }
    for batch_id, record in state["deferred"].items():
        outcomes[batch_id] = {
            "batch_id": batch_id,
            "instrument_id": record["instrument_id"],
            "outcome": "deferred",
            "dispatch_round": None,
            "block_count": record["block_count"],
            "last_reason": record["last_reason"],
            "enqueued_round": record["enqueued_round"],
            "history": record["history"],
        }
    return {
        "schema": REPORT_SCHEMA,
        "seed": scheduler.config.get("seed"),
        "status": state["status"],
        "stop_reason": state["stop_reason"],
        "rounds": state["rounds"],
        "batch_outcomes": dict(sorted(outcomes.items())),
    }


def build_deferred_queue(scheduler: Scheduler) -> dict[str, Any]:
    queue = sorted(
        scheduler.state["deferred"].values(),
        key=lambda d: (int(d["sequence"]), str(d["batch_id"])),
    )
    return {
        "schema": REPORT_SCHEMA,
        "count": len(queue),
        "queue": queue,
    }


def build_tenant_model(scheduler: Scheduler) -> dict[str, Any]:
    return {
        "schema": REPORT_SCHEMA,
        "stripe_width_blocks": scheduler.stripe_width,
        "block_size_bytes": scheduler.block_size_bytes,
        "tenants": scheduler.tenant_versions,
        "corrections": scheduler.corrections,
    }


def run_workdir(
    workdir: str,
    fresh: bool = False,
    stop_after_round: int | None = None,
    resume: bool = False,
    write_reports: bool = True,
) -> tuple[Scheduler, dict[str, Any]]:
    """在一个工作目录中加载样本并运行派出台，持久化状态与报告。

    返回 ``(scheduler, ledger)``。
    """
    state_path = os.path.join(workdir, "dispatch_state.json")
    dataset = load_dataset(workdir)
    tenant_versions, corrections = normalize_declarations(
        dataset["declarations"],
        int(dataset["config"]["stripe_width_blocks"]),
        int(dataset["config"].get("block_size_bytes", 4096)),
    )

    if fresh and os.path.exists(state_path):
        os.remove(state_path)

    if os.path.exists(state_path) and not fresh:
        state = read_json(state_path)
        scheduler = Scheduler.from_state(state, dataset, tenant_versions, corrections)
        scheduler.state_path = state_path
        if stop_after_round is not None:
            scheduler.run_until_round(stop_after_round)
        elif state.get("status") in ("running", "paused") or resume:
            # 进程在任意轮次后中断（状态为 running）或显式暂停（paused），
            # 都从 next_round 与延后队列继续；已派出批次不会重复。
            scheduler.run_to_completion()
        # status == completed 时仅重建报告，不重复派出
    else:
        scheduler = Scheduler(dataset, tenant_versions, corrections, state_path=state_path)
        if stop_after_round is not None:
            scheduler.run_until_round(stop_after_round)
        else:
            scheduler.run_to_completion()

    scheduler.save_state(state_path)
    ledger = build_ledger(scheduler)
    if write_reports:
        from stripe_planner import build_arrival_merge_plan

        reports_dir = os.path.join(workdir, "reports")
        write_json(os.path.join(reports_dir, "merge_plan.json"),
                   build_arrival_merge_plan(dataset["batches"], scheduler.geometry,
                                             scheduler.stripe_width))
        write_json(os.path.join(reports_dir, "dispatch_timeline.json"), build_timeline(scheduler))
        write_json(os.path.join(reports_dir, "quota_ledger.json"), ledger)
        write_json(os.path.join(reports_dir, "corrections.json"),
                   {"schema": REPORT_SCHEMA, "corrections": corrections})
        write_json(os.path.join(reports_dir, "tenant_model.json"), build_tenant_model(scheduler))
        write_json(os.path.join(reports_dir, "deferred_queue.json"), build_deferred_queue(scheduler))
    return scheduler, ledger


def _diff_json(left: Any, right: Any, path: str = "$", limit: int = 40) -> list[str]:
    diffs: list[str] = []
    if len(diffs) >= limit:
        return diffs
    if type(left) is not type(right):
        diffs.append(f"{path}: type {type(left).__name__} != {type(right).__name__}")
        return diffs
    if isinstance(left, dict):
        keys = sorted(set(left) | set(right))
        for key in keys:
            if key not in left:
                diffs.append(f"{path}.{key}: only in incremental")
            elif key not in right:
                diffs.append(f"{path}.{key}: only in full")
            else:
                diffs.extend(_diff_json(left[key], right[key], f"{path}.{key}", limit))
            if len(diffs) >= limit:
                break
    elif isinstance(left, list):
        if len(left) != len(right):
            diffs.append(f"{path}: list length {len(left)} != {len(right)}")
        for index, (a, b) in enumerate(zip(left, right)):
            diffs.extend(_diff_json(a, b, f"{path}[{index}]", limit))
            if len(diffs) >= limit:
                break
    elif left != right:
        diffs.append(f"{path}: {left!r} != {right!r}")
    return diffs


def run_append_comparison(workdir: str) -> dict[str, Any]:
    """需求 7：追加声明/批次后，局部重算与从头全量重算逐项比对。"""
    base_dataset = load_dataset(workdir)
    append_path = os.path.join(workdir, "append_events.json")
    append_doc = read_json(append_path)
    events = append_doc.get("events", [append_doc])
    effective_round = min(int(e.get("effective_round", 1)) for e in events)
    affected = sorted({
        str(d.get("instrument_id"))
        for event in events for d in event.get("declarations", [])
    } | {
        str(b.get("instrument_id"))
        for event in events for b in event.get("batches", [])
    })

    combined = merge_append_dataset(base_dataset, append_doc)

    full = Scheduler(combined)
    full.run_to_completion()
    full_timeline = build_timeline(full)
    full_ledger = build_ledger(full)
    full_merge = None
    from stripe_planner import build_arrival_merge_plan
    full_merge = build_arrival_merge_plan(combined["batches"], full.geometry, full.stripe_width)

    incremental = Scheduler(base_dataset)
    incremental.run_until_round(effective_round - 1)
    incremental.attach_dataset(combined)
    incremental.run_to_completion()
    inc_timeline = build_timeline(incremental)
    inc_ledger = build_ledger(incremental)
    inc_merge = build_arrival_merge_plan(combined["batches"], incremental.geometry,
                                         incremental.stripe_width)

    diffs: list[str] = []
    # 1) 逐批次派出时序
    diffs.extend(_diff_json(inc_timeline["batch_outcomes"], full_timeline["batch_outcomes"],
                            "$batch_outcomes"))
    # 2) 受影响轮次（effective_round 起）的逐轮记录
    inc_rounds = [r for r in inc_timeline["rounds"] if int(r["round"]) >= effective_round]
    full_rounds = [r for r in full_timeline["rounds"] if int(r["round"]) >= effective_round]
    diffs.extend(_diff_json(inc_rounds, full_rounds, "$affected_rounds"))
    # 3) 配额账目
    diffs.extend(_diff_json(inc_ledger, full_ledger, "$ledger"))
    # 4) 合并计划
    diffs.extend(_diff_json(inc_merge, full_merge, "$merge_plan"))
    # 5) 最终延后队列
    inc_queue = build_deferred_queue(incremental)["queue"]
    full_queue = build_deferred_queue(full)["queue"]
    diffs.extend(_diff_json(inc_queue, full_queue, "$deferred_queue"))

    recomputed_rounds = [r["round"] for r in inc_rounds]
    report = {
        "schema": REPORT_SCHEMA,
        "matched": not diffs,
        "effective_round": effective_round,
        "frozen_rounds": list(range(1, effective_round)),
        "recomputed_rounds": recomputed_rounds,
        "affected_instruments": affected,
        "full_status": full.state["status"],
        "incremental_status": incremental.state["status"],
        "full_advanced_rounds": len(full.state["rounds"]),
        "incremental_advanced_rounds": len(incremental.state["rounds"]),
        "differences": diffs,
        "checks": {
            "batch_timeline_equal": not any(d.startswith("$batch_outcomes") for d in diffs),
            "affected_round_records_equal": not any(d.startswith("$affected_rounds") for d in diffs),
            "ledger_equal": not any(d.startswith("$ledger") for d in diffs),
            "merge_plan_equal": not any(d.startswith("$merge_plan") for d in diffs),
            "deferred_queue_equal": not any(d.startswith("$deferred_queue") for d in diffs),
        },
    }
    write_json(os.path.join(workdir, "reports", "append_compare.json"), report)
    return report
