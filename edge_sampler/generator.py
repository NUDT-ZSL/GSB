"""固定种子边缘事件流样本构造器。

产出（默认写入 ``data/``）：
- ``edge_events.jsonl``：终端事件流（站点编号、事件类型、到达逻辑时刻、错误标记、链路层级）；
- ``edge_stream_manifest.json``：构造配置、固定种子、逐站点逐类型原始到达计数真值、
  注入突发时段与触发事件标识；
- ``sites.json``：站点登记表（父引用、层级、登记速率、采样预算）。

同一种子与配置重复运行时，三个文件逐字节一致（事件标识在生成时按确定顺序分配）。
"""

from __future__ import annotations

import copy
import random
from pathlib import Path
from typing import Any

from .constants import EVENT_TYPES, SCHEMA_MANIFEST, SCHEMA_SITES, SCHEMA_EVENT_STREAM
from .io_utils import dump_json, dump_jsonl

DEFAULT_GENERATOR_CONFIG: dict[str, Any] = {
    "schema": "edge-generator-config/v1",
    "seed": 20260601,
    "site_count": 30,
    "horizon_sec": 3600,
    "recent_window_sec": 600,
    "baseline_rate_per_min": 5.0,
    "type_weights": {
        "MEASURE": 0.40,
        "HEARTBEAT": 0.30,
        "LINK_QOS": 0.14,
        "LINK_STATE": 0.12,
        "FAULT": 0.04,
    },
    "error_ratios": {
        "MEASURE": 0.015,
        "HEARTBEAT": 0.002,
        "LINK_QOS": 0.04,
        "LINK_STATE": 0.06,
        "FAULT": 0.10,
    },
    "hierarchy_depth": 4,
    "budget_cap": 64,
    "budget_overrides": {
        "S07": 80,
        "S11": 48,
        "S22": 80,
        "S27": 4,
    },
    "parent_overrides": {
        "S22": "S11",
    },
    "quiet_window": [
        {"site_id": "S11", "type": "LINK_STATE", "reason": "上游汇聚站近窗口链路状态静默"},
    ],
    "burst_episodes": [
        {
            "episode_id": "B0",
            "kind": "root_aggregation_fault_spike",
            "site_id": "S01",
            "type": "FAULT",
            "at_sec": 3400,
            "span_sec": 60,
            "count": 6,
            "error_ratio": 0.90,
            "note": "根汇聚站近期故障抬升，使其 FAULT 粒度保持 k=1，不向下游传递粗粒度",
        },
        {
            "episode_id": "B1",
            "kind": "rain_burst_featured",
            "site_id": "S07",
            "type": "FAULT",
            "at_sec": 3180,
            "span_sec": 120,
            "count": 16,
            "error_ratio": 0.90,
            "note": "雨季主突发：某站点故障事件短时段集中爆发（统一低采样下会消失）",
        },
        {
            "episode_id": "B2",
            "kind": "arbitration_hard",
            "site_id": "S22",
            "type": "LINK_STATE",
            "at_sec": 3300,
            "span_sec": 75,
            "count": 12,
            "error_ratio": 0.90,
            "note": "下游链路状态突发，上游同类型近窗口零样本，仲裁继承粗粒度",
        },
        {
            "episode_id": "B3",
            "kind": "budget_diag",
            "site_id": "S27",
            "type": "FAULT",
            "at_sec": 3260,
            "span_sec": 90,
            "count": 13,
            "error_ratio": 0.95,
            "note": "预算硬封顶且父引用缺失的站点突发，无可行调整（E_DIAG）",
        },
    ],
    "inject_registry_conflicts": True,
    "registry_conflicts": [
        {"kind": "duplicate_site_id", "site_id": "S12", "note": "登记表重复录入同一站点编号"},
        {"kind": "missing_parent", "site_id": "S27", "missing_parent": "S99", "note": "父引用指向不存在的站点"},
        {"kind": "hierarchy_cycle", "sites": ["S20", "S21"], "note": "两个站点互相登记为父，形成环"},
    ],
}

