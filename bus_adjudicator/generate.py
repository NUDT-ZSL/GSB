"""业务输入文件生成器。

生成题面要求的本地输入文件：
messages.csv / groups.csv / config.json / config_events.csv /
preemption_decl.csv / requeue_decl.csv / delivery_events.csv。

普通场景与“平均速率 3~6 倍 + 高优先级审阅更新集中涌入”的突发场景
使用同一套确定性随机数（按种子复现）。
"""

from __future__ import annotations

import csv
import json
import random
from dataclasses import dataclass, field

from .model import (
    CATEGORY_ARCHIVE,
    CATEGORY_CODE,
    CATEGORY_NAME,
    CATEGORY_REVIEW,
    CATEGORY_UPDATE,
    CONFIG_EVENTS_HEADER,
    DELIVERY_HEADER,
    F_CONFIG,
    F_CONFIG_EVENTS,
    F_DELIVERY_EVENTS,
    F_GROUPS,
    F_MESSAGES,
    F_PREEMPT_DECL,
    F_REQUEUE_DECL,
    GROUPS_HEADER,
    MESSAGES_HEADER,
    PREEMPT_HEADER,
    REQUEUE_HEADER,
    ensure_dir,
    index_to_message_id,
)

# 配额档位 -> 权重区间
TIER_RANGES = {
    "T1_LOW": (1, 2),
    "T2_MID": (3, 5),
    "T3_HIGH": (6, 10),
}


@dataclass
class ScenarioConfig:
    n_messages: int = 100_000
    n_groups: int = 8
    slots: int = 16
    seed: int = 20261212
    # 突发场景：突发窗口承载的消息比例；None 表示普通均匀到达
    burst_fraction: float | None = None
    burst_multiplier: int = 4  # 突发窗口速率为平均速率的倍数（3~6）
    avg_arrivals_per_tick: int = 2
    fail_rate: float = 0.01
    preempt_prob: float = 0.8
    service_min: int = 2
    service_max: int = 8
    n_quota_events: int = 2
    payload_min: int = 256
    payload_max: int = 1 << 20  # 1 MiB
    # 某组载荷骤增（业务要求 2）：该组载荷额外放大倍数
    heavy_group: int | None = None
    heavy_multiplier: int = 16
    extra: dict = field(default_factory=dict)


def _tier_for_weight(weight: int) -> str:
    for tier, (lo, hi) in TIER_RANGES.items():
        if lo <= weight <= hi:
            return tier
    raise ValueError(f"权重 {weight} 无对应档位")


