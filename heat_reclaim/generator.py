"""确定性样本生成器（固定种子），落盘题目所需全部本地输入。

生成内容：
- ``data/sample/``：主样本（8 个换热会话、28 个终态分片、重复上报覆盖、
  7 个已提交对象含组合对象传递引用、4 条策略含 1 条禁用规则、推送对账记录）。
- ``data/scenarios/s1_object_overlap/``：分片同时被已提交对象与过期会话引用
  → 闭包过滤 + 受阻会话标注。
- ``data/scenarios/s2_policy_session/``：保留策略覆盖整段会话 + 双来源分片
  → 整段受阻与多来源列明。
- ``data/scenarios/s3_cap_gap/``：全部安全分片回收后容量恰好不足（缺口=1 个
  分片字节）→ 缺口分支与按保护来源拆分。
- ``data/policy_evolution/v1|v2/``：需求 6 策略变更前后两份输入。
- ``data/resubmit/round1|round2/``：需求 7 同一会话再次提交的两轮记录。

每个数据集同时写入 ``expectations.json``：生成器在写出输入后用独立参考基准
（reference.baseline_from_dir）计算内嵌引用闭包与终止分片目录，作为验收基准。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .io_utils import write_json
from .reference import baseline_from_dir

DEFAULT_SEED = 20261208
AS_OF = "2026-12-08T00:00:00Z"


def t(month: int, day: int, hour: int = 0, minute: int = 0) -> str:
    return f"2026-{month:02d}-{day:02d}T{hour:02d}:{minute:02d}:00Z"


def part(
    session: str,
    index: int,
    size: int,
    when: str,
    station: str | None = None,
    report_id: str | None = None,
) -> dict[str, Any]:
    row: dict[str, Any] = {
        "report_id": report_id or f"RPT-{session}-P{index:03d}-{when.replace(':', '').replace('-', '')}",
        "session_id": session,
        "shard_index": index,
        "bytes": size,
        "logical_time": when,
    }
    if station is not None:
        row["station_id"] = station
    return row


def sessions_doc(reports: list[dict[str, Any]], note: str = "") -> dict[str, Any]:
    doc = {"schema": "heat-reclaim/sessions/v1", "note": note, "reports": reports}
    return doc


def objects_doc(objects: list[dict[str, Any]]) -> dict[str, Any]:
    return {"schema": "heat-reclaim/objects/v1", "objects": objects}


def policies_doc(rules: list[dict[str, Any]], set_id: str) -> dict[str, Any]:
    return {"schema": "heat-reclaim/policies/v1", "policy_set_id": set_id, "rules": rules}


def capacity_doc(capacity_bytes: int, *, as_of: str = AS_OF, hours: int = 720,
                 alert_id: str = "CAP-ALERT-20261208-HEAT") -> dict[str, Any]:
    return {
        "schema": "heat-reclaim/capacity/v1",
        "alert_id": alert_id,
        "as_of": as_of,
        "capacity_bytes": capacity_bytes,
        "default_retention_hours": hours,
        "storage": {"account": "heat-telemetry-prod", "bucket": "heat-station-telemetry"},
    }


def push_doc(pushes: list[dict[str, Any]]) -> dict[str, Any]:
    return {"schema": "heat-reclaim/push-records/v1", "pushes": pushes}


def shard_id(session: str, index: int) -> str:
    return f"{session}#p{index:03d}"


def write_dataset(
    directory: Path | str,
    *,
    sessions: dict[str, Any],
    objects: dict[str, Any],
    policies: dict[str, Any],
    capacity: dict[str, Any],
    pushes: dict[str, Any] | None = None,
    scenario_checks: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    write_json(directory / "sessions.json", sessions)
    write_json(directory / "objects.json", objects)
    write_json(directory / "policies.json", policies)
    write_json(directory / "capacity.json", capacity)
    if pushes is not None:
        write_json(directory / "push_records.json", pushes)
    baseline = baseline_from_dir(directory)
    write_json(
        directory / "expectations.json",
        {
            "schema": "heat-reclaim/embedded-expectations/v1",
            "generator": "heat_reclaim.generator",
            "seed": DEFAULT_SEED,
            "baseline_closure_and_catalog": baseline,
        },
    )
    if scenario_checks is not None:
        write_json(
            directory / "scenario_checks.json",
            {"schema": "heat-reclaim/scenario-checks/v1", "checks": scenario_checks},
        )
    return baseline


# ---------------------------------------------------------------------------
# 主样本
# ---------------------------------------------------------------------------

def build_main_reports() -> list[dict[str, Any]]:
    s1 = "HS-20261012-ST01-A"
    s2 = "HS-20261020-ST02-A"
    s3 = "HS-20261028-ST03-A"
    s4 = "HS-20261102-ST04-A"
    s5 = "HS-20261105-ST05-A"
    s6 = "HS-20261110-ST06-A"
    s7 = "HS-20261120-ST01-B"
    s8 = "HS-20261107-ST02-B"
    rows: list[dict[str, Any]] = []

    # S1：5 个分片，其中 p1/p2/p4 各有一次晚到重复上报（覆盖次数 +1）。
    rows += [
        part(s1, 0, 262144, t(10, 12, 8), "ST-01", "RPT-S1-P000-01"),
        part(s1, 1, 262144, t(10, 12, 9), "ST-01", "RPT-S1-P001-01"),
        part(s1, 1, 262144, t(10, 12, 9, 30), "ST-01", "RPT-S1-P001-02"),
        part(s1, 2, 131072, t(10, 12, 10), "ST-01", "RPT-S1-P002-01"),
        part(s1, 2, 131072, t(10, 12, 10, 45), "ST-01", "RPT-S1-P002-02"),
        part(s1, 3, 262144, t(10, 12, 11), "ST-01", "RPT-S1-P003-01"),
        part(s1, 4, 65536, t(10, 12, 12), "ST-01", "RPT-S1-P004-01"),
        part(s1, 4, 65536, t(10, 12, 12, 30), "ST-01", "RPT-S1-P004-02"),
    ]
    # S2：4 个 1MiB 级分片，p0 有一次补传。
    rows += [
        part(s2, 0, 524288, t(10, 20, 2), "ST-02", "RPT-S2-P000-01"),
        part(s2, 0, 524288, t(10, 20, 6), "ST-02", "RPT-S2-P000-02"),
        part(s2, 1, 524288, t(10, 20, 3), "ST-02", "RPT-S2-P001-01"),
        part(s2, 2, 524288, t(10, 20, 4), "ST-02", "RPT-S2-P002-01"),
        part(s2, 3, 524288, t(10, 20, 5), "ST-02", "RPT-S2-P003-01"),
    ]
    # S3：3 个分片（推送对账漂移样本）。
    rows += [
        part(s3, 0, 120000, t(10, 28, 0), "ST-03", "RPT-S3-P000-01"),
        part(s3, 1, 120000, t(10, 28, 1), "ST-03", "RPT-S3-P001-01"),
        part(s3, 2, 80000, t(10, 28, 2), "ST-03", "RPT-S3-P002-01"),
    ]
    # S4：5 个分片，前 4 个被组合对象传递引用。
    rows += [
        part(s4, i, 64000, t(11, 2, 10 + i), "ST-04", f"RPT-S4-P{i:03d}-01")
        for i in range(5)
    ]
    # S5：2 个分片，均被对象/策略双重或单策略保护。
    rows += [
        part(s5, 0, 90000, t(11, 5, 20), "ST-05", "RPT-S5-P000-01"),
        part(s5, 1, 90000, t(11, 5, 21), "ST-05", "RPT-S5-P001-01"),
    ]
    # S6：最近会话，仍在窗口内，p0/p1 被对象引用。
    rows += [
        part(s6, i, 100000, t(11, 10, 8 + i), "ST-06", f"RPT-S6-P{i:03d}-01")
        for i in range(4)
    ]
    # S7：断网重连后新开立的会话（ST-01-B），仍在窗口内。
    rows += [
        part(s7, i, 150000, t(11, 20, i), "ST-01", f"RPT-S7-P{i:03d}-01")
        for i in range(3)
    ]
    # S8：恰好压在 30 天窗口边界附近（最后活动 11-07 23:00，截止 12-07 23:00）。
    rows += [
        part(s8, 0, 70000, t(11, 7, 22), "ST-02", "RPT-S8-P000-01"),
        part(s8, 1, 70000, t(11, 7, 23), "ST-02", "RPT-S8-P001-01"),
    ]
    return rows


def build_main_objects() -> dict[str, Any]:
    s1, s2, s4, s5, s6 = (
        "HS-20261012-ST01-A", "HS-20261020-ST02-A", "HS-20261102-ST04-A",
        "HS-20261105-ST05-A", "HS-20261110-ST06-A",
    )
    return objects_doc(
        [
            {
                "object_id": "OBJ-HEAT-T-20261013-ST01",
                "object_type": "temperature",
                "station_id": "ST-01",
                "committed_at": t(10, 13, 0, 30),
                "status": "committed",
                "references": [shard_id(s1, 2), shard_id(s1, 3)],
            },
            {
                "object_id": "OBJ-HEAT-P-20261021-ST02",
                "object_type": "pressure",
                "station_id": "ST-02",
                "committed_at": t(10, 21, 1),
                "status": "committed",
                "references": [shard_id(s2, 0), shard_id(s2, 1)],
            },
            {
                "object_id": "OBJ-HEAT-T-20261102-ST04",
                "object_type": "temperature",
                "station_id": "ST-04",
                "committed_at": t(11, 2, 15, 30),
                "status": "committed",
                "references": [shard_id(s4, 0), shard_id(s4, 1)],
            },
            {
                "object_id": "OBJ-HEAT-P-20261102-ST04",
                "object_type": "pressure",
                "station_id": "ST-04",
                "committed_at": t(11, 2, 15, 40),
                "status": "committed",
                "references": [shard_id(s4, 2), shard_id(s4, 3)],
            },
            {
                "object_id": "OBJ-BUNDLE-20261103-ST04",
                "object_type": "telemetry_bundle",
                "station_id": "ST-04",
                "committed_at": t(11, 3, 8),
                "status": "committed",
                "references": [],
                "composed_of": [
                    "OBJ-HEAT-T-20261102-ST04",
                    "OBJ-HEAT-P-20261102-ST04",
                ],
            },
            {
                "object_id": "OBJ-HEAT-T-20261106-ST05",
                "object_type": "temperature",
                "station_id": "ST-05",
                "committed_at": t(11, 6, 2),
                "status": "committed",
                "references": [shard_id(s5, 0)],
            },
            {
                "object_id": "OBJ-HEAT-T-20261111-ST06",
                "object_type": "temperature",
                "station_id": "ST-06",
                "committed_at": t(11, 11, 0, 30),
                "status": "committed",
                "references": [shard_id(s6, 0), shard_id(s6, 1)],
            },
        ]
    )


def build_policies_v1() -> dict[str, Any]:
    return policies_doc(
        [
            {
                "policy_id": "POL-HEAT-RET-01",
                "version": "v1",
                "name": "ST01十月初中断会话整段保留",
                "enabled": True,
                "effective_at": t(9, 1),
                "retention_hours": 720,
                "protect": True,
                "selector": {"session_prefix": "HS-20261012-ST01-A"},
            },
            {
                "policy_id": "POL-HEAT-RET-02",
                "version": "v1",
                "name": "ST02指定分片长期保留",
                "enabled": True,
                "effective_at": t(10, 25),
                "retention_hours": 1440,
                "protect": True,
                "selector": {"shard_ids": [shard_id("HS-20261020-ST02-A", 2)]},
            },
            {
                "policy_id": "POL-HEAT-RET-03",
                "version": "v1",
                "name": "ST05换热站遥测保留窗口",
                "enabled": True,
                "effective_at": t(10, 1),
                "retention_hours": 720,
                "protect": True,
                "selector": {"station_ids": ["ST-05"]},
            },
            {
                "policy_id": "POL-HEAT-RET-04",
                "version": "v1",
                "name": "ST04会话保留策略（草稿，未启用）",
                "enabled": False,
                "effective_at": t(11, 1),
                "retention_hours": 720,
                "protect": True,
                "selector": {"session_prefix": "HS-20261102-ST04"},
            },
        ],
        "RET-SET-20261201-V1",
    )


def build_policies_v2() -> dict[str, Any]:
    doc = json.loads(json.dumps(build_policies_v1(), ensure_ascii=False))
    doc["policy_set_id"] = "RET-SET-20261208-V2"
    rules = {r["policy_id"]: r for r in doc["rules"]}
    rules["POL-HEAT-RET-01"]["version"] = "v2"
    rules["POL-HEAT-RET-01"]["name"] = "ST01全站会话保留（选择器由单会话扩大到整站）"
    rules["POL-HEAT-RET-01"]["selector"] = {"station_ids": ["ST-01"]}
    rules["POL-HEAT-RET-02"]["version"] = "v2"
    rules["POL-HEAT-RET-02"]["name"] = "ST02指定分片保留（扩大到 p002/p003）"
    rules["POL-HEAT-RET-02"]["selector"] = {
        "shard_ids": [
            shard_id("HS-20261020-ST02-A", 2),
            shard_id("HS-20261020-ST02-A", 3),
        ]
    }
    rules["POL-HEAT-RET-04"]["version"] = "v2"
    rules["POL-HEAT-RET-04"]["enabled"] = True
    rules["POL-HEAT-RET-04"]["name"] = "ST04会话保留策略（评审通过启用）"
    doc["rules"].append(
        {
            "policy_id": "POL-HEAT-EMERG-05",
            "version": "v1",
            "name": "ST05应急容量复盘保留",
            "enabled": True,
            "effective_at": t(12, 5),
            "retention_hours": 720,
            "protect": True,
            "selector": {"session_prefix": "HS-20261105-ST05"},
        }
    )
    return doc


def build_main_pushes() -> dict[str, Any]:
    return push_doc(
        [
            {
                "push_id": "PUSH-RPT-S1-20261012",
                "kind": "session_report",
                "pushed_at": t(10, 12, 13, 5),
                "session_id": "HS-20261012-ST01-A",
                "station_id": "ST-01",
                "shard_count": 5,
                "total_bytes": 983040,
                "shard_ids": [shard_id("HS-20261012-ST01-A", i) for i in range(5)],
            },
            {
                "push_id": "PUSH-RPT-S2-20261020",
                "kind": "session_report",
                "pushed_at": t(10, 20, 7),
                "session_id": "HS-20261020-ST02-A",
                "station_id": "ST-02",
                "shard_count": 4,
                "total_bytes": 2097152,
                "shard_ids": [shard_id("HS-20261020-ST02-A", i) for i in range(4)],
            },
            {
                "push_id": "PUSH-RPT-S3-20261028-EARLY",
                "kind": "session_report",
                "pushed_at": t(10, 28, 1, 30),
                "session_id": "HS-20261028-ST03-A",
                "station_id": "ST-03",
                "shard_count": 2,
                "total_bytes": 240000,
                "shard_ids": [
                    shard_id("HS-20261028-ST03-A", 0),
                    shard_id("HS-20261028-ST03-A", 1),
                ],
            },
            {
                "push_id": "PUSH-RPT-S4-20261102",
                "kind": "session_report",
                "pushed_at": t(11, 2, 15),
                "session_id": "HS-20261102-ST04-A",
                "station_id": "ST-04",
                "shard_count": 5,
                "total_bytes": 320000,
                "shard_ids": [shard_id("HS-20261102-ST04-A", i) for i in range(5)],
            },
            {
                "push_id": "PUSH-RPT-S8-20261108",
                "kind": "session_report",
                "pushed_at": t(11, 8, 0, 30),
                "session_id": "HS-20261107-ST02-B",
                "station_id": "ST-02",
                "shard_count": 2,
                "total_bytes": 140000,
                "shard_ids": [shard_id("HS-20261107-ST02-B", i) for i in range(2)],
            },
            {
                "push_id": "PUSH-PLAN-RP-20261201",
                "kind": "reclaim_plan",
                "plan_id": "RP-20261201-OLD",
                "pushed_at": t(12, 1, 10),
                "shard_ids": [
                    shard_id("HS-20261020-ST02-A", 3),
                    shard_id("HS-20261028-ST03-A", 0),
                    shard_id("HS-20261028-ST03-A", 1),
                    shard_id("HS-20261028-ST03-A", 2),
                    shard_id("HS-20261102-ST04-A", 4),
                    shard_id("HS-20261107-ST02-B", 0),
                    shard_id("HS-20261107-ST02-B", 1),
                    # 以下两个在 12-01 推送时已处于保护关系，构成历史推送冲突：
                    shard_id("HS-20261020-ST02-A", 2),
                    shard_id("HS-20261105-ST05-A", 1),
                ],
            },
        ]
    )


# ---------------------------------------------------------------------------
# 三类必现样本
# ---------------------------------------------------------------------------

def build_scenario_s1(root: Path) -> None:
    old, fresh = "SC1-OLD", "SC1-FRESH"
    reports = [part(old, i, 10000, t(10, 1, i), "ST-S1", f"RPT-S1SC-P{i}") for i in range(5)]
    reports.append(part(fresh, 0, 10000, t(12, 5), "ST-S1", "RPT-S1SC-F0"))
    objects = objects_doc(
        [
            {
                "object_id": "OBJ-S1-REF",
                "object_type": "temperature",
                "station_id": "ST-S1",
                "committed_at": t(10, 2),
                "status": "committed",
                "references": [shard_id(old, 2), shard_id(old, 3)],
            }
        ]
    )
    policies = policies_doc(
        [
            {
                "policy_id": "POL-S1-NONE",
                "version": "v1",
                "name": "不命中任何会话的对照策略",
                "enabled": True,
                "selector": {"session_ids": ["SC1-NONEXISTENT"]},
            }
        ],
        "SC1-SET",
    )
    checks = [
        {"type": "decision", "shard": shard_id(old, 2), "expect": "retain"},
        {"type": "source_contains", "shard": shard_id(old, 2), "kind": "object", "id": "OBJ-S1-REF"},
        {"type": "source_contains", "shard": shard_id(old, 3), "kind": "object", "id": "OBJ-S1-REF"},
        {"type": "reclaim_ids_exact", "value": [shard_id(old, i) for i in (0, 1, 4)]},
        {"type": "session_disposition", "session": old, "expect": "blocked_by_protection"},
        {"type": "blocked_shards_exact", "session": old,
         "value": [shard_id(old, 2), shard_id(old, 3)]},
        {"type": "decision", "shard": shard_id(fresh, 0), "expect": "retain"},
        {"type": "integrity_ok", "expect": True},
    ]
    write_dataset(
        root / "s1_object_overlap",
        sessions=sessions_doc(reports, "样本1：分片同时被已提交对象与过期会话引用"),
        objects=objects, policies=policies,
        capacity=capacity_doc(10_000_000, alert_id="SC1-CAP"),
        scenario_checks=checks,
    )


def build_scenario_s2(root: Path) -> None:
    covered, free = "SC2-COVERED", "SC2-FREE"
    reports = [
        part(covered, i, 10000, t(9, 15, i), "ST-S2", f"RPT-S2CV-P{i}") for i in range(4)
    ]
    reports += [
        part(free, 0, 10000, t(9, 16, 0), "ST-S2", "RPT-S2FR-P0"),
        part(free, 1, 10000, t(9, 16, 1), "ST-S2", "RPT-S2FR-P1"),
    ]
    objects = objects_doc(
        [
            {
                "object_id": "OBJ-S2-DUAL",
                "object_type": "pressure",
                "station_id": "ST-S2",
                "committed_at": t(9, 16, 2),
                "status": "committed",
                "references": [shard_id(covered, 1)],
            }
        ]
    )
    policies = policies_doc(
        [
            {
                "policy_id": "POL-S2-COVER",
                "version": "v7",
                "name": "整段过期会话归档保留（覆盖 SC2-COVERED 全部分片）",
                "enabled": True,
                "selector": {"session_prefix": "SC2-COVERED"},
            },
            {
                "policy_id": "POL-S2-NOISE",
                "version": "v1",
                "name": "不命中对照策略",
                "enabled": True,
                "selector": {"station_ids": ["ST-OTHER"]},
            },
        ],
        "SC2-SET",
    )
    checks = [
        {"type": "reclaim_ids_exact", "value": [shard_id(free, 0), shard_id(free, 1)]},
        {"type": "session_disposition", "session": covered, "expect": "blocked_by_protection"},
        {"type": "blocked_shards_exact", "session": covered,
         "value": [shard_id(covered, i) for i in range(4)]},
        {"type": "source_contains", "shard": shard_id(covered, 1), "kind": "object", "id": "OBJ-S2-DUAL"},
        {"type": "source_contains", "shard": shard_id(covered, 1), "kind": "policy",
         "id": "POL-S2-COVER", "version": "v7"},
        {"type": "policy_version_on_shard", "shard": shard_id(covered, 0),
         "policy_id": "POL-S2-COVER", "version": "v7"},
        *[
            {"type": "decision", "shard": shard_id(covered, i), "expect": "retain"}
            for i in range(4)
        ],
        {"type": "integrity_ok", "expect": True},
    ]
    write_dataset(
        root / "s2_policy_session",
        sessions=sessions_doc(reports, "样本2：保留策略覆盖整段会话"),
        objects=objects, policies=policies,
        capacity=capacity_doc(10_000_000, alert_id="SC2-CAP"),
        scenario_checks=checks,
    )


def build_scenario_s3(root: Path) -> None:
    reclaim_s, obj_s, pol_s, fresh_s = "SC3-RECLAIM", "SC3-OBJ", "SC3-POL", "SC3-FRESH"
    reports = [part(reclaim_s, i, 10000, t(10, 1, i), "ST-S3", f"RPT-S3RC-P{i}") for i in range(4)]
    reports += [part(obj_s, i, 10000, t(10, 2, i), "ST-S3", f"RPT-S3OB-P{i}") for i in range(2)]
    reports += [part(pol_s, i, 10000, t(10, 3, i), "ST-S3", f"RPT-S3PL-P{i}") for i in range(2)]
    reports += [part(fresh_s, i, 10000, t(12, 1, i), "ST-S3", f"RPT-S3FR-P{i}") for i in range(2)]
    objects = objects_doc(
        [
            {
                "object_id": "OBJ-S3-KEEP",
                "object_type": "temperature",
                "station_id": "ST-S3",
                "committed_at": t(10, 4),
                "status": "committed",
                "references": [shard_id(obj_s, 0), shard_id(obj_s, 1)],
            }
        ]
    )
    policies = policies_doc(
        [
            {
                "policy_id": "POL-S3-KEEP",
                "version": "v1",
                "name": "SC3-POL 整段保留",
                "enabled": True,
                "selector": {"session_prefix": "SC3-POL"},
            }
        ],
        "SC3-SET",
    )
    checks = [
        {"type": "reclaim_ids_exact",
         "value": [shard_id(reclaim_s, i) for i in range(4)]},
        {"type": "accounting", "field": "current_used_bytes", "expect": 100000},
        {"type": "accounting", "field": "reclaimable_bytes", "expect": 40000},
        {"type": "accounting", "field": "after_reclaim_used_bytes", "expect": 60000},
        {"type": "accounting", "field": "capacity_bytes", "expect": 50000},
        {"type": "accounting", "field": "after_reclaim_gap_bytes", "expect": 10000},
        {"type": "accounting", "field": "compliant_after_full_reclaim", "expect": False},
        {"type": "accounting", "field": "gap_branch", "expect": True},
        {"type": "partition", "bucket": "protected_by_object_reference", "bytes": 20000, "count": 2},
        {"type": "partition", "bucket": "protected_by_policy_only", "bytes": 20000, "count": 2},
        {"type": "partition", "bucket": "retained_within_window", "bytes": 20000, "count": 2},
        {"type": "disjoint_ok", "expect": True},
        {"type": "integrity_ok", "expect": True},
    ]
    write_dataset(
        root / "s3_cap_gap",
        sessions=sessions_doc(reports, "样本3：全部安全分片回收后容量恰好不足（缺口 10000）"),
        objects=objects, policies=policies,
        capacity=capacity_doc(50000, alert_id="SC3-CAP-GAP"),
        scenario_checks=checks,
    )


# ---------------------------------------------------------------------------
# 策略演进与重新提交
# ---------------------------------------------------------------------------

def build_policy_evolution(data_root: Path, main_docs: dict[str, Any]) -> None:
    evo = data_root / "policy_evolution"
    v1 = evo / "v1"
    write_dataset(
        v1,
        sessions=main_docs["sessions"], objects=main_docs["objects"],
        policies=main_docs["policies_v1"], capacity=main_docs["capacity"],
        pushes=main_docs["pushes"],
    )
    write_dataset(
        evo / "v2",
        sessions=main_docs["sessions"], objects=main_docs["objects"],
        policies=build_policies_v2(), capacity=main_docs["capacity"],
        pushes=main_docs["pushes"],
    )


def build_resubmit(data_root: Path) -> None:
    root = data_root / "resubmit"
    cap = capacity_doc(10_000_000, alert_id="RS-CAP")
    empty_objects = objects_doc([])
    rs_policies = policies_doc(
        [
            {
                "policy_id": "POL-RS-OTHER",
                "version": "v1",
                "name": "其它站点策略（不命中 RS-SESSION-1）",
                "enabled": True,
                "selector": {"station_ids": ["ST-OTHER"]},
            }
        ],
        "RS-SET",
    )
    round1_reports = [
        part("RS-SESSION-1", 0, 50000, t(10, 1, 0), "ST-RS", "RPT-RS-P0-R1"),
        part("RS-SESSION-1", 1, 50000, t(10, 1, 1), "ST-RS", "RPT-RS-P1-R1"),
    ]
    round1_push = push_doc(
        [
            {
                "push_id": "PUSH-RS-R1",
                "kind": "session_report",
                "pushed_at": t(10, 1, 2),
                "session_id": "RS-SESSION-1",
                "station_id": "ST-RS",
                "shard_count": 2,
                "total_bytes": 100000,
                "shard_ids": [shard_id("RS-SESSION-1", 0), shard_id("RS-SESSION-1", 1)],
            }
        ]
    )
    write_dataset(
        root / "round1",
        sessions=sessions_doc(round1_reports, "重新提交演示第一轮：分片最后活动在 10-01，已过窗口"),
        objects=empty_objects, policies=rs_policies, capacity=cap, pushes=round1_push,
    )
    round2_reports = [
        part("RS-SESSION-1", 0, 50000, t(10, 1, 0), "ST-RS", "RPT-RS-P0-R1"),
        part("RS-SESSION-1", 0, 50000, t(12, 7, 20), "ST-RS", "RPT-RS-P0-R2-LATE"),
        part("RS-SESSION-1", 1, 50000, t(10, 1, 1), "ST-RS", "RPT-RS-P1-R1"),
    ]
    round2_push = push_doc(
        [
            {
                "push_id": "PUSH-RS-R2",
                "kind": "session_report",
                "pushed_at": t(12, 7, 21),
                "session_id": "RS-SESSION-1",
                "station_id": "ST-RS",
                "shard_count": 2,
                "total_bytes": 100000,
                "shard_ids": [shard_id("RS-SESSION-1", 0), shard_id("RS-SESSION-1", 1)],
            }
        ]
    )
    write_dataset(
        root / "round2",
        sessions=sessions_doc(round2_reports, "重新提交演示第二轮：p000 补传 12-07 晚时刻，覆盖旧上报"),
        objects=empty_objects, policies=rs_policies, capacity=cap, pushes=round2_push,
    )


def generate_all(data_dir: Path | str, seed: int = DEFAULT_SEED) -> dict[str, Any]:
    data_root = Path(data_dir)
    data_root.mkdir(parents=True, exist_ok=True)

    main_docs = {
        "sessions": sessions_doc(build_main_reports(), "主样本：换热站多段上传会话与重复上报"),
        "objects": build_main_objects(),
        "policies_v1": build_policies_v1(),
        "capacity": capacity_doc(4_000_000),
        "pushes": build_main_pushes(),
    }
    main_baseline = write_dataset(
        data_root / "sample",
        sessions=main_docs["sessions"],
        objects=main_docs["objects"],
        policies=main_docs["policies_v1"],
        capacity=main_docs["capacity"],
        pushes=main_docs["pushes"],
    )

    scenarios_root = data_root / "scenarios"
    build_scenario_s1(scenarios_root)
    build_scenario_s2(scenarios_root)
    build_scenario_s3(scenarios_root)

    build_policy_evolution(data_root, main_docs)
    build_resubmit(data_root)

    manifest = {
        "schema": "heat-reclaim/generated-manifest/v1",
        "generator": "heat_reclaim.generator",
        "seed": seed,
        "as_of": AS_OF,
        "datasets": {
            "sample": str(data_root / "sample"),
            "scenarios": {
                "s1_object_overlap": str(scenarios_root / "s1_object_overlap"),
                "s2_policy_session": str(scenarios_root / "s2_policy_session"),
                "s3_cap_gap": str(scenarios_root / "s3_cap_gap"),
            },
            "policy_evolution": {
                "v1": str(data_root / "policy_evolution" / "v1"),
                "v2": str(data_root / "policy_evolution" / "v2"),
            },
            "resubmit": {
                "round1": str(data_root / "resubmit" / "round1"),
                "round2": str(data_root / "resubmit" / "round2"),
            },
        },
        "main_baseline_summary": {
            "shard_count": main_baseline["shard_count"],
            "session_count": main_baseline["session_count"],
            "protected_count": len(main_baseline["protected_ids"]),
            "reclaim_ids": main_baseline["reclaim_ids"],
            "accounting": main_baseline["accounting"],
        },
    }
    write_json(data_root / "GENERATED.json", manifest)
    return manifest


if __name__ == "__main__":  # pragma: no cover
    import argparse

    parser = argparse.ArgumentParser(description="生成换热分片回收样本数据")
    parser.add_argument("--data-dir", default="data")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    args = parser.parse_args()
    manifest = generate_all(args.data_dir, args.seed)
    print(json.dumps(manifest["main_baseline_summary"], ensure_ascii=False, indent=2))