LEVEL_ROLES = {
    0: "汇聚核心站",
    1: "区域汇聚站",
    2: "边缘汇聚站",
    3: "终端观测站",
}


def merge_config(base: dict[str, Any], override: dict[str, Any] | None) -> dict[str, Any]:
    """深合并 CLI/外部覆盖配置（None 值不覆盖）。"""
    merged = copy.deepcopy(base)
    if not override:
        return merged
    for key, value in override.items():
        if value is None:
            continue
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = merge_config(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def site_id(index: int) -> str:
    return f"S{index:02d}"


def build_hierarchy(site_count: int, depth: int) -> dict[str, dict[str, Any]]:
    """按深度确定性构建树形层级。

    返回 ``{site_id: {"level": int, "parent_id": str|None}}``。
    第 0 层只有根站点 S01；其余站点按层均衡分配，每层节点父引用轮询上一层。
    """
    depth = max(2, min(depth, 6))
    ids = [site_id(i) for i in range(1, site_count + 1)]
    levels: list[list[str]] = [[ids[0]]]
    remaining = ids[1:]
    lower_levels = depth - 1
    # 把剩余站点尽量均衡地分到 depth-1 个层
    base, extra = divmod(len(remaining), lower_levels)
    sizes = [base + (1 if i < extra else 0) for i in range(lower_levels)]
    # 保证每层至少 1 个节点（site_count 足够大时成立；小样本下收缩深度）
    while any(size == 0 for size in sizes) and len(levels) + 1 < depth:
        sizes = [max(1, size) for size in sizes]
        break
    cursor = 0
    for size in sizes:
        levels.append(remaining[cursor:cursor + size])
        cursor += size
    hierarchy: dict[str, dict[str, Any]] = {}
    for level_index, members in enumerate(levels):
        if level_index == 0:
            for sid in members:
                hierarchy[sid] = {"level": 0, "parent_id": None}
            continue
        parents = levels[level_index - 1]
        for offset, sid in enumerate(members):
            hierarchy[sid] = {
                "level": level_index,
                "parent_id": parents[offset % len(parents)],
            }
    return hierarchy


def _poisson_events(
    rng: random.Random,
    rate_per_min: float,
    horizon_sec: int,
    start_sec: int = 0,
) -> list[int]:
    """用指数间隔生成泊松到达的整数逻辑时刻（秒）。"""
    rate_per_sec = max(rate_per_min, 1e-9) / 60.0
    times: list[int] = []
    current = float(start_sec)
    while current < horizon_sec:
        current += rng.expovariate(rate_per_sec)
        if current >= horizon_sec:
            break
        times.append(min(horizon_sec - 1, int(current)))
    return times


def generate_sample(config: dict[str, Any], out_dir: str | Path) -> dict[str, Any]:
    """按配置生成全套样本文件，返回清单（真值）字典。"""
    cfg = copy.deepcopy(DEFAULT_GENERATOR_CONFIG)
    cfg = merge_config(cfg, config)
    out_dir = Path(out_dir)
    data_dir = out_dir if out_dir.name == "data" else out_dir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)

    seed = int(cfg["seed"])
    site_count = int(cfg["site_count"])
    horizon = int(cfg["horizon_sec"])
    window = int(cfg["recent_window_sec"])
    weights = cfg["type_weights"]
    error_ratios = cfg["error_ratios"]
    budget_cap = int(cfg["budget_cap"])

    hierarchy = build_hierarchy(site_count, int(cfg["hierarchy_depth"]))
    parent_overrides = cfg.get("parent_overrides", {}) or {}
    budget_overrides = cfg.get("budget_overrides", {}) or {}
    quiet = {
        (item["site_id"], item["type"]): item
        for item in cfg.get("quiet_window", [])
    }
    conflict_specs = cfg.get("registry_conflicts", []) or []
    inject_conflicts = bool(cfg.get("inject_registry_conflicts", True))

    events: list[dict[str, Any]] = []
    episode_records: list[dict[str, Any]] = []
    registry_sites: list[dict[str, Any]] = []
    truth_counts: dict[str, dict[str, int]] = {
        site_id(i): {t: 0 for t in EVENT_TYPES} for i in range(1, site_count + 1)
    }
    id_counter = 0

    def new_event_id() -> str:
        nonlocal id_counter
        id_counter += 1
        return f"E{id_counter:07d}"

    # ---------- 常规基线事件（逐站点、逐类型） ----------
    for index in range(1, site_count + 1):
        sid = site_id(index)
        site_rng = random.Random(f"{seed}|site|{sid}")
        factor = 0.75 + 0.5 * site_rng.random()
        meta = hierarchy[sid]
        parent_id = parent_overrides.get(sid, meta["parent_id"])
        level = meta["level"]

        registered_rates: dict[str, float] = {}
        for event_type in EVENT_TYPES:
            lam = float(cfg["baseline_rate_per_min"]) * float(weights.get(event_type, 0.0)) * factor
            registered_rates[event_type] = round(lam, 3)
            quiet_item = quiet.get((sid, event_type))
            cutoff = horizon - window if quiet_item is not None else horizon
            timestamps = _poisson_events(site_rng, lam, cutoff)
            for ts in timestamps:
                event = {
                    "event_id": new_event_id(),
                    "site_id": sid,
                    "type": event_type,
                    "ts": ts,
                    "error": site_rng.random() < float(error_ratios.get(event_type, 0.0)),
                    "tier": level,
                    "_seq": id_counter,
                }
                events.append(event)
                truth_counts[sid][event_type] += 1

        if sid in budget_overrides:
            budget = int(budget_overrides[sid])
        else:
            budget = int(budget_cap * (0.72 + 0.28 * site_rng.random()))
            budget = max(8, min(budget_cap, budget))
        registered_window_rate = round(
            sum(registered_rates.values()) * (0.9 + 0.2 * site_rng.random()), 3
        )
        registry_sites.append(
            {
                "site_id": sid,
                "name": f"{sid} {LEVEL_ROLES.get(level, '观测站')}",
                "parent_id": parent_id,
                "level": level,
                "link_tier": level,
                "baseline_rate_per_min": round(sum(registered_rates.values()), 3),
                "registered_window_rate_per_min": registered_window_rate,
                "baseline_rates_per_min": registered_rates,
                "budget": budget,
                "budget_hard": sid in budget_overrides and budget <= 12,
            }
        )

    # ---------- 注入突发时段 ----------
    for ep_index, episode in enumerate(cfg.get("burst_episodes", []) or [], start=1):
        ep_id = episode.get("episode_id", f"B{ep_index}")
        ep_rng = random.Random(f"{seed}|burst|{ep_id}")
        sid = episode["site_id"]
        event_type = episode["type"]
        count = int(episode["count"])
        at_sec = int(episode["at_sec"])
        span = int(episode["span_sec"])
        error_ratio = float(episode.get("error_ratio", 0.5))
        level = hierarchy.get(sid, {}).get("level", 3)
        anchor_ids: list[str] = []
        for i in range(count):
            if count == 1:
                offset = 0
            else:
                offset = int(round(i * span / (count - 1)))
            ts = at_sec + offset + ep_rng.randint(-2, 2)
            ts = max(0, min(horizon - 1, ts))
            event = {
                "event_id": new_event_id(),
                "site_id": sid,
                "type": event_type,
                "ts": ts,
                "error": ep_rng.random() < error_ratio,
                "tier": level,
                "_seq": id_counter,
                "_episode": ep_id,
            }
            events.append(event)
            truth_counts.setdefault(sid, {t: 0 for t in EVENT_TYPES})
            truth_counts[sid][event_type] += 1
            anchor_ids.append(event["event_id"])
        episode_records.append(
            {
                "episode_id": ep_id,
                "kind": episode.get("kind", "burst"),
                "note": episode.get("note", ""),
                "site_id": sid,
                "type": event_type,
                "at_sec": at_sec,
                "span_sec": span,
                "window_start_sec": horizon - window,
                "count": count,
                "error_ratio": error_ratio,
                "anchor_event_ids": anchor_ids,
                "peak_ts": max(
                    (e["ts"] for e in events if e.get("_episode") == ep_id), default=at_sec
                ),
            }
        )

    # ---------- 登记表冲突注入 ----------
    applied_conflicts: list[dict[str, Any]] = []
    if inject_conflicts:
        by_id = {site["site_id"]: site for site in registry_sites}
        for spec in conflict_specs:
            kind = spec["kind"]
            if kind == "duplicate_site_id":
                sid = spec["site_id"]
                original = by_id[sid]
                duplicate = copy.deepcopy(original)
                duplicate["name"] = f"{sid} 重复登记行（待 E_SITE 核对）"
                duplicate["duplicate_of"] = sid
                duplicate["registry_row_note"] = spec.get("note", "")
                registry_sites.append(duplicate)
                applied_conflicts.append({**spec, "registry_row_index": len(registry_sites)})
            elif kind == "missing_parent":
                sid = spec["site_id"]
                missing = spec.get("missing_parent", "S99")
                by_id[sid]["parent_id"] = missing
                by_id[sid]["registry_conflict_note"] = spec.get("note", "")
                applied_conflicts.append({**spec, "applied_to": sid})
            elif kind == "hierarchy_cycle":
                first, second = spec["sites"]
                by_id[first]["parent_id"] = second
                by_id[second]["parent_id"] = first
                by_id[first]["registry_conflict_note"] = spec.get("note", "")
                by_id[second]["registry_conflict_note"] = spec.get("note", "")
                applied_conflicts.append({**spec})

    # ---------- 按逻辑时刻排序并落盘 ----------
    events.sort(key=lambda e: (e["ts"], e["_seq"]))
    stream_records = []
    for event in events:
        stream_records.append(
            {
                "event_id": event["event_id"],
                "site_id": event["site_id"],
                "type": event["type"],
                "ts": event["ts"],
                "error": event["error"],
                "tier": event["tier"],
            }
        )

    events_path = data_dir / "edge_events.jsonl"
    sites_path = data_dir / "sites.json"
    manifest_path = data_dir / "edge_stream_manifest.json"
    dump_jsonl(events_path, stream_records)

    sites_payload = {
        "schema": SCHEMA_SITES,
        "seed": seed,
        "horizon_sec": horizon,
        "recent_window_sec": window,
        "event_types": EVENT_TYPES,
        "sites": registry_sites,
    }
    dump_json(sites_path, sites_payload)

    total_events = len(stream_records)
    manifest = {
        "schema": SCHEMA_MANIFEST,
        "stream_schema": SCHEMA_EVENT_STREAM,
        "seed": seed,
        "generator_config": cfg,
        "files": {
            "events": events_path.name,
            "sites": sites_path.name,
        },
        "horizon_sec": horizon,
        "recent_window_sec": window,
        "site_count": site_count,
        "total_events": total_events,
        "counts": truth_counts,
        "burst_episodes": episode_records,
        "registry_conflicts_applied": applied_conflicts,
        "truth_note": "counts 为构造器内嵌的逐站点逐类型原始到达计数真值；"
        "burst_episodes.anchor_event_ids 为注入触发事件标识，供偏差清单回溯。",
    }
    dump_json(manifest_path, manifest)
    return manifest


def generate_from_config_file(config_path: str | Path, out_dir: str | Path) -> dict[str, Any]:
    from .io_utils import load_json

    config = load_json(config_path)
    return generate_sample(config, out_dir)
