from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

from .compare_evidence import compare_evidence
from .engine import execute_gate
from .evidence import EvidenceStore
from .util import pretty_json


def main(argv: list[str] | None = None) -> int:
    raw_args = list(sys.argv[1:] if argv is None else argv)
    if raw_args and raw_args[0] not in {
        "run",
        "history",
        "compare",
        "-h",
        "--help",
    }:
        raw_args.insert(0, "run")
    parser = _build_parser()
    args = parser.parse_args(raw_args)
    if args.command == "run":
        return _run_command(args)
    if args.command == "history":
        return _history_command(args)
    if args.command == "compare":
        return _compare_command(args)
    parser.print_help()
    return 2


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="admission-gate",
        description=(
            "Local admission-contract compatibility and release gate kernel"
        ),
    )
    subparsers = parser.add_subparsers(dest="command")

    run = subparsers.add_parser("run", help="run compatibility and contract gate")
    run.add_argument("contracts", nargs="?", help="contract directory")
    run.add_argument("policy", nargs="?", help="compatibility policy file")
    run.add_argument("ci_commit", nargs="?", help="CI commit identifier")
    run.add_argument(
        "--contracts",
        "--contract-dir",
        "--contracts-dir",
        dest="contracts_option",
        help="contract directory",
    )
    run.add_argument(
        "--policy",
        "--policy-file",
        dest="policy_option",
        help="compatibility policy file",
    )
    run.add_argument(
        "--ci-commit",
        "--commit",
        "--commit-id",
        "--ci",
        dest="ci_option",
        help="CI commit identifier",
    )
    run.add_argument(
        "--evidence-dir",
        "--evidence",
        default=str(Path.cwd() / "evidence"),
        help="evidence output directory (default: ./evidence)",
    )
    run.add_argument("--provider", help="explicit provider OpenAPI path")
    run.add_argument("--mappings", help="explicit field mappings path")
    run.add_argument(
        "--stub-base-url",
        help="use an already-running provider stub instead of starting one locally",
    )
    run.add_argument("--json", action="store_true", help="print full evidence JSON")

    history = subparsers.add_parser("history", help="query evidence by CI commit")
    history.add_argument("ci_commit", nargs="?", help="CI commit identifier")
    history.add_argument(
        "--ci-commit",
        "--commit",
        "--commit-id",
        "--ci",
        dest="ci_option",
        help="CI commit identifier",
    )
    history.add_argument(
        "--evidence-dir",
        "--evidence",
        default=str(Path.cwd() / "evidence"),
        help="evidence directory (default: ./evidence)",
    )
    history.add_argument(
        "--all",
        action="store_true",
        help="list every matching evidence source, not only the latest",
    )
    history.add_argument("--json", action="store_true", help="print JSON")

    compare = subparsers.add_parser("compare", help="compare two CI evidence records")
    compare.add_argument("base", nargs="?", help="base CI commit identifier")
    compare.add_argument("target", nargs="?", help="target CI commit identifier")
    compare.add_argument(
        "--base",
        "--before",
        "--base-ci",
        dest="base_option",
    )
    compare.add_argument(
        "--target",
        "--after",
        "--target-ci",
        dest="target_option",
    )
    compare.add_argument(
        "--evidence-dir",
        "--evidence",
        default=str(Path.cwd() / "evidence"),
        help="evidence directory (default: ./evidence)",
    )
    compare.add_argument("--json", action="store_true", help="print JSON")
    return parser


def _run_command(args: argparse.Namespace) -> int:
    contracts = args.contracts_option or args.contracts
    policy = args.policy_option or args.policy
    ci_commit = args.ci_option or args.ci_commit
    missing = [
        name
        for name, value in (
            ("contracts", contracts),
            ("policy", policy),
            ("ci-commit", ci_commit),
        )
        if not value
    ]
    if missing:
        print(
            "missing required argument(s): " + ", ".join(missing),
            file=sys.stderr,
        )
        return 2
    result = execute_gate(
        Path(contracts),
        Path(policy),
        str(ci_commit),
        Path(args.evidence_dir),
        provider_path=Path(args.provider) if args.provider else None,
        mappings_path=Path(args.mappings) if args.mappings else None,
        stub_base_url=args.stub_base_url,
    )
    if args.json:
        print(pretty_json(result["evidence"]), end="")
    else:
        _print_run_summary(result)
    return int(result["exit_code"])


