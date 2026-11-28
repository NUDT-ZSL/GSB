"""Deterministic sample files for gems, settings, circles, and orders."""

import json
import os

from .domain import compute_valuation
from .rng import SplitMix64
from .util import clamp, money, payload_hash, round_half_up

CLARITIES = ["IF", "VVS1", "VVS2", "VS1", "VS2", "SI1", "SI2"]
COLORS = ["D", "E", "F", "G", "H", "I", "J"]
STONES = ["sapphire", "ruby", "emerald", "spinel", "tourmaline", "topaz"]
CIRCLE_NAMES = [
    "旧城收藏家圈",
    "河岸精品店圈",
    "拍卖行鉴藏圈",
    "新贵礼赠圈",
    "世家传承圈",
    "独立设计师圈",
    "剧院名流圈",
    "海外买手圈",
]


def default_settings():
    return [
        {
            "setting_id": "SET-PRONG",
            "name": "爪镶",
            "target_facet_angle_deg": 42.0,
            "angle_tolerance_deg": 1.2,
            "correction_capacity_deg": 2.0,
            "max_faces": 72,
            "carat_min": 0.3,
            "carat_max": 2.2,
            "base_craft_cents": 9200,
            "defect_penalty_cents": 2600,
            "correction_penalty_cents": 600,
            "success_correction_rule": (
                "angle_excess <= correction_capacity_deg => align gap to 0"
            ),
            "defect_rules": [
                "ANGLE_TOLERANCE_EXCEEDED: correctable only within capacity",
                "FACET_CAPACITY_EXCEEDED: non-correctable",
                "CARAT_RANGE_VIOLATION: non-correctable",
            ],
        },
        {
            "setting_id": "SET-BEZEL",
            "name": "包镶",
            "target_facet_angle_deg": 38.0,
            "angle_tolerance_deg": 1.5,
            "correction_capacity_deg": 1.0,
            "max_faces": 48,
            "carat_min": 0.5,
            "carat_max": 3.0,
            "base_craft_cents": 7200,
            "defect_penalty_cents": 2200,
            "correction_penalty_cents": 500,
            "success_correction_rule": (
                "angle_excess <= correction_capacity_deg => align gap to 0"
            ),
            "defect_rules": [
                "ANGLE_TOLERANCE_EXCEEDED: correctable only within capacity",
                "FACET_CAPACITY_EXCEEDED: non-correctable",
                "CARAT_RANGE_VIOLATION: non-correctable",
            ],
        },
        {
            "setting_id": "SET-CHANNEL",
            "name": "轨道镶",
            "target_facet_angle_deg": 45.0,
            "angle_tolerance_deg": 0.8,
            "correction_capacity_deg": 2.5,
            "max_faces": 80,
            "carat_min": 0.2,
            "carat_max": 1.5,
            "base_craft_cents": 8300,
            "defect_penalty_cents": 2400,
            "correction_penalty_cents": 700,
            "success_correction_rule": (
                "angle_excess <= correction_capacity_deg => align gap to 0"
            ),
            "defect_rules": [
                "ANGLE_TOLERANCE_EXCEEDED: correctable only within capacity",
                "FACET_CAPACITY_EXCEEDED: non-correctable",
                "CARAT_RANGE_VIOLATION: non-correctable",
            ],
        },
    ]


def default_tiers():
    return [
        {
            "tier_id": "cold",
            "label": "冷淡",
            "min_reputation": 0.0,
            "max_reputation": 25.0,
            "quote_cap_ratio_ppm": 700000,
            "seller_floor_ratio_ppm": 580000,
            "max_counter_rounds": 1,
        },
        {
            "tier_id": "cautious",
            "label": "审慎",
            "min_reputation": 25.0,
            "max_reputation": 50.0,
            "quote_cap_ratio_ppm": 820000,
            "seller_floor_ratio_ppm": 660000,
            "max_counter_rounds": 2,
        },
        {
            "tier_id": "trusted",
            "label": "信任",
            "min_reputation": 50.0,
            "max_reputation": 75.0,
            "quote_cap_ratio_ppm": 900000,
            "seller_floor_ratio_ppm": 720000,
            "max_counter_rounds": 3,
        },
        {
            "tier_id": "patron",
            "label": "赞助",
            "min_reputation": 75.0,
            "max_reputation": 100.0,
            "quote_cap_ratio_ppm": 1000000,
            "seller_floor_ratio_ppm": 780000,
            "max_counter_rounds": 4,
        },
    ]


