#!/usr/bin/env python3
"""Generate the fixed-seed composite laminate sample and LOD references."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from composite_lod.paths import load_json
from composite_lod.sample_build import generate_and_save_sample


def main() -> int:
    config_path = sys.argv[1] if len(sys.argv) > 1 else "config/kernel_config.json"
    config = load_json(config_path)
    sample, lod_hierarchies, sample_path = generate_and_save_sample(config)
    print(f"Generated sample: {sample_path}")
    print(f"Seed: {sample.seed}; layers: {len(sample.layers)}; markers: {len(sample.markers)}")
    for layer in sample.layers:
        hierarchy = lod_hierarchies[layer.layer_id]
        level_text = ", ".join(
            f"L{level.level}:V{level.vertex_count}/T{level.triangle_count}/E{level.error_upper_bound:.4f}"
            for level in hierarchy.levels
        )
        print(f"  {layer.name}: V={layer.vertices.shape[0]} T={layer.triangles.shape[0]} | {level_text}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
