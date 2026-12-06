"""货架陈列联合排序内核共享库（仅依赖 NumPy 与 Python 标准库）。

模块覆盖：
  * 固定种子货架曝光样本生成（含已知高曝光低转化坑位植入）
  * 基于训练样本固定分位点的分桶配置与确定性特征矩阵
  * 点击 / 转化两路 logistic 概率模型（转化仅使用已观测点击样本）
  * PAVA 保序回归校准 + 稀疏分桶相邻回退
  * AUC / ECE / 分组 NDCG 等指标
  * 坑位核对、翻转清单、下滑归因
  * 轮次快照原子整体替换与跨轮对照
"""
from __future__ import annotations

import csv
import hashlib
import json
import math
import os
from pathlib import Path
from typing import Any, Iterable

import numpy as np

KERNEL_VERSION = "1.0.0"
SEED_DEFAULT = 20261207

# 饮料货架品类（同品类邻接视为直接替代分流）
CATEGORIES = ["tea", "coffee", "water", "juice", "soda", "energy", "dairy"]

# 四个陈列层高（cm）与语义分层带（边界用于 layer_id / 视线高度判定）
LAYER_SPECS = [
    ("bottom", 25.0, 50.0),
    ("lower", 72.0, 100.0),
    ("eye", 126.0, 140.0),
    ("top", 168.0, 999.0),
]
EYE_RANGE_CM = (100.0, 140.0)
N_BAYS = 14
END_CATEGORY = "__END__"
UNK_TOKEN = "__UNK__"

# 各层曝光量先验区间（次/历史周期）
LAYER_EXPOSURE_RANGE = {
    "bottom": (500, 1500),
    "lower": (1200, 2600),
    "eye": (2400, 4200),
    "top": (500, 1300),
}

# 植入的高曝光低转化坑位结构（r1 基线布局）
# mechanism: adjacency_dilution = 同类邻接替代分流；layer_height = 视线层高不利
PIT_DEFS = [
    {
        "pit_id": "PIT-D1",
        "mechanism": "adjacency_dilution",
        "product_id": "P-TEA-01",
        "slot_id": "L2-B02",
        "pair_slot_id": "L0-B02",
        "exposure_volume": 10200.0,
        "note": "视线高度层茶叶排面，左右邻位均为同类茶叶，替代分流",
    },
    {
        "pit_id": "PIT-D2",
        "mechanism": "adjacency_dilution",
        "product_id": "P-COFFEE-01",
        "slot_id": "L2-B05",
        "pair_slot_id": "L0-B05",
        "exposure_volume": 9600.0,
        "note": "视线高度层咖啡排面，左右邻位均为同类咖啡，替代分流",
    },
    {
        "pit_id": "PIT-D3",
        "mechanism": "adjacency_dilution",
        "product_id": "P-SODA-01",
        "slot_id": "L2-B08",
        "pair_slot_id": "L0-B08",
        "exposure_volume": 10800.0,
        "note": "视线高度层苏打排面，左右邻位均为同类苏打，替代分流",
    },
    {
        "pit_id": "PIT-L1",
        "mechanism": "layer_height",
        "product_id": "P-WATER-01",
        "slot_id": "L2-B00",
        "pair_slot_id": "L0-B00",
        "exposure_volume": 9400.0,
        "note": "视线高度层矿泉水排面，底层同品排面转化更好",
    },
    {
        "pit_id": "PIT-L2",
        "mechanism": "layer_height",
        "product_id": "P-JUICE-01",
        "slot_id": "L2-B10",
        "pair_slot_id": "L0-B10",
        "exposure_volume": 9900.0,
        "note": "视线高度层果汁排面，底层同品排面转化更好",
    },
    {
        "pit_id": "PIT-L3",
        "mechanism": "layer_height",
        "product_id": "P-DAIRY-01",
        "slot_id": "L2-B12",
        "pair_slot_id": "L0-B12",
        "exposure_volume": 9100.0,
        "note": "视线高度层乳饮排面，底层同品排面转化更好",
    },
]

# r1 视线层（L2）14 个 bay 的商品布局
EYE_LAYOUT = {
    "L2-B00": "P-WATER-01",
    "L2-B01": "P-TEA-02",
    "L2-B02": "P-TEA-01",
    "L2-B03": "P-TEA-03",
    "L2-B04": "P-COFFEE-02",
    "L2-B05": "P-COFFEE-01",
    "L2-B06": "P-COFFEE-03",
    "L2-B07": "P-SODA-02",
    "L2-B08": "P-SODA-01",
    "L2-B09": "P-SODA-03",
    "L2-B10": "P-JUICE-01",
    "L2-B11": "P-ENERGY-01",
    "L2-B12": "P-DAIRY-01",
    "L2-B13": "P-WATER-02",
}

# 底层（L0）完整布局：6 个植入坑位商品在底层拥有同品对照排面，
# 且整行左右邻接均为跨品类，形成“同品、低曝光、无稀释、层高有利”的干净对照。
BOTTOM_LAYOUT = {
    "L0-B00": "P-WATER-01",
    "L0-B01": "P-COFFEE-02",
    "L0-B02": "P-TEA-01",
    "L0-B03": "P-JUICE-02",
    "L0-B04": "P-SODA-02",
    "L0-B05": "P-COFFEE-01",
    "L0-B06": "P-TEA-02",
    "L0-B07": "P-WATER-02",
    "L0-B08": "P-SODA-01",
    "L0-B09": "P-ENERGY-02",
    "L0-B10": "P-JUICE-01",
    "L0-B11": "P-COFFEE-03",
    "L0-B12": "P-DAIRY-01",
    "L0-B13": "P-WATER-03",
}

# 植入坑位商品的图文属性被强制为高吸引力（点击数据漂亮）
FORCE_PRODUCT_ATTRS = {
    "P-TEA-01": (93.0, 88.0, 6.5),
    "P-COFFEE-01": (91.0, 90.0, 8.8),
    "P-SODA-01": (95.0, 86.0, 5.5),
    "P-WATER-01": (89.0, 84.0, 4.2),
    "P-JUICE-01": (92.0, 87.0, 7.5),
    "P-DAIRY-01": (90.0, 85.0, 9.9),
}

SAMPLE_FIELDS = [
    "sample_id", "seed", "round", "split", "face_key", "slot_id", "product_id",
    "category", "image_quality", "text_appeal", "price", "exposure_volume",
    "layer_id", "height_cm", "eye_level", "left_category", "right_category",
    "clicked", "conv_observed", "converted",
]


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------
def sha256_file(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write_json(path: str | Path, obj: Any) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=False) + "\n",
        encoding="utf-8",
    )


