"""固定整数种子语料生成器。

每页是一段变长的有效文本行序列：
  - 唯一标识 page_id、扫描批次 batch_id
  - 行级特征 features（紧凑 CSR 存储，补齐行不进入语料本体）
  - 老化等级标签 label
  - 有效行数 / 桶补齐后行数与有效行掩码
  - 可能重复出现的投递记录 deliveries（含补传副本）

同一种子与参数重建的语料逐字节一致，可独立复算。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .config import Config
from .rng import SplitMix64, stable_fingerprint

VALID_DTYPE = np.float32
LABEL_DTYPE = np.int8
OFFSET_DTYPE = np.int64
DELIVERY_DTYPE = np.int64


@dataclass
class Pages:
    """紧凑存储的页集合（CSR：offsets 切分 features）。"""

    page_ids: np.ndarray          # int64 唯一标识
    batch_ids: np.ndarray         # int64 扫描批次
    labels: np.ndarray            # int8 老化等级
    offsets: np.ndarray           # int64 长度 n_pages+1
    features: np.ndarray          # float32 全部有效行拼接
    lengths: np.ndarray           # int64 每页有效行数

    def __post_init__(self):
        self.n_pages = int(self.page_ids.shape[0])

    def page_length(self, page_index: int) -> int:
        return int(self.lengths[page_index])

    def page_features(self, page_index: int) -> np.ndarray:
        start = int(self.offsets[page_index])
        end = int(self.offsets[page_index + 1])
        return self.features[start:end]

    def page_tensor(self, page_index: int, padded_length: int) -> np.ndarray:
        """返回补齐后的行特征矩阵与有效行掩码；补齐位为零且掩码为 False。"""
        feats = self.page_features(page_index).reshape(-1, self.features.shape[1])
        n_valid, n_feat = feats.shape
        if padded_length < n_valid:
            raise ValueError("补齐长度不能小于有效行数")
        out = np.zeros((padded_length, n_feat), dtype=VALID_DTYPE)
        mask = np.zeros(padded_length, dtype=bool)
        out[:n_valid] = feats
        mask[:n_valid] = True
        return out, mask


@dataclass
class Corpus:
    config: Config
    pages: Pages
    bucket_of_page: np.ndarray     # int64 每页所属桶
    bucket_max_len: np.ndarray     # int64 每个桶补齐到的长度
    pages_in_bucket: tuple[np.ndarray, ...]  # 桶内页索引（按页标识顺序）
    deliveries: np.ndarray         # int64 投递流（页标识，重复即重复投递）
    first_seen: np.ndarray         # int64 每个唯一页在投递流中的首次位置
    delivery_weight: np.ndarray    # float64 每次投递声明计权（首次1，补传0）
    n_duplicate_deliveries: int

    @property
    def n_pages(self) -> int:
        return self.pages.n_pages

    def padded_length_of(self, page_index: int) -> int:
        return int(self.bucket_max_len[self.bucket_of_page[page_index]])

    def valid_ratio_of(self, page_index: int) -> float:
        return self.pages.page_length(page_index) / self.padded_length_of(page_index)

    def high_padding_pages(self) -> np.ndarray:
        """有效行位占比不足 25% 的高补齐页索引。"""
        if self.n_pages == 0:
            return np.empty(0, dtype=np.int64)
        ratios = self.pages.lengths / self.bucket_max_len[self.bucket_of_page]
        from .config import TOLERANCES

        return np.flatnonzero(
            ratios < TOLERANCES["valid_ratio_threshold"]
        ).astype(np.int64)

    def canonical_window_of(self, page_index: int, accum_pages: int) -> int:
        """按页标识顺序复算该页所属的累积窗口，不依赖训练运行记录。"""
        if accum_pages <= 0:
            raise ValueError("累积窗口必须为正")
        return int(page_index) // int(accum_pages)

    def fingerprint(self) -> int:
        parts = [
            self.pages.page_ids,
            self.pages.batch_ids,
            self.pages.labels,
            self.pages.offsets,
            self.pages.features,
            self.pages.lengths,
            self.bucket_of_page,
            self.deliveries,
            self.delivery_weight,
        ]
        digest = stable_fingerprint(repr(self.config))
        for part in parts:
            digest ^= stable_fingerprint(part, seed=digest)
        return digest
def _draw_length(rng: SplitMix64, kind: str) -> int:
    if kind == "high_padding":
        # 高补齐短页：1~3 行，宽桶补齐到 16 行后有效占比 6.25%~18.75%
        return rng.randint(1, 4)
    if kind == "short":
        # 普通短页：4~9 行
        return rng.randint(4, 10)
    # 普通页：10~32 行
    return rng.randint(10, MAX_LENGTH_BOUND)


MAX_LENGTH_BOUND = 33


def _build_pages(cfg: Config) -> Pages:
    rng = SplitMix64(cfg.seed * 1_000_003 + 17)
    n = cfg.n_pages
    page_ids = np.arange(n, dtype=OFFSET_DTYPE)
    batch_ids = (page_ids // 50).astype(OFFSET_DTYPE)
    labels = np.empty(n, dtype=LABEL_DTYPE)
    lengths = np.empty(n, dtype=OFFSET_DTYPE)

    all_features: list[np.ndarray] = []
    offsets = [0]
    n_high = int(round(n * cfg.high_padding_fraction))
    n_short = int(round(n * cfg.short_page_fraction))
    # 类别顺序先打乱，保证高补齐页在页标识空间内均匀散布而非聚集。
    kind_order = (
        ["high_padding"] * n_high
        + ["short"] * n_short
        + ["normal"] * max(0, n - n_high - n_short)
    )
    if kind_order:
        perm = rng.permutation(len(kind_order))
        kind_order = [kind_order[int(pi)] for pi in perm]
    for index in range(n):
        kind = kind_order[index]
        length = _draw_length(rng, kind)
        lengths[index] = length
        labels[index] = rng.randint(0, cfg.n_classes)
        # 特征含标签相关偏移，保证损失非退化、模型可学习
        base = labels[index] * 0.25
        block = (
            base
            + rng.gaussian_fill((length, cfg.n_features), 0.0, 1.0) * 0.5
        ).astype(VALID_DTYPE)
        all_features.append(block)
        offsets.append(offsets[-1] + length)

    features = (
        np.concatenate(all_features, axis=0)
        if all_features
        else np.empty((0, cfg.n_features), dtype=VALID_DTYPE)
    )
    return Pages(
        page_ids=page_ids,
        batch_ids=batch_ids,
        labels=labels,
        offsets=np.asarray(offsets, dtype=OFFSET_DTYPE),
        features=features,
        lengths=lengths,
    )


def _assign_buckets(cfg: Config, lengths: np.ndarray):
    upper = np.asarray(cfg.bucket_upper, dtype=np.int64)
    bucket_of_page = np.full(lengths.shape[0], -1, dtype=np.int64)
    for bucket_index, bound in enumerate(upper):
        members = np.flatnonzero((lengths <= bound) & (bucket_of_page < 0))
        bucket_of_page[members] = bucket_index
    if np.any(bucket_of_page < 0):
        raise ValueError("存在超出最大桶宽的页，无法补齐")
    # 桶宽补齐：固定补齐到该桶的桶宽上界，而非桶内实际最长页。
    # 这样补齐位数量只由桶宽决定，便于复算，且所有补齐位由掩码排除。
    bucket_max_len = upper.astype(np.int64).copy()
    pages_in_bucket = []
    for bucket_index in range(len(upper)):
        members = np.flatnonzero(bucket_of_page == bucket_index).astype(np.int64)
        pages_in_bucket.append(members)
    return bucket_of_page, bucket_max_len, tuple(pages_in_bucket)


def _build_deliveries(cfg: Config) -> tuple[np.ndarray, int]:
    rng = SplitMix64(cfg.seed * 7_919 + 101)
    n = cfg.n_pages
    if n == 0:
        return np.empty(0, dtype=DELIVERY_DTYPE), 0
    if cfg.delivery == "in_order":
        base = np.arange(n, dtype=DELIVERY_DTYPE)
    elif cfg.delivery == "shuffle":
        base = rng.permutation(n).astype(DELIVERY_DTYPE)
    elif cfg.delivery == "block_shuffle":
        block = max(cfg.microbatch_size, 2)
        order = []
        for start in range(0, n, block):
            chunk = list(range(start, min(n, start + block)))
            for i in range(len(chunk) - 1, 0, -1):
                j = rng.next_u64() % (i + 1)
                chunk[i], chunk[j] = chunk[j], chunk[i]
            order.extend(chunk)
        base = np.asarray(order, dtype=DELIVERY_DTYPE)
    elif cfg.delivery == "duplicate_heavy":
        base = rng.permutation(n).astype(DELIVERY_DTYPE)
    else:
        raise ValueError(f"未知投递方案: {cfg.delivery}")

    n_dup = int(round(n * cfg.duplicate_fraction))
    if n_dup and cfg.delivery == "duplicate_heavy":
        n_dup = max(n_dup, max(1, n // 10))
    if n_dup == 0:
        return base, 0
    duplicated = rng.permutation(n)[:n_dup].astype(DELIVERY_DTYPE)
    stream = base.tolist()
    for page_index in duplicated:
        insert_at = rng.randint(0, len(stream) + 1)
        stream.insert(insert_at, int(page_index))
    return np.asarray(stream, dtype=DELIVERY_DTYPE), int(n_dup)


def build_corpus(cfg: Config) -> Corpus:
    pages = _build_pages(cfg)
    bucket_of_page, bucket_max_len, pages_in_bucket = _assign_buckets(
        cfg, pages.lengths
    )
    deliveries, n_dup = _build_deliveries(cfg)

    first_seen = np.full(cfg.n_pages, -1, dtype=np.int64)
    delivery_weight = np.zeros(deliveries.shape[0], dtype=np.float64)
    for position, page_index in enumerate(deliveries):
        page_index = int(page_index)
        if first_seen[page_index] < 0:
            first_seen[page_index] = position
            delivery_weight[position] = 1.0

    return Corpus(
        config=cfg,
        pages=pages,
        bucket_of_page=bucket_of_page,
        bucket_max_len=bucket_max_len,
        pages_in_bucket=pages_in_bucket,
        deliveries=deliveries,
        first_seen=first_seen,
        delivery_weight=delivery_weight,
        n_duplicate_deliveries=n_dup,
    )
