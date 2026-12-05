"""固定种子的确定性巡检数据集生成器与内嵌真值。

生成内容包括：批次资料清单、交接签署序列、上传提交回执序列、补传记录、
批次依赖边，以及若干故意构造的非法事件（用于拒收核对）。
同一 (seed, batch_count, timeout_limit) 下所有记录与真值完全可复现。
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Any, Optional

from . import GENERATOR_VERSION
from .model import (
    KIND_IMAGE_SHARD,
    KIND_MEASURE_POINT,
    KIND_MILEAGE_STAKE,
    SIGNAL_COMMIT,
    SIGNAL_HANDOVER,
)

BASE_LOGICAL_TIME = 100_000

SIGNERS = ["周敏", "李岩", "王芳", "赵磊", "陈静", "刘洋", "孙鹏", "吴迪"]

SAMPLE_HANDOVER_FIRST = "HANDOVER_FIRST"
SAMPLE_RECEIPT_MISSING = "RECEIPT_MISSING_WITHIN_CAP"
SAMPLE_SAME_TIME = "SAME_TIME_TIE"
SAMPLE_TIMEOUT_SUPPLEMENT = "TIMEOUT_THEN_SUPPLEMENT"


@dataclass
class GeneratedDataset:
    raw: dict[str, Any]
    truth: dict[str, Any]


@dataclass
class _BatchPlan:
    index: int
    batch_no: str
    terminal_id: str
    title: str
    handover_point: str
    sample_class: str
    created_time: int = 0
    sign_time: Optional[int] = None
    sign_id: Optional[str] = None
    receipt_time: Optional[int] = None
    receipt_id: Optional[str] = None
    receipt_transaction: Optional[str] = None
    supplements: list[dict[str, Any]] = field(default_factory=list)
    depends_on: list[str] = field(default_factory=list)
    segment: Optional[str] = None
    control_point: Optional[str] = None
    arrival_profile: str = "LOGICAL"
    items: list[dict[str, Any]] = field(default_factory=list)
    steps: list[dict[str, Any]] = field(default_factory=list)

    @property
    def batch_uid(self) -> str:
        return f"{self.terminal_id}/{self.batch_no}"


def _mileage(rng: random.Random, zone: int) -> tuple[str, str]:
    km = 10 + zone
    start_m = rng.randint(0, 800)
    length = rng.choice([10, 15, 20, 25, 30])
    end_m = start_m + length
    if end_m >= 1000:
        return f"K{km}+{start_m:03d}", f"K{km + 1}+{end_m - 1000:03d}"
    return f"K{km}+{start_m:03d}", f"K{km}+{end_m:03d}"


def _build_materials(rng: random.Random, plan: _BatchPlan) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    zone = plan.index
    segment = plan.segment or f"SEG-LS{zone:02d}"
    for k in range(1, rng.randint(2, 4) + 1):
        start, end = _mileage(rng, zone)
        resources = [segment]
        if plan.control_point:
            resources.append(plan.control_point)
        items.append(
            {
                "item_id": f"IMG-{plan.batch_no}-{k:02d}",
                "kind": KIND_IMAGE_SHARD,
                "name": f"衬砌图像分片 {plan.batch_no}-{k:02d}",
                "mileage": f"{start}~{end}",
                "resource_ids": resources,
                "location": f"衬砌面 {segment} 环号 {rng.randint(100, 999)}",
            }
        )
    for k in range(1, rng.randint(1, 2) + 1):
        km = 10 + zone
        meter = rng.randint(0, 999)
        items.append(
            {
                "item_id": f"STK-{plan.batch_no}-{k:02d}",
                "kind": KIND_MILEAGE_STAKE,
                "name": f"里程桩号记录 {plan.batch_no}-{k:02d}",
                "mileage": f"K{km}+{meter:03d}",
                "resource_ids": [segment],
                "location": f"桩号 ZK{km}+{meter:03d}",
            }
        )
    for k in range(1, rng.randint(1, 2) + 1):
        control = plan.control_point or f"CP-{zone:02d}"
        items.append(
            {
                "item_id": f"MP-{plan.batch_no}-{k:02d}",
                "kind": KIND_MEASURE_POINT,
                "name": f"测量点记录 {plan.batch_no}-{k:02d}",
                "mileage": f"K{10 + zone}+{rng.randint(0, 999):03d}",
                "resource_ids": [segment, control],
                "location": f"控制点 {control} 测量点 {k}",
            }
        )
    return items


def _role_specs(batch_count: int, timeout_limit: int) -> list[_BatchPlan]:
    """按固定角色表构造批次计划；只保留实际存在的批次序号。"""
    L = timeout_limit
    specs: list[_BatchPlan] = []

    def add(**kwargs: Any) -> _BatchPlan:
        plan = _BatchPlan(**kwargs)
        specs.append(plan)
        return plan

    add(
        index=1, batch_no="B001", terminal_id="T-01",
        title="左线K10+000~K10+060 衬砌巡检批次", handover_point="HD-01 洞口交接亭",
        sample_class=SAMPLE_HANDOVER_FIRST, created_time=BASE_LOGICAL_TIME,
        sign_time=BASE_LOGICAL_TIME + 4, sign_id="SIGN-B001-001",
        receipt_time=BASE_LOGICAL_TIME + 9, receipt_id="RCPT-B001-001",
        receipt_transaction="TX-B001-00001",
        segment="SEG-LS01", arrival_profile="LOGICAL",
    )
    add(
        index=2, batch_no="B002", terminal_id="T-01",
        title="左线K11+200~K11+260 衬砌巡检批次", handover_point="HD-02 二号横通道交接点",
        sample_class=SAMPLE_RECEIPT_MISSING, created_time=0,
        sign_time=0, sign_id="SIGN-B002-001",
        segment="SEG-LS02", arrival_profile="LOGICAL",
    )
    add(
        index=3, batch_no="B003", terminal_id="T-02",
        title="右线K12+100~K12+160 衬砌巡检批次", handover_point="HD-03 右洞交接口",
        sample_class=SAMPLE_SAME_TIME, created_time=BASE_LOGICAL_TIME + 200,
        sign_time=BASE_LOGICAL_TIME + 212, sign_id="SIGN-B003-001",
        receipt_time=BASE_LOGICAL_TIME + 212, receipt_id="RCPT-B003-001",
        receipt_transaction="TX-B003-00003",
        segment="SEG-LS03", arrival_profile="TIE",
    )
    add(
        index=4, batch_no="B004", terminal_id="T-03",
        title="左线K13+400~K13+520 衬砌巡检批次", handover_point="HD-04 斜井交接点",
        sample_class=SAMPLE_TIMEOUT_SUPPLEMENT, created_time=BASE_LOGICAL_TIME + 300,
        sign_time=BASE_LOGICAL_TIME + 305, sign_id="SIGN-B004-001",
        receipt_time=BASE_LOGICAL_TIME + 300 + L + 20, receipt_id="RCPT-B004-LATE-001",
        receipt_transaction="TX-B004-LATE-004",
        segment="SEG-LS09", arrival_profile="LOGICAL",
        supplements=[
            {
                "supplement_id": "SUP-B004-001",
                "time_offset": L + 12,
                "updated_resource_ids": ["SEG-LS09"],
                "note": "超时后补传 SEG-LS09 区段重拍图像分片与测量点",
                "item_template": "SUP",
            }
        ],
    )
    if batch_count >= 5:
        add(
            index=5, batch_no="B005", terminal_id="T-03",
            title="左线K13+520~K13+600 衬砌巡检批次", handover_point="HD-05 斜井交接点",
            sample_class="C1_CLUSTER_MEMBER", created_time=BASE_LOGICAL_TIME + 400,
            sign_time=BASE_LOGICAL_TIME + 404, sign_id="SIGN-B005-001",
            receipt_time=BASE_LOGICAL_TIME + 410, receipt_id="RCPT-B005-001",
            receipt_transaction="TX-B005-00005",
            segment="SEG-LS09", depends_on=["T-03/B004"], arrival_profile="LOGICAL",
        )
    if batch_count >= 6:
        add(
            index=6, batch_no="B006", terminal_id="T-04",
            title="右线K13+440~K13+500 衬砌巡检批次", handover_point="HD-06 斜井交接点",
            sample_class="C1_SHARED_RESOURCE", created_time=BASE_LOGICAL_TIME + 430,
            sign_time=BASE_LOGICAL_TIME + 433, sign_id="SIGN-B006-001",
            receipt_time=BASE_LOGICAL_TIME + 438, receipt_id="RCPT-B006-001",
            receipt_transaction="TX-B006-00006",
            segment="SEG-LS09", arrival_profile="LOGICAL",
        )
    if batch_count >= 7:
        add(
            index=7, batch_no="B007", terminal_id="T-04",
            title="右线K13+600~K13+680 衬砌巡检批次", handover_point="HD-07 二号横通道交接点",
            sample_class="TIMEOUT_UNRESOLVED_COMMIT", created_time=BASE_LOGICAL_TIME + 290,
            sign_time=BASE_LOGICAL_TIME + 294, sign_id="SIGN-B007-001",
            segment="SEG-LS07", depends_on=["T-03/B005"], arrival_profile="LOGICAL",
        )
    if batch_count >= 8:
        add(
            index=8, batch_no="B008", terminal_id="T-02",
            title="右线K15+000~K15+080 衬砌巡检批次", handover_point="HD-08 右洞交接口",
            sample_class="C2_SHARED_CONTROL", created_time=BASE_LOGICAL_TIME + 680,
            sign_time=BASE_LOGICAL_TIME + 683, sign_id="SIGN-B008-001",
            receipt_time=BASE_LOGICAL_TIME + 687, receipt_id="RCPT-B008-001",
            receipt_transaction="TX-B008-00008",
            segment="SEG-LS08", control_point="CP-11", arrival_profile="LOGICAL",
        )
    if batch_count >= 9:
        add(
            index=9, batch_no="B009", terminal_id="T-02",
            title="右线K15+080~K15+160 衬砌巡检批次", handover_point="HD-09 右洞交接口",
            sample_class="SUPPLEMENT_ROOT_C2", created_time=BASE_LOGICAL_TIME + 700,
            sign_time=BASE_LOGICAL_TIME + 703, sign_id="SIGN-B009-001",
            receipt_time=BASE_LOGICAL_TIME + 709, receipt_id="RCPT-B009-001",
            receipt_transaction="TX-B009-00009",
            segment="SEG-LS08", control_point="CP-11", arrival_profile="LOGICAL",
            supplements=[
                {
                    "supplement_id": "SUP-B009-001",
                    "time_offset": 120,
                    "updated_resource_ids": ["CP-11"],
                    "note": "补传 CP-11 控制点复测测量点记录",
                    "item_template": "CP",
                }
            ],
        )
    if batch_count >= 10:
        add(
            index=10, batch_no="B010", terminal_id="T-03",
            title="左线K15+160~K15+240 衬砌巡检批次", handover_point="HD-10 左洞交接亭",
            sample_class="C2_TRANSITIVE_CHAIN", created_time=BASE_LOGICAL_TIME + 740,
            sign_time=BASE_LOGICAL_TIME + 744, sign_id="SIGN-B010-001",
            receipt_time=BASE_LOGICAL_TIME + 750, receipt_id="RCPT-B010-001",
            receipt_transaction="TX-B010-00010",
            segment="SEG-LS10", depends_on=["T-02/B009"], arrival_profile="LOGICAL",
        )
    if batch_count >= 11:
        add(
            index=11, batch_no="B011", terminal_id="T-01",
            title="左线K16+000~K16+060 衬砌巡检批次", handover_point="HD-11 洞口交接亭",
            sample_class="TIMEOUT_MISSING_BOTH", created_time=0,
            segment="SEG-LS11", control_point="CP-17", arrival_profile="LOGICAL",
        )
    if batch_count >= 12:
        add(
            index=12, batch_no="B012", terminal_id="T-04",
            title="右线K17+000~K17+070 衬砌巡检批次", handover_point="HD-12 二号横通道交接点",
            sample_class="REVERSED_ARRIVAL_NORMAL", created_time=BASE_LOGICAL_TIME + 600,
            sign_time=BASE_LOGICAL_TIME + 604, sign_id="SIGN-B012-001",
            receipt_time=BASE_LOGICAL_TIME + 612, receipt_id="RCPT-B012-001",
            receipt_transaction="TX-B012-00012",
            segment="SEG-LS12", arrival_profile="RECEIPT_FIRST",
        )
    return specs


def _expected_steps(plan: _BatchPlan, horizon: int, limit: int) -> list[dict[str, Any]]:
    """按内核同一套规则预演轨迹，作为内嵌真值的轨迹 oracle。"""
    items = list(plan.steps)
    rank = {"SIGN": 0, "RECEIPT": 1, "SUPPLEMENT": 2}
    items.sort(key=lambda item: (item["logical_time"], rank[item["signal_kind"]]))
    steps: list[dict[str, Any]] = []
    handover_done = False
    commit_done = False
    timeout_done = False
    timeout_observed: Optional[int] = None
    timeout_missing: list[str] = []
    due: Optional[int] = None

    def scan(at: int) -> None:
        nonlocal timeout_done, timeout_observed, timeout_missing, due
        if timeout_done or (handover_done and commit_done):
            return
        if at - plan.created_time > limit:
            timeout_done = True
            timeout_observed = at
            due = plan.created_time + limit + 1
            timeout_missing = []
            if not handover_done:
                timeout_missing.append(SIGNAL_HANDOVER)
            if not commit_done:
                timeout_missing.append(SIGNAL_COMMIT)
            steps.append(
                {
                    "signal_kind": "TIMEOUT",
                    "event_id": f"TIMEOUT:{plan.batch_uid}",
                    "logical_time": at,
                }
            )

    ticks = sorted({item["logical_time"] for item in items})
    for tick in ticks:
        scan(tick)
        for item in (i for i in items if i["logical_time"] == tick):
            steps.append(
                {
                    "signal_kind": item["signal_kind"],
                    "event_id": item["event_id"],
                    "logical_time": tick,
                }
            )
            if item["signal_kind"] == "SIGN":
                handover_done = True
            elif item["signal_kind"] == "RECEIPT":
                commit_done = True
    scan(horizon)
    return steps, timeout_done, due, timeout_observed, timeout_missing


def generate_dataset(seed: int, batch_count: int, timeout_limit: int) -> GeneratedDataset:
    if batch_count < 4:
        raise ValueError("batch_count 至少为 4，以覆盖四类标准样本")
    if timeout_limit < 1:
        raise ValueError("timeout_limit 必须为正整数")

    rng = random.Random(seed)
    plans = _role_specs(batch_count, timeout_limit)

    fixed_event_times: list[int] = []
    for plan in plans:
        if plan.sign_time is not None:
            fixed_event_times.append(plan.sign_time)
        if plan.receipt_time is not None:
            fixed_event_times.append(plan.receipt_time)
        for sup in plan.supplements:
            sup["logical_time"] = plan.created_time + sup["time_offset"]
            fixed_event_times.append(sup["logical_time"])

    h0 = max(fixed_event_times, default=BASE_LOGICAL_TIME)
    b002 = next((p for p in plans if p.batch_no == "B002"), None)
    if b002 is not None:
        # 让回执缺失样本的等待跨度恰好等于上限（判定为“未超过”），
        # 从而对任意正整数 timeout 都稳定保持“缺失但不超时”的样本语义。
        b002.created_time = h0 - timeout_limit
        b002.sign_time = b002.created_time
        b002.sign_id = "SIGN-B002-001"
    horizon = h0
    b011 = next((p for p in plans if p.batch_no == "B011"), None)
    if b011 is not None:
        b011.created_time = horizon - timeout_limit - 5
    timeout_both_times = [
        p.created_time for p in plans if p.sample_class == "TIMEOUT_MISSING_BOTH"
    ]
    horizon = max([horizon] + timeout_both_times)

    manifest_records: list[dict[str, Any]] = []
    sign_records: list[dict[str, Any]] = []
    receipt_records: list[dict[str, Any]] = []
    supplement_records: list[dict[str, Any]] = []
    dependency_edges: list[dict[str, Any]] = []
    ingest_groups: dict[str, list[dict[str, Any]]] = {}
    truth_batches: list[dict[str, Any]] = []
    labels: dict[str, str] = {}

    def ingest_add(group_key: str, record: dict[str, Any]) -> None:
        ingest_groups.setdefault(group_key, []).append(record)

    for plan in plans:
        uid = plan.batch_uid
        labels[uid] = plan.sample_class
        plan.items = _build_materials(rng, plan)
        signer = rng.choice(SIGNERS)

        manifest_records.append(
            {
                "manifest_id": f"MAN-{plan.batch_no}",
                "terminal_id": plan.terminal_id,
                "batch_no": plan.batch_no,
                "batch_title": plan.title,
                "created_logical_time": plan.created_time,
                "handover_point": plan.handover_point,
                "materials": [item for item in plan.items],
                "depends_on": list(plan.depends_on),
            }
        )
        for dep in plan.depends_on:
            dependency_edges.append(
                {
                    "edge_id": f"EDGE-{dep.replace('/', '-')}-{uid.replace('/', '-')}",
                    "from_batch_uid": dep,
                    "to_batch_uid": uid,
                    "relation": "MEASUREMENT_CHAIN",
                }
            )

        sign_record: Optional[dict[str, Any]] = None
        if plan.sign_id is not None and plan.sign_time is not None:
            sign_record = {
                "event_id": plan.sign_id,
                "event_type": "handover_sign",
                "terminal_id": plan.terminal_id,
                "batch_no": plan.batch_no,
                "logical_time": plan.sign_time,
                "signer": signer,
                "handover_point": plan.handover_point,
                "sign_remark": "交接点现场签署",
            }
            sign_records.append(sign_record)
            plan.steps.append(
                {"signal_kind": "SIGN", "event_id": plan.sign_id, "logical_time": plan.sign_time}
            )

        receipt_record: Optional[dict[str, Any]] = None
        if plan.receipt_id is not None and plan.receipt_time is not None:
            committed_ids = [item["item_id"] for item in plan.items]
            receipt_record = {
                "event_id": plan.receipt_id,
                "event_type": "upload_commit",
                "terminal_id": plan.terminal_id,
                "batch_no": plan.batch_no,
                "logical_time": plan.receipt_time,
                "receipt_id": f"RCT-{plan.batch_no}-{rng.randint(1000, 9999)}",
                "transaction_id": plan.receipt_transaction or f"TX-{plan.batch_no}",
                "commit_status": "COMMITTED",
                "committed_item_ids": committed_ids,
                "source_gateway": f"上传网关/{plan.terminal_id}",
            }
            receipt_records.append(receipt_record)
            plan.steps.append(
                {"signal_kind": "RECEIPT", "event_id": plan.receipt_id, "logical_time": plan.receipt_time}
            )

        for sup_spec in plan.supplements:
            sup_time = sup_spec["logical_time"]
            sup_items = _build_supplement_items(rng, plan, sup_spec)
            sup_record = {
                "supplement_id": sup_spec["supplement_id"],
                "event_type": "material_supplement",
                "terminal_id": plan.terminal_id,
                "batch_no": plan.batch_no,
                "logical_time": sup_time,
                "source_party": f"补传通道/{plan.terminal_id}",
                "note": sup_spec["note"],
                "updated_resource_ids": list(sup_spec["updated_resource_ids"]),
                "items": sup_items,
            }
            supplement_records.append(sup_record)
            plan.steps.append(
                {"signal_kind": "SUPPLEMENT", "event_id": sup_spec["supplement_id"], "logical_time": sup_time}
            )

        local_arrival: list[dict[str, Any]] = []
        if plan.arrival_profile == "RECEIPT_FIRST" and receipt_record is not None and sign_record is not None:
            local_arrival = [receipt_record, sign_record]
        elif plan.arrival_profile == "TIE":
            local_arrival = [sign_record, receipt_record] if sign_record and receipt_record else []
        else:
            if sign_record is not None:
                local_arrival.append(sign_record)
            if receipt_record is not None:
                local_arrival.append(receipt_record)
            for sup_record in supplement_records:
                if sup_record["batch_no"] == plan.batch_no and sup_record["terminal_id"] == plan.terminal_id:
                    local_arrival.append(sup_record)
        for record in local_arrival:
            ingest_add(uid, record)

        expected_steps, timeout_flag, due, obs, missing = _expected_steps(plan, horizon, timeout_limit)
        handover_ok = plan.sign_time is not None
        commit_ok = plan.receipt_time is not None
        if handover_ok and commit_ok:
            phase = "READY_FOR_REVIEW"
            review = "REVIEW_QUEUED"
        elif handover_ok:
            phase = "HANDOVER_CONFIRMED"
            review = "TIMEOUT_SUSPENDED" if timeout_flag else "REVIEW_BLOCKED"
        elif commit_ok:
            phase = "UPLOAD_COMMITTED"
            review = "TIMEOUT_SUSPENDED" if timeout_flag else "REVIEW_BLOCKED"
        else:
            phase = "CREATED"
            review = "TIMEOUT_SUSPENDED" if timeout_flag else "REVIEW_BLOCKED"

        ready_time: Optional[int]
        if handover_ok and commit_ok:
            ready_time = max(plan.sign_time, plan.receipt_time)
        else:
            ready_time = None
        current_waiting: list[str] = []
        if not handover_ok:
            current_waiting.append(SIGNAL_HANDOVER)
        if not commit_ok:
            current_waiting.append(SIGNAL_COMMIT)

        truth_batches.append(
            {
                "batch_uid": uid,
                "terminal_id": plan.terminal_id,
                "batch_no": plan.batch_no,
                "sample_class": plan.sample_class,
                "created_logical_time": plan.created_time,
                "handover_confirmed": handover_ok,
                "upload_committed": commit_ok,
                "sign_event_id": plan.sign_id,
                "receipt_event_id": plan.receipt_id,
                "handover_logical_time": plan.sign_time,
                "commit_logical_time": plan.receipt_time,
                "ready_logical_time": ready_time,
                "first_suspend_logical_time": plan.created_time,
                "current_waiting": current_waiting,
                "waiting_history": [SIGNAL_HANDOVER, SIGNAL_COMMIT],
                "timeout": timeout_flag,
                "timeout_due_time": due,
                "timeout_observed_time": obs,
                "timeout_missing": missing,
                "tie_adjudicated": bool(
                    plan.sign_time is not None
                    and plan.receipt_time is not None
                    and plan.sign_time == plan.receipt_time
                ),
                "final_phase": phase,
                "final_review_status": review,
                "expected_steps": expected_steps,
            }
        )

    expected_rejections = _inject_invalid_records(
        sign_records, receipt_records, manifest_records, ingest_groups, BASE_LOGICAL_TIME
    )

    _assign_arrival_sequences(ingest_groups, rng)

    union_affected: list[str] = []
    closure_truth: list[dict[str, Any]] = []
    c1 = ["T-03/B004"]
    if batch_count >= 5:
        c1.append("T-03/B005")
    if batch_count >= 6:
        c1.append("T-04/B006")
    if batch_count >= 7:
        c1.append("T-04/B007")
    closure_truth.append(
        {"supplement_id": "SUP-B004-001", "root_batch_uid": "T-03/B004", "expected_closure_uids": c1}
    )
    union_affected.extend(c1)
    if batch_count >= 9:
        c2 = ["T-02/B009", "T-02/B008"]
        if batch_count >= 10:
            c2.append("T-03/B010")
        closure_truth.append(
            {"supplement_id": "SUP-B009-001", "root_batch_uid": "T-02/B009", "expected_closure_uids": c2}
        )
        union_affected.extend(c2)
    union_set = set(union_affected)
    expected_unaffected = [b["batch_uid"] for b in truth_batches if b["batch_uid"] not in union_set]

    raw = {
        "format": "tunnel-inspect-raw/v1",
        "meta": {
            "generator": GENERATOR_VERSION,
            "seed": seed,
            "batch_count": batch_count,
            "timeout_limit": timeout_limit,
            "horizon_logical_time": horizon,
            "labels": labels,
        },
        "manifest_records": manifest_records,
        "sign_records": sign_records,
        "receipt_records": receipt_records,
        "supplement_records": supplement_records,
        "dependency_edges": dependency_edges,
    }
    truth = {
        "generator": GENERATOR_VERSION,
        "seed": seed,
        "config": {"batch_count": batch_count, "timeout_limit": timeout_limit},
        "horizon_logical_time": horizon,
        "batches": truth_batches,
        "expected_rejections": expected_rejections,
        "repush": {
            "supplement_closures": closure_truth,
            "expected_affected_union": sorted(set(union_affected)),
            "expected_unaffected_uids": sorted(expected_unaffected),
            "expected_local_full_diff": [],
            "expected_consistent": True,
        },
    }
    return GeneratedDataset(raw=raw, truth=truth)


def _build_supplement_items(rng: random.Random, plan: _BatchPlan, spec: dict[str, Any]) -> list[dict[str, Any]]:
    if spec.get("item_template") == "CP":
        return [
            {
                "item_id": f"SUPMP-{plan.batch_no}-001",
                "kind": KIND_MEASURE_POINT,
                "name": f"补传复测测量点 {plan.batch_no}",
                "mileage": f"K15+{rng.randint(0, 999):03d}",
                "resource_ids": ["CP-11"],
                "location": "控制点 CP-11 复测",
            },
            {
                "item_id": f"SUPIMG-{plan.batch_no}-001",
                "kind": KIND_IMAGE_SHARD,
                "name": f"补传图像分片 {plan.batch_no} 修正版",
                "mileage": "K15+080~K15+120",
                "resource_ids": ["SEG-LS08", "CP-11"],
                "location": "右线 K15 段补拍",
            },
        ]
    return [
        {
            "item_id": f"SUPIMG-{plan.batch_no}-001",
            "kind": KIND_IMAGE_SHARD,
            "name": f"补传图像分片 {plan.batch_no} 重拍版",
            "mileage": "K13+440~K13+520",
            "resource_ids": ["SEG-LS09"],
            "location": "SEG-LS09 衬砌面重拍",
        },
        {
            "item_id": f"SUPMP-{plan.batch_no}-001",
            "kind": KIND_MEASURE_POINT,
            "name": f"补传测量点 {plan.batch_no} 复核值",
            "mileage": "K13+480",
            "resource_ids": ["SEG-LS09"],
            "location": "SEG-LS09 测量点复测",
        },
    ]


def _inject_invalid_records(
    sign_records: list[dict[str, Any]],
    receipt_records: list[dict[str, Any]],
    manifest_records: list[dict[str, Any]],
    ingest_groups: dict[str, list[dict[str, Any]]],
    base_time: int,
) -> list[dict[str, Any]]:
    """插入逐条可定位的非法记录，并返回真值拒收期望。"""
    expected: list[dict[str, Any]] = []
    rejected_group = "__rejected__"

    bad_manifest_time = {
        "manifest_id": "MAN-BAD-TIME",
        "terminal_id": "T-07",
        "batch_no": "B998",
        "batch_title": "时刻非法清单",
        "created_logical_time": "not-a-logical-time",
        "handover_point": "HD-99",
        "materials": [],
        "depends_on": [],
    }
    manifest_records.append(bad_manifest_time)
    expected.append(
        {"source_sequence": "manifest_records", "event_id": "MAN-BAD-TIME", "reason_code": "INVALID_LOGICAL_TIME"}
    )

    duplicate_manifest = {
        "manifest_id": "MAN-DUP-B001",
        "terminal_id": "T-01",
        "batch_no": "B001",
        "batch_title": "重复清单副本",
        "created_logical_time": base_time + 1,
        "handover_point": "HD-01",
        "materials": [],
        "depends_on": [],
    }
    manifest_records.append(duplicate_manifest)
    expected.append(
        {"source_sequence": "manifest_records", "event_id": "MAN-DUP-B001", "reason_code": "DUPLICATE_MANIFEST"}
    )

    missing_tx = {
        "event_id": "BAD-RCPT-NO-TX-01",
        "event_type": "upload_commit",
        "terminal_id": "T-01",
        "batch_no": "B002",
        "logical_time": base_time + 500,
        "receipt_id": "RCT-BAD-1",
        "commit_status": "COMMITTED",
    }
    receipt_records.append(missing_tx)
    ingest_groups.setdefault(rejected_group, []).append(missing_tx)
    expected.append(
        {"source_sequence": "receipt_records", "event_id": "BAD-RCPT-NO-TX-01", "reason_code": "MISSING_REQUIRED_FIELD"}
    )

    unknown_batch = {
        "event_id": "BAD-RCPT-UNKNOWN-01",
        "event_type": "upload_commit",
        "terminal_id": "T-09",
        "batch_no": "B999",
        "logical_time": base_time + 501,
        "transaction_id": "TX-B999-000",
        "commit_status": "COMMITTED",
    }
    receipt_records.append(unknown_batch)
    ingest_groups.setdefault(rejected_group, []).append(unknown_batch)
    expected.append(
        {"source_sequence": "receipt_records", "event_id": "BAD-RCPT-UNKNOWN-01", "reason_code": "UNKNOWN_BATCH_OWNERSHIP"}
    )

    terminal_mismatch = {
        "event_id": "BAD-SIGN-MISMATCH-01",
        "event_type": "handover_sign",
        "terminal_id": "T-09",
        "batch_no": "B002",
        "logical_time": base_time + 502,
        "signer": "外来资料员",
        "handover_point": "HD-02",
    }
    sign_records.append(terminal_mismatch)
    ingest_groups.setdefault(rejected_group, []).append(terminal_mismatch)
    expected.append(
        {"source_sequence": "sign_records", "event_id": "BAD-SIGN-MISMATCH-01", "reason_code": "TERMINAL_BATCH_MISMATCH"}
    )

    duplicate_event_id = {
        "event_id": "SIGN-B001-001",
        "event_type": "upload_commit",
        "terminal_id": "T-01",
        "batch_no": "B001",
        "logical_time": base_time + 200,
        "transaction_id": "TX-DUP-ID-000",
        "commit_status": "COMMITTED",
    }
    receipt_records.append(duplicate_event_id)
    ingest_groups.setdefault(rejected_group, []).append(duplicate_event_id)
    expected.append(
        {"source_sequence": "receipt_records", "event_id": "SIGN-B001-001", "reason_code": "DUPLICATE_EVENT_ID"}
    )

    duplicate_time = {
        "event_id": "BAD-RCPT-DUP-TIME-01",
        "event_type": "upload_commit",
        "terminal_id": "T-01",
        "batch_no": "B001",
        "logical_time": BASE_LOGICAL_TIME + 9,
        "transaction_id": "TX-B001-DUPTIME",
        "commit_status": "COMMITTED",
    }
    receipt_records.append(duplicate_time)
    ingest_groups.setdefault(rejected_group, []).append(duplicate_time)
    expected.append(
        {"source_sequence": "receipt_records", "event_id": "BAD-RCPT-DUP-TIME-01", "reason_code": "DUPLICATE_LOGICAL_TIME"}
    )

    non_monotonic = {
        "event_id": "BAD-SIGN-NONMONO-01",
        "event_type": "handover_sign",
        "terminal_id": "T-01",
        "batch_no": "B001",
        "logical_time": BASE_LOGICAL_TIME + 2,
        "signer": "李岩",
        "handover_point": "HD-01 洞口交接亭",
    }
    sign_records.append(non_monotonic)
    ingest_groups.setdefault(rejected_group, []).append(non_monotonic)
    expected.append(
        {"source_sequence": "sign_records", "event_id": "BAD-SIGN-NONMONO-01", "reason_code": "NON_MONOTONIC_LOGICAL_TIME"}
    )

    bad_time = {
        "event_id": "BAD-RCPT-BAD-TIME-01",
        "event_type": "upload_commit",
        "terminal_id": "T-02",
        "batch_no": "B003",
        "logical_time": "K12+300",
        "transaction_id": "TX-B003-BADTIME",
        "commit_status": "COMMITTED",
    }
    receipt_records.append(bad_time)
    ingest_groups.setdefault(rejected_group, []).append(bad_time)
    expected.append(
        {"source_sequence": "receipt_records", "event_id": "BAD-RCPT-BAD-TIME-01", "reason_code": "INVALID_LOGICAL_TIME"}
    )
    return expected


def _assign_arrival_sequences(ingest_groups: dict[str, list[dict[str, Any]]], rng: random.Random) -> None:
    """按组内保持局部到达次序、组间确定性交错的方式分配全局到达序号。"""
    group_keys = list(ingest_groups.keys())
    rng.shuffle(group_keys)
    cursors = {key: 0 for key in group_keys}
    arrival_seq = 0
    progress = True
    while progress:
        progress = False
        for key in group_keys:
            cursor = cursors[key]
            group = ingest_groups[key]
            if cursor < len(group):
                record = group[cursor]
                arrival_seq += 1
                record["arrival_seq"] = arrival_seq
                cursors[key] = cursor + 1
                progress = True
