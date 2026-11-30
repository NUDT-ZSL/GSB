"""说话人嵌入提取、余弦相似度聚类与角色映射。

嵌入由低频对数幅度谱（承载基频/谐波差异）拼接段级能量、过零率统计量构成，
归一化为单位向量后用余弦距离做两类聚类。聚类完全确定，无随机初始化。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .config import (
    EMBED_BAND_HZ,
    EMBED_EMAG_WEIGHT,
    ROLE_AGENT,
    ROLE_CUSTOMER,
    SAMPLE_RATE,
    frame_len,
)
from .vad import VadSegment, frame_energy_and_zcr, frame_signal


@dataclass
class ClusterResult:
    labels: np.ndarray            # 每个段的聚类编号 0/1
    centroids: np.ndarray         # 两个单位质心
    similarities: np.ndarray      # 每段与其质心的余弦相似度
    cluster_to_role: dict[int, str]


def _low_band_spectrum(samples: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    n = frame_len()
    # 使用与分析帧等长的 rfft，频率分辨率固定
    spectrum = np.abs(np.fft.rfft(samples, n=n))
    freqs = np.fft.rfftfreq(n, d=1.0 / SAMPLE_RATE)
    mask = freqs <= EMBED_BAND_HZ
    return freqs[mask], spectrum[mask]


def extract_embedding(segment_samples: np.ndarray) -> np.ndarray:
    """提取单个语音段的说话人嵌入向量。"""
    frames, _ = frame_signal(segment_samples)
    energy, zcr = frame_energy_and_zcr(frames)

    spectral_rows = []
    for frame in frames:
        _, magnitude = _low_band_spectrum(frame)
        spectral_rows.append(magnitude)
    spectral = np.mean(np.stack(spectral_rows), axis=0)
    log_spectral = np.log1p(spectral)
    log_spectral /= np.linalg.norm(log_spectral) + 1e-12

    stats = np.array(
        [
            np.log1p(np.mean(energy)),
            np.std(energy) / (np.mean(energy) + 1e-12),
            np.mean(zcr),
        ],
        dtype=np.float64,
    )
    stats = stats / (np.linalg.norm(stats) + 1e-12) * EMBED_EMAG_WEIGHT

    embedding = np.concatenate([log_spectral, stats])
    return embedding / (np.linalg.norm(embedding) + 1e-12)


def extract_all_embeddings(
    samples: np.ndarray, segments: list[VadSegment]
) -> np.ndarray:
    matrix = []
    for seg in segments:
        chunk = samples[seg.start_sample : seg.end_sample]
        matrix.append(extract_embedding(chunk))
    return np.stack(matrix)


def _cosine(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    return a @ b.T


def cosine_cluster(embeddings: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """确定性两类余弦聚类：最远点初始化 + 余弦距离分配 + 质心迭代。"""
    if embeddings.shape[0] < 2:
        labels = np.zeros(embeddings.shape[0], dtype=np.int32)
        centroid = embeddings.mean(axis=0)
        centroid = centroid / (np.linalg.norm(centroid) + 1e-12)
        return labels, np.stack([centroid, centroid])

    # 第一个质心取全量均值方向，第二个取与它余弦距离最远的样本
    mean_vector = embeddings.mean(axis=0)
    mean_vector /= np.linalg.norm(mean_vector) + 1e-12
    first = int(np.argmin(_cosine(embeddings, mean_vector[None, :])))
    second = int(np.argmin(_cosine(embeddings, embeddings[first])))
    centroids = np.stack([embeddings[first], embeddings[second]])

    labels = np.zeros(embeddings.shape[0], dtype=np.int32)
    for _ in range(50):
        similarity = _cosine(embeddings, centroids)
        new_labels = np.argmax(similarity, axis=1).astype(np.int32)
        if np.array_equal(new_labels, labels) and _ > 0:
            break
        labels = new_labels
        updated = centroids.copy()
        for cluster_id in range(2):
            members = embeddings[labels == cluster_id]
            if members.shape[0] == 0:
                continue
            centroid = members.mean(axis=0)
            updated[cluster_id] = centroid / (np.linalg.norm(centroid) + 1e-12)
        centroids = updated
    return labels, centroids


def assign_roles(
    embeddings: np.ndarray, labels: np.ndarray, centroids: np.ndarray
) -> dict[int, str]:
    """把聚类编号映射为业务角色。

    人工构造音频中客服基频更低，低频能量重心也更低；
    用嵌入向量与低频谱重心对应的统计量区分，低频重心更低的聚类判为客服。
    """
    band_bins = int(EMBED_BAND_HZ / (SAMPLE_RATE / frame_len())) + 1
    freqs = np.fft.rfftfreq(frame_len(), d=1.0 / SAMPLE_RATE)[:band_bins]
    spectral_part = centroids[:, :band_bins]
    weights = np.maximum(spectral_part, 0)
    centroid_freq = (freqs[None, :] * weights).sum(axis=1) / (
        weights.sum(axis=1) + 1e-12
    )
    low_cluster = int(np.argmin(centroid_freq))
    high_cluster = 1 - low_cluster
    return {low_cluster: ROLE_AGENT, high_cluster: ROLE_CUSTOMER}


def cluster_speakers(
    embeddings: np.ndarray, existing_centroids: np.ndarray | None = None
) -> ClusterResult:
    """执行聚类；长通话后续分段可传入既有质心以保持跨段标签一致。"""
    if existing_centroids is not None:
        similarity = _cosine(embeddings, existing_centroids)
        labels = np.argmax(similarity, axis=1).astype(np.int32)
        centroids = existing_centroids
    else:
        labels, centroids = cosine_cluster(embeddings)

    similarities = np.array(
        [
            float(_cosine(embeddings[i][None, :], centroids[labels[i]][None, :])[0, 0])
            for i in range(embeddings.shape[0])
        ]
    )
    roles = assign_roles(embeddings, labels, centroids)
    return ClusterResult(labels, centroids, similarities, roles)
