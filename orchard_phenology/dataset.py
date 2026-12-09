"""固定种子物候序列数据集构造与跨会话持久化。

覆盖地块、树体编号、逐周观测序列、有效观测与补齐段、每观测点唯一标识、
样本重复权重，并固定两种乱序分片与两种权重偏斜档位。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .config import CONFIG, DatasetConfig, ShardSpec, TierSpec


@dataclass
class PhenologyDataset:
    cfg: DatasetConfig
    # 样本（观测点周次）主表，按 sample_id 升序
    sample_ids: np.ndarray          # (N,) int64
    plot_ids: np.ndarray            # (N,) int32
    tree_ids: np.ndarray            # (N,) int32
    week_ids: np.ndarray            # (N,) int32
    labels: np.ndarray              # (N,) int32 物候期
    inputs: np.ndarray              # (N, T, F) float64 含补齐段
    valid_masks: np.ndarray         # (N, T) float64 1=有效观测 0=补齐/缺测
    is_rare: np.ndarray             # (N,) bool 稀有（关键物候）样本
    weights: dict[str, np.ndarray]  # tier -> (N,) int64 声明重复权重
    # (tier, shard) -> (M,) 出现次数流上的确定性排列，长度对应该档位权重总量
    shard_orders: dict[tuple[str, str], np.ndarray]
    plot_revision: dict[int, str]   # plot_id -> 内容修订哈希
    data_version: str

    @property
    def num_samples(self) -> int:
        return int(self.sample_ids.shape[0])

    def occurrence_stream(self, tier_name: str, shard_name: str) -> list[int]:
        """返回一个训练轮次的有效样本出现次数流：元素为 sample_id。

        先按声明权重把每个样本展开为整数次出现，再套用固定分片排列。
        """
        weights = self.weights[tier_name]
        repeated = np.repeat(self.sample_ids, weights)
        order = self.shard_orders[(tier_name, shard_name)]
        if order.shape[0] != repeated.shape[0]:
            raise ValueError("分片排列长度与权重展开后的出现次数不一致")
        return repeated[order].tolist()

    def weight_total(self, tier_name: str) -> int:
        return int(self.weights[tier_name].sum())

    def rare_weight_share(self, tier_name: str) -> float:
        weights = self.weights[tier_name]
        total = int(weights.sum())
        rare = int(weights[self.is_rare].sum())
        return rare / total


def _derive_rng(seed: int, tag: str) -> np.random.Generator:
    digest = hashlib.sha256(f"{seed}:{tag}".encode("utf-8")).digest()
    return np.random.default_rng(int.from_bytes(digest[:8], "little"))


def build_dataset(cfg: DatasetConfig | None = None) -> PhenologyDataset:
    cfg = cfg or CONFIG.dataset
    data_rng = _derive_rng(cfg.master_seed, "phenology-data")
    stage_rng = _derive_rng(cfg.master_seed, "stage")
    miss_rng = _derive_rng(cfg.master_seed, "missing")

    sample_ids: list[int] = []
    plot_ids: list[int] = []
    tree_ids: list[int] = []
    week_ids: list[int] = []
    labels: list[int] = []
    inputs: list[np.ndarray] = []
    valid_masks: list[np.ndarray] = []
    is_rare: list[bool] = []
    plot_revision: dict[int, str] = {}

    lookback = cfg.lookback
    feature_dim = cfg.input_dim
    next_id = 0

    for plot in range(cfg.num_plots):
        plot_week_measure: list[float] = []
        for tree in range(cfg.trees_per_plot):
            # 每棵树一条逐周物候轨迹：阶段在周次上单调推进并带噪声
            boundary = np.sort(
                stage_rng.uniform(2, cfg.num_weeks - 2, size=cfg.num_classes - 1)
            )
            base_growth = data_rng.normal(0.0, 0.05, size=cfg.num_weeks)
            growth = np.cumsum(base_growth)
            growth = (growth - growth.mean()) / (growth.std() + 1e-12)

            valid_week = np.ones(cfg.num_weeks, dtype=bool)
            for week in range(cfg.num_weeks):
                # 保证首尾周有效，避免整条轨迹不可用
                if 0 < week < cfg.num_weeks - 1 and miss_rng.random() < cfg.invalid_prob:
                    valid_week[week] = False

            stages = np.zeros(cfg.num_weeks, dtype=np.int64)
            for week in range(cfg.num_weeks):
                stage = 0
                for edge in boundary:
                    if week >= edge:
                        stage += 1
                stages[week] = min(stage, cfg.num_classes - 1)

            for week in range(cfg.num_weeks):
                if not valid_week[week]:
                    continue
                start = max(0, week - lookback + 1)
                seq = np.zeros((lookback, feature_dim), dtype=np.float64)
                mask = np.zeros(lookback, dtype=np.float64)
                # 只收集回看窗口内真正有效的历史周，再整体右对齐：
                # 缺测周不占位，补齐零槽全部落在序列左侧，末步恒为当前观测。
                valid_hist = [w for w in range(start, week + 1)
                              if valid_week[w]]
                pad = lookback - len(valid_hist)
                for slot, hist_week in enumerate(valid_hist):
                    target = pad + slot
                    mask[target] = 1.0
                    seq[target, 0] = hist_week / max(1, cfg.num_weeks - 1)
                    seq[target, 1] = growth[hist_week]
                    # 列 2 为补齐标记，列 3..3+C-1 为物候 one-hot，互不别名
                    seq[target, 2] = 0.0
                    prev_stage = stages[hist_week - 1] if hist_week > 0 else 0
                    seq[target, 3 + prev_stage] = 1.0
                for target in range(pad):
                    seq[target, 2] = 1.0

                sample_ids.append(next_id)
                plot_ids.append(plot)
                tree_ids.append(tree)
                week_ids.append(week)
                labels.append(int(stages[week]))
                inputs.append(seq)
                valid_masks.append(mask)
                # 开花期（类别 2）样本天然稀缺，标记为关键稀有物候
                is_rare.append(bool(stages[week] == 2))
                next_id += 1

            plot_week_measure.append(float(growth.sum()))
        plot_revision[plot] = hashlib.sha256(
            np.array(plot_week_measure, dtype=np.float64).tobytes()
        ).hexdigest()[:16]

    ds = PhenologyDataset(
        cfg=cfg,
        sample_ids=np.asarray(sample_ids, dtype=np.int64),
        plot_ids=np.asarray(plot_ids, dtype=np.int32),
        tree_ids=np.asarray(tree_ids, dtype=np.int32),
        week_ids=np.asarray(week_ids, dtype=np.int32),
        labels=np.asarray(labels, dtype=np.int64),
        inputs=np.stack(inputs).astype(np.float64),
        valid_masks=np.stack(valid_masks).astype(np.float64),
        is_rare=np.asarray(is_rare, dtype=bool),
        weights={},
        shard_orders={},
        plot_revision=plot_revision,
        data_version="",
    )
    ds.weights = {tier.name: _build_weights(ds, tier) for tier in CONFIG.tiers}
    # 每个权重档位各自生成确定性排列，排列长度严格等于该档位权重总量，
    # 避免跨档位长度错配；同一档位内两种分片均为完整置换。
    ds.shard_orders = {}
    for tier in CONFIG.tiers:
        total = int(ds.weights[tier.name].sum())
        for shard in CONFIG.shards:
            ds.shard_orders[(tier.name, shard.name)] = _build_shard_order(
                total, shard
            )
    ds.data_version = hashlib.sha256(
        np.concatenate([ds.sample_ids, ds.labels, ds.inputs.ravel()[:2048]]).tobytes()
    ).hexdigest()[:16]
    return ds


def _build_weights(ds: PhenologyDataset, tier: TierSpec) -> np.ndarray:
    rng = _derive_rng(tier.seed, f"weights-{tier.name}")
    weights = np.empty(ds.num_samples, dtype=np.int64)
    common = np.asarray(tier.common_weights, dtype=np.int64)
    rare = np.asarray(tier.rare_weights, dtype=np.int64)
    for idx in range(ds.num_samples):
        pool = rare if ds.is_rare[idx] else common
        weights[idx] = int(pool[rng.integers(0, len(pool))])
    return weights


def _build_shard_order(total: int, shard: ShardSpec) -> np.ndarray:
    rng = _derive_rng(shard.seed, f"shard-{shard.kind}")
    positions = np.arange(total, dtype=np.int64)
    if shard.kind == "block":
        blocks = [positions[i:i + shard.block_size]
                  for i in range(0, total, shard.block_size)]
        block_index = np.arange(len(blocks))
        rng.shuffle(block_index)
        return np.concatenate([blocks[b] for b in block_index])
    if shard.kind == "interleave":
        # 固定步长交织后再对交织带做确定性乱序，等价于另一种乱序分片
        step = max(2, total // shard.block_size)
        bands = [positions[k::step] for k in range(step)]
        band_index = np.arange(len(bands))
        rng.shuffle(band_index)
        return np.concatenate([bands[b] for b in band_index])
    raise ValueError(f"未知分片方案: {shard.kind}")


def save_dataset(ds: PhenologyDataset, out_dir: str | Path) -> Path:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    arrays = {
        "sample_ids": ds.sample_ids,
        "plot_ids": ds.plot_ids,
        "tree_ids": ds.tree_ids,
        "week_ids": ds.week_ids,
        "labels": ds.labels,
        "inputs": ds.inputs,
        "valid_masks": ds.valid_masks,
        "is_rare": ds.is_rare,
    }
    for tier, weights in ds.weights.items():
        arrays[f"weights_{tier}"] = weights
    for (tier_name, shard_name), order in ds.shard_orders.items():
        arrays[f"shard_{tier_name}_{shard_name}"] = order
    np.savez_compressed(out / "dataset.npz", **arrays)
    meta = {
        "config": {
            "master_seed": ds.cfg.master_seed,
            "num_plots": ds.cfg.num_plots,
            "trees_per_plot": ds.cfg.trees_per_plot,
            "num_weeks": ds.cfg.num_weeks,
            "lookback": ds.cfg.lookback,
            "input_dim": ds.cfg.input_dim,
            "num_classes": ds.cfg.num_classes,
            "window_capacity": ds.cfg.window_capacity,
            "hidden_dim": ds.cfg.hidden_dim,
        },
        "data_version": ds.data_version,
        "plot_revision": {str(k): v for k, v in ds.plot_revision.items()},
        "tiers": list(ds.weights.keys()),
        "shard_keys": [f"{tier}:{shard}" for tier, shard in ds.shard_orders],
        "rare_weight_share": {
            tier: ds.rare_weight_share(tier) for tier in ds.weights
        },
    }
    with (out / "dataset_meta.json").open("w", encoding="utf-8") as fh:
        json.dump(meta, fh, ensure_ascii=False, indent=2, sort_keys=True)
    return out


def load_dataset(in_dir: str | Path) -> PhenologyDataset:
    base = Path(in_dir)
    with (base / "dataset_meta.json").open("r", encoding="utf-8") as fh:
        meta = json.load(fh)
    raw = np.load(base / "dataset.npz", allow_pickle=False)
    cfg = DatasetConfig(
        master_seed=meta["config"]["master_seed"],
        num_plots=meta["config"]["num_plots"],
        trees_per_plot=meta["config"]["trees_per_plot"],
        num_weeks=meta["config"]["num_weeks"],
        lookback=meta["config"]["lookback"],
        input_dim=meta["config"]["input_dim"],
        num_classes=meta["config"]["num_classes"],
        window_capacity=meta["config"]["window_capacity"],
        hidden_dim=meta["config"]["hidden_dim"],
    )
    weights = {tier: raw[f"weights_{tier}"] for tier in meta["tiers"]}
    shard_orders = {}
    for composite in meta["shard_keys"]:
        tier_name, shard_name = composite.split(":", 1)
        shard_orders[(tier_name, shard_name)] = raw[
            f"shard_{tier_name}_{shard_name}"
        ]
    return PhenologyDataset(
        cfg=cfg,
        sample_ids=raw["sample_ids"],
        plot_ids=raw["plot_ids"],
        tree_ids=raw["tree_ids"],
        week_ids=raw["week_ids"],
        labels=raw["labels"],
        inputs=raw["inputs"],
        valid_masks=raw["valid_masks"],
        is_rare=raw["is_rare"],
        weights=weights,
        shard_orders=shard_orders,
        plot_revision={int(k): v for k, v in meta["plot_revision"].items()},
        data_version=meta["data_version"],
    )
