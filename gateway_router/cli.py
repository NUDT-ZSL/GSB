from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

from .engine import GatewayRouter
from .models import Certificate, SNIMapping
from .reference import compare_with_reference
from .samples import (
    DEFAULT_BASE_TIME,
    DEFAULT_SEED,
    SAMPLE_BACKEND_DISABLED,
    SAMPLE_CERT_BOUNDARY_END,
    SAMPLE_CERT_BOUNDARY_START,
    SAMPLE_CERT_EXPIRED,
    SAMPLE_KINDS,
    SAMPLE_MALFORMED_EXTENSION_HEADER,
    SAMPLE_MALFORMED_EXTENSION_LENGTH,
    SAMPLE_MAPPING_MISSING,
    SAMPLE_NO_SNI,
    SAMPLE_VALID,
    build_sample_bundle,
    write_sample_files,
)


def _json_dump(payload: Mapping[str, Any], output: Optional[str]) -> None:
    text = json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True) + "\n"
    if output:
        Path(output).parent.mkdir(parents=True, exist_ok=True)
        Path(output).write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)


def _expected_checks(
    router: GatewayRouter,
    expected: Mapping[int, Mapping[str, Optional[str]]],
) -> List[Dict[str, Any]]:
    failures: List[Dict[str, Any]] = []
    for connection_id, wanted in sorted(expected.items()):
        actual = router.decision_for(connection_id)
        for field, value in wanted.items():
            actual_value = getattr(actual, field)
            if actual_value != value:
                failures.append(
                    {
                        "connection_id": connection_id,
                        "field": field,
                        "expected": value,
                        "actual": actual_value,
                    }
                )
    return failures


def _sample_coverage(
    event_kinds: Mapping[int, str]
) -> Dict[str, Any]:
    required = {
        "legal": SAMPLE_VALID,
        "extension_header_short": SAMPLE_MALFORMED_EXTENSION_HEADER,
        "extension_length_overflow": SAMPLE_MALFORMED_EXTENSION_LENGTH,
        "no_sni": SAMPLE_NO_SNI,
        "certificate_start_boundary": SAMPLE_CERT_BOUNDARY_START,
        "certificate_end_boundary": SAMPLE_CERT_BOUNDARY_END,
        "certificate_expired": SAMPLE_CERT_EXPIRED,
        "mapping_missing": SAMPLE_MAPPING_MISSING,
        "backend_disabled": SAMPLE_BACKEND_DISABLED,
    }
    present = set(event_kinds.values())
    missing = sorted(
        category for category, kind in required.items() if kind not in present
    )
    return {
        "sample_kinds": sorted(present),
        "required_branches": required,
        "missing": missing,
        "complete": not missing,
    }


