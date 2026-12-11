"""生长序列输入契约与严格解析。

输入为 UTF-8 JSONL（每行一条“上报记录”），也接受单个 JSON 数组或
``{"sequences": [...]}`` 文件。同一 ``sequence_id`` 的多行即重复上报。

每条记录的 ``observations`` 是按观测先后排列的位置列表；有效位置携带
``FEATURE_NAMES`` 六个原始物理量；无效位置显式 ``{"valid": false, ...}``，
解析后只进入审计，不进入判别与计权。
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .errors import InputContractError

FEATURE_NAMES: tuple[str, ...] = (
    "length_mm",      # 累计根长 mm
    "delta_mm",       # 区间生长增量 mm
    "angle_deg",      # 根轴与水平面夹角 deg
    "curvature",      # 曲率
    "depth_mm",       # 入土深度 mm
    "rate_mm_day",    # 生长速率 mm/day
)
N_FEATURES = len(FEATURE_NAMES)


@dataclass(frozen=True)
class Observation:
    """单个观测位置。``features`` 顺序与 :data:`FEATURE_NAMES` 一致。"""

    obs_index: int
    valid: bool
    features: tuple[float, ...] = ()
    invalid_reason: str = ""


@dataclass
class SequenceRecord:
    """一条原始上报记录（同一 sequence_id 可有多条）。"""

    raw_line: int
    report_id: str
    sequence_id: str
    box_id: str
    plant_id: str
    collected_at: str
    source: str
    received_at: str
    observations: list[Observation] = field(default_factory=list)
    valid_count_value: int = 0
    invalid_count_value: int = 0

    @property
    def valid_observations(self) -> list[Observation]:
        return [obs for obs in self.observations if obs.valid]

    @property
    def valid_count(self) -> int:
        return self.valid_count_value

    @property
    def invalid_count(self) -> int:
        return self.invalid_count_value

    def feature_matrix(self) -> np.ndarray:
        """返回 ``(valid_count, N_FEATURES)`` 的原始特征矩阵（保持先后顺序）。"""
        valid = self.valid_observations
        if not valid:
            return np.empty((0, N_FEATURES), dtype=np.float64)
        return np.asarray([obs.features for obs in valid], dtype=np.float64)

    def locate(self) -> str:
        return f"sequence_id={self.sequence_id!r} box_id={self.box_id!r} raw_line={self.raw_line}"


def _finite_float(value: Any, *, where: str) -> float:
    if isinstance(value, bool):
        raise InputContractError(f"{where}: 特征必须是数值，得到布尔值 {value!r}")
    try:
        result = float(value)
    except (TypeError, ValueError) as exc:
        raise InputContractError(f"{where}: 无法解析为数值 {value!r}") from exc
    if not math.isfinite(result):
        raise InputContractError(f"{where}: 特征必须有限，得到 {value!r}")
    return result


def _parse_observation(raw: Any, obs_index: int, *, source: str, line_no: int,
                       sequence_id: str) -> Observation:
    where = f"{source}:{line_no} sequence_id={sequence_id!r} observation[{obs_index}]"
    if not isinstance(raw, dict):
        raise InputContractError(f"{where}: 观测位置必须是 JSON 对象，得到 {type(raw).__name__}")

    valid = raw.get("valid", True)
    if not isinstance(valid, bool):
        raise InputContractError(f"{where}: 'valid' 必须是布尔值")
    if not valid:
        reason = str(raw.get("reason", "unspecified_invalid_observation"))
        return Observation(obs_index=obs_index, valid=False, features=(), invalid_reason=reason)

    if "features" in raw:
        features_raw = raw["features"]
        if not isinstance(features_raw, (list, tuple)) or len(features_raw) != N_FEATURES:
            raise InputContractError(
                f"{where}: 'features' 必须是长度 {N_FEATURES} 的数组，"
                f"得到 {features_raw!r}"
            )
        features = tuple(
            _finite_float(item, where=f"{where} features[{idx}]")
            for idx, item in enumerate(features_raw)
        )
    else:
        features = tuple(
            _finite_float(raw.get(name), where=f"{where} field {name}")
            for name in FEATURE_NAMES
        )
        missing = [
            name for name, value in zip(FEATURE_NAMES, features)
            if raw.get(name) is None
        ]
        if missing:
            raise InputContractError(f"{where}: 缺少特征字段 {missing}")
    return Observation(obs_index=obs_index, valid=True, features=features)


def _parse_record(raw: Any, *, source: str, line_no: int) -> SequenceRecord:
    if not isinstance(raw, dict):
        raise InputContractError(f"{source}:{line_no}: 记录必须是 JSON 对象")
    sequence_id = raw.get("sequence_id")
    box_id = raw.get("box_id")
    if not isinstance(sequence_id, str) or not sequence_id.strip():
        raise InputContractError(f"{source}:{line_no}: 缺少非空 'sequence_id'")
    if not isinstance(box_id, str) or not box_id.strip():
        raise InputContractError(
            f"{source}:{line_no} sequence_id={sequence_id!r}: 缺少非空 'box_id'"
        )
    observations_raw = raw.get("observations", [])
    if not isinstance(observations_raw, list):
        raise InputContractError(
            f"{source}:{line_no} sequence_id={sequence_id!r}: 'observations' 必须是数组"
        )
    observations = [
        _parse_observation(
            obs, idx, source=source, line_no=line_no, sequence_id=sequence_id
        )
        for idx, obs in enumerate(observations_raw)
    ]
    report_id = raw.get("report_id") or f"RPT-L{line_no:06d}-{sequence_id}"
    if not isinstance(report_id, str):
        raise InputContractError(f"{source}:{line_no}: 'report_id' 必须是字符串")
    return SequenceRecord(
        raw_line=line_no,
        report_id=report_id,
        sequence_id=sequence_id.strip(),
        box_id=box_id.strip(),
        plant_id=str(raw.get("plant_id", "") or ""),
        collected_at=str(raw.get("collected_at", "") or ""),
        source=str(raw.get("source", "station_upload") or "station_upload"),
        received_at=str(raw.get("received_at", raw.get("collected_at", "")) or ""),
        observations=observations,
        valid_count_value=sum(1 for obs in observations if obs.valid),
        invalid_count_value=sum(1 for obs in observations if not obs.valid),
    )


def parse_json_dicts(text: str, source: str) -> list[dict[str, Any]]:
    """解析 JSON 数组 / ``{"sequences": [...]}`` / 单对象 / JSONL 为字典列表。"""
    stripped = text.lstrip()
    if stripped.startswith("[") or stripped.startswith("{"):
        try:
            payload = json.loads(text)
        except json.JSONDecodeError:
            payload = None
        else:
            if isinstance(payload, dict) and "sequences" in payload:
                payload = payload["sequences"]
            if isinstance(payload, list):
                return [item for item in payload if isinstance(item, dict)]
            if isinstance(payload, dict):
                return [payload]
            raise InputContractError(
                f"{source}: JSON 顶层必须是记录数组、记录对象或含 'sequences' 的对象"
            )
    rows: list[dict[str, Any]] = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError as exc:
            raise InputContractError(
                f"{source}:{line_no}: JSONL 行解析失败: {exc.msg}"
            ) from exc
        if not isinstance(item, dict):
            raise InputContractError(f"{source}:{line_no}: JSONL 行必须是 JSON 对象")
        rows.append(item)
    return rows


def _records_from_json_text(text: str, source: str) -> list[SequenceRecord]:
    return [
        _parse_record(item, source=source, line_no=idx + 1)
        for idx, item in enumerate(parse_json_dicts(text, source))
    ]


def resolve_sequences_path(path: str | Path) -> Path:
    """允许传入文件或包含 ``sequences.jsonl`` 的目录。"""
    candidate = Path(path)
    if candidate.is_dir():
        for name in ("sequences.jsonl", "sequences.json", "sequences.jsonl.gz"):
            member = candidate / name
            if member.is_file():
                return member
        raise InputContractError(f"目录 {candidate} 下未找到 sequences.jsonl/sequences.json")
    if not candidate.is_file():
        raise InputContractError(f"生长序列文件不存在: {candidate}")
    return candidate


def load_sequences(path: str | Path) -> list[SequenceRecord]:
    """严格加载生长序列文件；任何契约错误都带位置信息。"""
    file_path = resolve_sequences_path(path)
    if file_path.suffix == ".gz":
        import gzip

        with gzip.open(file_path, "rt", encoding="utf-8") as handle:
            text = handle.read()
    else:
        text = file_path.read_text(encoding="utf-8")
    records = _records_from_json_text(text, source=str(file_path))
    if not records:
        raise InputContractError(f"{file_path}: 没有任何序列记录")
    return records


def apply_input_order(
    records: list[SequenceRecord], order: str, seed: int = 20261211
) -> list[SequenceRecord]:
    """按入场顺序重排原始上报记录（不改变记录内容与 raw_line 溯源）。"""
    if order == "source":
        return list(records)
    if order == "reverse":
        return list(reversed(records))
    if order == "shuffle":
        import random

        indices = list(range(len(records)))
        random.Random(seed).shuffle(indices)
        return [records[idx] for idx in indices]
    raise InputContractError(
        f"未知入场顺序 {order!r}；支持 source/shuffle/reverse"
    )
