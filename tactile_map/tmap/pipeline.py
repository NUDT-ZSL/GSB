"""流水线编排与结果持久化。

run_pipeline 串联 需求2->3->4；load_image/validate_inputs 实现需求1
的校验与 E_DECODE / E_PARA 错误；缓存读写供需求6增量重算复用。
"""

from __future__ import annotations

import hashlib
import json
import os

import numpy as np
from PIL import Image

from . import edges, primitives, subpixel
from .config import ParamError


class DecodeError(Exception):
    """图像解码失败。CLI 层渲染为 `E_DECODE <filename>`。"""

    def __init__(self, filename: str, message: str):
        self.filename = filename
        super().__init__(f"E_DECODE file={filename}: {message}")


def load_image(path: str) -> np.ndarray:
    if not os.path.isfile(path):
        raise DecodeError(path, "file not found")
    try:
        with Image.open(path) as im:
            arr = np.array(im)
    except Exception as exc:  # Pillow 抛出各类解码异常
        raise DecodeError(path, str(exc))
    if arr.ndim == 3 and arr.shape[2] == 1:
        arr = arr[:, :, 0]
    if arr.ndim != 2:
        raise DecodeError(path, f"expect single-channel grayscale, got shape {arr.shape}")
    return arr


def load_ground_truth(path: str) -> dict:
    if not os.path.isfile(path):
        raise DecodeError(path, "ground-truth file not found")
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (json.JSONDecodeError, OSError) as exc:
        raise DecodeError(path, f"cannot parse ground truth: {exc}")


def validate_inputs(img: np.ndarray, gt: dict, cfg: dict) -> list:
    """校验图像与真值同参数配置一致。返回参与定位的符号编号列表。"""
    h, w = img.shape
    exp_w, exp_h = cfg["resolution"]
    if (w, h) != (exp_w, exp_h):
        raise ParamError("resolution", f"image is {w}x{h}, config declares {exp_w}x{exp_h}")
    if (w, h) != (gt.get("width"), gt.get("height")):
        raise ParamError("resolution", "image size mismatch with ground-truth header")
    if img.dtype == np.uint8 and cfg["bit_depth"] != 8:
        raise ParamError("bit_depth", f"image is 8-bit, config declares {cfg['bit_depth']}")
    if img.dtype == np.uint16 and cfg["bit_depth"] != 16:
        raise ParamError("bit_depth", f"image is 16-bit, config declares {cfg['bit_depth']}")
    bs = cfg["block_size"]
    if w % bs != 0 or h % bs != 0:
        raise ParamError("block_size", f"image {w}x{h} not divisible by block_size {bs}")
    symbols = gt.get("symbols", [])
    if cfg["symbol_count"] and len(symbols) != cfg["symbol_count"]:
        raise ParamError(
            "symbol_count",
            f"ground truth has {len(symbols)} symbols, config declares {cfg['symbol_count']}",
        )
    return [int(s["id"]) for s in symbols]


def run_pipeline(img: np.ndarray, cfg: dict):
    """边缘候选 -> 亚像素 -> 链 -> 基元。返回结果字典。"""
    er = edges.detect_edges(
        img, cfg["sigma"], cfg["low_threshold"], cfg["high_threshold"]
    )
    sp = subpixel.refine_subpixel(er)
    chains = primitives.build_chains(er.edge_mask)
    prims = primitives.fit_primitives(sp, er.edge_mask, cfg, chains=chains)
    prims = primitives.merge_compatible_arcs(prims, sp.sub_xy, cfg)
    return {"edges": er, "subpix": sp, "chains": chains, "primitives": prims}


def image_hash(img: np.ndarray) -> str:
    return hashlib.sha1(img.tobytes()).hexdigest()


def save_cache(cache_dir: str, img: np.ndarray, cfg: dict, result: dict) -> str:
    from .config import param_hash

    os.makedirs(cache_dir, exist_ok=True)
    key = image_hash(img)
    er, sp = result["edges"], result["subpix"]
    np.savez_compressed(
        os.path.join(cache_dir, f"{key}.npz"),
        mag=er.mag,
        ang=er.ang,
        edge_mask=er.edge_mask,
        strong_mask=er.strong_mask,
        weak_mask=er.weak_mask,
        kept_weak_mask=er.kept_weak_mask,
        pixel_yx=sp.pixel_yx,
        sub_xy=sp.sub_xy,
        offset=sp.offset,
        grad_dir=sp.grad_dir,
        strength=sp.strength,
    )
    prim_dicts = []
    for p in result["primitives"]:
        d = p.to_dict()
        d["pixel_coords"] = [list(map(int, sp.pixel_yx[i])) for i in p.point_indices]
        prim_dicts.append(d)
    meta = {
        "param_hash": param_hash(cfg),
        "cfg": {k: cfg[k] for k in ("sigma", "low_threshold", "high_threshold",
                                     "residual_threshold", "min_support",
                                     "split_angle_deg")},
        "chains": [[list(map(int, p)) for p in c] for c in result["chains"]],
        "primitives": prim_dicts,
        "weak_links": {f"{y},{x}": v for (y, x), v in er.weak_links.items()},
    }
    with open(os.path.join(cache_dir, f"{key}.json"), "w", encoding="utf-8") as fh:
        json.dump(meta, fh, ensure_ascii=False)
    return key


def load_cache(cache_dir: str, img: np.ndarray):
    key = image_hash(img)
    npz_path = os.path.join(cache_dir, f"{key}.npz")
    json_path = os.path.join(cache_dir, f"{key}.json")
    if not (os.path.isfile(npz_path) and os.path.isfile(json_path)):
        return None
    data = np.load(npz_path)
    with open(json_path, "r", encoding="utf-8") as fh:
        meta = json.load(fh)
    return {"arrays": {k: data[k] for k in data.files}, "meta": meta, "key": key}
