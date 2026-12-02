from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any

from .config import load_config, validate_config
from .errors import PetroError
from .generator import generate_sample
from .io_utils import load_binary_png
from .pipeline import analyze_sample
from .skeleton import validate_skeleton
from .snapshot import (
    compare_reports,
    list_rounds,
    read_latest,
    read_snapshot,
    read_snapshot_report,
)


DEFAULT_CONFIG_PATH = Path("configs/default_sample.json")
PROJECT_ROOT = Path(__file__).resolve().parent.parent


class JsonArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        field = None
        match = re.search(r"argument (--[A-Za-z0-9_-]+)", message)
        if match:
            field = match.group(1).lstrip("-").replace("-", "_")
        raise PetroError("E_PARAM", message, field)


def _resolve_default_config(path: Path) -> Path:
    if path.exists():
        return path
    candidate = PROJECT_ROOT / path
    if candidate.exists():
        return candidate
    return path


def _gap_overrides(values: list[str] | None) -> list[dict[str, Any]] | None:
    if not values:
        return None
    gaps = []
    for index, value in enumerate(values, start=1):
        parts = value.split(":")
        if len(parts) == 3:
            throat_id, fraction, length = parts
            gap_id = f"GAP-{throat_id}-{index:02d}"
        elif len(parts) == 4:
            gap_id, throat_id, fraction, length = parts
        else:
            raise PetroError(
                "E_PARAM",
                "gap override must be THROAT:FRACTION:LENGTH or "
                "GAP_ID:THROAT:FRACTION:LENGTH",
                "injection_gaps",
            )
        try:
            fraction_value = float(fraction)
            length_value = int(length)
        except ValueError as exc:
            raise PetroError(
                "E_PARAM",
                f"invalid gap override {value!r}",
                "injection_gaps",
            ) from exc
        gaps.append(
            {
                "gap_id": gap_id,
                "throat_id": throat_id,
                "center_fraction": fraction_value,
                "length_px": length_value,
            }
        )
    return gaps


def _config_from_args(args: argparse.Namespace) -> Any:
    config_path = _resolve_default_config(Path(args.config))
    config = load_config(config_path)
    payload = config.to_dict()
    for key in ("sample_id", "seed", "se_scale"):
        value = getattr(args, key, None)
        if value is not None:
            payload[key] = value
    for key in ("width", "height", "throat_width"):
        value = getattr(args, key, None)
        if value is not None:
            payload[key] = value
    if getattr(args, "noise_density", None) is not None:
        payload["noise_density"] = args.noise_density
    gaps = _gap_overrides(getattr(args, "gap", None))
    if gaps is not None:
        payload["injection_gaps"] = gaps
    return validate_config(payload)


def _add_generation_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--config", default=str(DEFAULT_CONFIG_PATH))
    parser.add_argument("--data-root", default="data")
    parser.add_argument("--sample-id", default=None)
    parser.add_argument("--width", type=int, default=None)
    parser.add_argument("--height", type=int, default=None)
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--noise-density", type=float, default=None)
    parser.add_argument("--throat-width", type=int, default=None)
    parser.add_argument("--se-scale", type=int, default=None)
    parser.add_argument(
        "--gap",
        action="append",
        default=None,
        metavar="THROAT:FRACTION:LENGTH",
        help="replace configured injection gaps (repeatable)",
    )


def _print_payload(payload: dict[str, Any], pretty: bool) -> None:
    if pretty:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))


def _add_pretty_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--pretty",
        action="store_true",
        default=argparse.SUPPRESS,
        help="indent JSON output",
    )


def _generate(args: argparse.Namespace) -> dict[str, Any]:
    config = _config_from_args(args)
    result = generate_sample(config, Path(args.data_root))
    return {
        "ok": True,
        "sample_id": result.config.sample_id,
        "data_dir": str(result.data_dir),
        "fingerprint": result.manifest["fingerprint"],
        "dimensions": result.manifest["dimensions"],
        "structure_counts": result.manifest["structure_counts"],
        "noise": result.connections["noise_generation"],
        "routes": result.connections["routes"],
        "injection_gaps": result.connections["injection_gaps"],
        "artifacts": {
            "mask": str(result.data_dir / "mask.png"),
            "truth_structure": str(result.data_dir / "truth_structure.png"),
            "connections": str(result.data_dir / "connections.json"),
            "manifest": str(result.data_dir / "manifest.json"),
        },
    }


