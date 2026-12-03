from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from .config import Config, config_fingerprint
from .model import AdamOptimizer


def save_checkpoint(
    path: str | Path,
    params: dict[str, np.ndarray],
    optimizer: AdamOptimizer,
    epoch_completed: int,
    cfg: Config,
) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload: dict[str, np.ndarray] = {
        "epoch_completed": np.array(int(epoch_completed), dtype=np.int64),
        "optimizer_step": np.array(int(optimizer.step_count), dtype=np.int64),
        "config_fingerprint": np.array(config_fingerprint(cfg), dtype=str),
    }
    for key, value in params.items():
        payload[f"param_{key}"] = np.asarray(value)
    state = optimizer.state_dict()
    for key, value in state["moment"].items():
        payload[f"moment_{key}"] = np.asarray(value)
    for key, value in state["variance"].items():
        payload[f"variance_{key}"] = np.asarray(value)
    np.savez_compressed(path, **payload)
    return path


def load_checkpoint(path: str | Path) -> dict[str, Any]:
    checkpoint_path = Path(path)
    if not checkpoint_path.is_file():
        from .errors import BusinessError

        raise BusinessError("E_CHECKPOINT_NOT_FOUND", f"检查点文件不存在: {checkpoint_path}", 3)

    with np.load(checkpoint_path, allow_pickle=False) as data:
        files = set(data.files)
        params = {
            name[len("param_") :]: np.array(data[name], copy=True)
            for name in data.files
            if name.startswith("param_")
        }
        moment = {
            name[len("moment_") :]: np.array(data[name], copy=True)
            for name in data.files
            if name.startswith("moment_")
        }
        variance = {
            name[len("variance_") :]: np.array(data[name], copy=True)
            for name in data.files
            if name.startswith("variance_")
        }
        return {
            "path": str(checkpoint_path),
            "epoch_completed": int(data["epoch_completed"]),
            "optimizer_step": int(data["optimizer_step"]),
            "config_fingerprint": str(data["config_fingerprint"]),
            "params": params,
            "optimizer_state": {
                "step_count": int(data["optimizer_step"]),
                "moment": moment,
                "variance": variance,
            },
            "files": sorted(files),
        }


def verify_checkpoint_fingerprint(checkpoint: dict[str, Any], cfg: Config) -> None:
    from .errors import BusinessError

    expected = config_fingerprint(cfg)
    actual = checkpoint["config_fingerprint"]
    if actual != expected:
        raise BusinessError(
            "E_CHECKPOINT_CONFIG_MISMATCH",
            f"检查点配置指纹不一致: checkpoint={actual}, current={expected}；"
            "拒绝加载以避免错误续训。请使用原 run_config.json 或相同配置。",
            4,
        )


def save_model_bundle(run_dir: str | Path, params: dict[str, np.ndarray], cfg: Config) -> dict[str, Path]:
    model_dir = Path(run_dir) / "model"
    model_dir.mkdir(parents=True, exist_ok=True)
    encoder_params = {k: v for k, v in params.items() if k.startswith("enc_") or k == "fusion_w" or k == "fusion_b"}
    projection_params = {k: v for k, v in params.items() if k.startswith("proj")}
    encoder_path = model_dir / "encoder_params.npz"
    projection_path = model_dir / "projection_params.npz"
    all_path = model_dir / "model_params.npz"
    np.savez_compressed(encoder_path, **encoder_params, config_fingerprint=np.array(config_fingerprint(cfg)))
    np.savez_compressed(projection_path, **projection_params, config_fingerprint=np.array(config_fingerprint(cfg)))
    np.savez_compressed(all_path, **params, config_fingerprint=np.array(config_fingerprint(cfg)))
    return {
        "encoder_params": encoder_path,
        "projection_params": projection_path,
        "model_params": all_path,
    }


def load_model_params(run_dir: str | Path) -> dict[str, np.ndarray]:
    path = Path(run_dir) / "model" / "model_params.npz"
    if not path.is_file():
        from .errors import BusinessError

        raise BusinessError("E_MODEL_NOT_FOUND", f"模型参数文件不存在: {path}", 3)
    with np.load(path, allow_pickle=False) as data:
        return {name: np.array(data[name], copy=True) for name in data.files if name != "config_fingerprint"}