def _demo_payload(seed: int, base_time: float) -> Dict[str, Any]:
    bundle = build_sample_bundle(seed=seed, base_time=base_time)
    again = build_sample_bundle(seed=seed, base_time=base_time)
    deterministic = bundle.to_dict() == again.to_dict()

    scenario = bundle.scenario
    router = GatewayRouter(
        scenario.events,
        scenario.mappings,
        scenario.backend_states,
        scenario.mapping_version,
    )
    initial_expected_failures = _expected_checks(
        router, bundle.expected_decisions
    )
    initial_reference = compare_with_reference(router)
    initial_full = router.incremental_consistency_differences()
    initial_decisions = {
        str(connection_id): router.decision_for(connection_id).to_dict()
        for connection_id in sorted(router.decisions)
    }
    initial_event_kinds = {
        str(connection_id): kind
        for connection_id, kind in sorted(bundle.event_kinds.items())
    }
    initial_aggregate = router.aggregate().to_dict()
    initial_ledger = [
        router.ledger_entry(connection_id).to_dict()
        for connection_id in sorted(router.ledger_current_entries())
    ]

    updates: List[Dict[str, Any]] = []

    # Same fingerprint, extended validity: exercise certificate_validity.
    renewed_expired = SNIMapping(
        "expired.monitor.local",
        "collector-expired",
        (
            Certificate(
                "cert-expired-v0",
                base_time - 100.0,
                base_time + 300.0,
                True,
            ),
        ),
    )
    updates.append(
        {
            "name": "renew_expired_certificate",
            "result": router.update_mapping(
                renewed_expired.sni,
                renewed_expired,
                mapping_version=2,
            ).to_dict(),
        }
    )

    # Same backend and fingerprint, disabled flag toggled.
    disabled_seedling = SNIMapping(
        "seedling.monitor.local",
        "collector-monitor",
        (
            Certificate(
                "cert-seedling-v1",
                base_time,
                base_time + 200.0,
                False,
            ),
        ),
    )
    updates.append(
        {
            "name": "disable_seedling_certificate",
            "result": router.update_mapping(
                disabled_seedling.sni,
                disabled_seedling,
                mapping_version=3,
            ).to_dict(),
        }
    )

    # Same certificate data, only the mapping's backend entry changes.
    boundary = scenario.mappings["boundary.monitor.local"]
    boundary_remapped = SNIMapping(
        boundary.sni,
        "collector-boundary-next",
        boundary.certificates,
    )
    updates.append(
        {
            "name": "change_boundary_mapping_entry",
            "result": router.update_mapping(
                boundary_remapped.sni,
                boundary_remapped,
                mapping_version=4,
            ).to_dict(),
        }
    )

    # A backend previously disabled recovers; no stale BACKEND_DISABLED remains.
    updates.append(
        {
            "name": "recover_sanitizer_backend",
            "result": router.set_backend_enabled(
                "collector-sanitizer", True
            ).to_dict(),
        }
    )

    # A successfully routed backend is stopped and then restored.
    updates.append(
        {
            "name": "disable_boundary_backend",
            "result": router.set_backend_enabled(
                "collector-boundary-next", False
            ).to_dict(),
        }
    )
    updates.append(
        {
            "name": "restore_boundary_backend",
            "result": router.set_backend_enabled(
                "collector-boundary-next", True
            ).to_dict(),
        }
    )

    expected_update_effects = {
        "renew_expired_certificate": ([7008], {"certificate_validity"}),
        "disable_seedling_certificate": (
            [7001, 7002],
            {"certificate_enabled"},
        ),
        "change_boundary_mapping_entry": (
            [7003, 7004],
            {"mapping_entry"},
        ),
        "recover_sanitizer_backend": ([7010], {"backend_status"}),
        "disable_boundary_backend": ([7003, 7004], {"backend_status"}),
        "restore_boundary_backend": ([7003, 7004], {"backend_status"}),
    }
    update_checks = []
    for update in updates:
        expected_ids, expected_sources = expected_update_effects[update["name"]]
        result = update["result"]
        actual_sources = {
            change["source"] for change in result["changes"]
        }
        update_checks.append(
            {
                "name": update["name"],
                "recomputed_connection_ids": result[
                    "recomputed_connection_ids"
                ],
                "change_sources": sorted(actual_sources),
                "expected_connection_ids": expected_ids,
                "expected_sources": sorted(expected_sources),
                "passed": (
                    result["recomputed_connection_ids"] == expected_ids
                    and actual_sources == expected_sources
                ),
            }
        )

    final_full = router.incremental_consistency_differences()
    final_reference = compare_with_reference(router)
    coverage = _sample_coverage(bundle.event_kinds)

    accepted = (
        deterministic
        and not initial_expected_failures
        and initial_reference.equal
        and not initial_full
        and not final_full
        and final_reference.equal
        and coverage["complete"]
        and all(check["passed"] for check in update_checks)
    )
    return {
        "seed": seed,
        "base_time": float(base_time),
        "deterministic": deterministic,
        "sample_coverage": coverage,
        "initial": {
            "decisions": initial_decisions,
            "event_kinds": initial_event_kinds,
            "expected_failures": initial_expected_failures,
            "full_recompute_consistent": not initial_full,
            "full_recompute_differences": [
                difference.to_dict() for difference in initial_full
            ],
            "reference_comparison": initial_reference.to_dict(),
            "aggregate": initial_aggregate,
            "ledger_current": initial_ledger,
        },
        "updates": updates,
        "update_checks": update_checks,
        "final": {
            "mapping_version": router.mapping_version,
            "decisions": {
                str(connection_id): router.decision_for(connection_id).to_dict()
                for connection_id in sorted(router.decisions)
            },
            "aggregate": router.aggregate().to_dict(),
            "backend_usage": dict(router.backend_usage()),
            "full_recompute_consistent": not final_full,
            "full_recompute_differences": [
                difference.to_dict() for difference in final_full
            ],
            "reference_comparison": final_reference.to_dict(),
            "ledger_current": [
                router.ledger_entry(connection_id).to_dict()
                for connection_id in sorted(router.ledger_current_entries())
            ],
            "ledger_history": {
                str(connection_id): [
                    entry.to_dict()
                    for entry in router.ledger_history(
                        connection_id=connection_id
                    )
                ]
                for connection_id in sorted(router.ledger_current_entries())
                if len(router.ledger_history(connection_id=connection_id)) > 1
            },
        },
        "acceptance": {
            "passed": accepted,
            "checks": {
                "deterministic_bytes": deterministic,
                "initial_expected_decisions": not initial_expected_failures,
                "initial_full_recompute": not initial_full,
                "initial_reference": initial_reference.equal,
                "final_full_recompute": not final_full,
                "final_reference": final_reference.equal,
                "sample_coverage": coverage["complete"],
                "incremental_update_effects": all(
                    check["passed"] for check in update_checks
                ),
            },
        },
    }