def _build_circles(rng, count):
    circles = []
    for index in range(count):
        name = (
            CIRCLE_NAMES[index]
            if index < len(CIRCLE_NAMES)
            else f"新兴圈层-{index + 1:02d}"
        )
        circles.append(
            {
                "circle_id": f"C-{index:02d}",
                "name": name,
                "initial_reputation": round(rng.uniform(42.0, 72.0), 6),
                "initial_trust": round(rng.uniform(0.52, 0.82), 6),
                "valuation_bias_ppm": rng.randint(-120000, 180000),
                "note": "圈层审美偏好与初始信任度进入估值解释。",
            }
        )
    return circles


def _build_edges(rng, circles):
    count = len(circles)
    edges = []
    used = set()

    def add(source_index, target_index, low, high, reason):
        source = circles[source_index]["circle_id"]
        target = circles[target_index]["circle_id"]
        if source == target or (source, target) in used:
            return
        used.add((source, target))
        edges.append(
            {
                "from_circle_id": source,
                "to_circle_id": target,
                "weight": round(rng.uniform(low, high), 6),
                "basis": reason,
            }
        )

    if count == 1:
        add(0, 0, 0.0, 0.0, "single-circle sample: no cross-circle edge")
    else:
        for index in range(count):
            add(index, (index + 1) % count, 0.28, 0.42, "相邻圈层的日常口碑影响")
            add(index, (index - 1) % count, 0.08, 0.16, "反向回访与二次传播")
            if count > 2:
                add(index, (index + 2) % count, 0.12, 0.22, "共同客户带来的跨圈影响")
            if count > 3:
                add(index, (index + 3) % count, 0.06, 0.12, "拍卖与买手网络的弱连接")

    outgoing = {}
    for edge in edges:
        outgoing.setdefault(edge["from_circle_id"], 0.0)
        outgoing[edge["from_circle_id"]] += float(edge["weight"])
    for edge in edges:
        total = outgoing.get(edge["from_circle_id"], 0.0)
        if total > 0.82:
            edge["weight"] = round(edge["weight"] * 0.82 / total, 6)
    return edges


