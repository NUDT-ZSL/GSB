"""固定种子样本与人工标注冲突样本生成器（业务要求 7）。

运行 ``python run.py generate`` 会（重新）写出：
- samples/seed_window/         固定种子的完整窗口样本（含复盘式多类型冲突、
                               间接上下游闭包、共享命名空间、同服务互斥、
                               超窗变更、偏序环与 6 条无效申请）；
- samples/baseline_small/     小规模人工标注基准（冲突对类型、最小批次数、
                               参考批次与批内先后）；
- samples/incremental_case/   新增/撤销增量一致性场景与变异清单。

所有内容由固定种子与显式锚点结构决定，重复生成逐字节一致。
"""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any

SEED = 20261208
PROJECT_ROOT = Path(__file__).resolve().parent.parent
SAMPLES_DIR = PROJECT_ROOT / "samples"


def _write_json(path: Path, doc: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8")


def _change(change_id: str, team: str, service_id: str, change_type: str,
            offset: int, duration: int, resources: list[str] | None = None,
            title: str = "", order_after: list[str] | None = None,
            extra: dict[str, Any] | None = None) -> dict[str, Any]:
    record: dict[str, Any] = {
        "change_id": change_id,
        "team": team,
        "title": title or change_id,
        "change_type": change_type,
        "service_id": service_id,
        "offset_minutes": offset,
        "duration_minutes": duration,
        "shared_resources": resources or [],
    }
    if order_after:
        record["order_after"] = order_after
    if extra:
        record.update(extra)
    return record


# ---------------------------------------------------------------------------
# 主种子窗口
# ---------------------------------------------------------------------------

def build_seed_window_docs(seed: int = SEED) -> dict[str, Any]:
    rng = random.Random(seed)
    window_doc = {
        "window_id": "WIN-SEED-20261215",
        "description": "固定种子主样本：复刻复盘案例（上下游+共用配置中心命名空间）并覆盖全部冲突类型与异常申请",
        "start": "2026-12-15T01:00:00+08:00",
        "window_minutes": 240,
        "generator_seed": seed,
        "rules": {
            "same_service_mutex": True,
            "conflict_scope": "window",
            "require_time_overlap": False,
            "capacity_accounting": "serial_sum",
            "batch_capacity_minutes": 240,
            "note": "窗口级结构冲突即裁决；计划时段重叠仅作依据字段，避免重蹈只看时段不重叠的漏检",
        },
    }

    services = [
        {"service_id": "svc_gateway", "name": "网关服务", "owner_team": "team-gateway"},
        {"service_id": "svc_trade", "name": "交易服务", "owner_team": "team-trade"},
        {"service_id": "svc_order", "name": "订单服务", "owner_team": "team-order"},
        {"service_id": "svc_payment", "name": "支付服务", "owner_team": "team-pay"},
        {"service_id": "svc_account", "name": "账户服务", "owner_team": "team-account"},
        {"service_id": "svc_inventory", "name": "库存服务", "owner_team": "team-inv"},
        {"service_id": "svc_notify", "name": "通知服务", "owner_team": "team-notify"},
        {"service_id": "svc_search", "name": "搜索服务", "owner_team": "team-search"},
        {"service_id": "svc_risk", "name": "风控服务", "owner_team": "team-risk"},
        {"service_id": "svc_metrics", "name": "指标采集服务", "owner_team": "team-metrics"},
        {"service_id": "svc_dashboard", "name": "运营看板服务", "owner_team": "team-dashboard"},
        {"service_id": "svc_billing", "name": "计费服务", "owner_team": "team-billing"},
        {"service_id": "svc_alpha", "name": "循环申报服务A", "owner_team": "team-cycle-a"},
        {"service_id": "svc_beta", "name": "循环申报服务B", "owner_team": "team-cycle-b"},
        {"service_id": "svc_archive", "name": "归档服务", "owner_team": "team-archive"},
        {"service_id": "svc_replay", "name": "回放服务", "owner_team": "team-replay"},
    ]
    dependencies = [
        {"downstream": "svc_gateway", "upstream": "svc_trade", "relation": "depends_on"},
        {"downstream": "svc_trade", "upstream": "svc_order", "relation": "depends_on"},
        {"downstream": "svc_order", "upstream": "svc_payment", "relation": "depends_on"},
        {"downstream": "svc_order", "upstream": "svc_inventory", "relation": "depends_on"},
        {"downstream": "svc_payment", "upstream": "svc_account", "relation": "depends_on"},
        {"downstream": "svc_trade", "upstream": "svc_risk", "relation": "depends_on"},
        {"downstream": "svc_risk", "upstream": "svc_account", "relation": "depends_on"},
        {"downstream": "svc_notify", "upstream": "svc_order", "relation": "depends_on"},
        {"downstream": "svc_search", "upstream": "svc_inventory", "relation": "depends_on"},
        {"downstream": "svc_dashboard", "upstream": "svc_metrics", "relation": "depends_on"},
        {"downstream": "svc_replay", "upstream": "svc_archive", "relation": "depends_on"},
    ]
    dependencies_doc = {"registry": "service-dependency-registry-v1",
                        "direction_semantics": "downstream depends on upstream; upstream change first",
                        "services": services, "dependencies": dependencies}

    resources = [
        {"resource_id": "res_cfg_trade_core", "kind": "config_namespace",
         "ref": "config-center/namespace/trade-core", "namespace": "trade-core",
         "owner_team": "team-trade", "shared": True,
         "note": "复盘案例中两个团队共用的配置中心命名空间"},
        {"resource_id": "res_db_order", "kind": "database",
         "ref": "mysql://order-db:3306/order", "owner_team": "team-order", "shared": True},
        {"resource_id": "res_mq_order_event", "kind": "message_topic",
         "ref": "kafka://topic/order-event", "owner_team": "team-order", "shared": True},
        {"resource_id": "res_cfg_pay", "kind": "config_namespace",
         "ref": "config-center/namespace/pay-core", "namespace": "pay-core",
         "owner_team": "team-pay", "shared": False},
        {"resource_id": "res_redis_risk", "kind": "cache",
         "ref": "redis://risk-cache", "owner_team": "team-risk", "shared": False},
        {"resource_id": "res_lb_gateway", "kind": "load_balancer",
         "ref": "lb://gateway-prod", "owner_team": "team-gateway", "shared": False},
        {"resource_id": "res_cfg_notify", "kind": "config_namespace",
         "ref": "config-center/namespace/notify-core", "namespace": "notify-core",
         "owner_team": "team-notify", "shared": False},
        {"resource_id": "res_cfg_search", "kind": "config_namespace",
         "ref": "config-center/namespace/search-core", "namespace": "search-core",
         "owner_team": "team-search", "shared": True},
        {"resource_id": "res_db_metrics", "kind": "database",
         "ref": "tsdb://metrics", "owner_team": "team-metrics", "shared": False},
        {"resource_id": "res_mq_metrics", "kind": "message_topic",
         "ref": "kafka://topic/metrics-event", "owner_team": "team-metrics", "shared": True},
        {"resource_id": "res_db_billing", "kind": "database",
         "ref": "mysql://billing-db:3306/billing", "owner_team": "team-billing", "shared": True},
        {"resource_id": "res_cyc_shared", "kind": "config_namespace",
         "ref": "config-center/namespace/cycle-shared", "namespace": "cycle-shared",
         "owner_team": "team-cycle-a", "shared": True},
        {"resource_id": "res_db_archive", "kind": "database",
         "ref": "mysql://archive-db:3306/archive", "owner_team": "team-archive", "shared": True},
    ]
    resources_doc = {"registry": "shared-resource-inventory-v1", "resources": resources}

    changes: list[dict[str, Any]] = [
        # —— 复盘式核心簇：CHG-TRD-CFG-01 与 CHG-ACC-CFG-01 互为间接上下游
        #    （trade->risk->account / trade->order->payment->account）且共用
        #    res_cfg_trade_core 命名空间；计划时段并不重叠（offset 10+20=30 vs 70）。
        _change("CHG-TRD-CFG-01", "team-trade", "svc_trade", "config_change",
                10, 20, ["res_cfg_trade_core"],
                "交易核心 trade-core 命名空间配置发布（复盘对端：交易团队）"),
        _change("CHG-ACC-CFG-01", "team-account", "svc_account", "config_change",
                70, 25, ["res_cfg_trade_core"],
                "账户侧写入同一 trade-core 命名空间配置（复盘对端：账户团队）"),
        _change("CHG-ORD-DEPLOY-01", "team-order", "svc_order", "service_deploy",
                30, 40, ["res_db_order", "res_mq_order_event"],
                "订单服务主版本部署（直连上下游簇）"),
        _change("CHG-ORD-DDL-01", "team-order", "svc_order", "schema_change",
                120, 50, ["res_db_order"],
                "订单库 DDL 变更（与同服务部署互斥且共库，时段不重叠）"),
        _change("CHG-PAY-DEPLOY-01", "team-pay", "svc_payment", "service_deploy",
                60, 35, ["res_cfg_pay"], "支付服务部署"),
        _change("CHG-INV-DEPLOY-01", "team-inv", "svc_inventory", "service_deploy",
                90, 30, ["res_mq_order_event"],
                "库存服务部署并消费订单事件（上下游+消息主题共享）"),
        _change("CHG-RISK-CFG-01", "team-risk", "svc_risk", "config_change",
                150, 20, ["res_redis_risk"], "风控规则配置发布"),
        _change("CHG-GW-DEPLOY-01", "team-gateway", "svc_gateway", "service_deploy",
                0, 25, ["res_lb_gateway"], "网关路由部署（依赖链最下游入口）"),
        _change("CHG-NTF-CFG-01", "team-notify", "svc_notify", "config_change",
                180, 15, ["res_cfg_notify"], "通知模板配置变更"),
        _change("CHG-SCH-DEPLOY-01", "team-search", "svc_search", "service_deploy",
                200, 30, [], "搜索服务部署"),
        _change("CHG-SCH-CFG-01", "team-search", "svc_search", "config_change",
                40, 20, ["res_cfg_search"], "搜索索引配置变更（同服务互斥）"),
        _change("CHG-SCH-HEAVY-01", "team-search", "svc_search", "service_deploy",
                0, 210, ["res_cfg_search"],
                "搜索全量索引重建（210 分钟长时长，与同批成员串行累计超窗触发容量切分）"),
        # —— 指标/看板独立簇：上下游 + 共享 metrics 事件主题
        _change("CHG-MET-DEPLOY-01", "team-metrics", "svc_metrics", "service_deploy",
                50, 20, ["res_db_metrics", "res_mq_metrics"], "指标采集服务部署"),
        _change("CHG-DASH-CFG-01", "team-dashboard", "svc_dashboard", "config_change",
                80, 15, ["res_mq_metrics"], "看板配置变更"),
        # —— 超窗 + 同服务/共资源：无法入批，建议拆分
        _change("CHG-BILL-SCHEMA-01", "team-billing", "svc_billing", "schema_change",
                0, 300, ["res_db_billing"],
                "计费大表重构（申报时段 0-240 分钟，但预估执行 300 分钟 > 窗口）",
                extra={"planned_end_minute": 240}),
        _change("CHG-BILL-CFG-01", "team-billing", "svc_billing", "config_change",
                100, 30, ["res_db_billing"], "计费参数配置变更"),
        # —— 显式先后环 + 共享资源：无法满足偏序，建议改期
        _change("CHG-CYC-A-01", "team-cycle-a", "svc_alpha", "config_change",
                130, 10, ["res_cyc_shared"], "循环申报 A",
                order_after=["CHG-CYC-B-01"]),
        _change("CHG-CYC-B-01", "team-cycle-b", "svc_beta", "config_change",
                140, 10, ["res_cyc_shared"], "循环申报 B",
                order_after=["CHG-CYC-A-01"]),
    ]

    # 固定种子 RNG 派生的归档/回放簇（结构已知：上下游+共库）
    arc_offset = rng.randint(0, 60)
    arc_dur = rng.randint(15, 30)
    rep_offset = rng.randint(70, 140)
    rep_dur = rng.randint(10, 25)
    changes.extend([
        _change("CHG-ARC-DEPLOY-01", "team-archive", "svc_archive", "service_deploy",
                arc_offset, arc_dur, ["res_db_archive"],
                f"归档服务部署（种子 RNG 派生 offset={arc_offset},duration={arc_dur}）"),
        _change("CHG-REP-CFG-01", "team-replay", "svc_replay", "config_change",
                rep_offset, rep_dur, ["res_db_archive"],
                f"回放服务配置（种子 RNG 派生 offset={rep_offset},duration={rep_dur}）"),
    ])

    # —— 故意录入的无效申请（字段缺失/未知服务/越界/时长非法）
    changes.extend([
        {
            "team": "team-orphan", "title": "缺少 change_id 的申请",
            "change_type": "config_change", "service_id": "svc_trade",
            "offset_minutes": 10, "duration_minutes": 10,
            "shared_resources": [], "_intended_invalid": "missing_change_id",
        },
        _change("CHG-BAD-GHOST-01", "team-trade", "svc_ghost_service", "service_deploy",
                20, 15, [], "引用未登记服务 svc_ghost_service",
                extra={"_intended_invalid": "unknown_service"}),
        _change("CHG-BAD-OUT-01", "team-order", "svc_order", "schema_change",
                200, 120, [], "计划区间 [200,320) 越出 240 分钟窗口",
                extra={"_intended_invalid": "outside_window"}),
        _change("CHG-BAD-NODUR-01", "team-pay", "svc_payment", "service_deploy",
                10, None, [], "缺少 duration_minutes",
                extra={"_intended_invalid": "invalid_duration"}),
        _change("CHG-BAD-NOSVC-01", "team-notify", None, "config_change",
                30, 10, [], "缺少 service_id",
                extra={"_intended_invalid": "missing_service"}),
        _change("CHG-BAD-NEG-01", "team-gateway", "svc_gateway", "service_deploy",
                -10, 20, [], "offset 为负，窗口越界",
                extra={"_intended_invalid": "outside_window_negative"}),
    ])

    changes_doc = {"generator_seed": seed, "description": "各团队变更请求清单（含无效申请）",
                  "changes": changes}
    return {"window": window_doc, "changes": changes_doc,
            "dependencies": dependencies_doc, "resources": resources_doc}


# ---------------------------------------------------------------------------
# 人工标注小规模基准
# ---------------------------------------------------------------------------

def build_baseline_docs() -> dict[str, Any]:
    window_doc = {
        "window_id": "WIN-BASE-20261201",
        "description": "人工标注小规模冲突基准：三角形多类型簇 + 上下游资源对 + 同服务边",
        "start": "2026-12-01T01:00:00+08:00",
        "window_minutes": 120,
        "rules": {"same_service_mutex": True, "conflict_scope": "window",
                  "require_time_overlap": False, "capacity_accounting": "serial_sum",
                  "batch_capacity_minutes": 120},
    }
    dependencies_doc = {
        "services": [
            {"service_id": "srv_c", "name": "核心服务C（链顶上游）", "owner_team": "team-core"},
            {"service_id": "srv_b", "name": "服务B", "owner_team": "team-b"},
            {"service_id": "srv_a", "name": "服务A（链底下游）", "owner_team": "team-a"},
            {"service_id": "srv_e", "name": "服务E（上游）", "owner_team": "team-e"},
            {"service_id": "srv_d", "name": "服务D（下游）", "owner_team": "team-d"},
        ],
        "dependencies": [
            {"downstream": "srv_a", "upstream": "srv_b"},
            {"downstream": "srv_b", "upstream": "srv_c"},
            {"downstream": "srv_d", "upstream": "srv_e"},
        ],
    }
    resources_doc = {"resources": [
        {"resource_id": "res_ns_core", "kind": "config_namespace",
         "ref": "config-center/namespace/core-ns", "namespace": "core-ns",
         "owner_team": "team-core"},
        {"resource_id": "res_db_de", "kind": "database",
         "ref": "mysql://de-db", "owner_team": "team-de"},
    ]}
    changes = [
        _change("CHG-01", "team-core", "srv_c", "config_change", 5, 10,
                ["res_ns_core"], "基准 CHG-01：依赖链最上游 C，共享 core-ns"),
        _change("CHG-02", "team-b", "srv_b", "service_deploy", 15, 10,
                ["res_ns_core"], "基准 CHG-02：B 部署，与 C 上下游且共命名空间"),
        _change("CHG-03", "team-a", "srv_a", "service_deploy", 25, 10,
                ["res_ns_core"], "基准 CHG-03：A 部署，经闭包与 C 间接上下游且共命名空间"),
        _change("CHG-04", "team-e", "srv_e", "schema_change", 35, 10,
                ["res_db_de"], "基准 CHG-04：E DDL，与 D 上下游且共库"),
        _change("CHG-05", "team-d", "srv_d", "config_change", 45, 10,
                ["res_db_de"], "基准 CHG-05：D 配置"),
        _change("CHG-06", "team-core", "srv_c", "config_change", 55, 10,
                [], "基准 CHG-06：C 的第二次配置，同服务互斥边"),
        _change("CHG-07", "team-d", "srv_d", "service_deploy", 65, 10,
                [], "基准 CHG-07：D 部署，与 CHG-05 同服务互斥"),
    ]
    changes_doc = {"changes": changes}

    annotations = {
        "sample_id": "baseline_small",
        "annotation_version": "manual-v2-closure-complete",
        "description": "人工标注基准：左侧 K4（依赖闭包三角形与 CHG-06 同服务）、右侧 K3；闭包派生间接边已全量标注，最小批次数=4",
        "conflict_pairs": [
            {"a": "CHG-01", "b": "CHG-02",
             "types": ["upstream_downstream", "shared_resource"],
             "primary_type": "upstream_downstream",
             "basis": {"dependency": "srv_b -> srv_c", "resource": "res_ns_core"}},
            {"a": "CHG-01", "b": "CHG-03",
             "types": ["upstream_downstream", "shared_resource"],
             "primary_type": "upstream_downstream",
             "basis": {"dependency_closure_path": ["srv_a", "srv_b", "srv_c"],
                       "resource": "res_ns_core", "indirect": True}},
            {"a": "CHG-02", "b": "CHG-03",
             "types": ["upstream_downstream", "shared_resource"],
             "primary_type": "upstream_downstream",
             "basis": {"dependency": "srv_a -> srv_b", "resource": "res_ns_core"}},
            {"a": "CHG-04", "b": "CHG-05",
             "types": ["upstream_downstream", "shared_resource"],
             "primary_type": "upstream_downstream",
             "basis": {"dependency": "srv_d -> srv_e", "resource": "res_db_de"}},
            {"a": "CHG-01", "b": "CHG-06",
             "types": ["same_service"], "primary_type": "same_service",
             "basis": {"service_id": "srv_c", "rule": "same_service_mutex"}},
            {"a": "CHG-05", "b": "CHG-07",
             "types": ["same_service"], "primary_type": "same_service",
             "basis": {"service_id": "srv_d", "rule": "same_service_mutex"}},
            {"a": "CHG-02", "b": "CHG-06",
             "types": ["upstream_downstream"], "primary_type": "upstream_downstream",
             "basis": {"dependency": "srv_b -> srv_c",
                       "note": "CHG-06 与 CHG-01 同服务，但与 CHG-02 仍构成直接上下游"}},
            {"a": "CHG-03", "b": "CHG-06",
             "types": ["upstream_downstream"], "primary_type": "upstream_downstream",
             "basis": {"dependency_closure_path": ["srv_a", "srv_b", "srv_c"],
                       "indirect": True,
                       "note": "传递闭包识别的间接上下游并发冲突"}},
            {"a": "CHG-04", "b": "CHG-07",
             "types": ["upstream_downstream"], "primary_type": "upstream_downstream",
             "basis": {"dependency": "srv_d -> srv_e",
                       "note": "CHG-07 与 CHG-05 同服务，但与 CHG-04 构成直接上下游"}},
        ],
        "min_batches": 4,
        "reference_batches": [
            ["CHG-01", "CHG-04"],
            ["CHG-05", "CHG-06"],
            ["CHG-02", "CHG-07"],
            ["CHG-03"],
        ],
        "order_expectations": [
            {"before": "CHG-01", "after": "CHG-02", "reason": "srv_c 是 srv_b 的上游"},
            {"before": "CHG-02", "after": "CHG-03", "reason": "srv_b 是 srv_a 的上游"},
            {"before": "CHG-01", "after": "CHG-03", "reason": "依赖传递闭包 srv_a->srv_b->srv_c"},
            {"before": "CHG-04", "after": "CHG-05", "reason": "srv_e 是 srv_d 的上游"},
            {"before": "CHG-06", "after": "CHG-02", "reason": "CHG-06 影响上游 srv_c"},
            {"before": "CHG-06", "after": "CHG-03", "reason": "闭包：srv_c 经 srv_b 到 srv_a"},
            {"before": "CHG-04", "after": "CHG-07", "reason": "CHG-04 影响上游 srv_e"},
        ],
        "intra_batch_expectations": {
            "batch_1": ["CHG-01", "CHG-04"],
            "batch_2": ["CHG-05", "CHG-06"],
            "batch_3": ["CHG-02", "CHG-07"],
            "batch_4": ["CHG-03"],
        },
    }
    return {"window": window_doc, "changes": changes_doc,
            "dependencies": dependencies_doc, "resources": resources_doc,
            "annotations": annotations}


# ---------------------------------------------------------------------------
# 增量一致性场景
# ---------------------------------------------------------------------------

def build_incremental_docs() -> dict[str, Any]:
    window_doc = {
        "window_id": "WIN-INCR-20261215",
        "description": "新增/撤销增量与全量一致性固定场景：刚性三角形核心 + 孤立变更",
        "start": "2026-12-15T02:00:00+08:00",
        "window_minutes": 180,
        "rules": {"same_service_mutex": True, "conflict_scope": "window",
                  "require_time_overlap": False, "capacity_accounting": "serial_sum",
                  "batch_capacity_minutes": 180},
    }
    dependencies_doc = {"services": [
        {"service_id": "s_inc_c1", "name": "增量核心C", "owner_team": "team-core"},
        {"service_id": "s_inc_c2", "name": "增量核心B", "owner_team": "team-b"},
        {"service_id": "s_inc_c3", "name": "增量核心A", "owner_team": "team-a"},
        {"service_id": "s_inc_iso_rev", "name": "待撤销孤立服务", "owner_team": "team-iso-r"},
        {"service_id": "s_inc_iso_add", "name": "新增孤立服务", "owner_team": "team-iso-a"},
    ], "dependencies": [
        {"downstream": "s_inc_c3", "upstream": "s_inc_c2"},
        {"downstream": "s_inc_c2", "upstream": "s_inc_c1"},
    ]}
    resources_doc = {"resources": [
        {"resource_id": "res_inc_core", "kind": "config_namespace",
         "ref": "config-center/namespace/inc-core", "namespace": "inc-core",
         "owner_team": "team-core"},
    ]}
    changes = [
        _change("INC-C1", "team-core", "s_inc_c1", "config_change", 5, 10,
                ["res_inc_core"], "增量核心链顶"),
        _change("INC-C2", "team-b", "s_inc_c2", "service_deploy", 15, 10,
                ["res_inc_core"], "增量核心中段"),
        _change("INC-C3", "team-a", "s_inc_c3", "service_deploy", 25, 10,
                ["res_inc_core"], "增量核心链底"),
        _change("INC-ISO-1", "team-iso-r", "s_inc_iso_rev", "config_change",
                90, 10, [], "基线中的孤立变更（撤销场景对象，位于批次末尾）"),
    ]
    mutations = {"cases": [
        {
            "case": "add_isolated",
            "kind": "add",
            "description": "新增一个无冲突无偏序的孤立变更，应被确定性内核放入最早可行批次",
            "change": _change("INC-NEW-ISO", "team-iso-a", "s_inc_iso_add",
                              "config_change", 95, 10, [],
                              "增量新增孤立变更"),
        },
        {
            "case": "revoke_isolated",
            "kind": "remove",
            "description": "撤销基线中的孤立变更（其位于所在批次末尾，不移动其他变更位置）",
            "change_id": "INC-ISO-1",
        },
        {
            "case": "add_connected_chain",
            "kind": "add",
            "description": "新增变更落在依赖链最下游服务，与 C1/C2 闭包上下游、与 C3 同服务，"
                           "形成 K4 子图；局部重算+骨架修复必须与全量一致",
            "change": _change("INC-NEW-C3", "team-x", "s_inc_c3", "config_change",
                              120, 10, [], "连接链新增（强受影响子图）"),
        },
        {
            "case": "revoke_core_c3",
            "kind": "remove",
            "description": "撤销三角形链底核心 C3（其批次变为空并移除，链收缩为单边）",
            "change_id": "INC-C3",
        },
    ]}
    return {"window": window_doc, "changes": {"changes": changes},
            "dependencies": dependencies_doc, "resources": resources_doc,
            "mutations": mutations}


def generate_all(root: str | Path | None = None, seed: int = SEED) -> dict[str, list[str]]:
    root = Path(root) if root else PROJECT_ROOT
    written: dict[str, list[str]] = {"seed_window": [], "baseline_small": [],
                                     "incremental_case": []}

    seed_docs = build_seed_window_docs(seed)
    seed_dir = root / "samples" / "seed_window"
    for name, doc in (("window.json", seed_docs["window"]),
                      ("changes.json", seed_docs["changes"]),
                      ("dependencies.json", seed_docs["dependencies"]),
                      ("resources.json", seed_docs["resources"])):
        _write_json(seed_dir / name, doc)
        written["seed_window"].append(str(seed_dir / name))

    base_docs = build_baseline_docs()
    base_dir = root / "samples" / "baseline_small"
    for name, doc in (("window.json", base_docs["window"]),
                      ("changes.json", base_docs["changes"]),
                      ("dependencies.json", base_docs["dependencies"]),
                      ("resources.json", base_docs["resources"]),
                      ("annotations.json", base_docs["annotations"])):
        _write_json(base_dir / name, doc)
        written["baseline_small"].append(str(base_dir / name))

    inc_docs = build_incremental_docs()
    inc_dir = root / "samples" / "incremental_case"
    for name, doc in (("window.json", inc_docs["window"]),
                      ("changes.json", inc_docs["changes"]),
                      ("dependencies.json", inc_docs["dependencies"]),
                      ("resources.json", inc_docs["resources"]),
                      ("mutations.json", inc_docs["mutations"])):
        _write_json(inc_dir / name, doc)
        written["incremental_case"].append(str(inc_dir / name))

    manifest = {
        "seed": seed,
        "generator": "orchestrator.samplegen",
        "files": {k: [str(Path(p).relative_to(root)) for p in v]
                  for k, v in written.items()},
        "known_anchors": {
            "incident_replay_pair": ["CHG-TRD-CFG-01", "CHG-ACC-CFG-01"],
            "direct_ud_pair": ["CHG-TRD-CFG-01", "CHG-ORD-DEPLOY-01"],
            "transitive_ud_pair": ["CHG-TRD-CFG-01", "CHG-ACC-CFG-01"],
            "same_service_pair": ["CHG-ORD-DEPLOY-01", "CHG-ORD-DDL-01"],
            "overlong_change": "CHG-BILL-SCHEMA-01",
            "cycle_changes": ["CHG-CYC-A-01", "CHG-CYC-B-01"],
            "baseline_min_batches": 4,
            "incremental_cases": ["add_isolated", "revoke_isolated",
                                  "add_connected_chain", "revoke_core_c3"],
        },
    }
    _write_json(root / "samples" / "generated_manifest.json", manifest)
    return written


def main(argv: list[str] | None = None) -> int:
    import argparse
    parser = argparse.ArgumentParser(description="生成固定种子变更样本与人工标注基准")
    parser.add_argument("--root", default=str(PROJECT_ROOT), help="项目根目录")
    parser.add_argument("--seed", type=int, default=SEED)
    args = parser.parse_args(argv)
    written = generate_all(args.root, args.seed)
    total = sum(len(v) for v in written.values())
    print(f"[generate] seed={args.seed} 写入 {total} 个样本文件到 {args.root}/samples")
    for group, files in written.items():
        print(f"  - {group}: {len(files)} files")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
