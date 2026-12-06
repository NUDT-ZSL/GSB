"""按固定整数种子生成维修部件与适配关系事件流。

种子驱动常规名册数据（车型/年份等取值），冲突场景按固定构造块写入，
因此同一 seed 重跑得到逐字段一致的事件流与序号。
"""

from __future__ import annotations

import random
from typing import Any

SEED_DEFAULT = 20261207

MAIN_BATCH_ID = "B1-conflict-sample"
FOLLOWUP_BATCH_ID = "B2-history-followup"
CROSS_BATCH_ID = "B1-cross-family-rollback"

VEHICLE_POOL = [
    "东风-A9 2.0T",
    "岚图-Free 纯电",
    "问界-M7 增程",
    "极氪-001",
    "东风-猛士917",
    "岚图-梦想家",
]
RELATION_TYPES = ["OE", "REPLACEMENT", "SUBSTITUTE"]


def _event(event_type: str, table: str, scenario: str, data: dict[str, Any], note: str = "") -> dict[str, Any]:
    return {
        "event_type": event_type,
        "table": table,
        "scenario": scenario,
        "data": data,
        "note": note,
    }


def catalog_event(version_id: str, edition: str, released_on: str, note: str, scenario: str) -> dict[str, Any]:
    return _event(
        "catalog_version_upsert",
        "catalog_versions",
        scenario,
        {
            "version_id": version_id,
            "edition": edition,
            "released_on": released_on,
            "change_note": note,
        },
        f"图册版本 {version_id}",
    )


def part_event(
    part_id: str,
    family_id: str,
    catalog_code: str,
    name: str,
    catalog_version_id: str,
    primary_fitment_id: str | None = None,
    status: str = "active",
    scenario: str = "normal_part_register",
    note: str = "",
) -> dict[str, Any]:
    return _event(
        "register_part",
        "parts",
        scenario,
        {
            "part_id": part_id,
            "family_id": family_id,
            "catalog_code": catalog_code,
            "name": name,
            "catalog_version_id": catalog_version_id,
            "primary_fitment_id": primary_fitment_id,
            "status": status,
        },
        note or f"新部件登记 {part_id}",
    )


def fitment_event(
    fitment_id: str,
    family_id: str,
    part_id: str,
    vehicle_model: str,
    year_range: str,
    relation_type: str,
    catalog_version_id: str,
    related_fitment_id: str | None = None,
    scenario: str = "normal_fitment_add",
    note: str = "",
) -> dict[str, Any]:
    return _event(
        "add_fitment",
        "fitments",
        scenario,
        {
            "fitment_id": fitment_id,
            "family_id": family_id,
            "part_id": part_id,
            "vehicle_model": vehicle_model,
            "year_range": year_range,
            "relation_type": relation_type,
            "related_fitment_id": related_fitment_id,
            "catalog_version_id": catalog_version_id,
        },
        note or f"适配关系登记 {fitment_id}",
    )


def delete_fitment_event(fitment_id: str, family_id: str, scenario: str = "fitment_delete") -> dict[str, Any]:
    return _event(
        "delete_fitment",
        "fitments",
        scenario,
        {"fitment_id": fitment_id, "family_id": family_id},
        f"适配关系删除 {fitment_id}",
    )


def finalize_events(events: list[dict[str, Any]], batch_code: str, seed: int) -> list[dict[str, Any]]:
    finalized: list[dict[str, Any]] = []
    for seq, event in enumerate(events, start=1):
        item = dict(event)
        item["seq"] = seq
        item["event_id"] = f"EV-{batch_code}-{seq:03d}"
        item["seed"] = seed
        finalized.append(item)
    return finalized


