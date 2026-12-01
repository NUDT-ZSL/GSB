"""Command line entry point for the stroke workbench.

Run the full offline pipeline:

    python3 -m strokebench.cli run --draft data/glyph_draft.json \
        --instructions data/edit_instructions.json --out output

The ``run`` subcommand is also the default when ``--draft`` is passed
directly.  Read a snapshot back and verify point-for-point reproduction with
the ``readback`` subcommand.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Sequence

from .codes import BusinessError
from .io_utils import load_json
from .pipeline import run_pipeline
from .snapshot import verify_snapshot


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m strokebench.cli",
        description="Offline scope-limited glyph stroke editing workbench.",
    )
    sub = parser.add_subparsers(dest="command")

    p_run = sub.add_parser("run", help="Parse draft + instructions and write results/checklist.")
    p_run.add_argument("--draft", required=True, help="Path to glyph_draft.json")
    p_run.add_argument("--instructions", required=True, help="Path to edit_instructions.json")
    p_run.add_argument("--out", required=True, help="Output project directory")
    p_run.set_defaults(func=_cmd_run)

    p_rb = sub.add_parser("readback", help="Verify a persisted snapshot against parameter replay.")
    p_rb.add_argument("--snapshot", required=True, help="Path to a snapshot JSON file")
    p_rb.add_argument(
        "--contour",
        help='Optional external contour JSON ({"points": [[x, y], ...]}) to compare with the snapshot.',
    )
    p_rb.set_defaults(func=_cmd_readback)
    return parser


def _cmd_run(args: argparse.Namespace) -> int:
    report = run_pipeline(args.draft, args.instructions, args.out)
    summary = report["summary"]
    print("=" * 72)
    print("Stroke Workbench - batch complete")
    print(f"  commands={summary['total_commands']} ok={summary['succeeded']} rejected={summary['rejected']}")
    print(f"  codes: E_EDIT={summary['E_EDIT']} E_SPACING={summary['E_SPACING']} "
          f"E_SNAPSHOT={summary['E_SNAPSHOT']} anomalies={summary['anomaly_strokes']}")
    print("  command results:")
    for result in report["command_results"]:
        cid = result.get("command_id")
        if result["status"] == "success":
            diag = result["generator_diagnostics"]
            ev = result.get("style_evaluation") or {}
            flags = ",".join(ev.get("anomaly_types", [])) or "in-range"
            print(f"    [OK]      {cid:28s} pts={diag['n_points']:3d} "
                  f"continuous={diag['curvature_continuous']} style={flags}")
        else:
            print(f"    [REJECT] {cid:28s} {result.get('business_code')}: {result.get('message')}")
    if report.get("layout"):
        layout = report["layout"]
        print(f"  sample sheet: {layout['svg_file']} "
              f"(bbox_disjoint={layout['all_actual_bboxes_disjoint']})")
    print(f"  report:   {args.out}/result_report.json")
    print(f"  checklist: {args.out}/verification_checklist.md")
    print("=" * 72)
    return 0


def _cmd_readback(args: argparse.Namespace) -> int:
    external: Any = None
    if args.contour:
        payload = load_json(args.contour)
        external = payload.get("points", payload) if isinstance(payload, dict) else payload
    try:
        info = verify_snapshot(args.snapshot, external_contour=external)
    except BusinessError as exc:
        print(json.dumps({"ok": False, **exc.to_dict()}, ensure_ascii=False, indent=2))
        return 2
    print(json.dumps({"ok": True, **info}, ensure_ascii=False, indent=2))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    parser = _build_parser()
    if raw and raw[0] in ("run", "readback"):
        args = parser.parse_args(raw)
    else:
        args = parser.parse_args(["run", *raw])
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