def _analyze_from_namespace(args: argparse.Namespace) -> dict[str, Any]:
    return analyze_sample(
        sample_id=args.sample_id,
        se_scale=args.se_scale,
        round_number=args.round,
        data_root=Path(args.data_root),
        snapshot_root=Path(args.snapshot_root),
    )


def _run(args: argparse.Namespace) -> dict[str, Any]:
    generated = _generate(args)
    analysis = analyze_sample(
        sample_id=generated["sample_id"],
        se_scale=args.analyze_se_scale,
        round_number=args.round,
        data_root=Path(args.data_root),
        snapshot_root=Path(args.snapshot_root),
    )
    return {
        "ok": True,
        "sample_id": analysis["sample_id"],
        "fingerprint": generated["fingerprint"],
        "round": analysis["round"],
        "se_scale": analysis["se_scale"],
        "data_dir": generated["data_dir"],
        "snapshot_dir": analysis["snapshot_dir"],
        "previous_round": analysis["previous_round"],
        "morphology": analysis["morphology"],
        "skeleton": analysis["skeleton"],
        "topology_diff_summary": analysis["topology_diff_summary"],
        "connectivity_report": analysis["connectivity_report"],
        "breaks": analysis["breaks"],
        "false_connections": analysis["false_connections"],
        "comparison_to_previous": analysis["comparison_to_previous"],
        "artifacts": analysis["artifacts"],
    }


def _history(args: argparse.Namespace) -> dict[str, Any]:
    rounds = list_rounds(Path(args.snapshot_root), args.sample_id)
    if not rounds:
        raise PetroError(
            "E_SNAPSHOT",
            f"no snapshots found for sample {args.sample_id}",
            "sample_id",
        )
    entries = []
    for round_number in rounds:
        snapshot = read_snapshot(
            Path(args.snapshot_root), args.sample_id, round_number
        )
        entries.append(
            {
                "round": round_number,
                "se_scale": snapshot["se_scale"],
                "created_at_utc": snapshot.get("created_at_utc"),
                "overall_verdict": snapshot["overall_verdict"],
                "usable_for_permeability_simulation": snapshot[
                    "usable_for_permeability_simulation"
                ],
                "changed_connection_count": snapshot.get(
                    "changed_connection_count", 0
                ),
                "snapshot_path": snapshot["snapshot_path"],
            }
        )
    latest = read_latest(Path(args.snapshot_root), args.sample_id)
    return {
        "ok": True,
        "sample_id": args.sample_id,
        "latest": latest,
        "rounds": entries,
    }


def _show(args: argparse.Namespace) -> dict[str, Any]:
    snapshot_root = Path(args.snapshot_root)
    if args.round is None:
        latest = read_latest(snapshot_root, args.sample_id)
        round_number = int(latest["round"])
    else:
        round_number = int(args.round)
    snapshot = read_snapshot(snapshot_root, args.sample_id, round_number)
    payload: dict[str, Any] = {
        "ok": True,
        "sample_id": args.sample_id,
        "round": round_number,
        "snapshot": snapshot,
    }
    if args.with_report:
        payload["connectivity_report"] = read_snapshot_report(
            snapshot_root, args.sample_id, round_number
        )
    return payload


def _compare(args: argparse.Namespace) -> dict[str, Any]:
    snapshot_root = Path(args.snapshot_root)
    rounds = list_rounds(snapshot_root, args.sample_id)
    if not rounds:
        raise PetroError(
            "E_SNAPSHOT",
            f"no snapshots found for sample {args.sample_id}",
            "sample_id",
        )
    current_round = int(args.current) if args.current is not None else rounds[-1]
    if args.previous is None:
        previous_candidates = [item for item in rounds if item < current_round]
        if not previous_candidates:
            raise PetroError(
                "E_SNAPSHOT",
                f"round {current_round} has no earlier round to compare",
                "previous",
            )
        previous_round = previous_candidates[-1]
    else:
        previous_round = int(args.previous)
    for round_number in (previous_round, current_round):
        if round_number not in rounds:
            raise PetroError(
                "E_SNAPSHOT",
                f"snapshot round {round_number} not found",
                "round",
                details={"available_rounds": rounds},
            )
    previous_report = read_snapshot_report(
        snapshot_root, args.sample_id, previous_round
    )
    current_report = read_snapshot_report(
        snapshot_root, args.sample_id, current_round
    )
    previous_snapshot = read_snapshot(
        snapshot_root, args.sample_id, previous_round
    )
    current_snapshot = read_snapshot(
        snapshot_root, args.sample_id, current_round
    )
    comparison = compare_reports(
        previous_report,
        current_report,
        previous_round,
        current_round,
        previous_snapshot,
        current_snapshot,
    )
    return {
        "ok": True,
        "sample_id": args.sample_id,
        "comparison": comparison,
    }


