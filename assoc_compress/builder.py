"""按地物行构建候选关联集合，并完成引用完整性校验。

输入为生成器产出的地物列表、定位轨迹（帧时刻）与逐帧相机观测记录；
原始候选只携带 ``(地物编号, 观测编号, 置信度)``，本模块通过观测记录
补全帧号与观测时刻，形成每条关联的完整字段。

引用无法解析时返回 ``E_REF``，诊断 details 中给出全部缺失引用编号。
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .errors import Diagnostic, E_REF, error_diagnostic
from .generator import SurveyDataset


@dataclass
class AssociationSet:
    """构建后的候选关联（保持原始观测顺序的散落布局）。"""

    n_features: int
    feature_id: np.ndarray  # (R,) 地物编号，按地物表行序
    feature_code: np.ndarray  # (R,) 地物编码
    row_topk: np.ndarray  # (R,) 每行保留上限
    row: np.ndarray  # (N,) 关联所属地物行下标
    fid: np.ndarray  # (N,) 地物编号
    oid: np.ndarray  # (N,) 观测编号
    frame: np.ndarray  # (N,) 帧号
    conf: np.ndarray  # (N,) 置信度
    obs_time: np.ndarray  # (N,) 观测时刻（来自轨迹）
    src_pos: np.ndarray  # (N,) 原始散落数组中的位置
    row_counts: np.ndarray  # (R,) 每行候选总数（空行为 0）
    obs_id: np.ndarray  # (O,) 观测编号表
    obs_frame: np.ndarray  # (O,) 观测所属帧
    frame_id: np.ndarray  # (T,) 帧编号表
    frame_time: np.ndarray  # (T,) 帧时刻

    @property
    def n_candidates(self) -> int:
        return int(len(self.conf))


@dataclass
class BuildResult:
    ok: bool
    associations: AssociationSet | None = None
    diagnostics: list[Diagnostic] = field(default_factory=list)
    error_code: str | None = None


def build_associations(dataset: SurveyDataset) -> BuildResult:
    """构建按地物行组织的候选关联；引用缺失时返回 E_REF。"""

    diagnostics: list[Diagnostic] = []
    feature_id = np.asarray(dataset.feature_id, dtype=np.int64)
    obs_id = np.asarray(dataset.obs_id, dtype=np.int64)
    frame_id = np.asarray(dataset.frame_id, dtype=np.int64)
    cand_fid = np.asarray(dataset.cand_fid, dtype=np.int64)
    cand_oid = np.asarray(dataset.cand_oid, dtype=np.int64)

    fid_to_row: dict[int, int] = {int(fid_value): i for i, fid_value in enumerate(feature_id)}
    oid_to_obs: dict[int, int] = {int(obs_value): i for i, obs_value in enumerate(obs_id)}
    frame_to_idx: dict[int, int] = {int(frame_value): i for i, frame_value in enumerate(frame_id)}

    missing_feature_ids = sorted(
        {int(value) for value in cand_fid if int(value) not in fid_to_row}
    )
    missing_observation_ids = sorted(
        {int(value) for value in cand_oid if int(value) not in oid_to_obs}
    )

    missing_frame_ids: set[int] = set()
    for frame_value in np.asarray(dataset.obs_frame, dtype=np.int64):
        if int(frame_value) not in frame_to_idx:
            missing_frame_ids.add(int(frame_value))
    for obs_value in cand_oid:
        obs_index = oid_to_obs.get(int(obs_value))
        if obs_index is None:
            continue
        referenced_frame = int(dataset.obs_frame[obs_index])
        if referenced_frame not in frame_to_idx:
            missing_frame_ids.add(referenced_frame)
    missing_frame_ids = sorted(missing_frame_ids)

    if missing_feature_ids or missing_observation_ids or missing_frame_ids:
        details = {
            "missing_feature_ids": missing_feature_ids,
            "missing_observation_ids": missing_observation_ids,
            "missing_frame_ids": missing_frame_ids,
            "n_candidates": int(len(cand_fid)),
        }
        diagnostics.append(
            error_diagnostic(
                E_REF,
                "候选关联引用无法解析：存在缺失的地物/观测/帧引用，终止压缩构建",
                **details,
            )
        )
        return BuildResult(ok=False, associations=None, diagnostics=diagnostics, error_code=E_REF)

    n_candidates = int(len(cand_fid))
    rows = np.empty(n_candidates, dtype=np.int64)
    frames = np.empty(n_candidates, dtype=np.int64)
    obs_times = np.empty(n_candidates, dtype=np.float64)
    for index in range(n_candidates):
        feature_value = int(cand_fid[index])
        obs_value = int(cand_oid[index])
        rows[index] = fid_to_row[feature_value]
        obs_index = oid_to_obs[obs_value]
        frame_value = int(dataset.obs_frame[obs_index])
        frames[index] = frame_value
        obs_times[index] = float(dataset.frame_time[frame_to_idx[frame_value]])

    row_counts = np.bincount(rows, minlength=dataset.n_features).astype(np.int64)

    # 重复 (地物, 观测) 对不影响压缩，但作为警告进入诊断，便于技术员核对输入。
    if n_candidates > 1:
        pair_key = cand_fid.astype(np.int64) * (len(obs_id) + 1) + cand_oid.astype(np.int64)
        unique_pairs = np.unique(pair_key)
        if int(unique_pairs.size) < n_candidates:
            diagnostics.append(
                Diagnostic(
                    code="W_DUP_PAIR",
                    severity="warning",
                    message="候选集合中存在重复的 (地物编号, 观测编号) 关联对",
                    details={
                        "n_candidates": n_candidates,
                        "n_unique_pairs": int(unique_pairs.size),
                        "n_duplicate_rows": n_candidates - int(unique_pairs.size),
                    },
                )
            )

    associations = AssociationSet(
        n_features=dataset.n_features,
        feature_id=feature_id,
        feature_code=np.asarray(dataset.feature_code),
        row_topk=np.asarray(dataset.row_topk, dtype=np.int64),
        row=rows,
        fid=cand_fid.copy(),
        oid=cand_oid.copy(),
        frame=frames,
        conf=np.asarray(dataset.cand_conf, dtype=np.float64).copy(),
        obs_time=obs_times,
        src_pos=np.arange(n_candidates, dtype=np.int64),
        row_counts=row_counts,
        obs_id=obs_id,
        obs_frame=np.asarray(dataset.obs_frame, dtype=np.int64),
        frame_id=frame_id,
        frame_time=np.asarray(dataset.frame_time, dtype=np.float64),
    )
    return BuildResult(ok=True, associations=associations, diagnostics=diagnostics)

