"""Generate the committed deterministic sample bundles."""

from __future__ import annotations

import argparse
from pathlib import Path

from transparent_hull.samplegen import generate_bundle


DEFAULT_SEED = 20261206


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("data/scene_four_layers"))
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--layers", type=int, choices=[2, 3, 4], default=4)
    parser.add_argument("--occluded", action="store_true")
    parser.add_argument(
        "--preset",
        choices=["all", "four_layers", "two_layers", "occluded_pit"],
        default=None,
        help="write the standard acceptance bundles under data/",
    )
    args = parser.parse_args()
    if args.preset == "all":
        root = Path("data")
        generate_bundle(root / "scene_two_layers", seed=args.seed, layer_count=2)
        generate_bundle(root / "scene_four_layers", seed=args.seed, layer_count=4)
        generate_bundle(
            root / "scene_occluded_pit",
            seed=args.seed,
            layer_count=4,
            occluded=True,
        )
        return 0
    if args.preset == "four_layers":
        args.out = Path("data/scene_four_layers")
        args.layers = 4
    elif args.preset == "two_layers":
        args.out = Path("data/scene_two_layers")
        args.layers = 2
    elif args.preset == "occluded_pit":
        args.out = Path("data/scene_occluded_pit")
        args.layers = 4
        args.occluded = True
    generate_bundle(
        args.out,
        seed=args.seed,
        layer_count=args.layers,
        occluded=args.occluded,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