def _print_demo_summary(payload: Mapping[str, Any]) -> None:
    initial = payload["initial"]["decisions"]
    final = payload["final"]["decisions"]
    kinds = payload["initial"]["event_kinds"]
    lines = [
        f"seed={payload['seed']} deterministic={payload['deterministic']}",
        "initial connection decisions:",
    ]
    for key in sorted(initial, key=int):
        decision = initial[key]
        code = decision["rejection_code"] or "-"
        route = decision["route_target"] or "-"
        lines.append(
            f"  {key:>4} {kinds[key]:<32} {decision['status']:<8} "
            f"route={route:<24} code={code}"
        )
    lines.append("incremental updates:")
    for update in payload["updates"]:
        changes = update["result"]["changes"]
        lines.append(
            f"  {update['name']}: recomputed={update['result']['recomputed_connection_ids']} "
            f"changes={[(change['connection_id'], change['source']) for change in changes]}"
        )
    lines.append("final connection decisions:")
    for key in sorted(final, key=int):
        decision = final[key]
        code = decision["rejection_code"] or "-"
        route = decision["route_target"] or "-"
        lines.append(
            f"  {key:>4} {decision['status']:<8} route={route:<24} code={code}"
        )
    checks = payload["acceptance"]["checks"]
    lines.append(
        "acceptance: "
        + ", ".join(f"{name}={value}" for name, value in checks.items())
    )
    lines.append(f"RESULT: {'PASS' if payload['acceptance']['passed'] else 'FAIL'}")
    sys.stderr.write("\n".join(lines) + "\n")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gateway_router",
        description=(
            "Deterministic TLS ClientHello parser and incremental gateway router"
        ),
    )
    subparsers = parser.add_subparsers(dest="command")

    demo = subparsers.add_parser(
        "demo", help="run all samples, updates, and acceptance checks"
    )
    demo.add_argument("--seed", type=int, default=DEFAULT_SEED)
    demo.add_argument("--base-time", type=float, default=DEFAULT_BASE_TIME)
    demo.add_argument("--output", help="write JSON output to this file")
    demo.add_argument(
        "--no-summary",
        action="store_true",
        help="do not print the human-readable summary to stderr",
    )

    samples = subparsers.add_parser(
        "build-samples", help="write deterministic sample fixture files"
    )
    samples.add_argument("--seed", type=int, default=DEFAULT_SEED)
    samples.add_argument("--base-time", type=float, default=DEFAULT_BASE_TIME)
    samples.add_argument(
        "--outdir", default="sample_output", help="fixture output directory"
    )
    samples.add_argument("--output", help="write command JSON output to this file")

    verify = subparsers.add_parser(
        "verify", help="alias for the full demo acceptance run"
    )
    verify.add_argument("--seed", type=int, default=DEFAULT_SEED)
    verify.add_argument("--base-time", type=float, default=DEFAULT_BASE_TIME)
    verify.add_argument("--output", help="write JSON output to this file")
    verify.add_argument(
        "--no-summary",
        action="store_true",
        help="do not print the human-readable summary to stderr",
    )

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        args = parser.parse_args(["demo", *(argv or [])])

    if args.command == "build-samples":
        bundle = build_sample_bundle(
            seed=args.seed, base_time=args.base_time
        )
        files = write_sample_files(bundle, args.outdir)
        payload = {
            "seed": args.seed,
            "files": {name: str(path) for name, path in files.items()},
            "deterministic": bundle.to_dict()
            == build_sample_bundle(
                seed=args.seed, base_time=args.base_time
            ).to_dict(),
            "sample_kinds": list(SAMPLE_KINDS),
        }
        _json_dump(payload, args.output)
        return 0

    payload = _demo_payload(args.seed, args.base_time)
    _json_dump(payload, args.output)
    if not getattr(args, "no_summary", False):
        _print_demo_summary(payload)
    return 0 if payload["acceptance"]["passed"] else 1
