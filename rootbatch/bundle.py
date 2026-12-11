"""确定性判别模型参数束。

权重以 float64 保存为 PyTorch checkpoint（``model_bundle.pt``），
Torch 打包内核与 NumPy 逐条参照读取同一份权重，保证两侧数学口径一致。
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .schema import FEATURE_NAMES

BUNDLE_FORMAT = "rootbatch-model-bundle/1"

CLASS_CODES: tuple[str, ...] = (
    "ROOT_TYPE_DEEP_TAP",
    "ROOT_TYPE_BRANCHED_FINE",
    "ROOT_TYPE_SHALLOW_SPREAD",
    "ROOT_TYPE_DENSE_MAT",
)
CLASS_ZH: tuple[str, ...] = (
    "深直根型",
    "分枝细根型",
    "浅铺根型",
    "密网根型",
)


@dataclass
class ModelBundle:
    mean: np.ndarray
    std: np.ndarray
    enc_weight: np.ndarray   # (H, F)
    enc_bias: np.ndarray      # (H,)
    score_weight: np.ndarray  # (H,) 逐位置计权打分向量
    score_bias: float
    cls_weight: np.ndarray    # (C, H)
    cls_bias: np.ndarray      # (C,)
    empty_logits: np.ndarray  # (C,) 零有效观测序列的站点先验 logits
    hidden: int = 32
    feature_names: tuple[str, ...] = FEATURE_NAMES
    class_codes: tuple[str, ...] = CLASS_CODES
    class_zh: tuple[str, ...] = CLASS_ZH

    def to_checkpoint(self) -> dict[str, Any]:
        import torch

        def tensor(array: np.ndarray) -> Any:
            return torch.tensor(np.asarray(array, dtype=np.float64), dtype=torch.float64)

        return {
            "format": BUNDLE_FORMAT,
            "config": {
                "hidden": int(self.hidden),
                "feature_names": list(self.feature_names),
                "class_codes": list(self.class_codes),
                "class_zh": list(self.class_zh),
                "score_bias": float(self.score_bias),
            },
            "tensors": {
                "mean": tensor(self.mean),
                "std": tensor(self.std),
                "enc_weight": tensor(self.enc_weight),
                "enc_bias": tensor(self.enc_bias),
                "score_weight": tensor(self.score_weight),
                "cls_weight": tensor(self.cls_weight),
                "cls_bias": tensor(self.cls_bias),
                "empty_logits": tensor(self.empty_logits),
            },
        }


def save_bundle(bundle: ModelBundle, path: str | Path) -> Path:
    import torch

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    torch.save(bundle.to_checkpoint(), path)
    return path


def load_bundle(path: str | Path) -> ModelBundle:
    import torch

    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"模型参数束不存在: {path}（先运行 python -m rootbatch.generate）")
    checkpoint = torch.load(path, map_location="cpu", weights_only=True)
    if checkpoint.get("format") != BUNDLE_FORMAT:
        raise ValueError(f"不支持的模型束格式: {checkpoint.get('format')!r}")
    config = checkpoint["config"]
    tensors = checkpoint["tensors"]

    def array(name: str) -> np.ndarray:
        return tensors[name].detach().cpu().numpy().astype(np.float64, copy=True)

    return ModelBundle(
        mean=array("mean"),
        std=array("std"),
        enc_weight=array("enc_weight"),
        enc_bias=array("enc_bias"),
        score_weight=array("score_weight"),
        score_bias=float(config.get("score_bias", 0.0)),
        cls_weight=array("cls_weight"),
        cls_bias=array("cls_bias"),
        empty_logits=array("empty_logits"),
        hidden=int(config.get("hidden", array("enc_weight").shape[0])),
        feature_names=tuple(config.get("feature_names", FEATURE_NAMES)),
        class_codes=tuple(config.get("class_codes", CLASS_CODES)),
        class_zh=tuple(config.get("class_zh", CLASS_ZH)),
    )


def bundle_sha256(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()
