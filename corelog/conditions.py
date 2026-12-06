"""条件提取：结构条件（层理方向直方图 + 颗粒纹理统计）与文本语义向量，
按固定比例拼接为条件潜变量，并分别保留结构/文本分量以便归因。"""

from __future__ import annotations

import re
import zlib

import numpy as np

from . import CONDITION_TEXT_VERSION
from .generator import GRAIN_CLASSES, LITHOLOGIES, STRUCT_CN

TEXT_VEC_DIM = 16
N_ORIENT_BINS = 18          # 10°/bin，覆盖 [0,180)
GLCM_LEVELS = 8
ALPHA_STRUCT = 0.6          # 结构条件占比
TEXT_DIP_WEIGHT = 0.4       # 文本倾角对解码方向的权重

VOCAB = (
    list(LITHOLOGIES)
    + list(GRAIN_CLASSES)
    + list(STRUCT_CN.values())
    + ["平行层理", "水平层理", "交错层理", "层理倾角", "颗粒", "岩芯", "补全"]
)


def normalize_text(text: str) -> list:
    """文本归一化：去标点、小写、按词切分。"""
    cleaned = re.sub(r"[，。；、：:,.;°\s]+", " ", text.strip().lower())
    return [tok for tok in cleaned.split(" ") if tok]


def word_vector(word: str) -> np.ndarray:
    """本地固定词向量表：词 -> 确定性向量（离线、可复现）。"""
    seed = zlib.crc32(word.encode("utf-8")) & 0x7FFFFFFF
    vec = np.random.RandomState(seed).normal(size=TEXT_VEC_DIM)
    return vec / (np.linalg.norm(vec) + 1e-12)


def extract_dip(text: str):
    m = re.search(r"倾角\s*(\d+(?:\.\d+)?)", text)
    return float(m.group(1)) if m else None


def text_vector(text: str) -> np.ndarray:
    """句级语义向量：归一化后词向量均值（倾角数值并入）。"""
    tokens = normalize_text(text)
    vecs = []
    for tok in tokens:
        num = re.fullmatch(r"层理倾角(\d+(?:\.\d+)?)", tok)
        if num:
            vecs.append(word_vector("层理倾角"))
            continue
        vecs.append(word_vector(tok))
    if not vecs:
        vecs.append(word_vector("空"))
    sent = np.mean(vecs, axis=0)
    return sent / (np.linalg.norm(sent) + 1e-12)


def to_gray(img: np.ndarray) -> np.ndarray:
    return img.astype(np.float64).mean(axis=2)


def orientation_field(gray: np.ndarray):
    """由灰度梯度估计逐像素层理方向（度，[0,180)）与置信权重。"""
    gy, gx = np.gradient(gray)
    mag = np.hypot(gx, gy)
    orient = (np.degrees(np.arctan2(gy, gx)) + 90.0) % 180.0
    return orient, mag


def orientation_histogram(gray: np.ndarray, n_bins: int = N_ORIENT_BINS):
    orient, mag = orientation_field(gray)
    hist, _ = np.histogram(orient, bins=n_bins, range=(0.0, 180.0), weights=mag)
    total = hist.sum()
    return hist / total if total > 0 else hist


def dominant_orientation(hist: np.ndarray) -> float:
    """轴对称数据的加权主方向（度）。"""
    centers = (np.arange(len(hist)) + 0.5) * (180.0 / len(hist))
    rad = np.deg2rad(2.0 * centers)
    sin2 = float(np.sum(hist * np.sin(rad)))
    cos2 = float(np.sum(hist * np.cos(rad)))
    return float(np.degrees(0.5 * np.arctan2(sin2, cos2)) % 180.0)


def glcm(gray: np.ndarray, levels: int = GLCM_LEVELS) -> np.ndarray:
    """四方向灰度共生矩阵（距离 1），形状 (levels, levels, 4)。"""
    q = np.clip((gray / 256.0 * levels).astype(np.int64), 0, levels - 1)
    offsets = [(0, 1), (1, 1), (1, 0), (1, -1)]
    out = np.zeros((levels, levels, len(offsets)), dtype=np.float64)
    for k, (dy, dx) in enumerate(offsets):
        a = q[max(0, -dy): q.shape[0] - max(0, dy), max(0, -dx): q.shape[1] - max(0, dx)]
        b = q[max(0, dy): q.shape[0] - max(0, -dy), max(0, dx): q.shape[1] - max(0, -dx)]
        flat = np.bincount(a.ravel() * levels + b.ravel(), minlength=levels * levels)
        m = flat.reshape(levels, levels)
        m = m + m.T  # 对称化
        out[:, :, k] = m / (m.sum() + 1e-12)
    return out


def texture_stats(gray: np.ndarray) -> np.ndarray:
    g = glcm(gray)
    levels = g.shape[0]
    idx = np.arange(levels)
    di = np.abs(idx[:, None] - idx[None, :])
    contrast = float(np.sum(g * di[:, :, None] ** 2))
    homogeneity = float(np.sum(g / (1.0 + di[:, :, None])))
    energy = float(np.sum(g ** 2))
    stats = np.array(
        [gray.mean() / 255.0, gray.std() / 128.0, contrast, homogeneity, energy],
        dtype=np.float64,
    )
    return stats


def structural_condition(above_gray: np.ndarray, below_gray: np.ndarray) -> dict:
    """从缺失段上下相邻窗口提取结构条件。"""
    hist_a = orientation_histogram(above_gray)
    hist_b = orientation_histogram(below_gray)
    stats_a = texture_stats(above_gray)
    stats_b = texture_stats(below_gray)
    vector = np.concatenate([hist_a, hist_b, stats_a, stats_b])
    vector = vector / (np.linalg.norm(vector) + 1e-12)
    return {
        "vector": vector,
        "hist_above": hist_a,
        "hist_below": hist_b,
        "dom_above": dominant_orientation(hist_a),
        "dom_below": dominant_orientation(hist_b),
        "stats_above": stats_a,
        "stats_below": stats_b,
    }


def build_condition_latent(struct_vec: np.ndarray, text_vec: np.ndarray):
    """结构/文本按固定比例拼接为条件潜变量，分量分别保留。"""
    struct_part = ALPHA_STRUCT * struct_vec
    text_part = (1.0 - ALPHA_STRUCT) * text_vec
    latent = np.concatenate([struct_part, text_part])
    record = {
        "alpha_struct": ALPHA_STRUCT,
        "condition_text_version": CONDITION_TEXT_VERSION,
        "struct_component": [round(float(v), 8) for v in struct_part],
        "text_component": [round(float(v), 8) for v in text_part],
    }
    return latent, record
