"""One-command transparent coating inspection pipeline."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from transparent_hull.errors import SceneValidationError
from transparent_hull.pipeline import run_pipeline


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--data",
        type=Path,
        default=Path("data/scene_four_layers"),
        help="sample bundle directory",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("output/scene_four_layers"),
        help="result directory",
    )
    parser.add_argument("--max-overlays", type=int, default=2)
    parser.add_argument("--modify-layer", type=int, default=1)
    parser.add_argument("--thickness-delta", type=float, default=0.004)
    parser.add_argument("--ior", type=float, default=None)
    parser.add_argument("--transmittance-threshold", type=float, default=0.05)
    parser.add_argument("--color-tolerance", type=float, default=0.020)
    args = parser.parse_args()
    try:
        result = run_pipeline(
            args.data,
            args.output,
            max_semi_transparent_layers=args.max_overlays,
            modify_layer=args.modify_layer,
            thickness_delta=args.thickness_delta,
            ior=args.ior,
            transmittance_threshold=args.transmittance_threshold,
            color_tolerance=args.color_tolerance,
        )
    except SceneValidationError as exc:
        payload = exc.to_dict()
        args.output.mkdir(parents=True, exist_ok=True)
        (args.output / "error.json").write_text(
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        print(json.dumps(payload, ensure_ascii=False), file=sys.stderr)
        return 2
    except Exception as exc:  # deterministic CLI failure, never silent
        payload = {"code": "E_RUNTIME", "message": str(exc)}
        print(json.dumps(payload, ensure_ascii=False), file=sys.stderr)
        return 3
    a = result["acceptance"]
    print(
        json.dumps(
            {
                "status": "ok",
                "output": str(args.output),
                "fragment_depth_order_ok": a["fragment_depth_order_ok"],
                "fully_occluded_pits": a["fully_occluded_pits"],
                "local_full_exact": a["local_full_exact"],
                "unaffected_pixels_exact": a["unaffected_pixels_exact"],
                "diagnostic_view": str(args.output / "diagnostics/diagnostic_view.png"),
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
