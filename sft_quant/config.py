"""Configuration and compression-level loading."""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .errors import BusinessError
from .utils import read_json, sha256_json


@dataclass(frozen=True)
class ModelConfig:
    input_dim: int
    hidden_dim: int
    num_layers: int
    init_scale: float


@dataclass(frozen=True)
class QuantizationConfig:
    block_size: int
    min_bits: int
    max_bits: int
    error_threshold: float
    levels_file: Path


@dataclass(frozen=True)
class ExperimentConfig:
    seed: int
    batch_size: int
    epochs: int
    drop_last: bool
    learning_rate: float
    beta1: float
    beta2: float
    epsilon: float
    model: ModelConfig
    quantization: QuantizationConfig
    abs_tolerance: float
    rel_tolerance: float
    train_dir: Path
    validation_dir: Path
    source_path: Path
    digest: str


@dataclass(frozen=True)
class CompressionLevel:
    level_id: str
    momentum_bits: int
    variance_bits: int
    block_size: int
    source_index: int


@dataclass(frozen=True)
class InvalidCompressionLevel:
    level_id: str | None
    reason: str
    source_index: int
    raw: Any


def _number(data: dict[str, Any], key: str, default: float | None = None) -> float:
    value = data.get(key, default)
    if value is None or isinstance(value, bool):
        raise BusinessError("E_CONFIG", f"缺少或非法数值配置 {key}")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise BusinessError("E_CONFIG", f"配置 {key} 不是数值") from exc
    if not math.isfinite(number):
        raise BusinessError("E_CONFIG", f"配置 {key} 必须是有限数值")
    return number


def _integer(data: dict[str, Any], key: str, default: int | None = None) -> int:
    value = data.get(key, default)
    if value is None or isinstance(value, bool):
        raise BusinessError("E_CONFIG", f"缺少或非法整数配置 {key}")
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise BusinessError("E_CONFIG", f"配置 {key} 不是整数") from exc
    if float(value) != float(number):
        raise BusinessError("E_CONFIG", f"配置 {key} 必须是整数")
    return number


def _resolve_path(base: Path, value: Any, key: str) -> Path:
    if not isinstance(value, str) or not value.strip():
        raise BusinessError("E_CONFIG", f"配置 {key} 必须是非空路径")
    path = Path(value)
    return path if path.is_absolute() else (base / path).resolve()


def load_config(path: Path) -> ExperimentConfig:
    path = path.resolve()
    if not path.is_file():
        raise BusinessError("E_CONFIG", f"配置文件不存在: {path}")
    try:
        raw = read_json(path)
    except (OSError, ValueError) as exc:
        raise BusinessError("E_CONFIG", f"配置文件无法读取: {path}") from exc
    if not isinstance(raw, dict):
        raise BusinessError("E_CONFIG", "配置文件根节点必须是对象")

    seed = _integer(raw, "seed")
    batch_size = _integer(raw, "batch_size")
    epochs = _integer(raw, "epochs")
    drop_last = raw.get("drop_last", False)
    if not isinstance(drop_last, bool):
        raise BusinessError("E_CONFIG", "drop_last 必须是布尔值")

    lr = _number(raw, "learning_rate")
    beta1 = _number(raw, "beta1", 0.9)
    beta2 = _number(raw, "beta2", 0.999)
    epsilon = _number(raw, "epsilon", 1e-8)
    if seed < 0 or batch_size <= 0 or epochs <= 0:
        raise BusinessError("E_CONFIG", "seed 必须非负，batch_size/epochs 必须为正")
    if lr <= 0 or not (0.0 <= beta1 < 1.0) or not (0.0 <= beta2 < 1.0) or epsilon <= 0:
        raise BusinessError("E_CONFIG", "学习率、动量和方差参数不合法")

    model_raw = raw.get("model")
    if not isinstance(model_raw, dict):
        raise BusinessError("E_CONFIG", "缺少 model 配置")
    model = ModelConfig(
        input_dim=_integer(model_raw, "input_dim"),
        hidden_dim=_integer(model_raw, "hidden_dim"),
        num_layers=_integer(model_raw, "num_layers"),
        init_scale=_number(model_raw, "init_scale", 1.0),
    )
    if (
        model.input_dim < 3
        or model.hidden_dim <= 0
        or model.num_layers <= 0
        or model.init_scale <= 0
    ):
        raise BusinessError("E_CONFIG", "model 尺寸参数不合法，input_dim 至少为 3")

    quant_raw = raw.get("quantization")
    if not isinstance(quant_raw, dict):
        raise BusinessError("E_CONFIG", "缺少 quantization 配置")
    min_bits = _integer(quant_raw, "min_bits")
    max_bits = _integer(quant_raw, "max_bits")
    block_size = _integer(quant_raw, "block_size")
    error_threshold = _number(quant_raw, "error_threshold")
    if not (2 <= min_bits <= max_bits <= 31):
        raise BusinessError("E_CONFIG", "量化位宽范围必须满足 2 <= min_bits <= max_bits <= 31")
    if block_size <= 0 or error_threshold < 0:
        raise BusinessError("E_CONFIG", "block_size 必须为正，error_threshold 不得为负")
    levels_file = _resolve_path(path.parent, quant_raw.get("levels_file"), "levels_file")
    if not levels_file.is_file():
        raise BusinessError("E_CONFIG", f"压缩档位配置不存在: {levels_file}")

    validation_raw = raw.get("validation", {})
    if not isinstance(validation_raw, dict):
        raise BusinessError("E_CONFIG", "validation 必须是对象")
    abs_tolerance = _number(validation_raw, "abs_tolerance", 1e-4)
    rel_tolerance = _number(validation_raw, "rel_tolerance", 0.01)
    if abs_tolerance < 0 or rel_tolerance < 0:
        raise BusinessError("E_CONFIG", "验证容差不得为负")

    data_raw = raw.get("data", {})
    if not isinstance(data_raw, dict):
        raise BusinessError("E_CONFIG", "data 必须是对象")
    train_value = data_raw.get("train_dir", "../data/samples/train")
    validation_value = data_raw.get("validation_dir", "../data/samples/validation")
    train_dir = _resolve_path(path.parent, train_value, "train_dir")
    validation_dir = _resolve_path(path.parent, validation_value, "validation_dir")

    return ExperimentConfig(
        seed=seed,
        batch_size=batch_size,
        epochs=epochs,
        drop_last=drop_last,
        learning_rate=lr,
        beta1=beta1,
        beta2=beta2,
        epsilon=epsilon,
        model=model,
        quantization=QuantizationConfig(
            block_size=block_size,
            min_bits=min_bits,
            max_bits=max_bits,
            error_threshold=error_threshold,
            levels_file=levels_file,
        ),
        abs_tolerance=abs_tolerance,
        rel_tolerance=rel_tolerance,
        train_dir=train_dir,
        validation_dir=validation_dir,
        source_path=path,
        digest=sha256_json(raw),
    )