def _build_arrival_buckets(rng: random.Random, cfg: ScenarioConfig, ticks: int) -> list[int]:
    """把 n_messages 条消息分配到 ticks 个逻辑时刻。"""
    buckets = [0] * ticks
    if cfg.burst_fraction is None:
        for i in range(cfg.n_messages):
            buckets[rng.randrange(ticks)] += 1
        return buckets

    burst_msgs = int(cfg.n_messages * cfg.burst_fraction)
    normal_msgs = cfg.n_messages - burst_msgs
    # 突发窗口：取约 1/multiplier 的时刻作为窗口，窗口内速率为均值的 multiplier 倍
    window_ticks = max(1, ticks // cfg.burst_multiplier)
    window_set = set(rng.sample(range(ticks), window_ticks))
    burst_left, normal_left = burst_msgs, normal_msgs
    for tick in range(ticks):
        if tick == ticks - 1:
            buckets[tick] += burst_left + normal_left
            break
        if tick in window_set:
            share = round(burst_left / max(1, window_ticks))
            take = min(burst_left, max(1, share))
            buckets[tick] += take
            burst_left -= take
        else:
            share = round(normal_left / max(1, ticks - window_ticks))
            take = min(normal_left, max(0, share))
            buckets[tick] += take
            normal_left -= take
    assert sum(buckets) == cfg.n_messages
    return buckets


def _category_priority(rng: random.Random, in_burst: bool) -> tuple[int, int]:
    """返回 (类别, 优先级)。突发窗口集中高优先级审阅/更新。"""
    if in_burst:
        category = rng.choices(
            [CATEGORY_REVIEW, CATEGORY_UPDATE, CATEGORY_ARCHIVE],
            weights=[45, 45, 10],
        )[0]
        priority = rng.choices([3, 2, 1], weights=[70, 25, 5])[0]
    else:
        category = rng.choices(
            [CATEGORY_REVIEW, CATEGORY_UPDATE, CATEGORY_ARCHIVE],
            weights=[25, 30, 45],
        )[0]
        priority = rng.choices([3, 2, 1], weights=[20, 40, 40])[0]
    return category, priority


def generate_scenario(out_dir: str, cfg: ScenarioConfig) -> dict:
    """生成整套输入文件，返回 config 字典。"""
    ensure_dir(out_dir)
    if not 4 <= cfg.n_groups <= 24:
        raise ValueError("订阅者组数须在 4~24 之间")
    if cfg.n_messages <= 0 or cfg.n_messages > 600_000:
        raise ValueError("消息规模须为正数且不超过 60 万")
    rng = random.Random(cfg.seed)

    # 1) 组与配额
    weights: list[int] = []
    tiers: list[str] = []
    for g in range(cfg.n_groups):
        tier = rng.choice(list(TIER_RANGES))
        lo, hi = TIER_RANGES[tier]
        weight = rng.randint(lo, hi)
        weights.append(weight)
        tiers.append(tier)
    with open(f"{out_dir}/{F_GROUPS}", "w", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(GROUPS_HEADER)
        for g, (weight, tier) in enumerate(zip(weights, tiers)):
            writer.writerow([g, weight, tier])

    # 2) 配额变更事件（可选，内核必须在变更后仍收敛）
    ticks = max(10, cfg.n_messages // cfg.avg_arrivals_per_tick)
    quota_events: list[tuple] = []
    for _ in range(cfg.n_quota_events):
        group_id = rng.randrange(cfg.n_groups)
        event_tick = rng.randint(ticks // 4, (ticks * 3) // 4)
        lo, hi = TIER_RANGES[rng.choice(list(TIER_RANGES))]
        new_weight = rng.randint(lo, hi)
        quota_events.append((event_tick, group_id, new_weight))
    quota_events.sort()
    with open(f"{out_dir}/{F_CONFIG_EVENTS}", "w", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(CONFIG_EVENTS_HEADER)
        writer.writerows(quota_events)

    # 3) 消息流
    window_ticks = (
        set(rng.sample(range(ticks), max(1, ticks // cfg.burst_multiplier)))
        if cfg.burst_fraction is not None
        else set()
    )
    buckets = _build_arrival_buckets(rng, cfg, ticks)
    heavy_group = cfg.heavy_group
    with open(f"{out_dir}/{F_MESSAGES}", "w", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(MESSAGES_HEADER)
        msg_index = 0
        for tick, count in enumerate(buckets):
            in_burst = tick in window_ticks
            for _ in range(count):
                category, priority = _category_priority(rng, in_burst)
                group_id = rng.randrange(cfg.n_groups)
                payload = rng.randint(cfg.payload_min, cfg.payload_max)
                if heavy_group is not None and group_id == heavy_group:
                    payload = min(
                        cfg.payload_max * cfg.heavy_multiplier,
                        payload * cfg.heavy_multiplier,
                    )
                writer.writerow(
                    [
                        index_to_message_id(msg_index),
                        CATEGORY_NAME[category],
                        group_id,
                        priority,
                        tick,
                        payload,
                    ]
                )
                msg_index += 1
        assert msg_index == cfg.n_messages

    config = {
        "slots": cfg.slots,
        "n_groups": cfg.n_groups,
        "n_messages": cfg.n_messages,
        "tick_span": ticks,
        "seed": cfg.seed,
        "service_min": cfg.service_min,
        "service_max": cfg.service_max,
        "fail_rate": cfg.fail_rate,
        "preempt_prob": cfg.preempt_prob,
        "burst_fraction": cfg.burst_fraction,
        "burst_multiplier": cfg.burst_multiplier,
        "heavy_group": cfg.heavy_group,
        "heavy_multiplier": cfg.heavy_multiplier if cfg.heavy_group is not None else 1,
        "quota_events": [
            {"tick": t, "group_id": g, "new_quota_weight": w}
            for t, g, w in quota_events
        ],
    }
    with open(f"{out_dir}/{F_CONFIG}", "w") as fh:
        json.dump(config, fh, indent=2, ensure_ascii=False)

    # 4) 抢占/重排队声明与投递记录由引擎模拟后导出，
    #    生成器仅占位写表头，保证文件存在且字段固定。
    for name, header in (
        (F_PREEMPT_DECL, PREEMPT_HEADER),
        (F_REQUEUE_DECL, REQUEUE_HEADER),
        (F_DELIVERY_EVENTS, DELIVERY_HEADER),
    ):
        with open(f"{out_dir}/{name}", "w", newline="") as fh:
            csv.writer(fh).writerow(header)
    return config


def write_preemption_decls(out_dir: str, rows: list[tuple]) -> None:
    with open(f"{out_dir}/{F_PREEMPT_DECL}", "w", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(PREEMPT_HEADER)
        writer.writerows(rows)


def write_requeue_decls(out_dir: str, rows: list[tuple]) -> None:
    with open(f"{out_dir}/{F_REQUEUE_DECL}", "w", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(REQUEUE_HEADER)
        writer.writerows(rows)


def write_delivery_events(out_dir: str, rows: list[tuple]) -> None:
    with open(f"{out_dir}/{F_DELIVERY_EVENTS}", "w", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(DELIVERY_HEADER)
        writer.writerows(rows)


def load_messages_csv(path: str):
    """供测试与核验器使用的轻量流式读取。"""
    with open(path, newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            yield {
                "message_id": row["message_id"],
                "category": CATEGORY_CODE[row["category"]],
                "group_id": int(row["group_id"]),
                "priority": int(row["priority"]),
                "arrival_tick": int(row["arrival_tick"]),
                "payload_bytes": int(row["payload_bytes"]),
            }