def read_json(path: str | Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def round_seed(seed: int, round_id: str) -> int:
    """把轮次标识混入种子，保证不同轮次流不同、同轮次重跑完全一致。"""
    digest = hashlib.sha256(f"{seed}|{round_id}".encode("utf-8")).hexdigest()
    return int(digest[:16], 16)


def make_rng(seed: int, round_id: str | None = None) -> np.random.Generator:
    if round_id is None:
        return np.random.default_rng(seed)
    seq = np.random.SeedSequence([int(seed), round_seed(seed, round_id) % (2**32)])
    return np.random.default_rng(seq)


def sigmoid(z: np.ndarray | float) -> np.ndarray | float:
    z = np.asarray(z, dtype=np.float64)
    out = np.empty_like(z, dtype=np.float64)
    pos = z >= 0
    out[pos] = 1.0 / (1.0 + np.exp(-z[pos]))
    ez = np.exp(z[~pos])
    out[~pos] = ez / (1.0 + ez)
    return out


def quantile_edges(values: np.ndarray, quantiles: list[float]) -> list[float]:
    values = np.asarray(values, dtype=np.float64)
    return [float(np.quantile(values, q, method="linear")) for q in quantiles]


def assign_bin(value: float, edges: list[float]) -> int:
    """按配置边界分桶：bin id 0..len(edges)，边界值归入较高桶。"""
    return int(np.searchsorted(np.asarray(edges, dtype=np.float64), float(value), side="right"))


def layer_id_for_height(height_cm: float, bands: list[dict[str, Any]] | None = None) -> str:
    bands = bands or [{"layer_id": lid, "max_height_cm": mx} for lid, _h, mx in LAYER_SPECS]
    for band in bands:
        if height_cm <= float(band["max_height_cm"]) + 1e-9:
            return str(band["layer_id"])
    return bands[-1]["layer_id"]


def is_eye_level(height_cm: float, eye_range: tuple[float, float] | list[float] | None = None) -> int:
    lo, hi = eye_range or EYE_RANGE_CM
    return int(lo - 1e-9 <= height_cm <= hi + 1e-9)


def slot_parts(slot_id: str) -> tuple[int, int]:
    layer_part, bay_part = slot_id.split("-")
    return int(layer_part[1:]), int(bay_part[1:])


def neighbor_slot_id(slot_id: str, side: int) -> str | None:
    """side=-1 左邻（bay-1），side=+1 右邻（bay+1）；货架边界返回 None。"""
    li, bi = slot_parts(slot_id)
    nb = bi + side
    if nb < 0 or nb >= N_BAYS:
        return None
    return f"L{li}-B{nb:02d}"


# ---------------------------------------------------------------------------
# 样本生成
# ---------------------------------------------------------------------------
def _build_products(rng: np.random.Generator) -> dict[str, dict[str, Any]]:
    products: dict[str, dict[str, Any]] = {}
    for ci, cat in enumerate(CATEGORIES):
        for k in range(1, 6):
            pid = f"P-{cat.upper()}-{k:02d}"
            img = float(np.clip(rng.normal(62.0 + (ci % 3) * 4.0, 9.0), 25.0, 98.0))
            txt = float(np.clip(rng.normal(60.0 + (ci % 2) * 5.0, 10.0), 25.0, 97.0))
            price = float(np.clip(rng.uniform(3.5, 14.5), 2.5, 19.9))
            products[pid] = {
                "product_id": pid,
                "category": cat,
                "image_quality": round(img, 2),
                "text_appeal": round(txt, 2),
                "price": round(price, 2),
                "cat_click_effect": float(rng.normal(0.0, 0.12)),
                "cat_conv_effect": float(rng.normal(0.0, 0.12)),
            }
    for pid, (img, txt, price) in FORCE_PRODUCT_ATTRS.items():
        products[pid]["image_quality"] = img
        products[pid]["text_appeal"] = txt
        products[pid]["price"] = price
    return products


def _build_slot_meta() -> dict[str, dict[str, Any]]:
    meta: dict[str, dict[str, Any]] = {}
    for li, (lid, height, _mx) in enumerate(LAYER_SPECS):
        for bi in range(N_BAYS):
            sid = f"L{li}-B{bi:02d}"
            # 同层不同 bay 的层高有确定性小幅差异（货架层板可微调），
            # 使层高分桶边界来自训练样本分位点时不出现退化重复边界
            jitter = round(2.5 * math.sin(li * 2.1 + bi * 1.3), 1)
            height_cm = round(float(height) + jitter, 1)
            meta[sid] = {
                "slot_id": sid,
                "layer_index": li,
                "layer_id": lid,
                "bay": bi,
                "height_cm": height_cm,
                "eye_level": is_eye_level(height_cm),
            }
    return meta


def _build_layout(
    products: dict[str, dict[str, Any]],
    adjustment: dict[str, Any] | None,
    rng: np.random.Generator,
) -> tuple[dict[str, str], dict[str, dict[str, Any]], list[dict[str, Any]]]:
    slot_meta = _build_slot_meta()
    assignment: dict[str, str] = {}
    assignment.update(EYE_LAYOUT)
    assignment.update(BOTTOM_LAYOUT)

    # 其余槽位用固定种子随机铺货（允许同品多排面）
    fixed_slots = set(assignment)
    product_ids = sorted(products.keys())
    fill_slots = [s for s in sorted(slot_meta) if s not in fixed_slots]
    fills = rng.choice(np.array(product_ids), size=len(fill_slots), replace=True)
    for sid, pid in zip(fill_slots, fills):
        assignment[sid] = str(pid)

    adjusted = False
    if adjustment:
        reassign = adjustment.get("slot_reassign", {})
        for sid, pid in reassign.items():
            if sid not in slot_meta:
                raise ValueError(f"调整方案引用了未知陈列位: {sid}")
            if pid not in products:
                raise ValueError(f"调整方案引用了未知商品: {pid}")
            assignment[sid] = pid
        adjusted = bool(reassign)

    def cat_of(sid: str | None) -> str:
        if sid is None:
            return END_CATEGORY
        return products[assignment[sid]]["category"]

    pit_records: list[dict[str, Any]] = []
    for defn in PIT_DEFS:
        sid = defn["slot_id"]
        ls = neighbor_slot_id(sid, -1)
        rs = neighbor_slot_id(sid, +1)
        rec = dict(defn)
        rec["face_key"] = f"{sid}|{defn['product_id']}"
        rec["baseline_face_key"] = rec["face_key"]
        rec["layer_id"] = slot_meta[sid]["layer_id"]
        rec["height_cm"] = slot_meta[sid]["height_cm"]
        rec["eye_level"] = slot_meta[sid]["eye_level"]
        rec["left_slot_id"] = ls
        rec["left_category"] = cat_of(ls)
        rec["left_product_id"] = assignment.get(ls) if ls else None
        rec["right_slot_id"] = rs
        rec["right_category"] = cat_of(rs)
        rec["right_product_id"] = assignment.get(rs) if rs else None
        prod_cat = products[defn["product_id"]]["category"]
        rec["same_category_neighbors"] = int(
            (rec["left_category"] == prod_cat) + (rec["right_category"] == prod_cat)
        )
        pair = defn["pair_slot_id"]
        rec["pair_face_key"] = f"{pair}|{defn['product_id']}"
        rec["pair_layer_id"] = slot_meta[pair]["layer_id"]
        rec["pair_height_cm"] = slot_meta[pair]["height_cm"]
        rec["adjustment_applied"] = adjusted
        pit_records.append(rec)
    return assignment, slot_meta, pit_records


def generate_round(
    seed: int,
    round_id: str,
    n_samples: int = 26000,
    quantiles: list[float] | None = None,
    adjustment: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any], dict[str, Any]]:
    """生成一轮曝光样本，返回 (行记录, 分桶配置, 坑位计划)。

    世界结构（商品属性、基础铺货、曝光量、槽位噪声）只由 seed 决定，
    因此同一 seed 的不同轮次（如 r1 基线 / r2 调整排面）共享同一货架世界，
    轮次差异只来自排面调整方案与新一轮观测标签，便于跨轮归因对照。
    """
    quantiles = quantiles or [0.2, 0.4, 0.6, 0.8]
    world_rng = np.random.default_rng(int(seed))
    row_rng = make_rng(seed, round_id)
    products = _build_products(world_rng)
    assignment, slot_meta, pit_records = _build_layout(products, adjustment, world_rng)

    exposure: dict[str, float] = {}
    for sid, meta in slot_meta.items():
        lo, hi = LAYER_EXPOSURE_RANGE[meta["layer_id"]]
        exposure[sid] = float(world_rng.integers(lo, hi + 1))
    for pit in pit_records:
        exposure[pit["slot_id"]] = float(pit["exposure_volume"])
        pair = pit["pair_slot_id"]
        exposure[pair] = float(world_rng.integers(220, 521))
    if adjustment and adjustment.get("exposure_override"):
        for sid, val in adjustment["exposure_override"].items():
            exposure[sid] = float(val)

    # 每个槽位先保底数行，再按曝光量权重分配剩余行，保证低曝光底层对照排面也有足够样本
    slot_ids = sorted(slot_meta.keys())
    weights = np.array([exposure[s] for s in slot_ids], dtype=np.float64)
    base_rows = 80
    extra = max(0, n_samples - base_rows * len(slot_ids))
    raw_alloc = extra * weights / weights.sum()
    alloc = np.floor(raw_alloc).astype(int) + base_rows
    remainder = int(n_samples - alloc.sum())
    if remainder > 0:
        frac_order = np.argsort(-(raw_alloc - np.floor(raw_alloc)), kind="stable")
        for j in frac_order[:remainder]:
            alloc[int(j)] += 1
    elif remainder < 0:
        order = np.argsort(raw_alloc - np.floor(raw_alloc), kind="stable")
        for j in order[: (-remainder)]:
            if alloc[int(j)] > base_rows:
                alloc[int(j)] -= 1

    face_noise = {sid: float(world_rng.normal(0.0, 0.15)) for sid in slot_ids}
    rows: list[dict[str, Any]] = []
    sample_seq = 0
    for si, sid in enumerate(slot_ids):
        meta = slot_meta[sid]
        pid = assignment[sid]
        prod = products[pid]
        ls = neighbor_slot_id(sid, -1)
        rs = neighbor_slot_id(sid, +1)
        left_cat = products[assignment[ls]]["category"] if ls else END_CATEGORY
        right_cat = products[assignment[rs]]["category"] if rs else END_CATEGORY
        same_left = int(prod["category"] == left_cat)
        same_right = int(prod["category"] == right_cat)
        same_count = same_left + same_right
        for _ in range(int(alloc[si])):
            sample_seq += 1
            img_z = (prod["image_quality"] - 60.0) / 18.0
            txt_z = (prod["text_appeal"] - 60.0) / 18.0
            price_z = (prod["price"] - 8.0) / 3.0
            height_z = (meta["height_cm"] - 100.0) / 45.0
            exp_prom = (math.log(exposure[sid]) - math.log(800.0)) / (
                math.log(11200.0) - math.log(800.0)
            )
            exp_prom = min(1.0, max(0.0, exp_prom))

            # 点击侧：图文吸引力 + 视线层 + 曝光位势 + 品类效应
            eta_click = (
                -2.40
                + 0.55 * img_z
                + 0.35 * txt_z
                + 0.25 * height_z
                + 0.50 * exp_prom
                + 0.25 * meta["eye_level"]
                + prod["cat_click_effect"]
            )
            p_click = float(sigmoid(eta_click))
            clicked = int(row_rng.random() < p_click)

            # 转化侧（条件于点击）：图文/价格属性较弱作用 + 层高效应 + 同类邻接稀释
            conv_attr = 0.15 * img_z + 0.15 * txt_z - 0.20 * price_z
            layer_effect = {"bottom": 0.70, "lower": 0.10, "eye": -1.10, "top": -0.30}[
                meta["layer_id"]
            ]
            eta_conv = (
                -1.20
                + conv_attr
                + layer_effect
                - 0.90 * same_count
                + prod["cat_conv_effect"]
                + face_noise[sid]
            )
            p_conv = float(sigmoid(eta_conv))
            if clicked == 1:
                converted = int(row_rng.random() < p_conv)
                conv_observed = 1
                conv_value: int | None = converted
            else:
                # 转化只在点击后可观测：展示层曝光显式标注未观测，绝不当负样本
                converted = None
                conv_observed = 0
                conv_value = None

            split = "holdout" if row_rng.random() < 0.2 else "train"
            rows.append(
                {
                    "sample_id": f"{round_id}-{sample_seq:06d}",
                    "seed": int(seed),
                    "round": round_id,
                    "split": split,
                    "face_key": f"{sid}|{pid}",
                    "slot_id": sid,
                    "product_id": pid,
                    "category": prod["category"],
                    "image_quality": prod["image_quality"],
                    "text_appeal": prod["text_appeal"],
                    "price": prod["price"],
                    "exposure_volume": round(exposure[sid], 1),
                    "layer_id": meta["layer_id"],
                    "height_cm": meta["height_cm"],
                    "eye_level": meta["eye_level"],
                    "left_category": left_cat,
                    "right_category": right_cat,
                    "clicked": clicked,
                    "conv_observed": conv_observed,
                    "converted": conv_value,
                }
            )

    config = build_bucket_config(rows, seed, round_id, quantiles, adjustment)
    pit_plan = {
        "schema": "shelf-pit-plan-v1",
        "generator_version": KERNEL_VERSION,
        "seed": int(seed),
        "round": round_id,
        "round_role": "adjusted" if adjustment else "baseline",
        "n_slots": len(slot_meta),
        "n_products": len(products),
        "n_samples": len(rows),
        "n_bays": N_BAYS,
        "adjustment": adjustment,
        "pits": pit_records,
    }
    return rows, config, pit_plan


