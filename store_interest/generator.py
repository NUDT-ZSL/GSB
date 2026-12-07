"""固定种子合成样本生成器（完全离线、可复现）。

生成内容：
- products.json  货架商品识别记录（含主题标签、L2 归一图像特征向量、陈列位）
- positions.json 陈列位几何规则（层高、视线高度、左右邻接品类、容量上限）
- events.json    按会话切分的浏览/点击事件流（含已知主题段切换时刻与停留）
- sessions.json  会话元数据
- ground_truth.json 每个会话的计划主题段与按统一权重公式核算的真实主导主题序列
- manifest.json  配置指纹与文件校验和

同一配置 + 同一种子下，会话顺序、事件序号、时刻与停留时长完全一致。
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np

from .config import AppConfig
from .interests import compute_session_interest
from .models import SessionEvent

GENERATOR_VERSION = "1.0"

BRAND_WORDS = ["鲜丰", "优渴", "山野", "晨露", "麦香", "绿源", "喜粒", "清澄", "禾谷", "澜溪"]
FLAVOR_WORDS = [
    "柠檬", "橙味", "蜜桃", "原味", "无糖", "气泡", "醇香", "低脂",
    "鲜摘", "冷萃", "海盐", "经典", "轻甜", "浓郁", "清爽",
]
SPEC_WORDS = ["330ml", "500ml", "1L", "250g", "500g", "1kg", "6枚装", "12包", "家庭装", "便携装"]


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _dump_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=False) + "\n",
        encoding="utf-8",
    )


def _topic_layout(cfg: AppConfig) -> list[dict[str, Any]]:
    layout = cfg.generator.get("topic_layout")
    if not layout:
        raise ValueError("generator.topic_layout 不能为空")
    return layout


def _build_feature_centers(rng: np.random.Generator, topics: list[dict[str, Any]], dim: int) -> np.ndarray:
    """构造两两近似正交的主题特征中心（QR 正交化），保证主题间余弦可分。"""
    raw = rng.normal(size=(dim, len(topics)))
    q, _ = np.linalg.qr(raw)
    # reduced QR 下 q 形状为 (dim, n_topics)，每列是一个单位正交主题中心；
    # 转置为 (n_topics, dim) 以便按主题索引取中心。
    return q.T


def _product_name(rng: np.random.Generator, category: str) -> str:
    brand = str(rng.choice(BRAND_WORDS))
    descriptor = str(rng.choice(["精选", "优选", "鲜选", "家常", "招牌", "特惠", "品质", "安心"]))
    spec = str(rng.choice(SPEC_WORDS))
    return f"{brand}{category}·{descriptor}{spec}"


def generate_dataset(cfg: AppConfig, data_dir: str | Path | None = None) -> dict[str, Any]:
    """按配置生成整套样本；data_dir 给定时写入 JSON 文件并返回载荷。"""
    out_dir = Path(data_dir) if data_dir is not None else cfg.data_dir
    gen = cfg.generator
    seed = int(cfg.seed)
    rng = np.random.default_rng(seed)
    dim = int(cfg.solver.feature_dim)
    noise_strength = float(gen.get("feature_noise", 0.55))
    round_digits = int(gen.get("feature_round", 6))
    shared_strength = float(gen.get("shared_strength", 0.35))
    products_per_topic = int(gen.get("products_per_topic", 14))
    positions_per_topic = int(gen.get("positions_per_topic", 4))
    layer_heights = [float(x) for x in gen.get("layer_heights_cm", [45, 95, 150, 195])]
    capacity_extra = [int(x) for x in gen.get("capacity_extra_pattern", [1, 0, 2, 1])]
    eye_height = float(cfg.solver.eye_level_cm)
    inject_dirty = bool(gen.get("inject_dirty_records", True))

    topics = _topic_layout(cfg)
    topic_index = {t["topic_id"]: i for i, t in enumerate(topics)}
    centers = _build_feature_centers(rng, topics, dim)

    # ---------- 陈列位几何规则（按主题区线性排布，区边界形成跨区邻接） ----------
    positions: list[dict[str, Any]] = []
    position_ids_by_topic: dict[str, list[str]] = {}
    ordered_position_refs: list[dict[str, Any]] = []
    for topic in topics:
        tid = topic["topic_id"]
        code = topic.get("code", tid.replace("T_", ""))
        categories = list(topic["categories"])
        ids: list[str] = []
        for j in range(positions_per_topic):
            pid = f"POS-{code}-{j + 1:02d}"
            primary_category = categories[j % len(categories)]
            layer = layer_heights[j % len(layer_heights)]
            pos = {
                "position_id": pid,
                "store_id": cfg.store_id,
                "zone_topic": tid,
                "primary_category": primary_category,
                "layer_height_cm": layer,
                "eye_height_cm": eye_height,
                "capacity_extra": capacity_extra[j % len(capacity_extra)],
                # 左右邻接品类在全局线性排布确定后回填
                "left_category": None,
                "right_category": None,
                "adjacent_categories": [],
                "capacity_max": 0,
            }
            positions.append(pos)
            ordered_position_refs.append(pos)
            ids.append(pid)
        position_ids_by_topic[tid] = ids

    for k, pos in enumerate(ordered_position_refs):
        left = ordered_position_refs[k - 1] if k > 0 else None
        right = ordered_position_refs[k + 1] if k + 1 < len(ordered_position_refs) else None
        pos["left_category"] = left["primary_category"] if left else None
        pos["right_category"] = right["primary_category"] if right else None
        adj: list[str] = []
        if pos["left_category"]:
            adj.append(pos["left_category"])
        if pos["right_category"]:
            adj.append(pos["right_category"])
        pos["adjacent_categories"] = adj

    # ---------- 商品识别记录 ----------
    products: list[dict[str, Any]] = []
    # 每个陈列位当前登记商品计数（决定占用与容量上限）
    occupancy: dict[str, int] = {p["position_id"]: 0 for p in positions}
    for topic in topics:
        tid = topic["topic_id"]
        code = topic.get("code", tid.replace("T_", ""))
        categories = list(topic["categories"])
        pos_ids = position_ids_by_topic[tid]
        secondary_rules = topic.get("secondary_rules", {}) or {}
        for k in range(products_per_topic):
            category = categories[k % len(categories)]
            pid = f"P-{code}-{k + 1:03d}"
            target_pos = pos_ids[k % len(pos_ids)]  # 轮转登记，占用均衡
            occupancy[target_pos] += 1
            center = centers[topic_index[tid]]
            noise = rng.normal(size=dim) * (noise_strength / np.sqrt(dim))
            # 共享图像基线（所有商品共有）使跨主题余弦保持小幅正值，
            # 主题中心正交分量仍主导类内相似。
            shared = shared_strength * np.ones(dim) / np.sqrt(dim)
            vec = center + noise + shared
            vec = vec / np.linalg.norm(vec)
            tags = [tid]
            for cat_rule, extra_topics in secondary_rules.items():
                if category == cat_rule:
                    for extra in extra_topics:
                        if extra not in tags:
                            tags.append(extra)
            products.append(
                {
                    "product_id": pid,
                    "name": _product_name(rng, category),
                    "category": category,
                    "topic_tags": tags,
                    "image_feature": [round(float(x), round_digits) for x in vec],
                    "position_id": target_pos,
                    "store_id": cfg.store_id,
                }
            )

    # 容量上限 = 当前登记占用 + 配置余量；余量为 0 的位即“已满”
    for pos in positions:
        pos["capacity_max"] = int(occupancy[pos["position_id"]]) + int(pos.pop("capacity_extra"))

    load_errors_injected: list[dict[str, Any]] = []
    if inject_dirty:
        # 错误 1：商品引用不存在的陈列位
        products.append(
            {
                "product_id": "P-DIRTY-NOPS",
                "name": "识别异常商品-引用幽灵陈列位",
                "category": "未知品类",
                "topic_tags": ["T_DRINK"],
                "image_feature": [round(float(x), round_digits) for x in rng.normal(size=dim)],
                "position_id": "POS-GHOST-404",
                "store_id": cfg.store_id,
            }
        )
        load_errors_injected.append(
            {
                "expected_code": "W3001_PRODUCT_UNKNOWN_POSITION",
                "record_id": "P-DIRTY-NOPS",
                "detail": "position_id=POS-GHOST-404 在规则表中不存在",
            }
        )
        # 错误 2：同一陈列位重复登记（规则表出现两个 POS-DRINK-02），装载保留首条
        dup_source = next(p for p in positions if p["position_id"] == "POS-DRINK-02")
        dup = dict(dup_source)
        dup["capacity_max"] = 99  # 与首条冲突，用于证明保留首次登记
        positions.append(dup)
        load_errors_injected.append(
            {
                "expected_code": "W3002_POSITION_DUPLICATE_REGISTRATION",
                "record_id": "POS-DRINK-02",
                "detail": "positions.json 中 POS-DRINK-02 出现两次",
            }
        )
        # 错误 3：商品标识重复登记（保留首条）
        dup_product = next(p for p in products if p["product_id"] == "P-DRINK-003")
        products.append(dict(dup_product, name="P-DRINK-003-重复登记记录"))
        load_errors_injected.append(
            {
                "expected_code": "W3003_PRODUCT_DUPLICATE_ID",
                "record_id": "P-DRINK-003",
                "detail": "products.json 中 P-DRINK-003 出现两次",
            }
        )

    # ---------- 会话事件流（按配置的主题段生成已知切换时刻） ----------
    session_specs = gen.get("sessions", [])
    if not session_specs:
        raise ValueError("generator.sessions 至少需要一个会话配置")
    products_by_primary_topic: dict[str, list[dict[str, Any]]] = {t["topic_id"]: [] for t in topics}
    for product in products:
        if product["product_id"] == "P-DIRTY-NOPS":
            continue
        products_by_primary_topic.setdefault(product["topic_tags"][0], []).append(product)

    events: list[dict[str, Any]] = []
    session_metas: list[dict[str, Any]] = []
    ground_sessions: dict[str, Any] = {}

    for spec in session_specs:
        sid = str(spec["session_id"])
        designer = str(spec.get("designer", "未署名设计师"))
        start = datetime.fromisoformat(str(spec["start_time"]))
        session_metas.append({"session_id": sid, "designer": designer, "start_time": spec["start_time"]})

        seg_annotations: list[dict[str, Any]] = []
        planned_switch_seqs: list[int] = []
        seq = 0
        cursor = start
        for seg_index, seg in enumerate(spec["segments"]):
            tid = str(seg["topic_id"])
            count = int(seg["event_count"])
            dwell_min = float(seg.get("dwell_min", 5))
            dwell_max = float(seg.get("dwell_max", 30))
            click_prob = float(seg.get("click_prob", 0.3))
            pool = products_by_primary_topic.get(tid, [])
            if not pool:
                raise ValueError(f"会话 {sid} 段 {tid} 没有可用商品")
            chosen = rng.choice(len(pool), size=count, replace=count > len(pool))
            seg_start_seq = seq + 1
            seg_start_time = cursor.isoformat(timespec="seconds")
            for offset, choice_idx in enumerate(chosen):
                seq += 1
                product = pool[int(choice_idx)]
                gap = int(rng.integers(2, 7))
                cursor = cursor + timedelta(seconds=gap)
                is_click = rng.random() < click_prob
                dwell = int(rng.integers(int(dwell_min), int(dwell_max) + 1))
                events.append(
                    {
                        "event_id": f"EV-{sid}-{seq:03d}",
                        "session_id": sid,
                        "seq": seq,
                        "product_id": product["product_id"],
                        "event_type": "click" if is_click else "view",
                        "timestamp": cursor.isoformat(timespec="seconds"),
                        "dwell_seconds": dwell,
                    }
                )
                cursor = cursor + timedelta(seconds=dwell)
            seg_end_seq = seq
            seg_annotations.append(
                {
                    "segment_index": seg_index,
                    "topic_id": tid,
                    "start_seq": seg_start_seq,
                    "end_seq": seg_end_seq,
                    "start_time": seg_start_time,
                    "event_count": count,
                }
            )
            if seg_index > 0:
                planned_switch_seqs.append(seg_start_seq)

        # 用统一权重公式核算“真实主导主题序列”作为核对真值
        session_events = [SessionEvent(**e) for e in events if e["session_id"] == sid]
        product_objs = {
            p["product_id"]: _product_from_dict(p, dim)
            for p in products
            if p["product_id"] != "P-DIRTY-NOPS" or True
        }
        interest = compute_session_interest(session_events, product_objs, cfg.solver)
        true_sequence = [
            {
                "seq": point.seq,
                "event_id": point.event_id,
                "event_topic": point.event_topic,
                "dominant_topic": point.dominant_topic,
                "prev_dominant_topic": point.prev_dominant_topic,
                "switched": point.switched,
            }
            for point in interest.dominant_sequence
        ]
        ground_sessions[sid] = {
            "designer": designer,
            "start_time": spec["start_time"],
            "planned_segments": seg_annotations,
            "planned_switch_seqs": planned_switch_seqs,
            "dwell_max_seconds": interest.dwell_max,
            "true_switch_seqs": list(interest.switch_seqs),
            "true_dominant_sequence": true_sequence,
            "injected_errors": [e for e in load_errors_injected],
        }

    ground_truth = {
        "generator_version": GENERATOR_VERSION,
        "seed": seed,
        "store_id": cfg.store_id,
        "batch_id": cfg.batch_id,
        "formula": (
            "dwell_norm=dwell/session_max_dwell; weight=dwell_norm*click_multiplier(click); "
            "dominant@k=argmax_t sum(weight_i for i<=k and topic(product_i)=t)"
        ),
        "sessions": ground_sessions,
    }

    payloads = {
        "products.json": {"store_id": cfg.store_id, "batch_id": cfg.batch_id, "products": products},
        "positions.json": {"store_id": cfg.store_id, "batch_id": cfg.batch_id, "positions": positions},
        "events.json": {"store_id": cfg.store_id, "batch_id": cfg.batch_id, "events": events},
        "sessions.json": {"store_id": cfg.store_id, "batch_id": cfg.batch_id, "sessions": session_metas},
        "ground_truth.json": ground_truth,
    }

    if out_dir is not None:
        out_dir.mkdir(parents=True, exist_ok=True)
        for filename, payload in payloads.items():
            _dump_json(out_dir / filename, payload)
        files_meta = {name: _sha256_file(out_dir / name) for name in payloads}
        manifest = {
            "generator_version": GENERATOR_VERSION,
            "seed": seed,
            "store_id": cfg.store_id,
            "batch_id": cfg.batch_id,
            "config_hash": cfg.config_hash,
            "files_sha256": files_meta,
            "injected_errors": load_errors_injected,
        }
        _dump_json(out_dir / "manifest.json", manifest)
        payloads["manifest.json"] = manifest

    return payloads


def _product_from_dict(record: dict[str, Any], dim: int):
    from .models import Product

    vec = np.asarray(record["image_feature"], dtype=float)
    if vec.shape[0] != dim:
        padded = np.zeros(dim)
        padded[: min(dim, vec.shape[0])] = vec[: min(dim, vec.shape[0])]
        vec = padded
    norm = np.linalg.norm(vec)
    if norm > 0:
        vec = vec / norm
    return Product(
        product_id=record["product_id"],
        name=record["name"],
        category=record["category"],
        topic_tags=list(record["topic_tags"]),
        feature=vec,
        position_id=record["position_id"],
    )


def append_session_events(
    data_dir: str | Path,
    session_id: str,
    topic_id: str,
    count: int,
    *,
    seed: int,
    event_type_mix: tuple[float, float] = (0.5, 0.5),
    dwell_range: tuple[int, int] = (30, 90),
) -> list[dict[str, Any]]:
    """向已生成样本的指定会话追加确定性新事件（用于快照版本演进验证）。

    使用由种子与会话标识派生的独立随机流，保证追加内容可复现。
    """
    data_path = Path(data_dir)
    events_path = data_path / "events.json"
    products_path = data_path / "products.json"
    events_payload = json.loads(events_path.read_text(encoding="utf-8"))
    products_payload = json.loads(products_path.read_text(encoding="utf-8"))
    events = events_payload["events"]
    products = products_payload["products"]

    sid_events = [e for e in events if e["session_id"] == session_id]
    if not sid_events:
        raise ValueError(f"会话 {session_id} 不存在，无法追加事件")
    max_seq = max(int(e["seq"]) for e in sid_events)
    last_time = max(datetime.fromisoformat(e["timestamp"]) for e in sid_events)

    pool = [
        p
        for p in products
        if p.get("product_id") != "P-DIRTY-NOPS" and p["topic_tags"][0] == topic_id
    ]
    if not pool:
        raise ValueError(f"主题 {topic_id} 下没有主主题商品")

    salt = (
        sum(ord(ch) for ch in session_id)
        + sum(ord(ch) for ch in topic_id) * 1009
    )
    rng = np.random.default_rng(int(seed) + 100003 + salt)
    cursor = last_time
    appended: list[dict[str, Any]] = []
    for offset in range(count):
        max_seq += 1
        product = pool[int(rng.integers(0, len(pool)))]
        gap = int(rng.integers(2, 7))
        cursor = cursor + timedelta(seconds=gap)
        is_click = rng.random() < event_type_mix[0]
        dwell = int(rng.integers(dwell_range[0], dwell_range[1] + 1))
        event = {
            "event_id": f"EV-{session_id}-{max_seq:03d}",
            "session_id": session_id,
            "seq": max_seq,
            "product_id": product["product_id"],
            "event_type": "click" if is_click else "view",
            "timestamp": cursor.isoformat(timespec="seconds"),
            "dwell_seconds": dwell,
        }
        events.append(event)
        appended.append(event)
        cursor = cursor + timedelta(seconds=dwell)

    _dump_json(events_path, events_payload)
    return appended
