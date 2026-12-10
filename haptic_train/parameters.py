from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .errors import ConfigurationError


EMBEDDING_KEYS = (
    "embedding.weight",
    "embedding_table",
    "embedding",
    "embed.weight",
    "embeddings",
    "embedding_weight",
)
CLASSIFIER_WEIGHT_KEYS = (
    "classifier.weight",
    "classifier_weight",
    "linear.weight",
    "fc.weight",
    "classifier",
    "shallow_classifier.weight",
)
CLASSIFIER_BIAS_KEYS = (
    "classifier.bias",
    "classifier_bias",
    "linear.bias",
    "fc.bias",
    "classifier_bias",
    "shallow_classifier.bias",
)

INIT_FILENAMES = (
    "initial_parameters.pt",
    "initial_params.pt",
    "initial_state.pt",
    "parameters.pt",
    "init.pt",
    "initial_parameters.pth",
    "checkpoint.pt",
)


@dataclass
class ParameterBundle:
    parameters: dict[str, np.ndarray]
    vocab_size: int
    embedding_dim: int
    num_classes: int
    optimizer_config: dict[str, Any] = field(default_factory=dict)
    optimizer_state_dict: dict[str, Any] | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    source_path: Path | None = None

    def named_array(self, canonical_name: str) -> np.ndarray:
        return self.parameters[canonical_name]


def resolve_existing_path(path: str | Path, *, filenames: tuple[str, ...] = ()) -> Path:
    value = Path(path)
    if value.is_file():
        return value
    if value.is_dir():
        for filename in filenames:
            candidate = value / filename
            if candidate.is_file():
                return candidate
        candidates = sorted(
            [
                candidate
                for candidate in value.iterdir()
                if candidate.is_file() and candidate.suffix in {".pt", ".pth", ".npz"}
            ]
        )
        if len(candidates) == 1:
            return candidates[0]
    raise ConfigurationError(f"找不到输入路径：{path}")


def _first_mapping_value(mapping: dict[str, Any], keys: tuple[str, ...]) -> Any:
    for key in keys:
        if key in mapping:
            return mapping[key]
    lower = {str(key).lower(): value for key, value in mapping.items()}
    for key in keys:
        if key.lower() in lower:
            return lower[key.lower()]
    raise ConfigurationError(f"参数文件缺少必要张量；已尝试键名：{', '.join(keys)}")


def _to_float64_array(value: Any) -> np.ndarray:
    if hasattr(value, "detach"):
        value = value.detach().cpu().numpy()
    array = np.asarray(value)
    if not np.issubdtype(array.dtype, np.number):
        raise ConfigurationError(f"参数张量不是数值类型：{array.dtype}")
    return array.astype(np.float64, copy=True)


def _extract_parameter_mapping(checkpoint: Any) -> dict[str, Any]:
    if isinstance(checkpoint, dict) and isinstance(checkpoint.get("parameters"), dict):
        return checkpoint["parameters"]
    if isinstance(checkpoint, dict) and any(key in checkpoint for key in EMBEDDING_KEYS):
        return checkpoint
    if isinstance(checkpoint, dict) and isinstance(checkpoint.get("model_state_dict"), dict):
        return checkpoint["model_state_dict"]
    if isinstance(checkpoint, dict) and isinstance(checkpoint.get("state_dict"), dict):
        return checkpoint["state_dict"]
    raise ConfigurationError("初始参数文件格式无法识别：需要包含嵌入表与浅层分类层权重")


def load_parameter_bundle(path: str | Path) -> ParameterBundle:
    source = resolve_existing_path(path, filenames=INIT_FILENAMES)

    if source.suffix == ".npz":
        archive = np.load(source, allow_pickle=False)
        mapping = {name: archive[name] for name in archive.files}
        raw_embedding = _first_mapping_value(mapping, EMBEDDING_KEYS + ("embedding_weight",))
        raw_weight = _first_mapping_value(mapping, CLASSIFIER_WEIGHT_KEYS)
        raw_bias = _first_mapping_value(mapping, CLASSIFIER_BIAS_KEYS)
        embedding = _to_float64_array(raw_embedding)
        classifier_weight = _to_float64_array(raw_weight)
        classifier_bias = _to_float64_array(raw_bias)
        metadata = {}
        optimizer_state = None
        optimizer_config = {"type": "adam", "lr": 1e-3, "betas": (0.9, 0.999), "eps": 1e-8}
    else:
        try:
            import torch
        except ImportError as exc:  # pragma: no cover - environment guarantees torch
            raise ConfigurationError("读取 .pt 参数文件需要 PyTorch") from exc

        try:
            checkpoint = torch.load(source, map_location="cpu", weights_only=False)
        except Exception as exc:
            raise ConfigurationError(f"无法读取 PyTorch 参数文件 {source}：{exc}") from exc

        mapping = _extract_parameter_mapping(checkpoint)
        embedding = _to_float64_array(_first_mapping_value(mapping, EMBEDDING_KEYS))
        classifier_weight = _to_float64_array(_first_mapping_value(mapping, CLASSIFIER_WEIGHT_KEYS))
        classifier_bias = _to_float64_array(_first_mapping_value(mapping, CLASSIFIER_BIAS_KEYS))

        metadata = checkpoint.get("config", checkpoint.get("metadata", {})) if isinstance(checkpoint, dict) else {}
        optimizer_info = checkpoint.get("optimizer", {}) if isinstance(checkpoint, dict) else {}
        if isinstance(optimizer_info, dict):
            optimizer_state = optimizer_info.get("state_dict", checkpoint.get("optimizer_state_dict"))
            optimizer_config = {
                "type": optimizer_info.get("type", "adam"),
                "lr": float(optimizer_info.get("lr", metadata.get("lr", 1e-3))),
                "betas": tuple(optimizer_info.get("betas", (0.9, 0.999))),
                "eps": float(optimizer_info.get("eps", 1e-8)),
                "weight_decay": float(optimizer_info.get("weight_decay", 0.0)),
            }
        else:
            optimizer_state = checkpoint.get("optimizer_state_dict") if isinstance(checkpoint, dict) else None
            optimizer_config = {"type": "adam", "lr": 1e-3, "betas": (0.9, 0.999), "eps": 1e-8}

    if embedding.ndim != 2 or classifier_weight.ndim != 2 or classifier_bias.ndim != 1:
        raise ConfigurationError("参数形状不符合 嵌入[V,D]、分类权重[C,D]、分类偏置[C]")
    vocab_size, embedding_dim = embedding.shape
    num_classes, weight_dim = classifier_weight.shape
    if weight_dim != embedding_dim or classifier_bias.shape[0] != num_classes:
        raise ConfigurationError("嵌入维度、分类层权重与偏置形状不一致")

    return ParameterBundle(
        parameters={
            "embedding.weight": embedding,
            "classifier.weight": classifier_weight,
            "classifier.bias": classifier_bias,
        },
        vocab_size=vocab_size,
        embedding_dim=embedding_dim,
        num_classes=num_classes,
        optimizer_config=optimizer_config,
        optimizer_state_dict=optimizer_state,
        metadata=metadata if isinstance(metadata, dict) else {},
        source_path=source,
    )
