"""Generate deterministic gallery scene and ground-truth sample files."""

from __future__ import annotations

import os
import sys

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from gallery_ssr.scene import generate_scene, mutate_scene, save_scene
from gallery_ssr.truth import build_truth, save_truth

BASE_SEED = 42
OUT_DIR = os.path.join(os.path.dirname(__file__), "..", "scenes")


def main():
    out_dir = os.path.abspath(OUT_DIR)
    os.makedirs(out_dir, exist_ok=True)
    rng = np.random.default_rng(BASE_SEED * 31 + 7)

    base = generate_scene(BASE_SEED)
    save_scene(base, os.path.join(out_dir, "gallery_base.scene.json"))
    save_truth(build_truth(base), os.path.join(out_dir, "gallery_base.truth.json"))

    mutations = {
        "gallery_antenna_move": {
            "kind": "antenna_position",
            "delta": [
                round(float(v), 4)
                for v in rng.uniform([-1.5, -1.0, -0.4], [1.5, 1.0, 0.4])
            ],
        },
        "gallery_frequency": {
            "kind": "frequency",
            "frequency_ghz": round(float(rng.uniform(5.0, 9.0)), 4),
        },
        "gallery_obstacle_shift": {
            "kind": "obstacle_shift",
            "index": 1,
            "delta": [
                round(float(v), 4)
                for v in rng.uniform([-1.2, -0.8, 0.0], [1.2, 0.8, 0.0])
            ],
        },
    }
    for name, mutation in mutations.items():
        variant = mutate_scene(base, mutation, rng)
        save_scene(variant, os.path.join(out_dir, "%s.scene.json" % name))
        save_truth(
            build_truth(variant, mutation=mutation),
            os.path.join(out_dir, "%s.truth.json" % name),
        )
        print("wrote %s" % name)
    print("samples written to %s" % out_dir)


if __name__ == "__main__":
    main()