def build_main_events(seed: int = SEED_DEFAULT) -> list[dict[str, Any]]:
    """主样本：干净族常规导入 + 立即约束冲突 + F-BAD 族三类延迟冲突。"""
    rng = random.Random(seed)
    events: list[dict[str, Any]] = []

    # --- 图册版本：登记 + 一次更新（三类事件之一：图册版本更新） ---
    events.append(catalog_event("CV-2024-A", "2024 基础图册", "2024-03-01", "初始发布版本", "catalog_register"))
    events.append(catalog_event("CV-2025-B", "2025 年度图册", "2025-03-15", "新增发动机与制动族条目", "catalog_register"))
    events.append(catalog_event("CV-2026-C", "2026 春季图册", "2026-03-20", "新增电动族与适配链复核条目", "catalog_register"))
    events.append(
        catalog_event("CV-2025-B", "2025 年度图册（修订版）", "2025-03-15", "修订：校准制动片适配年份区间", "catalog_update")
    )

    def seeded_model() -> str:
        return rng.choice(VEHICLE_POOL)

    def seeded_years(low: int = 2018, high: int = 2025) -> str:
        start = rng.randint(low, high - 2)
        return f"{start}-{start + rng.randint(2, 5)}"

    # --- F-ENGINE：含一条健康的标准双向反查对（不应判为硬循环冲突） ---
    events.append(
        part_event("P-ENG-01", "F-ENGINE", "ENG-C01", "正时链条张紧器", "CV-2025-B",
                   primary_fitment_id="FT-ENG-01")
    )
    events.append(
        fitment_event("FT-ENG-01", "F-ENGINE", "P-ENG-01", seeded_model(), seeded_years(),
                      "OE", "CV-2025-B")
    )
    events.append(part_event("P-ENG-02", "F-ENGINE", "ENG-C02", "涡轮增压器密封圈", "CV-2026-C"))
    events.append(
        fitment_event("FT-ENG-02", "F-ENGINE", "P-ENG-02", seeded_model(), seeded_years(),
                       "REPLACEMENT", "CV-2026-C")
    )
    events.append(
        fitment_event("FT-ENG-03", "F-ENGINE", "P-ENG-02", seeded_model(), seeded_years(),
                       "SUBSTITUTE", "CV-2026-C", related_fitment_id="FT-ENG-02",
                       note="线性替代链 FT-ENG-03 -> FT-ENG-02（不成环）")
    )

    # --- F-BRAKE：含一条先增后删的适配关系（增删事件覆盖） ---
    events.append(part_event("P-BRK-01", "F-BRAKE", "BRK-C01", "前制动片组件", "CV-2025-B"))
    events.append(
        fitment_event("FT-BRK-01", "F-BRAKE", "P-BRK-01", seeded_model(), seeded_years(),
                       "OE", "CV-2025-B")
    )
    events.append(part_event("P-BRK-02", "F-BRAKE", "BRK-C02", "制动卡钳活塞", "CV-2026-C"))
    events.append(
        fitment_event("FT-BRK-02", "F-BRAKE", "P-BRK-02", seeded_model(), seeded_years(),
                       "REPLACEMENT", "CV-2026-C")
    )
    events.append(
        fitment_event("FT-DEL-DEMO", "F-BRAKE", "P-BRK-01", "演示车型-待删除", "2020-2022",
                       "OE", "CV-2025-B", scenario="fitment_add_then_delete",
                       note="该适配关系随后在同一流中被删除")
    )
    events.append(delete_fitment_event("FT-DEL-DEMO", "F-BRAKE"))

    # --- F-STEER ---
    events.append(part_event("P-STR-01", "F-STEER", "STR-C01", "转向助力泵", "CV-2025-B"))
    events.append(
        fitment_event("FT-STR-01", "F-STEER", "P-STR-01", seeded_model(), seeded_years(),
                       "OE", "CV-2025-B")
    )
    events.append(part_event("P-STR-02", "F-STEER", "STR-C02", "方向机拉杆球头", "CV-2026-C"))
    events.append(
        fitment_event("FT-STR-02", "F-STEER", "P-STR-02", seeded_model(), seeded_years(),
                       "REPLACEMENT", "CV-2026-C")
    )

    # --- F-ELECTRIC ---
    events.append(part_event("P-ELE-01", "F-ELECTRIC", "ELE-C01", "高压线束总成", "CV-2026-C"))
    events.append(
        fitment_event("FT-ELE-01", "F-ELECTRIC", "P-ELE-01", seeded_model(), seeded_years(),
                       "OE", "CV-2026-C")
    )
    events.append(part_event("P-ELE-02", "F-ELECTRIC", "ELE-C02", "驱动电机逆变器", "CV-2026-C"))
    events.append(
        fitment_event("FT-ELE-02", "F-ELECTRIC", "P-ELE-02", seeded_model(), seeded_years(),
                       "OE", "CV-2026-C")
    )

    # --- 立即检查冲突：唯一约束（同族同编码重复），事件应被单条中止 ---
    events.append(
        part_event("P-ENG-DUP-001", "F-ENGINE", "ENG-C01", "重复编码部件-应被立即唯一检查中止",
                   "CV-2025-B", scenario="immediate_unique_duplicate",
                   note="与 P-ENG-01 的 (F-ENGINE, ENG-C01) 撞唯一约束 uq_parts_family_catalog")
    )
    # --- 立即检查冲突：外键指向不存在的图册版本，事件应被单条中止 ---
    events.append(
        part_event("P-ENG-BADCV", "F-ENGINE", "ENG-C99", "悬空图册版本部件-应被立即外键检查中止",
                   "CV-GHOST-999", scenario="immediate_fk_missing_catalog",
                   note="catalog_version_id=CV-GHOST-999 在 catalog_versions 中不存在")
    )

    # --- F-BAD 隔离复核族：循环适配链 + 重复唯一 + 孤儿适配 ---
    events.append(
        part_event("P-BAD-01", "F-BAD", "BAD-C01", "循环链主部件甲", "CV-2026-C",
                   primary_fitment_id="FT-CYC-A", scenario="cycle_chain_part",
                   note="反查字段指向循环链节点 FT-CYC-A")
    )
    events.append(
        part_event("P-BAD-02", "F-BAD", "BAD-C02", "循环链主部件乙", "CV-2026-C",
                   primary_fitment_id="FT-CYC-B", scenario="cycle_chain_part",
                   note="反查字段指向循环链节点 FT-CYC-B")
    )
    events.append(
        fitment_event("FT-CYC-A", "F-BAD", "P-BAD-01", "循环车型-A", "2026-2030",
                       "OE", "CV-2026-C", related_fitment_id="FT-CYC-B",
                       scenario="cycle_chain", note="循环链边 A -> B")
    )
    events.append(
        fitment_event("FT-CYC-B", "F-BAD", "P-BAD-02", "循环车型-B", "2026-2030",
                       "OE", "CV-2026-C", related_fitment_id="FT-CYC-C",
                       scenario="cycle_chain", note="循环链边 B -> C")
    )
    events.append(
        fitment_event("FT-CYC-C", "F-BAD", "P-BAD-01", "循环车型-C", "2026-2030",
                       "SUBSTITUTE", "CV-2026-C", related_fitment_id="FT-CYC-A",
                       scenario="cycle_chain", note="循环链闭合边 C -> A，构成双向引用循环适配链")
    )
    events.append(
        fitment_event("FT-DUP-1", "F-BAD", "P-BAD-01", "重复适配车型-DUP", "2026-2030",
                       "OE", "CV-2026-C", scenario="unique_duplicate_first",
                       note="唯一键 (P-BAD-01, 重复适配车型-DUP) 第一次出现")
    )
    events.append(
        fitment_event("FT-DUP-2", "F-BAD", "P-BAD-01", "重复适配车型-DUP", "2026-2030",
                       "REPLACEMENT", "CV-2026-C", scenario="unique_duplicate_second",
                       note="同一唯一键第二次出现，提交前唯一冲突应记录两条发生序号")
    )
    events.append(
        fitment_event("FT-ORPHAN", "F-BAD", "P-GHOST-404", "孤儿车型-GHOST", "2026-2030",
                       "OE", "CV-2026-C", scenario="orphan_dangling_part",
                       note="part_id=P-GHOST-404 从未登记，构成指向不存在部件的孤儿适配记录")
    )

    return finalize_events(events, batch_code="MAIN", seed=seed)


