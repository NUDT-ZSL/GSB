"""职位-技能需求矩阵（NumPy）：原始计数归集、按职位分别归一化、低支持降权。

关键口径：
- 矩阵行 = 职位，列 = 技能目录；同一技能被多个职位要求时在不同行保留各自权重，
  绝不跨职位合并。
- 归一化按行（每个职位自身的需求强度总量）做份额归一：``weight[j,s] = adjusted[j,s] /
  sum_s adjusted[j,s]``，每行权重和为 1。
- 降权规则（可配置）：需求边原始计数为“孤立单次出现”（``raw_count <=
  isolated_single_count``，默认 1）且 ``raw_count < min_support`` 时，调整计数
  ``adjusted = raw_count * low_support_discount``，边保留但权重降低；每条降权边
  输出完整原因。其余低于最小支持数但非孤立单次的边仅标记 support_warning，不降权。
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .config import Config
from .model import DemandEdge, SnapshotData


@dataclass
class Downgrade:
    edge_id: str
    job: str
    skill: str
    raw_count: int
    min_support: int
    isolated_single_count: int
    discount: float
    adjusted_count: float
    reason: str

    def to_dict(self) -> dict:
        return {
            "edge_id": self.edge_id,
            "job": self.job,
            "skill": self.skill,
            "raw_count": self.raw_count,
            "min_support": self.min_support,
            "isolated_single_count": self.isolated_single_count,
            "discount": self.discount,
            "adjusted_count": self.adjusted_count,
            "downweighted": True,
            "reason": self.reason,
        }


@dataclass
class SupportFlag:
    edge_id: str
    job: str
    skill: str
    raw_count: int
    min_support: int
    downweighted: bool
    reason: str

    def to_dict(self) -> dict:
        return {
            "edge_id": self.edge_id, "job": self.job, "skill": self.skill,
            "raw_count": self.raw_count, "min_support": self.min_support,
            "downweighted": self.downweighted, "reason": self.reason,
        }


@dataclass
class DemandMatrix:
    jobs: list[str]
    skills: list[str]
    raw: np.ndarray
    adjusted: np.ndarray
    weight: np.ndarray
    raw_share: np.ndarray
    edge_map: dict[tuple[str, str], DemandEdge]
    downgrades: list[Downgrade] = field(default_factory=list)
    support_flags: list[SupportFlag] = field(default_factory=list)

    def _j_index(self, job: str) -> int:
        return self.jobs.index(job)

    def _s_index(self, skill: str) -> int:
        return self.skills.index(skill)

    def edge(self, job: str, skill: str) -> DemandEdge | None:
        return self.edge_map.get((job, skill))

    def raw_count(self, job: str, skill: str) -> int:
        edge = self.edge(job, skill)
        return edge.raw_count if edge else 0

    def adjusted_count(self, job: str, skill: str) -> float:
        return float(self.adjusted[self._j_index(job), self._s_index(skill)])

    def weight_of(self, job: str, skill: str) -> float:
        """目标职位下该技能的归一化需求权重（降权后、行归一）。"""
        return float(self.weight[self._j_index(job), self._s_index(skill)])

    def raw_share_of(self, job: str, skill: str) -> float:
        return float(self.raw_share[self._j_index(job), self._s_index(skill)])

    def demand_percentile(self, job: str, skill: str) -> float:
        """该技能权重在本职位全部需求技能中的分位（<= 当前权重的占比，0..1）。"""
        j = self._j_index(job)
        row = self.weight[j]
        demanded_mask = self.adjusted[j] > 0
        if not demanded_mask.any():
            return 0.0
        value = float(row[self._s_index(skill)])
        values = row[demanded_mask]
        return float(np.mean(values <= value + 1e-12))

    def job_demand_rows(self, job: str) -> list[dict]:
        """按权重降序列出某职位的全部需求边及分项数值。"""
        j = self._j_index(job)
        rows = []
        for s_idx, skill in enumerate(self.skills):
            if self.adjusted[j, s_idx] <= 0:
                continue
            edge = self.edge_map[(job, skill)]
            rows.append({
                "job": job,
                "skill": skill,
                "edge_id": edge.id,
                "raw_count": edge.raw_count,
                "adjusted_count": float(self.adjusted[j, s_idx]),
                "raw_share": float(self.raw_share[j, s_idx]),
                "weight": float(self.weight[j, s_idx]),
                "demand_percentile": self.demand_percentile(job, skill),
                "downweighted": any(d.edge_id == edge.id for d in self.downgrades),
                "source": edge.source,
            })
        rows.sort(key=lambda r: (-r["weight"], r["skill"]))
        return rows

    def to_dict(self) -> dict:
        return {
            "jobs": self.jobs,
            "skills": self.skills,
            "matrix": {
                "raw": self.raw.tolist(),
                "adjusted": self.adjusted.tolist(),
                "weight": [[round(float(v), 8) for v in row] for row in self.weight],
                "raw_share": [[round(float(v), 8) for v in row] for row in self.raw_share],
            },
            "downgrade_list": [d.to_dict() for d in self.downgrades],
            "support_flags": [f.to_dict() for f in self.support_flags],
        }


def build_demand_matrix(data: SnapshotData) -> DemandMatrix:
    config = data.config
    jobs = sorted(j.id for j in data.jobs)
    skills = sorted(s.id for s in data.skills)
    j_idx = {j: i for i, j in enumerate(jobs)}
    s_idx = {s: i for i, s in enumerate(skills)}

    raw = np.zeros((len(jobs), len(skills)), dtype=np.int64)
    adjusted = np.zeros((len(jobs), len(skills)), dtype=np.float64)
    edge_map: dict[tuple[str, str], DemandEdge] = {}
    downgrades: list[Downgrade] = []
    flags: list[SupportFlag] = []

    for edge in data.demand_edges:
        j, s = edge.job, edge.skill
        raw[j_idx[j], s_idx[s]] = edge.raw_count
        edge_map[(j, s)] = edge
        is_isolated_single = edge.raw_count <= config.isolated_single_count
        below_min = edge.raw_count < config.min_support
        if is_isolated_single and below_min:
            adj = edge.raw_count * config.low_support_discount
            adjusted[j_idx[j], s_idx[s]] = adj
            reason = (
                f"需求边 {edge.id}（{data.job_name(j)} / {data.skill_name(s)}）原始计数 "
                f"raw_count={edge.raw_count}，属于孤立单次出现（<= "
                f"isolated_single_count={config.isolated_single_count}）且低于可配置最小支持数 "
                f"min_support={config.min_support}；按降权系数 "
                f"low_support_discount={config.low_support_discount} 将调整计数降为 {adj:g}，"
                f"该边仍保留在需求矩阵中。"
            )
            downgrades.append(Downgrade(
                edge_id=edge.id, job=j, skill=s, raw_count=edge.raw_count,
                min_support=config.min_support,
                isolated_single_count=config.isolated_single_count,
                discount=config.low_support_discount, adjusted_count=adj, reason=reason,
            ))
            flags.append(SupportFlag(
                edge_id=edge.id, job=j, skill=s, raw_count=edge.raw_count,
                min_support=config.min_support, downweighted=True, reason=reason,
            ))
        else:
            adjusted[j_idx[j], s_idx[s]] = float(edge.raw_count)
            if below_min:
                reason = (
                    f"需求边 {edge.id} 原始计数 {edge.raw_count} 低于 min_support="
                    f"{config.min_support}，但不是孤立单次出现（> "
                    f"isolated_single_count={config.isolated_single_count}），"
                    f"按规则仅标记低支持提示、不做降权。"
                )
                flags.append(SupportFlag(
                    edge_id=edge.id, job=j, skill=s, raw_count=edge.raw_count,
                    min_support=config.min_support, downweighted=False, reason=reason,
                ))

    row_totals_adj = adjusted.sum(axis=1, keepdims=True)
    row_totals_raw = raw.sum(axis=1, keepdims=True).astype(np.float64)
    weight = np.divide(adjusted, row_totals_adj, out=np.zeros_like(adjusted),
                       where=row_totals_adj > 0)
    raw_share = np.divide(raw.astype(np.float64), row_totals_raw,
                          out=np.zeros_like(raw, dtype=np.float64), where=row_totals_raw > 0)

    return DemandMatrix(
        jobs=jobs, skills=skills, raw=raw, adjusted=adjusted, weight=weight,
        raw_share=raw_share, edge_map=edge_map, downgrades=downgrades, support_flags=flags,
    )
