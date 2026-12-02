#!/usr/bin/env python3
"""Standalone fixed-seed scene + smoke-field generator.

Equivalent to ``python -m smoke_egress.cli generate``; kept as the explicit
generation script requested by the task environment.  Run once to produce
``scene/`` (corridor geometry, extinction field, lights, viewpoints and
analytic reference irradiance samples).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from smoke_egress import MASTER_SEED  # noqa: E402
from smoke_egress.generator import generate_scene  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate the fixed-seed SmokeEgress scene")
    parser.add_argument("--scene-dir", default="scene")
    parser.add_argument("--seed", type=int, default=MASTER_SEED)
    args = parser.parse_args()
    scene = generate_scene(args.scene_dir, seed=args.seed)
    print(f"scene written to {args.scene_dir}: "
          f"{len(scene.patches)} patches, {len(scene.lights)} lights, "
          f"{len(scene.viewpoints)} viewpoints, "
          f"{len(scene.reference_points)} reference points")
    print(f"smoke_version={scene.versions['smoke_version']} "
          f"light_config_version={scene.versions['light_config_version']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
