"""固定种子的合成测区候选关联生成器。

生成内容：

- 点云地物列表（编号、编码、三维坐标）；
- 定位轨迹（逐帧编号、观测时刻、位姿）；
- 逐帧相机观测记录（观测编号、所属帧、像平面坐标）；
- 按观测顺序稀疏散落的候选关联（地物编号、观测编号、置信度）。

所有随机性均来自单个 ``numpy.random.Generator`` 且种子显式给定，同一配置
多次运行产出逐字节一致的数组；``content_fingerprint`` 对全部数组内容与
配置做 SHA-256，可在异地重跑时复算比对。
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import numpy as np

SCHEMA_VERSION = "assoc-survey-v1"

#: 写入 ``survey_data.npz`` 并参与指纹计算的全部数组字段。
FINGERPRINT_ARRAYS: tuple[str, ...] = (
    "feature_id",
    "feature_code",
    "feature_xyz",
    "frame_id",
    "frame_time",
    "frame_xyz",
    "frame_quat",
    "obs_id",
    "obs_frame",
    "obs_uv",
    "cand_fid",
    "cand_oid",
    "cand_conf",
    "row_topk",
)


@dataclass(frozen=True)
class GeneratorConfig:
    """生成器配置；全部字段均参与内容指纹。"""

    seed: int = 20261202
    n_features: int = 48
    n_frames: int = 24
    obs_per_frame_min: int = 6
    obs_per_frame_max: int = 13
    image_width: int = 1920
    image_height: int = 1080
    default_topk: int = 3
    #: 强制无候选的空行（地物行下标）。
    empty_rows: tuple[int, ...] = (3, 17, 41)
    #: 配置保留上限为 0 的全丢弃行。
    zero_cap_rows: tuple[int, ...] = (8, 29)
    #: 行长度悬殊的密集行。
    dense_rows: tuple[int, ...] = (1, 22)
    dense_count_min: int = 70
    dense_count_max: int = 130
    normal_count_min: int = 1
    normal_count_max: int = 11
    #: 注入精确平局置信度的行，用于核对平局裁决。
    tie_rows: tuple[int, ...] = (5, 14, 33)
    tie_confidence: float = 0.99
    tie_size: int = 3
    confidence_min: float = 0.12
    confidence_max: float = 0.98
    epoch_seconds: float = 1_700_000_000.0
    frame_dt: float = 0.5

    def to_dict(self) -> dict[str, Any]:
        data = dict(self.__dict__)
        for key in ("empty_rows", "zero_cap_rows", "dense_rows", "tie_rows"):
            data[key] = list(self.__dict__[key])
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "GeneratorConfig":
        data = dict(data)
        for key in ("empty_rows", "zero_cap_rows", "dense_rows", "tie_rows"):
            if key in data:
                data[key] = tuple(int(value) for value in data[key])
        return cls(**data)


@dataclass
class SurveyDataset:
    """一次生成/读入的完整合成测区数据。"""

    config: GeneratorConfig
    feature_id: np.ndarray
    feature_code: np.ndarray
    feature_xyz: np.ndarray
    frame_id: np.ndarray
    frame_time: np.ndarray
    frame_xyz: np.ndarray
    frame_quat: np.ndarray
    obs_id: np.ndarray
    obs_frame: np.ndarray
    obs_uv: np.ndarray
    cand_fid: np.ndarray
    cand_oid: np.ndarray
    cand_conf: np.ndarray
    row_topk: np.ndarray

    @property
    def n_features(self) -> int:
        return int(len(self.feature_id))

    @property
    def n_frames(self) -> int:
        return int(len(self.frame_id))

    @property
    def n_observations(self) -> int:
        return int(len(self.obs_id))

    @property
    def n_candidates(self) -> int:
        return int(len(self.cand_fid))


def _validate_config(cfg: GeneratorConfig) -> None:
    if cfg.n_features <= 0 or cfg.n_frames <= 0:
        raise ValueError("n_features 与 n_frames 必须为正整数")
    if cfg.obs_per_frame_min < 1 or cfg.obs_per_frame_max < cfg.obs_per_frame_min:
        raise ValueError("每帧观测数量区间配置非法")
    special = (
        cfg.empty_rows + cfg.zero_cap_rows + cfg.dense_rows + cfg.tie_rows
    )
    if any(row < 0 or row >= cfg.n_features for row in special):
        raise ValueError("特殊行下标必须落在 [0, n_features) 内")
    if len(set(special)) != len(special):
        raise ValueError("empty/zero_cap/dense/tie 特殊行集合必须互不相交")
    if cfg.default_topk < 0:
        raise ValueError("default_topk 不能为负")


def generate_survey(config: GeneratorConfig | None = None) -> SurveyDataset:
    """按固定种子生成确定性合成测区数据。"""

    cfg = config or GeneratorConfig()
    _validate_config(cfg)
    rng = np.random.default_rng(cfg.seed)

    # ---- 点云地物列表 -------------------------------------------------
    feature_id = np.arange(cfg.n_features, dtype=np.int64)
    feature_code = np.array(
        [f"FEAT-{index:04d}" for index in range(cfg.n_features)], dtype="<U16"
    )
    feature_xyz = np.column_stack(
        (
            rng.uniform(-50.0, 50.0, size=cfg.n_features),
            rng.uniform(-50.0, 50.0, size=cfg.n_features),
            rng.uniform(0.0, 8.0, size=cfg.n_features),
        )
    ).astype(np.float64)

    # ---- 定位轨迹（逐帧位姿与观测时刻） -------------------------------
    frame_id = np.arange(cfg.n_frames, dtype=np.int64)
    frame_time = cfg.epoch_seconds + frame_id.astype(np.float64) * cfg.frame_dt
    frame_xyz = np.column_stack(
        (
            np.linspace(-40.0, 40.0, cfg.n_frames),
            6.0 * np.sin(np.linspace(0.0, 2.0 * np.pi, cfg.n_frames)),
            np.full(cfg.n_frames, 2.5),
        )
    ).astype(np.float64)
    yaw = np.arctan2(np.gradient(frame_xyz[:, 1]), np.gradient(frame_xyz[:, 0]))
    frame_quat = np.zeros((cfg.n_frames, 4), dtype=np.float64)  # [w, x, y, z]
    half_yaw = 0.5 * yaw
    frame_quat[:, 0] = np.cos(half_yaw)
    frame_quat[:, 3] = np.sin(half_yaw)

    # ---- 逐帧相机观测记录 ---------------------------------------------
    obs_frame_parts: list[np.ndarray] = []
    obs_uv_parts: list[np.ndarray] = []
    for frame in range(cfg.n_frames):
        count = int(
            rng.integers(cfg.obs_per_frame_min, cfg.obs_per_frame_max + 1)
        )
        obs_frame_parts.append(np.full(count, frame, dtype=np.int64))
        uv = np.column_stack(
            (
                rng.uniform(0.0, cfg.image_width, size=count),
                rng.uniform(0.0, cfg.image_height, size=count),
            )
        )
        obs_uv_parts.append(uv.astype(np.float64))
    obs_frame = np.concatenate(obs_frame_parts).astype(np.int64)
    obs_uv = np.concatenate(obs_uv_parts, axis=0).astype(np.float64)
    obs_id = np.arange(len(obs_frame), dtype=np.int64)
    n_obs = int(len(obs_id))

    # ---- 按地物行生成候选关联（行长度悬殊 + 边界结构） ----------------
    empty_set = set(cfg.empty_rows)
    zero_cap_set = set(cfg.zero_cap_rows)
    dense_set = set(cfg.dense_rows)
    tie_set = set(cfg.tie_rows)

    row_topk = np.full(cfg.n_features, cfg.default_topk, dtype=np.int64)
    cand_fid_parts: list[np.ndarray] = []
    cand_oid_parts: list[np.ndarray] = []
    cand_conf_parts: list[np.ndarray] = []

    for row in range(cfg.n_features):
        if row in empty_set:
            count = 0
        elif row in dense_set:
            count = int(
                rng.integers(cfg.dense_count_min, cfg.dense_count_max + 1)
            )
        else:
            count = int(
                rng.integers(cfg.normal_count_min, cfg.normal_count_max + 1)
            )
            if row in tie_set:
                count = max(count, cfg.tie_size + 2)

        # 同一地物行的 (地物, 观测) 候选对按唯一处理，候选数不能超过观测总数；
        # 小规模配置下把密集行计数收敛到 n_obs，保证无放回抽样始终合法。
        count = min(count, n_obs)

        if row in zero_cap_set:
            row_topk[row] = 0
        elif row in dense_set:
            row_topk[row] = int(rng.choice(np.array([3, 5, 8], dtype=np.int64)))
        elif row in tie_set:
            row_topk[row] = cfg.tie_size
        else:
            row_topk[row] = int(
                rng.choice(np.array([1, 2, 3, 5], dtype=np.int64))
            )

        if count == 0:
            continue

        sampled_oid = rng.choice(n_obs, size=count, replace=False).astype(np.int64)
        confidence = rng.uniform(
            cfg.confidence_min, cfg.confidence_max, size=count
        ).astype(np.float64)

        # 注入精确平局：同一行内若干候选置信度完全相同，排序后由观测编号裁决。
        if row in tie_set and count >= cfg.tie_size:
            confidence[: cfg.tie_size] = cfg.tie_confidence

        cand_fid_parts.append(np.full(count, row, dtype=np.int64))
        cand_oid_parts.append(sampled_oid)
        cand_conf_parts.append(confidence)

    cand_fid = np.concatenate(cand_fid_parts).astype(np.int64)
    cand_oid = np.concatenate(cand_oid_parts).astype(np.int64)
    cand_conf = np.concatenate(cand_conf_parts).astype(np.float64)

    # 原始散落布局按观测顺序排列（同观测内按地物编号稳定排序）。
    raw_order = np.lexsort((cand_fid, cand_oid))
    cand_fid = cand_fid[raw_order]
    cand_oid = cand_oid[raw_order]
    cand_conf = cand_conf[raw_order]

    return SurveyDataset(
        config=cfg,
        feature_id=feature_id,
        feature_code=feature_code,
        feature_xyz=feature_xyz,
        frame_id=frame_id,
        frame_time=frame_time,
        frame_xyz=frame_xyz,
        frame_quat=frame_quat,
        obs_id=obs_id,
        obs_frame=obs_frame,
        obs_uv=obs_uv,
        cand_fid=cand_fid,
        cand_oid=cand_oid,
        cand_conf=cand_conf,
        row_topk=row_topk,
    )


def array_digest(array: np.ndarray) -> str:
    """对单个数组的 dtype/shape/C 连续字节计算 SHA-256。"""

    contiguous = np.ascontiguousarray(array)
    digest = hashlib.sha256()
    digest.update(str(contiguous.dtype.str).encode("ascii"))
    digest.update(b"|")
    digest.update(str(contiguous.shape).encode("ascii"))
    digest.update(b"|")
    digest.update(contiguous.tobytes(order="C"))
    return digest.hexdigest()


def content_fingerprint(dataset: SurveyDataset) -> dict[str, Any]:
    """计算可复算的内容指纹（配置 + 全部数组）。"""

    config_bytes = json.dumps(
        dataset.config.to_dict(),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    hasher = hashlib.sha256()
    hasher.update(b"assoc-compress-content-v1\n")
    hasher.update(b"config:")
    hasher.update(config_bytes)
    hasher.update(b"\n")

    array_digests: dict[str, str] = {}
    for name in FINGERPRINT_ARRAYS:
        digest = array_digest(getattr(dataset, name))
        array_digests[name] = digest
        hasher.update(name.encode("ascii"))
        hasher.update(b":")
        hasher.update(digest.encode("ascii"))
        hasher.update(b"\n")

    return {
        "algorithm": "sha256",
        "schema": SCHEMA_VERSION,
        "seed": dataset.config.seed,
        "fingerprint": hasher.hexdigest(),
        "config_digest": hashlib.sha256(config_bytes).hexdigest(),
        "array_digests": array_digests,
    }


def write_dataset(dataset: SurveyDataset, data_dir: str | os.PathLike[str]) -> dict[str, Any]:
    """把生成数据写入 ``data_dir`` 并写出配置与指纹文件。"""

    directory = os.fspath(data_dir)
    os.makedirs(directory, exist_ok=True)
    np.savez(
        os.path.join(directory, "survey_data.npz"),
        **{name: getattr(dataset, name) for name in FINGERPRINT_ARRAYS},
    )
    with open(os.path.join(directory, "generator_config.json"), "w", encoding="utf-8") as handle:
        json.dump(dataset.config.to_dict(), handle, indent=2, ensure_ascii=False)
        handle.write("\n")

    fingerprint = content_fingerprint(dataset)
    fingerprint["generated_utc"] = datetime.now(timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    with open(os.path.join(directory, "fingerprint.json"), "w", encoding="utf-8") as handle:
        json.dump(fingerprint, handle, indent=2, ensure_ascii=False)
        handle.write("\n")
    return fingerprint


def load_dataset(data_dir: str | os.PathLike[str]) -> SurveyDataset:
    """从数据目录读回 ``SurveyDataset``。"""

    directory = os.fspath(data_dir)
    with np.load(os.path.join(directory, "survey_data.npz"), allow_pickle=False) as archive:
        arrays = {name: archive[name] for name in FINGERPRINT_ARRAYS}
    config_path = os.path.join(directory, "generator_config.json")
    with open(config_path, "r", encoding="utf-8") as handle:
        config = GeneratorConfig.from_dict(json.load(handle))
    return SurveyDataset(config=config, **arrays)


def verify_data_dir(data_dir: str | os.PathLike[str]) -> dict[str, Any]:
    """重算数据目录内容指纹并与 ``fingerprint.json`` 比对。"""

    directory = os.fspath(data_dir)
    dataset = load_dataset(directory)
    current = content_fingerprint(dataset)
    fingerprint_path = os.path.join(directory, "fingerprint.json")
    saved: dict[str, Any] = {}
    if os.path.exists(fingerprint_path):
        with open(fingerprint_path, "r", encoding="utf-8") as handle:
            saved = json.load(handle)

    mismatched_arrays = [
        name
        for name in FINGERPRINT_ARRAYS
        if current["array_digests"].get(name) != saved.get("array_digests", {}).get(name)
    ]
    fingerprint_ok = current["fingerprint"] == saved.get("fingerprint")
    return {
        "ok": fingerprint_ok and not mismatched_arrays,
        "fingerprint": current["fingerprint"],
        "saved_fingerprint": saved.get("fingerprint"),
        "config_digest": current["config_digest"],
        "mismatched_arrays": mismatched_arrays,
        "data_dir": directory,
    }