def build_followup_events(seed: int = SEED_DEFAULT) -> list[dict[str, Any]]:
    """第二次成功事务：干净增量，用于产生版本 2 与历史回看。"""
    rng = random.Random(seed + 1000)
    events: list[dict[str, Any]] = [
        catalog_event("CV-2027-D", "2027 预测图册", "2027-03-01", "新增预测车型适配", "catalog_register_followup"),
        part_event("P-ENG-03", "F-ENGINE", "ENG-C03", "可变气门正时执行器", "CV-2027-D",
                   primary_fitment_id="FT-ENG-04", scenario="followup_part"),
        fitment_event("FT-ENG-04", "F-ENGINE", "P-ENG-03", rng.choice(VEHICLE_POOL),
                       "2025-2027", "OE", "CV-2027-D", scenario="followup_fitment"),
        part_event("P-BRK-03", "F-BRAKE", "BRK-C03", "电子驻车执行器", "CV-2027-D",
                   scenario="followup_part"),
        fitment_event("FT-BRK-03", "F-BRAKE", "P-BRK-03", rng.choice(VEHICLE_POOL),
                       "2024-2027", "REPLACEMENT", "CV-2027-D", scenario="followup_fitment"),
        fitment_event("FT-STR-03", "F-STEER", "P-STR-01", rng.choice(VEHICLE_POOL),
                       "2026-2027", "OE", "CV-2027-D", scenario="followup_fitment",
                       note="为已提交部件 P-STR-01 增补适配"),
    ]
    return finalize_events(events, batch_code="FU", seed=seed)