def _validate_skeleton_command(args: argparse.Namespace) -> dict[str, Any]:
    mask = load_binary_png(Path(args.mask))
    skeleton = load_binary_png(Path(args.skeleton))
    validation = validate_skeleton(skeleton, mask, original_mask=mask)
    return {
        "ok": True,
        "mask": args.mask,
        "skeleton": args.skeleton,
        "validation": validation,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = JsonArgumentParser(
        prog="petro-connectivity",
        description="Carbonate thin-section pore-throat connectivity verification",
    )
    parser.add_argument("--pretty", action="store_true", help="indent JSON output")
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate_parser = subparsers.add_parser(
        "generate", help="generate a deterministic thin-section sample"
    )
    _add_generation_arguments(generate_parser)
    _add_pretty_argument(generate_parser)
    generate_parser.set_defaults(func=_generate)

    analyze_parser = subparsers.add_parser(
        "analyze", help="denoise, skeletonize, verify and snapshot a sample"
    )
    analyze_parser.add_argument("--sample-id", required=True)
    analyze_parser.add_argument("--se-scale", type=int, default=None)
    analyze_parser.add_argument("--round", type=int, default=None)
    analyze_parser.add_argument("--data-root", default="data")
    analyze_parser.add_argument("--snapshot-root", default="snapshots")
    _add_pretty_argument(analyze_parser)
    analyze_parser.set_defaults(func=_analyze_from_namespace)

    run_parser = subparsers.add_parser(
        "run", help="generate and analyze in one invocation"
    )
    _add_generation_arguments(run_parser)
    run_parser.add_argument("--analyze-se-scale", type=int, default=None)
    run_parser.add_argument("--round", type=int, default=None)
    run_parser.add_argument("--snapshot-root", default="snapshots")
    _add_pretty_argument(run_parser)
    run_parser.set_defaults(func=_run)

    history_parser = subparsers.add_parser(
        "history", help="list persisted rounds for a sample"
    )
    history_parser.add_argument("--sample-id", required=True)
    history_parser.add_argument("--snapshot-root", default="snapshots")
    _add_pretty_argument(history_parser)
    history_parser.set_defaults(func=_history)

    show_parser = subparsers.add_parser(
        "show", help="load a persisted snapshot (latest by default)"
    )
    show_parser.add_argument("--sample-id", required=True)
    show_parser.add_argument("--round", type=int, default=None)
    show_parser.add_argument("--snapshot-root", default="snapshots")
    show_parser.add_argument("--with-report", action="store_true")
    _add_pretty_argument(show_parser)
    show_parser.set_defaults(func=_show)

    compare_parser = subparsers.add_parser(
        "compare", help="compare connectivity conclusions between rounds"
    )
    compare_parser.add_argument("--sample-id", required=True)
    compare_parser.add_argument("--previous", type=int, default=None)
    compare_parser.add_argument("--current", type=int, default=None)
    compare_parser.add_argument("--snapshot-root", default="snapshots")
    _add_pretty_argument(compare_parser)
    compare_parser.set_defaults(func=_compare)

    skeleton_parser = subparsers.add_parser(
        "validate-skeleton",
        help="validate skeleton containment and connectivity against a mask",
    )
    skeleton_parser.add_argument("--mask", required=True)
    skeleton_parser.add_argument("--skeleton", required=True)
    _add_pretty_argument(skeleton_parser)
    skeleton_parser.set_defaults(func=_validate_skeleton_command)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
        payload = args.func(args)
        _print_payload(payload, bool(getattr(args, "pretty", False)))
        return 0
    except PetroError as exc:
        _print_payload(exc.to_dict(), True)
        return 2
    except FileNotFoundError as exc:
        payload = PetroError(
            "E_PARAM", f"required local file not found: {exc.filename}", "file"
        ).to_dict()
        _print_payload(payload, True)
        return 2
    except Exception as exc:
        payload = PetroError(
            "E_INTERNAL",
            f"{type(exc).__name__}: {exc}",
        ).to_dict()
        _print_payload(payload, True)
        return 1