def _history_command(args: argparse.Namespace) -> int:
    ci_commit = args.ci_option or args.ci_commit
    if not ci_commit:
        print("missing required argument: ci-commit", file=sys.stderr)
        return 2
    store = EvidenceStore(Path(args.evidence_dir))
    matches = store.find(str(ci_commit))
    if not matches:
        print(f"no evidence found for CI commit {ci_commit}", file=sys.stderr)
        return 4
    if args.json:
        if args.all:
            payload = {
                "ci_commit": ci_commit,
                "evidence": [
                    {
                        **_public_evidence(match["evidence"]),
                        "_evidence_source": _source(match),
                    }
                    for match in matches
                ],
                "source_count": len(matches),
            }
        else:
            latest = matches[0]
            payload = {
                **_public_evidence(latest["evidence"]),
                "_query_meta": {
                    "source_count": len(matches),
                    "selected_source": _source(latest),
                },
            }
        print(pretty_json(payload), end="")
        return 0
    print(f"CI commit: {ci_commit}")
    print(f"evidence sources: {len(matches)}")
    latest = matches[0]
    source = _source(latest)
    print(f"latest source: {source['path']}")
    print(f"latest mtime_ns: {source['mtime_ns']}")
    print(f"conclusion: {latest['evidence'].get('gate', {}).get('conclusion')}")
    print(
        "release_allowed: "
        f"{latest['evidence'].get('gate', {}).get('release_allowed')}"
    )
    if args.all:
        print("sources:")
        for match in matches:
            item = _source(match)
            print(f"- {item['path']} ({item['mtime_ns']})")
    return 0


def _compare_command(args: argparse.Namespace) -> int:
    base_id = args.base_option or args.base
    target_id = args.target_option or args.target
    if not base_id or not target_id:
        print("missing required base or target CI commit", file=sys.stderr)
        return 2
    store = EvidenceStore(Path(args.evidence_dir))
    base_match = store.latest(str(base_id))
    target_match = store.latest(str(target_id))
    if base_match is None:
        print(f"no evidence found for base CI commit {base_id}", file=sys.stderr)
        return 4
    if target_match is None:
        print(f"no evidence found for target CI commit {target_id}", file=sys.stderr)
        return 4
    base = {
        **_public_evidence(base_match["evidence"]),
        "_evidence_source": _source(base_match),
    }
    target = {
        **_public_evidence(target_match["evidence"]),
        "_evidence_source": _source(target_match),
    }
    result = compare_evidence(base, target)
    if args.json:
        print(pretty_json(result), end="")
    else:
        print(f"base: {base_id} ({base['_evidence_source']['path']})")
        print(f"target: {target_id} ({target['_evidence_source']['path']})")
        print(f"added_blocks: {len(result['added_blocks'])}")
        for item in result["added_blocks"]:
            print(
                "- "
                f"{item['consumer']} {item['operation']} "
                f"{item['field_path']} [{item['compatibility_level']}]"
            )
        print(f"removed_blocks: {len(result['removed_blocks'])}")
        for item in result["removed_blocks"]:
            print(
                "- "
                f"{item['consumer']} {item['operation']} "
                f"{item['field_path']} [{item['compatibility_level']}]"
            )
        consumers = result["affected_consumers"]
        print(f"affected_consumers added: {', '.join(consumers['added']) or '-'}")
        print(f"affected_consumers removed: {', '.join(consumers['removed']) or '-'}")
        print(f"affected_consumers changed: {', '.join(sorted(consumers['changed'])) or '-'}")
    return 0


def _print_run_summary(result: dict[str, Any]) -> None:
    evidence = result["evidence"]
    gate = evidence.get("gate", {})
    print(f"CI commit: {evidence.get('ci_commit')}")
    print(f"conclusion: {gate.get('conclusion')}")
    print(f"outcome: {gate.get('outcome', 'error')}")
    print(f"release_allowed: {gate.get('release_allowed')}")
    if gate.get("reason_code"):
        print(f"reason_code: {gate['reason_code']}")
    tests = evidence.get("contract_tests", {})
    print(
        f"contract tests: {tests.get('passed', 0)} passed, "
        f"{tests.get('failed', 0)} failed, {tests.get('total', 0)} total"
    )
    consumers = evidence.get("affected_consumers", [])
    if consumers:
        print("affected consumers:")
        for consumer in consumers:
            print(
                f"- {consumer['consumer']} ({consumer['tier']}): "
                f"{consumer['status']}, {consumer['item_count']} finding(s)"
            )
    print(f"evidence: {result['evidence_paths']['canonical']}")


def _public_evidence(evidence: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in evidence.items() if not key.startswith("_")}


def _source(match: dict[str, Any]) -> dict[str, Any]:
    return {
        "mtime_ns": int(match["mtime_ns"]),
        "path": match["path"],
    }


if __name__ == "__main__":
    raise SystemExit(main())