def build_bucket_config(
    rows: list[dict[str, Any]],
    seed: int,
    round_id: str,
    quantiles: list[float],
    adjustment: dict[str, Any] | None = None,
) -> dict[str, Any]:
    train_rows = [r for r in rows if r["split"] == "train"]
    exp_values = np.array([r["exposure_volume"] for r in train_rows], dtype=np.float64)
    height_values = np.array([r["height_cm"] for r in train_rows], dtype=np.float64)
    return {
        "config_version": "bucket-config-v1",
        "kernel_version": KERNEL_VERSION,
        "seed": int(seed),
        "round": round_id,
        "edge_method": "quantile_of_train_samples",
        "quantiles": [float(q) for q in quantiles],
        "exposure_edges": quantile_edges(exp_values, quantiles),
        "height_edges_cm": quantile_edges(height_values, quantiles),
        "layer_bands_cm": [
            {"layer_id": lid, "max_height_cm": mx} for lid, _h, mx in LAYER_SPECS
        ],
        "eye_level_range_cm": [EYE_RANGE_CM[0], EYE_RANGE_CM[1]],
        "calibration": {
            "method": "isotonic_pava",
            "n_bins": 10,
            "fixed_bin_width": 0.1,
            "min_bin_samples": 60,
            "fallback": "nearest_reliable_adjacent_bin",
        },
        "ranking": {"w_click": 0.35, "w_conv": 0.65},
        "metrics": {"ndcg_k": 10, "ece_bins": 10},
        "adjustment_sha256": None,
        "source": {
            "sample_file": None,
            "sample_sha256": None,
            "train_rows": len(train_rows),
            "total_rows": len(rows),
        },
    }


# ---------------------------------------------------------------------------
# CSV 读写
# ---------------------------------------------------------------------------
def write_samples_csv(path: str | Path, rows: list[dict[str, Any]]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=SAMPLE_FIELDS)
        writer.writeheader()
        for r in rows:
            out = {k: r.get(k, "") for k in SAMPLE_FIELDS}
            if out["converted"] is None:
                out["converted"] = ""
            writer.writerow(out)


_INT_FIELDS = {"seed", "eye_level", "clicked", "conv_observed"}
_FLOAT_FIELDS = {"image_quality", "text_appeal", "price", "exposure_volume", "height_cm"}


def read_samples_csv(path: str | Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with open(path, "r", newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        for raw in reader:
            r: dict[str, Any] = {}
            for k in SAMPLE_FIELDS:
                v = raw.get(k, "")
                if k in _INT_FIELDS:
                    r[k] = int(v)
                elif k in _FLOAT_FIELDS:
                    r[k] = float(v)
                elif k == "converted":
                    r[k] = int(v) if v not in ("", None) else None
                else:
                    r[k] = v
            rows.append(r)
    return rows


def write_csv_dicts(path: str | Path, rows: list[dict[str, Any]], fields: list[str] | None = None) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        if fields is None:
            fields = []
        with open(path, "w", newline="", encoding="utf-8") as fh:
            csv.DictWriter(fh, fieldnames=fields).writeheader()
        return
    fields = fields or list(rows[0].keys())
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for r in rows:
            writer.writerow({k: ("" if r.get(k) is None else r.get(k)) for k in fields})


def read_csv_dicts(path: str | Path) -> list[dict[str, str]]:
    with open(path, "r", newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


# ---------------------------------------------------------------------------
# 特征表示
# ---------------------------------------------------------------------------
def feature_columns(spec: dict[str, Any], config: dict[str, Any]) -> list[str]:
    n_exp_bins = len(config["exposure_edges"]) + 1
    n_h_bins = len(config["height_edges_cm"]) + 1
    cols = [
        "z:image_quality",
        "z:text_appeal",
        "z:price",
    ]
    cols += [f"exp_bucket:{i}" for i in range(n_exp_bins)]
    cols += [f"height_bucket:{i}" for i in range(n_h_bins)]
    cols.append("eye_level")
    cols += [f"cat:{c}" for c in spec["category_vocab"]]
    cols += [f"adj_combo:{c}" for c in spec["combo_vocab"]]
    cols += ["adj_same_left", "adj_same_right", "adj_same_count_2"]
    return cols


def fit_feature_spec(train_rows: list[dict[str, Any]], config: dict[str, Any]) -> dict[str, Any]:
    categories = sorted({r["category"] for r in train_rows})
    if UNK_TOKEN not in categories:
        categories.append(UNK_TOKEN)
    combos = sorted({f'{r["left_category"]}×{r["right_category"]}' for r in train_rows})
    combo_unk = f"{UNK_TOKEN}×{UNK_TOKEN}"
    if combo_unk not in combos:
        combos.append(combo_unk)
    img = np.array([r["image_quality"] for r in train_rows], dtype=np.float64)
    txt = np.array([r["text_appeal"] for r in train_rows], dtype=np.float64)
    price = np.array([r["price"] for r in train_rows], dtype=np.float64)
    return {
        "category_vocab": categories,
        "combo_vocab": combos,
        "numeric_mean": {
            "image_quality": float(img.mean()),
            "text_appeal": float(txt.mean()),
            "price": float(price.mean()),
        },
        "numeric_std": {
            "image_quality": float(max(img.std(), 1e-9)),
            "text_appeal": float(max(txt.std(), 1e-9)),
            "price": float(max(price.std(), 1e-9)),
        },
    }


def build_X(rows: list[dict[str, Any]], spec: dict[str, Any], config: dict[str, Any]) -> np.ndarray:
    columns = feature_columns(spec, config)
    index = {c: i for i, c in enumerate(columns)}
    x = np.zeros((len(rows), len(columns)), dtype=np.float64)
    cat_set = set(spec["category_vocab"])
    combo_set = set(spec["combo_vocab"])
    mu = spec["numeric_mean"]
    sd = spec["numeric_std"]
    eye_lo, eye_hi = config["eye_level_range_cm"]
    for i, r in enumerate(rows):
        x[i, index["z:image_quality"]] = (r["image_quality"] - mu["image_quality"]) / sd["image_quality"]
        x[i, index["z:text_appeal"]] = (r["text_appeal"] - mu["text_appeal"]) / sd["text_appeal"]
        x[i, index["z:price"]] = (r["price"] - mu["price"]) / sd["price"]

        eb = assign_bin(r["exposure_volume"], config["exposure_edges"])
        x[i, index[f"exp_bucket:{eb}"]] = 1.0
        hb = assign_bin(r["height_cm"], config["height_edges_cm"])
        x[i, index[f"height_bucket:{hb}"]] = 1.0
        x[i, index["eye_level"]] = float(eye_lo - 1e-9 <= r["height_cm"] <= eye_hi + 1e-9)

        cat = r["category"] if r["category"] in cat_set else UNK_TOKEN
        x[i, index[f"cat:{cat}"]] = 1.0
        combo = f'{r["left_category"]}×{r["right_category"]}'
        if combo not in combo_set:
            combo = f"{UNK_TOKEN}×{UNK_TOKEN}"
        x[i, index[f"adj_combo:{combo}"]] = 1.0

        same_left = int(r["category"] == r["left_category"])
        same_right = int(r["category"] == r["right_category"])
        x[i, index["adj_same_left"]] = float(same_left)
        x[i, index["adj_same_right"]] = float(same_right)
        x[i, index["adj_same_count_2"]] = (same_left + same_right) / 2.0
    return x


# ---------------------------------------------------------------------------
# Logistic 模型（IRLS / Newton，纯 NumPy，确定性）
# ---------------------------------------------------------------------------
def train_logistic(
    X: np.ndarray,
    y: np.ndarray,
    l2: float = 1e-4,
    max_iter: int = 60,
    tol: float = 1e-11,
) -> tuple[np.ndarray, float, float, list[float]]:
    y = np.asarray(y, dtype=np.float64)
    n, d = X.shape
    Xa = np.hstack([X, np.ones((n, 1), dtype=np.float64)])
    pen = np.ones(d + 1, dtype=np.float64)
    pen[-1] = 0.0  # 截距不惩罚
    w = np.zeros(d + 1, dtype=np.float64)
    losses: list[float] = []
    for _ in range(max_iter):
        eta = Xa @ w
        p = sigmoid(eta)
        p = np.clip(p, 1e-12, 1 - 1e-12)
        bce = float(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p)))
        losses.append(bce)
        grad = Xa.T @ (p - y) / n + l2 * w * pen
        wgt = p * (1 - p)
        hess = (Xa.T * wgt) @ Xa / n + l2 * np.diag(pen)
        hess += 1e-9 * np.eye(d + 1)
        step = np.linalg.solve(hess, grad)
        w_new = w - step
        if np.max(np.abs(w_new - w)) < tol:
            w = w_new
            break
        w = w_new
    eta = Xa @ w
    p = np.clip(sigmoid(eta), 1e-12, 1 - 1e-12)
    final_loss = float(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p)))
    losses.append(final_loss)
    return w[:d].copy(), float(w[d]), final_loss, losses