def _level_bits(raw: dict[str, Any], key: str, fallback_key: str) -> int | None:
    value = raw.get(key, raw.get(fallback_key))
    if value is None or isinstance(value, bool):
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    if float(value) != float(number):
        return None
    return number


def load_compression_levels(
    config: QuantizationConfig,
) -> tuple[list[CompressionLevel], list[InvalidCompressionLevel]]:
    try:
        raw = read_json(config.levels_file)
    except (OSError, ValueError) as exc:
        raise BusinessError("E_LEVEL", f"压缩档位文件无法读取: {config.levels_file}") from exc

    if isinstance(raw, dict):
        raw_levels = raw.get("levels")
    else:
        raw_levels = raw
    if not isinstance(raw_levels, list):
        raise BusinessError("E_LEVEL", "压缩档位文件必须包含 levels 数组")

    valid: list[CompressionLevel] = []
    invalid: list[InvalidCompressionLevel] = []
    seen_ids: set[str] = set()
    for index, item in enumerate(raw_levels):
        if not isinstance(item, dict):
            invalid.append(
                InvalidCompressionLevel(None, "LEVEL_NOT_OBJECT", index, item)
            )
            continue
        level_id_raw = item.get("id", item.get("level_id"))
        level_id = str(level_id_raw) if level_id_raw is not None else None
        momentum_bits = _level_bits(item, "momentum_bits", "bits")
        variance_bits = _level_bits(item, "variance_bits", "bits")
        block_size_raw = item.get("block_size", config.block_size)
        try:
            block_size = int(block_size_raw)
            if isinstance(block_size_raw, bool) or float(block_size_raw) != float(block_size):
                raise ValueError
        except (TypeError, ValueError):
            invalid.append(
                InvalidCompressionLevel(level_id, "INVALID_BLOCK_SIZE", index, item)
            )
            continue
        if not level_id:
            invalid.append(
                InvalidCompressionLevel(None, "MISSING_LEVEL_ID", index, item)
            )
            continue
        if level_id in seen_ids:
            invalid.append(
                InvalidCompressionLevel(level_id, "DUPLICATE_LEVEL_ID", index, item)
            )
            continue
        if momentum_bits is None or variance_bits is None:
            invalid.append(
                InvalidCompressionLevel(level_id, "INVALID_BITS", index, item)
            )
            continue
        if (
            momentum_bits < config.min_bits
            or momentum_bits > config.max_bits
            or variance_bits < config.min_bits
            or variance_bits > config.max_bits
        ):
            invalid.append(
                InvalidCompressionLevel(level_id, "BITS_OUT_OF_RANGE", index, item)
            )
            continue
        if block_size <= 0:
            invalid.append(
                InvalidCompressionLevel(level_id, "INVALID_BLOCK_SIZE", index, item)
            )
            continue
        seen_ids.add(level_id)
        valid.append(
            CompressionLevel(
                level_id=level_id,
                momentum_bits=momentum_bits,
                variance_bits=variance_bits,
                block_size=block_size,
                source_index=index,
            )
        )
    return valid, invalid