def build_cross_family_events(seed: int = SEED_DEFAULT) -> list[dict[str, Any]]:
    """跨族冲突样本：循环链跨越 F-CROSS-A/F-CROSS-B，应整体回滚且不消耗版本号。"""
    events: list[dict[str, Any]] = [
        catalog_event("CV-X-1", "跨族样本图册", "2026-01-10", "跨族裁决场景", "catalog_register"),
        part_event("P-CRA-01", "F-CROSS-A", "CRA-C01", "跨族循环部件甲", "CV-X-1",
                   primary_fitment_id="FT-CR-A", scenario="cross_cycle_part"),
        part_event("P-CRA-02", "F-CROSS-A", "CRA-C02", "跨族孤儿族部件", "CV-X-1",
                   scenario="cross_orphan_part"),
        part_event("P-CRB-01", "F-CROSS-B", "CRB-C01", "跨族循环部件乙", "CV-X-1",
                   primary_fitment_id="FT-CR-B", scenario="cross_cycle_part"),
        fitment_event("FT-CR-A", "F-CROSS-A", "P-CRA-01", "跨族循环车型A", "2026-2030",
                       "OE", "CV-X-1", related_fitment_id="FT-CR-B", scenario="cross_cycle",
                       note="链边从 F-CROSS-A 的适配指向 F-CROSS-B 的适配"),
        fitment_event("FT-CR-B", "F-CROSS-B", "P-CRB-01", "跨族循环车型B", "2026-2030",
                       "OE", "CV-X-1", related_fitment_id="FT-CR-A", scenario="cross_cycle",
                       note="闭合边跨族回到 FT-CR-A，循环组跨两个部件族"),
        fitment_event("FT-XDUP-1", "F-CROSS-A", "P-CRA-01", "跨族重复车型", "2026-2030",
                       "OE", "CV-X-1", scenario="unique_duplicate_first"),
        fitment_event("FT-XDUP-2", "F-CROSS-A", "P-CRA-01", "跨族重复车型", "2026-2030",
                       "REPLACEMENT", "CV-X-1", scenario="unique_duplicate_second"),
        fitment_event("FT-XORPH", "F-CROSS-A", "P-GHOST-X", "跨族孤儿车型", "2026-2030",
                       "OE", "CV-X-1", scenario="orphan_dangling_part"),
        fitment_event("FT-CLEAN-CROSS", "F-CROSS-B", "P-CRA-01", "跨族干净引用记录", "2026-2030",
                       "OE", "CV-X-1", scenario="cross_family_inbound",
                       note="F-CROSS-B 的适配记录引用 F-CROSS-A 的冲突循环成员 P-CRA-01"),
    ]
    return finalize_events(events, batch_code="X", seed=seed)


def build_event_bundle(scenario: str, seed: int = SEED_DEFAULT) -> dict[str, Any]:
    if scenario == "main":
        return {
            "scenario": "main",
            "seed": seed,
            "batches": [
                {"batch_id": MAIN_BATCH_ID, "title": "主样本：延迟校验与族级部分提交",
                 "events": build_main_events(seed), "primary": True},
                {"batch_id": FOLLOWUP_BATCH_ID, "title": "后续干净增量事务：版本 2 历史回看",
                 "events": build_followup_events(seed), "primary": False},
            ],
            "event_files": {
                "events_main.jsonl": build_main_events(seed),
                "events_followup.jsonl": build_followup_events(seed),
            },
        }
    if scenario == "cross-rollback":
        events = build_cross_family_events(seed)
        return {
            "scenario": "cross-rollback",
            "seed": seed,
            "batches": [
                {"batch_id": CROSS_BATCH_ID, "title": "跨族冲突：整体回滚且不消耗版本号",
                 "events": events, "primary": True},
            ],
            "event_files": {"events.jsonl": events},
        }
    raise ValueError(f"未知场景: {scenario}")


def scenario_summary(events: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for event in events:
        counts[event["event_type"]] = counts.get(event["event_type"], 0) + 1
    return counts