def generate_sample(seed, gem_count=12, circle_count=5, order_count=8):
    """Generate a fixed-seed payload covering gems, settings, graph, and orders."""
    rng = SplitMix64(int(seed))
    gem_count = max(1, int(gem_count))
    circle_count = max(1, int(circle_count))
    order_count = max(1, int(order_count))
    settings = default_settings()
    gems = []
    for index in range(gem_count):
        setting = settings[index % len(settings)]
        angle = clamp(
            float(setting["target_facet_angle_deg"]) + rng.uniform(-3.2, 3.2),
            20.0,
            65.0,
        )
        gems.append(
            {
                "gem_id": f"G-{index + 1:03d}",
                "label": f"{rng.choice(STONES).title()} #{index + 1:03d}",
                "stone_type": rng.choice(STONES),
                "cut_faces": rng.choice([16, 24, 32, 40, 48, 56, 64, 72, 80, 88, 96]),
                "facet_angle_deg": round(angle, 4),
                "clarity": rng.choice(CLARITIES),
                "color": rng.choice(COLORS),
                "carat": round(rng.uniform(0.35, 3.25), 4),
            }
        )

    circles = _build_circles(rng, circle_count)
    edges = _build_edges(rng, circles)
    tiers = default_tiers()
    settings_by_id = {setting["setting_id"]: setting for setting in settings}
    gems_by_id = {gem["gem_id"]: gem for gem in gems}

    orders = []
    for index in range(order_count):
        gem = gems[index % len(gems)]
        setting = settings[(index + index // max(1, len(settings))) % len(settings)]
        repair = index % 3 == 0 or index % 5 == 0
        reference_valuation = compute_valuation(
            gem,
            setting,
            abs(
                float(gem["facet_angle_deg"])
                - float(setting["target_facet_angle_deg"])
            ),
            [],
            True,
            correction_cost_cents=0,
        )
        base = reference_valuation["total_cents"]
        pattern = index % 4
        if pattern == 0:
            commands = [
                {"seq": 1, "action": "offer", "amount_cents": round_half_up(base * 0.72)},
                {"seq": 2, "action": "accept"},
            ]
        elif pattern == 1:
            commands = [
                {"seq": 1, "action": "offer", "amount_cents": round_half_up(base * 1.08)},
                {
                    "seq": 2,
                    "action": "concede",
                    "amount_cents": round_half_up(base * 0.84),
                },
                {"seq": 3, "action": "accept"},
            ]
        elif pattern == 2:
            commands = [
                {"seq": 1, "action": "offer", "amount_cents": round_half_up(base * 0.94)}
            ]
        else:
            commands = [
                {"seq": 1, "action": "offer", "amount_cents": round_half_up(base * 1.34)},
                {"seq": 2, "action": "reject"},
            ]
        orders.append(
            {
                "order_id": f"ORD-{index + 1:04d}",
                    "work_id": f"WORK-{index + 1:04d}",
                "sequence": index + 1,
                "customer_circle_id": circles[index % len(circles)]["circle_id"],
                "gem_id": gem["gem_id"],
                "setting_id": setting["setting_id"],
                "repair": repair,
                "negotiation": commands,
                "note": f"样本订单 {index + 1}，报价基准约 {money(base)} USD。",
            }
        )

    payload = {
        "schema_version": 1,
        "seed": int(seed),
        "generator": "SplitMix64",
        "gems": gems,
        "settings": settings,
        "circles": circles,
        "edges": edges,
        "reputation_tiers": tiers,
        "orders": orders,
        "simulation": {
            "decay": 0.65,
            "max_rounds": 64,
            "tolerance": 1e-9,
            "trust_learning_rate": 0.03,
            "trust_min": 0.05,
            "trust_max": 0.95,
            "impulse_clamp": 12.0,
            "schema_version": 1,
        },
        "settings_by_id": sorted(settings_by_id),
        "gems_by_id": sorted(gems_by_id),
    }
    return payload


def generate_scale_family_sample(seed, circle_count, orders_per_circle):
    """Build a scale family with a strictly comparable, no-inbound C-00 root.

    Each size shares C-00's initial state, outgoing edges, order instructions,
    target order count, and delivery impulses. Only forward edges are used, so
    C-00 receives no state from the added circles and its trajectory is exactly
    comparable across sizes.
    """
    circle_count = max(2, int(circle_count))
    orders_per_circle = max(1, int(orders_per_circle))
    rng = SplitMix64(int(seed))
    settings = default_settings()
    gems = []
    for index in range(12):
        setting = settings[index % len(settings)]
        angle = clamp(
            float(setting["target_facet_angle_deg"]) + rng.uniform(-3.0, 3.0),
            20.0,
            65.0,
        )
        gems.append(
            {
                "gem_id": f"SG-{index + 1:03d}",
                "label": f"Scale {rng.choice(STONES).title()} #{index + 1:03d}",
                "stone_type": rng.choice(STONES),
                "cut_faces": rng.choice([24, 32, 40, 48, 56, 64, 72, 80]),
                "facet_angle_deg": round(angle, 4),
                "clarity": CLARITIES[index % len(CLARITIES)],
                "color": COLORS[(index * 3) % len(COLORS)],
                "carat": round(0.6 + (index % 10) * 0.18, 4),
            }
        )

    circles = []
    for index in range(circle_count):
        if index == 0:
            reputation = 52.0
            trust = 0.65
            bias = 40000
        else:
            reputation = 46.0 + float((index * 7) % 20)
            trust = round(0.54 + ((index * 3) % 15) / 100.0, 6)
            bias = -90000 + ((index * 37000) % 250000)
        circles.append(
            {
                "circle_id": f"C-{index:02d}",
                "name": (
                    CIRCLE_NAMES[index]
                    if index < len(CIRCLE_NAMES)
                    else f"规模圈层-{index + 1:02d}"
                ),
                "initial_reputation": reputation,
                "initial_trust": trust,
                "valuation_bias_ppm": bias,
                "note": "规模基准；边只向前，C-00 无入边。",
            }
        )

    edges = []
    for index in range(circle_count - 1):
        edges.append(
            {
                "from_circle_id": f"C-{index:02d}",
                "to_circle_id": f"C-{index + 1:02d}",
                "weight": 0.35,
                "basis": "规模族前向相邻传播",
            }
        )
        if index + 2 < circle_count:
            edges.append(
                {
                    "from_circle_id": f"C-{index:02d}",
                    "to_circle_id": f"C-{index + 2:02d}",
                    "weight": 0.15,
                    "basis": "规模族前向跨圈传播",
                }
            )

    orders = []
    sequence = 0
    for ordinal in range(orders_per_circle):
        for circle_index in range(circle_count):
            sequence += 1
            gem = gems[(ordinal * 3 + circle_index * 2) % len(gems)]
            setting = settings[(ordinal + circle_index) % len(settings)]
            repair = (ordinal + circle_index) % 3 == 0
            reference_valuation = compute_valuation(
                gem,
                setting,
                abs(
                    float(gem["facet_angle_deg"])
                    - float(setting["target_facet_angle_deg"])
                ),
                [],
                True,
                correction_cost_cents=0,
            )
            base = reference_valuation["total_cents"]
            commands = [
                {
                    "seq": 1,
                    "action": "offer",
                    "amount_cents": round_half_up(base * (0.78 + 0.04 * (ordinal % 3))),
                },
                {"seq": 2, "action": "accept"},
            ]
            orders.append(
                {
                    "order_id": f"S-C{circle_index:02d}-{ordinal + 1:04d}",
                    "work_id": f"SW-C{circle_index:02d}-{ordinal + 1:04d}",
                    "sequence": sequence,
                    "customer_circle_id": f"C-{circle_index:02d}",
                    "gem_id": gem["gem_id"],
                    "setting_id": setting["setting_id"],
                    "repair": repair,
                    "negotiation": commands,
                    "note": "规模族订单",
                }
            )

    return {
        "schema_version": 1,
        "seed": int(seed),
        "generator": "SplitMix64-scale-family",
        "gems": gems,
        "settings": settings,
        "circles": circles,
        "edges": edges,
        "reputation_tiers": default_tiers(),
        "orders": orders,
        "simulation": {
            "decay": 0.65,
            "max_rounds": 96,
            "tolerance": 1e-9,
            "trust_learning_rate": 0.03,
            "trust_min": 0.05,
            "trust_max": 0.95,
            "impulse_clamp": 12.0,
            "schema_version": 1,
        },
    }


def _write_json(path, value):
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2, sort_keys=False)
        handle.write("\n")


def write_sample_files(payload, data_dir):
    os.makedirs(data_dir, exist_ok=True)
    files = {
        "gems": os.path.join(data_dir, "gems.json"),
        "settings": os.path.join(data_dir, "settings.json"),
        "circles": os.path.join(data_dir, "circles.json"),
        "orders": os.path.join(data_dir, "orders.json"),
        "sample": os.path.join(data_dir, "sample.json"),
    }
    _write_json(
        files["gems"],
        {"seed": payload["seed"], "count": len(payload["gems"]), "gems": payload["gems"]},
    )
    _write_json(files["settings"], {"settings": payload["settings"]})
    _write_json(
        files["circles"],
        {
            "circles": payload["circles"],
            "edges": payload["edges"],
            "reputation_tiers": payload["reputation_tiers"],
            "simulation": payload["simulation"],
        },
    )
    _write_json(
        files["orders"],
        {"seed": payload["seed"], "orders": payload["orders"]},
    )
    _write_json(files["sample"], payload)
    manifest = {
        "seed": payload["seed"],
        "payload_hash": payload_hash(payload),
        "files": files,
        "counts": {
            "gems": len(payload["gems"]),
            "settings": len(payload["settings"]),
            "circles": len(payload["circles"]),
            "edges": len(payload["edges"]),
            "orders": len(payload["orders"]),
        },
    }
    _write_json(os.path.join(data_dir, "manifest.json"), manifest)
    return files
