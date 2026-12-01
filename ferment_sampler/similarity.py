"""温度曲线相似群判定与冗余降权。"""

import numpy as np

from .config import Config
from .data import minmax_normalize


class _UnionFind:
    def __init__(self, n: int):
        self.parent = list(range(n))

    def find(self, x: int) -> int:
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: int, b: int) -> None:
        root_a, root_b = self.find(a), self.find(b)
        if root_a != root_b:
            self.parent[root_b] = root_a


class SimilarityIndex:
    """在最小最大归一化特征上预计算两两距离并划分同群。

    分群在首次构建时冻结：距离低于阈值的批次先连边，再以并查集做
    连通闭包，保证后续轮次对“同群”的判定保持一致、可复读。
    """

    def __init__(self, batch_ids: list[str], raw_features: np.ndarray,
                 config: Config):
        self.batch_ids = list(batch_ids)
        self.index = {bid: i for i, bid in enumerate(self.batch_ids)}
        normalized = minmax_normalize(raw_features)
        diff = normalized[:, None, :] - normalized[None, :, :]
        self.distances = np.sqrt((diff ** 2).sum(axis=2))
        n = len(self.batch_ids)
        uf = _UnionFind(n)
        for i in range(n):
            for j in range(i + 1, n):
                if self.distances[i, j] < config.similarity_threshold:
                    uf.union(i, j)
        roots = [uf.find(i) for i in range(n)]
        self.group_of = {bid: roots[i] for i, bid in enumerate(self.batch_ids)}
        self.groups: dict[int, list[str]] = {}
        for bid, root in self.group_of.items():
            self.groups.setdefault(root, []).append(bid)
        for members in self.groups.values():
            members.sort()

    def distance(self, a: str, b: str) -> float:
        return float(self.distances[self.index[a], self.index[b]])

    def direct_references(self, candidate: str, eligible: set[str]) -> list[str]:
        """同群且与候选直连距离低于阈值、当前可作参照的批次。"""
        root = self.group_of[candidate]
        result = []
        i = self.index[candidate]
        for bid in self.groups[root]:
            if bid == candidate or bid not in eligible:
                continue
            result.append(bid)
        return sorted(result)

    def apply_penalty(self, candidate: str, raw_score: float,
                      labeled_set: set[str],
                      score_history: dict[str, float],
                      config: Config) -> dict:
        """按同群内已入选/已评定参照的历史查询分数施加冗余惩罚。"""
        references = []
        penalty = 0.0
        i = self.index[candidate]
        for ref_id in self.direct_references(candidate, labeled_set):
            distance = float(self.distances[i, self.index[ref_id]])
            if distance >= config.similarity_threshold:
                continue
            ref_score = max(0.0, float(score_history.get(ref_id, 0.0)))
            similarity = 1.0 - distance
            contribution = config.redundancy_weight * similarity * ref_score
            penalty += contribution
            references.append({
                "reference_batch": ref_id,
                "distance": round(distance, 6),
                "reference_score": round(ref_score, 6),
                "contribution": round(contribution, 6),
            })
        penalized = max(0.0, raw_score - penalty)
        return {
            "batch_id": candidate,
            "raw_score": round(raw_score, 6),
            "penalty": round(penalty, 6),
            "penalized_score": round(penalized, 6),
            "group_id": self.group_of[candidate],
            "references": references,
            "downweighted": bool(references),
        }
