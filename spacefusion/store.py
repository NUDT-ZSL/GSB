"""持久化、参数指纹、帧级缓存与中断检查点。"""

import hashlib
import json
import os
import shutil

import numpy as np

from .config import GenConfig


def ensure_dirs(workdir: str) -> None:
    for sub in ("frames", "derived", "fused", "reports", "checkpoints"):
        os.makedirs(os.path.join(workdir, sub), exist_ok=True)


def stable_config_fingerprint(cfg: GenConfig) -> str:
    """对生成配置做稳定哈希，作为缓存目录与增量重算的依据。"""
    payload = json.dumps(cfg.to_dict(), sort_keys=True,
                         ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()[:16]


def dataset_fingerprint(cfg: GenConfig,
                        gain_overrides: dict | None = None) -> str:
    """数据集指纹 = 生成配置哈希 + 增益覆盖（保证参数变更后缓存隔离）。"""
    base = stable_config_fingerprint(cfg)
    if not gain_overrides:
        return base
    overrides = {str(k): float(v) for k, v in
                 sorted((gain_overrides or {}).items())}
    payload = json.dumps(
        {"config_fp": base, "gain_overrides": overrides},
        sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()[:16]


def write_json(path: str, obj) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)


def read_json(path: str):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def cache_root(workdir: str, fingerprint: str) -> str:
    return os.path.join(workdir, "derived", f"cache_{fingerprint}")


def derived_frame_dir(workdir: str, fingerprint: str, frame: int) -> str:
    return os.path.join(cache_root(workdir, fingerprint),
                        f"frame_{frame:04d}")


def stage1_paths(workdir: str, fingerprint: str, frame: int) -> tuple[str, str]:
    ddir = derived_frame_dir(workdir, fingerprint, frame)
    return (os.path.join(ddir, "stage1_arrays.npz"),
            os.path.join(ddir, "stage1_report.json"))


def fusion_paths(workdir: str, fingerprint: str, frame: int) -> tuple[str, str]:
    ddir = derived_frame_dir(workdir, fingerprint, frame)
    return (os.path.join(ddir, "fusion_arrays.npz"),
            os.path.join(ddir, "fusion_report.json"))


def save_derived_frame(workdir: str, fingerprint: str, frame: int,
                       arrays: dict, report: dict) -> None:
    ddir = derived_frame_dir(workdir, fingerprint, frame)
    os.makedirs(ddir, exist_ok=True)
    np.savez(os.path.join(ddir, "arrays.npz"), **arrays)
    write_json(os.path.join(ddir, "frame_report.json"), report)


def load_derived_frame(workdir: str, fingerprint: str, frame: int):
    ddir = derived_frame_dir(workdir, fingerprint, frame)
    arrays = np.load(os.path.join(ddir, "arrays.npz"))
    report = read_json(os.path.join(ddir, "frame_report.json"))
    return arrays, report


def derived_frame_exists(workdir: str, fingerprint: str, frame: int) -> bool:
    arr_path, rep_path = stage1_paths(workdir, fingerprint, frame)
    return os.path.exists(arr_path) and os.path.exists(rep_path)


def save_stage1(workdir, fingerprint, frame, arrays, report):
    arr_path, rep_path = stage1_paths(workdir, fingerprint, frame)
    os.makedirs(os.path.dirname(arr_path), exist_ok=True)
    np.savez(arr_path, **arrays)
    write_json(rep_path, report)


def load_stage1(workdir, fingerprint, frame):
    arr_path, rep_path = stage1_paths(workdir, fingerprint, frame)
    return np.load(arr_path), read_json(rep_path)


def save_fusion_cache(workdir, fingerprint, frame, arrays, report):
    arr_path, rep_path = fusion_paths(workdir, fingerprint, frame)
    os.makedirs(os.path.dirname(arr_path), exist_ok=True)
    np.savez(arr_path, **arrays)
    write_json(rep_path, report)


def load_fusion_cache(workdir, fingerprint, frame):
    arr_path, rep_path = fusion_paths(workdir, fingerprint, frame)
    if not (os.path.exists(arr_path) and os.path.exists(rep_path)):
        return None
    return np.load(arr_path), read_json(rep_path)


def fused_path(workdir: str, fingerprint: str, frame: int) -> str:
    return os.path.join(workdir, "fused", f"cache_{fingerprint}",
                        f"fused_{frame:04d}.npy")


def fused_exists(workdir: str, fingerprint: str, frame: int) -> bool:
    return os.path.exists(fused_path(workdir, fingerprint, frame))


def save_fused(workdir: str, fingerprint: str, frame: int,
               fused: np.ndarray, payload: dict) -> None:
    path = fused_path(workdir, fingerprint, frame)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    np.save(path, fused)
    write_json(path.replace(".npy", "_summary.json"), payload)


def checkpoint_path(workdir: str, fingerprint: str) -> str:
    return os.path.join(workdir, "checkpoints",
                        f"progress_{fingerprint}.json")


def save_checkpoint(workdir: str, fingerprint: str, state: dict) -> None:
    write_json(checkpoint_path(workdir, fingerprint), state)


def load_checkpoint(workdir: str, fingerprint: str):
    path = checkpoint_path(workdir, fingerprint)
    if os.path.exists(path):
        return read_json(path)
    return None


def write_ppm(path: str, image: np.ndarray) -> None:
    """无第三方依赖写 PPM(P6)，便于直接查看整数像素图像。"""
    arr = np.clip(image, 0, 255).astype(np.uint8)
    h, w = arr.shape[:2]
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        header = f"P6\n{w} {h}\n255\n".encode("ascii")
        fh.write(header)
        fh.write(arr.tobytes())


def reset_workdir_outputs(workdir: str) -> None:
    for sub in ("derived", "fused", "reports", "checkpoints"):
        target = os.path.join(workdir, sub)
        if os.path.exists(target):
            shutil.rmtree(target)
        os.makedirs(target, exist_ok=True)
