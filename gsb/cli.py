"""Command-line entry point for generation and review."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import traceback

from . import __version__
from .errors import GsbError, ProjectError
from .generator import canonical_json, generate_project, project_summary, write_project
from .incremental import incremental_review
from .modifications import apply_modifications
from .validation import validate_project


def _load_json(path: str) -> object:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        raise ProjectError("GSB-E002", path, "file does not exist") from None
    except PermissionError:
        raise ProjectError("GSB-E003", path, "file is not readable") from None
    except json.JSONDecodeError as exc:
        raise ProjectError(
            "GSB-E001",
            f"{path}:{exc.lineno}:{exc.colno}",
            f"invalid JSON: {exc.msg}",
        ) from None


def _content_hash(project: dict) -> str:
    payload = dict(project)
    payload.pop("summary", None)
    return "sha256:" + hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def _emit(value: object, out: str | None, *, pretty: bool = True) -> None:
    text = json.dumps(value, ensure_ascii=False, indent=2 if pretty else None, separators=None if pretty else (",", ":"))
    if out:
        with open(out, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.write("\n")
    else:
        sys.stdout.write(text)
        sys.stdout.write("\n")


def _strip_mesh_geometry(report: dict) -> None:
    for mesh in report.get("meshes", []):
        mesh.pop("vertices", None)
        mesh.pop("faces", None)
    for stat in report.get("mesh_stats", []):
        stat["geometry_omitted"] = True


def _modifications_from(path: str) -> list[dict]:
    payload = _load_json(path)
    if isinstance(payload, dict) and isinstance(payload.get("modifications"), list):
        return payload["modifications"]
    if isinstance(payload, list):
        return payload
    raise ProjectError("GSB-E151", path, "modification file must be an array or an object with modifications")


def cmd_generate(args: argparse.Namespace) -> int:
    project = generate_project(args.seed)
    if args.expect_summary and project["summary"] != args.expect_summary:
        raise ProjectError(
            "GSB-E162",
            "/summary",
            f"generated summary {project['summary']} does not match expected {args.expect_summary}",
        )
    if args.verify_repeat:
        again = generate_project(args.seed)
        if canonical_json(project) != canonical_json(again):
            raise ProjectError("GSB-E161", "/seed", "same seed produced non-identical projects")
    if args.out == "-":
        _emit(project, None, pretty=not args.compact)
    else:
        write_project(project, args.out)
        _emit(
            {
                **project_summary(project),
                "path": os.path.abspath(args.out),
                "content_hash": _content_hash(project),
            },
            None,
            pretty=True,
        )
    return 0


def _build_review_report(
    project: dict,
    modifications: list[dict],
    *,
    mesh_geometry: bool = True,
) -> dict:
    if modifications:
        modified = apply_modifications(project, modifications)
        validate_project(modified, verify_summary=False)
        bundle = incremental_review(project, modified)
        baseline = bundle["baseline_report"]
        effective = bundle["modified_report"]
        incremental = bundle["incremental_report"]
        effective_summary = _content_hash(modified)
        effective_rules = modified["rules"]
    else:
        from .engine import ReviewEngine

        baseline = ReviewEngine(project).run_all()
        effective = baseline
        incremental = {
            "modified": False,
            "affected_turns": [],
            "consistent": True,
            "first_divergence": None,
            "message": "no modifications supplied; baseline and effective project are identical",
        }
        effective_summary = _content_hash(project)
        effective_rules = project["rules"]

    report = {
        "report_version": "1.0",
        "tool": {"name": "gsb", "version": __version__},
        "project": {
            "summary": project_summary(project),
            "source_content_hash": _content_hash(project),
            "effective_content_hash": effective_summary,
            "modification_count": len(modifications),
        },
        "rules": effective_rules,
        "modifications": modifications,
        "turns": effective["turns"],
        "conflicts": effective["conflicts"],
        "placements": effective["placements"],
        "placement_summary": effective["placement_summary"],
        "meshes": effective["meshes"],
        "mesh_stats": effective["mesh_stats"],
        "incremental": incremental,
    }
    if modifications:
        report["baseline"] = {
            "turns": baseline["turns"],
            "conflicts": baseline["conflicts"],
            "placement_summary": baseline["placement_summary"],
        }
    if not mesh_geometry:
        _strip_mesh_geometry(report)
        if "baseline" in report:
            for turn in report["baseline"]["turns"]:
                for move in turn["moves"]:
                    move.pop("mesh", None)
    return report


def cmd_review(args: argparse.Namespace) -> int:
    project = _load_json(args.project)
    validate_project(project, verify_summary=not args.skip_summary_check)
    if args.modifications:
        modifications = _modifications_from(args.modifications)
    elif args.ignore_embedded_modifications:
        modifications = []
    else:
        modifications = project.get("modifications", [])
    report = _build_review_report(project, modifications, mesh_geometry=not args.no_mesh_geometry)
    if args.out and args.out != "-":
        _emit(report, args.out, pretty=not args.compact)
        _emit(
            {
                "report": os.path.abspath(args.out),
                "turns": len(report["turns"]),
                "conflicts": len(report["conflicts"]),
                "mesh_within_tolerance": all(
                    stat["volume_within_tolerance"] for stat in report["mesh_stats"]
                ),
                "incremental_consistent": report["incremental"].get("full_comparison", {}).get(
                    "consistent", True
                ),
            },
            None,
            pretty=True,
        )
    else:
        _emit(report, None, pretty=not args.compact)
    return 0


def cmd_selfcheck(args: argparse.Namespace) -> int:
    checks: list[dict] = []

    def check(name: str, ok: bool, detail: object = None) -> None:
        checks.append({"check": name, "ok": bool(ok), "detail": detail})

    project = generate_project(args.seed)
    again = generate_project(args.seed)
    check("deterministic_generation", canonical_json(project) == canonical_json(again))
    validate_project(project)
    check("summary_valid", project.get("summary") == _content_hash(project))

    modified = apply_modifications(project, project.get("modifications", []))
    validate_project(modified, verify_summary=False)
    bundle = incremental_review(project, modified)
    baseline = bundle["baseline_report"]
    full = bundle["modified_report"]
    inc = bundle["incremental_report"]

    statuses = [turn["moves"][0]["status"] for turn in baseline["turns"]]
    expected = [
        "legal",
        "legal",
        "legal",
        "out_of_bounds",
        "rule_disallowed",
        "unknown_rule",
        "trigger_conflict",
        "legal",
        "legal",
        "legal",
    ]
    check("turn_status_truth", statuses == expected, statuses)
    turn2 = baseline["turns"][1]["moves"][0]
    check(
        "priority_overlap_adjudication",
        [card["card_id"] for card in turn2["triggered"]] == ["R_BASE", "R_PRIO_HIGH"]
        and {item["card_id"] for item in turn2["suppressed"]} == {"R_PRIO_B", "R_PRIO_C"},
        {"triggered": [c["card_id"] for c in turn2["triggered"]], "suppressed": turn2["suppressed"]},
    )
    check(
        "mesh_volume_tolerance",
        all(mesh["volume_within_tolerance"] for mesh in full["meshes"]),
        [
            {
                "piece": mesh["piece_id"],
                "error": mesh["volume_error"],
                "tolerance": mesh["volume_tolerance"]["value"],
            }
            for mesh in full["meshes"]
        ],
    )
    turn3 = baseline["turns"][2]["moves"][0]["placement"]
    turn4 = baseline["turns"][3]["moves"][0]["placement"]
    check(
        "placement_samples",
        bool(turn3["overlap"]) and not turn3["floating"] and bool(turn4["floating"]),
        {
            "turn3_overlap_cells": turn3["overlap_cells"],
            "turn3_floating": turn3["floating"],
            "turn4_support_area": turn4["support_area"],
            "turn4_floating": turn4["floating"],
        },
    )
    check(
        "incremental_affected_turns",
        inc["plan"]["seed_turns"] == [4, 8]
        and inc["replay"]["recomputed_turns"] == [4, 8],
        {
            "seed_turns": inc["plan"]["seed_turns"],
            "recomputed_turns": inc["replay"]["recomputed_turns"],
        },
    )
    check(
        "modified_effect_scope",
        [item["turn"] for item in inc["changed_turns"]] == [4, 8],
        [item["turn"] for item in inc["changed_turns"]],
    )
    check(
        "incremental_matches_full",
        inc["full_comparison"]["consistent"],
        inc["full_comparison"],
    )
    result = {
        "seed": args.seed,
        "summary": project["summary"],
        "ok": all(item["ok"] for item in checks),
        "checks": checks,
    }
    _emit(result, None, pretty=True)
    return 0 if result["ok"] else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gsb",
        description="Deterministic board-game rule adjudication and placement review",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    gen = sub.add_parser("generate", help="generate a fixed-seed rule project")
    gen.add_argument("--seed", type=int, default=42)
    gen.add_argument("--out", default="project.json", help="output path, or '-' for stdout")
    gen.add_argument("--compact", action="store_true")
    gen.add_argument("--verify-repeat", action="store_true", help="generate twice and require identical content")
    gen.add_argument("--expect-summary", help="fail unless the generated summary equals this value")
    gen.set_defaults(func=cmd_generate)

    review = sub.add_parser("review", help="run adjudication, mesh, placement and incremental review")
    review.add_argument("--project", required=True, help="rule project JSON path")
    review.add_argument("--modifications", help="optional external modification entries JSON")
    review.add_argument("--ignore-embedded-modifications", action="store_true")
    review.add_argument("--skip-summary-check", action="store_true")
    review.add_argument("--out", help="write report JSON to this path")
    review.add_argument("--compact", action="store_true")
    review.add_argument("--no-mesh-geometry", action="store_true", help="omit vertex/face arrays")
    review.set_defaults(func=cmd_review)

    run = sub.add_parser("run", help="alias for review")
    run.add_argument("--project", required=True)
    run.add_argument("--modifications")
    run.add_argument("--ignore-embedded-modifications", action="store_true")
    run.add_argument("--skip-summary-check", action="store_true")
    run.add_argument("--out")
    run.add_argument("--compact", action="store_true")
    run.add_argument("--no-mesh-geometry", action="store_true")
    run.set_defaults(func=cmd_review)

    check = sub.add_parser("selfcheck", help="verify deterministic truth and incremental consistency")
    check.add_argument("--seed", type=int, default=42)
    check.set_defaults(func=cmd_selfcheck)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except GsbError as exc:
        sys.stderr.write(f"{exc.code} at {exc.location}: {exc.message}\n")
        return 2
    except Exception as exc:  # pragma: no cover - defensive CLI boundary
        if os.environ.get("GSB_DEBUG"):
            traceback.print_exc()
        sys.stderr.write(f"GSB-E900 at /: {type(exc).__name__}: {exc}\n")
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