def predict_logistic(X: np.ndarray, w: np.ndarray, b: float) -> np.ndarray:
    return np.asarray(sigmoid(X @ w + b), dtype=np.float64)


# ---------------------------------------------------------------------------
# 保序回归校准（PAVA）+ 稀疏桶相邻回退
# ---------------------------------------------------------------------------
def pava_fit(scores: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """PAVA 保序回归（先按相同原始分数聚合，支持大量并列）。

    返回 (每个块的最大分数, 块校准值)，映射单调不减；块最大分数严格递增。
    """
    scores = np.asarray(scores, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)
    order = np.argsort(scores, kind="stable")
    s_sorted = scores[order]
    y_sorted = y[order]
    # 聚合并列分数为 (score, sum_y, count)
    group_x: list[float] = []
    group_sum: list[float] = []
    group_n: list[float] = []
    i = 0
    while i < len(s_sorted):
        j = i + 1
        while j < len(s_sorted) and s_sorted[j] == s_sorted[i]:
            j += 1
        group_x.append(float(s_sorted[i]))
        group_sum.append(float(y_sorted[i:j].sum()))
        group_n.append(float(j - i))
        i = j

    block_sum: list[float] = []
    block_n: list[float] = []
    block_max: list[float] = []
    for gx, gs, gn in zip(group_x, group_sum, group_n):
        block_sum.append(gs)
        block_n.append(gn)
        block_max.append(gx)
        while len(block_sum) >= 2:
            m_prev = block_sum[-2] / block_n[-2]
            m_last = block_sum[-1] / block_n[-1]
            if m_prev <= m_last + 1e-15:
                break
            bs2 = block_sum.pop()
            bn2 = block_n.pop()
            bm2 = block_max.pop()
            bs1 = block_sum.pop()
            bn1 = block_n.pop()
            block_max.pop()
            block_sum.append(bs1 + bs2)
            block_n.append(bn1 + bn2)
            block_max.append(bm2)
    values = np.array(block_sum, dtype=np.float64) / np.array(block_n, dtype=np.float64)
    maxx = np.array(block_max, dtype=np.float64)
    return maxx, values


def pava_predict(maxx: np.ndarray, values: np.ndarray, scores: np.ndarray) -> np.ndarray:
    scores = np.asarray(scores, dtype=np.float64)
    if len(maxx) == 0:
        return np.full_like(scores, float(np.mean(values)) if len(values) else 0.5)
    k = np.searchsorted(maxx, scores, side="left")
    k = np.clip(k, 0, len(values) - 1)
    return values[k]


def calibration_report(
    raw_scores: np.ndarray,
    y: np.ndarray,
    cal_scores: np.ndarray,
    config: dict[str, Any],
) -> dict[str, Any]:
    """固定宽度概率分桶的可靠度表 + 稀疏桶相邻回退 + 校准前后偏差核对。"""
    cal_cfg = config["calibration"]
    n_bins = int(cal_cfg["n_bins"])
    width = float(cal_cfg["fixed_bin_width"])
    min_count = int(cal_cfg["min_bin_samples"])
    raw_scores = np.asarray(raw_scores, dtype=np.float64)
    cal_scores = np.asarray(cal_scores, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)
    total = max(1, len(y))

    bins: list[dict[str, Any]] = []
    for b in range(n_bins):
        lo = b * width
        hi = (b + 1) * width
        if b == n_bins - 1:
            mask = (raw_scores >= lo - 1e-12) & (raw_scores <= hi + 1e-12)
        else:
            mask = (raw_scores >= lo - 1e-12) & (raw_scores < hi - 1e-12 + 1e-12)
        n = int(mask.sum())
        if n > 0:
            raw_mean = float(raw_scores[mask].mean())
            freq = float(y[mask].mean())
            cal_mean = float(cal_scores[mask].mean())
            gap_raw = abs(raw_mean - freq)
            gap_cal = abs(cal_mean - freq)
        else:
            raw_mean = None
            freq = None
            cal_mean = None
            gap_raw = None
            gap_cal = None
        sparse = n < min_count
        bins.append(
            {
                "bin_id": b,
                "lo": round(lo, 4),
                "hi": round(hi, 4),
                "count": n,
                "actual_freq": None if freq is None else round(freq, 6),
                "raw_mean_pred": None if raw_mean is None else round(raw_mean, 6),
                "cal_mean_pred": None if cal_mean is None else round(cal_mean, 6),
                "gap_raw": None if gap_raw is None else round(gap_raw, 6),
                "gap_cal": None if gap_cal is None else round(gap_cal, 6),
                "sparse": bool(sparse),
                "fallback": False,
                "fallback_source_bin": None,
                "bin_mapped_value": None if cal_mean is None else round(cal_mean, 6),
            }
        )

    reliable_ids = [b["bin_id"] for b in bins if not b["sparse"] and b["count"] > 0]
    fallback_events: list[dict[str, Any]] = []
    for b in bins:
        if b["sparse"] and reliable_ids:
            src = min(reliable_ids, key=lambda j: (abs(j - b["bin_id"]), j))
            b["fallback"] = True
            b["fallback_source_bin"] = src
            b["bin_mapped_value"] = bins[src]["bin_mapped_value"]
            fallback_events.append(
                {
                    "bin_id": b["bin_id"],
                    "count": b["count"],
                    "reason": f"样本数 {b['count']} < min_bin_samples={min_count} 或空桶",
                    "fallback_source_bin": src,
                    "mapped_value": bins[src]["bin_mapped_value"],
                }
            )

    valid = [b for b in bins if b["count"] > 0]
    weighted_raw = sum(b["count"] * b["gap_raw"] for b in valid) / total
    weighted_cal = sum(b["count"] * b["gap_cal"] for b in valid) / total
    mean_raw = float(np.mean([b["gap_raw"] for b in valid])) if valid else 0.0
    mean_cal = float(np.mean([b["gap_cal"] for b in valid])) if valid else 0.0
    return {
        "method": cal_cfg["method"],
        "n_bins": n_bins,
        "min_bin_samples": min_count,
        "n_calibration_samples": int(len(y)),
        "bins": bins,
        "fallback_events": fallback_events,
        "reliability_check": {
            "weighted_gap_raw": round(weighted_raw, 8),
            "weighted_gap_cal": round(weighted_cal, 8),
            "mean_gap_raw": round(mean_raw, 8),
            "mean_gap_cal": round(mean_cal, 8),
            "cal_not_worse": bool(weighted_cal <= weighted_raw + 1e-9),
        },
    }


# ---------------------------------------------------------------------------
# 指标
# ---------------------------------------------------------------------------
def auc_score(y: np.ndarray | list[int], score: np.ndarray | list[float]) -> float | None:
    y = np.asarray(y, dtype=np.int64)
    s = np.asarray(score, dtype=np.float64)
    n_pos = int(y.sum())
    n_neg = int(len(y) - n_pos)
    if n_pos == 0 or n_neg == 0:
        return None
    order = np.argsort(s, kind="mergesort")
    sorted_s = s[order]
    ranks = np.empty(len(s), dtype=np.float64)
    i = 0
    while i < len(s):
        j = i + 1
        while j < len(s) and sorted_s[j] == sorted_s[i]:
            j += 1
        avg_rank = (i + 1 + j) / 2.0  # 1-based 平均秩
        ranks[order[i:j]] = avg_rank
        i = j
    rank_sum_pos = float(ranks[y == 1].sum())
    return float((rank_sum_pos - n_pos * (n_pos + 1) / 2.0) / (n_pos * n_neg))


def ece_fixed(y: np.ndarray, p: np.ndarray, n_bins: int = 10) -> float:
    y = np.asarray(y, dtype=np.float64)
    p = np.asarray(p, dtype=np.float64)
    edges = np.linspace(0.0, 1.0, n_bins + 1)
    total = len(y)
    ece = 0.0
    for b in range(n_bins):
        lo, hi = edges[b], edges[b + 1]
        if b == n_bins - 1:
            mask = (p >= lo - 1e-12) & (p <= hi + 1e-12)
        else:
            mask = (p >= lo - 1e-12) & (p < hi - 1e-12 + 1e-12)
        n = int(mask.sum())
        if n:
            ece += (n / total) * abs(float(p[mask].mean()) - float(y[mask].mean()))
    return float(ece)


def ece_quantile(y: np.ndarray, p: np.ndarray, n_bins: int = 10) -> float:
    y = np.asarray(y, dtype=np.float64)
    p = np.asarray(p, dtype=np.float64)
    edges = np.unique(np.quantile(p, np.linspace(0.0, 1.0, n_bins + 1)))
    if len(edges) < 2:
        return 0.0
    bin_id = np.clip(np.searchsorted(edges, p, side="right") - 1, 0, len(edges) - 2)
    total = len(y)
    ece = 0.0
    for b in range(len(edges) - 1):
        mask = bin_id == b
        n = int(mask.sum())
        if n:
            ece += (n / total) * abs(float(p[mask].mean()) - float(y[mask].mean()))
    return float(ece)


def brier_score(y: np.ndarray, p: np.ndarray) -> float:
    y = np.asarray(y, dtype=np.float64)
    p = np.asarray(p, dtype=np.float64)
    return float(np.mean((p - y) ** 2))


def ndcg_at_k(
    scores: np.ndarray | list[float],
    gains: np.ndarray | list[float],
    keys: list[str],
    k: int | None = 10,
) -> float:
    """以连续相关度 gains 计算 NDCG；排序键为 (-score, face_key) 保证确定性。"""
    scores = np.asarray(scores, dtype=np.float64)
    gains = np.asarray(gains, dtype=np.float64)
    order = sorted(range(len(scores)), key=lambda i: (-float(scores[i]), keys[i]))
    ideal = sorted(range(len(gains)), key=lambda i: (-float(gains[i]), keys[i]))
    if k is not None:
        order = order[:k]
        ideal = ideal[:k]

    def dcg(idx: list[int]) -> float:
        return sum(float(gains[i]) / math.log2(rank + 1) for rank, i in enumerate(idx, start=1))

    idcg = dcg(ideal)
    if idcg <= 1e-15:
        return 0.0
    return float(dcg(order) / idcg)


def ordinal_ranks(scores: np.ndarray | list[float], keys: list[str]) -> list[int]:
    """确定性名次：分数降序，同分按 key 升序；返回 1-based 名次。"""
    scores = np.asarray(scores, dtype=np.float64)
    order = sorted(range(len(scores)), key=lambda i: (-float(scores[i]), keys[i]))
    ranks = [0] * len(scores)
    for rank, i in enumerate(order, start=1):
        ranks[i] = rank
    return ranks


# ---------------------------------------------------------------------------
# 陈列位聚合与分组 NDCG
# ---------------------------------------------------------------------------
def aggregate_faces(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    faces: dict[str, dict[str, Any]] = {}
    for r in rows:
        key = r["face_key"]
        if key not in faces:
            f = dict(r)
            f.update(
                {
                    "n_all": 0,
                    "n_train": 0,
                    "n_holdout": 0,
                    "n_click_all": 0,
                    "n_conv_all": 0,
                    "n_click_train": 0,
                    "n_conv_train": 0,
                    "n_click_holdout": 0,
                    "n_conv_holdout": 0,
                }
            )
            faces[key] = f
        f = faces[key]
        f["n_all"] += 1
        f["n_click_all"] += int(r["clicked"])
        f["n_conv_all"] += int(r["converted"] or 0)
        if r["split"] == "train":
            f["n_train"] += 1
            f["n_click_train"] += int(r["clicked"])
            if r["conv_observed"] == 1:
                f["n_conv_train"] += int(r["converted"] or 0)
        else:
            f["n_holdout"] += 1
            f["n_click_holdout"] += int(r["clicked"])
            f["n_conv_holdout"] += int(r["converted"] or 0)
    out = list(faces.values())
    for f in out:
        f["rel_impression_yield"] = (
            f["n_conv_holdout"] / f["n_holdout"] if f["n_holdout"] else 0.0
        )
        # 点击条件 CVR，Beta(1,2) 平滑，仅用已观测转化
        f["rel_cvr_click_smooth"] = (f["n_conv_holdout"] + 1.0) / (
            f["n_click_holdout"] + 2.0
        )
        f["cvr_train_click"] = (
            f["n_conv_train"] / f["n_click_train"] if f["n_click_train"] else None
        )
        f["ctr_train"] = f["n_click_train"] / f["n_train"] if f["n_train"] else None
    return sorted(out, key=lambda f: f["face_key"])


def grouped_ndcg_by(
    face_rows: list[dict[str, Any]],
    group_col: str,
    score_col_click: str,
    score_col_joint: str,
    config: dict[str, Any],
) -> dict[str, Any]:
    """按指定陈列位上下文列分组计算两路排序 NDCG 对照。"""
    k = int(config["metrics"]["ndcg_k"])
    groups: dict[str, list[dict[str, Any]]] = {}
    for f in face_rows:
        gid = str(f.get(group_col, f.get("slot_group") or f["layer_id"]))
        groups.setdefault(gid, []).append(f)
    group_results = []
    for gid in sorted(groups):
        members = sorted(groups[gid], key=lambda f: f["face_key"])
        keys = [f["face_key"] for f in members]
        gains = np.array([f["rel_impression_yield"] for f in members], dtype=np.float64)
        click_scores = np.array([float(f[score_col_click]) for f in members], dtype=np.float64)
        joint_scores = np.array([float(f[score_col_joint]) for f in members], dtype=np.float64)
        click_k = ndcg_at_k(click_scores, gains, keys, k=k)
        joint_k = ndcg_at_k(joint_scores, gains, keys, k=k)
        click_all = ndcg_at_k(click_scores, gains, keys, k=None)
        joint_all = ndcg_at_k(joint_scores, gains, keys, k=None)
        group_results.append(
            {
                "group": gid,
                "n_faces": len(members),
                "click_ndcg_at10": round(click_k, 8),
                "joint_ndcg_at10": round(joint_k, 8),
                "delta_at10": round(joint_k - click_k, 8),
                "click_ndcg_all": round(click_all, 8),
                "joint_ndcg_all": round(joint_all, 8),
                "delta_all": round(joint_all - click_all, 8),
                "joint_worse_at10": bool(joint_k < click_k - 1e-12),
                "joint_worse_all": bool(joint_all < click_all - 1e-12),
            }
        )
    worse_k = [g["group"] for g in group_results if g["joint_worse_at10"]]
    worse_all = [g["group"] for g in group_results if g["joint_worse_all"]]
    macro_click_k = float(np.mean([g["click_ndcg_at10"] for g in group_results]))
    macro_joint_k = float(np.mean([g["joint_ndcg_at10"] for g in group_results]))
    return {
        "relevance": "holdout_observed_conversions_per_impression",
        "ndcg_k": k,
        "group_column": group_col,
        "groups": group_results,
        "worse_groups_at10": worse_k,
        "worse_groups_all": worse_all,
        "macro_click_ndcg_at10": round(macro_click_k, 8),
        "macro_joint_ndcg_at10": round(macro_joint_k, 8),
    }


def grouped_ndcg(
    face_rows: list[dict[str, Any]],
    score_col_click: str,
    score_col_joint: str,
    config: dict[str, Any],
) -> dict[str, Any]:
    """默认按语义层高分组（bottom/lower/eye/top）。"""
    return grouped_ndcg_by(face_rows, "slot_group", score_col_click, score_col_joint, config)


# ---------------------------------------------------------------------------
# 归因
# ---------------------------------------------------------------------------
def grouped_conversion_stats(train_rows: list[dict[str, Any]], config: dict[str, Any]) -> dict[str, Any]:
    by_same: dict[int, dict[str, int]] = {0: {"n": 0, "pos": 0}, 1: {"n": 0, "pos": 0}, 2: {"n": 0, "pos": 0}}
    by_layer: dict[str, dict[str, int]] = {}
    by_height_bin: dict[int, dict[str, int]] = {}
    by_layer_cross: dict[str, dict[str, int]] = {}
    by_same_eye: dict[int, dict[str, int]] = {0: {"n": 0, "pos": 0}, 1: {"n": 0, "pos": 0}, 2: {"n": 0, "pos": 0}}
    for r in train_rows:
        if r["conv_observed"] != 1:
            continue
        sc = int(r["category"] == r["left_category"]) + int(r["category"] == r["right_category"])
        by_same[sc]["n"] += 1
        by_same[sc]["pos"] += int(r["converted"] or 0)
        lid = r["layer_id"]
        d = by_layer.setdefault(lid, {"n": 0, "pos": 0})
        d["n"] += 1
        d["pos"] += int(r["converted"] or 0)
        hb = assign_bin(r["height_cm"], config["height_edges_cm"])
        dh = by_height_bin.setdefault(hb, {"n": 0, "pos": 0})
        dh["n"] += 1
        dh["pos"] += int(r["converted"] or 0)
        if sc == 0:
            dc = by_layer_cross.setdefault(r["layer_id"], {"n": 0, "pos": 0})
            dc["n"] += 1
            dc["pos"] += int(r["converted"] or 0)
        if r["layer_id"] == "eye":
            by_same_eye[sc]["n"] += 1
            by_same_eye[sc]["pos"] += int(r["converted"] or 0)

    def rate(d: dict[str, int]) -> float | None:
        return d["pos"] / d["n"] if d["n"] else None

    return {
        "by_same_neighbor_count": {
            str(k): {"n": v["n"], "cvr": None if rate(v) is None else round(rate(v), 6)}
            for k, v in sorted(by_same.items())
        },
        "by_layer": {
            k: {"n": v["n"], "cvr": None if rate(v) is None else round(rate(v), 6)}
            for k, v in sorted(by_layer.items())
        },
        "by_height_bin": {
            str(k): {"n": v["n"], "cvr": None if rate(v) is None else round(rate(v), 6)}
            for k, v in sorted(by_height_bin.items())
        },
        "by_layer_cross_adjacency": {
            k: {"n": v["n"], "cvr": None if rate(v) is None else round(rate(v), 6)}
            for k, v in sorted(by_layer_cross.items())
        },
        "by_same_neighbor_count_eye_layer": {
            str(k): {"n": v["n"], "cvr": None if rate(v) is None else round(rate(v), 6)}
            for k, v in sorted(by_same_eye.items())
        },
    }


def _group_logit_impact(
    x: np.ndarray, w: np.ndarray, b: float, columns: list[str], prefixes: tuple[str, ...]
) -> float:
    """把指定特征组置零后 logit 的变化量（>0 表示该组抬升分数，<0 表示压制）。"""
    z_full = float(x @ w + b)
    x0 = x.copy()
    idx = [i for i, c in enumerate(columns) if any(c.startswith(p) for p in prefixes)]
    x0[idx] = 0.0
    z0 = float(x0 @ w + b)
    return z_full - z0


def build_attribution(
    depressed_faces: list[dict[str, Any]],
    all_faces: list[dict[str, Any]],
    train_rows: list[dict[str, Any]],
    spec: dict[str, Any],
    config: dict[str, Any],
    conv_model: tuple[np.ndarray, float],
) -> list[dict[str, Any]]:
    """对被联合排序压低的排面逐项归因。"""
    columns = feature_columns(spec, config)
    w_v, b_v = conv_model
    stats = grouped_conversion_stats(train_rows, config)
    cvr_same = {int(k): v["cvr"] for k, v in stats["by_same_neighbor_count"].items()}
    cvr_layer = {k: v["cvr"] for k, v in stats["by_layer"].items()}
    cvr_layer_cross = {k: v["cvr"] for k, v in stats["by_layer_cross_adjacency"].items()}
    cvr_same_eye = {int(k): v["cvr"] for k, v in stats["by_same_neighbor_count_eye_layer"].items()}
    face_by_slot = {f["slot_id"]: f for f in all_faces}
    faces_by_product: dict[str, list[dict[str, Any]]] = {}
    for f in all_faces:
        faces_by_product.setdefault(f["product_id"], []).append(f)

    results: list[dict[str, Any]] = []
    for f in depressed_faces:
        x = build_X([f], spec, config)[0]
        adj_impact = _group_logit_impact(
            x, w_v, b_v, columns, ("adj_combo:", "adj_same_")
        )
        layer_impact = _group_logit_impact(
            x, w_v, b_v, columns, ("height_bucket:", "eye_level")
        )

        ls = neighbor_slot_id(f["slot_id"], -1)
        rs = neighbor_slot_id(f["slot_id"], +1)
        lf = face_by_slot.get(ls) if ls else None
        rf = face_by_slot.get(rs) if rs else None

        def neighbor_diff(nf: dict[str, Any] | None) -> dict[str, Any]:
            if nf is None:
                return {"slot_id": None, "product_id": None, "category": END_CATEGORY,
                        "image_diff": None, "text_diff": None, "price_diff": None,
                        "category_match": False}
            return {
                "slot_id": nf["slot_id"],
                "product_id": nf["product_id"],
                "category": nf["category"],
                "image_diff": round(float(f["image_quality"] - nf["image_quality"]), 2),
                "text_diff": round(float(f["text_appeal"] - nf["text_appeal"]), 2),
                "price_diff": round(float(f["price"] - nf["price"]), 2),
                "category_match": bool(f["category"] == nf["category"]),
            }

        left_info = neighbor_diff(lf)
        right_info = neighbor_diff(rf)
        same_count = int(f.get("same_count", 0))

        # 同品跨层对照（优先底层）
        paired = None
        candidates = [g for g in faces_by_product.get(f["product_id"], []) if g["face_key"] != f["face_key"]]
        if candidates:
            def pair_score(g: dict[str, Any]) -> tuple[int, float]:
                layer_order = {"bottom": 0, "lower": 1, "eye": 2, "top": 3}
                return (abs(layer_order.get(g["layer_id"], 9) - layer_order.get(f["layer_id"], 9)),
                        -float(g["rel_cvr_click_smooth"]))
            paired = sorted(candidates, key=pair_score)[0]

        cvr_face_layer = cvr_layer.get(f["layer_id"])
        cvr_bottom = cvr_layer.get("bottom")
        layer_gap = None
        if cvr_face_layer is not None and cvr_bottom is not None:
            layer_gap = round(cvr_bottom - cvr_face_layer, 6)
        # 控制邻接稀释后，层间转化差异（只取无同类邻接的曝光），用于干净地识别层高效应
        layer_gap_controlled = None
        cross_this = cvr_layer_cross.get(f["layer_id"])
        cross_bottom = cvr_layer_cross.get("bottom")
        if cross_this is not None and cross_bottom is not None:
            layer_gap_controlled = round(cross_bottom - cross_this, 6)
        # 视线层内部，按同类邻接数的转化梯度（控制层高）
        eye_dilution_gap = None
        if f["layer_id"] == "eye" and same_count >= 1:
            eye_base = cvr_same_eye.get(0)
            eye_cur = cvr_same_eye.get(same_count)
            if eye_base is not None and eye_cur is not None:
                eye_dilution_gap = round(eye_base - eye_cur, 6)
        paired_gap = None
        if paired is not None:
            paired_gap = round(
                float(paired["rel_cvr_click_smooth"]) - float(f["rel_cvr_click_smooth"]), 6
            )

        # 证据强度：以转化模型中该特征组的 logit 贡献（消融差值）为主，
        # 分组统计差值与同品跨层对照为支撑，全部数值可复核。
        adj_neg = max(0.0, -adj_impact)
        layer_neg = max(0.0, -layer_impact)
        dilution_stat_gap = None
        if same_count >= 1:
            base = cvr_same.get(0)
            cur = cvr_same.get(same_count)
            if base is not None and cur is not None:
                dilution_stat_gap = round(base - cur, 6)

        dilution_evidence = adj_neg
        if dilution_stat_gap is not None and dilution_stat_gap > 0:
            dilution_evidence += 0.8 * min(1.0, dilution_stat_gap / 0.25)
        if eye_dilution_gap is not None and eye_dilution_gap > 0:
            dilution_evidence += 0.5 * min(1.0, eye_dilution_gap / 0.20)
        dilution_evidence += 0.3 * (same_count / 2.0)

        layer_evidence = layer_neg
        if layer_gap_controlled is not None and layer_gap_controlled > 0:
            layer_evidence += 0.8 * min(1.0, layer_gap_controlled / 0.25)
        if paired_gap is not None and paired_gap > 0:
            # 无同类邻接时同品跨层对照是干净的层高证据；有同类邻接时该对照混杂稀释，仅弱佐证
            layer_evidence += (0.6 if same_count == 0 else 0.2) * min(1.0, paired_gap / 0.30)
        if f["layer_id"] == "eye" and same_count == 0:
            layer_evidence += 0.1

        if same_count >= 1 and dilution_evidence >= layer_evidence - 0.15:
            cause = "adjacency_dilution"
        elif layer_evidence > dilution_evidence + 0.15:
            cause = "layer_height"
        else:
            cause = "mixed"

        support = {
            "same_category_neighbor_count": same_count,
            "cvr_by_same_neighbor_count": stats["by_same_neighbor_count"],
            "adjacency_logit_impact": round(adj_impact, 4),
            "left_neighbor": left_info,
            "right_neighbor": right_info,
            "cvr_by_layer": stats["by_layer"],
            "cvr_by_height_bin": stats["by_height_bin"],
            "cvr_by_layer_cross_adjacency": stats["by_layer_cross_adjacency"],
            "cvr_by_same_eye_layer": stats["by_same_neighbor_count_eye_layer"],
            "layer_cvr_gap_bottom_minus_this": layer_gap,
            "layer_cvr_gap_controlled_cross_adjacency": layer_gap_controlled,
            "eye_layer_dilution_gap": eye_dilution_gap,
            "dilution_stat_gap_same0_minus_samek": dilution_stat_gap,
            "layer_logit_impact": round(layer_impact, 4),
            "paired_same_product_face": (
                None
                if paired is None
                else {
                    "face_key": paired["face_key"],
                    "slot_id": paired["slot_id"],
                    "layer_id": paired["layer_id"],
                    "height_cm": paired["height_cm"],
                    "holdout_cvr_click_smooth": round(float(paired["rel_cvr_click_smooth"]), 6),
                    "train_cvr_click": paired["cvr_train_click"],
                }
            ),
            "this_face_holdout_cvr_click_smooth": round(float(f["rel_cvr_click_smooth"]), 6),
            "paired_cvr_gap": paired_gap,
            "dilution_evidence_score": round(dilution_evidence, 4),
            "layer_evidence_score": round(layer_evidence, 4),
        }
        results.append(
            {
                "face_key": f["face_key"],
                "slot_id": f["slot_id"],
                "product_id": f["product_id"],
                "category": f["category"],
                "layer_id": f["layer_id"],
                "height_cm": f["height_cm"],
                "rank_click": int(f["rank_click"]),
                "rank_joint": int(f["rank_joint"]),
                "rank_delta": int(f["rank_joint"] - f["rank_click"]),
                "click_cal": round(float(f["click_cal"]), 6),
                "conv_cal": round(float(f["conv_cal"]), 6),
                "joint_score": round(float(f["joint_score"]), 6),
                "dominant_cause": cause,
                "support": support,
            }
        )
    results.sort(key=lambda r: (-r["rank_delta"], r["rank_click"]))
    return results


def attribution_markdown(attr_rows: list[dict[str, Any]]) -> str:
    lines = ["# 名次下滑归因报告（转化约束压低项）", ""]
    cause_cn = {
        "adjacency_dilution": "邻接品类稀释（同类替代分流）",
        "layer_height": "陈列层高不利",
        "mixed": "邻接稀释与层高共同作用",
    }
    for r in attr_rows:
        s = r["support"]
        lines.append(f"## {r['face_key']}（{r['product_id']} / {r['layer_id']} 层 {r['height_cm']:.0f}cm）")
        lines.append(
            f"- 名次：单点击第 {r['rank_click']} → 联合第 {r['rank_joint']}（下压 {r['rank_delta']} 位）；"
            f"点击率校准 {r['click_cal']:.4f}，转化率校准 {r['conv_cal']:.4f}，联合分 {r['joint_score']:.4f}"
        )
        lines.append(f"- 主导原因：**{cause_cn[r['dominant_cause']]}**（稀释证据分 {s['dilution_evidence_score']}，层高证据分 {s['layer_evidence_score']}）")
        ln, rn = s["left_neighbor"], s["right_neighbor"]
        lines.append(
            f"- 邻接特征差值：左邻 {ln['slot_id']}={ln['product_id']}({ln['category']}) "
            f"同类={ln['category_match']}，图文差 Δimage={ln['image_diff']} Δtext={ln['text_diff']} Δprice={ln['price_diff']}；"
            f"右邻 {rn['slot_id']}={rn['product_id']}({rn['category']}) 同类={rn['category_match']}，"
            f"Δimage={rn['image_diff']} Δtext={rn['text_diff']} Δprice={rn['price_diff']}；同类邻接数={s['same_category_neighbor_count']}"
        )
        cbs = s["cvr_by_same_neighbor_count"]
        lines.append(
            "- 同类邻接转化差异（训练集点击样本 CVR）："
            + "；".join(
                f"同类邻接 {k} 个: CVR={v['cvr']} (n={v['n']})" for k, v in cbs.items()
            )
        )
        lines.append(
            f"- 层高分桶转化差异：本层 {r['layer_id']} CVR={s['cvr_by_layer'].get(r['layer_id'], {}).get('cvr')}，"
            f"底层 CVR={s['cvr_by_layer'].get('bottom', {}).get('cvr')}，底层−本层={s['layer_cvr_gap_bottom_minus_this']}；"
            f"层高特征组 logit 贡献 {s['layer_logit_impact']}，邻接特征组 logit 贡献 {s['adjacency_logit_impact']}"
        )
        lines.append(
            f"- 受控对照：仅无同类邻接样本的层间 CVR 差（底层−本层）="
            f"{s.get('layer_cvr_gap_controlled_cross_adjacency')}；"
            f"视线层内同类邻接梯度（0 个−{s['same_category_neighbor_count']} 个）="
            f"{s.get('eye_layer_dilution_gap')}；"
            f"全样本同类邻接梯度（0 个−{s['same_category_neighbor_count']} 个）="
            f"{s.get('dilution_stat_gap_same0_minus_samek')}"
        )
        p = s["paired_same_product_face"]
        if p:
            lines.append(
                f"- 同品跨层对照：{p['face_key']}（{p['layer_id']} {p['height_cm']:.0f}cm）留出平滑 CVR={p['holdout_cvr_click_smooth']} "
                f"vs 本坑位 {s['this_face_holdout_cvr_click_smooth']}，差值 {s['paired_cvr_gap']}"
            )
        lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# 坑位核对
# ---------------------------------------------------------------------------
def evaluate_pit_plan(
    pit_plan: dict[str, Any] | None,
    faces_by_key: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    if not pit_plan:
        return {"available": False, "all_pits_depressed": None, "details": []}
    details = []
    depressed_flags = []
    for pit in pit_plan["pits"]:
        fk = pit["face_key"]
        f = faces_by_key.get(fk)
        if f is None:
            details.append(
                {
                    "pit_id": pit["pit_id"],
                    "face_key": fk,
                    "status": "face_absent_in_round_snapshot",
                    "mechanism": pit["mechanism"],
                }
            )
            continue
        rc = int(f["rank_click"])
        rj = int(f["rank_joint"])
        depressed = rj > rc
        depressed_flags.append(depressed)
        details.append(
            {
                "pit_id": pit["pit_id"],
                "mechanism": pit["mechanism"],
                "face_key": fk,
                "slot_id": pit["slot_id"],
                "product_id": pit["product_id"],
                "exposure_volume": pit["exposure_volume"],
                "rank_click": rc,
                "rank_joint": rj,
                "rank_delta_joint_minus_click": rj - rc,
                "click_cal": round(float(f["click_cal"]), 6),
                "conv_cal": round(float(f["conv_cal"]), 6),
                "joint_score": round(float(f["joint_score"]), 6),
                "depressed": bool(depressed),
                "same_category_neighbors": pit.get("same_category_neighbors"),
                "pair_face_key": pit.get("pair_face_key"),
            }
        )
    present = [d for d in details if d.get("status") != "face_absent_in_round_snapshot"]
    return {
        "available": True,
        "round_role": pit_plan.get("round_role", "baseline"),
        "n_pits": len(pit_plan["pits"]),
        "n_present": len(present),
        "all_pits_depressed": bool(depressed_flags) and all(depressed_flags),
        "mean_rank_click": round(float(np.mean([d["rank_click"] for d in present])), 4) if present else None,
        "mean_rank_joint": round(float(np.mean([d["rank_joint"] for d in present])), 4) if present else None,
        "details": details,
    }


# ---------------------------------------------------------------------------
# 轮次快照与跨轮对照
# ---------------------------------------------------------------------------
def snapshot_dir_for(data_dir: str | Path, round_id: str) -> Path:
    return Path(data_dir) / "snapshots" / f"round_{round_id}"


class SnapshotWriter:
    """把一轮快照完整写入暂存目录，再整体替换目标目录（不拼接新旧轮次）。"""

    def __init__(self, snap_dir: str | Path):
        self.snap_dir = Path(snap_dir)
        self.staging = self.snap_dir.parent / f".staging_{self.snap_dir.name}_{os.getpid()}"
        if self.staging.exists():
            import shutil

            shutil.rmtree(self.staging)
        self.staging.mkdir(parents=True, exist_ok=True)

    def path(self, name: str) -> Path:
        return self.staging / name

    def write_text(self, name: str, text: str) -> Path:
        p = self.path(name)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return p

    def write_json(self, name: str, obj: Any) -> Path:
        return self.write_text(name, json.dumps(obj, ensure_ascii=False, indent=2) + "\n")

    def write_csv(self, name: str, rows: list[dict[str, Any]], fields: list[str] | None = None) -> Path:
        p = self.path(name)
        write_csv_dicts(p, rows, fields)
        return p

    def commit(self, manifest: dict[str, Any]) -> Path:
        import shutil

        files = {}
        for p in sorted(self.staging.rglob("*")):
            if p.is_file():
                rel = str(p.relative_to(self.staging))
                files[rel] = sha256_file(p)
        manifest["files_sha256"] = files
        self.write_json("round_manifest.json", manifest)
        # manifest 自身哈希不列入清单
        if self.snap_dir.exists():
            shutil.rmtree(self.snap_dir)
        shutil.move(str(self.staging), str(self.snap_dir))
        return self.snap_dir


def update_snapshot_index(data_dir: str | Path, round_id: str, manifest: dict[str, Any]) -> Path:
    index_path = Path(data_dir) / "snapshots" / "index.json"
    index = {"schema": "snapshot-index-v1", "rounds": {}}
    if index_path.exists():
        try:
            index = read_json(index_path)
        except Exception:
            index = {"schema": "snapshot-index-v1", "rounds": {}}
    index.setdefault("rounds", {})[round_id] = {
        "round_id": round_id,
        "snapshot_dir": f"snapshots/round_{round_id}",
        "config_sha256": manifest.get("config_sha256"),
        "sample_sha256": manifest.get("sample_sha256"),
        "kernel_version": manifest.get("kernel_version"),
        "committed_utc": manifest.get("committed_utc"),
        "file_count": len(manifest.get("files_sha256", {})),
        "replace_semantics": "atomic_full_directory_replace",
    }
    tmp = index_path.with_suffix(".json.tmp")
    write_json(tmp, index)
    os.replace(tmp, index_path)
    return index_path


def build_round_diff(
    data_dir: str | Path,
    prev_round: str,
    curr_round: str,
    curr_face_rows: list[dict[str, Any]],
    curr_config: dict[str, Any],
    curr_config_sha: str,
) -> dict[str, Any]:
    prev_dir = snapshot_dir_for(data_dir, prev_round)
    prev_rank_path = prev_dir / "face_ranking.csv"
    if not prev_rank_path.exists():
        raise FileNotFoundError(f"上一轮快照缺少 face_ranking.csv: {prev_rank_path}")
    prev_rows = read_csv_dicts(prev_rank_path)
    prev_by_slot = {r["slot_id"]: r for r in prev_rows}
    prev_config = read_json(prev_dir / "bucket_config.json")
    prev_config_sha = sha256_file(prev_dir / "bucket_config.json")

    context_fields = [
        "product_id", "category", "left_category", "right_category",
        "height_cm", "layer_id", "eye_level", "exposure_volume",
    ]
    diff_rows: list[dict[str, Any]] = []
    for cf in sorted(curr_face_rows, key=lambda f: f["slot_id"]):
        slot = cf["slot_id"]
        p = prev_by_slot.get(slot)
        if p is None:
            diff_rows.append({"slot_id": slot, "match_status": "new_slot"})
            continue
        changed_fields = [
            field for field in context_fields
            if str(cf.get(field, "")) != str(p.get(field, ""))
        ]
        # 用本轮配置的新边界把上一轮原始上下文重新分桶，识别“口径变化导致桶号漂移”
        prev_exp_rebucket = assign_bin(float(p["exposure_volume"]), curr_config["exposure_edges"])
        prev_h_rebucket = assign_bin(float(p["height_cm"]), curr_config["height_edges_cm"])
        exp_bucket_shift = int(prev_exp_rebucket) != int(p["exp_bucket"])
        h_bucket_shift = int(prev_h_rebucket) != int(p["height_bucket"])
        caliber_shift = bool(exp_bucket_shift or h_bucket_shift)
        config_changed = curr_config_sha != prev_config_sha

        rc_prev = int(p["rank_click"])
        rj_prev = int(p["rank_joint"])
        rc_curr = int(cf["rank_click"])
        rj_curr = int(cf["rank_joint"])
        if changed_fields and caliber_shift:
            source = "layout_and_feature_caliber"
        elif changed_fields:
            source = "layout"
        elif caliber_shift or config_changed:
            source = "feature_caliber"
        elif rc_prev != rc_curr or rj_prev != rj_curr:
            source = "model_refit"
        else:
            source = "unchanged"
        diff_rows.append(
            {
                "slot_id": slot,
                "match_status": "matched",
                "prev_face_key": p["face_key"],
                "curr_face_key": cf["face_key"],
                "same_product": bool(p["product_id"] == cf["product_id"]),
                "prev_product_id": p["product_id"],
                "curr_product_id": cf["product_id"],
                "changed_context_fields": ";".join(changed_fields),
                "context_changed": bool(changed_fields),
                "config_sha_changed": bool(config_changed),
                "exp_bucket_prev": int(p["exp_bucket"]),
                "exp_bucket_rebucket_under_new_config": int(prev_exp_rebucket),
                "height_bucket_prev": int(p["height_bucket"]),
                "height_bucket_rebucket_under_new_config": int(prev_h_rebucket),
                "bucket_caliber_shift": caliber_shift,
                "rank_click_prev": rc_prev,
                "rank_click_curr": rc_curr,
                "rank_click_delta": rc_curr - rc_prev,
                "rank_joint_prev": rj_prev,
                "rank_joint_curr": rj_curr,
                "rank_joint_delta": rj_curr - rj_prev,
                "click_cal_prev": float(p["click_cal"]),
                "click_cal_curr": round(float(cf["click_cal"]), 6),
                "conv_cal_prev": float(p["conv_cal"]),
                "conv_cal_curr": round(float(cf["conv_cal"]), 6),
                "change_source": source,
            }
        )

    # 重点商品（植入坑位商品）跨轮轨迹，按 product_id 聚合其全部排面
    product_trajectory = []
    prev_by_product: dict[str, list[dict[str, str]]] = {}
    curr_by_product: dict[str, list[dict[str, Any]]] = {}
    for r in prev_rows:
        prev_by_product.setdefault(r["product_id"], []).append(r)
    for f in curr_face_rows:
        curr_by_product.setdefault(f["product_id"], []).append(f)
    # 坑位商品清单来自上一轮 pit plan（由调用方传入更稳，这里从 diff 无法拿到，故用快照旁文件）
    prev_pit_path = prev_dir / "pit_check.json"
    pit_product_ids: set[str] = set()
    if prev_pit_path.exists():
        prev_pit_check = read_json(prev_pit_path)
        for d in prev_pit_check.get("details", []):
            if d.get("product_id"):
                pit_product_ids.add(d["product_id"])
    for pid in sorted(pit_product_ids):
        prev_faces = sorted(prev_by_product.get(pid, []), key=lambda r: int(r["rank_joint"]))
        curr_faces = sorted(curr_by_product.get(pid, []), key=lambda f: int(f["rank_joint"]))
        product_trajectory.append(
            {
                "product_id": pid,
                "prev_faces": [
                    {"face_key": r["face_key"], "slot_id": r["slot_id"], "layer_id": r["layer_id"],
                     "rank_click": int(r["rank_click"]), "rank_joint": int(r["rank_joint"]),
                     "conv_cal": float(r["conv_cal"])}
                    for r in prev_faces
                ],
                "curr_faces": [
                    {"face_key": f["face_key"], "slot_id": f["slot_id"], "layer_id": f["layer_id"],
                     "rank_click": int(f["rank_click"]), "rank_joint": int(f["rank_joint"]),
                     "conv_cal": round(float(f["conv_cal"]), 6)}
                    for f in curr_faces
                ],
            }
        )

    source_counts: dict[str, int] = {}
    for d in diff_rows:
        if d.get("match_status") == "matched":
            source_counts[d["change_source"]] = source_counts.get(d["change_source"], 0) + 1
    summary = {
        "prev_round": prev_round,
        "curr_round": curr_round,
        "prev_config_sha256": prev_config_sha,
        "curr_config_sha256": curr_config_sha,
        "config_version_changed": bool(curr_config_sha != prev_config_sha),
        "n_slots_matched": sum(1 for d in diff_rows if d.get("match_status") == "matched"),
        "n_slots_context_changed": sum(1 for d in diff_rows if d.get("context_changed")),
        "n_slots_bucket_caliber_shift": sum(1 for d in diff_rows if d.get("bucket_caliber_shift")),
        "change_source_counts": source_counts,
        "interpretation": (
            "本轮同时更换了分桶口径配置并调整了排面上下文；"
            "change_source 字段逐槽区分 layout（排面本身：商品/邻接/层高/曝光变化）"
            "与 feature_caliber（分桶边界/口径变化导致桶号漂移）。"
        ),
    }
    return {"summary": summary, "slot_diff": diff_rows, "product_trajectory": product_trajectory}


def round_diff_markdown(diff: dict[str, Any]) -> str:
    s = diff["summary"]
    lines = [
        f"# 轮次对照：{s['prev_round']} → {s['curr_round']}",
        "",
        f"- 配置版本变化：{s['config_version_changed']}（prev sha `{s['prev_config_sha256'][:12]}` / curr sha `{s['curr_config_sha256'][:12]}`）",
        f"- 匹配陈列位：{s['n_slots_matched']}；排面上下文变化槽位：{s['n_slots_context_changed']}；"
        f"因口径边界变化发生桶号漂移槽位：{s['n_slots_bucket_caliber_shift']}",
        f"- 变动来源计数：{json.dumps(s['change_source_counts'], ensure_ascii=False)}",
        "",
        "## 植入坑位商品跨轮轨迹",
    ]
    for t in diff["product_trajectory"]:
        lines.append(f"### {t['product_id']}")
        for tag, faces in (("上一轮", t["prev_faces"]), ("本轮", t["curr_faces"])):
            parts = [
                f"{x['face_key']}({x['layer_id']}) 点击第{x['rank_click']}/联合第{x['rank_joint']}/CVR校准{x['conv_cal']:.3f}"
                for x in faces
            ]
            lines.append(f"- {tag}：" + "；".join(parts) if parts else f"- {tag}：无在架排面")
        lines.append("")
    lines.append("## 槽位级变动（名次变化最大的前 15 项）")
    matched = [d for d in diff["slot_diff"] if d.get("match_status") == "matched"]
    matched.sort(key=lambda d: -abs(d["rank_joint_delta"]))
    lines.append("| 陈列位 | 商品变化 | 来源 | 点击名次 | 联合名次 | 联合Δ |")
    lines.append("|---|---|---|---|---|---|")
    for d in matched[:15]:
        prod_chg = f"{d['prev_product_id']}→{d['curr_product_id']}" if not d["same_product"] else d["curr_product_id"]
        lines.append(
            f"| {d['slot_id']} | {prod_chg} | {d['change_source']} | "
            f"{d['rank_click_prev']}→{d['rank_click_curr']} | "
            f"{d['rank_joint_prev']}→{d['rank_joint_curr']} | {d['rank_joint_delta']:+d} |"
        )
    return "\n".join(lines) + "\n"
