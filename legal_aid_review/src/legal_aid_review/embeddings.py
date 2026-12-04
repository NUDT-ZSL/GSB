"""Fixed-dimension speaker embeddings and cosine similarity decisions.

Primary embedding (requirement 3):

* start from the channel-group CMN MFCC frames (requirement 2 output);
* whiten each cepstral dimension with the batch-wide standard deviation so
  that high-order coefficients do not dominate the cosine;
* pool the valid (VAD speech) frames by mean to a fixed 13-dimensional vector;
* L2-normalise; the pairwise cosine matrix is ``E @ E.T``.

The same pooling with raw (un-compensated) MFCC gives the "before CMN"
ablation used for the compensation improvement record.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .features import FrameFeatures
from .vad import VadResult


@dataclass
class EmbeddingSet:
    ids: list[str]
    embeddings: np.ndarray       # (N, D) L2-normalised
    matrix: np.ndarray           # (N, N) cosine
    dimension: int
    global_std: np.ndarray
    compensated: bool

    def score(self, id_a: str, id_b: str) -> float:
        ia = self.ids.index(id_a)
        ib = self.ids.index(id_b)
        return float(self.matrix[ia, ib])


def build_embeddings(features: dict[str, FrameFeatures],
                     vad_results: dict[str, VadResult],
                     ids: list[str], *,
                     compensated: bool = True,
                     whiten: bool = True) -> EmbeddingSet:
    key = "mfcc_cmn" if compensated else "mfcc"
    mats = [getattr(features[rid], key) for rid in ids]
    pooled_std = np.concatenate(mats, axis=0).std(axis=0)
    global_std = pooled_std + 1e-6 if whiten else np.ones(mats[0].shape[1])

    vectors: list[np.ndarray] = []
    for rid, mat in zip(ids, mats):
        mask = vad_results[rid].mask
        if mask.any():
            speech = mat[mask]
        else:
            speech = mat
        vec = speech.mean(axis=0) / global_std
        norm = np.linalg.norm(vec)
        vectors.append(vec / (norm + 1e-12))
    emb = np.stack(vectors, axis=0)
    matrix = emb @ emb.T
    return EmbeddingSet(ids=list(ids), embeddings=emb, matrix=matrix,
                        dimension=int(emb.shape[1]), global_std=global_std,
                        compensated=compensated)


def classify_pair(score: float, accept_cos: float, review_cos: float) -> str:
    """Three-tier verdict.

    ``score >= accept_cos``          -> ``accept`` (accept same consultant)
    ``score <= review_cos``          -> ``reject`` (reject same consultant)
    otherwise                        -> ``manual_review``
    """
    if score >= accept_cos:
        return "accept"
    if score <= review_cos:
        return "reject"
    return "manual_review"


def candidate_ranking(query_id: str, candidate_ids: list[str],
                      emb_set: EmbeddingSet) -> list[dict]:
    qi = emb_set.ids.index(query_id)
    rows = []
    for cand in candidate_ids:
        ci = emb_set.ids.index(cand)
        rows.append({"candidate_id": cand, "score": float(emb_set.matrix[qi, ci])})
    rows.sort(key=lambda row: -row["score"])
    if len(rows) >= 2:
        rows[0]["margin"] = rows[0]["score"] - rows[1]["score"]
    else:
        rows[0]["margin"] = 1.0
    return rows
