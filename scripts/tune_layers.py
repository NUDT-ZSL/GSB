#!/usr/bin/env python3
"""Development tuning helper: cache generation+flow, evaluate segmentation."""
from __future__ import annotations

import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from uvkernel.config import default_params
from uvkernel.generator import generate_sequence
from uvkernel.flow import estimate_dense_flow
from uvkernel.layers import segment_sequence
from uvkernel.pngio import write_png
from uvkernel.visualize import colorize_labels, contact_sheet

CACHE = "/tmp/uv_tune_cache.npz"


def load_cache():
    if os.path.exists(CACHE):
        z = np.load(CACHE)
        return z
    p = default_params()
    d = generate_sequence(p)
    flow, conf = estimate_dense_flow(d.frames, p["flow"])
    np.savez(CACHE, frames=d.frames, flow=flow, conf=conf,
             labels_true=d.labels_true, flow_true=d.flow_true)
    return np.load(CACHE)


def main() -> int:
    z = load_cache()
    frames, flow, conf = z["frames"], z["flow"], z["conf"]
    true = z["labels_true"]
    p = default_params()
    est, infos, clusters = segment_sequence(frames, flow, conf, p["layers"])

    agree = (est == true).reshape(frames.shape[0], -1).mean(1)
    print("per-frame agreement:", np.round(agree, 4).tolist())
    print("mean agreement:", round(float(agree.mean()), 4),
          "min:", round(float(agree.min()), 4), "at", int(agree.argmin()))
    # confusion rows=true, cols=est
    cm = np.zeros((3, 3), dtype=np.int64)
    for t in range(true.shape[0]):
        for a, b in zip(true[t].ravel(), est[t].ravel()):
            cm[int(a), int(b)] += 1
    names = ["bg", "particle", "diver"]
    print("confusion (rows=true, cols=est):")
    print("      " + " ".join(f"{n:>8}" for n in names))
    for i, n in enumerate(names):
        print(f"{n:>8} " + " ".join(f"{cm[i, j]:8d}" for j in range(3)))
    for i, n in enumerate(names):
        rec = cm[i, i] / max(cm[i].sum(), 1)
        prec = cm[i, i] / max(cm[:, i].sum(), 1)
        print(f"{n}: recall={rec:.4f} precision={prec:.4f}")

    pick = np.linspace(0, frames.shape[0] - 1, 12).astype(int)
    tiles = []
    for t in pick:
        tiles.append(colorize_labels(est[t]))
    os.makedirs("artifacts/inspect", exist_ok=True)
    write_png("artifacts/inspect/labels_est_sheet.png",
              contact_sheet(tiles, cols=4))
    # side-by-side truth/est for the hardest frames around burst
    hard = [17, 18, 19, 20, 21, 22, 23, 24]
    tiles = []
    for t in hard:
        tiles.append(colorize_labels(true[t]))
        tiles.append(colorize_labels(est[t]))
    write_png("artifacts/inspect/labels_hard_compare.png",
              contact_sheet(tiles, cols=4))
    print("wrote label sheets")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
