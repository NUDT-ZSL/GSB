from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .audit import compare_inference
from .engine import InferenceConfig, infer_components
from .ledger import prepare_ledger
from .model import load_monolithic_checkpoint
from .protocol import read_json, write_json
from .reference import reference_inference
from .shards import compare_checkpoint_views, load_archive
from .synthetic import default_scenarios, generate_scenario


def _tier_value(config: dict[str, Any], keys: tuple[str, ...], override: Any) -> Any:
    if override is not None:
        return override
    for key in keys:
        if key in config:
            value = config[key]
            if isinstance(value, (list, tuple)):
                if not value:
                    raise ValueError(f"configuration tier {key!r} is empty")
                return value[0]
            return value
    return None


def _inference_payload(args: argparse.Namespace) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    if args.config:
        payload.update(read_json(args.config))
    processes = _tier_value(payload, ("processes", "process_count"), args.processes)
    micro = _tier_value(payload, ("micro_batches", "micro_batch"), args.micro_batch)
    window = _tier_value(
        payload, ("accum_windows", "accum_window"), args.accum_window
    )
    if processes is not None:
        payload["processes"] = processes
    if micro is not None:
        payload["micro_batch"] = micro
    if window is not None:
        payload["accum_window"] = window
    payload["parallel_backend"] = args.backend or payload.get(
        "parallel_backend", "process"
    )
    return payload


def _cmd_generate(args: argparse.Namespace) -> int:
    output = Path(args.out)
    output.mkdir(parents=True, exist_ok=True)
    scenarios = default_scenarios()
    if args.scenario != "all":
        scenarios = [scenario for scenario in scenarios if scenario.name == args.scenario]
        if not scenarios:
            raise SystemExit(f"unknown scenario {args.scenario!r}")
    rows = []
    for scenario in scenarios:
        rows.append(generate_scenario(output / scenario.name, scenario))
    write_json(output / "generated.json", {"scenarios": rows})
    print(json.dumps({"ok": True, "scenarios": [row["scenario"] for row in rows]}))
    return 0


def _cmd_infer(args: argparse.Namespace) -> int:
    ledger = prepare_ledger(args.ledger, args.records)
    archive = load_archive(args.archive)
    config = InferenceConfig.from_mapping(_inference_payload(args))
    result = infer_components(ledger, archive, config)
    write_json(args.out, result)
    print(
        json.dumps(
            {
                "ok": True,
                "output": str(args.out),
                "unique_component_count": result["ledger"]["unique_component_count"],
                "verdict_counts": result["verdict_counts"],
                "trusted_component_count": result["trusted_component_count"],
                "untrusted_component_count": result["untrusted_component_count"],
                "inference_seconds": result["inference_seconds"],
                "backend_used": result["execution"]["backend_used"],
            }
        )
    )
    return 0


def _cmd_reference(args: argparse.Namespace) -> int:
    ledger = prepare_ledger(args.ledger, args.records)
    checkpoint = load_monolithic_checkpoint(args.checkpoint)
    result = reference_inference(ledger, checkpoint)
    write_json(args.out, result)
    print(
        json.dumps(
            {
                "ok": True,
                "output": str(args.out),
                "unique_component_count": result["ledger"]["unique_component_count"],
                "verdict_counts": result["verdict_counts"],
            }
        )
    )
    return 0


def _cmd_compare(args: argparse.Namespace) -> int:
    candidate = read_json(args.candidate)
    reference = read_json(args.reference)
    audit = compare_inference(
        candidate,
        reference,
        tolerance=args.tolerance,
        grade_agreement_min=args.grade_agreement,
    )
    write_json(args.out, audit)
    print(json.dumps({"ok": bool(audit["ok"]), "output": str(args.out)}))
    return 0 if audit["ok"] else 1


def _cmd_verify_archive(args: argparse.Namespace) -> int:
    archive = load_archive(args.archive)
    checkpoint = load_monolithic_checkpoint(args.checkpoint)
    comparison = compare_checkpoint_views(
        checkpoint, archive, tolerance=args.tolerance
    )
    payload = {
        "archive": archive.as_dict(),
        "comparison": comparison,
        "trusted_component_count": len(archive.trusted_component_ids()),
        "untrusted_component_count": len(archive.untrusted_component_ids()),
    }
    write_json(args.out, payload)
    print(
        json.dumps(
            {
                "ok": bool(comparison["within_tolerance"]),
                "max_abs_difference": comparison["max_abs_difference"],
                "output": str(args.out),
            }
        )
    )
    return 0 if comparison["within_tolerance"] else 1


def _cmd_acceptance(args: argparse.Namespace) -> int:
    from .acceptance import run_acceptance

    result = run_acceptance(
        args.workdir,
        output_json=args.out,
        output_trace=args.trace,
    )
    print(json.dumps({"ok": bool(result["ok"]), "output": str(args.out)}))
    return 0 if result["ok"] else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="component-quality",
        description="Masked component-quality inference over sharded archives.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="create reproducible sample data")
    generate.add_argument("--out", required=True)
    generate.add_argument("--scenario", default="all")
    generate.set_defaults(func=_cmd_generate)

    infer = subparsers.add_parser("infer", help="run sharded batch inference")
    infer.add_argument("--ledger", required=True)
    infer.add_argument("--records", required=True)
    infer.add_argument("--archive", required=True)
    infer.add_argument("--config")
    infer.add_argument("--processes", type=int)
    infer.add_argument("--micro-batch", type=int)
    infer.add_argument("--accum-window", type=int)
    infer.add_argument("--backend", choices=("process", "thread", "serial"))
    infer.add_argument("--out", required=True)
    infer.set_defaults(func=_cmd_infer)

    reference = subparsers.add_parser("reference", help="run serial whole-batch reference")
    reference.add_argument("--ledger", required=True)
    reference.add_argument("--records", required=True)
    reference.add_argument("--checkpoint", required=True)
    reference.add_argument("--out", required=True)
    reference.set_defaults(func=_cmd_reference)

    compare = subparsers.add_parser("compare", help="compare candidate to reference")
    compare.add_argument("--candidate", required=True)
    compare.add_argument("--reference", required=True)
    compare.add_argument("--tolerance", type=float, default=1e-5)
    compare.add_argument("--grade-agreement", type=float, default=0.995)
    compare.add_argument("--out", required=True)
    compare.set_defaults(func=_cmd_compare)

    verify = subparsers.add_parser(
        "verify-archive", help="compare reconstructed shards with monolithic checkpoint"
    )
    verify.add_argument("--archive", required=True)
    verify.add_argument("--checkpoint", required=True)
    verify.add_argument("--tolerance", type=float, default=1e-6)
    verify.add_argument("--out", required=True)
    verify.set_defaults(func=_cmd_verify_archive)

    acceptance = subparsers.add_parser(
        "acceptance", help="run the complete multi-tier acceptance matrix"
    )
    acceptance.add_argument("--workdir", default="artifacts/acceptance_work")
    acceptance.add_argument("--out", default="artifacts/result.json")
    acceptance.add_argument("--trace", default="artifacts/trace.jsonl")
    acceptance.set_defaults(func=_cmd_acceptance)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except KeyboardInterrupt:
        return 130
    except Exception as exc:  # noqa: BLE001 - CLI must fail explicitly, not traceback silently
        print(
            json.dumps(
                {
                    "ok": False,
                    "error": type(exc).__name__,
                    "message": str(exc),
                },
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
        return 1


__all__ = ["build_parser", "main"]
